"""
PyMo Light — shim لمحاكاة tkinter و turtle فوق قماش (canvas) داخل المتصفح.

يُفعَّل تلقائيًا عندما تكون البيئة بلا شاشة (مثل الخادم السحابي)، فتظهر
واجهة Tk وتُرسم سلاحف turtle داخل صفحة PyMo مباشرة.

الطريقة: أي أداة تُبنى تُسجَّل، وعند mainloop()/update()/نهاية السكربت
تُبَث الحالة إلى الخادم على شكل أسطر JSON مميزة بعلامة MAGIC، فيمررها
الخادم إلى المتصفح ليرسمها على canvas.

القيود: تفاعل حي (نقر/كتابة) تقريبي، وتعمل السلاحف والأشكال الثابتة.
إن وُجدت شاشة حقيقية (Xvfb/سطح مكتب) يعمل tkinter/turtle الحقيقيان بدلًا منه.
"""

import builtins
import json
import math
import re
import sys
import threading
import time
import types

MAGIC = "@@PYRA-UI@@"

# ────────────────────────── بث الحالة ──────────────────────────
_refs = {}
_VALUE_ONLY_REFS = set()
_next = [0]

# جدولة after() الحقيقية (بدل التنفيذ الفوري الذي يسبب RecursionError)
_AFTER_JOBS = []
_AFTER_NEXT = [1]

# ───────────────────── حركة turtle الحقيقية ─────────────────────
# tracer(0) يوقف التحديث التلقائي؛ tracer(n) يحدّث كل n خطوة.
# speed(0..10) يضبط سرعة الحركة بالبكسل/ثانية بسلاسة ثابتة طوال الرسم (بدون قفز مفاجئ).
_SCREEN_TRACER = [1]
_SCREEN_DELAY_MS = [None]
_ANIM_BUDGET = [180.0]
_DRAW_COUNT = [0]
_LAST_FLUSH = [0.0]
# سرعة الحركة بالبكسل في الثانية لكل درجة speed (0 = فوري، 1 = أبطأ، 3 = افتراضي، 10 = سريع)
_SPEED_PX_PER_SEC = {
    0: 0.0,
    1: 220.0,
    2: 320.0,
    3: 460.0,
    4: 620.0,
    5: 800.0,
    6: 1050.0,
    7: 1350.0,
    8: 1750.0,
    9: 2300.0,
    10: 3200.0,
}
_SPEED_DELAYS = {0: 0.0, 1: 0.016, 2: 0.016, 3: 0.016, 4: 0.016, 5: 0.016,
                 6: 0.016, 7: 0.016, 8: 0.016, 9: 0.016, 10: 0.016}


def _speed_delay(speed):
    try:
        s = int(speed)
    except Exception:
        s = 5
    return _SPEED_DELAYS.get(max(0, min(10, s)), 0.016)


def _speed_velocity(speed):
    try:
        s = int(speed)
    except Exception:
        s = 3
    return _SPEED_PX_PER_SEC.get(max(0, min(10, s)), 460.0)


def _check_ui_stopped():
    import os as _os
    ev = _os.environ.get("PYRA_UI_EVENTS", "")
    if ev and _os.path.exists(ev + ".stop"):
        raise SystemExit


def _anim_tick(speed=5, force=False, sleep_s=0.0):
    """مزامنة وتيرة الرسم وبث الحالة بمعدل 60 إطارًا/ثانية تقريبًا."""
    tracer = _SCREEN_TRACER[0]
    if tracer == 0:
        return
    try:
        total_paths = sum(len(t.paths) for t in _TURTLES)
    except Exception:
        total_paths = 0
    if total_paths > 25000:
        _ANIM_BUDGET[0] = 0
    if sleep_s > 0 and _ANIM_BUDGET[0] > 0:
        d = min(sleep_s, _ANIM_BUDGET[0])
        time.sleep(d)
        _ANIM_BUDGET[0] -= d
    _DRAW_COUNT[0] += 1
    try:
        n = max(1, int(tracer))
    except Exception:
        n = 1
    now = time.monotonic()
    # 60 إطارًا/ثانية أثناء الحركة بدون تخطي إطارات بسبب فروق المؤقت الطفيفة
    interval = 0.012 if _ANIM_BUDGET[0] > 0 else 0.15
    if total_paths > 4000:
        interval = max(interval, 0.05)
    if ((force and n == 1) or _DRAW_COUNT[0] % n == 0) and (now - _LAST_FLUSH[0] >= interval or (force and n == 1)):
        _flush_turtle()
        _LAST_FLUSH[0] = now


def _emit(obj):
    try:
        print(MAGIC + json.dumps(obj, ensure_ascii=False), flush=True)
    except Exception:
        pass


def _new_id():
    _next[0] += 1
    return _next[0]


# نوافذ أُغلقت (سواء من زر ✕ في الواجهة أو من الكود نفسه)
_closed = set()


def _close_window(target):
    """أبلغ الواجهة أن نافذة انتهت — فتُغلق النافذة العائمة فورًا."""
    if target in _closed:
        return
    _closed.add(target)
    _emit({"type": "ui_close", "target": target})


def _cmd(fn):
    if fn is None:
        return None
    cid = "ref%d" % _new_id()
    _refs[cid] = fn
    return cid


# ────────────────────────── أدوات Tk ──────────────────────────
_DEFAULT_ROOT = [None]


def _find_root(w):
    seen = 0
    while w is not None and seen < 50:
        if isinstance(w, Tk):
            return w
        w = getattr(w, "master", None)
        seen += 1
    return _DEFAULT_ROOT[0]


