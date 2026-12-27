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
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import sys
import threading
import time
import types

MAGIC = "@@PYRA-UI@@"

# ────────────────────────── بث الحالة ──────────────────────────
_STATE_LOCK = threading.RLock()
_EMIT_LOCK = threading.Lock()
_refs = {}
_VALUE_ONLY_REFS = set()
_next = [0]

# أثناء بناء الواجهة قد تستدعي customtkinter مئات دوال الرسم. لا نُرسل
# لقطة كاملة بعد كل استدعاء: نعلّم فقط أن هناك تغيرًا، ثم نُصدر لقطة واحدة
# عند mainloop/update/نهاية الحدث. هذا يهمّ خصوصًا على متصفح الهاتف.
_WIDGET_BATCH_DEPTH = 0
_WIDGET_FLUSH_DIRTY = False

# جدولة after() الحقيقية (بدل التنفيذ الفوري الذي يسبب RecursionError)
_AFTER_JOBS = []
_CANCELLED_AFTER = set()
_AFTER_NEXT = [1]

# سجل التحذيرات والمحاكاة الشاملة (عدم الانهيار أبدًا مع AttributeError)
_WARNED_MISSING = set()
_WARN_LOG = []
_CLIPBOARD = [""]
_EVENTS_VIRTUAL = {}
_CLASS_BINDS = {}
_ALL_BINDS = {}


def _is_strict():
    return str(os.environ.get("PYRA_TK_STRICT", "")).strip().lower() in ("1", "true", "yes", "on")


def get_compat_warnings():
    """يعيد قائمة تحذيرات التوافق المسجلة خلال التشغيل الحالي."""
    with _STATE_LOCK:
        return list(_WARN_LOG)


def _warn_once(cls_name, attr, detail=None):
    key = f"{cls_name}.{attr}"
    with _STATE_LOCK:
        if key in _WARNED_MISSING:
            return
        _WARNED_MISSING.add(key)
        msg = detail or f"[PyMo Tk] ملاحظة: {key} غير مدعوم بالكامل بعد، تم التجاوز بأمان."
        _WARN_LOG.append({"key": key, "message": msg})
    try:
        print(msg, file=sys.stderr, flush=True)
    except Exception:
        pass


# ───────────── tkinter كحزمة حقيقية: وحدات فرعية قابلة للاستيراد ─────────────
# مكتبات مثل customtkinter تستورد `tkinter.constants` و`tkinter.font` وغيرها؛
# لذا نجعل tkinter حزمة (بـ__path__) ونسجّل الوحدات الفرعية الشائعة، ونوفّر
# حاملًا تسامحيًا لأي وحدة فرعية أخرى (tkinter.dnd, tkinter.commondialog ...).
class _TkSubmoduleLoader:
    def create_module(self, spec):
        m = types.ModuleType(spec.name)
        m.__path__ = []
        def _getattr(attr, _n=spec.name):
            if attr.startswith("__") and attr.endswith("__"):
                raise AttributeError(attr)
            return _NoopProxy(_n, attr)
        m.__getattr__ = _getattr
        return m

    def exec_module(self, module):
        pass


class _TkSubmoduleFinder:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("tkinter.") or fullname.startswith("Tkinter."):
            return importlib.machinery.ModuleSpec(fullname, _TkSubmoduleLoader(), is_package=True)
        return None


# ثوابت tk القياسية الناقصة عن exports (لـ from tkinter.constants import *)
_TK_EXTRA_CONSTS = {
    "ANCHOR": "anchor", "BASELINE": "baseline", "BELOW": "below", "BEST": "best",
    "BLACK": "black", "BUTT": "butt", "CASCADE": "cascade", "CHECKBUTTON": "checkbutton",
    "COMMAND": "command", "FIRST": "first", "INSIDE": "inside", "LAST": "last",
    "MITER": "miter", "MOVING": "moving", "NUMERIC": "numeric", "OFF": "0", "ON": "1",
    "OUTSIDE": "outside", "PAGES": "pages", "PIXELS": "pixels", "PROJECTING": "projecting",
    "ROUND": "round", "SEL": "sel", "SEL_FIRST": "sel.first", "SEL_LAST": "sel.last",
    "SEPARATOR": "separator", "UNDERLINE": "underline", "UNITS": "units",
    "WHITE": "white", "EWM": "ewm", "MENU": "menu", "MESSAGE": "message",
    "TEXT": "text", "VARIABLE": "variable", "VISUAL": "visual", "WINDOW": "window",
    "WRITABLE": "writable", "TCL_GLOBAL_ONLY": 1, "TCL_LIST_ELEMENT": 2,
}


class _NoopProxy:
    """كائن بديل مرن يُعيد دالة صامتة + تحذير مرة واحدة بدل AttributeError."""
    def __init__(self, cls_name, attr):
        self._cls = cls_name
        self._attr = attr
        _warn_once(cls_name, attr)

    def __call__(self, *args, **kwargs):
        return _NoopProxy(self._cls, self._attr)
    def __eq__(self, other): return self is other
    def __ne__(self, other): return self is not other
    def __lt__(self, other):
        try: return float(self) < other
        except Exception: return NotImplemented
    def __le__(self, other):
        try: return float(self) <= other
        except Exception: return NotImplemented
    def __gt__(self, other):
        try: return float(self) > other
        except Exception: return NotImplemented
    def __ge__(self, other):
        try: return float(self) >= other
        except Exception: return NotImplemented

    def __getattr__(self, sub):
        if sub.startswith("__") and sub.endswith("__"):
            raise AttributeError(sub)
        return _NoopProxy(f"{self._cls}.{self._attr}", sub)

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __getitem__(self, key):
        return ""

    def __int__(self):
        return 0

    def __float__(self):
        return 0.0

    def __bool__(self):
        return False

    def __str__(self):
        return ""

    def __repr__(self):
        return f"<PyMoNoop {self._cls}.{self._attr}>"


