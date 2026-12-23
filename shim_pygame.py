"""
PyMo Pygame Bridge — محرك pygame خفيف بلغة بايثون النقية فوق قماش HTML5 Canvas.

يُفعَّل تلقائيًا داخل PyMo (على الويب وعلى هواتف أندرويد 32-bit و64-bit)
بدون الحاجة إلى تثبيت حزمة pygame الأصلية أو مكتبات C/SDL2.

الآلية:
  • أي أمر رسم (fill / draw / blit / font.render) يُسجَّل كأوامر خفيفة JSON
  • عند display.flip()/update() تُبَث الإطارات بمعدل سلس إلى المتصفح عبر @@PYRA-UI@@
  • أحداث لوحة المفاتيح والماوس واللمس وإغلاق النافذة تُقرأ حيًا من PYRA_UI_EVENTS
"""

import base64
import json
import math
import mimetypes
import os
import sys
import time
import types

MAGIC = "@@PYRA-UI@@"

# ────────────────────────── الثوابت ──────────────────────────
QUIT = 256
ACTIVEEVENT = 1
KEYDOWN = 768
KEYUP = 769
MOUSEMOTION = 1024
MOUSEBUTTONDOWN = 1025
MOUSEBUTTONUP = 1026
MOUSEWHEEL = 1027
VIDEORESIZE = 32769
VIDEOEXPOSE = 32770
USEREVENT = 32866

# Flags
FULLSCREEN = -2147483648
DOUBLEBUF = 1073741824
HWSURFACE = 1
OPENGL = 2
RESIZABLE = 16
NOFRAME = 32
SCALED = 512
SRCALPHA = 65536
RLEACCEL = 16384

# Keys (متوافقة مع أرقام SDL/pygame القياسية وأسماء المتصفح)
K_UNKNOWN = 0
K_BACKSPACE = 8
K_TAB = 9
K_RETURN = 13
K_ESCAPE = 27
K_SPACE = 32
K_EXCLAIM = 33
K_COMMA = 44
K_MINUS = 45
K_PERIOD = 46
K_SLASH = 47
K_0, K_1, K_2, K_3, K_4, K_5, K_6, K_7, K_8, K_9 = range(48, 58)
K_SEMICOLON = 59
K_EQUALS = 61
K_LEFTBRACKET = 91
K_BACKSLASH = 92
K_RIGHTBRACKET = 93
K_a, K_b, K_c, K_d, K_e, K_f, K_g, K_h, K_i, K_j = range(97, 107)
K_k, K_l, K_m, K_n, K_o, K_p, K_q, K_r, K_s, K_t = range(107, 117)
K_u, K_v, K_w, K_x, K_y, K_z = range(117, 123)
K_DELETE = 127

K_UP = 1073741906
K_DOWN = 1073741905
K_RIGHT = 1073741903
K_LEFT = 1073741904
K_INSERT = 1073741897
K_HOME = 1073741898
K_END = 1073741899
K_PAGEUP = 1073741901
K_PAGEDOWN = 1073741902
K_LSHIFT = 1073742049
K_RSHIFT = 1073742053
K_LCTRL = 1073742048
K_RCTRL = 1073742052
K_LALT = 1073742050
K_RALT = 1073742054

K_F1, K_F2, K_F3, K_F4, K_F5, K_F6 = range(1073741882, 1073741888)
K_F7, K_F8, K_F9, K_F10, K_F11, K_F12 = range(1073741888, 1073741894)
K_KP0, K_KP1, K_KP2, K_KP3, K_KP4 = range(1073741922, 1073741927)
K_KP5, K_KP6, K_KP7, K_KP8, K_KP9 = range(1073741913, 1073741918)
K_KP_PERIOD = 1073741923
K_KP_DIVIDE = 1073741908
K_KP_MULTIPLY = 1073741909
K_KP_MINUS = 1073741910
K_KP_PLUS = 1073741911
K_KP_ENTER = 1073741912
K_KP_EQUALS = 1073741927
K_CAPSLOCK = 1073741881
K_NUMLOCK = 1073741907
K_SCROLLLOCK = 1073741895
K_PRINTSCREEN = 1073741894
K_PAUSE = 1073741896
K_QUOTE = 39
K_QUOTEDBL = 34
K_HASH = 35
K_DOLLAR = 36
K_AMPERSAND = 38
K_LEFTPAREN = 40
K_RIGHTPAREN = 41
K_ASTERISK = 42
K_PLUS = 43
K_COLON = 58
K_LESS = 60
K_GREATER = 62
K_QUESTION = 63
K_AT = 64
K_CARET = 94
K_UNDERSCORE = 95
K_BACKQUOTE = 96

KMOD_NONE = 0
KMOD_LSHIFT = 1
KMOD_RSHIFT = 2
KMOD_SHIFT = 3
KMOD_LCTRL = 64
KMOD_RCTRL = 128
KMOD_CTRL = 192
KMOD_LALT = 256
KMOD_RALT = 512
KMOD_ALT = 768
KMOD_CAPS = 8192
KMOD_NUM = 4096

_BROWSER_KEY_MAP = {
    "ArrowLeft": (K_LEFT, ""),
    "ArrowRight": (K_RIGHT, ""),
    "ArrowUp": (K_UP, ""),
    "ArrowDown": (K_DOWN, ""),
    " ": (K_SPACE, " "),
    "Space": (K_SPACE, " "),
    "Spacebar": (K_SPACE, " "),
    "Enter": (K_RETURN, "\r"),
    "Escape": (K_ESCAPE, ""),
    "Backspace": (K_BACKSPACE, ""),
    "Tab": (K_TAB, "\t"),
    "Delete": (K_DELETE, ""),
    "Shift": (K_LSHIFT, ""),
    "ShiftLeft": (K_LSHIFT, ""),
    "ShiftRight": (K_RSHIFT, ""),
    "Control": (K_LCTRL, ""),
    "ControlLeft": (K_LCTRL, ""),
    "ControlRight": (K_RCTRL, ""),
    "Alt": (K_LALT, ""),
    "AltLeft": (K_LALT, ""),
    "AltRight": (K_RALT, ""),
    "Home": (K_HOME, ""),
    "End": (K_END, ""),
    "PageUp": (K_PAGEUP, ""),
    "PageDown": (K_PAGEDOWN, ""),
}

_KEY_NAMES = {
    K_LEFT: "left", K_RIGHT: "right", K_UP: "up", K_DOWN: "down",
    K_SPACE: "space", K_RETURN: "return", K_ESCAPE: "escape",
    K_BACKSPACE: "backspace", K_TAB: "tab", K_DELETE: "delete",
    K_LSHIFT: "left shift", K_RSHIFT: "right shift",
    K_LCTRL: "left ctrl", K_RCTRL: "right ctrl",
    K_LALT: "left alt", K_RALT: "right alt",
}
for _c in range(ord("a"), ord("z") + 1):
    _KEY_NAMES[_c] = chr(_c)
for _c in range(ord("0"), ord("9") + 1):
    _KEY_NAMES[_c] = chr(_c)


def _map_browser_key(code):
    if not code:
        return (K_UNKNOWN, "")
    s = str(code)
    if s in _BROWSER_KEY_MAP:
        return _BROWSER_KEY_MAP[s]
    if s.startswith("Key") and len(s) == 4:
        ch = s[3].lower()
        return (ord(ch), ch)
    if s.startswith("Digit") and len(s) == 6:
        ch = s[5]
        return (ord(ch), ch)
    if len(s) == 1:
        ch = s.lower()
        return (ord(ch), s)
    if s.startswith("F") and s[1:].isdigit():
        n = int(s[1:])
        if 1 <= n <= 12:
            return (K_F1 + n - 1, "")
    return (K_UNKNOWN, "")


# ────────────────────────── الحالة الداخلية ──────────────────────────
_START_TIME = time.monotonic()
_INITIALIZED = False
_FONT_INIT = False
_SCREEN = None
_CAPTION = "PyMo Pygame"
_FRAME_NUM = 0
_LAST_EMIT = 0.0
_MIN_EMIT_INTERVAL = 0.004  # يسمح بثبات 60+ FPS دون إسقاط إطارات Clock.tick(60)
# بث الفروقات: كل إطار يرسل الأوامر الجديدة فقط (بدل القائمة كاملة) —
# يقلل حجم JSON بنسبة كبيرة ويجعل 60fps ناعمة حتى على الهاتف.
_EMITTED_LEN = 0        # عدد الأوامر المبثوثة سابقًا
_OPS_EPOCH = 0          # يزداد عند إعادة بناء الرسم (fill كامل / scroll)
_EMITTED_EPOCH = -1     # حقبة آخر بث


