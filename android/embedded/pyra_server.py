#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pyra_server.py — خادم PyMo المدمج داخل تطبيق أندرويد.

يعمل بـPython خالص (stdlib فقط) ويقدّم:
  • واجهة PyMo كاملة (مضمّنة في مجلد web/)
  • تشغيل أكواد المستخدم في نفس المفسّر المدمج (بلا subprocess)
  • إدخال تفاعلي عبر آلية إشارات/ملفات بسيطة تعمل داخل التطبيق
  • إدارة ملفات داخل مجلد التطبيق
  • pip مدمج (import pip) — مع تعطيل بناء الحزم الأصلية (لا C-compiler على الهاتف)

يستمع على 127.0.0.1:8000 فقط. أي طلب POST يتحقق من رأس X-Pyra (حماية CSRF بسيطة).
"""

import ast
import collections
import json
import os
import shlex
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import pyra_ai
except ImportError:
    # Local checkout: the shared module lives at repository root.  In the APK
    # build it is copied beside pyra_server.py into stdlib.zip, so the first
    # import succeeds there without any filesystem path manipulation.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    import pyra_ai

import pyra_features

BASE = os.environ.get("PYRA_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(BASE, "web")
# مجلد المشاريع الافتراضي قابل للكتابة دائمًا: files/workspace
# (BASE = files/python، فنصعد درجة واحدة). ويمكن تجاوزه بـPYRA_WS_DIR.
WS_ROOT = os.path.realpath(os.environ.get("PYRA_WS_DIR")
                           or os.path.join(BASE, "..", "workspace"))
WS = WS_ROOT                      # المساحة الافتراضية (my_workspace)
LIB = os.path.join(BASE, "lib", "python3.10")
TMP_DIR = os.path.join(BASE, "tmp")
CACHE_DIR = os.path.join(BASE, "cache")
EMBED_DIR = os.path.dirname(os.path.abspath(__file__))

# أندرويد لا يسمح بالكتابة إلى /tmp أو /؛ اجعل tempfile وpip يستخدمان مجلد التطبيق.
try:
    os.makedirs(TMP_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    os.environ["TMPDIR"] = TMP_DIR
    os.environ["TEMP"] = TMP_DIR
    os.environ["TMP"] = TMP_DIR
    os.environ["XDG_CACHE_HOME"] = CACHE_DIR
    import tempfile as _tempfile
    _tempfile.tempdir = TMP_DIR
except Exception:
    pass

# تأكد أن مسارات بايثون تعرف stdlib + مكتبات C + حزم pip المثبتة
for _p in (BASE, LIB, os.path.join(LIB, "lib-dynload"), os.path.join(BASE, "sitepkg")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
PORT = int(os.environ.get("PYRA_PORT", "8000"))
HOST = os.environ.get("PYRA_HOST", "127.0.0.1")
TOKEN = secrets.token_hex(12)
try:
    from pyra_pypi_top import POPULAR as PYPI_POPULAR
except Exception:
    PYPI_POPULAR = []

RUNS = {}
RUN_CWD_LOCK = threading.Lock()   # cwd عملية مشترك: تشغيل واحد في كل مرة
RUNS_LK = threading.Lock()
COMPLETE_CACHE = {}      # (module, attr) -> قائمة الأعضاء من dir()
MODULES_CACHE = {"names": None}


def _complete_members(mod, attr=""):
    """أعضاء وحدة/صنف. turtle/tkinter/pygame من الشيم حتى لو لم تكن مثبتة."""
    if mod == "pygame" or mod.startswith("pygame."):
        try:
            import shim_pygame
            o = shim_pygame.install()
            parts = [x for x in mod.split(".")[1:] if x] + [x for x in (attr or "").split(".") if x]
            for part in parts:
                o = getattr(o, part)
            return sorted([n for n in dir(o)
                           if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                          key=str.lower)
        except Exception:
            return []
    if mod in ("turtle", "tkinter", "Tkinter"):
        try:
            import shim_tk
            kind = "turtle" if mod == "turtle" else "tkinter"
            if attr:
                kind += "." + attr
            names = shim_tk.api_names(kind)
            if names:
                return names
            return []
        except Exception:
            pass
    import importlib
    o = importlib.import_module(mod)
    for part in [x for x in (attr or "").split(".") if x]:
        o = getattr(o, part)
    return sorted([n for n in dir(o)
                   if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                  key=str.lower)


def _get_ws_complete():
    try:
        if EMBED_DIR not in sys.path:
            sys.path.insert(0, EMBED_DIR)
        import pyra_ws_complete
        return pyra_ws_complete
    except Exception:
        return None


def _fallback_is_ws_module(ws_root, mod_name):
    """Pure-stdlib fallback to detect local .py files or packages when AST helper is unavailable."""
    if not ws_root or not mod_name:
        return False
    parts = [p for p in str(mod_name).split(".") if p]
    if not parts or not all(p.isidentifier() for p in parts):
        return False
    try:
        real_root = os.path.realpath(ws_root)
        base = os.path.join(real_root, *parts)
        for cand in (base + ".py", os.path.join(base, "__init__.py")):
            rc = os.path.realpath(cand)
            if rc.startswith(real_root + os.sep) and os.path.isfile(rc):
                return True
    except Exception:
        return False
    return False


def _fallback_list_ws_modules(ws_root):
    """Pure-stdlib fallback to list top-level local Python modules inside ws_root."""
    if not ws_root:
        return []
    out = []
    try:
        real_root = os.path.realpath(ws_root)
        for entry in os.scandir(real_root):
            nm = entry.name
            if nm.startswith("."):
                continue
            if entry.is_file(follow_symlinks=False) and nm.endswith(".py"):
                stem = nm[:-3]
                if stem != "__init__" and stem.isidentifier():
                    out.append(stem)
            elif entry.is_dir(follow_symlinks=False) and nm.isidentifier():
                if os.path.isfile(os.path.join(entry.path, "__init__.py")):
                    out.append(nm)
    except Exception:
        return []
    return sorted(set(out), key=str.lower)


def _resolve_req_ws(q):
    raw = (q.get("ws") or [""])[0].strip()
    if not raw:
        return WS
    try:
        cur_real = os.path.realpath(WS)
        if raw in ("my_workspace", ".") or raw == WS or (raw.startswith("/") and os.path.realpath(raw) == cur_real):
            return WS
    except Exception:
        pass
    if ".." in raw.replace("\\", "/").split("/"):
        return None
    try:
        return _ws_path(raw, check_write=False)
    except Exception:
        # Fallback to active server workspace so transient path mismatches never hide local modules
        return WS


_NON_WS_MOD_FILES = {}   # mf -> realpath (known outside workspace cache)
_LAST_WS_MTIME = {}       # real_root -> st_mtime_ns
_PROTECTED_MOD_NAMES = frozenset({
    "pyra_server", "shim_tk", "shim_pygame", "pyra_runner",
    "pyra_bootstrap", "pyra_colors", "pyra_pypi_top",
    "pyra_tk_lint", "pyra_pip", "pyra_ws_complete",
})
_STDLIB_MOD_NAMES = frozenset(getattr(sys, "stdlib_module_names", ()))
_STATIC_SKIP_PREFIXES = tuple(
    p for p in (
        os.path.realpath(LIB),
        os.path.realpath(os.path.join(BASE, "sitepkg")),
    ) if p
)
try:
    import ctypes as _ctypes
    _HAS_ASYNC_EXC = hasattr(getattr(_ctypes, "pythonapi", None), "PyThreadState_SetAsyncExc")
except Exception:
    _HAS_ASYNC_EXC = False


def _ensure_shims_ready(do_reset=True):
    """Ensure tkinter/turtle and pygame shims are installed once; fast-reset between runs."""
    if EMBED_DIR not in sys.path:
        sys.path.insert(0, EMBED_DIR)
    try:
        import shim_tk
        if do_reset:
            shim_tk.reset()
        tk_mod = sys.modules.get("tkinter")
        tu_mod = sys.modules.get("turtle")
        if not (getattr(tk_mod, "__pyra_shim__", False) and getattr(tu_mod, "__pyra_shim__", False)):
            shim_tk.install()
    except Exception as e:
        sys.stderr.write("[PyMo] تعذر تحميل شيم tkinter: %s\n" % e)
    try:
        import shim_pygame
        if do_reset:
            shim_pygame.reset()
        pg_mod = sys.modules.get("pygame")
        if not str(getattr(pg_mod, "__version__", "")).endswith("-pymo"):
            shim_pygame.install()
    except Exception as e:
        sys.stderr.write("[PyMo] تعذر تحميل محرك pygame: %s\n" % e)


def _evict_ws_modules(ws_root, script_dir=None):
    """Remove cached sys.modules entries belonging to the active workspace so edits take effect."""
    if not ws_root:
        return
    try:
        roots = [os.path.realpath(ws_root)]
        if script_dir:
            sd = os.path.realpath(script_dir)
            if sd not in roots:
                roots.append(sd)
        root_prefixes = tuple(r + os.sep for r in roots)
        # Skip full importlib cache wipe unless a workspace folder mtime changed or a module is evicted
        dir_changed = False
        for r in roots:
            try:
                mt = os.stat(r).st_mtime_ns
            except OSError:
                mt = None
            if _LAST_WS_MTIME.get(r) != mt:
                _LAST_WS_MTIME[r] = mt
                dir_changed = True
        sitepkg_real = None
        try:
            sitepkg_real = os.path.realpath(SITEPKG) if "SITEPKG" in globals() and SITEPKG else None
        except Exception:
            sitepkg_real = None
        sitepkg_prefix = (sitepkg_real + os.sep) if sitepkg_real else None
        static_prefixes = tuple(
            p + os.sep for p in _STATIC_SKIP_PREFIXES
            if not any(
                p == r or p.startswith(rp) or r.startswith(p + os.sep)
                for r, rp in zip(roots, root_prefixes)
            )
        )
        to_drop = []
        for mname, mod in list(sys.modules.items()):
            if (mname in _PROTECTED_MOD_NAMES
                    or mname in _STDLIB_MOD_NAMES
                    or mname.startswith("pyra_")):
                continue
            mf = getattr(mod, "__file__", None)
            if not mf or not isinstance(mf, str):
                continue
            # Fast skip for zipimport (stdlib.zip) and known stdlib/sitepkg paths (zero syscalls)
            if ".zip/" in mf or ".zip\\" in mf:
                continue
            if static_prefixes and mf.startswith(static_prefixes):
                continue
            if sitepkg_prefix and (mf == sitepkg_real or mf.startswith(sitepkg_prefix)):
                continue
            rmf = _NON_WS_MOD_FILES.get(mf)
            if rmf is None:
                try:
                    rmf = os.path.realpath(mf)
                except Exception:
                    continue
                # Only cache entries that are outside the current workspace roots
                if not any(rmf.startswith(rp) for rp in root_prefixes):
                    if len(_NON_WS_MOD_FILES) > 2048:
                        _NON_WS_MOD_FILES.clear()
                    _NON_WS_MOD_FILES[mf] = rmf
                    continue
            if sitepkg_prefix and (rmf == sitepkg_real or rmf.startswith(sitepkg_prefix)):
                continue
            if any(rmf.startswith(rp) for rp in root_prefixes):
                to_drop.append(mname)
        for mname in to_drop:
            sys.modules.pop(mname, None)
        if to_drop or dir_changed:
            import importlib
            importlib.invalidate_caches()
    except Exception:
        pass
MAX_BODY = 8 * 1024 * 1024


def _log(msg):
    """سجل تشخيصي يُقرأ من ملف داخل مجلد التطبيق (لا يظهر stderr في أندرويد دائمًا)."""
    import traceback as _tb
    try:
        with open(os.path.join(BASE, "..", "pyra_srv.log"), "a", encoding="utf-8") as f:
            f.write(str(msg) + "\n")
            f.flush()
    except Exception:
        pass


# ───────────────────────── أدوات ─────────────────────────
_WS_SEG = re.compile(r"[A-Za-z0-9_\-\u0600-\u06FF ]{1,40}")


def _custom_ws_path(raw, check_write=True):
    """مسار مطلق يختاره المستخدم (داخل التطبيق أو على التخزين بعد منح الصلاحية)."""
    raw = str(raw or "").strip()
    if not raw:
        raise ValueError("اكتب مسار المجلد")
    q = os.path.realpath(os.path.expanduser(raw))
    if q in ("/", "/data", "/storage", "/sdcard", "/data/data"):
        raise ValueError("اختر مجلدًا أعمق")
    env_real = os.path.realpath(BASE)
    if q == env_real or q.startswith(env_real + os.sep):
        raise ValueError("لا تختَر مجلد بيئة بايثون الداخلي")
    if env_real.startswith(q + os.sep):
        raise ValueError("اختر مجلدًا داخل مساحة الملفات، لا مجلدًا أبًا لبيئة التطبيق")
    if check_write:
        try:
            os.makedirs(q, exist_ok=True)
        except Exception as e:
            raise ValueError("تعذّر إنشاء المجلد: %s" % e)
    if not os.path.isdir(q):
        raise ValueError("المسار ليس مجلدًا")
    if check_write:
        probe = os.path.join(q, ".pyra_write_test")
        try:
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
        except Exception:
            raise ValueError("لا توجد صلاحية كتابة هنا — امنح التطبيق صلاحية جميع الملفات")
    return q


def _ws_path(name, check_write=True):
    """اسم مجلد نسبي داخل الجذر، أو مسار مطلق يختاره المستخدم."""
    name = str(name or "").strip().replace("\\", "/")
    if name.startswith("/"):
        return _custom_ws_path(name, check_write=check_write)
    if name in ("", ".", "my_workspace"):
        return WS_ROOT
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or len(parts) > 5 or any(p == ".." or not _WS_SEG.fullmatch(p) for p in parts):
        raise ValueError("اسم مجلد غير صالح")
    q = os.path.realpath(os.path.join(WS_ROOT, *parts))
    if not q.startswith(WS_ROOT + os.sep):
        raise ValueError("مسار غير مسموح")
    return q


def _seed_ws(p):
    os.makedirs(p, exist_ok=True)
    try:
        if not os.listdir(p):
            with open(os.path.join(p, "main.py"), "w", encoding="utf-8") as f:
                f.write("# مرحبًا في PyMo\nprint('مرحبا بالعالم!')\n")
    except Exception:
        pass


def _ws_rel(p):
    real = os.path.realpath(p)
    root = os.path.realpath(WS_ROOT)
    if real == root:
        return "my_workspace"
    try:
        rel = os.path.relpath(real, root)
    except Exception:
        return os.path.basename(real) or real
    if rel.startswith(".."):
        return os.path.basename(real) or real
    return rel.replace(os.sep, "/")


SIG_CACHE = {}


def _sig_names(text):
    i, j = text.find("("), text.rfind(")")
    if i < 0 or j < 0:
        return []
    inner = text[i + 1:j]
    parts = re.split(r",(?![^\[\]]*\])", inner)
    names = []
    for p in parts:
        p = p.strip()
        if not p or p in ("/", "*"):
            continue
        m = re.match(r"\*{0,2}\s*([A-Za-z_]\w*)", p)
        if not m:
            continue
        nm = m.group(1)
        if nm not in names:
            names.append(nm)
        # وسائط اختيارية مثل stop[, step]
        if ":" not in p:
            for grp in re.findall(r"\[([^\]]*)\]", p):
                for mm in re.finditer(r"[A-Za-z_]\w*", grp):
                    x = mm.group(0)
                    if x not in names:
                        names.append(x)
    return names


def _signature_info(name, obj):
    import inspect
    doc = inspect.getdoc(obj) or ""
    sigs = []
    try:
        sg = inspect.signature(obj)
        plist = list(sg.parameters.values())
        if plist and plist[0].name in ("self", "cls"):
            sg = sg.replace(parameters=plist[1:])
        params = [p.name for p in sg.parameters.values()
                  if p.name not in ("self", "cls")]
        sigs.append({"text": name + str(sg), "params": params})
    except Exception:
        pass
    if not sigs:
        ts = getattr(obj, "__text_signature__", None)
        if ts:
            t = ts.strip()
            t = re.sub(r"\(\s*\$module\s*,?\s*", "(", t)
            t = t.replace("$module, ", "").replace("$module", "")
            if not t.startswith(name):
                t = name + t
            sigs.append({"text": t, "params": _sig_names(t)})
    if not sigs:
        for ln in doc.splitlines()[:8]:
            ln = ln.strip()
            if re.match(rf"^{re.escape(name)}\s*\(", ln):
                ln2 = ln.split("->")[0].split("-->")[0].strip()
                sigs.append({"text": ln2, "params": _sig_names(ln2)})
                if len(sigs) >= 3:
                    break
    return {"signatures": sigs, "doc": doc.strip()[:700]}


def _last_ws_file():
    try:
        return os.path.join(CACHE_DIR, "last_ws")
    except Exception:
        return None


def _save_last_ws(path):
    """يحفظ مجلد المشروع المختار حتى لا يُطلب المسار عند كل تشغيل."""
    f = _last_ws_file()
    if not f or not path:
        return
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(str(path))
    except Exception:
        pass


def _restore_last_ws():
    """يستعيد مجلد المشروع الأخير عند الإقلاع (إن كان لا يزال متاحًا)."""
    global WS
    f = _last_ws_file()
    if not f or not os.path.isfile(f):
        return WS
    try:
        with open(f, "r", encoding="utf-8") as fh:
            saved = fh.read().strip()
        if saved and os.path.isdir(saved):
            WS = saved
    except Exception:
        pass
    return WS


def safe_ws(rel=""):
    os.makedirs(WS, exist_ok=True)
    if not rel:
        return os.path.realpath(WS)
    # Keep desktop and embedded project-file operations on one safety policy.
    return pyra_ai.resolve_path(WS, rel)[0]


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class RunState:
    def __init__(self, rid):
        self.rid = rid
        self.lines = []
        self.lock = threading.Lock()
        self.status = "starting"      # running | done | error
        self.pending_input = None     # queue للرد
        self.finished = False
        self.read_pos = 0
        self.ui = None                # آخر حمولة turtle/tk/pygame
        self.ui_raw = None            # JSON bytes مخزّنة مسبقًا لتجنّب إعادة الترميز كل إطار
        self.ui_type = None
        self.ui_seq = 0
        self.ui_backlog = collections.deque(maxlen=400)  # فروقات pygame خام (seq, raw_str)
        self.stop_flag = threading.Event()   # إيقاف تعاوني للكود الجاري

    def push(self, kind, s=""):
        with self.lock:
            self.lines.append({"k": kind, "s": s})

    def snapshot_raw(self, pos, client_ui_seq=-1):
        with self.lock:
            lines = self.lines[pos:]
            npos = len(self.lines)
            ui_seq = self.ui_seq
            ui_type = self.ui_type or (self.ui.get("type") if isinstance(self.ui, dict) else None)
            send_ui = (self.ui_raw is not None or self.ui is not None) and (ui_seq != client_ui_seq or self.finished)
            ui_raw = self.ui_raw if send_ui else None
            ui_obj = self.ui if (send_ui and ui_raw is None) else None
            return lines, npos, ui_seq, ui_type, ui_raw, ui_obj, self.status, self.finished

    def snapshot(self, pos, client_ui_seq=-1):
        lines, npos, ui_seq, ui_type, ui_raw, ui_obj, _st, _fin = self.snapshot_raw(pos, client_ui_seq)
        if ui_raw is not None and ui_obj is None:
            try:
                ui_obj = json.loads(ui_raw.decode("utf-8"))
            except Exception:
                ui_obj = None
        return lines, npos, ui_seq, ui_type, ui_obj

    def ui_frames_since(self, since):
        """فروقات pygame الخام منذ since. None = فجوة/غير pygame → استخدم اللقطة الكاملة."""
        with self.lock:
            if self.ui_type == "pygame" and self.ui_backlog:
                first = self.ui_backlog[0][0]
                if since >= first - 1:
                    return [s for seq, s in self.ui_backlog if seq > since]
            return None


def _force_stop_thread(st):
    """ارفع SystemExit داخل خيط التشغيل فورًا حتى لو كان في حلقة بايثون مشغولة.

    لا يمكن «قتل» خيط بايثون، لكن PyThreadState_SetAsyncExc ترمي استثناءً
    عند أول bytecode تالٍ — أفضل من انتظار استدعاء دالة.
    """
    tid = getattr(st, "thread_id", None)
    if not tid:
        return False
    try:
        import ctypes
        api = ctypes.pythonapi.PyThreadState_SetAsyncExc
        n = api(ctypes.c_ulong(tid), ctypes.py_object(SystemExit))
        if n > 1:                     # رقم خيط غير صالح — تراجع
            api(ctypes.c_ulong(tid), None)
            return False
        return n == 1
    except Exception:
        return False


def _merge_pg_raw(prev_raw, cur_raw):
    """يدمج فروقات pygame (reset/base/total) في لقطة كاملة JSON bytes.

    الإطارات الحديثة من الشيم تأتي كفروقات (الأوامر الجديدة فقط) — والعرض
    في أندرويد يعتمد آخر لقطة فقط، لذا ندمج الفروقات في لقطة كاملة دائمًا."""
    try:
        cur = json.loads(cur_raw)
    except Exception:
        return cur_raw
    if "reset" not in cur:
        return cur_raw                      # توافق قديم: لقطة كاملة كما هي
    prev = None
    if prev_raw:
        try:
            prev = json.loads(prev_raw)
        except Exception:
            prev = None
    is_delta = (not cur.get("reset")) and isinstance(prev, dict) \
        and prev.get("type") == "pygame" and prev.get("w") == cur.get("w") \
        and prev.get("h") == cur.get("h")
    if is_delta:
        ops = list(prev.get("ops") or []) + list(cur.get("ops") or [])
    else:
        ops = list(cur.get("ops") or [])
    if len(ops) > 1200:
        ops = ops[-1200:]
    cur["ops"] = ops
    cur["reset"] = True
    cur["base"] = 0
    cur["total"] = len(ops)
    try:
        return json.dumps(cur, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except Exception:
        return cur_raw


class OutWriter:
    def __init__(self, st, kind="out"):
        self.st = st
        self.kind = kind
        self.buf = ""

    def write(self, s):
        self.buf += str(s)
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self._emit(line + "\n")
        return len(s)

    def _emit(self, line):
        if line.startswith("@@PYRA-UI@@"):
            try:
                if self.st.stop_flag.is_set():
                    return
                raw_str = line[len("@@PYRA-UI@@"):].strip()
                if not raw_str:
                    return
                # مسار سريع لإطارات pygame و turtle عالية التردد (60 FPS): صفر json.loads / json.dumps
                head = raw_str[:96]
                fast_kind = None
                if '"type":"pygame"' in head or '"type": "pygame"' in head:
                    fast_kind = "pygame"
                elif '"type":"turtle"' in head or '"type": "turtle"' in head:
                    fast_kind = "turtle"
                if fast_kind is not None:
                    raw_b = raw_str.encode("utf-8")
                    if fast_kind == "pygame":
                        # إطار pygame على شكل فروقات — ادمجها في لقطة كاملة
                        # حتى لا تُفقد الإطارات البينية عند التجميع (polling).
                        raw_b = _merge_pg_raw(self.st.ui_raw, raw_b)
                    with self.st.lock:
                        self.st.ui = None
                        self.st.ui_raw = raw_b
                        self.st.ui_type = fast_kind
                        self.st.ui_seq += 1
                        if fast_kind == "pygame":
                            # احتفظ بالفروقات الخام لبثّها صغيرة عبر /poll بدل اللقطة المدمجة
                            self.st.ui_backlog.append((self.st.ui_seq, raw_str))
                    return
                payload = json.loads(raw_str)
                raw_b = raw_str.encode("utf-8")
                kind = payload.get("type")
                if kind == "msgbox":
                    prev = self.st.ui
                    if prev is None and self.st.ui_raw:
                        try:
                            prev = json.loads(self.st.ui_raw.decode("utf-8"))
                        except Exception:
                            prev = None
                    if prev and prev.get("type") == "tk":
                        self.st.push("ui", prev)
                    with self.st.lock:
                        self.st.ui = payload
                        self.st.ui_raw = raw_b
                        self.st.ui_type = kind
                        self.st.ui_seq += 1
                    self.st.push("ui", payload)
                else:
                    with self.st.lock:
                        self.st.ui = payload
                        self.st.ui_raw = raw_b
                        self.st.ui_type = kind
                        self.st.ui_seq += 1
                    if kind in ("ui_close", "turtle_clear"):
                        self.st.push("ui", payload)
            except Exception:
                pass
            return
        if "@@PYRA-INPUT@@" in line:
            return  # يُدار مباشرة عبر input()
        self.st.push(self.kind, line)

    def flush(self):
        if self.buf:
            self._emit(self.buf)
            self.buf = ""


# ───────────────────────── توجيه stdout لكل خيط ─────────────────────────
class _StreamRouter:
    """sys.stdout/stderr معزول لكل خيط.

    كان تشغيلان في نفس المفسّر يتشاركان sys.stdout فيختلط إخراج برنامج قديم
    ببرنامج جديد. الآن كل خيط يكتب في قناة تشغيله فقط.
    """
    def __init__(self, orig):
        self.orig = orig
        self._tls = threading.local()

    def set_writer(self, w):
        self._tls.w = w

    def get_writer(self):
        return getattr(self._tls, "w", None)

    def write(self, s):
        w = self.get_writer()
        try:
            if w is not None:
                return w.write(s)
            return self.orig.write(s)
        except Exception:
            return len(str(s))

    def flush(self):
        w = self.get_writer()
        try:
            if w is not None:
                w.flush()
            else:
                self.orig.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    def fileno(self):
        try:
            return self.orig.fileno()
        except Exception:
            raise OSError("pyra: no fileno")

    @property
    def encoding(self):
        return "utf-8"


OUT_ROUTER = _StreamRouter(sys.stdout)
ERR_ROUTER = _StreamRouter(sys.stderr)
sys.stdout = OUT_ROUTER
sys.stderr = ERR_ROUTER


# ───────────────────────── تشغيل الكود ─────────────────────────
def run_python(st, path, workspace=None):
    """تشغيل السكربت في خيط داخل نفس المفسّر."""
    import builtins

    def fake_input(prompt=""):
        if prompt:
            st.push("out", str(prompt))
        q = threading.Event()
        box = {}
        st.pending_input = (q, box)
        st.push("input", "")
        if not q.wait(600):
            st.pending_input = None
            raise EOFError("انتهت مهلة الإدخال")
        st.pending_input = None
        val = box.get("v", "")
        # الواجهة تعرض القيمة المُدخلة بنفسها؛ لا نكررها هنا
        return val

    def work():
        st.status = "running"
        tk_shim = None
        st.thread_id = threading.get_ident()
        run_ws = workspace or WS
        cwd_acquired = False
        old_cwd = None
        old_in = builtins.input
        OUT_ROUTER.set_writer(OutWriter(st, "out"))
        ERR_ROUTER.set_writer(OutWriter(st, "err"))
        builtins.input = fake_input

        # Avoid per-call Python sys.settrace overhead when PyThreadState_SetAsyncExc is available
        used_tracer = False
        if not _HAS_ASYNC_EXC:
            def _tracer(frame, event, arg):
                if event == "call" and st.stop_flag.is_set():
                    raise SystemExit
                return None
            try:
                sys.settrace(_tracer)
                used_tracer = True
            except Exception:
                pass
        # أحداث الواجهة (نقرات/أزرار) في TMP_DIR الداخلي السريع بدل مساحة التخزين الخارجية
        ev_dir = TMP_DIR if (TMP_DIR and os.path.isdir(TMP_DIR)) else WS
        st.ui_events = os.path.join(ev_dir, ".pyra_ui_%s.events" % st.rid)
        try:
            open(st.ui_events, "w").close()
            try:
                os.remove(st.ui_events + ".stop")
            except OSError:
                pass
        except Exception:
            st.ui_events = None
        os.environ["PYRA_UI_EVENTS"] = st.ui_events or ""
        # حقن شيمات tkinter/turtle/pygame (تثبيت مرة واحدة وتصفير فوري بين التشغيلات)
        _ensure_shims_ready(do_reset=True)
        tk_shim = sys.modules.get("shim_tk")
        g = {"__name__": "__main__", "__file__": path, "__builtins__": builtins}
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                src = f.read()
            code = compile(src, path, "exec")
            # اجعل الملفات النسبية (open("x.txt","w")) تُنشأ داخل مجلد المشروع
            script_dir = os.path.dirname(os.path.realpath(path))
            added_paths = []
            try:
                cwd_acquired = RUN_CWD_LOCK.acquire(timeout=120)
                if cwd_acquired:
                    old_cwd = os.getcwd()
                    os.chdir(run_ws)
                for sp in (script_dir, run_ws):
                    if sp and os.path.isdir(sp):
                        try:
                            sys.path.remove(sp)
                        except ValueError:
                            pass
                        sys.path.insert(0, sp)
                        added_paths.append(sp)
                _evict_ws_modules(run_ws, script_dir)
            except Exception as e:
                sys.stderr.write("[PyMo] cwd: %s\n" % e)
            if tk_shim is not None:
                tk_shim._begin_widget_batch()
            try:
                exec(code, g)
                st.status = "stopped" if st.stop_flag.is_set() else "done"
            except SystemExit:
                st.status = "stopped" if st.stop_flag.is_set() else "done"
            except EOFError as e:
                sys.stderr.write("\n[الإدخال] %s\n" % e)
                st.status = "error"
            except Exception:
                sys.stderr.write(traceback.format_exc())
                st.status = "error"
        except Exception:
            sys.stderr.write(traceback.format_exc())
            st.status = "error"
        finally:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            # أرسل الحمولة الأخيرة للواجهة (turtle/tk)
            try:
                if "shim_tk" in sys.modules and not st.stop_flag.is_set():
                    sys.modules["shim_tk"]._flush_turtle_now()
            except Exception:
                pass
            if tk_shim is not None:
                try:
                    tk_shim._end_widget_batch()
                except Exception:
                    pass
            if used_tracer:
                try:
                    sys.settrace(None)
                except Exception:
                    pass
            # نظّف ملفات أحداث الواجهة المؤقتة
            try:
                ev = getattr(st, "ui_events", None)
                if ev:
                    for q in (ev, ev + ".stop", ev + ".done"):
                        try:
                            os.remove(q)
                        except OSError:
                            pass
            except Exception:
                pass
            OUT_ROUTER.set_writer(None)
            ERR_ROUTER.set_writer(None)
            builtins.input = old_in
            if cwd_acquired:
                try:
                    if old_cwd:
                        os.chdir(old_cwd)
                except Exception:
                    pass
                try:
                    RUN_CWD_LOCK.release()
                except Exception:
                    pass
            st.thread_id = None
            st.finished = True

    threading.Thread(target=work, daemon=True).start()


# ───────────────────────── pip ─────────────────────────
# على أندرويد المدمج لا يوجد ملف python مستقل، لذا pip يعمل داخل العملية نفسها
# (نفس أسلوب Pydroid 3). الحزم الثنائية (wheels) تُثبّت من PyPI؛ الحزم التي
# تحتاج ترجمة C لن تنجح (لا compiler على الهاتف) — رسالة واضحة تظهر في السجل.
PIP_RUN = {"active": False, "lines": [], "done": True, "code": None}

_EMB_IMPORT_MAP = {
    "pillow": "PIL", "opencv-python": "cv2", "scikit-learn": "sklearn",
    "beautifulsoup4": "bs4", "python-dateutil": "dateutil", "pyyaml": "yaml",
    "python-docx": "docx", "python-pptx": "pptx", "pymupdf": "fitz",
    "psycopg2-binary": "psycopg2", "kafka-python": "kafka",
    "python-telegram-bot": "telegram", "discord.py": "discord", "yt-dlp": "yt_dlp",
    "pyzmq": "zmq", "python-socketio": "socketio",
    "google-api-python-client": "googleapiclient",
    "pandas-datareader": "pandas_datareader", "python-multipart": "multipart",
    "scikit-image": "skimage", "imageio-ffmpeg": "imageio_ffmpeg",
}


class _PipWriter:
    def __init__(self):
        self.buf = ""

    def write(self, s):
        self.buf += str(s)
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            PIP_RUN["lines"].append(line + "\n")
        return len(s)

    def flush(self):
        if self.buf:
            PIP_RUN["lines"].append(self.buf)
            self.buf = ""


def pip_install(pkgs, uninstall=False):
    if PIP_RUN["active"]:
        return None
    PIP_RUN.update({"active": True, "lines": [], "done": False, "code": None})
    sitepkg = os.path.join(BASE, "sitepkg")
    os.makedirs(sitepkg, exist_ok=True)

    def work():
        w = _PipWriter()
        OUT_ROUTER.set_writer(w)
        ERR_ROUTER.set_writer(w)
        rc = 1
        try:
            import importlib
            import tempfile
            # لا تستخدم /tmp على Android: pip ينشئ unpack/temp files هناك افتراضيًا.
            os.makedirs(TMP_DIR, exist_ok=True)
            os.makedirs(CACHE_DIR, exist_ok=True)
            os.environ["TMPDIR"] = TMP_DIR
            os.environ["TEMP"] = TMP_DIR
            os.environ["TMP"] = TMP_DIR
            os.environ["XDG_CACHE_HOME"] = CACHE_DIR
            tempfile.tempdir = TMP_DIR
            try:
                with tempfile.TemporaryDirectory(prefix="pymo-pip-"):
                    pass
            except Exception as e:
                PIP_RUN["lines"].append("مجلد pip المؤقت غير قابل للكتابة: %s\n" % e)
                return
            importlib.invalidate_caches()
            try:
                from pip._internal.cli.main import main as pip_main
            except ImportError:
                pip_main = None
            if pip_main is None:
                try:
                    import pyra_pip
                except ImportError:
                    PIP_RUN["lines"].append("pip غير مضمّن في هذه النسخة\n")
                    return
                sub_args = (["uninstall", "-y"] if uninstall else ["install", "--upgrade"]) + list(pkgs)
                rc = pyra_pip.run_cli(
                    sub_args,
                    sitepkg,
                    lambda _s, txt: PIP_RUN["lines"].append(txt),
                )
            else:
                if uninstall:
                    args = ["uninstall", "-y", "--no-input", "--disable-pip-version-check"] + list(pkgs)
                else:
                    args = ["install", "--no-input", "--disable-pip-version-check",
                            "--no-cache-dir", "--target", sitepkg,
                            # wheels أندرويد (numpy/pillow/…) — مصدر Chaquopy المجتمعي
                            "--extra-index-url", "https://ririv.github.io/py-extra-wheels/",
                            "--only-binary=:all:", "--upgrade"] + list(pkgs)
                try:
                    rc = pip_main(args) or 0
                except SystemExit as e:
                    rc = int(e.code or 0)
                except Exception as e:
                    PIP_RUN["lines"].append("خطأ: %s\n" % e)
                    rc = 1
            # اجعل الحزم الجديدة مرئية فورًا
            if sitepkg not in sys.path:
                sys.path.insert(0, sitepkg)
            importlib.invalidate_caches()
            if rc == 0 and not uninstall and pkgs:
                try:
                    base = re.split(r"[<>=!~ ]", str(pkgs[0]), 1)[0].strip()
                    mod = _EMB_IMPORT_MAP.get(base.lower(), base.replace("-", "_"))
                    m = importlib.import_module(mod)
                    cnt = len([x for x in dir(m)
                               if not x.startswith("_") or
                               (x.startswith("__") and x.endswith("__"))])
                    PIP_RUN["lines"].append(
                        "✓ استيراد ناجح: %s — %d أمرًا متاحًا للإكمال\n" % (mod, cnt))
                except Exception as e:
                    PIP_RUN["lines"].append(
                        "⚠ تم التثبيت لكن الاستيراد فشل: %s — قد لا تعمل هذه الحزمة على أندرويد\n" % e)
            if rc != 0 and not uninstall and any(
                re.split(r"[<>=!~ ]", str(p), 1)[0].strip().lower() == "pygame"
                for p in pkgs
            ):
                PIP_RUN["lines"].append(
                    "💡 ملاحظة: مكتبة pygame مدمجة بالفعل داخل PyMo وتعمل مباشرة بدون تثبيت عبر pip (بما فيها الهواتف 32-bit و64-bit)!\n"
                )
        finally:
            OUT_ROUTER.set_writer(None)
            ERR_ROUTER.set_writer(None)
            COMPLETE_CACHE.clear()      # أوامر الحزمة الجديدة تظهر فورًا
            MODULES_CACHE["names"] = None
            PIP_RUN["code"] = rc
            PIP_RUN["active"] = False
            PIP_RUN["done"] = True

    threading.Thread(target=work, daemon=True).start()
    return "job-embedded"


# ───────────────────────────── الوكيل الذكي (AI) ─────────────────────────────
AI_APPROVALS = pyra_ai.ApprovalManager()


def _ai_root(workspace):
    return _ws_path(workspace or WS, check_write=False)


def _ai_handlers(root):
    def run_handler(args):
        path, rel = pyra_ai.resolve_path(root, args["path"])
        rid = secrets.token_hex(6)
        st = RunState(rid)
        with RUNS_LK:
            RUNS[rid] = st
        run_python(st, path, workspace=root)
        output = []
        pos = 0
        deadline = time.time() + 12
        try:
            while time.time() < deadline:
                lines, pos, _ui_seq, _ui_type, _ui_raw, _ui_obj, status, finished = st.snapshot_raw(pos, -1)
                for line in lines:
                    if line.get("k") in ("out", "err", "sys"):
                        output.append(str(line.get("s") or ""))
                if finished:
                    break
                if st.pending_input:
                    output.append("\n[أُوقف التشغيل: البرنامج ينتظر إدخالًا]\n")
                    q, box = st.pending_input
                    box["v"] = ""
                    q.set()
                    st.stop_flag.set()
                    _force_stop_thread(st)
                time.sleep(0.08)
            if not st.finished:
                output.append("\n[انتهت مهلة تشغيل الوكيل]\n")
                st.stop_flag.set()
                _force_stop_thread(st)
                st.status = "stopped"
                st.finished = True
            return {"ok": st.status == "done", "status": st.status,
                    "path": rel, "output": "".join(output)[-16000:]}
        finally:
            with RUNS_LK:
                RUNS.pop(rid, None)

    def pip_handler(args, uninstall=False):
        packages = pyra_ai._packages([args["name"]] if uninstall else args.get("packages"))
        job = pip_install(packages, uninstall=uninstall)
        if job is None:
            return {"ok": False, "error": "عملية pip جارية بالفعل"}
        operation = ("pip uninstall " if uninstall else "pip install --upgrade ") + " ".join(packages)
        deadline = time.time() + 120
        while time.time() < deadline:
            if PIP_RUN["done"]:
                break
            time.sleep(0.2)
        lines = list(PIP_RUN["lines"][-500:])
        if not PIP_RUN["done"]:
            return {"ok": False, "operation": operation,
                    "error": "انتهت مهلة pip (120 ثانية)", "output": "".join(lines)[-16000:]}
        return {"ok": PIP_RUN["code"] == 0, "operation": operation,
                "returncode": PIP_RUN["code"], "output": "".join(lines)[-16000:]}

    return {
        "run_file": run_handler,
        "install_package": lambda args: pip_handler(args, uninstall=False),
        "uninstall_package": lambda args: pip_handler(args, uninstall=True),
    }


def _ai_execute(workspace, tool, args):
    root = _ai_root(workspace)
    return pyra_ai.execute_tool(root, tool, args, _ai_handlers(root))


def _skills_payload(d, method="GET"):
    workspace = d.get("workspace") or WS
    root = _ai_root(workspace)
    if method == "GET":
        return {"ok": True, "skills": pyra_features.list_skills(root)}, 200
    action = str(d.get("action") or "save").strip().lower()
    try:
        if action in ("delete", "remove"):
            result = pyra_features.delete_skill(root, str(d.get("id") or ""))
            return {"ok": True, **result}, 200
        if action == "import":
            value = d.get("skill")
            if value is None:
                value = d.get("content") if d.get("content") is not None else d
            skill = pyra_features.import_skill(root, value)
            return {"ok": True, "imported": True, "skill": skill}, 200
        skill = pyra_features.save_skill(root, d.get("skill") or d)
        return {"ok": True, "skill": skill}, 200
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": str(exc)}, 400


def _dependencies_payload(d):
    workspace = d.get("workspace") or WS
    root = _ai_root(workspace)
    code = d.get("code")
    name = str(d.get("name") or "").strip()
    if code is None and name:
        path, _rel = pyra_ai.resolve_path(root, name)
        if not os.path.isfile(path):
            raise ValueError("الملف غير موجود")
        if not name.lower().endswith(".py"):
            raise ValueError("يمكن فحص ملفات Python فقط")
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            code = handle.read()
    missing = pyra_features.find_missing_dependencies(str(code or ""), root)
    return {"ok": True, "workspace": str(workspace), "missing": missing, "count": len(missing)}


def _ai_models_payload(d):
    key = str(d.get("apiKey") or "")
    try:
        return pyra_ai.fetch_models(d.get("provider"), key, d.get("keyType") or "auto"), 200
    except pyra_ai.ProviderError as exc:
        error = str(exc).replace(key, "[redacted]") if key else str(exc)
        return {"ok": False, "error": error, "providerStatus": exc.status}, 502
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}, 400


def _ai_chat_payload(d):
    key = str(d.get("apiKey") or "")
    try:
        workspace = d.get("workspace") or WS
        root = _ai_root(workspace)
        files = pyra_ai.project_snapshot(root)
        context = ("المشروع المحدد: %s\nالملفات المتاحة حاليًا (استعمل الأدوات للقراءة):\n%s"
                   % (workspace, "\n".join("- " + f["path"] for f in files) or "(لا ملفات)"))
        skills = pyra_features.skill_context(root)
        if skills:
            context += "\n\nالمهارات المفعّلة في المشروع (تعليمات، لا كود تنفيذ):\n" + skills
        message = pyra_ai.call_provider(d.get("provider"), d.get("model"), key,
                                        d.get("messages") or [], context)
        return {"ok": True, "message": message}, 200
    except pyra_ai.ProviderError as exc:
        error = str(exc).replace(key, "[redacted]") if key else str(exc)
        return {"ok": False, "error": error, "providerStatus": exc.status}, 502
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}, 400


def _ai_tool_payload(d):
    workspace = d.get("workspace") or WS
    tool = str(d.get("tool") or "")
    args = d.get("args") or {}
    try:
        root = _ai_root(workspace)
        pyra_ai.validate_tool(root, tool, args)
        if tool in pyra_ai.SENSITIVE_TOOLS:
            approval_id = AI_APPROVALS.create(workspace, tool, args)
            return {"ok": True, "approval_required": True, "approval_id": approval_id,
                    "operation": pyra_ai.operation_description(tool, args) + " — المشروع: " + str(workspace)}, 200
        return _ai_execute(workspace, tool, args), 200
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}, 400


def _ai_approve_payload(d):
    confirmed = d.get("confirmed") is True
    entry = AI_APPROVALS.consume(d.get("approval_id"), confirmed)
    if not entry:
        return {"ok": False, "error": "موافقة غير صالحة أو منتهية"}, 400
    if not confirmed:
        return {"ok": False, "cancelled": True,
                "error": "ألغى المستخدم العملية؛ لم يتم تنفيذها"}, 200
    item = entry["item"]
    try:
        return _ai_execute(item["workspace"], item["tool"], item["args"]), 200
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}, 400


# ───────────────────────── فحص الأخطاء الفوري (Lint) ─────────────────────────
def _lint_translate_msg(msg, is_indent):
    m = (msg or "").strip()
    low = m.lower()
    if "expected ':'" in low:
        return "ينقص نقطتان رأسيتان (:) في نهاية السطر"
    if "unexpected indent" in low:
        return "مسافة بادئة غير متوقعة في بداية السطر"
    if "expected an indented block" in low:
        return "مطلوب مسافة بادئة (4 مسافات) بعد هذا السطر"
    if "unindent does not match" in low:
        return "المسافة البادئة لا تطابق أي مستوى سابق"
    if "inconsistent use of tabs and spaces" in low:
        return "خلط بين Tab والمسافات في المسافة البادئة"
    if "unterminated string" in low:
        return "نص غير مغلق (علامة تنصيص ناقصة)"
    if "was never closed" in low:
        return "قوس غير مغلق"
    if "unmatched" in low:
        return "قوس إغلاق زائد لا يقابله فتح"
    if "invalid syntax" in low:
        return "صياغة غير صحيحة في الكود"
    if is_indent:
        return "خطأ في المسافة البادئة: " + m
    return m or "خطأ في الصياغة"


def _lint_error_span(line_text, col, end_col, is_indent):
    n = len(line_text)
    if is_indent:
        ws = len(line_text) - len(line_text.lstrip(" \t"))
        if ws > 0:
            return (0, ws)
        return (0, max(1, min(n, 4)))
    c = max(0, min(col, max(0, n - 1))) if n > 0 else 0
    if end_col is not None and end_col > c:
        return (c, min(n, end_col))
    if n > 0:
        m = re.match(r"[A-Za-z_]\w*|\S+", line_text[c:])
        if m:
            return (c, min(n, c + len(m.group(0))))
    return (c, min(max(n, 1), c + 1))


def _lint_collect_targets(node, target_set):
    if isinstance(node, ast.Name):
        target_set.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            _lint_collect_targets(elt, target_set)
    elif isinstance(node, ast.Starred):
        _lint_collect_targets(node.value, target_set)


def _lint_find_undefined(tree):
    import builtins as _bi
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(a.name == "*" for a in node.names):
                return []
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("exec", "eval"):
            return []

    builtin_names = set(dir(_bi)) | {
        "__name__", "__file__", "__doc__", "__package__", "__spec__",
        "__loader__", "__cached__", "__builtins__",
    }
    warnings = []

    def gather_locals(stmts):
        names = set()
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(st.name)
            elif isinstance(st, ast.Import):
                for a in st.names:
                    names.add(a.asname or a.name.split(".")[0])
            elif isinstance(st, ast.ImportFrom):
                for a in st.names:
                    names.add(a.asname or a.name)
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    _lint_collect_targets(t, names)
            elif isinstance(st, ast.AnnAssign):
                _lint_collect_targets(st.target, names)
            elif isinstance(st, ast.AugAssign):
                _lint_collect_targets(st.target, names)
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                _lint_collect_targets(st.target, names)
                names |= gather_locals(st.body) | gather_locals(st.orelse)
            elif isinstance(st, (ast.While, ast.If)):
                names |= gather_locals(st.body) | gather_locals(st.orelse)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                for item in st.items:
                    if item.optional_vars:
                        _lint_collect_targets(item.optional_vars, names)
                names |= gather_locals(st.body)
            elif isinstance(st, ast.Try):
                names |= gather_locals(st.body) | gather_locals(st.orelse) | gather_locals(st.finalbody)
                for h in st.handlers:
                    if h.name:
                        names.add(h.name)
                    names |= gather_locals(h.body)
            elif isinstance(st, (ast.Global, ast.Nonlocal)):
                names.update(st.names)
            elif isinstance(st, ast.NamedExpr):
                _lint_collect_targets(st.target, names)
            elif hasattr(ast, "Match") and isinstance(st, ast.Match):
                for case in st.cases:
                    for sub in ast.walk(case.pattern):
                        if hasattr(ast, "MatchAs") and isinstance(sub, ast.MatchAs) and sub.name:
                            names.add(sub.name)
                        elif hasattr(ast, "MatchStar") and isinstance(sub, ast.MatchStar) and sub.name:
                            names.add(sub.name)
                        elif hasattr(ast, "MatchMapping") and isinstance(sub, ast.MatchMapping) and sub.rest:
                            names.add(sub.rest)
                    names |= gather_locals(case.body)
            for sub in ast.walk(st):
                if isinstance(sub, ast.NamedExpr):
                    _lint_collect_targets(sub.target, names)
        return names

    def check_expr(node, visible):
        if node is None or len(warnings) >= 12:
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in visible and node.id not in builtin_names:
                line_idx = max(0, (node.lineno or 1) - 1)
                col_idx = max(0, node.col_offset or 0)
                end_idx = getattr(node, "end_col_offset", None) or (col_idx + len(node.id))
                warnings.append({
                    "line": line_idx,
                    "col": col_idx,
                    "endCol": end_idx,
                    "kind": "warning",
                    "msg": f"الاسم «{node.id}» غير معرّف",
                    "text": node.id,
                })
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            comp_scope = set(visible)
            for gen in node.generators:
                check_expr(gen.iter, comp_scope)
                _lint_collect_targets(gen.target, comp_scope)
                for ifc in gen.ifs:
                    check_expr(ifc, comp_scope)
            if isinstance(node, ast.DictComp):
                check_expr(node.key, comp_scope)
                check_expr(node.value, comp_scope)
            else:
                check_expr(node.elt, comp_scope)
            return
        if isinstance(node, ast.Lambda):
            lscope = set(visible)
            for dv in node.args.defaults:
                check_expr(dv, visible)
            for dv in node.args.kw_defaults:
                check_expr(dv, visible)
            for a in (getattr(node.args, "posonlyargs", []) + node.args.args + node.args.kwonlyargs):
                lscope.add(a.arg)
            if node.args.vararg:
                lscope.add(node.args.vararg.arg)
            if node.args.kwarg:
                lscope.add(node.args.kwarg.arg)
            check_expr(node.body, lscope)
            return
        for child in ast.iter_child_nodes(node):
            check_expr(child, visible)

    def check_stmts(stmts, outer_visible):
        local = gather_locals(stmts)
        visible = outer_visible | local
        for st in stmts:
            if len(warnings) >= 12:
                return
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in st.decorator_list:
                    check_expr(dec, visible)
                for dv in st.args.defaults:
                    check_expr(dv, visible)
                for dv in st.args.kw_defaults:
                    check_expr(dv, visible)
                fscope = set(visible)
                for a in (getattr(st.args, "posonlyargs", []) + st.args.args + st.args.kwonlyargs):
                    fscope.add(a.arg)
                if st.args.vararg:
                    fscope.add(st.args.vararg.arg)
                if st.args.kwarg:
                    fscope.add(st.args.kwarg.arg)
                check_stmts(st.body, fscope)
            elif isinstance(st, ast.ClassDef):
                for dec in st.decorator_list:
                    check_expr(dec, visible)
                for b in st.bases:
                    check_expr(b, visible)
                for kw in st.keywords:
                    check_expr(kw.value, visible)
                check_stmts(st.body, visible)
            elif isinstance(st, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Pass, ast.Break, ast.Continue)):
                continue
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                check_expr(st.iter, visible)
                check_stmts(st.body, visible)
                check_stmts(st.orelse, visible)
            elif isinstance(st, ast.While):
                check_expr(st.test, visible)
                check_stmts(st.body, visible)
                check_stmts(st.orelse, visible)
            elif isinstance(st, ast.If):
                check_expr(st.test, visible)
                check_stmts(st.body, visible)
                check_stmts(st.orelse, visible)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                for item in st.items:
                    check_expr(item.context_expr, visible)
                check_stmts(st.body, visible)
            elif isinstance(st, ast.Try):
                check_stmts(st.body, visible)
                for h in st.handlers:
                    check_expr(h.type, visible)
                    hscope = set(visible)
                    if h.name:
                        hscope.add(h.name)
                    check_stmts(h.body, hscope)
                check_stmts(st.orelse, visible)
                check_stmts(st.finalbody, visible)
            else:
                for child in ast.iter_child_nodes(st):
                    check_expr(child, visible)

    check_stmts(tree.body, set())
    return warnings


# ───────────────────────── الطرفية التفاعلية (الأوامر) ─────────────────────────
SHELL_JOBS = {}
SHELL_JOBS_LK = threading.Lock()


class _ShellWriter:
    def __init__(self, job, stream="out"):
        self.job = job
        self.stream = stream
        self.buf = ""

    def write(self, s):
        txt = str(s)
        if not txt:
            return 0
        self.buf += txt
        if "\n" in self.buf or len(self.buf) >= 256:
            self.flush()
        return len(txt)

    def flush(self):
        if self.buf:
            with SHELL_JOBS_LK:
                self.job["entries"].append({"stream": self.stream, "text": self.buf})
            self.buf = ""


def _shell_resolve_cwd(ws_root, current_cwd, raw_target):
    ws_real = os.path.realpath(ws_root)
    cur_real = os.path.realpath(current_cwd)
    if not (cur_real == ws_real or cur_real.startswith(ws_real + os.sep)):
        cur_real = ws_real
    t = (raw_target or ".").strip()
    if t in ("", "."):
        return cur_real
    if t in ("~", "/"):
        return ws_real
    cand = os.path.realpath(os.path.join(cur_real, t))
    if not (cand == ws_real or cand.startswith(ws_real + os.sep)):
        raise ValueError("لا يمكن الخروج خارج مجلد المشروع")
    return cand


def _shell_cwd_label(ws_root, cwd_dir):
    ws_real = os.path.realpath(ws_root)
    cur_real = os.path.realpath(cwd_dir)
    base = _ws_rel(ws_real)
    rel = os.path.relpath(cur_real, ws_real).replace(os.sep, "/")
    return base if rel in (".", "") else f"{base}/{rel}"


def _shell_exec_pip(args, push):
    import importlib
    sitepkg = os.path.join(BASE, "sitepkg")
    os.makedirs(sitepkg, exist_ok=True)
    os.makedirs(TMP_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    os.environ["TMPDIR"] = TMP_DIR
    os.environ["TEMP"] = TMP_DIR
    os.environ["TMP"] = TMP_DIR
    os.environ["XDG_CACHE_HOME"] = CACHE_DIR
    try:
        from pip._internal.cli.main import main as pip_main
    except ImportError:
        try:
            import pyra_pip
        except ImportError:
            push("err", "أداة pip غير مضمّنة في هذه النسخة\n")
            return 1
        rc = pyra_pip.run_cli(list(args), sitepkg, push)
        if sitepkg not in sys.path:
            sys.path.insert(0, sitepkg)
        importlib.invalidate_caches()
        COMPLETE_CACHE.clear()
        MODULES_CACHE["names"] = None
        if rc != 0 and any(a.lower().split("==")[0] == "pygame" for a in args):
            push("sys", "💡 ملاحظة: مكتبة pygame مدمجة بالفعل داخل PyMo وتعمل مباشرة بدون تثبيت عبر pip (بما فيها الهواتف 32-bit و64-bit)!\n")
        return rc
    sub = args[0].lower() if args else ""
    if sub in ("--version", "-V"):
        try:
            import pip as _pip_mod
            ver = getattr(_pip_mod, "__version__", "?")
        except Exception:
            ver = "?"
        push("out", f"pip {ver} (PyMo embedded Python {sys.version.split()[0]})\n")
        return 0
    if sub == "install":
        final_args = list(args)
        if "--target" not in final_args and "-t" not in final_args:
            final_args.extend(["--target", sitepkg])
        if "--no-input" not in final_args:
            final_args.append("--no-input")
        if "--disable-pip-version-check" not in final_args:
            final_args.append("--disable-pip-version-check")
        if "--no-cache-dir" not in final_args:
            final_args.append("--no-cache-dir")
        if "--only-binary" not in " ".join(final_args) and "--only-binary=:all:" not in final_args:
            final_args.append("--only-binary=:all:")
        if "--extra-index-url" not in final_args:
            final_args.extend(["--extra-index-url", "https://ririv.github.io/py-extra-wheels/"])
    else:
        final_args = list(args)
    rc = 1
    try:
        rc = pip_main(final_args) or 0
    except SystemExit as e:
        rc = int(e.code or 0)
    except Exception as e:
        push("err", f"خطأ pip: {e}\n")
        rc = 1
    if sitepkg not in sys.path:
        sys.path.insert(0, sitepkg)
    importlib.invalidate_caches()
    COMPLETE_CACHE.clear()
    MODULES_CACHE["names"] = None
    if rc != 0 and any(a.lower().split("==")[0] == "pygame" for a in args):
        push("sys", "💡 ملاحظة: مكتبة pygame مدمجة بالفعل داخل PyMo وتعمل مباشرة بدون تثبيت عبر pip (بما فيها الهواتف 32-bit و64-bit)!\n")
    return rc


def _shell_run(ws_root, cwd_dir, raw_cmd):
    cmd = (raw_cmd or "").strip()
    rel = os.path.relpath(cwd_dir, ws_root).replace(os.sep, "/")
    if rel in ("", "."):
        rel = "."
    label = _shell_cwd_label(ws_root, cwd_dir)
    if not cmd:
        return {"ok": True, "builtin": "empty", "cwd": rel, "cwdLabel": label}
    if cmd in ("clear", "cls"):
        return {"ok": True, "builtin": "clear", "cwd": rel, "cwdLabel": label}
    if cmd == "cd" or cmd.startswith("cd "):
        arg = cmd[2:].strip()
        if (arg.startswith('"') and arg.endswith('"')) or (arg.startswith("'") and arg.endswith("'")):
            arg = arg[1:-1]
        next_cwd = _shell_resolve_cwd(ws_root, cwd_dir, arg or "~")
        if not os.path.isdir(next_cwd):
            raise ValueError(f"المجلد غير موجود: {arg}")
        nrel = os.path.relpath(next_cwd, ws_root).replace(os.sep, "/")
        if nrel in ("", "."):
            nrel = "."
        return {"ok": True, "builtin": "cd", "cwd": nrel, "cwdLabel": _shell_cwd_label(ws_root, next_cwd)}

    job_id = secrets.token_hex(8)
    job = {
        "entries": [],
        "done": False,
        "code": None,
        "stopped": False,
        "cwd": cwd_dir,
        "thread_id": None,
    }
    with SHELL_JOBS_LK:
        if len(SHELL_JOBS) > 40:
            done_keys = [k for k, v in SHELL_JOBS.items() if v.get("done")][:20]
            for k in done_keys:
                SHELL_JOBS.pop(k, None)
        SHELL_JOBS[job_id] = job

    def push(stream, text):
        if not text:
            return
        with SHELL_JOBS_LK:
            job["entries"].append({"stream": stream, "text": text})

    def work():
        job["thread_id"] = threading.get_ident()
        rc = 0
        try:
            try:
                tokens = shlex.split(cmd)
            except ValueError as e:
                push("err", f"صياغة أمر غير صالحة: {e}\n")
                rc = 2
                return
            if not tokens:
                return
            head = tokens[0]
            rest = tokens[1:]
            if head == "pwd":
                push("out", cwd_dir + "\n")
            elif head in ("ls", "dir"):
                target = cwd_dir
                for a in rest:
                    if not a.startswith("-"):
                        target = _shell_resolve_cwd(ws_root, cwd_dir, a)
                        break
                items = sorted(os.listdir(target))
                if not items:
                    push("out", "(المجلد فارغ)\n")
                else:
                    lines = []
                    for nm in items:
                        if nm.startswith("."):
                            continue
                        fp = os.path.join(target, nm)
                        lines.append(nm + "/" if os.path.isdir(fp) else nm)
                    push("out", "\n".join(lines) + "\n" if lines else "(لا ملفات ظاهرة)\n")
            elif head == "echo":
                push("out", " ".join(rest) + "\n")
            elif head == "cat":
                if not rest:
                    push("err", "الاستخدام: cat <اسم_الملف>\n")
                    rc = 1
                else:
                    fp = _shell_resolve_cwd(ws_root, cwd_dir, rest[0])
                    if not os.path.isfile(fp):
                        push("err", f"الملف غير موجود: {rest[0]}\n")
                        rc = 1
                    else:
                        with open(fp, "r", encoding="utf-8", errors="replace") as f:
                            push("out", f.read(65536))
            elif head == "mkdir":
                if not rest:
                    push("err", "الاستخدام: mkdir <اسم_المجلد>\n")
                    rc = 1
                else:
                    fp = _shell_resolve_cwd(ws_root, cwd_dir, rest[-1])
                    os.makedirs(fp, exist_ok=True)
            elif head == "touch":
                if not rest:
                    push("err", "الاستخدام: touch <اسم_الملف>\n")
                    rc = 1
                else:
                    fp = _shell_resolve_cwd(ws_root, cwd_dir, rest[-1])
                    open(fp, "a", encoding="utf-8").close()
            elif head == "rm":
                targets = [a for a in rest if not a.startswith("-")]
                if not targets:
                    push("err", "الاستخدام: rm <اسم_الملف>\n")
                    rc = 1
                else:
                    for tg in targets:
                        fp = _shell_resolve_cwd(ws_root, cwd_dir, tg)
                        if os.path.isdir(fp):
                            shutil.rmtree(fp)
                        elif os.path.isfile(fp):
                            os.remove(fp)
                        else:
                            push("err", f"غير موجود: {tg}\n")
                            rc = 1
            elif head in ("help", "?"):
                push("out",
                     "الأوامر المتاحة في طرفية PyMo المدمجة:\n"
                     "  python --version          عرض إصدار بايثون\n"
                     "  python script.py          تشغيل ملف بايثون\n"
                     '  python -c "print(1+1)"   تنفيذ كود بايثون سريع\n'
                     "  pip --version             عرض إصدار pip\n"
                     "  pip list                  عرض الحزم المثبتة\n"
                     "  pip install <pkg>         تثبيت حزمة (wheels)\n"
                     "  ls / pwd / cd / cat / mkdir / touch / rm / clear\n")
            elif head in ("pip", "pip3"):
                ow = _ShellWriter(job, "out")
                ew = _ShellWriter(job, "err")
                OUT_ROUTER.set_writer(ow)
                ERR_ROUTER.set_writer(ew)
                try:
                    rc = _shell_exec_pip(rest, push)
                finally:
                    ow.flush()
                    ew.flush()
                    OUT_ROUTER.set_writer(None)
                    ERR_ROUTER.set_writer(None)
            elif head in ("python", "python3"):
                if not rest or rest[0] in ("--version", "-V"):
                    push("out", f"Python {sys.version.split()[0]} (PyMo Android)\n")
                elif rest[0] == "-m" and len(rest) >= 2 and rest[1] == "pip":
                    ow = _ShellWriter(job, "out")
                    ew = _ShellWriter(job, "err")
                    OUT_ROUTER.set_writer(ow)
                    ERR_ROUTER.set_writer(ew)
                    try:
                        rc = _shell_exec_pip(rest[2:], push)
                    finally:
                        ow.flush()
                        ew.flush()
                        OUT_ROUTER.set_writer(None)
                        ERR_ROUTER.set_writer(None)
                elif rest[0] == "-c" and len(rest) >= 2:
                    ow = _ShellWriter(job, "out")
                    ew = _ShellWriter(job, "err")
                    OUT_ROUTER.set_writer(ow)
                    ERR_ROUTER.set_writer(ew)
                    old_cwd = None
                    acq = RUN_CWD_LOCK.acquire(timeout=30)
                    try:
                        if acq:
                            old_cwd = os.getcwd()
                            os.chdir(cwd_dir)
                        _ensure_shims_ready(do_reset=False)
                        if cwd_dir not in sys.path:
                            sys.path.insert(0, cwd_dir)
                        _evict_ws_modules(ws_root, cwd_dir)
                        exec(compile(rest[1], "<terminal>", "exec"), {"__name__": "__main__"})
                    except SystemExit as e:
                        rc = int(e.code) if isinstance(e.code, int) else 0
                    except Exception:
                        push("err", traceback.format_exc())
                        rc = 1
                    finally:
                        ow.flush()
                        ew.flush()
                        OUT_ROUTER.set_writer(None)
                        ERR_ROUTER.set_writer(None)
                        if acq:
                            if old_cwd:
                                try:
                                    os.chdir(old_cwd)
                                except Exception:
                                    pass
                            RUN_CWD_LOCK.release()
                else:
                    script_fp = _shell_resolve_cwd(ws_root, cwd_dir, rest[0])
                    if not os.path.isfile(script_fp):
                        push("err", f"الملف غير موجود: {rest[0]}\n")
                        rc = 2
                    else:
                        ow = _ShellWriter(job, "out")
                        ew = _ShellWriter(job, "err")
                        OUT_ROUTER.set_writer(ow)
                        ERR_ROUTER.set_writer(ew)
                        old_cwd = None
                        old_argv = sys.argv[:]
                        acq = RUN_CWD_LOCK.acquire(timeout=30)
                        try:
                            if acq:
                                old_cwd = os.getcwd()
                                os.chdir(cwd_dir)
                            _ensure_shims_ready(do_reset=False)
                            script_dir = os.path.dirname(os.path.realpath(script_fp))
                            for sp in (ws_root, cwd_dir, script_dir):
                                if sp and os.path.isdir(sp):
                                    try:
                                        sys.path.remove(sp)
                                    except ValueError:
                                        pass
                                    sys.path.insert(0, sp)
                            _evict_ws_modules(ws_root, script_dir)
                            sys.argv = [script_fp] + rest[1:]
                            with open(script_fp, "r", encoding="utf-8", errors="replace") as f:
                                code_s = f.read()
                            exec(compile(code_s, script_fp, "exec"), {"__name__": "__main__", "__file__": script_fp})
                        except SystemExit as e:
                            rc = int(e.code) if isinstance(e.code, int) else 0
                        except Exception:
                            push("err", traceback.format_exc())
                            rc = 1
                        finally:
                            sys.argv = old_argv
                            ow.flush()
                            ew.flush()
                            OUT_ROUTER.set_writer(None)
                            ERR_ROUTER.set_writer(None)
                            if acq:
                                if old_cwd:
                                    try:
                                        os.chdir(old_cwd)
                                    except Exception:
                                        pass
                                RUN_CWD_LOCK.release()
            else:
                push("err", f"الأمر «{head}» غير مدعوم هنا — اكتب help لعرض الأوامر المتاحة\n")
                rc = 127
        except ValueError as e:
            push("err", str(e) + "\n")
            rc = 1
        except Exception:
            push("err", traceback.format_exc())
            rc = 1
        finally:
            job["code"] = rc
            job["done"] = True
            job["thread_id"] = None

    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "job": job_id, "cwd": rel, "cwdLabel": label}


# ───────────────────────── HTTP ─────────────────────────
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 30

    def log_message(self, *a):
        pass

    # ── أدوات رد ──
    def send_raw_json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def send_json(self, obj, code=200):
        self.send_raw_json(json_bytes(obj), code)

    def send_file(self, path, ctype=None):
        if not os.path.isfile(path):
            self.send_json({"ok": False, "error": "غير موجود"}, 404)
            return
        with open(path, "rb") as f:
            data = f.read()
        import mimetypes
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def check_token(self):
        """حماية بسيطة: كل POST/PUT/DELETE يجب أن يحمل الرمز."""
        return self.headers.get("X-Pyra-Token") == TOKEN

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    # ── GET ──
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path
        q = urllib.parse.parse_qs(u.query)
        try:
            if p == "/":
                return self.send_file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
            if p.startswith("/static/"):
                rel = p[len("/static/"):]
                fp = os.path.realpath(os.path.join(WEB, rel))
                if not fp.startswith(os.path.realpath(WEB)):
                    return self.send_json({"ok": False}, 400)
                return self.send_file(fp)
            if p == "/api/pyra-token":
                return self.send_json({"ok": True, "token": TOKEN})
            if p == "/api/ai/providers":
                return self.send_json({"ok": True, "providers": pyra_ai.provider_public_config()})
            if p == "/api/skills":
                try:
                    workspace = (q.get("workspace") or [WS])[0]
                    payload, status = _skills_payload({"workspace": workspace}, "GET")
                    return self.send_json(payload, status)
                except (ValueError, TypeError, OSError) as exc:
                    return self.send_json({"ok": False, "error": str(exc)}, 400)
            if p == "/api/env":
                return self.send_json({
                    "ok": True,
                    "python": sys.version.split()[0],
                    "executable": "built-in CPython (Android)",
                    "platform": "android",
                    "auth": False,
                    "has_display": False,
                    "has_xvfb": False,
                    "embedded": True,
                    "workspace_default": "my_workspace",
                    "run_timeout": 600,
                })
            if p == "/api/workspaces":
                _seed_ws(WS_ROOT)
                items = []
                try:
                    root_files = sum(1 for e in os.scandir(WS_ROOT)
                                     if e.is_file() and not e.name.startswith("."))
                except Exception:
                    root_files = 0
                items.append({"name": "my_workspace", "path": WS_ROOT,
                              "files": root_files, "root": True})
                for name in sorted(os.listdir(WS_ROOT), key=str.lower):
                    q = os.path.join(WS_ROOT, name)
                    if not os.path.isdir(q) or name.startswith("."):
                        continue
                    try:
                        cnt = sum(1 for e in os.scandir(q)
                                  if e.is_file() and not e.name.startswith("."))
                    except Exception:
                        cnt = 0
                    items.append({"name": name, "path": q, "files": cnt})
                ws_real = os.path.realpath(WS)
                root_real = os.path.realpath(WS_ROOT)
                custom = not (ws_real == root_real or ws_real.startswith(root_real + os.sep))
                return self.send_json({"ok": True, "root": WS_ROOT,
                                       "default": "my_workspace",
                                       "default_path": WS_ROOT,
                                       "current": WS,
                                       "current_path": WS,
                                       "custom": custom,
                                       "workspaces": items})
            if p == "/api/files":
                fs = []
                skip_dirs = {".git", ".venv", "venv", "__pycache__", "sitepkg",
                             "node_modules", ".mypy_cache"}
                for current, dirs, files in os.walk(WS, followlinks=False):
                    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in skip_dirs
                                     and not os.path.islink(os.path.join(current, d)))
                    for name in sorted(files):
                        if name.startswith("."):
                            continue
                        fp = os.path.join(current, name)
                        if os.path.islink(fp) or not os.path.isfile(fp):
                            continue
                        rel = os.path.relpath(fp, WS).replace(os.sep, "/")
                        try:
                            fs.append({"name": rel, "size": os.path.getsize(fp),
                                       "mtime": int(os.path.getmtime(fp) * 1000)})
                        except OSError:
                            continue
                fs.sort(key=lambda item: item["name"].lower())
                return self.send_json({"ok": True, "workspace": _ws_rel(WS),
                                       "path": WS, "files": fs})
            if p == "/api/file":
                try:
                    name = (q.get("name") or [""])[0]
                    fp = safe_ws(name)
                    if not os.path.isfile(fp):
                        return self.send_json({"ok": False, "error": "غير موجود"}, 404)
                    if os.path.getsize(fp) > pyra_ai.MAX_FILE_BYTES:
                        return self.send_json({"ok": False, "error": "الملف كبير جدًا"}, 413)
                    with open(fp, "r", encoding="utf-8", errors="replace") as f:
                        return self.send_json({"ok": True, "content": f.read()})
                except (ValueError, OSError) as exc:
                    return self.send_json({"ok": False, "error": str(exc)}, 400)
            if p.startswith("/api/run/") and p.endswith("/poll"):
                rid = p.split("/")[3]
                st = RUNS.get(rid)
                if not st:
                    return self.send_json({"ok": False}, 404)
                pos = int((q.get("pos") or ["0"])[0])
                try:
                    uiseq = int((q.get("uiseq") or ["-1"])[0])
                except Exception:
                    uiseq = -1
                lines, npos, ui_seq, ui_type, ui_raw, ui_obj, st_status, st_finished = st.snapshot_raw(pos, uiseq)
                # مسار فروقات pygame: كل إطار يُرسل صغيرًا بدل لقطة مدمجة كاملة (سرعة الهاتف)
                pg_frames = None
                if ui_type == "pygame" and uiseq >= 0 and not st_finished:
                    pg_frames = st.ui_frames_since(uiseq)
                if pg_frames is not None:
                    raw_frames = b",".join(s.encode("utf-8") for s in pg_frames)
                    base = json_bytes({
                        "ok": True, "lines": lines, "pos": npos,
                        "status": st_status, "finished": st_finished,
                        "ui_seq": ui_seq, "ui_type": ui_type,
                    })
                    return self.send_raw_json(
                        base[:-1] + b',"ui_frames":[' + raw_frames + b']}')
                if ui_raw is not None:
                    base = json_bytes({
                        "ok": True, "lines": lines, "pos": npos,
                        "status": st_status, "finished": st_finished,
                        "ui_seq": ui_seq, "ui_type": ui_type,
                    })
                    return self.send_raw_json(base[:-1] + b',"ui":' + ui_raw + b'}')
                resp = {
                    "ok": True, "lines": lines, "pos": npos,
                    "status": st_status, "finished": st_finished,
                    "ui_seq": ui_seq, "ui_type": ui_type,
                }
                if ui_obj is not None:
                    resp["ui"] = ui_obj
                return self.send_json(resp)
            if p == "/api/modules":
                if MODULES_CACHE["names"] is None:
                    names = set(getattr(sys, "stdlib_module_names", ()))
                    try:
                        import pkgutil
                        for mm in pkgutil.iter_modules():
                            names.add(mm.name)
                    except Exception:
                        pass
                    for extra in (
                        "turtle", "tkinter", "pygame",
                        "pygame.display", "pygame.draw", "pygame.event", "pygame.key",
                        "pygame.mouse", "pygame.font", "pygame.time", "pygame.image",
                        "pygame.transform", "pygame.sprite", "pygame.mixer", "pygame.math",
                        "pygame.mask", "pygame.gfxdraw", "pygame.locals", "pygame.constants",
                        "pygame.version", "pygame.joystick", "pygame.cursors", "pygame.scrap",
                    ):
                        names.add(extra)
                    MODULES_CACHE["names"] = sorted(names, key=str.lower)
                ws_root = _resolve_req_ws(q)
                wsc = _get_ws_complete()
                ws_mods = []
                if ws_root:
                    ws_mods = wsc.list_ws_modules(ws_root) if wsc else _fallback_list_ws_modules(ws_root)
                if not ws_mods and WS and WS != ws_root:
                    ws_mods = wsc.list_ws_modules(WS) if wsc else _fallback_list_ws_modules(WS)
                merged = sorted(set(MODULES_CACHE["names"]) | set(ws_mods), key=str.lower)
                return self.send_json({"ok": True, "modules": merged, "workspace_modules": ws_mods})
            if p == "/api/imports":
                names = (q.get("modules") or [""])[0]
                ws_root = _resolve_req_ws(q)
                wsc = _get_ws_complete()
                ws_roots = [r for r in (ws_root, WS) if r]
                out = {}
                for raw in [x.strip() for x in names.split(",") if x.strip()][:40]:
                    valid = wsc.is_valid_module_name(raw) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w.]*", raw))
                    if not valid:
                        continue
                    top = raw.split(".")[0]
                    if top in pyra_features.SHIM_MODULES or top in ("builtins", "__future__"):
                        out[raw] = {"installed": True, "stdlib": True, "error": None}
                        continue
                    is_local = False
                    for wr in ws_roots:
                        if wsc and (wsc.is_ws_module(wr, raw) or wsc.is_ws_module(wr, top)):
                            is_local = True
                            break
                        if _fallback_is_ws_module(wr, raw) or _fallback_is_ws_module(wr, top):
                            is_local = True
                            break
                    if is_local:
                        out[raw] = {"installed": True, "stdlib": False, "local": True, "error": None}
                        continue
                    stdlib = top in getattr(sys, "stdlib_module_names", ())
                    try:
                        import importlib.util
                        spec = importlib.util.find_spec(top)
                        installed = spec is not None
                        err = None
                    except Exception as e:
                        installed = False
                        err = str(e) or e.__class__.__name__
                    out[raw] = {"installed": installed, "stdlib": stdlib, "error": err}
                return self.send_json({"ok": True, "modules": out})
            if p == "/api/signature":
                mod = (q.get("module") or ["builtins"])[0].strip() or "builtins"
                nm = (q.get("name") or [""])[0].strip()
                ws_root = _resolve_req_ws(q)
                wsc = _get_ws_complete()
                mod_ok = wsc.is_valid_module_name(mod) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w.]*", mod))
                nm_ok = (bool(nm) and wsc.is_valid_attr_path(nm)) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w.]*", nm))
                if not mod_ok or not nm_ok:
                    return self.send_json({"ok": False, "error": "اسم غير صالح"}, 400)
                if wsc and ws_root and mod != "builtins":
                    ws_found, ws_payload = wsc.ws_symbol_signature(ws_root, mod, nm)
                    if ws_found:
                        return self.send_json({"ok": True, **(ws_payload or {"module": mod, "name": nm, "signatures": [], "doc": ""})})
                key = (mod, nm)
                if key in SIG_CACHE:
                    return self.send_json({"ok": True, **SIG_CACHE[key]})
                special = None
                if mod in ("tkinter", "Tkinter"):
                    try:
                        import shim_tk
                        special = shim_tk.signature_info(mod, nm)
                    except Exception:
                        special = None
                if special:
                    payload = {"module": mod, "name": nm, **special}
                    SIG_CACHE[key] = payload
                    return self.send_json({"ok": True, **payload})
                try:
                    if mod == "builtins":
                        import builtins as o
                    elif mod in ("turtle", "tkinter", "Tkinter"):
                        import shim_tk as o
                    elif mod == "pygame" or mod.startswith("pygame."):
                        import shim_pygame
                        o = shim_pygame.install()
                        for sp in mod.split(".")[1:]:
                            o = getattr(o, sp)
                    else:
                        import importlib
                        o = importlib.import_module(mod)
                    for part in nm.split("."):
                        o = getattr(o, part)
                    payload = {"module": mod, "name": nm,
                               **_signature_info(nm.split(".")[-1], o)}
                except Exception as e:
                    payload = {"module": mod, "name": nm, "signatures": [],
                               "doc": "", "error": str(e)}
                SIG_CACHE[key] = payload
                return self.send_json({"ok": True, **payload})
            if p == "/api/pypi/search":
                qq = (q.get("q") or [""])[0].strip().lower()
                try:
                    lim = min(60, max(1, int((q.get("limit") or ["30"])[0])))
                except Exception:
                    lim = 30
                rows = []
                if not qq:
                    rows = [{"name": n, "summary": sm, "version": v, "popular": True}
                            for n, sm, v in PYPI_POPULAR[:40]]
                else:
                    starts, contains = [], []
                    for n, sm, v in PYPI_POPULAR:
                        nl = n.lower()
                        item = {"name": n, "summary": sm, "version": v, "popular": True}
                        if nl.startswith(qq):
                            starts.append(item)
                        elif qq in nl or qq in (sm or "").lower():
                            contains.append(item)
                    # أضف الحزم المثبتة المطابقة (حتى لو غير موجودة في القائمة)
                    try:
                        from importlib import metadata
                        seen = {x["name"] for x in starts + contains}
                        for dist in metadata.distributions():
                            nm = (dist.metadata.get("Name") or "").strip()
                            if nm and qq in nm.lower() and nm not in seen:
                                contains.append({"name": nm, "summary": "مثبتة",
                                                 "version": dist.version, "popular": False})
                    except Exception:
                        pass
                    rows = (starts + contains)[:lim]
                    # اسم مباشر: أتح أي اسم حزمة صالح للتثبيت حتى لو لم يكن في القائمة
                    if re.fullmatch(r"[a-z0-9][a-z0-9._\-]{0,99}", qq) and \
                            not any((x.get("name") or "").lower() == qq for x in rows):
                        rows.insert(0, {"name": qq,
                                        "summary": "تثبيت مباشر بالاسم من PyPI",
                                        "version": "", "popular": False})
                        rows = rows[:lim]
                return self.send_json({"ok": True, "pending": False,
                                       "results": rows, "source": "curated"})
            if p == "/api/pypi/info":
                nm = (q.get("name") or [""])[0].strip()
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,99}", nm or ""):
                    return self.send_json({"ok": False, "error": "اسم غير صالح"}, 400)
                info = {"name": nm, "version": "", "summary": ""}
                for n, sm, v in PYPI_POPULAR:
                    if n.lower() == nm.lower():
                        info.update({"name": n, "summary": sm, "version": v})
                        break
                try:
                    from importlib import metadata
                    ver = metadata.version(nm)
                    info["version"] = ver
                    info["summary"] = info["summary"] or "مثبتة"
                except Exception:
                    pass
                return self.send_json({"ok": True, "info": info})
            if p == "/api/complete":
                ws_root = _resolve_req_ws(q)
                wsc = _get_ws_complete()
                mods = (q.get("modules") or [""])[0].strip()
                if mods:
                    out = {}
                    for nm in [x.strip() for x in mods.split(",") if x.strip()][:40]:
                        valid = wsc.is_valid_module_name(nm) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w\.]*", nm))
                        if not valid:
                            continue
                        if wsc and ws_root and nm not in ("builtins", "turtle", "tkinter", "Tkinter") and not nm.startswith("pygame"):
                            ws_found, ws_members = wsc.ws_module_members(ws_root, nm, "")
                            if ws_found:
                                out[nm] = ws_members
                                continue
                        key = (nm, "")
                        if key not in COMPLETE_CACHE:
                            try:
                                COMPLETE_CACHE[key] = _complete_members(nm)
                            except ModuleNotFoundError:
                                out[nm] = []
                                continue
                            except Exception:
                                COMPLETE_CACHE[key] = []
                        out[nm] = COMPLETE_CACHE[key]
                    return self.send_json({"ok": True, "modules": out})
                mod = (q.get("module") or [""])[0].strip()
                attr = (q.get("attr") or [""])[0].strip()
                mod_ok = wsc.is_valid_module_name(mod) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w\.]*", mod or ""))
                if not mod_ok:
                    return self.send_json({"ok": False, "error": "اسم وحدة غير صالح"}, 400)
                if attr:
                    attr_ok = wsc.is_valid_attr_path(attr) if wsc else bool(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", attr))
                    if not attr_ok:
                        attr = ""
                if wsc and ws_root and mod not in ("builtins", "turtle", "tkinter", "Tkinter") and not mod.startswith("pygame"):
                    ws_found, ws_members = wsc.ws_module_members(ws_root, mod, attr)
                    if ws_found:
                        return self.send_json({"ok": True, "module": mod, "attr": attr or None,
                                               "members": ws_members, "missing": False, "local": True})
                key = (mod, attr)
                if key not in COMPLETE_CACHE:
                    try:
                        COMPLETE_CACHE[key] = _complete_members(mod, attr)
                    except ModuleNotFoundError as e:
                        return self.send_json({"ok": True, "module": mod, "attr": attr or None,
                                               "members": [], "missing": True,
                                               "error": str(e) or e.__class__.__name__})
                    except Exception as e:
                        COMPLETE_CACHE[key] = []
                        return self.send_json({"ok": True, "module": mod, "attr": attr or None,
                                               "members": [], "missing": True,
                                               "error": str(e) or e.__class__.__name__})
                return self.send_json({"ok": True, "module": mod, "attr": attr or None,
                                       "members": COMPLETE_CACHE[key], "missing": False})
            if p == "/api/tk/compat":
                try:
                    import shim_tk
                    matrix = shim_tk.compat_matrix()
                    warnings = shim_tk.get_compat_warnings()
                    strict = shim_tk._is_strict()
                except Exception:
                    matrix, warnings, strict = {}, [], False
                return self.send_json({"ok": True, "matrix": matrix, "warnings": warnings, "strict": strict})
            if p == "/api/packages":
                pk = []
                try:
                    from importlib import metadata
                    for d in metadata.distributions():
                        nm = d.metadata.get("Name") or ""
                        if nm:
                            pk.append({"name": nm, "version": d.version})
                except Exception:
                    pass
                pk.sort(key=lambda x: x["name"].lower())
                return self.send_json({"ok": True, "count": len(pk), "packages": pk})
            if p.startswith("/api/shell/log/"):
                jid = p[len("/api/shell/log/"):].strip("/")
                with SHELL_JOBS_LK:
                    job = SHELL_JOBS.get(jid)
                if not job:
                    return self.send_json({"ok": False, "error": "unknown job"}, 404)
                start = max(0, int((q.get("start") or ["0"])[0] or 0))
                with SHELL_JOBS_LK:
                    entries = list(job["entries"][start:])
                    done = job["done"]
                    code = job["code"]
                return self.send_json({
                    "ok": True,
                    "entries": entries,
                    "next": start + len(entries),
                    "done": done,
                    "code": code,
                })
            if p.startswith("/api/pip/log"):
                start = int((q.get("start") or ["0"])[0] or 0)
                lines = PIP_RUN["lines"]
                new = lines[start:]
                return self.send_json({"ok": True, "lines": new,
                                       "next": len(lines),
                                       "done": PIP_RUN["done"],
                                       "code": PIP_RUN["code"]})
            if p == "/api/pip/log":
                return self.send_json({"ok": True, "lines": PIP_RUN["lines"],
                                       "done": PIP_RUN["done"], "code": PIP_RUN["code"],
                                       "active": PIP_RUN["active"]})
            # افتراضي: صفحة التطبيق
            return self.send_file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
        except Exception as e:
            return self.send_json({"ok": False, "error": str(e)}, 500)

    # ── POST ──
    def do_POST(self):
        global WS
        u = urllib.parse.urlparse(self.path)
        p = u.path
        if not self.check_token():
            return self.send_json({"ok": False, "error": "forbidden"}, 403)
        d = self.read_body()
        try:
            if p == "/api/skills":
                payload, status = _skills_payload(d, "POST")
                return self.send_json(payload, status)
            if p == "/api/dependencies":
                try:
                    return self.send_json(_dependencies_payload(d))
                except (ValueError, TypeError, OSError) as exc:
                    return self.send_json({"ok": False, "error": str(exc)}, 400)
            if p == "/api/ai/models":
                payload, status = _ai_models_payload(d)
                return self.send_json(payload, status)
            if p == "/api/ai/chat":
                payload, status = _ai_chat_payload(d)
                return self.send_json(payload, status)
            if p == "/api/ai/tool":
                payload, status = _ai_tool_payload(d)
                return self.send_json(payload, status)
            if p == "/api/ai/approve":
                payload, status = _ai_approve_payload(d)
                return self.send_json(payload, status)
            if p == "/api/workspaces":
                name = str(d.get("name", "")).strip()
                if not name:
                    return self.send_json({"ok": False, "error": "اكتب اسم المجلد"}, 400)
                try:
                    q = _ws_path(name)
                except ValueError as e:
                    return self.send_json({"ok": False, "error": str(e)}, 400)
                if q == WS_ROOT:
                    return self.send_json({"ok": False, "error": "اختر اسمًا جديدًا"}, 400)
                existed = os.path.isdir(q) and bool(os.listdir(q))
                _seed_ws(q)
                return self.send_json({"ok": True, "name": _ws_rel(q), "path": q,
                                       "existed": existed})
            if p == "/api/workspace/select":
                name = str(d.get("path") or d.get("name") or "").strip()
                try:
                    q = _ws_path(name)
                except ValueError as e:
                    return self.send_json({"ok": False, "error": str(e)}, 400)
                _seed_ws(q)
                WS = q
                _save_last_ws(q)
                ws_real = os.path.realpath(WS)
                root_real = os.path.realpath(WS_ROOT)
                custom = not (ws_real == root_real or ws_real.startswith(root_real + os.sep))
                return self.send_json({"ok": True, "name": _ws_rel(q), "path": q,
                                       "custom": custom})
            if p == "/api/file":
                name = str(d.get("name", ""))
                if not name.lower().endswith(tuple(pyra_features.SAFE_FILE_EXTENSIONS)):
                    return self.send_json({"ok": False, "error": "امتداد غير مسموح"}, 400)
                try:
                    fp, _rel = pyra_ai.resolve_path(WS, name)
                    os.makedirs(os.path.dirname(fp), exist_ok=True)
                    with open(fp, "w", encoding="utf-8") as f:
                        f.write(str(d.get("content", "")))
                    return self.send_json({"ok": True})
                except (ValueError, OSError) as exc:
                    return self.send_json({"ok": False, "error": str(exc)}, 400)
            if p == "/api/file/rename":
                old_name = str(d.get("oldName") or d.get("from") or "").strip()
                new_name = str(d.get("newName") or d.get("to") or "").strip()
                if (not old_name or not new_name or
                        not new_name.lower().endswith(tuple(pyra_features.SAFE_FILE_EXTENSIONS))):
                    return self.send_json({"ok": False, "error": "اسم غير صالح"}, 400)
                src_fp = safe_ws(old_name)
                dst_fp = safe_ws(new_name)
                if not os.path.isfile(src_fp):
                    return self.send_json({"ok": False, "error": "الملف الأصلي غير موجود"}, 404)
                if src_fp == dst_fp:
                    return self.send_json({"ok": True, "oldName": old_name, "newName": new_name})
                if os.path.exists(dst_fp):
                    return self.send_json({"ok": False, "error": "يوجد ملف بنفس الاسم بالفعل"}, 409)
                os.makedirs(os.path.dirname(dst_fp), exist_ok=True)
                os.replace(src_fp, dst_fp)
                return self.send_json({"ok": True, "oldName": old_name, "newName": new_name})
            if p == "/api/file/duplicate":
                name = str(d.get("name") or "").strip()
                if not name:
                    return self.send_json({"ok": False, "error": "اسم غير صالح"}, 400)
                src_fp = safe_ws(name)
                if not os.path.isfile(src_fp):
                    return self.send_json({"ok": False, "error": "الملف غير موجود"}, 404)
                directory, filename = os.path.split(name)
                stem, ext = os.path.splitext(filename)
                n = 1
                while True:
                    candidate_name = stem + ("_copy" if n == 1 else "_copy" + str(n)) + ext
                    cand = os.path.join(directory, candidate_name) if directory else candidate_name
                    dst_fp = safe_ws(cand)
                    if not os.path.exists(dst_fp):
                        break
                    n += 1
                with open(src_fp, "rb") as fi, open(dst_fp, "wb") as fo:
                    fo.write(fi.read())
                return self.send_json({"ok": True, "name": cand})
            if p == "/api/lint":
                code = str(d.get("code", ""))[:200000]
                errs = pyra_features.lint_syntax(code)
                if not errs:
                    try:
                        tree = ast.parse(code, "<editor>")
                    except Exception:
                        tree = None
                    if tree is not None:
                        try:
                            errs.extend(pyra_features.find_undefined_names(tree, code))
                        except Exception:
                            pass
                        try:
                            import pyra_tk_lint
                            errs.extend(pyra_tk_lint.check_tk_compat(tree))
                        except Exception:
                            pass
                return self.send_json({"ok": True, "errors": errs})
            if p == "/api/tk/strict":
                on = bool(d.get("strict", False))
                os.environ["PYRA_TK_STRICT"] = "1" if on else "0"
                return self.send_json({"ok": True, "strict": on})
            if p == "/api/run":
                name = str(d.get("name", "main.py")) or "main.py"
                if not name.endswith(".py"):
                    name += ".py"
                fp = safe_ws(name)
                if d.get("code") is not None:
                    os.makedirs(os.path.dirname(fp), exist_ok=True)
                    new_code = str(d["code"])
                    need_write = True
                    if os.path.isfile(fp):
                        try:
                            with open(fp, "r", encoding="utf-8") as f:
                                if f.read() == new_code:
                                    need_write = False
                        except Exception:
                            need_write = True
                    if need_write:
                        with open(fp, "w", encoding="utf-8") as f:
                            f.write(new_code)
                if not os.path.isfile(fp):
                    return self.send_json({"ok": False, "error": "الملف غير موجود"}, 404)
                rid = secrets.token_hex(6)
                st = RunState(rid)
                with RUNS_LK:
                    if len(RUNS) > 24:
                        for old_id in [k for k, v in list(RUNS.items()) if v.finished][:len(RUNS) - 16]:
                            RUNS.pop(old_id, None)
                    RUNS[rid] = st
                run_python(st, fp)
                return self.send_json({"ok": True, "run_id": rid, "mode": "embedded"})
            if p.startswith("/api/run/") and p.endswith("/input"):
                rid = p.split("/")[3]
                st = RUNS.get(rid)
                if not st or not st.pending_input:
                    return self.send_json({"ok": False, "error": "لا ينتظر إدخالًا"}, 409)
                q, box = st.pending_input
                box["v"] = str(d.get("text", ""))
                q.set()
                return self.send_json({"ok": True})
            if p.startswith("/api/run/") and p.endswith("/stop"):
                rid = p.split("/")[3]
                st = RUNS.get(rid)
                if st and st.pending_input:
                    q, box = st.pending_input
                    box["v"] = ""
                    q.set()
                # إيقاف تعاوني: ارفع الراية ليُنهي الـtracer الكود الجاري عند
                # أول استدعاء دالة (يعمل مع while True و turtle/mainloop).
                if st:
                    st.stop_flag.set()
                    if not st.finished:
                        _force_stop_thread(st)
                # إيقاف حلقة الواجهة (mainloop/exitonclick) فورًا
                ev = getattr(st, "ui_events", None) if st else None
                if ev:
                    try:
                        with open(ev + ".stop", "w", encoding="utf-8") as f:
                            f.write("1")
                        with open(ev, "a", encoding="utf-8") as f:
                            f.write(json.dumps({"kind": "close"}) + "\n")
                    except Exception:
                        pass
                # علّم التشغيل كمنتهٍ كي تتوقف الواجهة عن الاستماع
                if st:
                    st.status = "stopped"
                    st.push("sys", "\n■ أوقفت التشغيل.\n")
                    st.finished = True
                    # لا تُظهر حمولة واجهة جديدة بعد الإيقاف
                    st.ui = None
                return self.send_json({"ok": True})
            if p.startswith("/api/run/") and p.endswith("/event"):
                rid = p.split("/")[3]
                st = RUNS.get(rid)
                if not st or not getattr(st, "ui_events", None):
                    return self.send_json({"ok": True, "ignored": True})
                t = d.get("type")
                if t == "call" and d.get("ref"):
                    try:
                        with open(st.ui_events, "a", encoding="utf-8") as f:
                            f.write(json.dumps({"kind": "call", "ref": d["ref"],
                                                "args": d.get("args", [])}) + "\n")
                        return self.send_json({"ok": True})
                    except Exception as e:
                        return self.send_json({"ok": False, "error": str(e)}, 500)
                if t == "pg_key":
                    try:
                        with open(st.ui_events, "a", encoding="utf-8") as f:
                            f.write(json.dumps({
                                "kind": "pg_key",
                                "code": str(d.get("code", ""))[:40],
                                "down": bool(d.get("down")),
                            }) + "\n")
                        return self.send_json({"ok": True})
                    except Exception as e:
                        return self.send_json({"ok": False, "error": str(e)}, 500)
                if t == "pg_mouse":
                    try:
                        with open(st.ui_events, "a", encoding="utf-8") as f:
                            f.write(json.dumps({
                                "kind": "pg_mouse",
                                "action": str(d.get("action", "move"))[:16],
                                "x": int(d.get("x") or 0),
                                "y": int(d.get("y") or 0),
                                "btn": int(d.get("btn") or 0),
                            }) + "\n")
                        return self.send_json({"ok": True})
                    except Exception as e:
                        return self.send_json({"ok": False, "error": str(e)}, 500)
                if t == "close":
                    try:
                        with open(st.ui_events, "a", encoding="utf-8") as f:
                            f.write(json.dumps({"kind": "close"}) + "\n")
                        return self.send_json({"ok": True})
                    except Exception as e:
                        return self.send_json({"ok": False, "error": str(e)}, 500)
                return self.send_json({"ok": True, "ignored": True})
            if p == "/api/upload":
                import base64
                files = d.get("files") or []
                if not files and d.get("name"):
                    files = [{"name": d.get("name"), "data_base64": d.get("data_base64")}]
                saved, errs = [], []
                for item in files[:30]:
                    name = str(item.get("name", "")).strip().replace("\\", "/").split("/")[-1]
                    if (not name) or name.startswith(".") or ".." in name:
                        errs.append(str(item.get("name", "?")))
                        continue
                    raw = item.get("data_base64") or ""
                    try:
                        blob = base64.b64decode(raw.split(",", 1)[-1]) if raw else b""
                    except Exception:
                        errs.append(name)
                        continue
                    if len(blob) > MAX_BODY:
                        errs.append(name + " (كبير)")
                        continue
                    try:
                        with open(safe_ws(name), "wb") as f:
                            f.write(blob)
                        saved.append(name)
                    except Exception:
                        errs.append(name)
                return self.send_json({"ok": bool(saved), "saved": saved, "errors": errs})

            if p == "/api/download":
                name = str(d.get("name", "")).strip()
                fp = safe_ws(name)
                if not os.path.isfile(fp):
                    return self.send_json({"ok": False, "error": "غير موجود"}, 404)
                import base64
                with open(fp, "rb") as f:
                    data = f.read()
                return self.send_json({"ok": True, "name": name,
                                       "data_base64": base64.b64encode(data).decode()})
            if p == "/api/pip/uninstall":
                pkgs = [str(x) for x in (d.get("packages") or [])][:12]
                if not pkgs:
                    return self.send_json({"ok": False, "error": "لا حزم"}, 400)
                job = pip_install(pkgs, uninstall=True)
                if job is None:
                    return self.send_json({"ok": False, "error": "عملية pip جارية."})
                return self.send_json({"ok": True, "job": job})
            if p == "/api/shell/run":
                ws_arg = str(d.get("ws") or "").strip()
                ws_root = _ws_path(ws_arg) if ws_arg else WS
                _seed_ws(ws_root)
                cwd_arg = str(d.get("cwd") or ".").strip()
                cur_cwd = _shell_resolve_cwd(ws_root, ws_root, cwd_arg)
                if not os.path.isdir(cur_cwd):
                    cur_cwd = ws_root
                res = _shell_run(ws_root, cur_cwd, str(d.get("cmd") or ""))
                return self.send_json(res)
            if p.startswith("/api/shell/stop/"):
                jid = p[len("/api/shell/stop/"):].strip("/")
                with SHELL_JOBS_LK:
                    job = SHELL_JOBS.get(jid)
                if not job:
                    return self.send_json({"ok": False, "error": "unknown job"}, 404)
                if not job["done"]:
                    job["stopped"] = True
                    tid = job.get("thread_id")
                    if tid:
                        try:
                            import ctypes
                            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(tid), ctypes.py_object(SystemExit))
                        except Exception:
                            pass
                    with SHELL_JOBS_LK:
                        job["entries"].append({"stream": "sys", "text": "[تم إيقاف الأمر]\n"})
                return self.send_json({"ok": True})
            if p == "/api/pip/install":
                pkgs = d.get("packages") or []
                if isinstance(pkgs, (str, bytes)):
                    pkgs = re.split(r"[,\s]+", str(pkgs))
                clean = []
                for x in pkgs[:12]:
                    x = str(x).strip()
                    if not re.match(r"^[A-Za-z0-9](?:[A-Za-z0-9._\-]{0,98}[A-Za-z0-9])?((==|>=|<=|!=|~=|<|>)[A-Za-z0-9.*\-+]{1,24})?$", x):
                        return self.send_json({"ok": False, "error": "اسم غير صالح: " + x}, 400)
                    clean.append(x)
                if not clean:
                    return self.send_json({"ok": False, "error": "لا حزم"}, 400)
                job = pip_install(clean)
                if job is None:
                    return self.send_json({"ok": False, "error": "عملية pip جارية بالفعل"})
                return self.send_json({"ok": True, "job": job,
                                        "cmd": "pip install " + " ".join(clean)})
            return self.send_json({"ok": False, "error": "غير معروف"}, 404)
        except ValueError as e:
            return self.send_json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            return self.send_json({"ok": False, "error": str(e)}, 500)

    def do_DELETE(self):
        if not self.check_token():
            return self.send_json({"ok": False}, 403)
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api/file":
            name = (q.get("name") or [""])[0]
            try:
                fp = safe_ws(name)
                if os.path.isfile(fp):
                    os.remove(fp)
                return self.send_json({"ok": True})
            except ValueError as e:
                return self.send_json({"ok": False, "error": str(e)}, 400)
        if u.path == "/api/skills":
            try:
                data = {key: values[0] for key, values in q.items() if values}
                data["action"] = "delete"
                payload, status = _skills_payload(data, "POST")
                return self.send_json(payload, status)
            except (ValueError, TypeError, OSError) as exc:
                return self.send_json({"ok": False, "error": str(exc)}, 400)
        return self.send_json({"ok": False}, 404)


def ensure_workspace():
    # ترحيل ملفات النسخة القديمة من python/workspace إلى files/workspace
    try:
        old_ws = os.path.join(BASE, "workspace")
        if (os.path.isdir(old_ws)
                and os.path.realpath(old_ws) != os.path.realpath(WS_ROOT)
                and (not os.path.isdir(WS_ROOT) or not os.listdir(WS_ROOT))):
            os.makedirs(WS_ROOT, exist_ok=True)
            shutil.copytree(old_ws, WS_ROOT, dirs_exist_ok=True)
            _log("migrated old workspace → " + WS_ROOT)
    except Exception as e:
        _log("workspace migration skipped: %r" % (e,))
    os.makedirs(WS, exist_ok=True)
    main = os.path.join(WS, "main.py")
    if not os.path.exists(main):
        with open(main, "w", encoding="utf-8") as f:
            f.write(
"""# ⚡ مرحبًا في PyMo — بايثون كامل داخل تطبيقك (بدون Termux)
import sys
print("🐍 بايثون", sys.version.split()[0], "يعمل داخل PyMo على أندرويد!")

