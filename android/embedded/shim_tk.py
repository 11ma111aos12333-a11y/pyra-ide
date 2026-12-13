"""
Pyra Light — shim لمحاكاة tkinter و turtle فوق قماش (canvas) داخل المتصفح.

يُفعَّل تلقائيًا عندما تكون البيئة بلا شاشة (مثل الخادم السحابي)، فتظهر
واجهة Tk وتُرسم سلاحف turtle داخل صفحة Pyra مباشرة.

الطريقة: أي أداة تُبنى تُسجَّل، وعند mainloop()/update()/نهاية السكربت
تُبَث الحالة إلى الخادم على شكل أسطر JSON مميزة بعلامة MAGIC، فيمررها
الخادم إلى المتصفح ليرسمها على canvas.

القيود: تفاعل حي (نقر/كتابة) تقريبي، وتعمل السلاحف والأشكال الثابتة.
إن وُجدت شاشة حقيقية (Xvfb/سطح مكتب) يعمل tkinter/turtle الحقيقيان بدلًا منه.
"""

import builtins
import json
import math
import sys
import threading
import time
import types

MAGIC = "@@PYRA-UI@@"

# ────────────────────────── بث الحالة ──────────────────────────
_refs = {}
_next = [0]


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
        self.master = master if master is not None else _DEFAULT_ROOT[0]
        self.children = []
        self._opts = dict(kw)
        self._values = {}
        root = _find_root(self.master)
        if root is not None and root is not self:
            root.children.append(self)
        self._is_root = False

    def config(self, **kw): self._opts.update(kw)
    configure = config

    def cget(self, k): return self._opts.get(k, "")
    def __setitem__(self, k, v): self._opts[k] = v
    def __getitem__(self, k): return self._opts[k]
    def bind(self, seq, fn=None, add=None):
        if fn is not None and ("Button" in seq):
            self._opts["_click"] = _cmd(fn)
        elif fn is not None and ("Key" in seq):
            self._opts["_key"] = _cmd(fn)
    def pack(self, **kw): pass
    def grid(self, **kw): pass
    def place(self, **kw): pass
    def pack_forget(self): pass
    grid_forget = pack_forget
    place_forget = pack_forget
    def focus_set(self): pass
    focus = focus_set
    def destroy(self): pass
    def update_idletasks(self): pass
    def update(self): _flush_widgets()
    def after(self, ms, fn=None, *a):
        if fn is not None:
            fn(*a)
        return "idle0"
    after_idle = after

    def _spec(self, kind):
        spec = {"kind": kind}
        for k, v in self._opts.items():
            if isinstance(v, (str, int, float, bool, list)) or v is None:
                spec[k] = v
            elif hasattr(v, "get"):
                spec[k] = v.get()
        return spec


class Tk(_Misc):
    def __init__(self, **kw):
        super().__init__(None, **kw)
        self._is_root = True
        self._title = kw.get("title", "Tk")
        self._geo = None
        self._root = self
        _DEFAULT_ROOT[0] = self
        if self not in _ROOTS:
            _ROOTS.append(self)

    def title(self, t=None):
        if t is not None:
            self._title = t
        return self._title

    def geometry(self, g=None):
        if g is not None:
            self._geo = g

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
            kind = type(w).__name__.lower()
            try:
                items.append(w._spec(kind))
            except Exception:
                pass
        out.append({"title": getattr(r, "_title", "Tk"), "geo": getattr(r, "_geo", None),
                    "widgets": items})
    if out:
        _emit({"type": "tk", "windows": out})


_ROOTS = []