def _bump_ops_epoch():
    global _OPS_EPOCH
    _OPS_EPOCH += 1
_CLOSED = False
_LAST_DRAIN_CHECK = 0.0

_EVENTS_FILE = os.environ.get("PYRA_UI_EVENTS", "")
_EVENTS_OFFSET = 0
_EVENT_QUEUE = []
_PRESSED_KEYS = set()
_MOUSE_POS = [0, 0]
_MOUSE_LAST_POS = [0, 0]
_MOUSE_REL = [0, 0]
_MOUSE_BUTTONS = [False, False, False]
_MOUSE_VISIBLE = True
_MOUSE_FOCUSED = True
_EVENT_GRAB = False
_NEXT_USER_EVENT = USEREVENT + 1
_ALLOW_SCREENSAVER = True
_TIMERS = {}  # event_type -> [interval_ms, next_fire_time]
_KEY_REPEAT = (0, 0)
_BLOCKED_EVENTS = set()
_IMG_CACHE = {}


def _emit(obj):
    try:
        print(MAGIC + json.dumps(obj, ensure_ascii=False, separators=(",", ":")), flush=True)
    except Exception:
        pass


def reset():
    global _START_TIME, _INITIALIZED, _FONT_INIT, _SCREEN, _CAPTION
    global _FRAME_NUM, _LAST_EMIT, _CLOSED, _EVENTS_FILE, _EVENTS_OFFSET
    global _MOUSE_VISIBLE, _KEY_REPEAT, _LAST_DRAIN_CHECK
    global _EMITTED_LEN, _EMITTED_EPOCH
    _START_TIME = time.monotonic()
    _INITIALIZED = False
    _FONT_INIT = False
    _SCREEN = None
    _CAPTION = "PyMo Pygame"
    _FRAME_NUM = 0
    _LAST_EMIT = 0.0
    _EMITTED_LEN = 0
    _EMITTED_EPOCH = -1
    _CLOSED = False
    _LAST_DRAIN_CHECK = 0.0
    _EVENTS_FILE = os.environ.get("PYRA_UI_EVENTS", "")
    _EVENTS_OFFSET = 0
    _EVENT_QUEUE.clear()
    _PRESSED_KEYS.clear()
    _MOUSE_POS[0], _MOUSE_POS[1] = 0, 0
    _MOUSE_LAST_POS[0], _MOUSE_LAST_POS[1] = 0, 0
    _MOUSE_REL[0], _MOUSE_REL[1] = 0, 0
    _MOUSE_BUTTONS[0], _MOUSE_BUTTONS[1], _MOUSE_BUTTONS[2] = False, False, False
    _MOUSE_VISIBLE = True
    _TIMERS.clear()
    _KEY_REPEAT = (0, 0)
    _BLOCKED_EVENTS.clear()
    _IMG_CACHE.clear()


def _check_stop_and_drain(force=False):
    """قراءة أحداث لوحة المفاتيح والماوس واللمس وإغلاق النافذة من الواجهة بأقل كلفة."""
    global _EVENTS_OFFSET, _CLOSED, _LAST_DRAIN_CHECK
    now = time.monotonic()
    if not force and (now - _LAST_DRAIN_CHECK) < 0.005:
        return
    _LAST_DRAIN_CHECK = now

    if _EVENTS_FILE and os.path.exists(_EVENTS_FILE + ".stop"):
        if not _CLOSED:
            _CLOSED = True
            _EVENT_QUEUE.append(Event(QUIT))
        return

    chunk = ""
    if _EVENTS_FILE:
        try:
            st = os.stat(_EVENTS_FILE)
            sz = st.st_size
            if sz < _EVENTS_OFFSET:
                _EVENTS_OFFSET = 0
            if sz > _EVENTS_OFFSET:
                with open(_EVENTS_FILE, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(_EVENTS_OFFSET)
                    chunk = f.read()
                    _EVENTS_OFFSET = f.tell()
        except OSError:
            pass

    if chunk:
        for raw in chunk.splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw)
            except Exception:
                continue
            kind = ev.get("kind")
            if kind == "close":
                if not _CLOSED:
                    _CLOSED = True
                    _EVENT_QUEUE.append(Event(QUIT))
            elif kind == "pg_key":
                code = ev.get("code", "")
                down = bool(ev.get("down", False))
                k, uni = _map_browser_key(code)
                if k == K_UNKNOWN:
                    continue
                if down:
                    if k not in _PRESSED_KEYS:
                        _PRESSED_KEYS.add(k)
                        _EVENT_QUEUE.append(Event(KEYDOWN, key=k, unicode=uni, mod=_get_mods()))
                else:
                    _PRESSED_KEYS.discard(k)
                    _EVENT_QUEUE.append(Event(KEYUP, key=k, unicode="", mod=_get_mods()))
            elif kind == "pg_mouse":
                action = ev.get("action", "")
                x = int(round(float(ev.get("x", 0))))
                y = int(round(float(ev.get("y", 0))))
                btn = int(ev.get("btn", 1) or 1)
                rel = (x - _MOUSE_LAST_POS[0], y - _MOUSE_LAST_POS[1])
                _MOUSE_REL[0] += rel[0]
                _MOUSE_REL[1] += rel[1]
                _MOUSE_LAST_POS[0], _MOUSE_LAST_POS[1] = x, y
                _MOUSE_POS[0], _MOUSE_POS[1] = x, y
                bi = max(0, min(2, btn - 1))
                if action == "down":
                    _MOUSE_BUTTONS[bi] = True
                    _EVENT_QUEUE.append(Event(MOUSEBUTTONDOWN, pos=(x, y), button=btn))
                elif action == "up":
                    _MOUSE_BUTTONS[bi] = False
                    _EVENT_QUEUE.append(Event(MOUSEBUTTONUP, pos=(x, y), button=btn))
                elif action == "move":
                    _EVENT_QUEUE.append(
                        Event(MOUSEMOTION, pos=(x, y), rel=rel, buttons=tuple(1 if b else 0 for b in _MOUSE_BUTTONS))
                    )
    # مؤقتات المستخدم
    for etype, spec in list(_TIMERS.items()):
        interval_s, nxt = spec
        if now >= nxt:
            _EVENT_QUEUE.append(Event(etype))
            spec[1] = now + interval_s


def _get_mods():
    m = 0
    if K_LSHIFT in _PRESSED_KEYS:
        m |= KMOD_LSHIFT
    if K_RSHIFT in _PRESSED_KEYS:
        m |= KMOD_RSHIFT
    if K_LCTRL in _PRESSED_KEYS:
        m |= KMOD_LCTRL
    if K_RCTRL in _PRESSED_KEYS:
        m |= KMOD_RCTRL
    if K_LALT in _PRESSED_KEYS:
        m |= KMOD_LALT
    if K_RALT in _PRESSED_KEYS:
        m |= KMOD_RALT
    return m