name = input("ما اسمك؟ ")
print(f"أهلًا {name}! 👋")
for i in range(1, 6):
    print("⭐" * i)
""")
    # إضافة sitepkg (حزم pip) إلى المسار
    sp = os.path.join(BASE, "sitepkg")
    if sp not in sys.path:
        sys.path.append(sp)
    # تنظيف ملفات أحداث الواجهة القديمة من TMP_DIR
    try:
        if TMP_DIR and os.path.isdir(TMP_DIR):
            for fn in os.listdir(TMP_DIR):
                if fn.startswith(".pyra_ui_"):
                    try:
                        os.remove(os.path.join(TMP_DIR, fn))
                    except OSError:
                        pass
    except Exception:
        pass


class _FastHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    _log("main() entered")
    ensure_workspace()
    _restore_last_ws()
    _log("workspace ready: " + WS)
    srv = _FastHTTPServer((HOST, PORT), Handler)
    _log("BOUND %s:%d — serving" % (HOST, PORT))
    sys.stderr.write("PyMo embedded server on http://%s:%d\n" % (HOST, PORT))
    sys.stderr.flush()
    try:
        # نبضة حياة كل 20 ثانية — تكشف إن كان serve_forever يعمل بدل التجمّد
        import threading as _th
        got = {"n": 0}

        def _beat():
            while True:
                import time as _t
                _t.sleep(20)
                got["n"] += 1
                _log("alive #%d" % got["n"])

        _th.Thread(target=_beat, daemon=True).start()
        srv.serve_forever()
    except BaseException as e:
        _log("serve_forever died: %r" % (e,))
        raise


if __name__ == "__main__":
    main()