class Canvas(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.bg = kw.get("bg", kw.get("background", "#ffffff"))
        self.width = kw.get("width", 400)
        self.height = kw.get("height", 300)
        self.items = []
        self.pending_stack = []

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
        return self._item({"t": "t", "x": x, "y": y, "s": kw.get("text", ""),
                           "c": kw.get("fill", "#000000"), "sz": 12})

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
        return {"kind": "canvas", "bg": self.bg, "width": self.width,
                "height": self.height, "items": self.items}


class Button(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        if "command" in kw:
            self._opts["_click"] = _cmd(kw.pop("command"))

class Toplevel(_Misc): pass
class Label(_Misc): pass
class Frame(_Misc): pass
class LabelFrame(_Misc): pass
class Checkbutton(_Misc): pass
class Radiobutton(_Misc): pass
class Scale(_Misc): pass
class Listbox(_Misc): pass
class Scrollbar(_Misc): pass

class Entry(_Misc):
    def get(self): return str(self._opts.get("text", "") or self._opts.get("_val", ""))
    def insert(self, i, s): self._opts["text"] = str(self._opts.get("text", "")) + str(s)
    def delete(self, *a): self._opts["text"] = ""

class Text(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._lines = []
    def get(self, a=None, b=None): return "\n".join(self._lines)
    def insert(self, i, s):
        for ln in str(s).split("\n"):
            self._lines.append(ln)
    def delete(self, *a): self._lines.clear()
    def _spec(self, kind="text"):
        d = super()._spec(kind)
        d["text"] = "\n".join(self._lines)
        return d


def _var_class(base):
    class V:
        def __init__(self, master=None, value=None, name=None):
            self._v = base(value) if value is not None else base()
        def get(self): return self._v
        def set(self, v): self._v = v
    return V

StringVar = _var_class(str)
IntVar = _var_class(int)
DoubleVar = _var_class(float)
BooleanVar = _var_class(bool)


# ────────────────────────── turtle ──────────────────────────
class Turtle:
    def __init__(self, screen=None, shape="classic", visible=True, undobuffersize=None):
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
        self._speed = 5
        _TURTLES.append(self)

    # —— حركة ——
    def _move_to(self, nx, ny):
        px, py = self.x, self.y
        self.x, self.y = nx, ny
        if self._down:
            self.paths.append([round(px, 2), round(py, 2), round(nx, 2), round(ny, 2)])
        if self._fill_path is not None:
            self._fill_path.append([round(nx, 2), round(ny, 2)])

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

    def dot(self, size=None, *color): pass

    def speed(self, s=None):
        if s is not None:
            self._speed = s
        return self._speed

    def delay(self, d=None): pass
    def tracer(self, n=None, delay=None): pass
    def update(self): _flush_turtle()

    def pendown(self): self._down = True
    pd = down = pendown
    def penup(self): self._down = False
    pu = up = penup
    def isdown(self): return self._down

    # —— ألوان ——
    def pencolor(self, *c):
        if c: self._color = _color(*c)
        return self._color
    color = pencolor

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
        if self._fill_path and self._fill:
            self._fill_path.append([round(self.x, 2), round(self.y, 2)])
            self.fills.append({"path": self._fill_path, "fill": self._fill})
        self._fill_path = None

    # —— رسم/إظهار ——
    def stamp(self): return None
    def clearstamp(self, *a): pass
    def clearstamps(self, *a): pass
    def undo(self): pass
    def shapesize(self, *a, **k): pass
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

    # —— أحداث ——
    def onclick(self, fn, btn=1, add=None): _bind_click(fn)
    onscreenclick = onclick
    def onrelease(self, fn, *a, **k): pass
    def ondrag(self, fn, *a, **k): pass
    def onkey(self, fn, key=None): _bind_key(fn)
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
                "shape": self._shape_name, "paths": self.paths,
                "fills": self.fills, "texts": self.texts}


def _color(*c):
    if len(c) == 1:
        v = c[0]
        if isinstance(v, (tuple, list)):
            return "#%02x%02x%02x" % tuple(int(x) for x in v[:3])
        return v
    if len(c) == 2:
        return _color(c[0])
    return "#%02x%02x%02x" % tuple(int(x) for x in c[:3])


_TURTLES = []
_CLICK_BINDS = []
_KEY_BINDS = []
_DEFAULT_SCREEN = [None]


class TurtleScreen:
    def __init__(self, bg="#ffffff", width=640, height=480):
        self.bg = bg
        self.width = width
        self.height = height
        self._exit_on_click = False

    def bgcolor(self, *c):
        if c: self.bg = _color(*c)
        return self.bg

    def setup(self, width=640, height=480, startx=None, starty=None):
        self.width, self.height = width, height

    def title(self, t=None): pass
    def mode(self, m=None): pass
    def colormode(self, m=None): pass
    def tracer(self, n=None, delay=None): pass
    def update(self): _flush_turtle()
    def delay(self, d=None): pass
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
    def onkey(self, fn, key=None): _bind_key(fn)
    onkeypress = onkey
    def onclick(self, fn, btn=1, add=None): _bind_click(fn)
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


def _bind_click(fn):
    cid = _cmd(lambda x=0, y=0: fn(x, y))
    _CLICK_BINDS.append(cid)


def _bind_key(fn):
    cid = _cmd(fn)
    _KEY_BINDS.append(cid)


def _ui_loop():
    """حلقة معالجة أحداث الواجهة (أزرار/نقرات) في وضع Pyra Light."""
    import os as _os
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
    while not _os.path.exists(ev + ".stop") and not _window_gone():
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
        time.sleep(0.12)
    # أُوقف التشغيل من الواجهة: أبلغ بإغلاق النوافذ ليزول عرضها فورًا
    _close_window("turtle")
    _close_window("tk")


def _flush_turtle():
    if "turtle" in _closed:
        return
    screen = _DEFAULT_SCREEN[0]
    payload = {
        "type": "turtle",
        "bg": screen.bg if screen else "#ffffff",
        "w": screen.width if screen else 640,
        "h": screen.height if screen else 480,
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


def api_names(kind="turtle"):
    """أسماء API التي يدعمها الشيم — يستخدمها محرك الإكمال بدل استيراد tkinter."""
    if kind == "turtle":
        return sorted(set(_TOP_FUNCS) | {"Turtle", "RawTurtle", "RawPen", "Pen",
                                         "Screen", "TurtleScreen", "done", "mainloop",
                                         "bye", "exitonclick", "setup", "bgcolor", "title"},
                      key=str.lower)
    if kind in ("turtle.Turtle", "turtle.RawTurtle", "turtle.Pen", "turtle.RawPen"):
        return sorted([n for n in dir(Turtle) if not n.startswith("_")], key=str.lower)
    if kind in ("turtle.TurtleScreen", "turtle.Screen"):
        return sorted([n for n in dir(TurtleScreen) if not n.startswith("_")], key=str.lower)
    if kind == "tkinter":
        return sorted({"Tk", "TK", "Toplevel", "Canvas", "Button", "Label", "Entry", "Text",
                       "Frame", "LabelFrame", "Checkbutton", "Radiobutton", "Scale", "Listbox",
                       "Scrollbar", "Message", "Spinbox", "PanedWindow", "PhotoImage", "Menu",
                       "StringVar", "IntVar", "DoubleVar", "BooleanVar", "ttk", "messagebox",
                       "filedialog", "simpledialog", "colorchooser", "font", "END", "LEFT",
                       "RIGHT", "TOP", "BOTTOM", "X", "Y", "BOTH"}, key=str.lower)
    if kind == "tkinter.Tk":
        return sorted([n for n in dir(Tk) if not n.startswith("_")], key=str.lower)
    return []


# ────────────────────────── التثبيت ──────────────────────────
def install():
    """حقن tkinter و turtle في sys.modules."""
    tk = types.ModuleType("tkinter")
    tk.__pyra_shim__ = True
    exports = {
        "Tk": Tk, "TK": Tk, "Toplevel": Toplevel, "Canvas": Canvas, "Button": Button, "Label": Label,
        "Entry": Entry, "Text": Text, "Frame": Frame, "LabelFrame": LabelFrame,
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
            _emit({"type": "msgbox", "level": fn_name, "title": str(title), "message": str(message)})
            return True if fn_name in ("askyesno", "askokcancel", "askretrycancel") else None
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
    for name, base in [("Button", Button), ("Label", Label), ("Entry", Entry),
                       ("Frame", Frame), ("Combobox", Entry), ("Notebook", Frame),
                       ("Progressbar", Frame), ("Treeview", Frame),
                       ("Scrollbar", Scrollbar), ("Checkbutton", Checkbutton),
                       ("Radiobutton", Radiobutton), ("Scale", Scale),
                       ("LabelFrame", LabelFrame), ("Style", Frame)]:
        setattr(tt, name, base)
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
    turbo.title = lambda t=None: None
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
    _refs.clear()
    _next[0] = 0
    del _TURTLES[:]
    del _CLICK_BINDS[:]
    del _KEY_BINDS[:]
    _DEFAULT_SCREEN[0] = None
    del _ROOTS[:]
    _DEFAULT_ROOT[0] = None
    _closed.clear()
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