# ────────────────────────── الألوان ──────────────────────────
class Color:
    def __init__(self, r, g=None, b=None, a=255):
        if isinstance(r, Color):
            self.r, self.g, self.b, self.a = r.r, r.g, r.b, r.a
        elif isinstance(r, str):
            s = r.strip()
            if s.startswith("#"):
                hx = s[1:]
                if len(hx) == 3:
                    hx = "".join(c * 2 for c in hx)
                if len(hx) >= 6:
                    self.r = int(hx[0:2], 16)
                    self.g = int(hx[2:4], 16)
                    self.b = int(hx[4:6], 16)
                    self.a = int(hx[6:8], 16) if len(hx) >= 8 else 255
                else:
                    self.r, self.g, self.b, self.a = 255, 255, 255, 255
            else:
                self._name = s
                self.r, self.g, self.b, self.a = 255, 255, 255, 255
        elif isinstance(r, (tuple, list)):
            self.r = int(r[0]) if len(r) > 0 else 0
            self.g = int(r[1]) if len(r) > 1 else 0
            self.b = int(r[2]) if len(r) > 2 else 0
            self.a = int(r[3]) if len(r) > 3 else 255
        else:
            self.r = int(r)
            self.g = int(g or 0)
            self.b = int(b or 0)
            self.a = int(255 if a is None else a)

    def __iter__(self):
        return iter((self.r, self.g, self.b, self.a))

    def __getitem__(self, i):
        return (self.r, self.g, self.b, self.a)[i]

    def __len__(self):
        return 4

    def normalize(self):
        return (self.r / 255.0, self.g / 255.0, self.b / 255.0, self.a / 255.0)
    def lerp(self, color, amount):
        o = Color(color)
        t = max(0.0, min(1.0, float(amount)))
        return Color(
            int(round(self.r + (o.r - self.r) * t)),
            int(round(self.g + (o.g - self.g) * t)),
            int(round(self.b + (o.b - self.b) * t)),
            int(round(self.a + (o.a - self.a) * t)),
        )
    def correct_gamma(self, gamma):
        g = float(gamma)
        return Color(
            int(round(255 * ((self.r / 255.0) ** g))),
            int(round(255 * ((self.g / 255.0) ** g))),
            int(round(255 * ((self.b / 255.0) ** g))),
            self.a,
        )
    def grayscale(self):
        v = int(round(0.299 * self.r + 0.587 * self.g + 0.114 * self.b))
        return Color(v, v, v, self.a)
    def update(self, r, g=None, b=None, a=255):
        o = Color(r, g, b, a)
        self.r, self.g, self.b, self.a = o.r, o.g, o.b, o.a
    def __repr__(self):
        return f"Color({self.r}, {self.g}, {self.b}, {self.a})"


def _color_str(c):
    if c is None:
        return "#000000"
    if isinstance(c, str):
        return c
    if isinstance(c, Color):
        if hasattr(c, "_name"):
            return c._name
        if c.a < 255:
            return f"rgba({c.r},{c.g},{c.b},{round(c.a / 255, 3)})"
        return f"rgb({c.r},{c.g},{c.b})"
    if isinstance(c, (tuple, list)):
        r = max(0, min(255, int(c[0]))) if len(c) > 0 else 0
        g = max(0, min(255, int(c[1]))) if len(c) > 1 else 0
        b = max(0, min(255, int(c[2]))) if len(c) > 2 else 0
        if len(c) >= 4 and int(c[3]) < 255:
            a = max(0.0, min(1.0, float(c[3]) / 255.0))
            return f"rgba({r},{g},{b},{round(a, 3)})"
        return f"rgb({r},{g},{b})"
    if isinstance(c, int):
        r = (c >> 16) & 255
        g = (c >> 8) & 255
        b = c & 255
        return f"rgb({r},{g},{b})"
    return "#ffffff"


def _num(v):
    r = round(float(v), 1)
    i = int(r)
    return i if r == i else r


# ────────────────────────── Rect ──────────────────────────
class Rect:
    def __init__(self, *args):
        if len(args) == 1:
            a = args[0]
            if isinstance(a, Rect):
                x, y, w, h = a.x, a.y, a.w, a.h
            elif len(a) == 4:
                x, y, w, h = a
            elif len(a) == 2:
                (x, y), (w, h) = a
            else:
                x = y = w = h = 0
        elif len(args) == 2:
            (x, y), (w, h) = args
        elif len(args) == 4:
            x, y, w, h = args
        else:
            x = y = w = h = 0
        self._x = float(x)
        self._y = float(y)
        self._w = float(w)
        self._h = float(h)

    @property
    def x(self): return int(self._x)
    @x.setter
    def x(self, v): self._x = float(v)
    @property
    def y(self): return int(self._y)
    @y.setter
    def y(self, v): self._y = float(v)
    @property
    def w(self): return int(self._w)
    @w.setter
    def w(self, v): self._w = float(v)
    @property
    def h(self): return int(self._h)
    @h.setter
    def h(self, v): self._h = float(v)

    width = w
    height = h
    left = x
    top = y

    @property
    def right(self): return int(self._x + self._w)
    @right.setter
    def right(self, v): self._x = float(v) - self._w
    @property
    def bottom(self): return int(self._y + self._h)
    @bottom.setter
    def bottom(self, v): self._y = float(v) - self._h
    @property
    def centerx(self): return int(self._x + self._w / 2)
    @centerx.setter
    def centerx(self, v): self._x = float(v) - self._w / 2
    @property
    def centery(self): return int(self._y + self._h / 2)
    @centery.setter
    def centery(self, v): self._y = float(v) - self._h / 2
    @property
    def center(self): return (self.centerx, self.centery)
    @center.setter
    def center(self, v): self.centerx, self.centery = v
    @property
    def size(self): return (self.w, self.h)
    @size.setter
    def size(self, v): self._w, self._h = float(v[0]), float(v[1])
    @property
    def topleft(self): return (self.left, self.top)
    @topleft.setter
    def topleft(self, v): self.left, self.top = v
    @property
    def topright(self): return (self.right, self.top)
    @topright.setter
    def topright(self, v): self.right, self.top = v
    @property
    def bottomleft(self): return (self.left, self.bottom)
    @bottomleft.setter
    def bottomleft(self, v): self.left, self.bottom = v
    @property
    def bottomright(self): return (self.right, self.bottom)
    @bottomright.setter
    def bottomright(self, v): self.right, self.bottom = v
    @property
    def midtop(self): return (self.centerx, self.top)
    @midtop.setter
    def midtop(self, v): self.centerx, self.top = v
    @property
    def midbottom(self): return (self.centerx, self.bottom)
    @midbottom.setter
    def midbottom(self, v): self.centerx, self.bottom = v
    @property
    def midleft(self): return (self.left, self.centery)
    @midleft.setter
    def midleft(self, v): self.left, self.centery = v
    @property
    def midright(self): return (self.right, self.centery)
    @midright.setter
    def midright(self, v): self.right, self.centery = v

    def copy(self): return Rect(self._x, self._y, self._w, self._h)
    def move(self, x, y=None):
        if y is None:
            x, y = x
        return Rect(self._x + x, self._y + y, self._w, self._h)
    def move_ip(self, x, y=None):
        if y is None:
            x, y = x
        self._x += x
        self._y += y
    def inflate(self, x, y=None):
        if y is None:
            x, y = x
        return Rect(self._x - x / 2, self._y - y / 2, self._w + x, self._h + y)
    def inflate_ip(self, x, y=None):
        if y is None:
            x, y = x
        self._x -= x / 2
        self._y -= y / 2
        self._w += x
        self._h += y
    def clamp(self, other):
        o = Rect(other)
        r = self.copy()
        r.clamp_ip(o)
        return r
    def clamp_ip(self, other):
        o = Rect(other)
        if self._w >= o._w:
            self._x = o._x + (o._w - self._w) / 2
        else:
            self._x = max(o._x, min(self._x, o._x + o._w - self._w))
        if self._h >= o._h:
            self._y = o._y + (o._h - self._h) / 2
        else:
            self._y = max(o._y, min(self._y, o._y + o._h - self._h))
    def union(self, other):
        o = Rect(other)
        x1 = min(self._x, o._x)
        y1 = min(self._y, o._y)
        x2 = max(self._x + self._w, o._x + o._w)
        y2 = max(self._y + self._h, o._y + o._h)
        return Rect(x1, y1, x2 - x1, y2 - y1)
    def colliderect(self, other):
        o = Rect(other)
        return (
            self._x < o._x + o._w and
            self._x + self._w > o._x and
            self._y < o._y + o._h and
            self._y + self._h > o._y
        )
    def collidepoint(self, x, y=None):
        if y is None:
            x, y = x
        return (self._x <= x < self._x + self._w) and (self._y <= y < self._y + self._h)
    def collidelist(self, rects):
        for i, r in enumerate(rects):
            if self.colliderect(r):
                return i
        return -1
    def collidelistall(self, rects):
        return [i for i, r in enumerate(rects) if self.colliderect(r)]
    def contains(self, other):
        o = Rect(other)
        return (
            self._x <= o._x and self._y <= o._y and
            self._x + self._w >= o._x + o._w and
            self._y + self._h >= o._y + o._h
        )
    def fit(self, other):
        o = Rect(other)
        if self._w <= 0 or self._h <= 0:
            return Rect(o.centerx, o.centery, 0, 0)
        sc = min(o._w / self._w, o._h / self._h)
        r = Rect(0, 0, self._w * sc, self._h * sc)
        r.center = o.center
        return r
    def normalize(self):
        if self._w < 0:
            self._x += self._w
            self._w = -self._w
        if self._h < 0:
            self._y += self._h
            self._h = -self._h
    def update(self, *args):
        o = Rect(*args)
        self._x, self._y, self._w, self._h = o._x, o._y, o._w, o._h
    def scale_by(self, x, y=None):
        sy = x if y is None else y
        r = self.copy()
        r.scale_by_ip(x, sy)
        return r
    def scale_by_ip(self, x, y=None):
        sy = x if y is None else y
        cx, cy = self.centerx, self.centery
        self._w *= float(x)
        self._h *= float(sy)
        self.center = (cx, cy)
    def collidedict(self, d, use_values=0):
        for k, v in d.items():
            if self.colliderect(v if use_values else k):
                return (k, v)
        return None
    def collidedictall(self, d, use_values=0):
        return [(k, v) for k, v in d.items() if self.colliderect(v if use_values else k)]
    def __iter__(self): return iter((self.x, self.y, self.w, self.h))
    def __len__(self): return 4
    def __getitem__(self, i): return (self.x, self.y, self.w, self.h)[i]
    def __eq__(self, other):
        try:
            o = Rect(other)
            return self.x == o.x and self.y == o.y and self.w == o.w and self.h == o.h
        except Exception:
            return False
    def __repr__(self): return f"<rect({self.x}, {self.y}, {self.w}, {self.h})>"


