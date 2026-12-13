#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pyra_server.py — خادم Pyra المدمج داخل تطبيق أندرويد.

يعمل بـPython خالص (stdlib فقط) ويقدّم:
  • واجهة Pyra كاملة (مضمّنة في مجلد web/)
  • تشغيل أكواد المستخدم في نفس المفسّر المدمج (بلا subprocess)
  • إدخال تفاعلي عبر آلية إشارات/ملفات بسيطة تعمل داخل التطبيق
  • إدارة ملفات داخل مجلد التطبيق
  • pip مدمج (import pip) — مع تعطيل بناء الحزم الأصلية (لا C-compiler على الهاتف)

يستمع على 127.0.0.1:8000 فقط. أي طلب POST يتحقق من رأس X-Pyra (حماية CSRF بسيطة).
"""

import json
import os
import re
import secrets
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.environ.get("PYRA_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(BASE, "web")
WS = os.path.realpath(os.path.join(BASE, "workspace"))  # /data/data is a symlink on Android
LIB = os.path.join(BASE, "lib", "python3.10")
EMBED_DIR = os.path.dirname(os.path.abspath(__file__))

# تأكد أن مسارات بايثون تعرف stdlib + مكتبات C + حزم pip المثبتة
for _p in (BASE, LIB, os.path.join(LIB, "lib-dynload"), os.path.join(BASE, "sitepkg")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
PORT = int(os.environ.get("PYRA_PORT", "8000"))
TOKEN = secrets.token_hex(12)
RUNS = {}
RUNS_LK = threading.Lock()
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
def safe_ws(rel=""):
    os.makedirs(WS, exist_ok=True)
    p = os.path.realpath(os.path.join(WS, rel)) if rel else os.path.realpath(WS)
    if p != WS and not p.startswith(WS + os.sep):
        raise ValueError("مسار غير مسموح")
    return p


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
        self.ui = None                # آخر حمولة turtle/tk

    def push(self, kind, s=""):
        with self.lock:
            self.lines.append({"k": kind, "s": s})

    def snapshot(self, pos):
        with self.lock:
            return self.lines[pos:], len(self.lines)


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
                self.st.ui = json.loads(line[len("@@PYRA-UI@@"):])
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


# ───────────────────────── تشغيل الكود ─────────────────────────
def run_python(st, path):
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
        st.push("echo", val + "\n")
        return val

    def work():
        st.status = "running"
        old_out, old_err, old_in = sys.stdout, sys.stderr, builtins.input
        sys.stdout = OutWriter(st, "out")
        sys.stderr = OutWriter(st, "err")
        builtins.input = fake_input
        # أحداث الواجهة (نقرات/أزرار) عبر ملف — نفس آلية النسخة الكاملة
        st.ui_events = os.path.join(WS, ".pyra_ui_%s.events" % st.rid)
        try:
            open(st.ui_events, "w").close()
            # نظّف أي علامة إيقاف قديمة
            try:
                os.remove(st.ui_events + ".stop")
            except OSError:
                pass
        except Exception:
            st.ui_events = None
        # حقن شيمات tkinter/turtle
        try:
            if EMBED_DIR not in sys.path:
                sys.path.insert(0, EMBED_DIR)
            os.environ["PYRA_UI_EVENTS"] = st.ui_events or ""
            import shim_tk
            shim_tk.install()
        except Exception as e:
            sys.stderr.write("[Pyra] تعذر تحميل شيم tkinter: %s\n" % e)
        g = {"__name__": "__main__", "__file__": path, "__builtins__": builtins}
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                src = f.read()
            code = compile(src, path, "exec")
            try:
                exec(code, g)
                st.status = "done"
            except SystemExit:
                st.status = "done"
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
                if "shim_tk" in sys.modules:
                    sys.modules["shim_tk"]._flush_turtle_now()
            except Exception:
                pass
            sys.stdout, sys.stderr = old_out, old_err
            builtins.input = old_in
            st.finished = True

    threading.Thread(target=work, daemon=True).start()


# ───────────────────────── pip ─────────────────────────
# على أندرويد المدمج لا يوجد ملف python مستقل، لذا pip يعمل داخل العملية نفسها
# (نفس أسلوب Pydroid 3). الحزم الثنائية (wheels) تُثبّت من PyPI؛ الحزم التي
# تحتاج ترجمة C لن تنجح (لا compiler على الهاتف) — رسالة واضحة تظهر في السجل.
PIP_RUN = {"active": False, "lines": [], "done": True, "code": None}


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
        old_out, old_err = sys.stdout, sys.stderr
        w = _PipWriter()
        sys.stdout = sys.stderr = w
        rc = 1
        try:
            import importlib
            importlib.invalidate_caches()
            try:
                from pip._internal.cli.main import main as pip_main
            except ImportError:
                PIP_RUN["lines"].append("pip غير مضمّن في هذه النسخة\n")
                return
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
        finally:
            sys.stdout, sys.stderr = old_out, old_err
            PIP_RUN["code"] = rc
            PIP_RUN["active"] = False
            PIP_RUN["done"] = True
            pass  # نهاية العملية تُعرَف من done

    threading.Thread(target=work, daemon=True).start()
    return "job-embedded"


# ───────────────────────── HTTP ─────────────────────────
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ── أدوات رد ──
    def send_json(self, obj, code=200):
        data = json_bytes(obj)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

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
            if p == "/api/files":
                fs = []
                for name in sorted(os.listdir(safe_ws())):
                    fp = os.path.join(WS, name)
                    if os.path.isfile(fp) and not name.startswith("."):
                        fs.append({"name": name, "size": os.path.getsize(fp)})
                return self.send_json({"ok": True, "workspace": "my_workspace", "files": fs})
            if p == "/api/file":
                name = (q.get("name") or [""])[0]
                fp = safe_ws(name)
                if not os.path.isfile(fp):
                    return self.send_json({"ok": False, "error": "غير موجود"}, 404)
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    return self.send_json({"ok": True, "content": f.read()})
            if p.startswith("/api/run/") and p.endswith("/poll"):
                rid = p.split("/")[3]
                st = RUNS.get(rid)
                if not st:
                    return self.send_json({"ok": False}, 404)
                pos = int((q.get("pos") or ["0"])[0])
                lines, npos = st.snapshot(pos)
                return self.send_json({
                    "ok": True, "lines": lines, "pos": npos,
                    "status": st.status, "finished": st.finished,
                    "ui": st.ui,
                })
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
        u = urllib.parse.urlparse(self.path)
        p = u.path
        if not self.check_token():
            return self.send_json({"ok": False, "error": "forbidden"}, 403)
        d = self.read_body()
        try:
            if p == "/api/file":
                name = str(d.get("name", ""))
                if not name or "/" in name or "\\" in name or name.startswith("."):
                    return self.send_json({"ok": False, "error": "اسم غير صالح"}, 400)
                with open(safe_ws(name), "w", encoding="utf-8") as f:
                    f.write(str(d.get("content", "")))
                return self.send_json({"ok": True})
            if p == "/api/lint":
                code = str(d.get("code", ""))
                errs = []
                try:
                    compile(code, "<editor>", "exec")
                except SyntaxError as e:
                    errs.append({
                        "line": (e.lineno or 1) - 1,
                        "col": (e.offset or 1) - 1,
                        "msg": e.msg or "خطأ في الصياغة",
                        "text": (e.text or "").rstrip()
                    })
                except Exception as e:
                    errs.append({"line": 0, "col": 0, "msg": str(e), "text": ""})
                return self.send_json({"ok": True, "errors": errs})
            if p == "/api/run":
                name = str(d.get("name", "main.py")) or "main.py"
                if not name.endswith(".py"):
                    name += ".py"
                fp = safe_ws(name)
                if d.get("code") is not None:
                    with open(fp, "w", encoding="utf-8") as f:
                        f.write(str(d["code"]))
                if not os.path.isfile(fp):
                    return self.send_json({"ok": False, "error": "الملف غير موجود"}, 404)
                rid = secrets.token_hex(6)
                st = RunState(rid)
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
                # إيقاف حقيقي: أوقف حلقة الواجهة (mainloop/exitonclick) فورًا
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
            if p == "/api/pip/install":
                pkgs = d.get("packages") or []
                if isinstance(pkgs, (str, bytes)):
                    pkgs = re.split(r"[,\s]+", str(pkgs))
                clean = []
                for x in pkgs[:12]:
                    x = str(x).strip()
                    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,99}(==[A-Za-z0-9.\-]{1,20})?$", x):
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
        return self.send_json({"ok": False}, 404)


def ensure_workspace():
    os.makedirs(WS, exist_ok=True)
    main = os.path.join(WS, "main.py")
    if not os.path.exists(main):
        with open(main, "w", encoding="utf-8") as f:
            f.write(
"""# ⚡ مرحبًا في Pyra — بايثون كامل داخل تطبيقك (بدون Termux)
import sys
print("🐍 بايثون", sys.version.split()[0], "يعمل داخل Pyra على أندرويد!")

name = input("ما اسمك؟ ")
print(f"أهلًا {name}! 👋")
for i in range(1, 6):
    print("⭐" * i)
""")
    # إضافة sitepkg (حزم pip) إلى المسار
    sp = os.path.join(BASE, "sitepkg")
    if sp not in sys.path:
        sys.path.append(sp)


def main():
    _log("main() entered")
    ensure_workspace()
    _log("workspace ready: " + WS)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    _log("BOUND 127.0.0.1:%d — serving" % PORT)
    sys.stderr.write("Pyra embedded server on http://127.0.0.1:%d\n" % PORT)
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