class _Misc:
    def __init__(self, master=None, **kw):
        self._id = _new_id()
        self.master = master if master is not None else _DEFAULT_ROOT[0]
        self.children = []
        self._opts = dict(kw)
        self._values = {}
        self._pack = {}
        self._grid = {}
        self._place = {}
        self._destroyed = False
        root = _find_root(self.master)
        if root is not None and root is not self and self not in root.children:
            root.children.append(self)
        self._is_root = False

    def config(self, **kw):
        self._opts.update(kw)
        if "textvariable" in kw:
            tv = kw.get("textvariable")
            if hasattr(tv, "get"):
                self._opts["text"] = str(tv.get())
        _flush_widgets()
    configure = config

    def cget(self, k): return self._opts.get(k, "")
    def __setitem__(self, k, v): self.config(**{k:v})
    def __getitem__(self, k): return self._opts[k]
    def bind(self, seq, fn=None, add=None):
        if fn is not None and ("Button" in seq):
            self._opts["_click"] = _cmd(fn)
        elif fn is not None and ("Key" in seq):
            self._opts["_key"] = _cmd(fn)
        _flush_widgets()
    def pack(self, **kw): self._pack = dict(kw); _flush_widgets()
    def grid(self, **kw): self._grid = dict(kw); _flush_widgets()
    def place(self, **kw): self._place = dict(kw); _flush_widgets()
    def pack_forget(self): self._pack = {"_hidden":True}; _flush_widgets()
    def grid_forget(self): self._grid = {"_hidden":True}; _flush_widgets()
    place_forget = pack_forget
    def focus_set(self): pass
    focus = focus_set
    def destroy(self):
        self._destroyed = True
        root = _find_root(self.master)
        if root is not None:
            try: root.children.remove(self)
            except (ValueError, AttributeError): pass
        _flush_widgets()
    def update_idletasks(self):
        _run_after_jobs()
        _flush_widgets()
    def update(self):
        _run_after_jobs()
        _flush_widgets()
    def after(self, ms, fn=None, *a):
        if fn is None:
            return "after#0"
        jid = "after#%d" % _AFTER_NEXT[0]
        _AFTER_NEXT[0] += 1
        try:
            due = time.monotonic() + max(0.0, float(ms)) / 1000.0
        except Exception:
            due = time.monotonic()
        _AFTER_JOBS.append({"id": jid, "due": due, "fn": fn, "args": a})
        return jid

    def after_idle(self, fn=None, *a):
        return self.after(0, fn, *a)

    def after_cancel(self, jid):
        for j in list(_AFTER_JOBS):
            if j.get("id") == jid:
                try:
                    _AFTER_JOBS.remove(j)
                except ValueError:
                    pass

    def _spec(self, kind):
        spec = {"kind": kind, "wid": self._id,
                "_parent": getattr(self.master, "_id", None)}
        for k, v in self._opts.items():
            if k in ("command", "textvariable", "variable") and callable(v):
                continue
            if isinstance(v, (str, int, float, bool, list, tuple, dict)) or v is None:
                spec[k] = v
            elif hasattr(v, "get"):
                try:
                    value = v.get()
                    spec[k] = value
                    if k == "textvariable": spec["text"] = str(value)
                    if k == "variable": spec["value"] = value
                except Exception:
                    pass
        style_name = spec.get("style")
        style_opts = _TTK_STYLES.get(str(style_name or ""), {})
        for k, v in style_opts.items():
            if k not in spec: spec[k] = v
        if self._pack: spec["_pack"] = self._pack
        if self._grid: spec["_grid"] = self._grid
        if self._place: spec["_place"] = self._place
        if self._destroyed: spec["_hidden"] = True
        for k in ("bg", "background", "fg", "foreground", "activebackground",
                  "activeforeground", "highlightbackground", "selectbackground"):
            if spec.get(k):
                try: spec[k] = _color(spec[k])
                except Exception: pass
        return spec


class Tk(_Misc):
    def __init__(self, **kw):
        super().__init__(None, **kw)
        if self.master is not None:
            try: self.master.children.remove(self)
            except (ValueError, AttributeError): pass
        self.master = None
        self._is_root = True
        self._title = kw.get("title", "Tk")
        self._geo = kw.get("geometry", "640x420")
        self._root = self
        if _DEFAULT_ROOT[0] is None:
            _DEFAULT_ROOT[0] = self
        if self not in _ROOTS:
            _ROOTS.append(self)

    def title(self, t=None):
        if t is not None:
            self._title = str(t)
            _flush_widgets()
        return self._title

    def geometry(self, g=None):
        if g is not None:
            self._geo = str(g)
            _flush_widgets()
        return self._geo

    def winfo_width(self):
        m = re.match(r"^(\d+)x(\d+)", str(self._geo or ""))
        return int(m.group(1)) if m else 640
    def winfo_height(self):
        m = re.match(r"^(\d+)x(\d+)", str(self._geo or ""))
        return int(m.group(2)) if m else 420

    def minsize(self, *a): pass
    maxsize = minsize
    resizable = minsize
    def protocol(self, *a): pass
    def withdraw(self): pass
    def iconify(self): pass
    def deiconify(self): pass
    def winfo_screenwidth(self): return 1280
    def winfo_screenheight(self): return 800
    def mainloop(self, n=0): _ui_loop()
    # destroy/quit = إغلاق النافذة فعلًا (كانتا لا تفعلان شيئًا، فتبقى النافذة)
    def quit(self): _close_window("tk")
    def destroy(self): _close_window("tk")


TK = Tk


def _walk(w):
    yield w
    for c in getattr(w, "children", []):
        yield from _walk(c)


def _flush_widgets():
    if "tk" in _closed:
        return
    out = []
    for r in list(_ROOTS):
        items = []
        for w in list(r.children):
            if getattr(w, "_destroyed", False):
                continue
            kind = type(w).__name__.lower()
            try:
                items.append(w._spec(kind))
            except Exception:
                pass
        try: root_opts = r._spec("tk")
        except Exception: root_opts = {}
        out.append({"wid": getattr(r, "_id", None),
                    "title": getattr(r, "_title", "Tk"),
                    "geo": getattr(r, "_geo", None),
                    "options": root_opts,
                    "widgets": items})
    if out:
        _emit({"type": "tk", "windows": out})


_ROOTS = []
_TTK_STYLES = {}
_TTK_THEME = "default"