# ────────────────────────── Vector2 ──────────────────────────
class Vector2:
    def __init__(self, x=0.0, y=None):
        if y is None:
            if isinstance(x, Vector2):
                x, y = x.x, x.y
            elif isinstance(x, (tuple, list)):
                x, y = x[0], x[1]
            else:
                y = x
        self.x = float(x)
        self.y = float(y)

    def length(self): return math.hypot(self.x, self.y)
    def length_squared(self): return self.x * self.x + self.y * self.y
    def normalize(self):
        l = self.length()
        return Vector2(self.x / l, self.y / l) if l > 0 else Vector2(0, 0)
    def normalize_ip(self):
        l = self.length()
        if l > 0:
            self.x /= l
            self.y /= l
    def distance_to(self, other):
        o = Vector2(other)
        return math.hypot(self.x - o.x, self.y - o.y)
    def dot(self, other):
        o = Vector2(other)
        return self.x * o.x + self.y * o.y
    def cross(self, other):
        o = Vector2(other)
        return self.x * o.y - self.y * o.x
    def rotate(self, angle):
        rad = math.radians(float(angle))
        c, s = math.cos(rad), math.sin(rad)
        return Vector2(self.x * c - self.y * s, self.x * s + self.y * c)
    def rotate_ip(self, angle):
        r = self.rotate(angle)
        self.x, self.y = r.x, r.y
    def angle_to(self, other):
        o = Vector2(other)
        return math.degrees(math.atan2(o.y, o.x) - math.atan2(self.y, self.x))
    def lerp(self, other, weight):
        o = Vector2(other)
        t = float(weight)
        return Vector2(self.x + (o.x - self.x) * t, self.y + (o.y - self.y) * t)
    def reflect(self, normal):
        n = Vector2(normal).normalize()
        return self - n * (2.0 * self.dot(n))
    def scale_to_length(self, length):
        l = self.length()
        if l > 0:
            sc = float(length) / l
            self.x *= sc
            self.y *= sc
    def clamp_magnitude(self, max_length):
        l = self.length()
        if l > float(max_length) and l > 0:
            return self * (float(max_length) / l)
        return self.copy()
    def move_towards(self, target, max_distance):
        o = Vector2(target)
        delta = o - self
        d = delta.length()
        if d <= max_distance or d == 0:
            return o.copy()
        return self + delta * (max_distance / d)
    def update(self, x=0.0, y=None):
        v = Vector2(x, y)
        self.x, self.y = v.x, v.y
    def copy(self): return Vector2(self.x, self.y)
    def __add__(self, o):
        o = Vector2(o); return Vector2(self.x + o.x, self.y + o.y)
    def __sub__(self, o):
        o = Vector2(o); return Vector2(self.x - o.x, self.y - o.y)
    def __mul__(self, s): return Vector2(self.x * s, self.y * s)
    def __rmul__(self, s): return Vector2(self.x * s, self.y * s)
    def __truediv__(self, s): return Vector2(self.x / s, self.y / s)
    def __neg__(self): return Vector2(-self.x, -self.y)
    def __iter__(self): return iter((self.x, self.y))
    def __len__(self): return 2
    def __getitem__(self, i): return (self.x, self.y)[i]
    def __repr__(self): return f"<Vector2({self.x}, {self.y})>"


# ────────────────────────── Surface ──────────────────────────
class Surface:
    def __init__(self, size, flags=0, depth=32):
        self._w = max(1, int(size[0]))
        self._h = max(1, int(size[1]))
        self._flags = flags
        self._alpha = 255
        self._ops = []
        self._img_uri = None
        self._text_spec = None

    def get_size(self): return (self._w, self._h)
    def get_width(self): return self._w
    def get_height(self): return self._h
    def get_flags(self): return self._flags
    def get_alpha(self): return self._alpha
    def set_alpha(self, a): self._alpha = 255 if a is None else max(0, min(255, int(a)))
    def set_colorkey(self, *a, **kw): pass
    def convert(self, *a): return self
    def convert_alpha(self, *a): return self
    def lock(self): pass
    def unlock(self): pass
    def copy(self):
        s = Surface((self._w, self._h), self._flags)
        s._ops = [list(op) for op in self._ops]
        s._alpha = self._alpha
        s._img_uri = self._img_uri
        s._text_spec = dict(self._text_spec) if self._text_spec else None
        return s
    def get_rect(self, **kwargs):
        r = Rect(0, 0, self._w, self._h)
        for k, v in kwargs.items():
            setattr(r, k, v)
        return r
    def fill(self, color, rect=None, special_flags=0):
        cs = _color_str(color)
        if rect is None:
            self._ops.clear()
            self._ops.append(["f", cs])
            _bump_ops_epoch()
            return Rect(0, 0, self._w, self._h)
        rr = Rect(rect)
        self._ops.append(["r", cs, round(rr._x, 1), round(rr._y, 1), round(rr._w, 1), round(rr._h, 1), 0, 0])
        return rr
    def blit(self, source, dest, area=None, special_flags=0):
        if isinstance(dest, Rect):
            dx, dy = dest._x, dest._y
        else:
            dx, dy = float(dest[0]), float(dest[1])
        if source is None:
            return Rect(dx, dy, 0, 0)
        if source._text_spec:
            ts = source._text_spec
            self._ops.append([
                "t", ts["color"], ts["text"], _num(dx), _num(dy),
                ts["size"], ts.get("bg"), 1 if ts.get("bold") else 0
            ])
        elif source._img_uri:
            self._ops.append([
                "img", source._img_uri, _num(dx), _num(dy),
                _num(source._w), _num(source._h),
                round(source._alpha / 255.0, 2) if source._alpha < 255 else 1
            ])
        elif source._ops:
            full_same = (dx == 0 and dy == 0 and source._w == self._w and source._h == self._h)
            for op in source._ops:
                if op[0] == "f" and not full_same:
                    self._ops.append(["r", op[1], _num(dx), _num(dy), _num(source._w), _num(source._h), 0, 0])
                else:
                    self._ops.append(_translate_op(op, dx, dy))
        return Rect(dx, dy, source._w, source._h)
    def blits(self, blit_sequence, doreturn=1):
        return [self.blit(item[0], item[1]) for item in blit_sequence] if doreturn else None
    def subsurface(self, *args):
        return self.copy()
    def get_at(self, pos):
        return Color(0, 0, 0, 255)
    def set_at(self, pos, color):
        x, y = int(pos[0]), int(pos[1])
        self._ops.append(["r", _color_str(color), x, y, 1, 1, 0, 0])
    def get_colorkey(self): return None
    def get_bounding_rect(self, min_alpha=1): return Rect(0, 0, self._w, self._h)
    def get_parent(self): return None
    def get_abs_offset(self): return (0, 0)
    def get_masks(self): return (0xFF0000, 0x00FF00, 0x0000FF, 0xFF000000)
    def scroll(self, dx=0, dy=0):
        self._ops = [_translate_op(op, dx, dy) for op in self._ops]
        _bump_ops_epoch()


