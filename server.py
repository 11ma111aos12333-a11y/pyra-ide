#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PyMo IDE — بايثون كامل في المتصفح: محرر أكواد احترافي + تشغيل تفاعلي +
مدير حزم pip + دعم tkinter/turtle (وضعان: Light داخل الصفحة، أو نافذة حقيقية).

التشغيل:
  python3 server.py                 → http://127.0.0.1:8000
  python3 server.py --port 9000
  python3 server.py --no-auth       (بدون كلمة مرور — للاستخدام المحلي الشخصي)

Safety (for the owner):
  • كل الملفات محصورة في مجلد workspaces/<اسم> (لا وصول لبقية القرص)
  • تثبيت الحزم مقصور على أسماء pip صالحة (لا أوامر شل)
  • صور شاشة النافذة تُحمى برمز جلسة قصير العمر
  • مصمم للاستخدام الشخصي/الفريق الصغير — لا تعرّضه للإنترنت المفتوح
"""

import codecs
import importlib
import json
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from flask import (Flask, Response, jsonify, request, send_from_directory,
                   stream_with_context)

import pyra_ai
import pyra_features

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
SAMPLES_DIR = os.path.join(BASE_DIR, "samples")
WORKSPACES_DIR = os.environ.get("PYRA_WORKSPACES", os.path.join(BASE_DIR, "workspaces"))
DEFAULT_WORKSPACE = "my_workspace"

MAX_OUTPUT_CHARS = 400_000
MAX_FILE_BYTES = 2 * 1024 * 1024
RUN_TIMEOUT = int(os.environ.get("PYRA_RUN_TIMEOUT", "180"))
WINDOW_TIMEOUT = int(os.environ.get("PYRA_WINDOW_TIMEOUT", "900"))
AUTH_PASSWORD = os.environ.get("PYRA_PASSWORD", "")

app = Flask(__name__, static_folder=STATIC_DIR)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

# ───────────────────────────── الحالة ─────────────────────────────
class RunState:
    def __init__(self, run_id, mode, workdir):
        self.run_id = run_id
        self.mode = mode               # light | window | subprocess
        self.workdir = workdir
        self.lines = queue.Queue()
        self.proc = None
        self.xvfb = None
        self.display = None
        self.status = "starting"       # starting|running|done|error|killed
        self.started = time.time()
        self.turtle_payload = None
        self.tk_payload = None
        self.pygame_payload = None     # لقطة كاملة مدمجة (frozenset آمنة للإعادة)
        self.input_request = None      # مسار ملف الطلب المنتظر
        self.screen_token = secrets.token_urlsafe(24)
        self.last_shot = os.path.join(workdir, ".pyra_screen_%s.png" % run_id)
        self.geom = None
        self.eof_sent = False
        self.ui_events = None
        self.input_file = None
        self.crop = {"x": 0, "y": 0}


RUNS = {}
RUNS_LOCK = threading.Lock()


def _gc_runs():
    gone = [k for k, v in RUNS.items()
            if time.time() - v.started > 7200 and v.status in ("done", "error", "killed")]
    for k in gone:
        try:
            RUNS.pop(k, None)
        except KeyError:
            pass


# ───────────────────────────── أمان المسارات ─────────────────────────────
_WS_SEG = re.compile(r"[A-Za-z0-9_\-\u0600-\u06FF ]{1,40}")


def _normalize_ws(ws):
    """يقبل اسم مجلد أو مسارًا نسبيًا/مطلقًا داخل جذر المشاريع فقط."""
    raw = (ws or DEFAULT_WORKSPACE).strip().replace("\\", "/")
    root_real = os.path.realpath(WORKSPACES_DIR)
    if os.path.isabs(raw):
        real = os.path.realpath(raw)
    else:
        parts = [p for p in raw.split("/") if p not in ("", ".")]
        if not parts or len(parts) > 5 or any(p == ".." or not _WS_SEG.fullmatch(p) for p in parts):
            raise ValueError("اسم مجلد العمل غير صالح")
        real = os.path.realpath(os.path.join(root_real, *parts))
    if real == root_real:
        raise ValueError("اختر مجلد مشروع داخل الجذر")
    if not real.startswith(root_real + os.sep):
        raise ValueError("المسار خارج مجلد المشاريع")
    return real


def workspace_root(ws):
    root = _normalize_ws(ws)
    os.makedirs(root, exist_ok=True)
    return root


def _seed_workspace(root):
    """أضف main.py بسيطًا للمجلد الجديد الفارغ."""
    try:
        if os.listdir(root):
            return
        dst = os.path.join(root, "main.py")
        sample = os.path.join(SAMPLES_DIR, "main.py")
        if os.path.isfile(sample):
            shutil.copyfile(sample, dst)
        else:
            with open(dst, "w", encoding="utf-8") as f:
                f.write("# مرحبًا في PyMo\nprint('مرحبا بالعالم!')\n")
    except Exception:
        pass


@app.get("/api/workspaces")
def api_workspaces():
    root = os.path.realpath(WORKSPACES_DIR)
    os.makedirs(root, exist_ok=True)
    items = []
    for name in sorted(os.listdir(root), key=str.lower):
        p = os.path.join(root, name)
        if not os.path.isdir(p) or name.startswith("."):
            continue
        try:
            count = sum(1 for e in os.scandir(p)
                        if e.is_file() and not e.name.startswith("."))
        except Exception:
            count = 0
        items.append({"name": name, "path": p, "files": count})
    return jsonify({"ok": True, "root": root, "default": DEFAULT_WORKSPACE,
                    "workspaces": items})


@app.post("/api/workspaces")
def api_workspace_create():
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("name", "")).strip()
    if not name:
        return jsonify({"ok": False, "error": "اكتب اسم المجلد"}), 400
    try:
        p = _normalize_ws(name)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    existed = os.path.isdir(p) and bool(os.listdir(p))
    os.makedirs(p, exist_ok=True)
    _seed_workspace(p)
    rel = os.path.relpath(p, os.path.realpath(WORKSPACES_DIR)).replace(os.sep, "/")
    return jsonify({"ok": True, "name": rel, "path": p, "existed": existed})


@app.post("/api/workspace/select")
def api_workspace_select():
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("path") or d.get("name") or "").strip()
    try:
        p = workspace_root(name)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    _seed_workspace(p)
    rel = os.path.relpath(p, os.path.realpath(WORKSPACES_DIR)).replace(os.sep, "/")
    return jsonify({"ok": True, "name": rel, "path": p, "custom": False})


def safe_path(ws, rel):
    root = workspace_root(ws)
    if not rel:
        return root
    # Use the same path policy as AI file tools.  In particular, nested project
    # files are supported without allowing absolute paths, dot segments, or
    # symlinks to escape the selected workspace.
    return pyra_ai.resolve_path(root, rel)[0]


def is_auth_ok():
    if not AUTH_PASSWORD:
        return True
    supplied = request.cookies.get("pyra_pass") or request.headers.get("X-Pyra-Pass") or request.args.get("_p")
    return supplied is not None and secrets.compare_digest(supplied, AUTH_PASSWORD)


@app.before_request
def _gate():
    if request.path in ("/login",) or request.path.startswith("/static/"):
        return None
    if is_auth_ok():
        return None
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    return send_from_directory(STATIC_DIR, "login.html")


@app.get("/login")
def login_page():
    return send_from_directory(STATIC_DIR, "login.html")


# ───────────────────────────── الصفحة ─────────────────────────────
@app.get("/")
def index():
    if request.args.get("_p"):
        resp = send_from_directory(STATIC_DIR, "index.html")
        resp.set_cookie("pyra_pass", request.args.get("_p"), max_age=30 * 24 * 3600,
                        samesite="Lax")
        return resp
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/static/<path:rel>")
def static_files(rel):
    return send_from_directory(STATIC_DIR, rel)


@app.get("/api/env")
def api_env():
    host = request.host
    return jsonify({
        "ok": True,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": sys.platform,
        "auth": bool(AUTH_PASSWORD),
        "has_display": bool(os.environ.get("DISPLAY")),
        "has_xvfb": bool(shutil.which("Xvfb") and shutil.which("import") and shutil.which("xdotool")),
        "workspace_default": DEFAULT_WORKSPACE,
        "run_timeout": RUN_TIMEOUT,
        "share_host_hint": host,
    })


# ───────────────────────────── الملفات ─────────────────────────────
SAFE_EXT = tuple(sorted(pyra_features.SAFE_FILE_EXTENSIONS))


def _seed(root):
    if not os.path.isdir(SAMPLES_DIR):
        return
    for name in os.listdir(SAMPLES_DIR):
        src = os.path.join(SAMPLES_DIR, name)
        dst = os.path.join(root, name)
        if os.path.isfile(src) and not os.path.exists(dst):
            shutil.copyfile(src, dst)


@app.get("/api/files")
def api_files():
    try:
        ws = request.args.get("ws", DEFAULT_WORKSPACE)
        root = workspace_root(ws)
        _seed(root)
        items = []
        skip_dirs = {".git", ".venv", "venv", "__pycache__", "sitepkg",
                     "node_modules", ".mypy_cache"}
        for current, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in skip_dirs
                             and not os.path.islink(os.path.join(current, d)))
            for name in sorted(files):
                if name.startswith("."):
                    continue
                p = os.path.join(current, name)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                rel = os.path.relpath(p, root).replace(os.sep, "/")
                try:
                    items.append({"name": rel, "size": os.path.getsize(p),
                                  "mtime": int(os.path.getmtime(p) * 1000)})
                except OSError:
                    continue
        items.sort(key=lambda item: item["name"].lower())
        return jsonify({"ok": True, "workspace": ws, "files": items})
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.get("/api/file")
def api_file_get():
    try:
        p = safe_path(request.args.get("ws", DEFAULT_WORKSPACE), request.args.get("name", ""))
        if not os.path.isfile(p):
            return jsonify({"ok": False, "error": "غير موجود"}), 404
        if os.path.getsize(p) > MAX_FILE_BYTES:
            return jsonify({"ok": False, "error": "الملف كبير جدًا"}), 413
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return jsonify({"ok": True, "content": f.read()})
    except (ValueError, OSError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/file")
def api_file_save():
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("name", ""))
    if not name.lower().endswith(SAFE_EXT):
        return jsonify({"ok": False, "error": "امتداد غير مسموح"}), 400
    try:
        p = safe_path(d.get("ws", DEFAULT_WORKSPACE), name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(d.get("content", d.get("code", ""))))
        return jsonify({"ok": True})
    except (ValueError, OSError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.delete("/api/file")
def api_file_delete():
    try:
        p = safe_path(request.args.get("ws", DEFAULT_WORKSPACE), request.args.get("name", ""))
        if os.path.isfile(p):
            os.remove(p)
        return jsonify({"ok": True})
    except (ValueError, OSError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/file/rename")
def api_file_rename():
    d = request.get_json(force=True, silent=True) or {}
    ws = d.get("ws", DEFAULT_WORKSPACE)
    old_name = str(d.get("oldName") or d.get("from") or "").strip()
    new_name = str(d.get("newName") or d.get("to") or "").strip()
    if not old_name or not new_name or not new_name.lower().endswith(SAFE_EXT):
        return jsonify({"ok": False, "error": "اسم الملف أو امتداده غير صالح"}), 400
    try:
        src = safe_path(ws, old_name)
        dst = safe_path(ws, new_name)
        if not os.path.isfile(src):
            return jsonify({"ok": False, "error": "الملف الأصلي غير موجود"}), 404
        if src == dst:
            return jsonify({"ok": True, "oldName": old_name, "newName": new_name})
        if os.path.exists(dst):
            return jsonify({"ok": False, "error": "يوجد ملف بنفس الاسم بالفعل"}), 409
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
        return jsonify({"ok": True, "oldName": old_name, "newName": new_name})
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/file/duplicate")
def api_file_duplicate():
    d = request.get_json(force=True, silent=True) or {}
    ws = d.get("ws", DEFAULT_WORKSPACE)
    name = str(d.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "اسم الملف مطلوب"}), 400
    try:
        src = safe_path(ws, name)
        if not os.path.isfile(src):
            return jsonify({"ok": False, "error": "الملف غير موجود"}), 404
        directory, filename = os.path.split(name)
        stem, ext = os.path.splitext(filename)
        number = 1
        while True:
            candidate_name = (stem + ("_copy" if number == 1 else "_copy" + str(number)) + ext)
            candidate = os.path.join(directory, candidate_name) if directory else candidate_name
            dst = safe_path(ws, candidate)
            if not os.path.exists(dst):
                break
            number += 1
        with open(src, "rb") as source, open(dst, "wb") as target:
            shutil.copyfileobj(source, target)
        return jsonify({"ok": True, "name": candidate})
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/download")
def api_download():
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("name") or "").strip()
    try:
        path = safe_path(d.get("ws", DEFAULT_WORKSPACE), name)
        if not os.path.isfile(path):
            return jsonify({"ok": False, "error": "غير موجود"}), 404
        if os.path.getsize(path) > 16 * 1024 * 1024:
            return jsonify({"ok": False, "error": "الملف كبير جدًا"}), 413
        import base64
        with open(path, "rb") as handle:
            data = handle.read()
        return jsonify({"ok": True, "name": name,
                        "data_base64": base64.b64encode(data).decode("ascii")})
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/upload")
def api_upload():
    try:
        ws = request.form.get("ws", DEFAULT_WORKSPACE)
        workspace_root(ws)
        saved = []
        for i, f in enumerate(request.files.getlist("files")):
            name = os.path.basename(f.filename or f"file{i}.py")
            if not name.lower().endswith(SAFE_EXT):
                continue
            f.save(safe_path(ws, name))
            saved.append(name)
        return jsonify({"ok": True, "saved": saved})
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


# ───────────────────────────── التشغيل ─────────────────────────────
@app.post("/api/run")
def api_run():
    d = request.get_json(force=True, silent=True) or {}
    ws = d.get("ws", DEFAULT_WORKSPACE)
    name = str(d.get("name", "")) or "scratch.py"
    if not name.endswith(".py"):
        name += ".py"
    mode = d.get("mode", "auto")
    try:
        p = safe_path(ws, name)
        if d.get("code") is not None:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(str(d["code"]))
        if not os.path.isfile(p):
            return jsonify({"ok": False, "error": f"الملف {name} غير موجود"}), 404
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    src = ""
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            src = f.read(300000)
    except Exception:
        pass
    uses_gui = bool(re.search(
        r"^\s*(?:import|from)\s+(?:turtle|tkinter|Tkinter|pygame|PyQt5|PyQt6|PySide2|PySide6|kivy|wx)\b",
        src, re.M)) or bool(re.search(r"\bmainloop\s*\(", src))
    uses_pygame = bool(re.search(r"^\s*(?:import|from)\s+pygame\b", src, re.M))
    needs_input = bool(re.search(r"(?<![\.\w])input\s*\(", src))

    if mode == "auto":
        # pygame/SDL يحتاج نافذة حقيقية؛ turtle/tkinter لهم شيم داخل الصفحة
        if uses_pygame and _has_window_support():
            mode = "window"
        else:
            mode = "light" if uses_gui else "subprocess"

    run_id = secrets.token_hex(8)
    with RUNS_LOCK:
        _gc_runs()
        st = RunState(run_id, mode, os.path.dirname(p))
        RUNS[run_id] = st

    _watchdog(st)
    if mode == "subprocess":
        _start_subprocess(st, p)
    elif mode == "window":
        ok = _start_window(st, p)
        if not ok:
            st.mode = "light"
            _start_light(st, p, headless_sdl=uses_pygame)
    else:
        _start_light(st, p, headless_sdl=uses_pygame)

    return jsonify({"ok": True, "run_id": run_id, "mode": st.mode,
                    "needs_input": needs_input})



def _pump(stream):
    """يقرأ المخرجات بكتل متاحة فورًا ويجمعها أسطرًا، مع إرسال قطع بحجم 64K
    حتى لا تتجمد الطرفية أثناء توليد مخرجات ضخمة على سطر واحد (JSON مثلًا).
    يعيد (chunk, is_line_end).

    مهم: stream من Popen(text=True) هو TextIOWrapper بلا read1، وـread(n) عنده
    يحجب حتى n حرفًا أو EOF — لذا نقرأ من stream.buffer.read1 (كل ما هو متاح
    فورًا) مع فك ترميز تدريجي يحمي الأحرف متعددة البايتات عند حدود الكتل."""
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    buf = ""
    inner = getattr(stream, "buffer", None)
    read1 = getattr(inner, "read1", None)
    if read1 is None:
        read1 = getattr(stream, "read1", None)
    while True:
        if read1 is not None:
            raw = read1(65536)
            if not raw:
                break
            chunk = dec.decode(raw)
        else:
            chunk = stream.read(1)      # تراجع بطيء لكنه صحيح
            if not chunk:
                break
        buf += chunk
        parts = re.split(r"[\r\n]+", buf)
        buf = parts.pop()               # الذيل (سطر غير مكتمل)
        for p in parts:
            if p:
                yield (p, True)
        while len(buf) >= 65536:
            yield (buf[:65536], False)
            buf = buf[65536:]
    if buf:
        yield (buf, True)


def _watchdog(st):
    """يقتل التشغيل عند تجاوز المهلة حتى لو توقف البرنامج عن إخراج أي شيء."""
    def work():
        deadline = st.started + RUN_TIMEOUT
        while time.time() < deadline:
            if st.status in ("done", "error", "killed"):
                return
            time.sleep(1.0)
        if st.status == "running":
            st.status = "killed"
            _pusher(st, "\n[انتهت مهلة التشغيل — أُوقف البرنامج تلقائيًا]\n", "err")
            _kill_tree(st)
            try:
                if st.xvfb and st.xvfb.poll() is None:
                    st.xvfb.kill()
            except Exception:
                pass
            st.lines.put(("eof", None))
    threading.Thread(target=work, daemon=True).start()


def _pusher(st, text, kind="out"):
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    st.lines.put((kind, text))


def _kill_tree(st):
    """يقتل عملية التشغيل مع كل أبنائها (turtle/tkinter/pygame) بلا رحمة.

    نستخدم مجموعة عمليات مستقلة (start_new_session) حتى لا يبقى أي طفل
    حيًّا بعد الضغط على «إيقاف» — كانت النوافذ تظل موجودة سابقًا لهذا السبب.
    """
    proc = getattr(st, "proc", None)
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _cleanup_run_files(st):
    """احذف ملفات التشغيل المؤقتة (.pyra_ui_* / .pyra_input_* / لقطة الشاشة)."""
    for base in (getattr(st, "ui_events", None), getattr(st, "input_file", None)):
        if not base:
            continue
        for q in (base, base + ".stop", base + ".done", base + ".jsonl"):
            try:
                os.remove(q)
            except OSError:
                pass
    try:
        ls = getattr(st, "last_shot", None)
        if ls and os.path.exists(ls):
            os.remove(ls)
    except OSError:
        pass


def _start_subprocess(st, path):
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    env["MPLBACKEND"] = "Agg"

    def work():
        st.status = "running"
        try:
            st.proc = subprocess.Popen(
                [sys.executable, "-u", os.path.join(BASE_DIR, "pyra_runner.py"), path],
                cwd=st.workdir, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                start_new_session=True,
            )
            skip_rest = [False]
            for raw, complete in _pump(st.proc.stdout):
                text = raw
                if skip_rest[0]:
                    if complete:
                        skip_rest[0] = False
                    continue
                marker_at = text.find("@@PYRA-INPUT@@")
                if marker_at >= 0:
                    tail_marker = text[marker_at:].strip()
                    st.input_request = tail_marker[len("@@PYRA-INPUT@@"):].strip()
                    st.lines.put(("input", st.input_request))
                    before = text[:marker_at]
                    if before:
                        _pusher(st, before)
                    if not complete:
                        skip_rest[0] = True
                    continue
                _pusher(st, text + ("" if not complete else "\n"))
            st.proc.wait()
            # لا تطمس حالة الإيقاف اليدوي (SIGKILL يجعل returncode سالبًا)
            if st.status != "killed":
                st.status = "done" if st.proc.returncode == 0 else "error"
            _pusher(st, "", "exit")
        except Exception as e:
            _pusher(st, f"[خطأ في التشغيل] {e}\n", "err")
            _pusher(st, "", "exit")
            st.status = "error"
        finally:
            _pusher(st, "", "eof")

    threading.Thread(target=work, daemon=True).start()


def _translate_line(st, line):
    if line.startswith("@@PYRA-INPUT@@"):
        req = line[len("@@PYRA-INPUT@@"):].strip()
        st.input_request = req
        st.lines.put(("input", req))
        return ""
    return line


def _start_light(st, path, headless_sdl=False):
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYRA_GUI"] = "light"
    env.pop("DISPLAY", None)
    env["MPLBACKEND"] = "Agg"
    if headless_sdl:
        # pygame/SDL بلا شاشة: يعمل لكن لا نافذة — نمنعه من الانهيار فقط
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"
    st.ui_events = os.path.join(st.workdir, ".pyra_ui_%s.events" % st.run_id)
    try:
        open(st.ui_events, "w").close()
    except Exception:
        pass
    env["PYRA_UI_EVENTS"] = st.ui_events

    def work():
        st.status = "running"
        if headless_sdl:
            _pusher(st, "[pygame] لا توجد شاشة على هذا الخادم — يعمل بوضع بلا واجهة. "
                        "اختر «نافذة حقيقية (Xvfb)» من القائمة لرؤية النافذة.\n", "err")
        try:
            st.proc = subprocess.Popen(
                [sys.executable, "-u", os.path.join(BASE_DIR, "pyra_runner.py"), path],
                cwd=st.workdir, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                start_new_session=True,
            )
            for raw, complete in _pump(st.proc.stdout):
                text = raw
                if text.startswith("@@PYRA-UI@@"):
                    _handle_ui(st, text)
                    continue
                if "\n" not in text and text.strip().startswith("{"):
                    pass
                _pusher(st, text + ("" if not complete else "\n"))
            st.proc.wait()
            # لا تطمس حالة الإيقاف اليدوي (SIGKILL يجعل returncode سالبًا)
            if st.status != "killed":
                st.status = "done" if st.proc.returncode == 0 else "error"
            # أي UI متبقٍ
            _pusher(st, "", "exit")
        except Exception as e:
            _pusher(st, f"[خطأ في التشغيل] {e}\n", "err")
            st.status = "error"
        finally:
            _cleanup_run_files(st)
            _pusher(st, "", "eof")

    threading.Thread(target=work, daemon=True).start()


def _merge_pg_payload(prev, cur):
    """يدمج فروقات pygame في لقطة كاملة (reset=True) — تصلح للإعادة والعرض النهائي."""
    ops = list(cur.get("ops") or [])
    is_delta = ("reset" in cur) and not cur.get("reset") and isinstance(prev, dict) \
        and prev.get("type") == "pygame" and prev.get("w") == cur.get("w") \
        and prev.get("h") == cur.get("h")
    if is_delta:
        merged = list(prev.get("ops") or []) + ops
    else:
        merged = ops                      # لقطة كاملة (أو أول إطار أو تغيّر حجم)
    if len(merged) > 1200:
        merged = merged[-1200:]
    out = dict(cur)
    out["ops"] = merged
    out["reset"] = True
    out["base"] = 0
    out["total"] = len(merged)
    return out


def _handle_ui(st, line):
    try:
        obj = json.loads(line[len("@@PYRA-UI@@"):])
    except Exception:
        return
    t = obj.get("type")
    if t == "turtle":
        st.turtle_payload = obj
        st.lines.put(("ui", obj))
        return
    if t == "tk":
        st.tk_payload = obj
        st.lines.put(("ui", obj))
        return
    if t == "pygame":
        # أرسل الفروقات كما هي (خفيفة) لكن احفظ لقطة كاملة للإعادة/النهاية
        st.pygame_payload = _merge_pg_payload(st.pygame_payload, obj)
        st.lines.put(("ui", obj))
        return
    st.lines.put(("ui", obj))


def _free_display():
    """اختر رقم شاشة Xvfb حرًا."""
    for n in range(90, 140):
        if not os.path.exists(f"/tmp/.X{n}-lock"):
            return f":{n}"
    return ":99"


def _has_window_support():
    return bool(shutil.which("Xvfb") and shutil.which("import") and shutil.which("xdotool"))


def _start_window(st, path):
    xvf = shutil.which("Xvfb")
    imp = shutil.which("import")
    xdo = shutil.which("xdotool")
    if not (xvf and imp and xdo):
        return False
    disp = _free_display()
    try:
        st.xvfb = subprocess.Popen([xvf, disp, "-screen", "0", "1100x760x24",
                                    "-nolisten", "tcp"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    time.sleep(1.0)
    st.display = disp
    st.input_file = os.path.join(st.workdir, ".pyra_input_%s.jsonl" % st.run_id)
    try:
        open(st.input_file, "w").close()
    except Exception:
        pass
    env = dict(os.environ)
    env.update({"DISPLAY": disp, "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8", "PYRA_GUI": "window", "MPLBACKEND": "Agg",
                "PYRA_INPUT_FILE": st.input_file})

    def capture_loop(proc):
        """التقاط لقطات الشاشة في خيط مستقل — حتى لو لم تُنتج العملية أي مخرجات."""
        first = True
        while proc.poll() is None:
            _capture(st)
            if first:
                first = False
                st.lines.put(("window", {"ready": True}))
            time.sleep(0.55)

    def work():
        st.status = "running"
        try:
            st.proc = subprocess.Popen(
                [sys.executable, "-u", os.path.join(BASE_DIR, "shim_tk_window.py"), path],
                cwd=st.workdir, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                start_new_session=True,
            )
            threading.Thread(target=capture_loop, args=(st.proc,), daemon=True).start()

            def reader():
                try:
                    for raw, complete in _pump(st.proc.stdout):
                        _pusher(st, raw + ("" if not complete else "\n"))
                except Exception:
                    pass
            threading.Thread(target=reader, daemon=True).start()

            st.proc.wait()
            _capture(st)
            # لا تطمس حالة الإيقاف اليدوي (SIGKILL يجعل returncode سالبًا)
            if st.status != "killed":
                st.status = "done" if st.proc.returncode == 0 else "error"
            _pusher(st, "", "exit")
        except Exception as e:
            _pusher(st, f"[خطأ في تشغيل النافذة] {e}\n", "err")
            st.status = "error"
        finally:
            try:
                if st.xvfb:
                    st.xvfb.kill()
            except Exception:
                pass
            _cleanup_run_files(st)
            _pusher(st, "", "eof")

    threading.Thread(target=work, daemon=True).start()
    return True


def _capture(st):
    """يلتقط الشاشة ويقصّها حول نافذة Tk (مع هامش) بزراعة الصورة على خلفية داكنة."""
    env = dict(os.environ, DISPLAY=st.display or ":0")
    try:
        win_id = _find_tk_window(env)
        g = None
        if win_id:
            geo = subprocess.run(["xdotool", "getwindowgeometry", "--shell", win_id],
                                 env=env, capture_output=True, text=True,
                                 timeout=4).stdout
            info = {}
            for ln in geo.splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    try:
                        info[k] = int(v)
                    except ValueError:
                        pass
            if info.get("WIDTH", 0) > 30 and info.get("HEIGHT", 0) > 30:
                g = {"x": info.get("X", 0), "y": info.get("Y", 0),
                     "w": info.get("WIDTH", 0), "h": info.get("HEIGHT", 0)}
                st.geom = g
            try:
                nm = subprocess.run(["xdotool", "getwindowname", win_id], env=env,
                                    capture_output=True, text=True, timeout=3,
                                    errors="replace").stdout.strip()
                if nm:
                    st.win_title = nm
            except Exception:
                pass
        raw = st.last_shot + ".raw.png"
        subprocess.run(["import", "-display", env["DISPLAY"], "-window", "root",
                        "-silent", raw], timeout=10, check=True)
        if g:
            from PIL import Image
            im = Image.open(raw)
            m = 28  # هامش
            box = (max(0, g["x"] - m), max(0, g["y"] - m),
                   min(im.width, g["x"] + g["w"] + m), min(im.height, g["y"] + g["h"] + m))
            st.crop = {"x": box[0], "y": box[1]}
            im = im.crop(box)
            im.save(st.last_shot)
            try:
                os.remove(raw)
            except OSError:
                pass
        else:
            shutil.move(raw, st.last_shot)
    except Exception:
        pass


# سطر xwininfo مثل: 0x400003 "Tk": ("tk" "Tk")  500x380+0+0  +0+0
_WIN_TREE_RE = re.compile(
    r'^\s*(0x[0-9a-fA-F]+)\s+"([^"]*)".*?\s(\d+)x(\d+)\+(-?\d+)\+(-?\d+).*$')


def _find_tk_window(env):
    """ابحث عن أكبر نافذة مرئية داخل Xvfb — أي تطبيق: Tk أو pygame/SDL أو Qt.

    سابقًا كان يبحث عن نافذة Tk فقط، لذلك نوافذ pygame لم تكن تُلتقط ولا تُقتص.
    """
    try:
        out = subprocess.run(["xwininfo", "-root", "-tree"], env=env,
                             capture_output=True, text=True, timeout=4,
                             errors="replace").stdout
        best = None
        for ln in out.splitlines():
            m = _WIN_TREE_RE.match(ln)
            if not m:
                continue
            wid, name, w, h, x, y = m.groups()
            w, h = int(w), int(h)
            if w < 60 or h < 60:
                continue  # تلميحات/أدوات صغيرة
            if w >= 3000 and h >= 2000:
                continue  # سطح المكتب نفسه
            area = w * h
            score = area + (20000 if ("Tk" in ln or "tk" in name.lower()) else 0)
            if best is None or score > best[0]:
                best = (score, wid)
        return best[1] if best else None
    except Exception:
        return None


@app.get("/api/run/<rid>/stream")
def api_stream(rid):
    st = RUNS.get(rid)
    if not st:
        return jsonify({"ok": False, "error": "unknown run"}), 404

    def gen():
        yield "retry: 3000\n\n"
        while True:
            try:
                kind, data = st.lines.get(timeout=20)
            except queue.Empty:
                yield ": ping\n\n"
                if st.status in ("done", "error", "killed") and st.eof_sent:
                    yield "event: end\ndata: {}\n\n"
                    return
                continue
            if kind == "eof":
                st.eof_sent = True
                payload = {"status": st.status, "mode": st.mode,
                           "turtle": st.turtle_payload, "tk": st.tk_payload,
                           "pygame": st.pygame_payload}
                yield f"event: eof\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                yield "event: end\ndata: {}\n\n"
                return
            if kind == "input":
                yield f"event: input\ndata: {json.dumps({'rid': rid})}\n\n"
                continue
            if kind == "ui":
                yield f"event: ui\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                continue
            if kind == "window":
                yield "event: window\ndata: {}\n\n"
                continue
            if kind == "exit":
                yield f"event: exit\ndata: {{}}\n\n"
                continue
            evt = "err" if kind == "err" else "out"
            yield f"event: {evt}\ndata: {json.dumps({'s': data}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(gen()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                             "Connection": "keep-alive"})


@app.post("/api/run/<rid>/input")
def api_input(rid):
    st = RUNS.get(rid)
    if not st:
        return jsonify({"ok": False, "error": "unknown"}), 404
    req = st.input_request
    if not req:
        return jsonify({"ok": False, "error": "لا ينتظر البرنامج إدخالًا"}), 409
    text = str((request.get_json(force=True, silent=True) or {}).get("text", ""))
    try:
        with open(req + ".done", "w", encoding="utf-8") as f:
            f.write(text + "\n")
        st.input_request = None
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/run/<rid>/stop")
def api_stop(rid):
    st = RUNS.get(rid)
    if not st:
        return jsonify({"ok": False, "error": "unknown"}), 404
    if st.status in ("done", "error", "killed") and st.eof_sent:
        return jsonify({"ok": True, "already": True})

    st.status = "killed"

    # 1) إشارة تعاونية: حلقة turtle/tkinter (mainloop/exitonclick) تقرأ ملف .stop
    if st.input_request:
        try:
            with open(st.input_request + ".done", "w") as f:
                pass
        except Exception:
            pass
    if st.ui_events:
        try:
            with open(st.ui_events + ".stop", "w") as f:
                f.write("1")
            with open(st.ui_events, "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "close"}) + "\n")
        except Exception:
            pass

    # 2) مهلة قصيرة ليخرج السكربت تنظيفًا (finally/atexit) ثم اقتل الشجرة كلها
    if st.proc is not None and st.proc.poll() is None:
        try:
            st.proc.wait(timeout=0.4)
        except Exception:
            pass
    _kill_tree(st)

    # 3) أغلق شاشة Xvfb إن وُجدت (وضع النافذة الحقيقية)
    if st.xvfb is not None and st.xvfb.poll() is None:
        try:
            st.xvfb.kill()
        except Exception:
            pass
    if not st.eof_sent:
        st.lines.put(("err", "\n[أُوقف التشغيل]\n"))
        st.lines.put(("eof", None))
    return jsonify({"ok": True})


@app.get("/api/run/<rid>/screen")
def api_screen(rid):
    st = RUNS.get(rid)
    if not st or not os.path.exists(st.last_shot):
        return jsonify({"ok": False, "error": "لا صورة"}), 404
    if not secrets.compare_digest(request.args.get("tok", ""), st.screen_token):
        return jsonify({"ok": False, "error": "رمز غير صالح"}), 403
    try:
        _capture(st)
    except Exception:
        pass
    with open(st.last_shot, "rb") as f:
        data = f.read()
    return Response(data, mimetype="image/png",
                    headers={"Cache-Control": "no-store"})


@app.get("/api/run/<rid>/token")
def api_screen_token(rid):
    st = RUNS.get(rid)
    if not st:
        return jsonify({"ok": False}), 404
    return jsonify({"ok": True, "token": st.screen_token, "geom": st.geom,
                    "crop": st.crop, "mode": st.mode,
                    "title": getattr(st, "win_title", None)})


@app.post("/api/run/<rid>/event")
def api_event(rid):
    st = RUNS.get(rid)
    if not st:
        return jsonify({"ok": False}), 404
    d = request.get_json(force=True, silent=True) or {}
    t = d.get("type")
    if st.mode == "window":
        # نكتب الأمر لملف الإدخال؛ التطبيق داخل Tk يقرأه ويولّد الحدث داخليًا
        # (أدق كثيرًا من xdotool في بيئة بلا مدير نوافذ).
        inp = st.input_file
        try:
            if t == "click":
                cx = int(d.get("x", 0)) + st.crop.get("x", 0)
                cy = int(d.get("y", 0)) + st.crop.get("y", 0)
                line = {"type": "click", "x": cx, "y": cy,
                        "button": int(d.get("button", 1))}
            elif t == "type":
                line = {"type": "type", "text": str(d.get("text", ""))}
            elif t == "key":
                line = {"type": "key", "key": str(d.get("key", "Return"))}
            elif t == "motion":
                line = {"type": "motion",
                        "x": int(d.get("x", 0)) + st.crop.get("x", 0),
                        "y": int(d.get("y", 0)) + st.crop.get("y", 0)}
            else:
                return jsonify({"ok": True, "ignored": True})
            with open(inp, "a", encoding="utf-8") as f:
                f.write(json.dumps(line) + "\n")
            return jsonify({"ok": True})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
    # Light mode: نكتب حدثًا يقرأه shim داخل عملية البرنامج (أزرار tkinter)
    if t == "call" and d.get("ref") and st.ui_events:
        try:
            with open(st.ui_events, "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "call", "ref": d["ref"],
                                    "args": d.get("args", [])}) + "\n")
            return jsonify({"ok": True})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "ignored": True})


# ───────────────────────────── الإكمال الذكي ─────────────────────────────
# نستخدم dir() الحقيقي على المكتبات المثبتة، فلا نحتاج قوائم يدوية ناقصة.
# أي حزمة تُثبَّت عبر pip تصبح أوامرها متاحة فورًا بعد إبطال الذاكرة المؤقتة.
try:
    from pyra_pypi_top import POPULAR as PYPI_POPULAR
except Exception:
    PYPI_POPULAR = []
PYPI_POPULAR_MAP = {n.lower(): (n, summary, ver) for n, summary, ver in PYPI_POPULAR}

PYPI_INDEX = {"names": None, "loading": False, "error": None, "at": 0.0}
PYPI_INDEX_LOCK = threading.Lock()
PYPI_INFO_CACHE = {}
PYPI_INFO_LOCK = threading.Lock()
PYPI_INDEX_PATH = os.path.join(WORKSPACES_DIR, ".pypi_names.txt")
PYPI_INDEX_TTL = 7 * 24 * 3600

COMPLETE_CACHE = {}
COMPLETE_LOCK = threading.Lock()
_COMPLETE_POOL = ThreadPoolExecutor(max_workers=4)
MODULES_CACHE = {"names": None}


def _load_members(module, attr=""):
    import builtins
    if module == "pygame" or module.startswith("pygame."):
        try:
            import shim_pygame
            obj = shim_pygame.install()
            parts = [x for x in module.split(".")[1:] if x]
            parts += [x for x in (attr or "").split(".") if x]
            for part in parts:
                obj = getattr(obj, part)
            return sorted([n for n in dir(obj)
                           if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                          key=str.lower)
        except Exception:
            pass
    # turtle/tkinter هنا يعملان عبر شيم PyMo (لا يحتاج tkinter الأصلي المثبت
    # على الخادم)، فنأخذ الأسماء من الشيم نفسه — أي الأوامر المدعومة فعلًا.
    if module in ("turtle", "tkinter", "Tkinter"):
        try:
            import shim_tk
            kind = "turtle" if module == "turtle" else "tkinter"
            if attr:
                kind += "." + attr
            names = shim_tk.api_names(kind)
            if names:
                return names
            return []          # وحدة turtle/tkinter تُخدم من الشيم دائمًا
        except Exception:
            pass
    mod = builtins if module in ("builtins", "__builtins__") else importlib.import_module(module)
    obj = mod
    if attr:
        for part in attr.split("."):
            obj = getattr(obj, part)
    names = [n for n in dir(obj)
             if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))]
    names.sort(key=lambda x: (x.lower(), x))
    return names


def _module_members(module, attr=""):
    """يرجع (members, error). يُنفَّذ الاستيراد في خيط مع مهلة حتى لا يعلّق الطلب."""
    key = (module, attr or "")
    with COMPLETE_LOCK:
        entry = COMPLETE_CACHE.get(key)
        if entry is None:
            fut = _COMPLETE_POOL.submit(_load_members, module, attr)
            entry = {"future": fut, "members": None, "error": None}
            COMPLETE_CACHE[key] = entry
    if entry["members"] is None and entry["error"] is None:
        try:
            entry["members"] = entry["future"].result(timeout=5.0)
        except FutureTimeout:
            return None, "timeout"          # الاستيراد ما زال جاريًا — أعد المحاولة لاحقًا
        except Exception as e:
            entry["error"] = str(e) or e.__class__.__name__
            entry["members"] = []
    return entry["members"] or [], entry["error"]


def invalidate_completion_cache():
    with COMPLETE_LOCK:
        COMPLETE_CACHE.clear()
    MODULES_CACHE["names"] = None
    try:
        importlib.invalidate_caches()
    except Exception:
        pass


def _get_ws_complete():
    try:
        import pyra_ws_complete
        return pyra_ws_complete
    except Exception:
        return None


def _fallback_is_ws_module(ws_dir, mod_name):
    if not ws_dir or not mod_name:
        return False
    parts = [p for p in str(mod_name).split(".") if p]
    if not parts or not all(p.isidentifier() for p in parts):
        return False
    try:
        real_root = os.path.realpath(ws_dir)
        base = os.path.join(real_root, *parts)
        for cand in (base + ".py", os.path.join(base, "__init__.py")):
            rc = os.path.realpath(cand)
            if rc.startswith(real_root + os.sep) and os.path.isfile(rc):
                return True
    except Exception:
        return False
    return False


def _fallback_list_ws_modules(ws_dir):
    if not ws_dir:
        return []
    out = []
    try:
        real_root = os.path.realpath(ws_dir)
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


def _resolve_req_ws_dir():
    raw = request.args.get("ws", "").strip()
    if not raw:
        return None
    try:
        return _normalize_ws(raw)
    except Exception:
        return None


@app.get("/api/modules")
def api_modules():
    """أسماء الوحدات القياسية والمثبّتة + ملفات المشروع الحالي — لإكمال سطر import/from."""
    if MODULES_CACHE["names"] is None:
        names = set(getattr(sys, "stdlib_module_names", ()))
        try:
            import pkgutil
            for m in pkgutil.iter_modules():
                names.add(m.name)
        except Exception:
            pass
        for extra in ("turtle", "tkinter", "pygame", "pygame.display", "pygame.draw",
                      "pygame.event", "pygame.key", "pygame.mouse", "pygame.font",
                      "pygame.time", "pygame.image", "pygame.transform", "pygame.sprite",
                      "pygame.mixer", "pygame.math", "pygame.mask", "pygame.gfxdraw",
                      "pygame.locals", "pygame.constants", "pygame.version", "pygame.joystick",
                      "pygame.cursors", "pygame.scrap"):
            names.add(extra)
        MODULES_CACHE["names"] = sorted(names, key=str.lower)
    ws_dir = _resolve_req_ws_dir()
    wsc = _get_ws_complete()
    ws_mods = (wsc.list_ws_modules(ws_dir) if wsc else _fallback_list_ws_modules(ws_dir)) if ws_dir else []
    merged = sorted(set(MODULES_CACHE["names"]) | set(ws_mods), key=str.lower)
    return jsonify({"ok": True, "modules": merged, "workspace_modules": ws_mods})


@app.get("/api/complete")
def api_complete():
    """أعضاء أي وحدة/صنف مثبّت أو ملف محلي: /api/complete?module=H&ws=..."""
    ws_dir = _resolve_req_ws_dir()
    wsc = _get_ws_complete()
    modules = request.args.get("modules", "").strip()
    if modules:
        out = {}
        for name in [x.strip() for x in modules.split(",") if x.strip()][:40]:
            valid = wsc.is_valid_module_name(name) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w\.]*", name))
            if not valid:
                continue
            if wsc and ws_dir and name not in ("builtins", "turtle", "tkinter", "Tkinter") and not name.startswith("pygame"):
                ws_found, ws_members = wsc.ws_module_members(ws_dir, name, "")
                if ws_found:
                    out[name] = ws_members
                    continue
            members, _err = _module_members(name)
            out[name] = members or []
        return jsonify({"ok": True, "modules": out})

    module = request.args.get("module", "").strip()
    attr = request.args.get("attr", "").strip()
    mod_ok = wsc.is_valid_module_name(module) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w\.]*", module or ""))
    if not mod_ok:
        return jsonify({"ok": False, "error": "اسم وحدة غير صالح"}), 400
    if attr:
        attr_ok = wsc.is_valid_attr_path(attr) if wsc else bool(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", attr))
        if not attr_ok:
            attr = ""
    if wsc and ws_dir and module not in ("builtins", "turtle", "tkinter", "Tkinter") and not module.startswith("pygame"):
        ws_found, ws_members = wsc.ws_module_members(ws_dir, module, attr)
        if ws_found:
            return jsonify({"ok": True, "module": module, "attr": attr or None,
                            "members": ws_members, "pending": False, "missing": False,
                            "local": True, "error": None})
    members, err = _module_members(module, attr)
    return jsonify({"ok": True, "module": module, "attr": attr or None,
                    "members": members or [], "pending": err == "timeout",
                    "missing": bool(err and err != "timeout"),
                    "error": err if err else None})


# ───────────────────────────── حالة استيراد الوحدات ─────────────────────────────
@app.get("/api/imports")
def api_imports():
    """هل الوحدات التي يستوردها كود المستخدم مثبتة أو موجودة محليًا؟ (لا يستوردها فعليًا)"""
    names = request.args.get("modules", "")
    ws_dir = _resolve_req_ws_dir()
    wsc = _get_ws_complete()
    out = {}
    for raw in [x.strip() for x in names.split(",") if x.strip()][:40]:
        valid = wsc.is_valid_module_name(raw) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w.]*", raw))
        if not valid:
            continue
        top = raw.split(".")[0]
        if top in pyra_features.SHIM_MODULES or top in ("builtins", "__future__"):
            out[raw] = {"installed": True, "stdlib": True, "error": None}
            continue
        if ws_dir and ((wsc and (wsc.is_ws_module(ws_dir, raw) or wsc.is_ws_module(ws_dir, top)))
                       or _fallback_is_ws_module(ws_dir, raw) or _fallback_is_ws_module(ws_dir, top)):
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
    return jsonify({"ok": True, "modules": out})


# ───────────────────────────── توقيع الدوال (Signature Help) ─────────────────────────────
SIG_CACHE = {}
SIG_LOCK = threading.Lock()


def _sig_names(text):
    """استخرج أسماء الوسائط من نص توقيع."""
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


@app.get("/api/signature")
def api_signature():
    module = request.args.get("module", "builtins").strip() or "builtins"
    name = request.args.get("name", "").strip()
    ws_dir = _resolve_req_ws_dir()
    wsc = _get_ws_complete()
    mod_ok = wsc.is_valid_module_name(module) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w.]*", module))
    nm_ok = (bool(name) and wsc.is_valid_attr_path(name)) if wsc else bool(re.fullmatch(r"[A-Za-z_][\w.]*", name))
    if not mod_ok or not nm_ok:
        return jsonify({"ok": False, "error": "اسم غير صالح"}), 400
    if wsc and ws_dir and module != "builtins":
        ws_found, ws_payload = wsc.ws_symbol_signature(ws_dir, module, name)
        if ws_found:
            return jsonify({"ok": True, **(ws_payload or {"module": module, "name": name, "signatures": [], "doc": ""})})
    key = (module, name)
    with SIG_LOCK:
        ent = SIG_CACHE.get(key)
    if ent and time.time() - ent[0] < 12 * 3600:
        return jsonify({"ok": True, **ent[1]})
    special = None
    if module in ("tkinter", "Tkinter"):
        try:
            import shim_tk
            special = shim_tk.signature_info(module, name)
        except Exception:
            special = None
    if special:
        payload = {"module": module, "name": name, **special}
        with SIG_LOCK:
            SIG_CACHE[key] = (time.time(), payload)
        return jsonify({"ok": True, **payload})
    try:
        if module == "builtins":
            import builtins as mod
        elif module in ("turtle", "tkinter", "Tkinter"):
            import shim_tk as mod
        elif module == "pygame" or module.startswith("pygame."):
            import shim_pygame
            mod = shim_pygame.install()
            for part in module.split(".")[1:]:
                mod = getattr(mod, part)
        else:
            mod = importlib.import_module(module)
        obj = mod
        for part in name.split("."):
            obj = getattr(obj, part)
        payload = {"module": module, "name": name, **_signature_info(name.split(".")[-1], obj)}
    except Exception as e:
        payload = {"module": module, "name": name, "signatures": [], "doc": "", "error": str(e)}
    with SIG_LOCK:
        SIG_CACHE[key] = (time.time(), payload)
    return jsonify({"ok": True, **payload})


# ───────────────────────────── فهرس PyPI (كل الحزم) ─────────────────────────────
def _pypi_load_index():
    """حمّل فهرس PyPI المبسّط مرة كل أسبوع واكتب أسماء الحزم في كاش محلي."""
    try:
        names = None
        try:
            if os.path.isfile(PYPI_INDEX_PATH) and \
                    time.time() - os.path.getmtime(PYPI_INDEX_PATH) < PYPI_INDEX_TTL:
                with open(PYPI_INDEX_PATH, "r", encoding="utf-8") as f:
                    names = [ln.strip() for ln in f if ln.strip()]
        except Exception:
            names = None
        if not names:
            req = urllib.request.Request("https://pypi.org/simple/",
                                         headers={"User-Agent": "pip/24.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                html = r.read().decode("utf-8", "replace")
            found = re.findall(r'href="/simple/([^"/]+)/"', html)
            names = sorted({urllib.parse.unquote(x).strip().lower()
                            for x in found if x})
            try:
                os.makedirs(os.path.dirname(PYPI_INDEX_PATH), exist_ok=True)
                tmp = PYPI_INDEX_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write("\n".join(names))
                os.replace(tmp, PYPI_INDEX_PATH)
            except Exception:
                pass
        PYPI_INDEX["names"] = names
        PYPI_INDEX["at"] = time.time()
        PYPI_INDEX["error"] = None
    except Exception as e:
        PYPI_INDEX["error"] = str(e)
    finally:
        PYPI_INDEX["loading"] = False


def _pypi_search_names(q, limit):
    """ابحث في فهرس الأسماء: مطابق البداية أولًا ثم أي احتواء."""
    names = PYPI_INDEX["names"] or []
    starts, contains = [], []
    for n in names:
        if n.startswith(q):
            starts.append(n)
            if len(starts) >= limit:
                break
        elif q in n and len(contains) < limit:
            contains.append(n)
    return (starts + contains)[:limit]


@app.get("/api/pypi/search")
def api_pypi_search():
    q = request.args.get("q", "").strip().lower()
    try:
        limit = min(60, max(1, int(request.args.get("limit", "30"))))
    except ValueError:
        limit = 30
    if not q:
        results = [{"name": n, "summary": s, "version": v, "popular": True}
                   for n, s, v in PYPI_POPULAR[:40]]
        return jsonify({"ok": True, "pending": False, "results": results,
                        "source": "popular"})
    with PYPI_INDEX_LOCK:
        if PYPI_INDEX["names"] is None and not PYPI_INDEX["loading"]:
            PYPI_INDEX["loading"] = True
            threading.Thread(target=_pypi_load_index, daemon=True).start()
        ready = PYPI_INDEX["names"] is not None
        err = PYPI_INDEX["error"]
    if not ready:
        pop = [{"name": n, "summary": s, "version": v, "popular": True}
               for n, s, v in PYPI_POPULAR
               if q in n.lower() or q in (s or "").lower()][:limit]
        return jsonify({"ok": True, "pending": True, "results": pop,
                        "error": err, "source": "popular"})
    picked = _pypi_search_names(q, limit)
    results = []
    for n in picked:
        p = PYPI_POPULAR_MAP.get(n)
        results.append({"name": n,
                        "summary": p[1] if p else "",
                        "version": p[2] if p else "",
                        "popular": bool(p)})
    return jsonify({"ok": True, "pending": False, "results": results,
                    "source": "pypi"})


@app.get("/api/pypi/info")
def api_pypi_info():
    name = request.args.get("name", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,99}", name):
        return jsonify({"ok": False, "error": "اسم غير صالح"}), 400
    key = name.lower()
    with PYPI_INFO_LOCK:
        cached = PYPI_INFO_CACHE.get(key)
    if cached and time.time() - cached[0] < 86400:
        return jsonify({"ok": True, "info": cached[1], "cached": True})
    info = {"name": name, "version": "", "summary": ""}
    p = PYPI_POPULAR_MAP.get(key)
    if p:
        info.update({"name": p[0], "summary": p[1], "version": p[2]})
    try:
        req = urllib.request.Request(
            "https://pypi.org/pypi/%s/json" % urllib.parse.quote(name),
            headers={"User-Agent": "pyra-ide"})
        with urllib.request.urlopen(req, timeout=6) as r:
            d = json.load(r).get("info", {})
        info["version"] = d.get("version") or info["version"]
        info["summary"] = d.get("summary") or info["summary"]
        info["home"] = d.get("home_page") or d.get("project_url") or ""
    except Exception as e:
        info["error"] = str(e)
    with PYPI_INFO_LOCK:
        PYPI_INFO_CACHE[key] = (time.time(), info)
    return jsonify({"ok": True, "info": info})


# ───────────────────────────── فحص الصياغة وتوافق Tkinter ─────────────────────────────
@app.get("/api/tk/compat")
def api_tk_compat():
    try:
        import shim_tk
        matrix = shim_tk.compat_matrix()
        warnings = shim_tk.get_compat_warnings()
        strict = shim_tk._is_strict()
    except Exception:
        matrix, warnings, strict = {}, [], False
    return jsonify({"ok": True, "matrix": matrix, "warnings": warnings, "strict": strict})


@app.post("/api/tk/strict")
def api_tk_strict():
    d = request.get_json(force=True, silent=True) or {}
    on = bool(d.get("strict", False))
    os.environ["PYRA_TK_STRICT"] = "1" if on else "0"
    return jsonify({"ok": True, "strict": on})


@app.post("/api/lint")
def api_lint():
    """فحص نحوي ودلالي ساكن مع نطاقات متطابقة للمحرر desktop/Android."""
    d = request.get_json(force=True, silent=True) or {}
    code = str(d.get("code", ""))[:200000]
    errors = pyra_features.lint_syntax(code)
    if not errors:
        try:
            import ast as _ast
            tree = _ast.parse(code, "<editor>")
        except Exception:
            tree = None
        if tree is not None:
            # Keep independent analyzers independent: a failure in one must not
            # erase diagnostics from the others.
            try:
                errors.extend(pyra_features.find_undefined_names(tree, code))
            except Exception:
                pass
            try:
                import pyra_tk_lint
                errors.extend(pyra_tk_lint.check_tk_compat(tree))
            except Exception:
                pass
    return jsonify({"ok": True, "errors": errors})


# ───────────────────────────── pip ─────────────────────────────
PIP_JOBS = {}


@app.get("/api/packages")
def api_packages():
    q = request.args.get("q", "").strip().lower()
    items = {}
    try:
        for m in pkgutil.iter_modules():
            if m.name and not m.name.startswith("_"):
                items[m.name] = {"name": m.name}
    except Exception:
        pass
    try:
        from importlib import metadata
        for dist in metadata.distributions():
            nm = dist.metadata.get("Name") or ""
            if not nm:
                continue
            items[nm.lower()] = {"name": nm, "version": dist.version,
                                 "summary": (dist.metadata.get("Summary") or "")[:100]}
    except Exception:
        pass
    out = list(items.values())
    if q:
        out = [p for p in out if q in p["name"].lower() or q in (p.get("summary") or "").lower()]
    out.sort(key=lambda p: p["name"].lower())
    return jsonify({"ok": True, "count": len(out), "packages": out[:500]})


PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,99}"
                    r"(\[[A-Za-z0-9,._\-]+\])?"
                    r"((?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9.*+!_\-]{1,40})?$")


_PIP_IMPORT_MAP = {
    "pillow": "PIL", "opencv-python": "cv2", "opencv-python-headless": "cv2",
    "scikit-learn": "sklearn", "beautifulsoup4": "bs4", "python-dateutil": "dateutil",
    "pyyaml": "yaml", "python-docx": "docx", "python-pptx": "pptx",
    "pymupdf": "fitz", "psycopg2-binary": "psycopg2", "kafka-python": "kafka",
    "python-telegram-bot": "telegram", "discord.py": "discord", "yt-dlp": "yt_dlp",
    "pyzmq": "zmq", "python-socketio": "socketio",
    "google-api-python-client": "googleapiclient",
    "pandas-datareader": "pandas_datareader", "python-multipart": "multipart",
    "scikit-image": "skimage", "imageio-ffmpeg": "imageio_ffmpeg",
}


def _pip_import_check(pkgs):
    import importlib
    try:
        importlib.invalidate_caches()
    except Exception:
        pass
    for pkg in pkgs:
        base = re.split(r"[<>=!~ ]", pkg, 1)[0].strip()
        if not base:
            continue
        mod = _PIP_IMPORT_MAP.get(base.lower(), base.replace("-", "_"))
        try:
            m = importlib.import_module(mod)
            names = [x for x in dir(m)
                     if not x.startswith("_") or (x.startswith("__") and x.endswith("__"))]
            return ("✓ استيراد ناجح: %s — %d أمرًا متاحًا للإكمال تلقائيًا"
                    % (mod, len(names)))
        except Exception as e:
            return ("⚠ تم التثبيت لكن الاستيراد فشل: %s — قد لا تعمل هذه الحزمة "
                    "على هذه المنصة" % e)
    return ""


@app.post("/api/pip/install")
def api_pip_install():
    d = request.get_json(force=True, silent=True) or {}
    pkgs = d.get("packages") or []
    if isinstance(pkgs, str):
        pkgs = re.split(r"[,\s]+", pkgs)
    clean = []
    for p in pkgs[:15]:
        p = str(p).strip()
        if not p:
            continue
        if not PKG_RE.match(p):
            return jsonify({"ok": False, "error": f"اسم حزمة غير صالح: {p}"}), 400
        clean.append(p)
    if not clean:
        return jsonify({"ok": False, "error": "أدخل اسم حزمة واحدة على الأقل"}), 400
    job = secrets.token_hex(8)
    PIP_JOBS[job] = {"lines": [], "done": False, "code": None}
    ent = PIP_JOBS[job]

    def work():
        cmd = [sys.executable, "-m", "pip", "install", "--no-input",
               "--disable-pip-version-check"] + clean
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace", bufsize=1)
            for ln in proc.stdout:
                ent["lines"].append(ln.rstrip("\n"))
                if len(ent["lines"]) > 2000:
                    del ent["lines"][:1000]
            ent["code"] = proc.wait()
            if ent["code"] == 0:
                try:
                    msg = _pip_import_check(clean)
                    if msg:
                        ent["lines"].append(msg)
                except Exception:
                    pass
        except Exception as e:
            ent["lines"].append(f"[خطأ] {e}")
            ent["code"] = 1
        finally:
            # أوامر الحزمة الجديدة تظهر في الإكمال فورًا
            invalidate_completion_cache()
            ent["done"] = True

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True, "job": job, "cmd": "pip install " + " ".join(clean)})


@app.get("/api/pip/log/<job>")
def api_pip_log(job):
    ent = PIP_JOBS.get(job)
    if not ent:
        return jsonify({"ok": False}), 404
    start = int(request.args.get("start", 0))
    lines = ent["lines"][start:]
    return jsonify({"ok": True, "lines": lines, "next": start + len(lines),
                    "done": ent["done"], "code": ent["code"]})


@app.post("/api/pip/uninstall")
def api_pip_uninstall():
    name = str((request.get_json(force=True, silent=True) or {}).get("name", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]{0,99}", name):
        return jsonify({"ok": False, "error": "اسم غير صالح"}), 400
    try:
        p = subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", name],
                           capture_output=True, text=True, timeout=120)
        invalidate_completion_cache()
        return jsonify({"ok": p.returncode == 0,
                        "output": (p.stdout + p.stderr)[-4000:]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ───────────────────────── مشروع المهارات والتبعيات ─────────────────────────
def _skills_payload(data, method="GET"):
    workspace = data.get("workspace") or DEFAULT_WORKSPACE
    root = workspace_root(workspace)
    if method == "GET":
        return {"ok": True, "skills": pyra_features.list_skills(root)}, 200
    action = str(data.get("action") or "save").strip().lower()
    try:
        if action in ("delete", "remove"):
            result = pyra_features.delete_skill(root, str(data.get("id") or ""))
            return {"ok": True, **result}, 200
        if action == "import":
            value = data.get("skill")
            if value is None:
                value = data.get("content") if data.get("content") is not None else data
            skill = pyra_features.import_skill(root, value)
            return {"ok": True, "imported": True, "skill": skill}, 200
        skill = pyra_features.save_skill(root, data.get("skill") or data)
        return {"ok": True, "skill": skill}, 200
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": str(exc)}, 400


@app.get("/api/skills")
def api_skills_get():
    try:
        payload, status = _skills_payload(request.args.to_dict(), "GET")
        return jsonify(payload), status
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/skills")
def api_skills_post():
    try:
        payload, status = _skills_payload(request.get_json(force=True, silent=True) or {}, "POST")
        return jsonify(payload), status
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.delete("/api/skills")
def api_skills_delete():
    try:
        data = request.args.to_dict()
        data["action"] = "delete"
        payload, status = _skills_payload(data, "POST")
        return jsonify(payload), status
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


def _dependencies_payload(data):
    workspace = data.get("workspace") or DEFAULT_WORKSPACE
    root = workspace_root(workspace)
    code = data.get("code")
    name = str(data.get("name") or "").strip()
    if code is None and name:
        path = safe_path(workspace, name)
        if not os.path.isfile(path):
            raise ValueError("الملف غير موجود")
        if not name.lower().endswith(".py"):
            raise ValueError("يمكن فحص ملفات Python فقط")
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            code = handle.read()
    missing = pyra_features.find_missing_dependencies(str(code or ""), root)
    return {"ok": True, "workspace": workspace, "missing": missing, "count": len(missing)}


@app.post("/api/dependencies")
def api_dependencies():
    try:
        return jsonify(_dependencies_payload(request.get_json(force=True, silent=True) or {}))
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


# ───────────────────────────── الوكيل الذكي (AI) ─────────────────────────────
# Keys never enter this store.  The browser sends a key only with an individual
# provider request; it is discarded when that request finishes.
AI_APPROVALS = pyra_ai.ApprovalManager()


def _ai_handlers(root):
    def run_handler(args):
        path, rel = pyra_ai.resolve_path(root, args["path"])
        rid = secrets.token_hex(8)
        st = RunState(rid, "subprocess", os.path.dirname(path))
        with RUNS_LOCK:
            RUNS[rid] = st
        _start_subprocess(st, path)
        output = []
        finished = False
        deadline = time.time() + 12
        try:
            while time.time() < deadline and not finished:
                try:
                    kind, data = st.lines.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind in ("out", "err"):
                    output.append(str(data or ""))
                elif kind == "input":
                    # An AI run has no interactive terminal.  Stop rather than
                    # leaving a background process waiting for input forever.
                    output.append("\n[أُوقف التشغيل: البرنامج ينتظر إدخالًا]\n")
                    st.status = "killed"
                    _kill_tree(st)
                elif kind == "eof":
                    finished = True
            if not finished:
                st.status = "killed"
                output.append("\n[انتهت مهلة تشغيل الوكيل]\n")
                _kill_tree(st)
                # The worker emits eof after terminating the process.
                end = time.time() + 2
                while time.time() < end:
                    try:
                        kind, data = st.lines.get(timeout=0.1)
                    except queue.Empty:
                        if st.status in ("done", "error", "killed"):
                            break
                        continue
                    if kind in ("out", "err"):
                        output.append(str(data or ""))
                    if kind == "eof":
                        break
            return {"ok": st.status == "done", "status": st.status,
                    "path": rel, "output": "".join(output)[-16000:]}
        finally:
            with RUNS_LOCK:
                RUNS.pop(rid, None)
            _cleanup_run_files(st)

    def pip_handler(args, uninstall=False):
        packages = pyra_ai._packages([args["name"]] if uninstall else args.get("packages"))
        if uninstall:
            cmd = [sys.executable, "-m", "pip", "uninstall", "-y", "--no-input",
                   "--disable-pip-version-check"] + packages
            operation = "pip uninstall " + " ".join(packages)
        else:
            cmd = [sys.executable, "-m", "pip", "install", "--no-input",
                   "--disable-pip-version-check", "--upgrade"] + packages
            operation = "pip install --upgrade " + " ".join(packages)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
            output = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode == 0:
                invalidate_completion_cache()
            return {"ok": proc.returncode == 0, "operation": operation,
                    "returncode": proc.returncode, "output": output[-16000:]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "operation": operation,
                    "error": "انتهت مهلة pip (120 ثانية)"}
        except Exception as exc:
            return {"ok": False, "operation": operation, "error": str(exc)}

    return {
        "run_file": run_handler,
        "install_package": lambda args: pip_handler(args, uninstall=False),
        "uninstall_package": lambda args: pip_handler(args, uninstall=True),
    }


def _ai_execute(workspace, tool, args):
    root = workspace_root(workspace)
    return pyra_ai.execute_tool(root, tool, args, _ai_handlers(root))


@app.get("/api/ai/providers")
def api_ai_providers():
    return jsonify({"ok": True, "providers": pyra_ai.provider_public_config()})


@app.post("/api/ai/models")
def api_ai_models():
    d = request.get_json(force=True, silent=True) or {}
    key = str(d.get("apiKey") or "")
    try:
        result = pyra_ai.fetch_models(d.get("provider"), key, d.get("keyType") or "auto")
        return jsonify(result)
    except pyra_ai.ProviderError as exc:
        error = str(exc).replace(key, "[redacted]") if key else str(exc)
        return jsonify({"ok": False, "error": error, "providerStatus": exc.status}), 502
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/ai/chat")
def api_ai_chat():
    d = request.get_json(force=True, silent=True) or {}
    key = str(d.get("apiKey") or "")
    try:
        root = workspace_root(d.get("workspace") or DEFAULT_WORKSPACE)
        files = pyra_ai.project_snapshot(root)
        context = ("المشروع المحدد: %s\nالملفات المتاحة حاليًا (استعمل الأدوات للقراءة):\n%s"
                   % (d.get("workspace") or DEFAULT_WORKSPACE,
                      "\n".join("- " + f["path"] for f in files) or "(لا ملفات)"))
        skills = pyra_features.skill_context(root)
        if skills:
            context += "\n\nالمهارات المفعّلة في المشروع (تعليمات، لا كود تنفيذ):\n" + skills
        message = pyra_ai.call_provider(
            d.get("provider"), d.get("model"), key, d.get("messages") or [], context)
        return jsonify({"ok": True, "message": message})
    except pyra_ai.ProviderError as exc:
        error = str(exc).replace(key, "[redacted]") if key else str(exc)
        return jsonify({"ok": False, "error": error, "providerStatus": exc.status}), 502
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/ai/tool")
def api_ai_tool():
    d = request.get_json(force=True, silent=True) or {}
    workspace = d.get("workspace") or DEFAULT_WORKSPACE
    tool = str(d.get("tool") or "")
    args = d.get("args") or {}
    try:
        root = workspace_root(workspace)
        pyra_ai.validate_tool(root, tool, args)
        if tool in pyra_ai.SENSITIVE_TOOLS:
            approval_id = AI_APPROVALS.create(workspace, tool, args)
            return jsonify({"ok": True, "approval_required": True,
                            "approval_id": approval_id,
                            "operation": pyra_ai.operation_description(tool, args) + " — المشروع: " + str(workspace)})
        return jsonify(_ai_execute(workspace, tool, args))
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.post("/api/ai/approve")
def api_ai_approve():
    d = request.get_json(force=True, silent=True) or {}
    confirmed = d.get("confirmed") is True
    entry = AI_APPROVALS.consume(d.get("approval_id"), confirmed)
    if not entry:
        return jsonify({"ok": False, "error": "موافقة غير صالحة أو منتهية"}), 400
    if not confirmed:
        return jsonify({"ok": False, "cancelled": True,
                        "error": "ألغى المستخدم العملية؛ لم يتم تنفيذها"}), 200
    item = entry["item"]
    try:
        return jsonify(_ai_execute(item["workspace"], item["tool"], item["args"]))
    except (ValueError, TypeError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.errorhandler(404)
def nf(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "not found"}), 404
    return send_from_directory(STATIC_DIR, "index.html")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="PyMo IDE")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    ap.add_argument("--host", default=os.environ.get("PYRA_HOST", "0.0.0.0"))
    ap.add_argument("--password", default=AUTH_PASSWORD)
    ap.add_argument("--timeout", type=int, default=RUN_TIMEOUT)
    args = ap.parse_args()
    if args.password:
        AUTH_PASSWORD = args.password
    RUN_TIMEOUT = args.timeout
    os.makedirs(WORKSPACES_DIR, exist_ok=True)
    print(f"\n  ⚡ PyMo IDE → http://127.0.0.1:{args.port}/\n")
    app.run(host=args.host, port=args.port, threaded=True, debug=False)
