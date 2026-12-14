#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pyra IDE — بايثون كامل في المتصفح: محرر أكواد احترافي + تشغيل تفاعلي +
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
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from flask import (Flask, Response, jsonify, request, send_from_directory,
                   stream_with_context)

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
                f.write("# مرحبًا في Pyra\nprint('مرحبا بالعالم!')\n")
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
    name = str(d.get("name", "")).strip()
    try:
        p = workspace_root(name)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    _seed_workspace(p)
    rel = os.path.relpath(p, os.path.realpath(WORKSPACES_DIR)).replace(os.sep, "/")
    return jsonify({"ok": True, "name": rel, "path": p})


def safe_path(ws, rel):
    root = workspace_root(ws)
    if not rel:
        return root
    p = os.path.realpath(os.path.join(root, rel))
    if p != root and not p.startswith(root + os.sep):
        raise ValueError("مسار غير مسموح")
    return p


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
SAFE_EXT = (".py", ".txt", ".json", ".md", ".csv", ".html", ".css", ".js", ".svg")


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
        for name in sorted(os.listdir(root)):
            if name.startswith("."):
                continue
            p = os.path.join(root, name)
            if os.path.isfile(p):
                items.append({"name": name, "size": os.path.getsize(p)})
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
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/file")
def api_file_save():
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("name", ""))
    if not name.lower().endswith(SAFE_EXT):
        return jsonify({"ok": False, "error": "امتداد غير مسموح"}), 400
    try:
        p = safe_path(d.get("ws", DEFAULT_WORKSPACE), name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(d.get("content", "")))
        return jsonify({"ok": True})
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.delete("/api/file")
def api_file_delete():
    try:
        p = safe_path(request.args.get("ws", DEFAULT_WORKSPACE), request.args.get("name", ""))
        if os.path.isfile(p):
            os.remove(p)
        return jsonify({"ok": True})
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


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
    """يقرأ المخرجات حرفًا حرفًا ويجمعها أسطرًا، مع إرسال قطع بحجم 64K
    حتى لا تتجمد الطرفية أثناء توليد مخرجات ضخمة على سطر واحد (JSON مثلًا).
    يعيد (chunk, is_line_end).
    """
    buf = ""
    while True:
        ch = stream.read(1)
        if not ch:
            if buf:
                yield (buf, True)
            return
        if isinstance(ch, bytes):
            ch = ch.decode("utf-8", "replace")
        if ch in ("\n", "\r"):
            if buf:
                yield (buf, True)
                buf = ""
            continue
        buf += ch
        if len(buf) >= 65536:
            yield (buf, False)
            buf = ""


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
                           "turtle": st.turtle_payload, "tk": st.tk_payload}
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
                    "crop": st.crop, "mode": st.mode})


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
COMPLETE_CACHE = {}
COMPLETE_LOCK = threading.Lock()
_COMPLETE_POOL = ThreadPoolExecutor(max_workers=4)
MODULES_CACHE = {"names": None}


def _load_members(module, attr=""):
    import builtins
    # turtle/tkinter هنا يعملان عبر شيم Pyra (لا يحتاج tkinter الأصلي المثبت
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
    names = [n for n in dir(obj) if not n.startswith("_")]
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


@app.get("/api/modules")
def api_modules():
    """أسماء الوحدات القياسية والمثبّتة — لإكمال سطر import/from."""
    if MODULES_CACHE["names"] is None:
        names = set(getattr(sys, "stdlib_module_names", ()))
        try:
            import pkgutil
            for m in pkgutil.iter_modules():
                names.add(m.name)
        except Exception:
            pass
        for extra in ("turtle", "tkinter"):
            names.add(extra)
        MODULES_CACHE["names"] = sorted(names, key=str.lower)
    return jsonify({"ok": True, "modules": MODULES_CACHE["names"]})


@app.get("/api/complete")
def api_complete():
    """أعضاء أي وحدة/صنف مثبّت: /api/complete?module=pandas أو ?module=turtle&attr=Turtle"""
    modules = request.args.get("modules", "").strip()
    if modules:
        out = {}
        for name in [x.strip() for x in modules.split(",") if x.strip()][:40]:
            if not re.fullmatch(r"[A-Za-z_][\w\.]*", name):
                continue
            members, _err = _module_members(name)
            out[name] = members or []
        return jsonify({"ok": True, "modules": out})

    module = request.args.get("module", "").strip()
    attr = request.args.get("attr", "").strip()
    if not re.fullmatch(r"[A-Za-z_][\w\.]*", module or ""):
        return jsonify({"ok": False, "error": "اسم وحدة غير صالح"}), 400
    if attr and not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", attr):
        attr = ""
    members, err = _module_members(module, attr)
    return jsonify({"ok": True, "module": module, "attr": attr or None,
                    "members": members or [], "pending": err == "timeout",
                    "missing": bool(err and err != "timeout"),
                    "error": err if err else None})


# ───────────────────────────── فحص الصياغة ─────────────────────────────
@app.post("/api/lint")
def api_lint():
    """فحص نحوي سريع بلا تنفيذ (compile فقط) — يغذّي الخط الأحمر في المحرر."""
    d = request.get_json(force=True, silent=True) or {}
    code = str(d.get("code", ""))[:200000]
    errors = []
    try:
        compile(code, "<editor>", "exec")
    except SyntaxError as e:
        errors.append({
            "line": max(0, (e.lineno or 1) - 1),
            "col": max(0, (e.offset or 1) - 1),
            "msg": e.msg or "خطأ في الصياغة",
            "text": (e.text or "").rstrip(),
        })
    except (ValueError, OverflowError) as e:
        errors.append({"line": 0, "col": 0, "msg": str(e), "text": ""})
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


@app.errorhandler(404)
def nf(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "not found"}), 404
    return send_from_directory(STATIC_DIR, "index.html")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Pyra IDE")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    ap.add_argument("--host", default=os.environ.get("PYRA_HOST", "0.0.0.0"))
    ap.add_argument("--password", default=AUTH_PASSWORD)
    ap.add_argument("--timeout", type=int, default=RUN_TIMEOUT)
    args = ap.parse_args()
    if args.password:
        AUTH_PASSWORD = args.password
    RUN_TIMEOUT = args.timeout
    os.makedirs(WORKSPACES_DIR, exist_ok=True)
    print(f"\n  ⚡ Pyra IDE → http://127.0.0.1:{args.port}/\n")
    app.run(host=args.host, port=args.port, threaded=True, debug=False)