def _translate_op(op, dx, dy):
    k = op[0]
    if k == "c":
        return [k, op[1], round(op[2] + dx, 1), round(op[3] + dy, 1), op[4], op[5]]
    if k in ("r", "e"):
        return [k, op[1], round(op[2] + dx, 1), round(op[3] + dy, 1), op[4], op[5], op[6], *op[7:]]
    if k == "l":
        return [k, op[1], round(op[2] + dx, 1), round(op[3] + dy, 1), round(op[4] + dx, 1), round(op[5] + dy, 1), op[6]]
    if k in ("p", "ls"):
        pts = [[round(px + dx, 1), round(py + dy, 1)] for px, py in op[2 if k == "p" else 3]]
        if k == "p":
            return [k, op[1], pts, op[3]]
        return [k, op[1], op[2], pts, op[4]]
    if k == "t":
        return [k, op[1], op[2], round(op[3] + dx, 1), round(op[4] + dy, 1), *op[5:]]
    if k == "img":
        return [k, op[1], round(op[2] + dx, 1), round(op[3] + dy, 1), *op[4:]]
    return list(op)


# ────────────────────────── Event ──────────────────────────
class Event:
    def __init__(self, event_type, **attrs):
        self.type = event_type
        self.dict = dict(attrs)
        for k, v in attrs.items():
            setattr(self, k, v)
    def __repr__(self):
        return f"<Event({self.type}, {self.dict})>"


# ────────────────────────── وحدات فرعية ──────────────────────────
def _make_module(name):
    m = types.ModuleType(name)
    return m


def _build_display_module():
    mod = _make_module("pygame.display")

    def init(): pass
    def quit(): pass
    def get_init(): return _INITIALIZED
    def set_mode(size=(640, 480), flags=0, depth=0, display=0, vsync=0):
        global _SCREEN, _INITIALIZED, _FRAME_NUM
        _INITIALIZED = True
        w, h = int(size[0]), int(size[1])
        _SCREEN = Surface((w, h), flags)
        _SCREEN.fill((0, 0, 0))
        _FRAME_NUM = 0
        flip(force=True)
        return _SCREEN
    def get_surface(): return _SCREEN
    def set_caption(title, icontitle=None):
        global _CAPTION
        _CAPTION = str(title)
    def get_caption(): return (_CAPTION, _CAPTION)
    def set_icon(surface): pass
    def iconify(): return False
    def Info():
        w, h = _SCREEN.get_size() if _SCREEN else (640, 480)
        return types.SimpleNamespace(current_w=w, current_h=h, hw=0, wm=1)
    def flip(force=False):
        global _FRAME_NUM, _LAST_EMIT, _EMITTED_LEN, _EMITTED_EPOCH
        if _SCREEN is None:
            return
        _check_stop_and_drain()
        now = time.monotonic()
        if not force and (now - _LAST_EMIT) < _MIN_EMIT_INTERVAL:
            return
        _LAST_EMIT = now
        _FRAME_NUM += 1
        all_ops = _SCREEN._ops
        total = len(all_ops)
        # اقتطاع وقائي: عند تجاوز الحد نرسل آخر 1200 مع إعادة بناء كاملة
        if total > 1200:
            ops = all_ops[-1200:]
            _emit({
                "type": "pygame",
                "w": _SCREEN._w,
                "h": _SCREEN._h,
                "title": _CAPTION,
                "frame": _FRAME_NUM,
                "ops": ops,
                "reset": True,
                "base": total - len(ops),
                "total": total,
            })
            _EMITTED_LEN = total
            _EMITTED_EPOCH = _OPS_EPOCH
            return
        if _EMITTED_EPOCH == _OPS_EPOCH and _EMITTED_LEN <= total:
            # فروقات: الأوامر الجديدة فقط منذ آخر إطار
            delta = all_ops[_EMITTED_LEN:]
            reset = False
            base = _EMITTED_LEN
        else:
            # إعادة بناء: لقطة كاملة (fill كامل/scroll/أول إطار/شاشة جديدة)
            delta = all_ops
            reset = True
            base = 0
        _EMITTED_LEN = total
        _EMITTED_EPOCH = _OPS_EPOCH
        _emit({
            "type": "pygame",
            "w": _SCREEN._w,
            "h": _SCREEN._h,
            "title": _CAPTION,
            "frame": _FRAME_NUM,
            "ops": delta,
            "reset": reset,
            "base": base,
            "total": total,
        })
    def update(rectangle=None):
        flip(force=False)

    def get_driver(): return "pymo-canvas"
    def get_active(): return not _CLOSED
    def get_window_size(): return _SCREEN.get_size() if _SCREEN else (640, 400)
    def get_desktop_sizes(): return [get_window_size()]
    def list_modes(depth=0, flags=0, display=0): return [(640, 400), (800, 600), (1024, 768)]
    def mode_ok(size, flags=0, depth=0, display=0): return 32
    def toggle_fullscreen(): return 0
    def is_fullscreen(): return False
    def get_wm_info(): return {"window": 1, "driver": "pymo-canvas"}
    def set_allow_screensaver(v=True):
        global _ALLOW_SCREENSAVER
        _ALLOW_SCREENSAVER = bool(v)
    def get_allow_screensaver(): return _ALLOW_SCREENSAVER

    mod.init = init
    mod.quit = quit
    mod.get_init = get_init
    mod.set_mode = set_mode
    mod.get_surface = get_surface
    mod.set_caption = set_caption
    mod.get_caption = get_caption
    mod.set_icon = set_icon
    mod.iconify = iconify
    mod.Info = Info
    mod.flip = flip
    mod.update = update
    mod.get_driver = get_driver
    mod.get_active = get_active
    mod.get_window_size = get_window_size
    mod.get_desktop_sizes = get_desktop_sizes
    mod.list_modes = list_modes
    mod.mode_ok = mode_ok
    mod.toggle_fullscreen = toggle_fullscreen
    mod.is_fullscreen = is_fullscreen
    mod.get_wm_info = get_wm_info
    mod.set_allow_screensaver = set_allow_screensaver
    mod.get_allow_screensaver = get_allow_screensaver
    return mod


def _build_draw_module():
    mod = _make_module("pygame.draw")

    def circle(surface, color, center, radius, width=0, **kw):
        cx, cy = float(center[0]), float(center[1])
        r = max(0.0, float(radius))
        surface._ops.append(["c", _color_str(color), _num(cx), _num(cy), _num(r), int(width)])
        return Rect(cx - r, cy - r, r * 2, r * 2)

    def rect(surface, color, r, width=0, border_radius=-1,
             border_top_left_radius=-1, border_top_right_radius=-1,
             border_bottom_left_radius=-1, border_bottom_right_radius=-1):
        rr = Rect(r)
        br = max(0, int(border_radius)) if border_radius and border_radius > 0 else 0
        if not br:
            cands = [x for x in (border_top_left_radius, border_top_right_radius, border_bottom_left_radius, border_bottom_right_radius) if x and x > 0]
            if cands:
                br = max(cands)
        surface._ops.append(["r", _color_str(color), _num(rr._x), _num(rr._y), _num(rr._w), _num(rr._h), int(width), br])
        return rr

    def line(surface, color, start_pos, end_pos, width=1):
        x1, y1 = float(start_pos[0]), float(start_pos[1])
        x2, y2 = float(end_pos[0]), float(end_pos[1])
        surface._ops.append(["l", _color_str(color), _num(x1), _num(y1), _num(x2), _num(y2), max(1, int(width))])
        return Rect(min(x1, x2), min(y1, y2), abs(x2 - x1) + width, abs(y2 - y1) + width)

    def aaline(surface, color, start_pos, end_pos, blend=1):
        return line(surface, color, start_pos, end_pos, 1)

    def lines(surface, color, closed, points, width=1):
        pts = [[_num(p[0]), _num(p[1])] for p in points]
        if len(pts) >= 2:
            surface._ops.append(["ls", _color_str(color), 1 if closed else 0, pts, max(1, int(width))])
        return Rect(0, 0, 0, 0)

    def aalines(surface, color, closed, points, blend=1):
        return lines(surface, color, closed, points, 1)

    def polygon(surface, color, points, width=0):
        pts = [[_num(p[0]), _num(p[1])] for p in points]
        if len(pts) >= 3:
            surface._ops.append(["p", _color_str(color), pts, int(width)])
        return Rect(0, 0, 0, 0)

    def ellipse(surface, color, r, width=0):
        rr = Rect(r)
        surface._ops.append(["e", _color_str(color), _num(rr._x), _num(rr._y), _num(rr._w), _num(rr._h), int(width)])
        return rr

    def arc(surface, color, r, start_angle, stop_angle, width=1):
        rr = Rect(r)
        surface._ops.append([
            "a", _color_str(color), _num(rr._x), _num(rr._y), _num(rr._w), _num(rr._h),
            round(float(start_angle), 4), round(float(stop_angle), 4), max(1, int(width))
        ])
        return rr

    mod.circle = circle
    mod.rect = rect
    mod.line = line
    mod.aaline = aaline
    mod.lines = lines
    mod.aalines = aalines
    mod.polygon = polygon
    mod.ellipse = ellipse
    mod.arc = arc
    return mod