class Canvas(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.bg = kw.get("bg", kw.get("background", "#ffffff"))
        self.width = kw.get("width", 400)
        self.height = kw.get("height", 300)
        self.items = []
        self.pending_stack = []

    def config(self, **kw):
        if "bg" in kw: self.bg = kw["bg"]
        if "background" in kw: self.bg = kw["background"]
        if "width" in kw: self.width = kw["width"]
        if "height" in kw: self.height = kw["height"]
        super().config(**kw)
    configure = config

    def _item(self, it):
        it["id"] = len(self.items) + 1
        self.items.append(it)
        return it["id"]

    def create_line(self, *xy, **kw):
        flat = list(xy)
        if len(flat) == 2: flat = list(flat[0])
        pts = list(zip(flat[0::2], flat[1::2]))
        return self._item({"t": "p", "pts": pts,
                           "c": kw.get("fill", "#000000"), "w": kw.get("width", 1)})

    def create_oval(self, x1, y1, x2, y2, **kw):
        return self._item({"t": "o", "b": [x1, y1, x2, y2],
                           "fill": kw.get("fill"), "c": kw.get("outline", "#000000")})

    def create_rectangle(self, x1, y1, x2, y2, **kw):
        return self._item({"t": "r", "b": [x1, y1, x2, y2],
                           "fill": kw.get("fill"), "c": kw.get("outline", "#000000")})

    def create_text(self, x, y, **kw):
        font = kw.get("font", ("Arial", 12, "normal"))
        return self._item({"t": "t", "x": x, "y": y, "s": kw.get("text", ""),
                           "c": _color(kw.get("fill", "#000000")), "font": font})

    def create_polygon(self, *xy, **kw):
        flat = list(xy)
        pts = list(zip(flat[0::2], flat[1::2]))
        return self._item({"t": "g", "pts": pts, "fill": kw.get("fill"),
                           "c": kw.get("outline", "#000000")})

    def delete(self, *ids):
        if not ids or ids == ("all",) or "all" in ids:
            self.items.clear()
            return
        self.items = [i for i in self.items if i["id"] not in ids]

    def itemconfig(self, iid, **kw):
        for i in self.items:
            if i["id"] == iid:
                if "fill" in kw: i["fill"] = kw["fill"]
                if "outline" in kw: i["c"] = kw["outline"]
    itemconfigure = itemconfig
    def bbox(self, *a): return (0, 0, 10, 10)

    def _spec(self, kind="canvas"):
        d = super()._spec(kind)
        d.update({"bg": _color(self.bg), "width": self.width,
                  "height": self.height, "items": self.items})
        return d


class Button(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        command = kw.get("command")
        self._opts.pop("command", None)
        if callable(command):
            self._opts["_click"] = _cmd(command)

    def config(self, **kw):
        has_command = "command" in kw
        command = kw.pop("command", None) if has_command else None
        if callable(command): self._opts["_click"] = _cmd(command)
        elif has_command: self._opts.pop("_click", None)
        super().config(**kw)

class Toplevel(Tk):
    def __init__(self, master=None, **kw):
        _Misc.__init__(self, master, **kw)
        if self.master is not None:
            try: self.master.children.remove(self)
            except (ValueError, AttributeError): pass
        self._is_root = True
        self._title = kw.get("title", "Toplevel")
        self._geo = kw.get("geometry", "520x360")
        self._root = self
        if self not in _ROOTS:
            _ROOTS.append(self)
    def quit(self): self.destroy()
    def destroy(self):
        self._destroyed = True
        try: _ROOTS.remove(self)
        except ValueError: pass
        if _ROOTS:
            _flush_widgets()
        else:
            _close_window("tk")

class Label(_Misc): pass
class Frame(_Misc): pass
class LabelFrame(_Misc): pass

class Checkbutton(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        var = kw.get("variable")
        self._var_set = _var_setter_from_ui(var)
        command = kw.get("command")
        self._opts.pop("command", None)
        if callable(command): self._opts["_click"] = _cmd(command)
    def _spec(self, kind="checkbutton"):
        d = super()._spec(kind)
        var = self._opts.get("variable")
        d["value"] = var.get() if hasattr(var, "get") else self._opts.get("value", 0)
        d["onvalue"] = self._opts.get("onvalue", 1)
        d["offvalue"] = self._opts.get("offvalue", 0)
        d["_set"] = self._var_set
        return d

class Radiobutton(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        var = kw.get("variable")
        self._var_set = _var_setter_from_ui(var)
        command = kw.get("command")
        self._opts.pop("command", None)
        if callable(command): self._opts["_click"] = _cmd(command)
    def _spec(self, kind="radiobutton"):
        d = super()._spec(kind)
        var = self._opts.get("variable")
        d["value"] = var.get() if hasattr(var, "get") else None
        d["value_on"] = self._opts.get("value")
        d["_set"] = self._var_set
        return d

class Scale(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._value = kw.get("from_", 0)
        var = kw.get("variable")
        self._var_set = _var_setter_from_ui(var)
        self._command = _cmd(kw["command"]) if callable(kw.get("command")) else None
        self._setter = _cmd(self.set)
        _VALUE_ONLY_REFS.add(self._setter)
        self._setter = _cmd(self.set)
        _VALUE_ONLY_REFS.add(self._setter)
    def get(self):
        var = self._opts.get("variable")
        return var.get() if hasattr(var, "get") else self._value
    def set(self, value):
        try:
            value = float(value)
            if value.is_integer(): value = int(value)
        except Exception:
            pass
        self._value = value
        var = self._opts.get("variable")
        if hasattr(var, "set"): var.set(value)
    def _spec(self, kind="scale"):
        d = super()._spec(kind)
        d["value"] = self.get()
        d["_set"] = self._var_set or self._setter
        d["_command"] = self._command
        return d

class Listbox(_Misc): pass
class Scrollbar(_Misc): pass
class Message(Label): pass
class Spinbox(_Misc): pass

class Entry(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        tv = kw.get("textvariable")
        self._text = str(tv.get()) if hasattr(tv, "get") else str(kw.get("text", "") or "")
        self._setter = _cmd(self._set_value)
        if not hasattr(tv, "set"):
            _VALUE_ONLY_REFS.add(self._setter)

    def _sync(self, quiet=False):
        tv = self._opts.get("textvariable")
        if hasattr(tv, "set"):
            try:
                if quiet: tv._quiet = True
                tv.set(self._text)
            except Exception:
                pass
            finally:
                if quiet:
                    try: tv._quiet = False
                    except Exception: pass

    def _set_value(self, v):
        self._text = str(v)
        self._sync(quiet=True)

    def get(self): return self._text
    def insert(self, i, s):
        self._text += str(s)
        self._sync()
    def delete(self, *a):
        self._text = ""
        self._sync()
    def _spec(self, kind="entry"):
        d = super()._spec(kind)
        d["text"] = self._text
        d["_set"] = self._setter
        return d

class Text(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._lines = []
        self._setter = _cmd(self._set_value)
        _VALUE_ONLY_REFS.add(self._setter)
    def _set_value(self, v):
        self._lines = str(v).split("\n")
    def get(self, a=None, b=None): return "\n".join(self._lines)
    def insert(self, i, s):
        for ln in str(s).split("\n"):
            self._lines.append(ln)
    def delete(self, *a): self._lines.clear()
    def _spec(self, kind="text"):
        d = super()._spec(kind)
        d["text"] = "\n".join(self._lines)
        d["_set"] = self._setter
        return d


def _var_class(base):
    class V:
        def __init__(self, master=None, value=None, name=None):
            self._v = base(value) if value is not None else base()
            self._quiet = False
        def get(self): return self._v
        def set(self, v):
            self._v = base(v)
            if not self._quiet: _flush_widgets()
    return V


def _var_setter_from_ui(var):
    if not hasattr(var, "set"):
        return None
    def set_quiet(value):
        try:
            var._quiet = True
            var.set(value)
        finally:
            try: var._quiet = False
            except Exception: pass
    return _cmd(set_quiet)

StringVar = _var_class(str)
IntVar = _var_class(int)
DoubleVar = _var_class(float)
BooleanVar = _var_class(bool)


# ────────────────────────── turtle ──────────────────────────
class Turtle:
    def __init__(self, shape="classic", undobuffersize=None, visible=True, **kw):
        self._id = _new_id()
        self.x = 0.0
        self.y = 0.0
        self.h = 0.0
        self._color = "#0f766e"
        self._fill = None
        self._w = 1.0
        self._down = True
        self._shown = visible
        self._shape_name = shape
        self.paths = []          # مسارات مرسومة: [ [x1,y1,x2,y2], ... ]
        self.fills = []          # [{path: [[x,y]...], fill: color}]
        self.texts = []          # [{x,y,text,color}]
        self._fill_path = None
        self._speed = 3          # مثل turtle الحقيقي: السرعة الافتراضية 3
        self._scale = 1.0
        _TURTLES.append(self)

    # —— حركة ——
    def _move_to(self, nx, ny):
        px, py = self.x, self.y
        dist = math.hypot(nx - px, ny - py)
        vel = _speed_velocity(self._speed)
        delay_ms = _SCREEN_DELAY_MS[0]

        # حساب عدد الإطارات السلسة (~60 إطار/ثانية) والزمن الكلي لهذه القطعة
        animate = (_SCREEN_TRACER[0] != 0 and dist > 0.5 and _ANIM_BUDGET[0] > 0
                   and (vel > 0 or (delay_ms is not None and delay_ms > 0)))
        if animate:
            if delay_ms is not None and delay_ms > 0:
                total_dur = max(0.016, (float(delay_ms) / 1000.0) * max(1.0, dist / 12.0))
            else:
                total_dur = dist / vel
            # للحركات الدقيقة جدًا (مثل أجزاء circle)، استخدم إطارًا واحدًا أو إطارين بسلاسة
            steps = max(1, min(180, int(math.ceil(total_dur * 60.0))))
        else:
            total_dur = 0.0
            steps = 1

        # أضف مسارًا واحدًا فقط لكل حركة مستقيمة وحدّث نهايته تدريجيًا بدل تقطيعه لعشرات القطع
        seg = None
        if self._down:
            seg = [round(px, 2), round(py, 2), round(px, 2), round(py, 2)]
            self.paths.append(seg)
        fill_idx = None
        if self._fill_path is not None:
            self._fill_path.append([round(px, 2), round(py, 2)])
            fill_idx = len(self._fill_path) - 1

        if steps == 1:
            self.x, self.y = float(nx), float(ny)
            if seg is not None:
                seg[2], seg[3] = round(nx, 2), round(ny, 2)
            if fill_idx is not None:
                self._fill_path[fill_idx] = [round(nx, 2), round(ny, 2)]
            sleep_s = total_dur if animate else 0.0
            if sleep_s > 0.005:
                _check_ui_stopped()
            _anim_tick(self._speed, force=False, sleep_s=sleep_s)
            return

        t0 = time.monotonic()
        last_stop_chk = t0
        for i in range(1, steps + 1):
            frac = i / steps
            ix = nx if i == steps else px + (nx - px) * frac
            iy = ny if i == steps else py + (ny - py) * frac
            self.x, self.y = float(ix), float(iy)
            if seg is not None:
                seg[2], seg[3] = round(ix, 2), round(iy, 2)
            if fill_idx is not None:
                self._fill_path[fill_idx] = [round(ix, 2), round(iy, 2)]
            target_t = t0 + total_dur * frac
            now = time.monotonic()
            if now - last_stop_chk >= 0.05:
                _check_ui_stopped()
                last_stop_chk = now
            rem = max(0.0, target_t - now)
            _anim_tick(self._speed, force=(i == steps), sleep_s=rem)

    def forward(self, d):
        r = math.radians(self.h)
        self._move_to(self.x + d * math.cos(r), self.y + d * math.sin(r))
    fd = forward

    def backward(self, d): self.forward(-d)
    bk = back = backward

    def right(self, a): self.h = (self.h - a) % 360
    rt = right

    def left(self, a): self.h = (self.h + a) % 360
    lt = left

    def goto(self, x, y=None):
        if y is None:
            x, y = x
        self._move_to(x, y)
    setpos = setposition = goto

    def setx(self, x): self._move_to(x, self.y)
    def sety(self, y): self._move_to(self.x, y)

    def setheading(self, a): self.h = a % 360
    seth = setheading

    def home(self):
        self.h = 0
        self._move_to(0, 0)

    def circle(self, radius, extent=None, steps=None):
        if radius == 0: return
        if extent is None: extent = 360
        steps = steps or max(24, int(abs(radius) * abs(extent) / 20))
        sign = 1 if radius > 0 else -1
        step_len = abs(math.radians(extent / steps) * radius)
        for _ in range(max(1, steps)):
            self.forward(step_len)
            self.left(sign * extent / max(1, steps))

    def dot(self, size=None, *color):
        d = float(size) if size is not None else max(float(self._w) + 4.0, 4.0)
        r = max(0.5, d / 2.0)
        c = _color(*color) if color else (self._fill or self._color)
        pts = [[round(self.x + r * math.cos(a), 2), round(self.y + r * math.sin(a), 2)]
               for a in [i * math.pi / 12 for i in range(24)]]
        self.fills.append({"path": pts, "fill": c})
        _anim_tick(self._speed, force=True)

    def speed(self, s=None):
        if s is not None:
            if isinstance(s, str):
                s = {"fastest": 0, "fast": 10, "normal": 6,
                     "slow": 3, "slowest": 1}.get(s.strip().lower(), 5)
            try:
                self._speed = max(0, min(10, int(s)))
            except Exception:
                pass
        return self._speed

    def delay(self, d=None):
        return Screen().delay(d)

    def tracer(self, n=None, delay=None):
        return Screen().tracer(n, delay)

    def update(self):
        _flush_turtle()
        _LAST_FLUSH[0] = time.monotonic()

    def setup(self, *a, **k): return Screen().setup(*a, **k)

    def pendown(self): self._down = True
    pd = down = pendown
    def penup(self): self._down = False
    pu = up = penup
    def isdown(self): return self._down

    # —— ألوان ——
    def pencolor(self, *c):
        if c: self._color = _color(*c)
        return self._color

    def color(self, *c):
        if not c:
            return (self._color, self._fill or self._color)
        if len(c) == 1:
            col = _color(c[0]); self._color = col; self._fill = col
        elif len(c) == 2:
            self._color = _color(c[0]); self._fill = _color(c[1])
        else:
            col = _color(*c[:3]); self._color = col; self._fill = col
        return (self._color, self._fill)

    def fillcolor(self, *c):
        if c: self._fill = _color(*c)
        return self._fill

    def pensize(self, w=None):
        if w is not None: self._w = w
        return self._w
    width = pensize

    def begin_fill(self):
        self._fill_path = [[round(self.x, 2), round(self.y, 2)]]

    def end_fill(self):
        if self._fill_path:
            self._fill_path.append([round(self.x, 2), round(self.y, 2)])
            self.fills.append({"path": self._fill_path,
                               "fill": self._fill or self._color})
        self._fill_path = None

    # —— رسم/إظهار ——
    def stamp(self): return None
    def clearstamp(self, *a): pass
    def clearstamps(self, *a): pass
    def undo(self): pass
    def shapesize(self, stretch_wid=None, stretch_len=None, outline=None):
        if stretch_wid is not None:
            try:
                self._scale = max(0.2, min(5.0, float(stretch_wid)))
            except Exception:
                pass
        return self._scale
    turtlesize = shapesize
    def shape(self, s=None):
        if s: self._shape_name = s
        return self._shape_name
    def resizemode(self, *a): pass
    def tilt(self, *a): pass
    def settiltangle(self, *a): pass
    def tiltangle(self, *a):
        return 0

    # —— استكمال واجهة turtle الرسمية (حتى لا تكون هناك أوامر ناقصة) ——
    def begin_poly(self):
        self._poly = [(round(self.x, 2), round(self.y, 2))]
        self._poly_done = []
    def end_poly(self):
        self._poly_done = list(getattr(self, "_poly", []))
    def get_poly(self):
        return list(getattr(self, "_poly_done", []))
    def clone(self):
        n = Turtle()
        n.x, n.y, n.h = self.x, self.y, self.h
        n._color, n._fill, n._w = self._color, self._fill, self._w
        n._down, n._shown = self._down, self._shown
        return n
    def getshapes(self):
        return ["classic", "arrow", "turtle", "circle", "square", "triangle"]
    def register_shape(self, name, shape=None): pass
    addshape = register_shape
    def getcanvas(self): return None
    def bgpic(self, *a, **k): pass
    def screensize(self, *a, **k): return Screen().screensize(*a, **k)
    def window_width(self): return Screen().window_width()
    def window_height(self): return Screen().window_height()
    def title(self, *a, **k): return Screen().title(*a, **k)
    def textinput(self, *a, **k): return Screen().textinput(*a, **k)
    def numinput(self, *a, **k): return Screen().numinput(*a, **k)
    def mode(self, *a): return Screen().mode(*a)
    def colormode(self, *a): return Screen().colormode(*a)
    def onkeyrelease(self, *a, **k): pass
    def setundobuffer(self, n=None): pass
    def undobufferentries(self): return 0
    def shearfactor(self, *a): pass
    def shapetransform(self, *a): pass
    def get_shapepoly(self): return []
    def showturtle(self): self._shown = True
    st = showturtle
    def hideturtle(self): self._shown = False
    ht = hideturtle
    def isvisible(self): return self._shown

    def write(self, arg, move=False, align="left", font=("Arial", 10, "normal")):
        # نحفظ العائلة والحجم والنمط حتى يرسمها المتصفح بالحجم المطلوب
        fam, size, style = "Arial", 10, "normal"
        if isinstance(font, (tuple, list)):
            if len(font) >= 1 and isinstance(font[0], str):
                fam = font[0]
            if len(font) >= 2:
                try:
                    size = int(font[1])
                except Exception:
                    size = 10
            if len(font) >= 3 and font[2]:
                style = str(font[2])
        elif isinstance(font, str):
            fam = font
        self.texts.append({"x": round(self.x, 2), "y": round(self.y, 2),
                           "text": str(arg), "color": self._color,
                           "align": align if align in ("left", "center", "right") else "left",
                           "font": {"family": fam, "size": max(1, size), "style": style}})
        _anim_tick(self._speed, force=True)

    # —— أحداث ——
    def onclick(self, fn, btn=1, add=None): _bind_click(fn, add)
    onscreenclick = onclick
    def onrelease(self, fn, *a, **k): pass
    def ondrag(self, fn, *a, **k): pass
    def onkey(self, fn, key=None): _bind_key(fn, key)
    onkeypress = onkey
    def listen(self): pass

    def mainloop(self): _ui_loop()
    done = mainloop

    def getturtle(self): return self
    getpen = getturtle
    def getscreen(self):
        return _DEFAULT_SCREEN[0] or Screen()

    def position(self): return (round(self.x, 2), round(self.y, 2))
    pos = position
    def towards(self, x, y=None):
        if y is None: x, y = x
        return math.degrees(math.atan2(y - self.y, x - self.x)) % 360
    def xcor(self): return round(self.x, 2)
    def ycor(self): return round(self.y, 2)
    def heading(self): return self.h
    def distance(self, x, y=None):
        if y is None: x, y = x
        return math.hypot(x - self.x, y - self.y)

    def _state(self):
        return {"x": round(self.x, 2), "y": round(self.y, 2), "h": self.h,
                "color": self._color, "w": self._w, "shown": self._shown,
                "shape": self._shape_name, "scale": self._scale, "paths": self.paths,
                "fills": self.fills, "texts": self.texts}


try:
    from pyra_colors import COLORS as _COLORS
except Exception:
    _COLORS = {}

_COLORMODE = [1.0]      # 1.0 أو 255 — مثل turtle.colormode


def _rgb_part(vals):
    vals = list(vals[:3])
    if _COLORMODE[0] == 1.0 and any(isinstance(x, float) for x in vals) \
            and all(0 <= float(x) <= 1 for x in vals):
        vals = [float(x) * 255 for x in vals]
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(float(x))))) for x in vals)


def _color(*c):
    if not c:
        return "#000000"
    if len(c) == 1:
        v = c[0]
        if isinstance(v, (tuple, list)):
            return _rgb_part(v)
        s = str(v).strip().lower()
        if not s or s in ("none", "transparent"):
            return s or "#000000"
        if s.startswith("#"):
            h = s[1:]
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            if len(h) == 8:
                h = h[:6]
            return "#" + h if re.fullmatch(r"[0-9a-f]{6}", h) else "#000000"
        key = s.replace(" ", "")
        return _COLORS.get(key) or _COLORS.get(s) or "#000000"
    if len(c) == 2:
        return _color(c[0])
    return _rgb_part(c[:3])


_TURTLES = []
_CLICK_BINDS = []
_KEY_BINDS = []
_DEFAULT_SCREEN = [None]


class TurtleScreen:
    def __init__(self, bg="#ffffff", width=800, height=600):
        self.bg = bg
        self.width = width
        self.height = height
        self._title = "turtle"
        self._exit_on_click = False

    def bgcolor(self, *c):
        if c: self.bg = _color(*c)
        return self.bg

    def setup(self, width=800, height=600, startx=None, starty=None):
        def dim(v, fallback):
            try:
                if isinstance(v, float) and 0 < v <= 1:
                    return int(fallback * v)
                return max(120, int(v))
            except Exception:
                return fallback
        self.width = dim(width, 800)
        self.height = dim(height, 600)
        _flush_turtle()

    def title(self, t=None):
        if t is not None:
            self._title = str(t)
        return self._title
    def mode(self, m=None): pass
    def colormode(self, m=None):
        if m is not None:
            _COLORMODE[0] = float(m)
        return _COLORMODE[0]
    def tracer(self, n=None, delay=None):
        if n is not None:
            try:
                _SCREEN_TRACER[0] = max(0, int(n))
            except Exception:
                pass
        if delay is not None:
            try:
                _SCREEN_DELAY_MS[0] = max(0.0, float(delay))
            except Exception:
                pass
        return _SCREEN_TRACER[0]
    def update(self):
        _flush_turtle()
        _LAST_FLUSH[0] = time.monotonic()
    def delay(self, d=None):
        if d is not None:
            try:
                _SCREEN_DELAY_MS[0] = max(0.0, float(d))
            except Exception:
                pass
        return _SCREEN_DELAY_MS[0] if _SCREEN_DELAY_MS[0] is not None else 10
    def listen(self): pass
    def bye(self): _close_window("turtle")
    def exitonclick(self):
        self._exit_on_click = True
        # سجّل نقرة كي تصلنا من الواجهة، ثم انتظر (النقر يُغلق النافذة)
        _bind_click(lambda *a: None)
        _flush_turtle()
        _ui_loop()
    def mainloop(self): _ui_loop()
    done = mainloop
    def onkey(self, fn, key=None): _bind_key(fn, key)
    onkeypress = onkey
    def onclick(self, fn, btn=1, add=None): _bind_click(fn, add)
    onscreenclick = onclick
    def onrelease(self, fn, *a, **k): pass
    def ondrag(self, fn, *a, **k): pass
    def register_shape(self, *a, **k): pass
    addshape = register_shape
    def setworldcoordinates(self, *a): pass
    def getscreen(self): return self
    def screensize(self, cw=None, ch=None, bg=None):
        if cw: self.width = cw
        if ch: self.height = ch
        if bg: self.bg = bg
    def window_width(self): return self.width
    def window_height(self): return self.height
    def distance(self, x, y): return math.hypot(x, y)
    def textinput(self, title="", prompt=""): return ""
    def numinput(self, title="", prompt="", default=None, minval=None, maxval=None):
        return default if default is not None else 0
    def getshapes(self):
        return ["classic", "arrow", "turtle", "circle", "square", "triangle"]
    def register_shape(self, name, shape=None): pass
    addshape = register_shape
    def getcanvas(self): return None
    def bgpic(self, *a, **k): pass
    def onkeyrelease(self, *a, **k): pass
    def reset(self): self.clear()
    def clearscreen(self): self.clear()
    resetscreen = reset
    def clear(self):
        for t in _TURTLES:
            del t.paths[:]
            del t.fills[:]
            del t.texts[:]
        _emit({"type": "turtle_clear"})
    def clearmode(self): pass


def _bind_click(fn, add=None):
    cid = _cmd(lambda x=0, y=0: fn(x, y))
    # add=None يعني استبدال معالجات النقر السابقة (مثل turtle الحقيقي)
    if not add:
        del _CLICK_BINDS[:]
    _CLICK_BINDS.append(cid)
    return cid


def _bind_key(fn, key=None):
    cid = _cmd(fn)
    k = "" if key is None else str(key)
    # استبدال ربط المفتاح نفسه فقط، مع إبقاء بقية المفاتيح
    _KEY_BINDS[:] = [b for b in _KEY_BINDS
                     if not (isinstance(b, dict) and b.get("key") == k)]
    _KEY_BINDS.append({"ref": cid, "key": k})
    return cid


def _run_after_jobs():
    if not _AFTER_JOBS:
        return False
    now = time.monotonic()
    ran = False
    for j in list(_AFTER_JOBS):
        if j["due"] <= now:
            try:
                _AFTER_JOBS.remove(j)
            except ValueError:
                continue
            try:
                j["fn"](*j["args"])
            except SystemExit:
                raise
            except Exception:
                pass
            ran = True
    return ran


def _ui_loop(until=None, flush_initial=True):
    """حلقة معالجة أحداث الواجهة (أزرار/نقرات) في وضع PyMo Light."""
    import os as _os
    if flush_initial:
        _flush_turtle()
        _flush_widgets()
    ev = _os.environ.get("PYRA_UI_EVENTS", "")
    if not ev:
        return
    def _window_gone():
        # destroy()/bye() ينهي الانتظار مثل mainloop الحقيقي
        if "tk" in _closed and _ROOTS:
            return True
        if "turtle" in _closed and (_TURTLES or _DEFAULT_SCREEN[0] is not None):
            return True
        return False
    while (not _os.path.exists(ev + ".stop") and not _window_gone()
           and (until is None or not until.is_set())):
        if _run_after_jobs():
            _flush_widgets()
        if _os.path.exists(ev):
            try:
                with open(ev, "r", encoding="utf-8") as f:
                    data = f.read().strip()
                if data:
                    with open(ev, "w", encoding="utf-8") as f:
                        f.write("")
                    for line in data.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            cmd = json.loads(line)
                        except Exception:
                            continue
                        if cmd.get("kind") == "close":
                            # طلب إغلاق من الواجهة (زر ✕ / إيقاف)
                            _close_window("turtle")
                            _close_window("tk")
                            return
                        ref = cmd.get("ref", "")
                        fn = _refs.get(ref)
                        if fn is not None:
                            try:
                                fn(*cmd.get("args", []))
                            except SystemExit:
                                _close_window("turtle")
                                _close_window("tk")
                                return
                            except Exception:
                                pass
                            if ref not in _VALUE_ONLY_REFS:
                                _flush_turtle()
                                _flush_widgets()
                            # exitonclick(): أول نقرة تُغلق النافذة وتُنهي الانتظار
                            scr = _DEFAULT_SCREEN[0]
                            if (scr is not None and getattr(scr, "_exit_on_click", False)
                                    and ref in _CLICK_BINDS):
                                _close_window("turtle")
                                return
            except Exception:
                pass
        if until is not None and until.is_set():
            return
        delay = 0.08
        if _AFTER_JOBS:
            nxt = min(j["due"] for j in _AFTER_JOBS)
            delay = max(0.005, min(0.08, nxt - time.monotonic()))
        time.sleep(delay)
    if until is not None and until.is_set():
        return
    # أُوقف التشغيل من الواجهة: أبلغ بإغلاق النوافذ ليزول عرضها فورًا
    _close_window("turtle")
    _close_window("tk")


def _flush_turtle():
    if "turtle" in _closed:
        return
    if not _TURTLES and _DEFAULT_SCREEN[0] is None:
        return
    screen = _DEFAULT_SCREEN[0]
    payload = {
        "type": "turtle",
        "title": screen._title if screen else "turtle",
        "bg": screen.bg if screen else "#ffffff",
        "w": screen.width if screen else 800,
        "h": screen.height if screen else 600,
        "turtles": [t._state() for t in _TURTLES],
        "clicks": _CLICK_BINDS,
        "keys": _KEY_BINDS,
    }
    _emit(payload)


def Screen():
    if _DEFAULT_SCREEN[0] is None:
        _DEFAULT_SCREEN[0] = TurtleScreen()
    return _DEFAULT_SCREEN[0]


# دوال وحدات عليا (turtle.forward ...)
_DEFAULT_T = [None]


def _t():
    if _DEFAULT_T[0] is None:
        _DEFAULT_T[0] = Turtle()
    return _DEFAULT_T[0]


_TOP_FUNCS = ["forward", "fd", "backward", "bk", "back", "right", "rt", "left", "lt",
              "goto", "setpos", "setposition", "setx", "sety", "setheading", "seth",
              "home", "circle", "dot", "speed", "delay", "tracer", "update",
              "pendown", "pd", "down", "penup", "pu", "up", "isdown", "pencolor",
              "color", "fillcolor", "pensize", "width", "begin_fill", "end_fill",
              "stamp", "clearstamp", "clearstamps", "undo", "shapesize", "turtlesize",
              "shape", "showturtle", "st", "hideturtle", "ht", "isvisible", "write",
              "position", "pos", "towards", "xcor", "ycor", "heading", "distance",
              "getturtle", "getpen", "reset", "clearscreen", "resetscreen", "clear",
              "begin_poly", "end_poly", "get_poly", "clone", "getshapes", "getcanvas",
              "register_shape", "addshape", "bgpic", "screensize", "window_width",
              "window_height", "title", "textinput", "numinput", "mode", "colormode",
              "onkeyrelease", "setundobuffer", "undobufferentries", "shearfactor",
              "shapetransform", "get_shapepoly", "tiltangle", "setworldcoordinates"]

_TOP_FUNCS_DEFINED = {}


def _make_top(name):
    def fn(*a, **k):
        t = _t()
        if name in ("reset", "clearscreen", "clear"):
            _emit({"type": "turtle_clear"})
            return None
        return getattr(t, name, lambda *a, **k: None)(*a, **k)
    fn.__name__ = name
    return fn


for _n in _TOP_FUNCS:
    _TOP_FUNCS_DEFINED[_n] = _make_top(_n)


_MODULE_DUNDERS = {"__name__", "__doc__", "__file__", "__package__", "__spec__",
                   "__loader__", "__builtins__"}


def api_names(kind="turtle"):
    """أسماء API التي يدعمها الشيم — يستخدمها محرك الإكمال بدل استيراد tkinter."""
    if kind == "turtle":
        return sorted(set(_TOP_FUNCS) | _MODULE_DUNDERS | {
                                         "Turtle", "RawTurtle", "RawPen", "Pen",
                                         "Screen", "TurtleScreen", "done", "mainloop",
                                         "bye", "exitonclick", "setup", "bgcolor", "title"},
                      key=str.lower)
    if kind in ("turtle.Turtle", "turtle.RawTurtle", "turtle.Pen", "turtle.RawPen"):
        return sorted([n for n in dir(Turtle)
                       if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                      key=str.lower)
    if kind in ("turtle.TurtleScreen", "turtle.Screen"):
        return sorted([n for n in dir(TurtleScreen)
                       if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                      key=str.lower)
    if kind == "tkinter":
        return sorted(set(_MODULE_DUNDERS) | {
                       "Tk", "TK", "Toplevel", "Canvas", "Button", "Label", "Entry", "Text",
                       "Frame", "LabelFrame", "Checkbutton", "Radiobutton", "Scale", "Listbox",
                       "Scrollbar", "Message", "Spinbox", "PanedWindow", "PhotoImage", "Menu",
                       "StringVar", "IntVar", "DoubleVar", "BooleanVar", "ttk", "messagebox",
                       "filedialog", "simpledialog", "colorchooser", "font", "END", "LEFT",
                       "RIGHT", "TOP", "BOTTOM", "X", "Y", "BOTH"}, key=str.lower)
    if kind == "tkinter.Tk":
        return sorted([n for n in dir(Tk)
                       if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                      key=str.lower)
    return []


class TtkStyle:
    def __init__(self, master=None):
        self.master = master
    def configure(self, style=None, query_opt=None, **kw):
        if style is None:
            return dict(_TTK_STYLES)
        name = str(style)
        if query_opt is not None and not kw:
            return _TTK_STYLES.get(name, {}).get(query_opt, "")
        _TTK_STYLES.setdefault(name, {}).update(kw)
        _flush_widgets()
        return None
    config = configure
    def map(self, style, **kw):
        entry = _TTK_STYLES.setdefault(str(style), {})
        entry.setdefault("_map", {}).update(kw)
        _flush_widgets()
    def lookup(self, style, option, state=None, default=None):
        return _TTK_STYLES.get(str(style), {}).get(option, default if default is not None else "")
    def theme_use(self, theme=None):
        global _TTK_THEME
        if theme is not None: _TTK_THEME = str(theme)
        return _TTK_THEME
    def theme_names(self): return ["default", "clam", "alt", "classic"]


class _TtkWidgetMixin:
    _ttk_style = ""
    _ttk_kind = ""
    def __init__(self, master=None, **kw):
        kw.setdefault("style", self._ttk_style)
        super().__init__(master, **kw)
    def _spec(self, kind=None):
        return super()._spec(self._ttk_kind or kind or "widget")


class TtkButton(_TtkWidgetMixin, Button):
    _ttk_style="TButton"; _ttk_kind="ttk_button"
class TtkLabel(_TtkWidgetMixin, Label):
    _ttk_style="TLabel"; _ttk_kind="ttk_label"
class TtkEntry(_TtkWidgetMixin, Entry):
    _ttk_style="TEntry"; _ttk_kind="ttk_entry"
class TtkFrame(_TtkWidgetMixin, Frame):
    _ttk_style="TFrame"; _ttk_kind="ttk_frame"
class TtkCheckbutton(_TtkWidgetMixin, Checkbutton):
    _ttk_style="TCheckbutton"; _ttk_kind="checkbutton"
class TtkRadiobutton(_TtkWidgetMixin, Radiobutton):
    _ttk_style="TRadiobutton"; _ttk_kind="radiobutton"
class TtkScale(_TtkWidgetMixin, Scale):
    _ttk_style="TScale"; _ttk_kind="scale"
class TtkLabelFrame(_TtkWidgetMixin, LabelFrame):
    _ttk_style="TLabelframe"; _ttk_kind="ttk_labelframe"
class TtkCombobox(TtkEntry):
    _ttk_style="TCombobox"; _ttk_kind="combobox"


# ────────────────────────── التثبيت ──────────────────────────
def install():
    """حقن tkinter و turtle في sys.modules."""
    tk = types.ModuleType("tkinter")
    tk.__pyra_shim__ = True
    exports = {
        "Tk": Tk, "TK": Tk, "Toplevel": Toplevel, "Canvas": Canvas, "Button": Button, "Label": Label,
        "Entry": Entry, "Text": Text, "Frame": Frame, "LabelFrame": LabelFrame,
        "Message": Message, "Spinbox": Spinbox,
        "Checkbutton": Checkbutton, "Radiobutton": Radiobutton, "Scale": Scale,
        "Listbox": Listbox, "Scrollbar": Scrollbar, "StringVar": StringVar,
        "IntVar": IntVar, "DoubleVar": DoubleVar, "BooleanVar": BooleanVar,
        "W": "nsew", "E": "e", "N": "n", "S": "s", "LEFT": "left", "RIGHT": "right",
        "TOP": "top", "BOTTOM": "bottom", "CENTER": "center", "END": "end",
        "VERTICAL": "vertical", "HORIZONTAL": "horizontal", "TclError": Exception,
        "DISABLED": "disabled", "NORMAL": "normal", "ACTIVE": "active",
        "PhotoImage": type("PhotoImage", (), {"__init__": lambda self, *a, **k: None,
                                              "width": lambda self: 10, "height": lambda self: 10}),
    }
    for k, v in exports.items():
        setattr(tk, k, v)
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        setattr(tk, ch, ch)

    mb = types.ModuleType("tkinter.messagebox")
    def _dialog(fn_name):
        def f(title="", message="", **k):
            choices = {
                "showinfo": [("OK", "ok")],
                "showwarning": [("OK", "ok")],
                "showerror": [("OK", "ok")],
                "askyesno": [("Yes", True), ("No", False)],
                "askokcancel": [("OK", True), ("Cancel", False)],
                "askquestion": [("Yes", "yes"), ("No", "no")],
                "askyesnocancel": [("Yes", True), ("No", False), ("Cancel", None)],
                "askretrycancel": [("Retry", True), ("Cancel", False)],
            }.get(fn_name, [("OK", "ok")])
            default = k.get("default")
            if default in ("yes", "ok", "retry"):
                default_index = 0
            elif default in ("no",):
                default_index = min(1, len(choices) - 1)
            elif default in ("cancel",):
                default_index = len(choices) - 1
            else:
                default_index = 0
            done = threading.Event()
            result = [choices[default_index][1]]
            refs = []
            def choose(value):
                result[0] = value
                done.set()
            buttons = []
            for label, value in choices:
                ref = _cmd(lambda value=value: choose(value))
                refs.append(ref)
                buttons.append({"label":label, "ref":ref, "default":len(buttons) == default_index})
            cancel_ref = None
            for label, value in choices:
                if label == "Cancel" or value is None:
                    cancel_ref = refs[choices.index((label, value))]
                    break
            if cancel_ref is None:
                cancel_ref = refs[default_index]
            _emit({"type":"msgbox", "level":fn_name,
                   "title":str(title or ""), "message":str(message or ""),
                   "buttons":buttons, "cancel_ref":cancel_ref})
            _ui_loop(until=done, flush_initial=False)
            for ref in refs:
                _refs.pop(ref, None)
            return result[0] if done.is_set() else (False if fn_name in ("askyesno", "askokcancel", "askretrycancel") else None)
        return f
    for f in ["showinfo", "showwarning", "showerror", "askyesno", "askokcancel",
              "askquestion", "askyesnocancel", "askretrycancel"]:
        setattr(mb, f, _dialog(f))
    tk.messagebox = mb

    sd = types.ModuleType("tkinter.simpledialog")
    sd.askstring = lambda title="", prompt="", **k: ""
    sd.askinteger = lambda title="", prompt="", **k: 0
    sd.askfloat = lambda title="", prompt="", **k: 0.0
    tk.simpledialog = sd

    cc = types.ModuleType("tkinter.colorchooser")
    cc.askcolor = lambda *a, **k: ((0, 0, 0), "#000000")
    tk.colorchooser = cc

    fd = types.ModuleType("tkinter.filedialog")
    fd.askopenfilename = lambda *a, **k: ""
    fd.asksaveasfilename = lambda *a, **k: ""
    fd.askdirectory = lambda *a, **k: ""
    tk.filedialog = fd

    tt = types.ModuleType("tkinter.ttk")
    for name, base in [("Button", TtkButton), ("Label", TtkLabel), ("Entry", TtkEntry),
                       ("Frame", TtkFrame), ("Combobox", TtkCombobox), ("Notebook", TtkFrame),
                       ("Progressbar", TtkFrame), ("Treeview", TtkFrame),
                       ("Scrollbar", Scrollbar), ("Checkbutton", TtkCheckbutton),
                       ("Radiobutton", TtkRadiobutton), ("Scale", TtkScale),
                       ("LabelFrame", TtkLabelFrame)]:
        setattr(tt, name, base)
    tt.Style = TtkStyle
    tk.ttk = tt
    tk.font = types.ModuleType("tkinter.font")

    turbo = types.ModuleType("turtle")
    turbo.__pyra_shim__ = True
    turbo.Turtle = Turtle
    turbo.RawTurtle = Turtle
    turbo.RawPen = Turtle
    turbo.Pen = Turtle
    turbo.Screen = Screen
    turbo.TurtleScreen = TurtleScreen
    # done/mainloop: ينتظران فعلًا (فتظل النافذة حيّة) حتى الإغلاق أو الإيقاف.
    # bye: يغلق النافذة. exitonclick: ينتظر أول نقرة ثم يغلق.
    turbo.done = _ui_loop
    turbo.mainloop = _ui_loop
    turbo.bye = lambda: _close_window("turtle")
    turbo.exitonclick = lambda: Screen().exitonclick()
    turbo.setup = lambda *a, **k: Screen().setup(*a, **k)
    turbo.bgcolor = lambda *c: Screen().bgcolor(*c)
    turbo.title = lambda t=None: Screen().title(t)
    for n, f in _TOP_FUNCS_DEFINED.items():
        setattr(turbo, n, f)

    sys.modules["tkinter"] = tk
    sys.modules["tkinter.messagebox"] = mb
    sys.modules["tkinter.simpledialog"] = sd
    sys.modules["tkinter.colorchooser"] = cc
    sys.modules["tkinter.filedialog"] = fd
    sys.modules["tkinter.ttk"] = tt
    sys.modules["tkinter.font"] = tk.font
    sys.modules["turtle"] = turbo

    # aliases شائعة: Tkinter القديم
    sys.modules["Tkinter"] = tk

    # عند نهاية التشغيل اطبع الحالة النهائية
    import atexit
    atexit.register(_final_flush)


_final_flushed = [False]


def _final_flush():
    if _final_flushed[0]:
        return
    _final_flushed[0] = True
    try:
        r = _flush_turtle_now()
    except Exception:
        pass


def _flush_turtle_now():
    if _TURTLES or _DEFAULT_SCREEN[0] is not None:
        _flush_turtle()
    if _ROOTS:
        _flush_widgets()


def reset():
    """تصفير الحالة بين تشغيلين — ضروري في أندرويد المدمج (مفسّر واحد دائم)."""
    global _TTK_THEME
    _TTK_STYLES.clear()
    _TTK_THEME = "default"
    _refs.clear()
    _VALUE_ONLY_REFS.clear()
    _next[0] = 0
    del _TURTLES[:]
    del _CLICK_BINDS[:]
    del _KEY_BINDS[:]
    _DEFAULT_SCREEN[0] = None
    del _ROOTS[:]
    _DEFAULT_ROOT[0] = None
    _closed.clear()
    del _AFTER_JOBS[:]
    _AFTER_NEXT[0] = 1
    _SCREEN_TRACER[0] = 1
    _SCREEN_DELAY_MS[0] = None
    _ANIM_BUDGET[0] = 180.0
    _DRAW_COUNT[0] = 0
    _LAST_FLUSH[0] = 0.0
    _final_flushed[0] = False


def call_ref(cid, args):
    """طلب استدعاء دالة مسجّلة من الواجهة (نقر زر مثلًا)."""
    import os as _os
    ev = _os.environ.get("PYRA_UI_EVENTS", "")
    if ev:
        try:
            with open(ev, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ref": cid, "args": list(args or [])}) + "\n")
            return {"ok": True, "queued": True}
        except Exception:
            pass
    fn = _refs.get(cid)
    if fn is None:
        return {"ok": False}
    try:
        fn(*(args or []))
        _flush_turtle()
        _flush_widgets()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