# ───────────────────── حركة turtle الحقيقية ─────────────────────
# tracer(0) يوقف التحديث التلقائي؛ tracer(n) يحدّث كل n خطوة.
# speed(0..10) يضبط سرعة الحركة بالبكسل/ثانية بسلاسة ثابتة طوال الرسم (بدون قفز مفاجئ).
_SCREEN_TRACER = [1]
_SCREEN_DELAY_MS = [None]
_ANIM_BUDGET = [180.0]
_DRAW_COUNT = [0]
_LAST_FLUSH = [0.0]
# سرعة الحركة بالبكسل في الثانية لكل درجة speed
# (0 = fastest: سريع جداً وتدريجي للرؤية مثل سطح المكتب؛ وللرسم الفوري استخدم tracer(0) أو delay(0))
_SPEED_PX_PER_SEC = {
    0: 4200.0,
    1: 220.0,
    2: 320.0,
    3: 460.0,
    4: 620.0,
    5: 800.0,
    6: 1050.0,
    7: 1350.0,
    8: 1750.0,
    9: 2300.0,
    10: 3000.0,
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
    ev = os.environ.get("PYRA_UI_EVENTS", "")
    if ev and os.path.exists(ev + ".stop"):
        raise SystemExit


def _anim_tick(speed=5, force=False, sleep_s=0.0):
    """مزامنة وتيرة الرسم وبث الحالة بمعدل 60 إطارًا/ثانية بسلاسة."""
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
    interval = 0.011 if _ANIM_BUDGET[0] > 0 else 0.12
    if total_paths > 4000:
        interval = max(interval, 0.032)
    if ((force and n == 1) or _DRAW_COUNT[0] % n == 0) and (now - _LAST_FLUSH[0] >= interval or (force and n == 1)):
        _flush_turtle()
        _LAST_FLUSH[0] = now


def _emit(obj):
    with _EMIT_LOCK:
        try:
            print(MAGIC + json.dumps(obj, ensure_ascii=False, separators=(",", ":")), flush=True)
        except Exception:
            pass


def _new_id():
    with _STATE_LOCK:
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
    with _STATE_LOCK:
        cid = "ref%d" % _new_id()
        _refs[cid] = fn
        return cid


class _TkTclStub:
    """مقبض tk الداخلي لمن يطلب root.tk.call(...) أو root.tk.eval(...)"""
    def call(self, *args):
        return ""
    def eval(self, *args):
        return ""
    def evalfile(self, *args):
        return ""
    def createcommand(self, name, fn):
        if callable(fn):
            _cmd(fn)
    def __getattr__(self, attr):
        if attr.startswith("__") and attr.endswith("__"):
            raise AttributeError(attr)
        return _NoopProxy("tk", attr)


class _EventObj:
    def __init__(self, widget=None, **kw):
        self.widget = widget
        self.x = kw.get("x", 0)
        self.y = kw.get("y", 0)
        self.x_root = kw.get("x_root", self.x)
        self.y_root = kw.get("y_root", self.y)
        self.keysym = kw.get("keysym", "")
        self.char = kw.get("char", "")
        self.keycode = kw.get("keycode", 0)
        self.num = kw.get("num", 1)
        self.delta = kw.get("delta", 0)
        self.width = kw.get("width", 0)
        self.height = kw.get("height", 0)
        self.state = kw.get("state", 0)
        self.type = kw.get("type", "")


# ────────────────────────── أدوات Tk ──────────────────────────
_DEFAULT_ROOT = [None]
_OPTIONS_DB = {}
_WIDGET_BY_ID = {}


def _find_root(w):
    seen = 0
    while w is not None and seen < 50:
        if isinstance(w, Tk):
            return w
        w = getattr(w, "master", None)
        seen += 1
    return _DEFAULT_ROOT[0]


def _lookup_option_db(widget_cls, opt_names):
    """يبحث في _OPTIONS_DB بأولوية مطابقة الصنف (*Button.font) ثم العام (*Font)."""
    if not _OPTIONS_DB:
        return None
    cls_names = [widget_cls]
    if widget_cls.startswith("Ttk"):
        cls_names.append("T" + widget_cls[3:])
        cls_names.append(widget_cls[3:])
    for cn in cls_names:
        for opt in opt_names:
            for pat in (f"*{cn}.{opt}", f"*{cn}.{opt.capitalize()}", f"*{cn}.{opt.lower()}"):
                if pat in _OPTIONS_DB:
                    return _OPTIONS_DB[pat]
    for opt in opt_names:
        for pat in (f"*{opt}", f"*{opt.capitalize()}", f"*{opt.lower()}"):
            if pat in _OPTIONS_DB:
                return _OPTIONS_DB[pat]
    return None


def _resolve_ttk_style(style_name):
    """يحل وراثة أنماط ttk: Custom.TButton -> TButton -> '.'"""
    merged = {}
    chain = ["."]
    s = str(style_name or "").strip()
    if s and s != ".":
        parts = s.split(".")
        for i in range(len(parts) - 1, -1, -1):
            base = ".".join(parts[i:])
            if base and base not in chain:
                chain.append(base)
    for key in chain:
        st = _TTK_STYLES.get(key)
        if isinstance(st, dict):
            for k, v in st.items():
                if k != "_map":
                    merged[k] = v
    return merged


def _report_callback_exc(context="callback"):
    """يطبع تتبع الاستثناء في لوحة Output بدل ابتلاعه بصمت."""
    import traceback as _tb
    try:
        sys.stderr.write(f"[PyMo Tk] خطأ داخل {context}:\n{_tb.format_exc()}")
        sys.stderr.flush()
    except Exception:
        pass


def _tk_index_to_offset(text_str, idx):
    s = str(text_str)
    if isinstance(idx, int):
        return max(0, min(len(s), idx)) if idx >= 0 else 0
    raw = str(idx).strip().lower()
    if raw in ("end", "e"):
        return len(s)
    if raw in ("insert", "anchor"):
        return len(s)
    if "." in raw:
        # صيغة Text: "line.col" مثل "1.0" أو "end-1c"
        try:
            if raw.startswith("end"):
                delta = 0
                m = re.match(r"end\s*([+-]\d+)c", raw)
                if m:
                    delta = int(m.group(1))
                return max(0, min(len(s), len(s) + delta))
            ln_s, col_s = raw.split(".", 1)
            ln = max(1, int(ln_s))
            lines = s.splitlines(keepends=True)
            pos = sum(len(lines[i]) for i in range(min(ln - 1, len(lines))))
            if col_s == "end":
                if ln - 1 < len(lines):
                    return pos + len(lines[ln - 1].rstrip("\r\n"))
                return len(s)
            col = max(0, int(re.match(r"(\d+)", col_s).group(1))) if re.match(r"\d+", col_s) else 0
            return max(0, min(len(s), pos + col))
        except Exception:
            return len(s)
    try:
        return max(0, min(len(s), int(raw)))
    except Exception:
        return len(s)


def _offset_to_tk_index(text_str, offset):
    s = str(text_str)
    off = max(0, min(len(s), int(offset)))
    before = s[:off]
    line = before.count("\n") + 1
    last_nl = before.rfind("\n")
    col = off if last_nl == -1 else (off - last_nl - 1)
    return f"{line}.{col}"


class ChildrenMap(dict):
    """قاموس أبناء كما في tkinter الحقيقي (tkcalendar تستدعي .values())،
    مع دعم قوائم المُسلسِل الداخلي (append/remove/الiterate على الأدوات)."""
    def __iter__(self):
        return iter(self.values())
    def append(self, w):
        self[f"!{type(w).__name__.lower()}{getattr(w, '_id', id(w))}"] = w
    def remove(self, w):
        for k, v in list(self.items()):
            if v is w:
                del self[k]
                return


class _Misc:
    def __init__(self, master=None, **kw):
        self._id = _new_id()
        self.master = master if master is not None else _DEFAULT_ROOT[0]
        self.children = ChildrenMap()
        self._own_children = []
        self._opts = dict(kw)
        self._values = {}
        self._pack = {}
        self._grid = {}
        self._place = {}
        self._col_cfg = {}
        self._row_cfg = {}
        self._bindings = {}
        self._destroyed = False
        self._in_root = None
        self.tk = _TkTclStub()
        _WIDGET_BY_ID[self._id] = self
        if self.master is not None and hasattr(self.master, "_own_children"):
            if self not in self.master._own_children:
                self.master._own_children.append(self)
            if hasattr(self.master, "children"):
                self.master.children[f"!{type(self).__name__.lower()}{self._id}"] = self
        root = _find_root(self.master)
        if root is not None and root is not self:
            root.children.append(self)  # المُسلسِل يمشي على كل أبناء الجذر
            self._in_root = root
        self._is_root = False
        self._bind_vars_from_kw(kw)

    def _bind_vars_from_kw(self, kw):
        for k in ("textvariable", "variable", "listvariable"):
            v = kw.get(k)
            if hasattr(v, "_attach"):
                v._attach(self, k)

    def __getattr__(self, attr):
        if attr.startswith("_"):
            raise AttributeError(attr)
        if _is_strict():
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{attr}'")
        return _NoopProxy(type(self).__name__, attr)

    def config(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
        elif isinstance(cnf, str) and not kw:
            return (cnf, "", "", "", self.cget(cnf))
        if not kw and cnf is None:
            return {k: (k, "", "", "", v) for k, v in self._opts.items()}
        self._opts.update(kw)
        self._bind_vars_from_kw(kw)
        if "textvariable" in kw:
            tv = kw.get("textvariable")
            if hasattr(tv, "get"):
                self._opts["text"] = str(tv.get())
        _flush_widgets()
        return None
    configure = config

    def keys(self):
        return sorted(set(self._opts.keys()) | {
            "bg", "background", "fg", "foreground", "font", "text", "width",
            "height", "padx", "pady", "state", "relief", "bd", "borderwidth",
            "cursor", "anchor", "justify", "textvariable", "command",
        })

    def cget(self, k):
        if k == "bg" and "bg" not in self._opts and "background" in self._opts:
            return self._opts["background"]
        if k == "fg" and "fg" not in self._opts and "foreground" in self._opts:
            return self._opts["foreground"]
        return self._opts.get(k, "")

    def __setitem__(self, k, v):
        self.config(**{k: v})

    def __getitem__(self, k):
        return self.cget(k)

    def bind(self, seq=None, func=None, add=None, **kw):
        if seq is None:
            return list(self._bindings.keys())
        if func is None:
            return self._bindings.get(str(seq), "")
        fn = func
        wrapped = (lambda *a: fn(_EventObj(self))) if callable(fn) else None
        if wrapped is not None:
            s = str(seq)
            self._bindings[s] = _cmd(wrapped)
            if "Button" in s:
                self._opts["_click"] = self._bindings[s]
            elif "Key" in s:
                self._opts["_key"] = self._bindings[s]
            elif "ComboboxSelected" in s or "ListboxSelect" in s:
                self._opts["_on_select"] = self._bindings[s]
            elif "Return" in s:
                self._opts["_on_return"] = self._bindings[s]
            _flush_widgets()
            return self._bindings[s]
        return ""

    def unbind(self, seq, funcid=None):
        self._bindings.pop(str(seq), None)

    def bind_all(self, seq=None, func=None, add=None):
        if seq and callable(func):
            _ALL_BINDS[str(seq)] = func
        return ""

    def unbind_all(self, seq):
        _ALL_BINDS.pop(str(seq), None)

    def bind_class(self, className, seq=None, func=None, add=None):
        if seq and callable(func):
            _CLASS_BINDS[(str(className), str(seq))] = func
        return ""

    def unbind_class(self, className, seq):
        _CLASS_BINDS.pop((str(className), str(seq)), None)

    def bindtags(self, tagList=None):
        return (str(self._id), self.winfo_class(), ".", "all")

    def event_add(self, virtual, *sequences):
        _EVENTS_VIRTUAL.setdefault(virtual, []).extend(sequences)

    def event_delete(self, virtual, *sequences):
        _EVENTS_VIRTUAL.pop(virtual, None)

    def event_generate(self, seq, **kw):
        bid = self._bindings.get(str(seq))
        if bid and bid in _refs:
            try:
                _refs[bid]()
            except Exception:
                pass

    def event_info(self, virtual=None):
        return list(_EVENTS_VIRTUAL.keys()) if virtual is None else tuple(_EVENTS_VIRTUAL.get(virtual, ()))

    # —— مديرو التخطيط: pack / grid / place ——
    def pack(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        self._grid = {}
        self._place = {}
        self._pack = dict(kw)
        _flush_widgets()
    pack_configure = pack

    def grid(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        self._pack = {}
        self._place = {}
        self._grid = dict(kw)
        _flush_widgets()
    grid_configure = grid

    def place(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        self._pack = {}
        self._grid = {}
        self._place = dict(kw)
        _flush_widgets()
    place_configure = place

    def pack_forget(self): self._pack = {"_hidden": True}; _flush_widgets()
    def grid_forget(self): self._grid = {"_hidden": True}; _flush_widgets()
    def grid_remove(self): self._grid = {"_hidden": True}; _flush_widgets()
    def place_forget(self): self._place = {"_hidden": True}; _flush_widgets()
    def pack_info(self): return dict(self._pack)
    def grid_info(self): return dict(self._grid)
    def place_info(self): return dict(self._place)
    def pack_propagate(self, flag=None): return True
    def grid_propagate(self, flag=None): return True

    def columnconfigure(self, index, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        if not kw and cnf is None:
            return dict(self._col_cfg.get(str(index), {"weight": 0, "minsize": 0}))
        if isinstance(cnf, str) and not kw:
            return self._col_cfg.get(str(index), {}).get(cnf, 0)
        indices = index if isinstance(index, (list, tuple)) else [index]
        for idx in indices:
            cur = self._col_cfg.setdefault(str(idx), {})
            cur.update(kw)
        _flush_widgets()
        return None
    grid_columnconfigure = columnconfigure

    def rowconfigure(self, index, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        if not kw and cnf is None:
            return dict(self._row_cfg.get(str(index), {"weight": 0, "minsize": 0}))
        if isinstance(cnf, str) and not kw:
            return self._row_cfg.get(str(index), {}).get(cnf, 0)
        indices = index if isinstance(index, (list, tuple)) else [index]
        for idx in indices:
            cur = self._row_cfg.setdefault(str(idx), {})
            cur.update(kw)
        _flush_widgets()
        return None
    grid_rowconfigure = rowconfigure

    def grid_slaves(self, row=None, column=None):
        out = []
        for c in list(self._own_children):
            g = getattr(c, "_grid", {})
            if g and not g.get("_hidden"):
                if row is not None and int(g.get("row", 0)) != int(row): continue
                if column is not None and int(g.get("column", 0)) != int(column): continue
                out.append(c)
        return out

    def pack_slaves(self):
        return [c for c in self._own_children if getattr(c, "_pack", {}) and not c._pack.get("_hidden")]
    slaves = pack_slaves

    def place_slaves(self):
        return [c for c in self._own_children if getattr(c, "_place", {}) and not c._place.get("_hidden")]

    def grid_size(self):
        cols = max([int(c._grid.get("column", 0)) + int(c._grid.get("columnspan", 1))
                    for c in self._own_children if c._grid and not c._grid.get("_hidden")], default=0)
        rows = max([int(c._grid.get("row", 0)) + int(c._grid.get("rowspan", 1))
                    for c in self._own_children if c._grid and not c._grid.get("_hidden")], default=0)
        return (cols, rows)

    def grid_bbox(self, column=None, row=None, col2=None, row2=None):
        return (0, 0, 100, 100)

    def grid_location(self, x, y):
        return (0, 0)

    # —— خيارات التطبيق (option_add) ——
    def option_add(self, pattern, value, priority=None):
        _OPTIONS_DB[str(pattern)] = value

    def option_get(self, name, className):
        return _OPTIONS_DB.get(f"*{name}", _OPTIONS_DB.get(str(name), ""))

    def option_clear(self):
        _OPTIONS_DB.clear()

    def option_readfile(self, fileName, priority=None):
        pass

    # —— تركيز، أحداث، انتظار، حافظة ——
    def focus_set(self): pass
    focus = focus_force = focus_set
    def focus_get(self): return self
    def focus_displayof(self): return self
    def focus_lastfor(self): return self
    def grab_set(self): pass
    def grab_set_global(self): pass
    def grab_release(self): pass
    def grab_current(self): return None
    def grab_status(self): return None
    def lift(self, aboveThis=None): pass
    tkraise = lift
    def lower(self, belowThis=None): pass
    def bell(self, displayof=0): pass
    def clipboard_clear(self, **kw): _CLIPBOARD[0] = ""
    def clipboard_append(self, string, **kw): _CLIPBOARD[0] += str(string)
    def clipboard_get(self, **kw): return _CLIPBOARD[0]
    def tk_setPalette(self, *args, **kw): pass
    def tk_bisque(self): pass
    def tk_focusFollowsMouse(self): pass
    def tk_strictMotif(self, boolean=None): return 0
    def register(self, func, subst=None, needcleanup=1): return _cmd(func)
    def nametowidget(self, name): return _WIDGET_BY_ID.get(name, self)
    def image_names(self): return ()
    def image_types(self): return ("photo", "bitmap")
    def font_names(self): return ("TkDefaultFont", "TkTextFont", "TkFixedFont")

    # —— استعلامات winfo_* ——
    def winfo_children(self):
        return [c for c in self._own_children if not getattr(c, "_destroyed", False)]
    def winfo_exists(self): return 0 if self._destroyed else 1
    def winfo_ismapped(self): return 0 if self._destroyed else 1
    def winfo_viewable(self): return 0 if self._destroyed else 1
    def winfo_name(self): return f"!{type(self).__name__.lower()}{self._id}"
    def winfo_class(self): return type(self).__name__
    def winfo_id(self): return self._id
    def winfo_parent(self): return self.master.winfo_name() if self.master else ""
    def winfo_toplevel(self): return _find_root(self) or self
    def winfo_width(self):
        try: return int(self._opts.get("width", 100))
        except Exception: return 100
    def winfo_height(self):
        try: return int(self._opts.get("height", 40))
        except Exception: return 40
    def winfo_reqwidth(self): return self.winfo_width()
    def winfo_reqheight(self): return self.winfo_height()
    def winfo_x(self): return 0
    def winfo_y(self): return 0
    def winfo_rootx(self): return 0
    def winfo_rooty(self): return 0
    def winfo_vrootx(self): return 0
    def winfo_vrooty(self): return 0
    def winfo_pointerx(self): return 0
    def winfo_pointery(self): return 0
    def winfo_pointerxy(self): return (0, 0)
    def winfo_screenwidth(self): return 1280
    def winfo_screenheight(self): return 800
    def winfo_screenmmwidth(self): return 338
    def winfo_screenmmheight(self): return 211
    def winfo_depth(self): return 24
    def winfo_visual(self): return "truecolor"
    def winfo_cells(self): return 256
    def winfo_geometry(self): return f"{self.winfo_width()}x{self.winfo_height()}+0+0"
    def winfo_pixels(self, number):
        try: return int(float(number))
        except Exception: return 0
    def winfo_fpixels(self, number):
        try: return float(number)
        except Exception: return 0.0
    def winfo_rgb(self, color):
        hx = _color(color).lstrip("#")
        if len(hx) == 6:
            return (int(hx[0:2], 16) * 257, int(hx[2:4], 16) * 257, int(hx[4:6], 16) * 257)
        return (0, 0, 0)
    def winfo_containing(self, rootX, rootY, displayof=0): return None

    def destroy(self):
        self._destroyed = True
        for ch in list(self._own_children):
            ch.destroy()
        root = self._in_root or _find_root(self.master)
        if root is not None:
            try: root.children.remove(self)
            except (ValueError, AttributeError): pass
        _flush_widgets()

    def update_idletasks(self):
        _run_after_jobs()
        _flush_widgets(force=True)

    def update(self):
        _run_after_jobs()
        _flush_widgets(force=True)

    def wait_variable(self, name=None):
        _run_after_jobs()
        _flush_widgets(force=True)

    def wait_window(self, window=None):
        target = window or self
        ev = os.environ.get("PYRA_UI_EVENTS", "")
        while not getattr(target, "_destroyed", False):
            _run_after_jobs()
            _flush_widgets_if_dirty()
            if ev and os.path.exists(ev + ".stop"):
                break
            time.sleep(0.03)

    def wait_visibility(self, window=None):
        _flush_widgets(force=True)

    def after(self, ms, fn=None, *a):
        if fn is None:
            try:
                time.sleep(max(0.0, float(ms)) / 1000.0)
            except Exception:
                pass
            return "after#0"
        with _STATE_LOCK:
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
        with _STATE_LOCK:
            _CANCELLED_AFTER.add(jid)
            for j in list(_AFTER_JOBS):
                if j.get("id") == jid:
                    try:
                        _AFTER_JOBS.remove(j)
                    except ValueError:
                        pass

    def after_info(self, id=None):
        with _STATE_LOCK:
            if id is None:
                return tuple(j["id"] for j in _AFTER_JOBS if j["id"] not in _CANCELLED_AFTER)
            for j in _AFTER_JOBS:
                if j["id"] == id and id not in _CANCELLED_AFTER:
                    return (str(getattr(j["fn"], "__name__", j["fn"])), "timer")
        return ()

    def _spec(self, kind):
        spec = {"kind": kind, "wid": self._id,
                "_parent": getattr(self.master, "_id", None)}
        for k, v in self._opts.items():
            if k in ("command", "textvariable", "variable", "listvariable",
                     "validatecommand", "invalidcommand", "xscrollcommand", "yscrollcommand"):
                continue
            if callable(v):
                continue
            if isinstance(v, (str, int, float, bool, list, tuple, dict)) or v is None:
                spec[k] = v
            elif not isinstance(v, _Misc) and hasattr(v, "get"):
                try:
                    spec[k] = v.get()
                except Exception:
                    pass
        tv = self._opts.get("textvariable")
        if hasattr(tv, "get"):
            try:
                spec["text"] = str(tv.get())
            except Exception:
                pass
        var = self._opts.get("variable")
        if hasattr(var, "get"):
            try:
                spec["value"] = var.get()
            except Exception:
                pass
        style_name = spec.get("style")
        style_opts = _resolve_ttk_style(style_name) if style_name else {}
        for k, v in style_opts.items():
            if k not in spec and not callable(v) and isinstance(v, (str, int, float, bool, list, tuple, dict)):
                spec[k] = list(v) if isinstance(v, tuple) else v
        # تطبيق خيارات option_add العامة وبأولوية الصنف عند غياب خيار صريح على العنصر
        wcls = type(self).__name__
        if "font" not in spec:
            opt_font = _lookup_option_db(wcls, ("font", "Font"))
            if isinstance(opt_font, (str, list, tuple)):
                spec["font"] = list(opt_font) if isinstance(opt_font, tuple) else opt_font
        if "bg" not in spec and "background" not in spec:
            opt_bg = _lookup_option_db(wcls, ("background", "Background", "bg"))
            if isinstance(opt_bg, str) and opt_bg:
                spec["bg"] = opt_bg
        if "fg" not in spec and "foreground" not in spec:
            opt_fg = _lookup_option_db(wcls, ("foreground", "Foreground", "fg"))
            if isinstance(opt_fg, str) and opt_fg:
                spec["fg"] = opt_fg
        # CTkButton لا يمرّر command إلى tkinter.Button؛ يحتفظ به في
        # self._command ويستدعيه من _on_release بعد حدث Enter. على الهاتف
        # قد لا يحدث Enter أصلًا، لذلك نصدّر invoke() مباشرة كمرجع نقر ثابت.
        # invoke() يقرأ الأمر والحالة الحالية، فيعمل أيضًا بعد configure().
        if wcls == "CTkButton" and callable(getattr(self, "_command", None)):
            click_ref = getattr(self, "_pyra_ctk_click_ref", "")
            if not click_ref:
                click_ref = _cmd(self.invoke)
                self._pyra_ctk_click_ref = click_ref
            spec["_click"] = click_ref
            spec["state"] = getattr(self, "_state", spec.get("state", "normal"))
        if self._pack: spec["_pack"] = self._pack
        if self._grid: spec["_grid"] = self._grid
        if self._place: spec["_place"] = self._place
        if self._col_cfg: spec["_col_cfg"] = self._col_cfg
        if self._row_cfg: spec["_row_cfg"] = self._row_cfg
        if self._destroyed: spec["_hidden"] = True
        for k in ("bg", "background", "fg", "foreground", "activebackground",
                  "activeforeground", "highlightbackground", "selectbackground"):
            if spec.get(k):
                try: spec[k] = _color(spec[k])
                except Exception: pass
        return spec


class Tk(_Misc):
    def __init__(self, screenName=None, baseName=None, className='Tk', useTk=True, sync=False, use=None, **kw):
        super().__init__(None, **kw)
        if self.master is not None:
            try: self.master.children.remove(self)
            except (ValueError, AttributeError): pass
        self.master = None
        self._is_root = True
        self._title = kw.get("title", "Tk")
        self._geo = kw.get("geometry", "640x420")
        self._wm_state = "normal"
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
    wm_title = title

    def geometry(self, g=None):
        if g is not None:
            self._geo = str(g)
            _flush_widgets()
        return self._geo
    wm_geometry = geometry

    def winfo_width(self):
        m = re.match(r"^(\d+)x(\d+)", str(self._geo or ""))
        return int(m.group(1)) if m else 640

    def winfo_height(self):
        m = re.match(r"^(\d+)x(\d+)", str(self._geo or ""))
        return int(m.group(2)) if m else 420

    def minsize(self, width=None, height=None): return (0, 0)
    wm_minsize = maxsize = wm_maxsize = minsize
    def resizable(self, width=None, height=None): return (True, True)
    wm_resizable = resizable
    def protocol(self, name=None, func=None):
        if name and callable(func):
            self._bindings[f"_proto_{name}"] = _cmd(func)
        return ""
    wm_protocol = protocol
    def withdraw(self): self._wm_state = "withdrawn"
    wm_withdraw = withdraw
    def iconify(self): self._wm_state = "iconic"
    wm_iconify = iconify
    def deiconify(self): self._wm_state = "normal"
    wm_deiconify = deiconify
    def state(self, newstate=None):
        if newstate is not None:
            self._wm_state = str(newstate)
        return self._wm_state
    wm_state = state
    def attributes(self, *args): return ()
    wm_attributes = attributes
    def overrideredirect(self, flag=None): return False
    wm_overrideredirect = overrideredirect
    def iconphoto(self, default=False, *args): pass
    wm_iconphoto = iconphoto
    def iconbitmap(self, bitmap=None, default=None): pass
    wm_iconbitmap = iconbitmap
    def iconname(self, newName=None): return ""
    wm_iconname = iconname
    def transient(self, master=None): pass
    wm_transient = transient
    def aspect(self, *args): return ()
    wm_aspect = aspect
    def client(self, name=None): return ""
    wm_client = client
    def group(self, pathName=None): pass
    wm_group = group
    def mainloop(self, n=0): _ui_loop()
    def quit(self): _close_window("tk")
    def destroy(self):
        self._destroyed = True
        _close_window("tk")


TK = Tk


def _walk(w):
    yield w
    for c in getattr(w, "children", []):
        yield from _walk(c)


def _begin_widget_batch():
    """ابدأ تجميع تحديثات Tk خلال تنفيذ السكربت."""
    global _WIDGET_BATCH_DEPTH
    with _STATE_LOCK:
        _WIDGET_BATCH_DEPTH += 1


def _end_widget_batch():
    """أنهِ التجميع وأصدر آخر حالة إن كانت هناك تغييرات معلّقة."""
    global _WIDGET_BATCH_DEPTH, _WIDGET_FLUSH_DIRTY
    with _STATE_LOCK:
        _WIDGET_BATCH_DEPTH = max(0, _WIDGET_BATCH_DEPTH - 1)
        flush = _WIDGET_BATCH_DEPTH == 0 and _WIDGET_FLUSH_DIRTY
        if flush:
            _WIDGET_FLUSH_DIRTY = False
    if flush:
        _flush_widgets(force=True)


def _flush_widgets_if_dirty():
    """أصدر لقطة معلّقة فقط؛ لا نعيد إرسال نفس الشجرة بعد كل after()."""
    with _STATE_LOCK:
        dirty = _WIDGET_FLUSH_DIRTY
    if dirty:
        _flush_widgets(force=True)


def _flush_widgets(force=False):
    global _WIDGET_FLUSH_DIRTY
    with _STATE_LOCK:
        if _WIDGET_BATCH_DEPTH and not force:
            _WIDGET_FLUSH_DIRTY = True
            return
        _WIDGET_FLUSH_DIRTY = False
    if "tk" in _closed:
        return
    with _STATE_LOCK:
        out = []
        for r in list(_ROOTS):
            if getattr(r, "_destroyed", False):
                continue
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


class PhotoImage:
    def __init__(self, name=None, cnf=None, master=None, **kw):
        self.name = name or f"pymo_img_{_new_id()}"
        self.width_val = int(kw.get("width", 16) or 16)
        self.height_val = int(kw.get("height", 16) or 16)
        self._kw = dict(kw)
    def width(self): return self.width_val
    def height(self): return self.height_val
    def blank(self): pass
    def put(self, data, to=None): pass
    def copy(self): return PhotoImage(**self._kw)
    def zoom(self, x, y=""): return self
    def subsample(self, x, y=""): return self
    def cget(self, opt): return self._kw.get(opt, "")
    config = configure = lambda self, **kw: self._kw.update(kw)
    def __str__(self): return self.name


class Menu(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._entries = []
    def add_command(self, **kw):
        self._entries.append({"type": "command", **kw})
    def add_cascade(self, **kw):
        self._entries.append({"type": "cascade", **kw})
    def add_checkbutton(self, **kw):
        self._entries.append({"type": "checkbutton", **kw})
    def add_radiobutton(self, **kw):
        self._entries.append({"type": "radiobutton", **kw})
    def add_separator(self, **kw):
        self._entries.append({"type": "separator"})
    def entryconfig(self, index, **kw):
        if isinstance(index, int) and 0 <= index < len(self._entries):
            self._entries[index].update(kw)
    entryconfigure = entryconfig
    def delete(self, index1, index2=None):
        if index1 in (0, "0") and str(index2) == "end":
            self._entries.clear()
    def post(self, x, y): pass
    def tk_popup(self, x, y, entry=""): pass


class Canvas(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.bg = kw.get("bg", kw.get("background", "#ffffff"))
        self.width = kw.get("width", 400)
        self.height = kw.get("height", 300)
        self.items = []
        self.pending_stack = []
        self._tag_binds = {}

    def config(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        if "bg" in kw: self.bg = kw["bg"]
        if "background" in kw: self.bg = kw["background"]
        if "width" in kw: self.width = kw["width"]
        if "height" in kw: self.height = kw["height"]
        return super().config(**kw)
    configure = config

    def _next_item_id(self):
        return max((i["id"] for i in self.items), default=0) + 1

    def _item(self, it, kw=None):
        kw = kw or {}
        raw_tags = kw.get("tags", ())
        if isinstance(raw_tags, str):
            tags = [t for t in raw_tags.split() if t]
        else:
            tags = [str(t) for t in raw_tags if t]
        it["id"] = self._next_item_id()
        it["tags"] = tags
        if kw.get("state"):
            it["state"] = str(kw["state"])
        self.items.append(it)
        _flush_widgets()
        return it["id"]

    def _resolve_targets(self, tag_or_id):
        if tag_or_id == "all":
            return list(self.items)
        if isinstance(tag_or_id, int):
            return [i for i in self.items if i["id"] == tag_or_id]
        s = str(tag_or_id)
        if s.isdigit():
            nid = int(s)
            return [i for i in self.items if i["id"] == nid or s in i.get("tags", ())]
        return [i for i in self.items if s in i.get("tags", ())]

    def create_line(self, *xy, **kw):
        flat = list(xy[0]) if (len(xy) == 1 and isinstance(xy[0], (list, tuple))) else list(xy)
        pts = [list(p) for p in zip(flat[0::2], flat[1::2])]
        fill = kw.get("fill", "#000000")
        return self._item({
            "t": "p", "pts": pts,
            "c": _color(fill) if fill else "",
            "w": kw.get("width", 1),
            "dash": list(kw["dash"]) if isinstance(kw.get("dash"), (list, tuple)) else kw.get("dash"),
            "arrow": str(kw.get("arrow", "none") or "none"),
            "smooth": bool(kw.get("smooth", False)),
            "capstyle": str(kw.get("capstyle", "butt") or "butt"),
        }, kw)

    def create_oval(self, *args, **kw):
        coords = list(args[0]) if (len(args) == 1 and isinstance(args[0], (list, tuple))) else list(args)
        x1, y1, x2, y2 = (coords + [0, 0, 0, 0])[:4]
        fill = kw.get("fill")
        outline = kw.get("outline", "#000000")
        return self._item({
            "t": "o", "b": [x1, y1, x2, y2],
            "fill": _color(fill) if fill else None,
            "c": _color(outline) if outline else "",
            "w": kw.get("width", 1),
            "dash": list(kw["dash"]) if isinstance(kw.get("dash"), (list, tuple)) else kw.get("dash"),
        }, kw)

    def create_rectangle(self, *args, **kw):
        coords = list(args[0]) if (len(args) == 1 and isinstance(args[0], (list, tuple))) else list(args)
        x1, y1, x2, y2 = (coords + [0, 0, 0, 0])[:4]
        fill = kw.get("fill")
        outline = kw.get("outline", "#000000")
        return self._item({
            "t": "r", "b": [x1, y1, x2, y2],
            "fill": _color(fill) if fill else None,
            "c": _color(outline) if outline else "",
            "w": kw.get("width", 1),
            "dash": list(kw["dash"]) if isinstance(kw.get("dash"), (list, tuple)) else kw.get("dash"),
        }, kw)

    def create_arc(self, *args, **kw):
        coords = list(args[0]) if (len(args) == 1 and isinstance(args[0], (list, tuple))) else list(args)
        x1, y1, x2, y2 = (coords + [0, 0, 0, 0])[:4]
        fill = kw.get("fill")
        outline = kw.get("outline", "#000000")
        return self._item({
            "t": "a", "b": [x1, y1, x2, y2],
            "start": float(kw.get("start", 0)),
            "extent": float(kw.get("extent", 90)),
            "style": str(kw.get("style", "pieslice")),
            "fill": _color(fill) if fill else None,
            "c": _color(outline) if outline else "",
            "w": kw.get("width", 1),
            "dash": list(kw["dash"]) if isinstance(kw.get("dash"), (list, tuple)) else kw.get("dash"),
        }, kw)

    def create_text(self, *args, **kw):
        coords = list(args[0]) if (len(args) == 1 and isinstance(args[0], (list, tuple))) else list(args)
        x, y = (coords + [0, 0])[:2]
        font = kw.get("font", ("Arial", 12, "normal"))
        return self._item({
            "t": "t", "x": x, "y": y,
            "s": str(kw.get("text", "")),
            "c": _color(kw.get("fill", "#000000")),
            "font": list(font) if isinstance(font, tuple) else font,
            "anchor": str(kw.get("anchor", "center")),
            "justify": str(kw.get("justify", "left")),
            "width": kw.get("width", 0),
        }, kw)

    def create_polygon(self, *xy, **kw):
        flat = list(xy[0]) if (len(xy) == 1 and isinstance(xy[0], (list, tuple))) else list(xy)
        pts = [list(p) for p in zip(flat[0::2], flat[1::2])]
        fill = kw.get("fill")
        outline = kw.get("outline", "#000000")
        return self._item({
            "t": "g", "pts": pts,
            "fill": _color(fill) if fill else None,
            "c": _color(outline) if outline else "",
            "w": kw.get("width", 1),
            "dash": list(kw["dash"]) if isinstance(kw.get("dash"), (list, tuple)) else kw.get("dash"),
            "smooth": bool(kw.get("smooth", False)),
        }, kw)

    def create_window(self, x, y, **kw):
        return self._item({"t": "w", "x": x, "y": y}, kw)

    def create_image(self, x, y, **kw):
        img = kw.get("image")
        return self._item({"t": "img", "x": x, "y": y, "name": str(img or "")}, kw)

    def _item_bbox(self, it):
        if "b" in it:
            x1, y1, x2, y2 = it["b"]
            return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        if "pts" in it and it["pts"]:
            xs = [p[0] for p in it["pts"]]
            ys = [p[1] for p in it["pts"]]
            return (min(xs), min(ys), max(xs), max(ys))
        if "x" in it and "y" in it:
            return (it["x"], it["y"], it["x"] + 20, it["y"] + 16)
        return (0, 0, 0, 0)

    def find_withtag(self, tag_or_id):
        return tuple(i["id"] for i in self._resolve_targets(tag_or_id))

    def find_all(self):
        return tuple(i["id"] for i in self.items)

    def find_overlapping(self, x1, y1, x2, y2):
        lx, rx = min(x1, x2), max(x1, x2)
        ty, by = min(y1, y2), max(y1, y2)
        out = []
        for it in self.items:
            a, b, c, d = self._item_bbox(it)
            if not (c < lx or a > rx or d < ty or b > by):
                out.append(it["id"])
        return tuple(out)

    def find_enclosed(self, x1, y1, x2, y2):
        lx, rx = min(x1, x2), max(x1, x2)
        ty, by = min(y1, y2), max(y1, y2)
        out = []
        for it in self.items:
            a, b, c, d = self._item_bbox(it)
            if a >= lx and c <= rx and b >= ty and d <= by:
                out.append(it["id"])
        return tuple(out)

    def find_closest(self, x, y, halo=None, start=None):
        if not self.items:
            return ()
        best_id, best_d = None, float("inf")
        for it in self.items:
            a, b, c, d = self._item_bbox(it)
            cx, cy = (a + c) / 2.0, (b + d) / 2.0
            dist = (cx - x) ** 2 + (cy - y) ** 2
            if dist < best_d:
                best_d, best_id = dist, it["id"]
        return (best_id,) if best_id is not None else ()

    def find_above(self, tag_or_id):
        targets = self._resolve_targets(tag_or_id)
        if not targets:
            return ()
        idx = self.items.index(targets[-1])
        return (self.items[idx + 1]["id"],) if idx + 1 < len(self.items) else ()

    def find_below(self, tag_or_id):
        targets = self._resolve_targets(tag_or_id)
        if not targets:
            return ()
        idx = self.items.index(targets[0])
        return (self.items[idx - 1]["id"],) if idx > 0 else ()

    def gettags(self, tag_or_id):
        targets = self._resolve_targets(tag_or_id)
        return tuple(targets[0].get("tags", ())) if targets else ()

    def addtag_withtag(self, newtag, tag_or_id):
        for it in self._resolve_targets(tag_or_id):
            if str(newtag) not in it.get("tags", []):
                it.setdefault("tags", []).append(str(newtag))

    def dtag(self, tag_or_id, tag_to_delete=None):
        t = str(tag_to_delete or tag_or_id)
        for it in self._resolve_targets(tag_or_id):
            it["tags"] = [x for x in it.get("tags", []) if x != t]

    def scale(self, tag_or_id, xOrigin, yOrigin, xScale, yScale):
        for it in self._resolve_targets(tag_or_id):
            if "b" in it:
                x1, y1, x2, y2 = it["b"]
                it["b"] = [
                    xOrigin + (x1 - xOrigin) * xScale,
                    yOrigin + (y1 - yOrigin) * yScale,
                    xOrigin + (x2 - xOrigin) * xScale,
                    yOrigin + (y2 - yOrigin) * yScale,
                ]
            elif "pts" in it:
                it["pts"] = [
                    [xOrigin + (p[0] - xOrigin) * xScale, yOrigin + (p[1] - yOrigin) * yScale]
                    for p in it["pts"]
                ]
            elif "x" in it and "y" in it:
                it["x"] = xOrigin + (it["x"] - xOrigin) * xScale
                it["y"] = yOrigin + (it["y"] - yOrigin) * yScale
        _flush_widgets()

    def move(self, tag_or_id, dx, dy):
        for it in self._resolve_targets(tag_or_id):
            if "b" in it:
                x1, y1, x2, y2 = it["b"]
                it["b"] = [x1 + dx, y1 + dy, x2 + dx, y2 + dy]
            elif "pts" in it:
                it["pts"] = [[p[0] + dx, p[1] + dy] for p in it["pts"]]
            elif "x" in it and "y" in it:
                it["x"] += dx
                it["y"] += dy
        _flush_widgets()

    def coords(self, tag_or_id, *args):
        targets = self._resolve_targets(tag_or_id)
        if not targets:
            return []
        it = targets[0]
        if not args:
            if "b" in it: return list(it["b"])
            if "pts" in it: return [c for pt in it["pts"] for c in pt]
            if "x" in it: return [it["x"], it["y"]]
            return []
        flat = list(args[0]) if (len(args) == 1 and isinstance(args[0], (list, tuple))) else list(args)
        for t in targets:
            if "b" in t and len(flat) >= 4:
                t["b"] = flat[:4]
            elif "pts" in t:
                t["pts"] = [list(p) for p in zip(flat[0::2], flat[1::2])]
            elif "x" in t and len(flat) >= 2:
                t["x"], t["y"] = flat[0], flat[1]
        _flush_widgets()
        return None

    def delete(self, *ids):
        if not ids or "all" in ids:
            self.items.clear()
            _flush_widgets()
            return
        drop_ids = set()
        for tok in ids:
            for it in self._resolve_targets(tok):
                drop_ids.add(it["id"])
        self.items = [i for i in self.items if i["id"] not in drop_ids]
        _flush_widgets()

    def itemconfig(self, tag_or_id, **kw):
        for i in self._resolve_targets(tag_or_id):
            if "fill" in kw:
                if i.get("t") in ("p", "t"):
                    i["c"] = _color(kw["fill"]) if kw["fill"] else ""
                else:
                    i["fill"] = _color(kw["fill"]) if kw["fill"] else None
            if "outline" in kw:
                i["c"] = _color(kw["outline"]) if kw["outline"] else ""
            if "width" in kw:
                i["w"] = kw["width"]
            if "text" in kw:
                i["s"] = str(kw["text"])
            if "font" in kw:
                f = kw["font"]
                i["font"] = list(f) if isinstance(f, tuple) else f
            if "anchor" in kw:
                i["anchor"] = str(kw["anchor"])
            if "justify" in kw:
                i["justify"] = str(kw["justify"])
            if "state" in kw:
                i["state"] = str(kw["state"])
            if "start" in kw:
                i["start"] = float(kw["start"])
            if "extent" in kw:
                i["extent"] = float(kw["extent"])
            if "dash" in kw:
                i["dash"] = list(kw["dash"]) if isinstance(kw["dash"], (list, tuple)) else kw["dash"]
            if "arrow" in kw:
                i["arrow"] = str(kw["arrow"] or "none")
            if "smooth" in kw:
                i["smooth"] = bool(kw["smooth"])
            if "tags" in kw:
                raw_tags = kw["tags"]
                i["tags"] = [t for t in raw_tags.split() if t] if isinstance(raw_tags, str) else [str(t) for t in raw_tags if t]
        _flush_widgets()
    itemconfigure = itemconfig

    def itemcget(self, tag_or_id, option):
        targets = self._resolve_targets(tag_or_id)
        if not targets: return ""
        it = targets[0]
        if option == "text": return it.get("s", "")
        if option == "fill": return it.get("c", "") if it.get("t") in ("p", "t") else (it.get("fill") or "")
        if option == "outline": return it.get("c", "")
        if option == "width": return it.get("w", 1)
        if option == "tags": return " ".join(it.get("tags", ()))
        return it.get(option, "")

    def type(self, tag_or_id):
        targets = self._resolve_targets(tag_or_id)
        if not targets: return None
        return {"p": "line", "o": "oval", "r": "rectangle", "t": "text", "g": "polygon", "a": "arc", "img": "image", "w": "window"}.get(targets[0].get("t"), "item")

    def tag_raise(self, tag_or_id, aboveThis=None):
        moving = self._resolve_targets(tag_or_id)
        if not moving:
            return
        moving_ids = {i["id"] for i in moving}
        rest = [i for i in self.items if i["id"] not in moving_ids]
        if aboveThis is not None:
            ref = self._resolve_targets(aboveThis)
            if ref:
                ref_id = ref[-1]["id"]
                idx = next((idx for idx, x in enumerate(rest) if x["id"] == ref_id), len(rest) - 1)
                self.items = rest[:idx + 1] + moving + rest[idx + 1:]
                _flush_widgets()
                return
        self.items = rest + moving
        _flush_widgets()
    lift = tag_raise

    def tag_lower(self, tag_or_id, belowThis=None):
        moving = self._resolve_targets(tag_or_id)
        if not moving:
            return
        moving_ids = {i["id"] for i in moving}
        rest = [i for i in self.items if i["id"] not in moving_ids]
        if belowThis is not None:
            ref = self._resolve_targets(belowThis)
            if ref:
                ref_id = ref[0]["id"]
                idx = next((idx for idx, x in enumerate(rest) if x["id"] == ref_id), 0)
                self.items = rest[:idx] + moving + rest[idx:]
                _flush_widgets()
                return
        self.items = moving + rest
        _flush_widgets()
    lower = tag_lower

    def tag_bind(self, tag_or_id, seq=None, func=None, add=None):
        if not callable(func):
            return ""
        if not hasattr(self, "_tag_binds"):
            self._tag_binds = {}
        key = (str(tag_or_id), str(seq or "<Button-1>"))
        cid = _cmd(lambda *a: func(_EventObj(self)))
        self._tag_binds[key] = cid
        return cid

    def xview(self, *a): return (0.0, 1.0)
    def yview(self, *a): return (0.0, 1.0)
    def scan_mark(self, x, y): _warn_once("Canvas", "scan_mark")
    def scan_dragto(self, x, y, gain=10): _warn_once("Canvas", "scan_dragto")

    def bbox(self, *a):
        targets = self._resolve_targets(a[0]) if a else self.items
        xs, ys = [], []
        for it in targets:
            a1, b1, c1, d1 = self._item_bbox(it)
            xs.extend([a1, c1]); ys.extend([b1, d1])
        if not xs:
            return (0, 0, 10, 10)
        return (min(xs), min(ys), max(xs), max(ys))

    def _spec(self, kind="canvas"):
        d = super()._spec(kind)
        with _STATE_LOCK:
            visible_items = [dict(i) for i in self.items if i.get("state") != "hidden"]
        d.update({"bg": _color(self.bg), "width": self.width,
                  "height": self.height, "items": visible_items})
        return d


class Button(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        command = kw.get("command")
        self._opts.pop("command", None)
        if callable(command):
            self._opts["_click"] = _cmd(command)

    def config(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        has_command = "command" in kw
        command = kw.pop("command", None) if has_command else None
        if callable(command): self._opts["_click"] = _cmd(command)
        elif has_command: self._opts.pop("_click", None)
        return super().config(**kw)
    configure = config

    def invoke(self):
        cid = self._opts.get("_click")
        if cid and cid in _refs:
            return _refs[cid]()
        return None


class Toplevel(Tk):
    def __init__(self, master=None, **kw):
        _Misc.__init__(self, master, **kw)
        if self.master is not None:
            try: self.master.children.remove(self)
            except (ValueError, AttributeError): pass
        self._is_root = True
        self._title = kw.get("title", "Toplevel")
        self._geo = kw.get("geometry", "520x360")
        self._wm_state = "normal"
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


class PanedWindow(Frame):
    def add(self, child, **kw):
        orient = str(self._opts.get("orient", "horizontal")).lower()
        side = "left" if orient == "horizontal" else "top"
        w = kw.get("weight", 1)
        child._pack = {"side": side, "fill": "both", "expand": bool(w)}
        _flush_widgets()
    def paneconfig(self, tagOrId, **kw): pass
    paneconfigure = paneconfig
    def panes(self): return tuple(self.winfo_children())
    def forget(self, child):
        if hasattr(child, "pack_forget"):
            child.pack_forget()
    remove = forget


class Checkbutton(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        var = kw.get("variable")
        self._var_set = _var_setter_from_ui(var)
        command = kw.get("command")
        self._opts.pop("command", None)
        if callable(command): self._opts["_click"] = _cmd(command)
    def select(self):
        var = self._opts.get("variable")
        if hasattr(var, "set"): var.set(self._opts.get("onvalue", 1))
    def deselect(self):
        var = self._opts.get("variable")
        if hasattr(var, "set"): var.set(self._opts.get("offvalue", 0))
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
    def select(self):
        var = self._opts.get("variable")
        if hasattr(var, "set"): var.set(self._opts.get("value"))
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
        else: _flush_widgets()
    def _spec(self, kind="scale"):
        d = super()._spec(kind)
        d["value"] = self.get()
        d["_set"] = self._var_set or self._setter
        d["_command"] = self._command
        return d


class Listbox(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._items = []
        self._selection = []
        self._setter = _cmd(self._set_selection)
        _VALUE_ONLY_REFS.add(self._setter)
        self._sync_listvar()

    def _set_selection(self, idx_or_list):
        if isinstance(idx_or_list, list):
            self._selection = [int(x) for x in idx_or_list if str(x).isdigit()]
        elif str(idx_or_list).isdigit():
            self._selection = [int(idx_or_list)]
        else:
            self._selection = []
        self.event_generate("<<ListboxSelect>>")

    def insert(self, index, *elements):
        pos = len(self._items) if str(index).lower() == "end" else max(0, min(len(self._items), int(index)))
        for el in elements:
            self._items.insert(pos, str(el))
            pos += 1
        _flush_widgets()

    def _sync_listvar(self):
        lv = self._opts.get("listvariable")
        if hasattr(lv, "get"):
            raw = lv.get()
            if isinstance(raw, (list, tuple)):
                self._items = [str(x) for x in raw]
            elif isinstance(raw, str) and raw.strip():
                self._items = raw.split()

    def _listbox_index(self, idx):
        if isinstance(idx, int):
            return max(0, idx)
        s = str(idx).strip().lower()
        if s == "end":
            return max(0, len(self._items) - 1) if self._items else 0
        if s == "active":
            return self._selection[0] if self._selection else 0
        try:
            return max(0, int(s))
        except Exception:
            return 0

    def delete(self, first, last=None):
        f = self._listbox_index(first)
        if last is None:
            if 0 <= f < len(self._items):
                del self._items[f]
        else:
            l = (len(self._items) - 1) if str(last).strip().lower() == "end" else self._listbox_index(last)
            if self._items:
                del self._items[f:min(len(self._items), l + 1)]
        self._selection = [i for i in self._selection if 0 <= i < len(self._items)]
        _flush_widgets()

    def get(self, first, last=None):
        if str(first).lower() == "end":
            return self._items[-1] if self._items else ""
        idx1 = int(first)
        if last is None:
            return self._items[idx1] if 0 <= idx1 < len(self._items) else ""
        idx2 = len(self._items) - 1 if str(last).lower() == "end" else int(last)
        return tuple(self._items[max(0, idx1):min(len(self._items), idx2 + 1)])

    def size(self): return len(self._items)
    def curselection(self): return tuple(i for i in self._selection if 0 <= i < len(self._items))
    def selection_set(self, first, last=None):
        f = int(first)
        l = f if last is None else (len(self._items) - 1 if str(last).lower() == "end" else int(last))
        self._selection = sorted(set(self._selection) | set(range(max(0, f), min(len(self._items), l + 1))))
        _flush_widgets()
    select_set = selection_set
    def selection_clear(self, first, last=None):
        self._selection.clear()
        _flush_widgets()
    select_clear = selection_clear
    def selection_includes(self, index): return int(index) in self._selection
    def activate(self, index): pass
    def see(self, index): pass
    def yview(self, *a): return (0.0, 1.0)
    def xview(self, *a): return (0.0, 1.0)

    def _spec(self, kind="listbox"):
        self._sync_listvar()
        d = super()._spec(kind)
        d["items"] = list(self._items)
        d["selection"] = list(self.curselection())
        d["_set"] = self._setter
        return d


class Scrollbar(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._pos = (0.0, 1.0)
    def set(self, first, last):
        self._pos = (float(first), float(last))
    def get(self):
        return self._pos


class Message(Label): pass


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
        if not quiet:
            _flush_widgets()

    def _set_value(self, v):
        self._text = str(v)
        self._sync(quiet=True)

    def get(self):
        tv = self._opts.get("textvariable")
        if hasattr(tv, "get"):
            return str(tv.get())
        return self._text

    def insert(self, index, string):
        cur = self.get()
        pos = _tk_index_to_offset(cur, index)
        self._text = cur[:pos] + str(string) + cur[pos:]
        self._sync()

    def delete(self, first, last=None):
        cur = self.get()
        p1 = _tk_index_to_offset(cur, first)
        p2 = (p1 + 1) if last is None else _tk_index_to_offset(cur, last)
        self._text = cur[:p1] + cur[max(p1, p2):]
        self._sync()

    def icursor(self, index): pass
    def index(self, index): return _tk_index_to_offset(self.get(), index)
    def select_range(self, start, end): pass
    def select_clear(self): pass
    def selection_present(self): return False

    def _spec(self, kind="entry"):
        d = super()._spec(kind)
        d["text"] = self.get()
        d["_set"] = self._setter
        return d


class Spinbox(Entry):
    def __init__(self, master=None, **kw):
        if "textvariable" not in kw and "text" not in kw:
            vals = kw.get("values")
            kw["text"] = str(vals[0]) if vals else str(kw.get("from_", 0))
        super().__init__(master, **kw)
        self._command = _cmd(kw["command"]) if callable(kw.get("command")) else None

    def set(self, value):
        self._set_value(str(value))
        _flush_widgets()

    def _set_value(self, v):
        super()._set_value(v)
        if self._command and self._command in _refs:
            try: _refs[self._command]()
            except Exception: pass

    def _spec(self, kind="spinbox"):
        d = super()._spec(kind)
        if "values" in self._opts and isinstance(self._opts["values"], (list, tuple)):
            d["values"] = [str(x) for x in self._opts["values"]]
        d["_command"] = self._command
        return d


class Text(_Misc):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._buf = ""
        self._tags = {}
        self._setter = _cmd(self._set_value)
        _VALUE_ONLY_REFS.add(self._setter)

    def _set_value(self, v):
        self._buf = str(v)

    def get(self, index1="1.0", index2="end"):
        p1 = _tk_index_to_offset(self._buf, index1)
        p2 = _tk_index_to_offset(self._buf, index2)
        return self._buf[p1:max(p1, p2)]

    def insert(self, index, chars, *args):
        pos = _tk_index_to_offset(self._buf, index)
        self._buf = self._buf[:pos] + str(chars) + self._buf[pos:]
        _flush_widgets()

    def delete(self, index1, index2=None):
        p1 = _tk_index_to_offset(self._buf, index1)
        p2 = (p1 + 1) if index2 is None else _tk_index_to_offset(self._buf, index2)
        self._buf = self._buf[:p1] + self._buf[max(p1, p2):]
        _flush_widgets()

    def replace(self, index1, index2, chars, *args):
        self.delete(index1, index2)
        self.insert(index1, chars)

    def see(self, index): pass
    def index(self, index):
        off = _tk_index_to_offset(self._buf, index)
        return _offset_to_tk_index(self._buf, off)
    def search(self, pattern, index, stopindex=None, nocase=False, **kw):
        start = _tk_index_to_offset(self._buf, index)
        end = len(self._buf) if stopindex is None else _tk_index_to_offset(self._buf, stopindex)
        hay = self._buf[start:end]
        needle = str(pattern)
        pos = hay.lower().find(needle.lower()) if nocase else hay.find(needle)
        if pos == -1:
            return ""
        return _offset_to_tk_index(self._buf, start + pos)
    def mark_set(self, markName, index): pass
    def mark_gravity(self, markName, direction=None): return "right"
    def tag_config(self, tagName, **kw): self._tags.setdefault(tagName, {}).update(kw)
    tag_configure = tag_config
    def tag_add(self, tagName, *args): pass
    def tag_remove(self, tagName, *args): pass
    def tag_delete(self, *tagNames): pass
    def tag_ranges(self, tagName): return ()
    def tag_names(self, index=None): return tuple(self._tags.keys())
    def yview(self, *a): return (0.0, 1.0)
    def xview(self, *a): return (0.0, 1.0)
    def edit_modified(self, arg=None): return False
    def edit_reset(self): pass

    def _spec(self, kind="text"):
        d = super()._spec(kind)
        d["text"] = self._buf
        d["_set"] = self._setter
        return d


def _var_class(base, type_name="Var"):
    class V:
        def __init__(self, master=None, value=None, name=None):
            self._v = base(value) if value is not None else base()
            self._name = name or f"PY_VAR{_new_id()}"
            self._quiet = False
            self._traces = []
            self._watchers = []

        def _attach(self, widget, opt):
            self._watchers.append((widget, opt))

        def get(self):
            return self._v

        def set(self, v):
            try:
                self._v = base(v)
            except Exception:
                self._v = v
            for w, opt in list(self._watchers):
                if getattr(w, "_destroyed", False):
                    continue
                if opt == "textvariable":
                    if isinstance(w, Entry):
                        w._text = str(self._v)
                    else:
                        w._opts["text"] = str(self._v)
            for _tid, mode, cb in list(self._traces):
                if "w" in mode:
                    try: cb(self._name, "", "write")
                    except Exception: pass
            if not self._quiet:
                _flush_widgets()

        def trace_add(self, mode, callback):
            tid = f"trace_{_new_id()}"
            modes = mode if isinstance(mode, (list, tuple)) else [mode]
            norm = "".join("w" if "w" in str(m) else "r" if "r" in str(m) else "u" for m in modes)
            self._traces.append((tid, norm, callback))
            return tid

        def trace(self, mode, callback):
            return self.trace_add(mode, callback)

        def trace_remove(self, mode, cbname):
            self._traces = [t for t in self._traces if t[0] != cbname]
        trace_vdelete = trace_remove

        def trace_info(self):
            return [(t[1], t[0]) for t in self._traces]
        trace_vinfo = trace_info

        def __str__(self):
            return self._name
    V.__name__ = type_name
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


Variable = _var_class(lambda x="": x, "Variable")
StringVar = _var_class(str, "StringVar")
IntVar = _var_class(int, "IntVar")
DoubleVar = _var_class(float, "DoubleVar")
BooleanVar = _var_class(bool, "BooleanVar")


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

        # عند delay(0) الصريح أو tracer(0) يكون الرسم فورياً؛ أما speed(0) فيبقى سريعاً جداً ومرئياً بتدرج سلس
        explicit_zero_delay = (delay_ms is not None and delay_ms <= 0)
        animate = (_SCREEN_TRACER[0] != 0 and not explicit_zero_delay and dist > 0.25 and _ANIM_BUDGET[0] > 0
                   and (vel > 0 or (delay_ms is not None and delay_ms > 0)))
        if animate:
            if delay_ms is not None and delay_ms > 0:
                total_dur = max(0.012, (float(delay_ms) / 1000.0) * max(1.0, dist / 12.0))
            else:
                total_dur = dist / vel
                # في وضع speed(0)/fastest نضمن حدًا أدنى لطيفًا لكل حركة مستقيمة ظاهرة كي لا تنتهي الرسمة في رمشة عين
                if self._speed == 0 and dist >= 3.0:
                    total_dur = max(total_dur, 0.008)
                elif self._speed == 0 and dist >= 0.5:
                    total_dur = max(total_dur, 0.003)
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
        txt = str(arg)
        al = align if align in ("left", "center", "right") else "left"
        self.texts.append({"x": round(self.x, 2), "y": round(self.y, 2),
                           "text": txt, "color": self._color,
                           "align": al,
                           "font": {"family": fam, "size": max(1, size), "style": style}})
        if move:
            approx_w = max(1, max((len(ln) for ln in txt.split("\n")), default=0)) * max(1, size) * 0.62
            if al == "left":
                self.x += approx_w
            elif al == "center":
                self.x += approx_w * 0.5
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
    with _STATE_LOCK:
        if not _AFTER_JOBS:
            return False
        now = time.monotonic()
        due_jobs = [j for j in _AFTER_JOBS if j["due"] <= now and j["id"] not in _CANCELLED_AFTER]
        due_ids = {j["id"] for j in due_jobs}
        _AFTER_JOBS[:] = [j for j in _AFTER_JOBS if j["id"] not in due_ids and j["id"] not in _CANCELLED_AFTER]
    ran = False
    for j in due_jobs:
        with _STATE_LOCK:
            if j["id"] in _CANCELLED_AFTER:
                _CANCELLED_AFTER.discard(j["id"])
                continue
        try:
            j["fn"](*j["args"])
        except SystemExit:
            raise
        except Exception:
            _report_callback_exc(f"after({j['id']})")
        ran = True
    return ran


def _ui_loop(until=None, flush_initial=True):
    """حلقة معالجة أحداث الواجهة (أزرار/نقرات/مؤقتات after) في وضع PyMo Light."""
    if flush_initial:
        _flush_turtle()
        _flush_widgets(force=True)
    ev = os.environ.get("PYRA_UI_EVENTS", "")
    if not ev:
        return
    def _window_gone():
        if "tk" in _closed and _ROOTS:
            return True
        if "turtle" in _closed and (_TURTLES or _DEFAULT_SCREEN[0] is not None):
            return True
        return False
    while (not os.path.exists(ev + ".stop") and not _window_gone()
           and (until is None or not until.is_set())):
        if _run_after_jobs():
            _flush_widgets_if_dirty()
        if os.path.exists(ev):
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
                            # احترم protocol("WM_DELETE_WINDOW", fn) قبل إغلاق النافذة
                            handled_proto = False
                            for r in list(_ROOTS):
                                pbid = getattr(r, "_bindings", {}).get("_proto_WM_DELETE_WINDOW")
                                if pbid and pbid in _refs:
                                    handled_proto = True
                                    try:
                                        _refs[pbid]()
                                    except SystemExit:
                                        _close_window("turtle")
                                        _close_window("tk")
                                        return
                                    except Exception:
                                        _report_callback_exc("WM_DELETE_WINDOW")
                            if handled_proto and any(not getattr(r, "_destroyed", False) for r in _ROOTS) and "tk" not in _closed:
                                _flush_widgets(force=True)
                                continue
                            _close_window("turtle")
                            _close_window("tk")
                            return
                        ref = cmd.get("ref", "")
                        with _STATE_LOCK:
                            fn = _refs.get(ref)
                        if fn is not None:
                            try:
                                fn(*cmd.get("args", []))
                            except SystemExit:
                                _close_window("turtle")
                                _close_window("tk")
                                return
                            except Exception:
                                _report_callback_exc(f"event({ref})")
                            if ref not in _VALUE_ONLY_REFS:
                                _flush_turtle()
                                _flush_widgets_if_dirty()
                            scr = _DEFAULT_SCREEN[0]
                            if (scr is not None and getattr(scr, "_exit_on_click", False)
                                    and ref in _CLICK_BINDS):
                                _close_window("turtle")
                                return
            except Exception:
                _report_callback_exc("ui_loop")
        if until is not None and until.is_set():
            return
        delay = 0.03
        with _STATE_LOCK:
            if _AFTER_JOBS:
                nxt = min(j["due"] for j in _AFTER_JOBS)
                delay = max(0.005, min(0.03, nxt - time.monotonic()))
        time.sleep(delay)
    if until is not None and until.is_set():
        return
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


# Signature metadata is intentionally explicit for geometry managers.  The
# shim accepts **kw, but users need the actual option names inside parentheses.
_GEOMETRY_SIGNATURES = {
    "pack": (
        "pack(cnf=None, side='top', fill=None, expand=False, padx=0, pady=0, anchor='center', before=None, after=None, in_=None)",
        ["side", "fill", "expand", "padx", "pady", "anchor", "before", "after", "in_"],
        "ترتيب العنصر داخل Parent؛ side وfill وexpand وpadx وpady هي الخيارات الشائعة.",
    ),
    "pack_configure": (
        "pack_configure(cnf=None, side='top', fill=None, expand=False, padx=0, pady=0, anchor='center', before=None, after=None, in_=None)",
        ["side", "fill", "expand", "padx", "pady", "anchor", "before", "after", "in_"],
        "مكافئ pack؛ عدّل خيارات التخطيط الحالية.",
    ),
    "grid": (
        "grid(cnf=None, row=0, column=0, rowspan=1, columnspan=1, padx=0, pady=0, sticky='', **kw)",
        ["row", "column", "rowspan", "columnspan", "padx", "pady", "sticky"],
        "ضع العنصر في شبكة؛ row وcolumn وsticky وrowspan وcolumnspan شائعة.",
    ),
    "grid_configure": (
        "grid_configure(cnf=None, row=0, column=0, rowspan=1, columnspan=1, padx=0, pady=0, sticky='', **kw)",
        ["row", "column", "rowspan", "columnspan", "padx", "pady", "sticky"],
        "مكافئ grid؛ عدّل خيارات الشبكة.",
    ),
    "place": (
        "place(cnf=None, x=None, y=None, relx=0.0, rely=0.0, width=None, height=None, relwidth=None, relheight=None, anchor='nw')",
        ["x", "y", "relx", "rely", "width", "height", "relwidth", "relheight", "anchor"],
        "موضع مطلق أو نسبي داخل Parent؛ relx وrely وanchor شائعة.",
    ),
    "place_configure": (
        "place_configure(cnf=None, x=None, y=None, relx=0.0, rely=0.0, width=None, height=None, relwidth=None, relheight=None, anchor='nw')",
        ["x", "y", "relx", "rely", "width", "height", "relwidth", "relheight", "anchor"],
        "مكافئ place؛ عدّل موضع العنصر.",
    ),
}

_WIDGET_SIGNATURES = {
    "Tk": ("Tk(screenName=None, baseName=None, className='Tk', useTk=True, sync=False, **kw)",
           ["screenName", "baseName", "className", "useTk", "sync"], "إنشاء جذر النافذة."),
    "Toplevel": ("Toplevel(master=None, cnf={}, **kw)", ["master"], "إنشاء نافذة فرعية."),
    "Label": ("Label(master=None, cnf={}, text=None, font=None, fg=None, bg=None, width=None, height=None, **kw)",
              ["master", "text", "font", "fg", "bg", "width", "height"], "إنشاء ملصق."),
    "Button": ("Button(master=None, cnf={}, text=None, font=None, command=None, fg=None, bg=None, **kw)",
               ["master", "text", "font", "command", "fg", "bg"], "إنشاء زر."),
    "Entry": ("Entry(master=None, cnf={}, textvariable=None, font=None, **kw)",
              ["master", "textvariable", "font"], "إنشاء حقل إدخال."),
    "Frame": ("Frame(master=None, cnf={}, **kw)", ["master"], "إنشاء إطار تجميعي."),
    "Text": ("Text(master=None, cnf={}, font=None, width=None, height=None, **kw)",
             ["master", "font", "width", "height"], "إنشاء منطقة نص."),
    "Canvas": ("Canvas(master=None, cnf={}, width=None, height=None, bg=None, **kw)",
               ["master", "width", "height", "bg"], "إنشاء لوحة رسم."),
}


def signature_info(module, name):
    """Return rich tkinter signatures for the shared desktop/Android API.

    ``None`` means use normal inspect.signature introspection.  The explicit
    geometry entries are important because ``**kw`` alone hides useful options.
    """
    if module not in ("tkinter", "Tkinter"):
        return None
    leaf = str(name or "").split(".")[-1]
    entry = _GEOMETRY_SIGNATURES.get(leaf)
    if entry is None:
        entry = _WIDGET_SIGNATURES.get(leaf)
    if entry is None:
        return None
    text, params, doc = entry
    return {"signatures": [{"text": text, "params": params}], "doc": doc}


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
                       "Variable", "StringVar", "IntVar", "DoubleVar", "BooleanVar",
                       "ttk", "messagebox", "filedialog", "simpledialog", "colorchooser",
                       "font", "scrolledtext", "END", "LEFT", "RIGHT", "TOP", "BOTTOM",
                       "X", "Y", "BOTH", "NW", "N", "NE", "W", "CENTER", "E", "SW", "S", "SE",
                       "WORD", "CHAR", "NONE", "DISABLED", "NORMAL", "ACTIVE", "READONLY",
                       "HORIZONTAL", "VERTICAL", "BROWSE", "SINGLE", "MULTIPLE", "EXTENDED"},
                      key=str.lower)
    if kind == "tkinter.ttk":
        return sorted(["Button", "Checkbutton", "Combobox", "Entry", "Frame", "Label",
                       "LabelFrame", "Notebook", "PanedWindow", "Progressbar", "Radiobutton",
                       "Scale", "Scrollbar", "Separator", "Spinbox", "Style", "Treeview"],
                      key=str.lower)
    if kind.startswith("tkinter.") or kind.startswith("Tkinter."):
        # Widget classes inherit pack/grid/place from _Misc.  Looking only at
        # tkinter.Tk made Label/Button instances lose all geometry completion.
        class_name = kind.split(".", 1)[1]
        classes = {
            "Tk": Tk, "TK": Tk, "Toplevel": Toplevel, "Canvas": Canvas,
            "Button": Button, "Label": Label, "Entry": Entry, "Text": Text,
            "Frame": Frame, "LabelFrame": LabelFrame, "Checkbutton": Checkbutton,
            "Radiobutton": Radiobutton, "Scale": Scale, "Listbox": Listbox,
            "Scrollbar": Scrollbar, "Message": Message, "Spinbox": Spinbox,
            "PanedWindow": PanedWindow, "PhotoImage": PhotoImage, "Menu": Menu,
            "ttk.Button": TtkButton, "ttk.Label": TtkLabel, "ttk.Entry": TtkEntry,
            "ttk.Frame": TtkFrame, "ttk.Checkbutton": TtkCheckbutton,
            "ttk.Radiobutton": TtkRadiobutton, "ttk.Scale": TtkScale,
            "ttk.LabelFrame": TtkLabelFrame, "ttk.Spinbox": TtkSpinbox,
            "ttk.Scrollbar": TtkScrollbar, "ttk.Separator": TtkSeparator,
            "ttk.Combobox": TtkCombobox, "ttk.Progressbar": TtkProgressbar,
            "ttk.Notebook": TtkNotebook, "ttk.Treeview": TtkTreeview,
        }
        cls = classes.get(class_name) or classes.get(class_name.split(".")[-1])
        if cls is not None:
            return sorted([n for n in dir(cls)
                           if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))],
                          key=str.lower)
    return []


def compat_matrix():
    """جدول التوافق الفعلي لعناصر ومزايا tkinter/ttk داخل PyMo."""
    return {
        "core": {"Tk": "full", "Toplevel": "full", "Frame": "full", "LabelFrame": "full",
                 "Label": "full", "Button": "full", "Entry": "full", "Text": "full",
                 "Canvas": "full", "Listbox": "full", "Scrollbar": "partial",
                 "Checkbutton": "full", "Radiobutton": "full", "Scale": "full",
                 "Spinbox": "full", "Menu": "partial", "Message": "full",
                 "ScrolledText": "full", "PanedWindow": "partial"},
        "geometry": {"pack": "full", "grid": "full", "place": "full",
                     "columnconfigure": "full", "rowconfigure": "full",
                     "uniform": "full", "sticky": "full", "span": "full"},
        "ttk": {"Style": "full", "Button": "full", "Label": "full", "Frame": "full",
                "LabelFrame": "full", "Entry": "full", "Checkbutton": "full",
                "Radiobutton": "full", "Scale": "full", "Combobox": "full",
                "Notebook": "full", "Treeview": "full", "Progressbar": "full",
                "Separator": "full", "Spinbox": "full", "Scrollbar": "partial"},
        "misc": {"option_add": "full", "after": "full", "after_cancel": "full",
                 "after_info": "full", "bind": "full", "protocol": "full",
                 "Variable_trace": "full", "winfo": "partial", "__getattr__": "lenient"},
        "submodules": {"messagebox": "full", "font": "full", "scrolledtext": "full",
                       "simpledialog": "full", "colorchooser": "full", "filedialog": "partial"},
        "mobile_na": {"grab_set_global": "na", "overrideredirect": "na",
                      "tk_focusFollowsMouse": "na", "iconbitmap": "na"},
    }


class TkFont:
    def __init__(self, root=None, font=None, name=None, exists=False, **kw):
        self._opts = {
            "family": kw.get("family", "Arial"),
            "size": int(kw.get("size", 11) or 11),
            "weight": kw.get("weight", "normal"),
            "slant": kw.get("slant", "roman"),
            "underline": int(kw.get("underline", 0) or 0),
            "overstrike": int(kw.get("overstrike", 0) or 0),
        }
        if isinstance(font, (list, tuple)):
            if len(font) >= 1: self._opts["family"] = font[0]
            if len(font) >= 2: self._opts["size"] = int(font[1])
            if len(font) >= 3 and "bold" in str(font[2]).lower(): self._opts["weight"] = "bold"
    def configure(self, **kw): self._opts.update(kw)
    config = configure
    def cget(self, opt): return self._opts.get(opt, "")
    def actual(self, opt=None): return dict(self._opts) if opt is None else self._opts.get(opt)
    def metrics(self, opt=None):
        sz = abs(int(self._opts.get("size", 11)))
        d = {"ascent": int(sz * 0.9), "descent": int(sz * 0.25), "linespace": int(sz * 1.25), "fixed": 0}
        return d if opt is None else d.get(opt, 0)
    def measure(self, text):
        return int(len(str(text)) * abs(int(self._opts.get("size", 11))) * 0.6)
    def copy(self): return TkFont(**self._opts)
    def __getitem__(self, k): return self._opts.get(k)
    def __setitem__(self, k, v): self._opts[k] = v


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
    def map(self, style, query_opt=None, **kw):
        entry = _TTK_STYLES.setdefault(str(style), {})
        if query_opt is not None and not kw:
            return entry.get("_map", {}).get(query_opt, [])
        entry.setdefault("_map", {}).update(kw)
        _flush_widgets()
        return None
    def lookup(self, style, option, state=None, default=None):
        resolved = _resolve_ttk_style(style)
        return resolved.get(option, default if default is not None else "")
    def theme_use(self, theme=None):
        global _TTK_THEME
        if theme is not None: _TTK_THEME = str(theme)
        return _TTK_THEME
    def theme_settings(self, themename, settings):
        if isinstance(settings, dict):
            for st_name, cfg in settings.items():
                if isinstance(cfg, dict) and isinstance(cfg.get("configure"), dict):
                    _TTK_STYLES.setdefault(str(st_name), {}).update(cfg["configure"])
            _flush_widgets()
    def theme_names(self): return ("clam", "alt", "default", "classic")
    def element_names(self): return ()
    def layout(self, style, layoutspec=None): return []
    def __getattr__(self, attr):
        if attr.startswith("__") and attr.endswith("__"): raise AttributeError(attr)
        return _NoopProxy("ttk.Style", attr)


class _TtkWidgetMixin:
    _ttk_style = ""
    _ttk_kind = ""
    def __init__(self, master=None, **kw):
        kw.setdefault("style", self._ttk_style)
        super().__init__(master, **kw)
    def _spec(self, kind=None):
        return super()._spec(self._ttk_kind or kind or "widget")


class TtkButton(_TtkWidgetMixin, Button):
    _ttk_style = "TButton"; _ttk_kind = "ttk_button"
class TtkLabel(_TtkWidgetMixin, Label):
    _ttk_style = "TLabel"; _ttk_kind = "ttk_label"
class TtkEntry(_TtkWidgetMixin, Entry):
    _ttk_style = "TEntry"; _ttk_kind = "ttk_entry"
class TtkFrame(_TtkWidgetMixin, Frame):
    _ttk_style = "TFrame"; _ttk_kind = "ttk_frame"
class TtkCheckbutton(_TtkWidgetMixin, Checkbutton):
    _ttk_style = "TCheckbutton"; _ttk_kind = "checkbutton"
class TtkRadiobutton(_TtkWidgetMixin, Radiobutton):
    _ttk_style = "TRadiobutton"; _ttk_kind = "radiobutton"
class TtkScale(_TtkWidgetMixin, Scale):
    _ttk_style = "TScale"; _ttk_kind = "scale"
class TtkLabelFrame(_TtkWidgetMixin, LabelFrame):
    _ttk_style = "TLabelframe"; _ttk_kind = "ttk_labelframe"
class TtkSpinbox(_TtkWidgetMixin, Spinbox):
    _ttk_style = "TSpinbox"; _ttk_kind = "spinbox"
class TtkScrollbar(_TtkWidgetMixin, Scrollbar):
    _ttk_style = "TScrollbar"; _ttk_kind = "scrollbar"
class TtkSeparator(_TtkWidgetMixin, _Misc):
    _ttk_style = "TSeparator"; _ttk_kind = "separator"


class TtkCombobox(_TtkWidgetMixin, Entry):
    _ttk_style = "TCombobox"; _ttk_kind = "combobox"
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._values = [str(x) for x in kw.get("values", ())]
        if not self.get() and self._values and not kw.get("textvariable"):
            self._text = self._values[0]
        self._on_change = _cmd(self._on_ui_select)

    def _on_ui_select(self, v):
        self._text = str(v)
        tv = self._opts.get("textvariable")
        if hasattr(tv, "set"):
            try: tv.set(self._text)
            except Exception: pass
        self.event_generate("<<ComboboxSelected>>")
        _flush_widgets()

    def config(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        if "values" in kw:
            self._values = [str(x) for x in (kw["values"] or ())]
        return super().config(**kw)
    configure = config

    def cget(self, k):
        if k == "values":
            return tuple(self._values)
        return super().cget(k)

    def current(self, newindex=None):
        if newindex is not None:
            idx = int(newindex)
            if 0 <= idx < len(self._values):
                self.set(self._values[idx])
                return idx
            return -1
        cur = self.get()
        try: return self._values.index(cur)
        except ValueError: return -1

    def set(self, value):
        self._text = str(value)
        self._sync()

    def _spec(self, kind=None):
        d = super()._spec("combobox")
        d["values"] = list(self._values)
        d["_set"] = self._on_change
        return d


class TtkProgressbar(_TtkWidgetMixin, _Misc):
    _ttk_style = "TProgressbar"; _ttk_kind = "progressbar"
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._maximum = float(kw.get("maximum", 100.0) or 100.0)
        self._value = float(kw.get("value", 0.0) or 0.0)
        self._running_job = None

    def start(self, interval=50):
        self.stop()
        def _tick():
            if self._destroyed: return
            self.step(5)
            self._running_job = self.after(interval, _tick)
        self._running_job = self.after(interval, _tick)

    def stop(self):
        if self._running_job:
            self.after_cancel(self._running_job)
            self._running_job = None

    def step(self, amount=1.0):
        self._value = (self._value + float(amount)) % max(1.0, self._maximum)
        _flush_widgets()

    def config(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw = {**cnf, **kw}
        if "maximum" in kw: self._maximum = float(kw["maximum"] or 100.0)
        if "value" in kw: self._value = float(kw["value"] or 0.0)
        return super().config(**kw)
    configure = config

    def _spec(self, kind=None):
        d = super()._spec("progressbar")
        var = self._opts.get("variable")
        d["value"] = float(var.get()) if hasattr(var, "get") else self._value
        d["maximum"] = self._maximum
        return d


class TtkNotebook(_TtkWidgetMixin, Frame):
    _ttk_style = "TNotebook"; _ttk_kind = "notebook"
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._tabs = []  # [{"wid": id, "text": str}]
        self._active_tab = None
        self._tab_select_cmd = _cmd(self._on_tab_click)

    def _on_tab_click(self, tab_wid):
        self._active_tab = int(tab_wid)
        self.event_generate("<<NotebookTabChanged>>")
        _flush_widgets()

    def add(self, child, **kw):
        wid = getattr(child, "_id", None)
        if wid is None: return
        text = str(kw.get("text", f"تبويب {len(self._tabs) + 1}"))
        self._tabs = [t for t in self._tabs if t["wid"] != wid]
        self._tabs.append({"wid": wid, "text": text})
        if self._active_tab is None:
            self._active_tab = wid
        child._pack = {"fill": "both", "expand": True}
        _flush_widgets()

    def insert(self, pos, child, **kw):
        self.add(child, **kw)

    def select(self, tab_id=None):
        if tab_id is None:
            return str(self._active_tab or "")
        wid = getattr(tab_id, "_id", None)
        if wid is None and isinstance(tab_id, int) and 0 <= tab_id < len(self._tabs):
            wid = self._tabs[tab_id]["wid"]
        if wid is not None:
            self._active_tab = wid
            _flush_widgets()
        return str(self._active_tab or "")

    def tab(self, tab_id, option=None, **kw):
        wid = getattr(tab_id, "_id", None)
        if wid is None and isinstance(tab_id, int) and 0 <= tab_id < len(self._tabs):
            wid = self._tabs[tab_id]["wid"]
        for t in self._tabs:
            if t["wid"] == wid:
                if "text" in kw: t["text"] = str(kw["text"])
                return t.get(option, "") if option else dict(t)
        return ""

    def tabs(self):
        return tuple(str(t["wid"]) for t in self._tabs)

    def index(self, tab_id):
        if str(tab_id) == "end": return len(self._tabs)
        wid = getattr(tab_id, "_id", tab_id)
        for i, t in enumerate(self._tabs):
            if str(t["wid"]) == str(wid): return i
        return 0

    def forget(self, tab_id):
        wid = getattr(tab_id, "_id", tab_id)
        self._tabs = [t for t in self._tabs if str(t["wid"]) != str(wid)]
        _flush_widgets()

    def _spec(self, kind=None):
        d = super()._spec("notebook")
        d["tabs"] = list(self._tabs)
        d["activeTab"] = self._active_tab
        d["_tab_cmd"] = self._tab_select_cmd
        return d


class TtkTreeview(_TtkWidgetMixin, _Misc):
    _ttk_style = "Treeview"; _ttk_kind = "treeview"
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self._columns = list(kw.get("columns", ()) or ())
        self._headings = {}  # col -> text
        self._col_meta = {}
        self._rows = []      # [{"iid": str, "parent": str, "text": str, "values": [...]}]
        self._selection = []
        self._select_cmd = _cmd(self._on_row_select)
        _VALUE_ONLY_REFS.add(self._select_cmd)

    def _on_row_select(self, iid):
        self._selection = [str(iid)]
        self.event_generate("<<TreeviewSelect>>")

    def heading(self, column, option=None, **kw):
        col = str(column)
        if not kw and option is None:
            return {"text": self._headings.get(col, col)}
        if not kw and option is not None:
            if option == "text":
                return self._headings.get(col, col)
            return ""
        if "text" in kw:
            self._headings[col] = str(kw["text"])
        _flush_widgets()

    def column(self, column, option=None, **kw):
        col = str(column)
        if kw:
            self._col_meta.setdefault(col, {}).update(kw)
        if option is not None and not kw:
            return self._col_meta.get(col, {}).get(option, "")
        return dict(self._col_meta.get(col, {}))

    def insert(self, parent, index, iid=None, **kw):
        rid = str(iid) if iid is not None else f"I{_new_id():04X}"
        rec = {
            "iid": rid,
            "parent": str(parent or ""),
            "text": str(kw.get("text", "")),
            "values": [str(v) for v in (kw.get("values") or ())],
        }
        self._rows = [r for r in self._rows if r["iid"] != rid]
        if str(index).lower() == "end":
            self._rows.append(rec)
        else:
            self._rows.insert(max(0, int(index)), rec)
        _flush_widgets()
        return rid

    def delete(self, *items):
        drop = {str(x) for x in items}
        # احذف الأبناء المتفرعين من العناصر المحذوفة كما في Tk الحقيقي
        changed = True
        while changed:
            changed = False
            for r in self._rows:
                if r["parent"] in drop and r["iid"] not in drop:
                    drop.add(r["iid"])
                    changed = True
        self._rows = [r for r in self._rows if r["iid"] not in drop]
        self._selection = [s for s in self._selection if s not in drop]
        _flush_widgets()

    def get_children(self, item=""):
        p = str(item or "")
        return tuple(r["iid"] for r in self._rows if r["parent"] == p)

    def exists(self, item):
        return any(r["iid"] == str(item) for r in self._rows)

    def set(self, item, column=None, value=None):
        for r in self._rows:
            if r["iid"] == str(item):
                if column is None:
                    return {c: (r["values"][i] if i < len(r["values"]) else "") for i, c in enumerate(self._columns)}
                idx = self._columns.index(column) if column in self._columns else 0
                while len(r["values"]) <= idx:
                    r["values"].append("")
                if value is None:
                    return r["values"][idx]
                r["values"][idx] = str(value)
                _flush_widgets()
                return None
        return {} if column is None else ""

    def item(self, item, option=None, **kw):
        for r in self._rows:
            if r["iid"] == str(item):
                if "text" in kw: r["text"] = str(kw["text"])
                if "values" in kw: r["values"] = [str(v) for v in kw["values"]]
                if kw: _flush_widgets()
                return dict(r)
        return {}

    def selection(self): return tuple(self._selection)
    def selection_set(self, items):
        self._selection = [str(items)] if isinstance(items, str) else [str(x) for x in items]
    def focus(self, item=None):
        if item is not None: self._selection = [str(item)]
        return self._selection[0] if self._selection else ""
    def tag_configure(self, tagname, **kw): pass
    def yview(self, *a): return (0.0, 1.0)
    def xview(self, *a): return (0.0, 1.0)

    def _spec(self, kind=None):
        d = super()._spec("treeview")
        show_opt = str(self._opts.get("show", "tree headings"))
        show_tree = "tree" in show_opt
        cols = (["#0"] if show_tree else []) + list(self._columns)
        headers = [self._headings.get(c, "" if c == "#0" else c) for c in cols]
        rows = []
        for r in self._rows[:200]:
            vals = ([r["text"]] if show_tree else []) + list(r["values"])
            rows.append({"iid": r["iid"], "vals": vals})
        d["columns"] = cols
        d["headers"] = headers
        d["rows"] = rows
        d["selection"] = list(self._selection)
        d["_set"] = self._select_cmd
        return d


class ScrolledText(Text):
    def __init__(self, master=None, **kw):
        self.frame = Frame(master)
        super().__init__(self.frame, **kw)
        self.vbar = Scrollbar(self.frame)
        self.pack(fill="both", expand=True)
    def pack(self, **kw): self.frame.pack(**kw); super().pack(fill="both", expand=True)
    def grid(self, **kw): self.frame.grid(**kw); super().pack(fill="both", expand=True)
    def place(self, **kw): self.frame.place(**kw); super().pack(fill="both", expand=True)


class Event:
    """حدث tkinter (tkinter.Event) — يُستخدم في التلميحات النوعية والمعالجات."""

    def __init__(self, **kw):
        self.serial = kw.get("serial", 0)
        self.num = kw.get("num", 0)
        self.focus = kw.get("focus", 0)
        self.height = kw.get("height", 0)
        self.width = kw.get("width", 0)
        self.keycode = kw.get("keycode", 0)
        self.state = kw.get("state", 0)
        self.time = kw.get("time", 0)
        self.type = kw.get("type", "")
        self.widget = kw.get("widget", None)
        self.x = kw.get("x", 0)
        self.y = kw.get("y", 0)
        self.x_root = kw.get("x_root", 0)
        self.y_root = kw.get("y_root", 0)
        self.char = kw.get("char", "")
        self.keysym = kw.get("keysym", "")
        self.keysym_num = kw.get("keysym_num", 0)
        self.delta = kw.get("delta", 0)

    def __repr__(self):
        return f"<Event {self.type} keysym={self.keysym!r} x={self.x} y={self.y}>"


class EventType:
    """أنواع الأحداث كما في tkinter.EventType (قيم نصية مطابقة)."""
    KeyPress = Key = "2"
    KeyRelease = "3"
    ButtonPress = Button = "4"
    ButtonRelease = "5"
    Motion = "6"
    Enter = "7"
    Leave = "8"
    FocusIn = "9"
    FocusOut = "10"
    Keymap = "11"
    Expose = "12"
    GraphicsExpose = "13"
    NoExpose = "14"
    Visibility = "15"
    Create = "16"
    Destroy = "17"
    Activate = "18"
    Deactivate = "19"
    Map = "20"
    Unmap = "21"
    MapRequest = "22"
    Reparent = "23"
    Configure = "24"
    ConfigureRequest = "25"
    Gravity = "26"
    ResizeRequest = "27"
    Circulate = "28"
    CirculateRequest = "29"
    Property = "30"
    SelectionClear = "31"
    SelectionRequest = "32"
    Selection = "33"
    Colormap = "34"
    VirtualEvent = "36"
    MouseWheel = "38"


# ────────────────────────── التثبيت ──────────────────────────
def install():
    """حقن tkinter و turtle في sys.modules."""
    tk = types.ModuleType("tkinter")
    tk.__pyra_shim__ = True
    exports = {
        "Tk": Tk, "TK": Tk, "Toplevel": Toplevel, "Canvas": Canvas, "Button": Button, "Label": Label,
        "Entry": Entry, "Text": Text, "Frame": Frame, "LabelFrame": LabelFrame,
        "Message": Message, "Spinbox": Spinbox, "Menu": Menu, "PanedWindow": PanedWindow,
        "Checkbutton": Checkbutton, "Radiobutton": Radiobutton, "Scale": Scale,
        "Listbox": Listbox, "Scrollbar": Scrollbar, "Variable": Variable, "StringVar": StringVar,
        "IntVar": IntVar, "DoubleVar": DoubleVar, "BooleanVar": BooleanVar,
        "PhotoImage": PhotoImage, "BitmapImage": PhotoImage, "TclError": Exception,
        "Event": Event, "EventType": EventType,
        "Misc": _Misc, "Widget": _Misc, "BaseWidget": _Misc,
        "Pack": _Misc, "Place": _Misc, "Grid": _Misc, "Wm": _Misc,
        "W": "w", "E": "e", "N": "n", "S": "s", "NW": "nw", "NE": "ne", "SW": "sw", "SE": "se",
        "NSEW": "nsew", "EW": "ew", "NS": "ns",
        "LEFT": "left", "RIGHT": "right", "TOP": "top", "BOTTOM": "bottom", "CENTER": "center",
        "END": "end", "INSERT": "insert", "CURRENT": "current",
        "VERTICAL": "vertical", "HORIZONTAL": "horizontal",
        "DISABLED": "disabled", "NORMAL": "normal", "ACTIVE": "active", "HIDDEN": "hidden",
        "READONLY": "readonly", "BROWSE": "browse", "SINGLE": "single",
        "MULTIPLE": "multiple", "EXTENDED": "extended",
        "WORD": "word", "CHAR": "char", "NONE": "none",
        "BOTH": "both", "X": "x", "Y": "y", "YES": True, "NO": False,
        "TRUE": True, "FALSE": False, "RAISED": "raised", "SUNKEN": "sunken",
        "FLAT": "flat", "RIDGE": "ridge", "GROOVE": "groove", "SOLID": "solid",
        "PIESLICE": "pieslice", "CHORD": "chord", "ARC": "arc",
        "compat_matrix": compat_matrix,
        "get_compat_warnings": get_compat_warnings,
    }
    for k, v in exports.items():
        setattr(tk, k, v)
    tk.__getattr__ = lambda attr: (_NoopProxy("tkinter", attr) if not (attr.startswith("__") and attr.endswith("__")) else (_ for _ in ()).throw(AttributeError(attr)))

    # ── tkinter كحزمة: from tkinter.constants import * ولغات الاستيراد الفرعية ──
    tk.__path__ = []
    tk.__package__ = "tkinter"
    tk.TkVersion = 8.6
    tk.TclVersion = 8.6
    consts = types.ModuleType("tkinter.constants")
    for k, v in exports.items():
        if isinstance(v, (str, bool, int, float)) or v is None:
            setattr(consts, k, v)
    for k, v in _TK_EXTRA_CONSTS.items():
        if not hasattr(consts, k):
            setattr(consts, k, v)
    try:
        consts.__all__ = [k for k in dir(consts) if k.isupper()]
    except Exception:
        pass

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
                buttons.append({"label": label, "ref": ref, "default": len(buttons) == default_index})
            cancel_ref = None
            for label, value in choices:
                if label == "Cancel" or value is None:
                    cancel_ref = refs[choices.index((label, value))]
                    break
            if cancel_ref is None:
                cancel_ref = refs[default_index]
            _emit({"type": "msgbox", "level": fn_name,
                   "title": str(title or ""), "message": str(message or ""),
                   "buttons": buttons, "cancel_ref": cancel_ref})
            _ui_loop(until=done, flush_initial=False)
            with _STATE_LOCK:
                for ref in refs:
                    _refs.pop(ref, None)
            return result[0] if done.is_set() else (False if fn_name in ("askyesno", "askokcancel", "askretrycancel") else None)
        return f
    for f in ["showinfo", "showwarning", "showerror", "askyesno", "askokcancel",
              "askquestion", "askyesnocancel", "askretrycancel"]:
        setattr(mb, f, _dialog(f))
    tk.messagebox = mb

    def _prompt_dialog(kind, title="", prompt="", initial="", cast=str, **k):
        ev = os.environ.get("PYRA_UI_EVENTS", "")
        if not ev:
            if kind == "color":
                hx = str(initial or "#000000").strip()
                if len(hx) == 7 and hx.startswith("#"):
                    try:
                        return ((int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)), hx)
                    except Exception:
                        pass
                return ((0, 0, 0), hx or "#000000")
            try:
                return cast(initial) if initial != "" else None
            except Exception:
                return None
        done = threading.Event()
        result = [None]
        def submit(val):
            if val is None:
                result[0] = None
            elif kind == "color":
                hx = str(val).strip()
                if len(hx) == 7 and hx.startswith("#"):
                    result[0] = ((int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)), hx)
                else:
                    result[0] = ((0, 0, 0), hx or "#000000")
            else:
                try:
                    result[0] = cast(val)
                except Exception:
                    result[0] = None
            done.set()
        submit_ref = _cmd(submit)
        cancel_ref = _cmd(lambda: submit(None))
        _emit({
            "type": "promptbox",
            "kind": kind,
            "title": str(title or ""),
            "message": str(prompt or ""),
            "initial": str(initial if initial is not None else ""),
            "submit_ref": submit_ref,
            "cancel_ref": cancel_ref,
        })
        _ui_loop(until=done, flush_initial=False)
        with _STATE_LOCK:
            _refs.pop(submit_ref, None)
            _refs.pop(cancel_ref, None)
        if not done.is_set():
            return (None, None) if kind == "color" else None
        return result[0] if result[0] is not None else ((None, None) if kind == "color" else None)

    sd = types.ModuleType("tkinter.simpledialog")
    sd.askstring = lambda title="", prompt="", **k: _prompt_dialog("string", title, prompt, k.get("initialvalue", ""), str, **k)
    sd.askinteger = lambda title="", prompt="", **k: _prompt_dialog("integer", title, prompt, k.get("initialvalue", ""), int, **k)
    sd.askfloat = lambda title="", prompt="", **k: _prompt_dialog("float", title, prompt, k.get("initialvalue", ""), float, **k)
    sd.Dialog = Frame
    tk.simpledialog = sd

    cc = types.ModuleType("tkinter.colorchooser")
    cc.askcolor = lambda color=None, **k: _prompt_dialog("color", k.get("title", "اختر لونًا"), "اختر اللون المطلوب:", color or "#3B82F6")
    tk.colorchooser = cc

    fd = types.ModuleType("tkinter.filedialog")
    def _fd_stub(fn_name):
        def f(*a, **k):
            _warn_once("tkinter.filedialog", fn_name, "مربع اختيار الملفات على سطح المكتب غير مدعوم على أندرويد — استخدم مسارًا داخل مجلد المشروع")
            return [] if "names" in fn_name else ""
        return f
    for fn_name in ("askopenfilename", "askopenfilenames", "asksaveasfilename", "askdirectory"):
        setattr(fd, fn_name, _fd_stub(fn_name))
    tk.filedialog = fd

    tt = types.ModuleType("tkinter.ttk")
    for name, base in [("Button", TtkButton), ("Label", TtkLabel), ("Entry", TtkEntry),
                       ("Frame", TtkFrame), ("Combobox", TtkCombobox), ("Notebook", TtkNotebook),
                       ("Progressbar", TtkProgressbar), ("Treeview", TtkTreeview),
                       ("Scrollbar", TtkScrollbar), ("Separator", TtkSeparator),
                       ("Spinbox", TtkSpinbox), ("PanedWindow", PanedWindow),
                       ("Checkbutton", TtkCheckbutton), ("Radiobutton", TtkRadiobutton),
                       ("Scale", TtkScale), ("LabelFrame", TtkLabelFrame), ("Labelframe", TtkLabelFrame)]:
        setattr(tt, name, base)
    tt.Style = TtkStyle
    tt.__getattr__ = lambda attr: (_NoopProxy("tkinter.ttk", attr) if not (attr.startswith("__") and attr.endswith("__")) else (_ for _ in ()).throw(AttributeError(attr)))
    tk.ttk = tt

    fnt = types.ModuleType("tkinter.font")
    fnt.Font = TkFont
    fnt.NORMAL = "normal"; fnt.BOLD = "bold"; fnt.ROMAN = "roman"; fnt.ITALIC = "italic"
    fnt.nametofont = lambda name, root=None: TkFont(family="Arial", size=11)
    fnt.families = lambda root=None: ("Arial", "Cairo", "Amiri", "Courier New", "Times New Roman")
    fnt.names = lambda root=None: ("TkDefaultFont", "TkTextFont", "TkFixedFont")
    tk.font = fnt

    st_mod = types.ModuleType("tkinter.scrolledtext")
    st_mod.ScrolledText = ScrolledText
    tk.scrolledtext = st_mod

    turbo = types.ModuleType("turtle")
    turbo.__pyra_shim__ = True
    turbo.Turtle = Turtle
    turbo.RawTurtle = Turtle
    turbo.RawPen = Turtle
    turbo.Pen = Turtle
    turbo.Screen = Screen
    turbo.TurtleScreen = TurtleScreen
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
    sys.modules["tkinter.constants"] = consts
    sys.modules["tkinter.messagebox"] = mb
    sys.modules["tkinter.simpledialog"] = sd
    sys.modules["tkinter.colorchooser"] = cc
    sys.modules["tkinter.filedialog"] = fd
    sys.modules["tkinter.ttk"] = tt
    sys.modules["tkinter.font"] = fnt
    sys.modules["tkinter.scrolledtext"] = st_mod
    sys.modules["turtle"] = turbo
    sys.modules["Tkinter"] = tk
    # اربط الوحدات الفرعية كسمات أيضًا (tkinter.font.Font عبر السلاسل)
    tk.constants = consts
    tk.messagebox = mb
    tk.simpledialog = sd
    tk.colorchooser = cc
    tk.filedialog = fd
    tk.ttk = tt
    tk.font = fnt
    tk.scrolledtext = st_mod
    # حامل تسامحي لأي وحدة فرعية أخرى (tkinter.dnd, tkinter.commondialog ...)
    if not any(isinstance(f, _TkSubmoduleFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _TkSubmoduleFinder())

    if not _ATEXIT_REGISTERED[0]:
        _ATEXIT_REGISTERED[0] = True
        import atexit
        atexit.register(_final_flush)


_ATEXIT_REGISTERED = [False]
_final_flushed = [False]


def _final_flush():
    if _final_flushed[0]:
        return
    _final_flushed[0] = True
    try:
        _flush_turtle_now()
    except Exception:
        pass


def _flush_turtle_now():
    if _TURTLES or _DEFAULT_SCREEN[0] is not None:
        _flush_turtle()
    if _ROOTS:
        _flush_widgets(force=True)


def reset():
    """تصفير الحالة بين تشغيلين — ضروري في أندرويد المدمج (مفسّر واحد دائم)."""
    global _TTK_THEME, _WIDGET_BATCH_DEPTH, _WIDGET_FLUSH_DIRTY
    with _STATE_LOCK:
        _WIDGET_BATCH_DEPTH = 0
        _WIDGET_FLUSH_DIRTY = False
        _TTK_STYLES.clear()
        _TTK_THEME = "default"
        _refs.clear()
        _VALUE_ONLY_REFS.clear()
        _WARNED_MISSING.clear()
        _WARN_LOG.clear()
        _OPTIONS_DB.clear()
        _WIDGET_BY_ID.clear()
        _EVENTS_VIRTUAL.clear()
        _CLASS_BINDS.clear()
        _ALL_BINDS.clear()
        _CLIPBOARD[0] = ""
        _next[0] = 0
        del _TURTLES[:]
        del _CLICK_BINDS[:]
        del _KEY_BINDS[:]
        _DEFAULT_SCREEN[0] = None
        del _ROOTS[:]
        _DEFAULT_ROOT[0] = None
        _closed.clear()
        del _AFTER_JOBS[:]
        _CANCELLED_AFTER.clear()
        _AFTER_NEXT[0] = 1
        _SCREEN_TRACER[0] = 1
        _SCREEN_DELAY_MS[0] = None
        _ANIM_BUDGET[0] = 180.0
        _DRAW_COUNT[0] = 0
        _LAST_FLUSH[0] = 0.0
        _final_flushed[0] = False


def call_ref(cid, args):
    """طلب استدعاء دالة مسجّلة من الواجهة (نقر زر مثلًا)."""
    ev = os.environ.get("PYRA_UI_EVENTS", "")
    if ev:
        try:
            with open(ev, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ref": cid, "args": list(args or [])}) + "\n")
            return {"ok": True, "queued": True}
        except Exception:
            pass
    with _STATE_LOCK:
        fn = _refs.get(cid)
    if fn is None:
        return {"ok": False}
    try:
        fn(*(args or []))
        _flush_turtle()
        _flush_widgets(force=True)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