class _KeyState:
    def __getitem__(self, key):
        return key in _PRESSED_KEYS
    def __len__(self):
        return 512


def _build_key_module():
    mod = _make_module("pygame.key")
    def get_pressed():
        _check_stop_and_drain()
        return _KeyState()
    def get_mods():
        _check_stop_and_drain()
        return _get_mods()
    def set_repeat(delay=0, interval=0):
        global _KEY_REPEAT
        _KEY_REPEAT = (delay, interval)
    def get_repeat(): return _KEY_REPEAT
    def name(k): return _KEY_NAMES.get(k, f"key_{k}")
    def key_code(n):
        nl = str(n).lower()
        for k, v in _KEY_NAMES.items():
            if v == nl:
                return k
        return K_UNKNOWN
    def get_focused(): return not _CLOSED
    def start_text_input(): pass
    def stop_text_input(): pass
    def set_text_input_rect(r): pass
    mod.get_pressed = get_pressed
    mod.get_mods = get_mods
    mod.set_repeat = set_repeat
    mod.get_repeat = get_repeat
    mod.name = name
    mod.key_code = key_code
    mod.get_focused = get_focused
    mod.start_text_input = start_text_input
    mod.stop_text_input = stop_text_input
    mod.set_text_input_rect = set_text_input_rect
    return mod


def _build_mouse_module():
    mod = _make_module("pygame.mouse")
    def get_pos():
        _check_stop_and_drain()
        return (_MOUSE_POS[0], _MOUSE_POS[1])
    def get_rel():
        _check_stop_and_drain()
        dx, dy = _MOUSE_REL[0], _MOUSE_REL[1]
        _MOUSE_REL[0], _MOUSE_REL[1] = 0, 0
        return (dx, dy)
    def get_pressed(num_buttons=3):
        _check_stop_and_drain()
        return tuple(_MOUSE_BUTTONS[:num_buttons])
    def set_pos(*pos):
        p = pos[0] if len(pos) == 1 else pos
        _MOUSE_POS[0], _MOUSE_POS[1] = int(p[0]), int(p[1])
    def set_visible(v):
        global _MOUSE_VISIBLE
        old = _MOUSE_VISIBLE
        _MOUSE_VISIBLE = bool(v)
        return old
    def get_visible(): return _MOUSE_VISIBLE
    def get_focused(): return not _CLOSED
    def get_cursor(): return None
    def set_cursor(*a, **kw): pass
    def set_system_cursor(constant): pass
    mod.get_pos = get_pos
    mod.get_rel = get_rel
    mod.get_pressed = get_pressed
    mod.set_pos = set_pos
    mod.set_visible = set_visible
    mod.get_visible = get_visible
    mod.get_focused = get_focused
    mod.get_cursor = get_cursor
    mod.set_cursor = set_cursor
    mod.set_system_cursor = set_system_cursor
    return mod


def _build_event_module():
    mod = _make_module("pygame.event")
    def get(eventtype=None, pump=True, exclude=None):
        if pump:
            # مُthroطِل 5ms مثل flip() — لا ضغط I/O على الهاتف مع نداءات event.get() المتكررة
            _check_stop_and_drain()
        if not _EVENT_QUEUE:
            return []
        if eventtype is None:
            out = [e for e in _EVENT_QUEUE if e.type not in _BLOCKED_EVENTS]
            _EVENT_QUEUE.clear()
            return out
        want = set(eventtype) if isinstance(eventtype, (list, tuple, set)) else {eventtype}
        out, keep = [], []
        for e in _EVENT_QUEUE:
            if e.type in want:
                out.append(e)
            else:
                keep.append(e)
        _EVENT_QUEUE[:] = keep
        return out
    def poll():
        evs = get()
        return evs[0] if evs else Event(0)
    def wait(timeout=0):
        deadline = time.monotonic() + (timeout / 1000.0 if timeout else 60.0)
        while time.monotonic() < deadline:
            evs = get()
            if evs:
                return evs[0]
            time.sleep(0.015)
        return Event(0)
    def pump(): _check_stop_and_drain(force=True)
    def post(ev): _EVENT_QUEUE.append(ev)
    def clear(eventtype=None): get(eventtype)
    def peek(eventtype=None):
        _check_stop_and_drain(force=True)
        if eventtype is None:
            return bool(_EVENT_QUEUE)
        want = set(eventtype) if isinstance(eventtype, (list, tuple, set)) else {eventtype}
        return any(e.type in want for e in _EVENT_QUEUE)
    def set_blocked(t):
        for x in (t if isinstance(t, (list, tuple, set)) else [t]):
            _BLOCKED_EVENTS.add(x)
    def set_allowed(t):
        for x in (t if isinstance(t, (list, tuple, set)) else [t]):
            _BLOCKED_EVENTS.discard(x)
    def get_blocked(t): return t in _BLOCKED_EVENTS
    _EVENT_NAMES = {
        QUIT: "Quit", ACTIVEEVENT: "ActiveEvent", KEYDOWN: "KeyDown", KEYUP: "KeyUp",
        MOUSEMOTION: "MouseMotion", MOUSEBUTTONDOWN: "MouseButtonDown",
        MOUSEBUTTONUP: "MouseButtonUp", MOUSEWHEEL: "MouseWheel",
        VIDEORESIZE: "VideoResize", VIDEOEXPOSE: "VideoExpose", USEREVENT: "UserEvent",
    }
    def event_name(t): return _EVENT_NAMES.get(t, f"UserEvent_{t}")
    def custom_type():
        global _NEXT_USER_EVENT
        v = _NEXT_USER_EVENT
        _NEXT_USER_EVENT += 1
        return v
    def get_grab(): return _EVENT_GRAB
    def set_grab(v):
        global _EVENT_GRAB
        _EVENT_GRAB = bool(v)
    def get_standard_events(): return list(_EVENT_NAMES.keys())

    mod.Event = Event
    mod.get = get
    mod.poll = poll
    mod.wait = wait
    mod.pump = pump
    mod.post = post
    mod.clear = clear
    mod.peek = peek
    mod.set_blocked = set_blocked
    mod.set_allowed = set_allowed
    mod.get_blocked = get_blocked
    mod.event_name = event_name
    mod.custom_type = custom_type
    mod.get_grab = get_grab
    mod.set_grab = set_grab
    mod.get_standard_events = get_standard_events
    return mod


def _build_time_module():
    mod = _make_module("pygame.time")

    class Clock:
        def __init__(self):
            self._last = time.monotonic()
            self._target_t = None
            self._dt_ms = 16
            self._samples = []

        def tick(self, framerate=0):
            now = time.monotonic()
            if framerate and framerate > 0:
                target = 1.0 / float(framerate)
                if self._target_t is None or (now - self._target_t) > max(0.05, target * 2.0):
                    self._target_t = now + target
                else:
                    self._target_t += target
                remain = self._target_t - now
                if remain > 0:
                    while True:
                        rem = self._target_t - time.monotonic()
                        if rem <= 0:
                            break
                        if rem >= 0.025 and _EVENTS_FILE and os.path.exists(_EVENTS_FILE + ".stop"):
                            break
                        time.sleep(min(0.02, rem))
                now = time.monotonic()
            dt = max(0.0001, now - self._last)
            self._last = now
            self._dt_ms = int(round(dt * 1000))
            self._samples.append(dt)
            if len(self._samples) > 15:
                self._samples.pop(0)
            return self._dt_ms

        tick_busy_loop = tick
        def get_time(self): return self._dt_ms
        def get_rawtime(self): return self._dt_ms
        def get_fps(self):
            if not self._samples:
                return 0.0
            avg = sum(self._samples) / len(self._samples)
            return 1.0 / avg if avg > 0 else 0.0

    def get_ticks(): return int((time.monotonic() - _START_TIME) * 1000)
    def delay(ms):
        end = time.monotonic() + max(0, ms) / 1000.0
        while time.monotonic() < end:
            if _EVENTS_FILE and os.path.exists(_EVENTS_FILE + ".stop"):
                break
            time.sleep(min(0.015, max(0.0, end - time.monotonic())))
        return int(ms)
    wait = delay
    def set_timer(event, millis, loops=0):
        etype = event.type if isinstance(event, Event) else int(event)
        if millis <= 0:
            _TIMERS.pop(etype, None)
        else:
            _TIMERS[etype] = [millis / 1000.0, time.monotonic() + millis / 1000.0]

    mod.Clock = Clock
    mod.get_ticks = get_ticks
    mod.delay = delay
    mod.wait = wait
    mod.set_timer = set_timer
    return mod


def _build_font_module():
    mod = _make_module("pygame.font")

    class Font:
        def __init__(self, name=None, size=24, bold=False, italic=False):
            self._name = name or "sans-serif"
            self._size = max(8, int(size or 24))
            self._bold = bool(bold)
            self._italic = bool(italic)
        def get_height(self): return int(self._size * 1.2)
        def get_linesize(self): return int(self._size * 1.25)
        def get_ascent(self): return int(self._size * 0.9)
        def get_descent(self): return -int(self._size * 0.25)
        def size(self, text):
            s = str(text)
            units = 0.0
            for ch in s:
                if ch in " ilIjt.,:;!'|":
                    units += 0.28
                elif ch in "mwMW":
                    units += 0.80
                elif ch.isupper():
                    units += 0.62
                elif ch.isdigit():
                    units += 0.54
                else:
                    units += 0.48
            return (int(round(units * self._size)), self.get_height())
        def set_bold(self, v): self._bold = bool(v)
        def get_bold(self): return self._bold
        def set_italic(self, v): self._italic = bool(v)
        def get_italic(self): return self._italic
        def set_underline(self, v): self._underline = bool(v)
        def get_underline(self): return getattr(self, "_underline", False)
        def set_strikethrough(self, v): self._strike = bool(v)
        def get_strikethrough(self): return getattr(self, "_strike", False)
        def metrics(self, text):
            return [(0, int(self._size * 0.55), self.get_descent(), self.get_ascent(), int(self._size * 0.56)) for _ in str(text)]
        def render(self, text, antialias, color, background=None):
            t = str(text)
            w, h = self.size(t)
            surf = Surface((max(1, w), max(1, h)), SRCALPHA)
            surf._text_spec = {
                "text": t,
                "color": _color_str(color),
                "size": self._size,
                "bg": _color_str(background) if background is not None else None,
                "bold": self._bold,
            }
            return surf

    def init():
        global _FONT_INIT
        _FONT_INIT = True
    def quit():
        global _FONT_INIT
        _FONT_INIT = False
    def get_init(): return _FONT_INIT
    def SysFont(name, size, bold=False, italic=False):
        return Font(name, size, bold, italic)
    def match_font(name, bold=False, italic=False): return str(name or "sans-serif")
    def get_fonts(): return ["sans-serif", "monospace", "serif", "arial"]
    def get_default_font(): return "sans-serif"

    mod.Font = Font
    mod.SysFont = SysFont
    mod.init = init
    mod.quit = quit
    mod.get_init = get_init
    mod.match_font = match_font
    mod.get_fonts = get_fonts
    mod.get_default_font = get_default_font
    return mod


def _build_image_module():
    mod = _make_module("pygame.image")
    def load(fileobj, namehint=""):
        s = Surface((64, 64), SRCALPHA)
        try:
            path = fileobj if isinstance(fileobj, str) else getattr(fileobj, "name", "")
            if path and os.path.isfile(path) and os.path.getsize(path) <= 256 * 1024:
                if path in _IMG_CACHE:
                    s._img_uri = _IMG_CACHE[path]
                else:
                    mime = mimetypes.guess_type(path)[0] or "image/png"
                    with open(path, "rb") as f:
                        b64 = base64.b64encode(f.read()).decode("ascii")
                    uri = f"data:{mime};base64,{b64}"
                    _IMG_CACHE[path] = uri
                    s._img_uri = uri
        except Exception:
            pass
        return s
    def save(surface, filename): pass
    def get_extended(): return True
    def frombuffer(buffer, size, format): return Surface(size, SRCALPHA)
    def tobytes(surface, format, flipped=False): return b""
    mod.load = load
    mod.load_basic = load
    mod.load_extended = load
    mod.save = save
    mod.save_extended = save
    mod.get_extended = get_extended
    mod.frombuffer = frombuffer
    mod.fromstring = frombuffer
    mod.frombytes = frombuffer
    mod.tobytes = tobytes
    mod.tostring = tobytes
    return mod


def _build_transform_module():
    mod = _make_module("pygame.transform")
    def scale(surf, size):
        ns = surf.copy()
        ns._w, ns._h = max(1, int(size[0])), max(1, int(size[1]))
        return ns
    def scale_by(surf, factor):
        fx, fy = (factor, factor) if isinstance(factor, (int, float)) else factor
        return scale(surf, (max(1, int(surf._w * fx)), max(1, int(surf._h * fy))))
    def flip(surf, flip_x, flip_y): return surf.copy()
    def rotate(surf, angle): return surf.copy()
    def rotozoom(surf, angle, sc):
        return scale(surf, (max(1, int(surf._w * sc)), max(1, int(surf._h * sc))))
    def grayscale(surf, dest_surface=None): return surf.copy()
    def average_color(surf, rect=None): return Color(128, 128, 128, 255)
    mod.scale = scale
    mod.smoothscale = scale
    mod.scale_by = scale_by
    mod.smoothscale_by = scale_by
    mod.flip = flip
    mod.rotate = rotate
    mod.rotozoom = rotozoom
    mod.grayscale = grayscale
    mod.laplacian = lambda s: s.copy()
    mod.average_color = average_color
    mod.threshold = lambda *a, **kw: 0
    return mod


def _build_sprite_module():
    mod = _make_module("pygame.sprite")
    class Sprite:
        def __init__(self, *groups):
            self._groups = set()
            if groups:
                self.add(*groups)
        def add(self, *groups):
            for g in groups:
                if hasattr(g, "add_internal"):
                    g.add_internal(self)
                    self._groups.add(g)
        def kill(self):
            for g in list(self._groups):
                g.remove_internal(self)
            self._groups.clear()
        def alive(self): return bool(self._groups)
        def update(self, *args, **kwargs): pass

    class Group:
        def __init__(self, *sprites):
            self._sprites = []
            self.add(*sprites)
        def add_internal(self, s):
            if s not in self._sprites:
                self._sprites.append(s)
        def remove_internal(self, s):
            if s in self._sprites:
                self._sprites.remove(s)
        def add(self, *sprites):
            for s in sprites:
                if isinstance(s, Group):
                    for sp in s._sprites:
                        self.add_internal(sp)
                else:
                    self.add_internal(s)
                    if hasattr(s, "_groups"):
                        s._groups.add(self)
        def remove(self, *sprites):
            for s in sprites:
                self.remove_internal(s)
        def empty(self): self._sprites.clear()
        def sprites(self): return list(self._sprites)
        def update(self, *args, **kwargs):
            for s in list(self._sprites):
                s.update(*args, **kwargs)
        def draw(self, surface):
            for s in self._sprites:
                if hasattr(s, "image") and hasattr(s, "rect"):
                    surface.blit(s.image, s.rect)
        def __iter__(self): return iter(self._sprites)
        def __len__(self): return len(self._sprites)
        def __bool__(self): return bool(self._sprites)

    def collide_rect(left, right): return Rect(left.rect).colliderect(right.rect)
    def collide_circle(left, right):
        a, b = Rect(left.rect), Rect(right.rect)
        dx, dy = a.centerx - b.centerx, a.centery - b.centery
        ra = getattr(left, "radius", min(a.w, a.h) / 2)
        rb = getattr(right, "radius", min(b.w, b.h) / 2)
        return dx * dx + dy * dy <= (ra + rb) ** 2
    def spritecollide(sprite, group, dokill, collided=None):
        fn = collided or collide_rect
        hits = [s for s in list(group._sprites) if fn(sprite, s)]
        if dokill:
            for s in hits:
                s.kill()
        return hits
    def spritecollideany(sprite, group, collided=None):
        hits = spritecollide(sprite, group, False, collided)
        return hits[0] if hits else None
    def groupcollide(ga, gb, dokilla, dokillb, collided=None):
        res = {}
        for sa in list(ga._sprites):
            hits = spritecollide(sa, gb, dokillb, collided)
            if hits:
                res[sa] = hits
                if dokilla:
                    sa.kill()
        return res

    mod.Sprite = Sprite
    mod.Group = Group
    mod.RenderPlain = Group
    mod.RenderUpdates = Group
    mod.OrderedUpdates = Group
    mod.LayeredUpdates = Group
    mod.GroupSingle = Group
    mod.collide_rect = collide_rect
    mod.collide_circle = collide_circle
    mod.spritecollide = spritecollide
    mod.spritecollideany = spritecollideany
    mod.groupcollide = groupcollide
    return mod


def _build_mixer_module():
    mod = _make_module("pygame.mixer")
    class _Sound:
        def __init__(self, *a, **kw): pass
        def play(self, *a, **kw): return None
        def stop(self): pass
        def set_volume(self, v): pass
        def get_volume(self): return 0.0
    class _Music:
        def load(self, *a, **kw): pass
        def play(self, *a, **kw): pass
        def stop(self): pass
        def pause(self): pass
        def unpause(self): pass
        def set_volume(self, v): pass
        def get_busy(self): return False
    class _Channel:
        def __init__(self, id=0): self._id = id
        def play(self, sound, loops=0, maxtime=0, fade_ms=0): pass
        def stop(self): pass
        def pause(self): pass
        def unpause(self): pass
        def fadeout(self, time): pass
        def set_volume(self, v, r=None): pass
        def get_volume(self): return 0.0
        def get_busy(self): return False
    mod.init = lambda *a, **kw: None
    mod.pre_init = lambda *a, **kw: None
    mod.quit = lambda: None
    mod.get_init = lambda: True
    mod.stop = lambda: None
    mod.pause = lambda: None
    mod.unpause = lambda: None
    mod.fadeout = lambda time: None
    mod.get_busy = lambda: False
    mod.set_num_channels = lambda count: None
    mod.get_num_channels = lambda: 8
    mod.find_channel = lambda force=False: _Channel(0)
    mod.Channel = _Channel
    mod.Sound = _Sound
    mod.music = _Music()
    return mod


def _build_math_module():
    mod = _make_module("pygame.math")
    mod.Vector2 = Vector2
    mod.clamp = lambda v, mn, mx: max(mn, min(mx, v))
    return mod


# ────────────────────────── التثبيت في sys.modules ──────────────────────────
def install():
    """يسجّل حزمة pygame الكاملة داخل sys.modules لتعمل فورًا على كل جهاز."""
    pg = _make_module("pygame")
    pg.__version__ = "2.6.0-pymo"
    pg.ver = "2.6.0"
    pg.Rect = Rect
    pg.Surface = Surface
    pg.Color = Color
    pg.Vector2 = Vector2

    def _init():
        global _INITIALIZED, _FONT_INIT
        _INITIALIZED = True
        _FONT_INIT = True
        return (6, 0)

    def _quit():
        global _INITIALIZED
        _INITIALIZED = False

    def _get_init(): return _INITIALIZED
    def _get_error(): return ""

    pg.init = _init
    pg.quit = _quit
    pg.get_init = _get_init
    pg.get_error = _get_error
    pg.error = RuntimeError

    # نسخ الثوابت
    locals_mod = _make_module("pygame.locals")
    constants_mod = _make_module("pygame.constants")
    for k, v in list(globals().items()):
        if k.startswith(("K_", "KMOD_")) or k in (
            "QUIT", "ACTIVEEVENT", "KEYDOWN", "KEYUP", "MOUSEMOTION",
            "MOUSEBUTTONDOWN", "MOUSEBUTTONUP", "MOUSEWHEEL",
            "VIDEORESIZE", "VIDEOEXPOSE", "USEREVENT",
            "FULLSCREEN", "DOUBLEBUF", "HWSURFACE", "OPENGL",
            "RESIZABLE", "NOFRAME", "SCALED", "SRCALPHA", "RLEACCEL",
        ):
            setattr(pg, k, v)
            setattr(locals_mod, k, v)
            setattr(constants_mod, k, v)

    version_mod = _make_module("pygame.version")
    version_mod.ver = "2.6.0"
    version_mod.vernum = (2, 6, 0)
    version_mod.rev = "pymo"

    cursors_mod = _make_module("pygame.cursors")
    cursors_mod.arrow = ()
    cursors_mod.diamond = ()
    cursors_mod.broken_x = ()
    cursors_mod.tri_left = ()
    cursors_mod.tri_right = ()
    cursors_mod.compile = lambda strings, black="X", white=".", xor="o": ((), ())

    mask_mod = _make_module("pygame.mask")
    class Mask:
        def __init__(self, size=(1, 1), fill=False): self._size = tuple(size)
        def get_size(self): return self._size
        def overlap(self, other, offset): return None
        def overlap_area(self, other, offset): return 0
        def count(self): return 0
        def copy(self): return Mask(self._size)
    mask_mod.Mask = Mask
    mask_mod.from_surface = lambda surface, threshold=127: Mask(surface.get_size())

    joystick_mod = _make_module("pygame.joystick")
    class Joystick:
        def __init__(self, id=0): self._id = id
        def init(self): pass
        def get_name(self): return "PyMo Virtual Pad"
        def get_numaxes(self): return 2
        def get_numbuttons(self): return 4
        def get_axis(self, idx): return 0.0
        def get_button(self, idx): return 0
    joystick_mod.init = lambda: None
    joystick_mod.quit = lambda: None
    joystick_mod.get_init = lambda: True
    joystick_mod.get_count = lambda: 0
    joystick_mod.Joystick = Joystick

    gfxdraw_mod = _make_module("pygame.gfxdraw")
    draw_ref = _build_draw_module()
    gfxdraw_mod.filled_circle = lambda s, x, y, r, c: draw_ref.circle(s, c, (x, y), r, 0)
    gfxdraw_mod.aacircle = lambda s, x, y, r, c: draw_ref.circle(s, c, (x, y), r, 1)
    gfxdraw_mod.line = lambda s, x1, y1, x2, y2, c: draw_ref.line(s, c, (x1, y1), (x2, y2), 1)
    gfxdraw_mod.box = lambda s, rect, c: draw_ref.rect(s, c, rect, 0)
    gfxdraw_mod.rectangle = lambda s, rect, c: draw_ref.rect(s, c, rect, 1)
    gfxdraw_mod.filled_polygon = lambda s, pts, c: draw_ref.polygon(s, c, pts, 0)

    scrap_mod = _make_module("pygame.scrap")
    scrap_mod.init = lambda: None
    scrap_mod.get = lambda t: None
    scrap_mod.put = lambda t, d: None

    submodules = {
        "display": _build_display_module(),
        "draw": draw_ref,
        "key": _build_key_module(),
        "mouse": _build_mouse_module(),
        "event": _build_event_module(),
        "time": _build_time_module(),
        "font": _build_font_module(),
        "image": _build_image_module(),
        "transform": _build_transform_module(),
        "sprite": _build_sprite_module(),
        "mixer": _build_mixer_module(),
        "math": _build_math_module(),
        "version": version_mod,
        "cursors": cursors_mod,
        "mask": mask_mod,
        "joystick": joystick_mod,
        "gfxdraw": gfxdraw_mod,
        "scrap": scrap_mod,
        "locals": locals_mod,
        "constants": constants_mod,
    }
    sys.modules["pygame"] = pg
    for sub_name, sub_mod in submodules.items():
        setattr(pg, sub_name, sub_mod)
        sys.modules[f"pygame.{sub_name}"] = sub_mod
    return pg
