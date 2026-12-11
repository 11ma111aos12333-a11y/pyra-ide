"""
Pyra — وضع النافذة الحقيقية (Real Tk window mode).

يشغّل نافذة Tk حقيقية على شاشة Xvfb وهمية فيعمل tkinter و turtle الأصليان.
الخادم يلتقط النافذة صورًا (ImageMagick + قصّ) بينما نرسل النقرات والكتابة
عبر ملف الإدخال مباشرة إلى Tk عبر event_generate (أدق من xdotool).

بروتوكول:
  • عنوان النافذة: "Pyra App  [READY]"
  • ملف الإدخال (PYRA_INPUT_FILE) JSON سطرًا لكل أمر:
      {"type":"click","x":..,"y":..,"button":1}
      {"type":"type","text":"..."} / {"type":"key","key":"Return"}
  • دعم العربية: يمرَّر أي نص عربي عبر python-bidi ليظهر صحيحًا داخل Tk على Linux.

التشغيل: python -u shim_tk_window.py app.py
"""

import builtins
import json
import os
import re
import sys

READY_TITLE = "Pyra App  [READY]"
_input_file = os.environ.get("PYRA_INPUT_FILE", "")
_read_pos = [0]

# ── دعم العربية في Tk على Linux ──
# Tk يرسم العربية دون تشكيل؛ التحويل بـ python-bidi يجعلها تُعرض صحيحة.
try:
    from bidi.algorithm import get_display as _bidi
except Exception:
    _bidi = None

_RTL = re.compile("[\u0590-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_cache = {}


def rtl(s):
    if not isinstance(s, str) or _bidi is None or not _RTL.search(s):
        return s
    if s in _cache:
        return _cache[s]
    try:
        out = _bidi(s)
    except Exception:
        out = s
    if len(_cache) < 5000:
        _cache[s] = out
    return out


def _fix_widget_texts(root):
    try:
        stack = [root]
        while stack:
            w = stack.pop()
            try:
                stack.extend(w.winfo_children())
            except Exception:
                continue
            for opt in ("text", "label", "title"):
                try:
                    v = w.cget(opt)
                except Exception:
                    continue
                if isinstance(v, str) and v and _RTL.search(v):
                    # تجنب إعادة التحويل لو كان النص معالجًا مسبقًا
                    try:
                        w.configure(**{opt: v})
                    except Exception:
                        pass
    except Exception:
        pass


def _install_rtl(tk):
    """يغلّف configure بحيث يُحوَّل أي نص عربي تلقائيًا عند ضبطه."""
    if getattr(tk, "_pyra_rtl", False):
        return

    def wrap_conf(cls):
        oc = getattr(cls, "configure", None)
        if oc is None:
            return

        def wrapped(self, cnf=None, **kw):
            for k in ("text", "label", "title"):
                if k in kw and isinstance(kw[k], str):
                    if not getattr(self, "_pyra_done_" + k, False):
                        kw[k] = rtl(kw[k])
            return oc(self, cnf, **kw)

        cls.configure = wrapped
        cls.config = wrapped

    for name in ("Label", "Button", "Checkbutton", "Radiobutton", "Message",
                 "LabelFrame", "Toplevel", "Tk", "Entry"):
        c = getattr(tk, name, None)
        if c is not None:
            try:
                wrap_conf(c)
            except Exception:
                pass
    tk._pyra_rtl = True


# ── خطاف الاستيراد ──
_orig_import = builtins.__import__
_orig_tk_cls = [None]
_patched = [False]


def _patch(tk_mod):
    if _patched[0] or not hasattr(tk_mod, "Tk"):
        return
    _orig_tk_cls[0] = tk_mod.Tk
    init0 = tk_mod.Tk.__init__

    def _init(self, *a, **k):
        init0(self, *a, **k)
        try:
            self.title(READY_TITLE)
            self.deiconify()
            self.lift()
            self.update_idletasks()
            if _bidi is not None:
                for delay in (120, 450, 1000, 1800, 3000):
                    try:
                        self.after(delay, lambda: _fix_widget_texts(self))
                    except Exception:
                        pass
            self._pyra_poll()
        except Exception:
            pass

    def _pyra_poll(self):
        try:
            _process_input(self)
        except Exception:
            pass
        try:
            self.after(90, self._pyra_poll)
        except Exception:
            pass

    tk_mod.Tk.__init__ = _init
    tk_mod.Tk._pyra_poll = _pyra_poll
    tk_mod.Tkinter = tk_mod.Tk
    _patched[0] = True


def _my_import(name, *args, **kwargs):
    mod = _orig_import(name, *args, **kwargs)
    try:
        if name == "tkinter" or name.startswith("tkinter."):
            tk = sys.modules.get("tkinter")
            if tk is not None:
                _patch(tk)
                _install_rtl(tk)
    except Exception:
        pass
    return mod


builtins.__import__ = _my_import


# ── إدخال الأوامر ──
def _process_input(win):
    if not _input_file or not os.path.exists(_input_file):
        return
    try:
        size = os.path.getsize(_input_file)
        if size <= _read_pos[0]:
            return
        with open(_input_file, "r", encoding="utf-8") as f:
            f.seek(_read_pos[0])
            data = f.read()
            _read_pos[0] = f.tell()
    except Exception:
        return
    for line in data.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            _run_cmd(win, json.loads(line))
        except Exception:
            pass


def _widget_at(root, x, y):
    """الودج الأعمق عند نقطة شاشة معينة."""
    best = None

    def walk(w):
        nonlocal best
        for child in w.winfo_children():
            try:
                cx, cy = child.winfo_rootx(), child.winfo_rooty()
                cw, ch = child.winfo_width(), child.winfo_height()
            except Exception:
                continue
            if cx <= x < cx + cw and cy <= y < cy + ch:
                best = child
                walk(child)

    try:
        walk(root)
    except Exception:
        pass
    return best or root


def _run_cmd(win, cmd):
    t = cmd.get("type")
    try:
        sx, sy = int(cmd.get("x", 0)), int(cmd.get("y", 0))
        wn = _widget_at(win, sx, sy)
        if t == "click":
            x = sx - wn.winfo_rootx()
            y = sy - wn.winfo_rooty()
            b = int(cmd.get("button", 1))
            wn.focus_force()
            # الأزرار/القوائم: الاستدعاء المباشر هو الطريقة الموثوقة (event_generate
            # لا يفعّل أوامر Tk الداخلية على Linux). غيرها: أحداث عادية.
            cls = ""
            try:
                cls = wn.winfo_class()
            except Exception:
                pass
            if cls in ("Button", "TButton", "Checkbutton", "TCheckbutton",
                       "Radiobutton", "TRadiobutton", "Menubutton"):
                try:
                    wn.invoke()
                except Exception:
                    wn.event_generate("<Button-%d>" % b, x=x, y=y)
                    wn.event_generate("<ButtonRelease-%d>" % b, x=x, y=y)
            elif cls == "Listbox":
                try:
                    idx = wn.nearest(y)
                    wn.selection_clear(0, "end")
                    wn.selection_set(idx)
                    wn.see(idx)
                    wn.event_generate("<<ListboxSelect>>")
                except Exception:
                    pass
            else:
                wn.event_generate("<Motion>", x=x, y=y)
                wn.event_generate("<Button-%d>" % b, x=x, y=y)
                wn.event_generate("<ButtonRelease-%d>" % b, x=x, y=y)
        elif t == "type":
            wn.focus_force()
            for ch in str(cmd.get("text", "")):
                if ch == "\n":
                    wn.event_generate("<Return>")
                elif ch == "\t":
                    wn.event_generate("<Tab>")
                elif ch == " ":
                    wn.event_generate("<space>")
                else:
                    wn.event_generate("<Key>", keysym=ch)
        elif t == "key":
            wn.focus_force()
            wn.event_generate("<%s>" % cmd.get("key", "Return"))
        elif t == "motion":
            wn.event_generate("<Motion>", x=sx - wn.winfo_rootx(), y=sy - wn.winfo_rooty())
    except Exception:
        pass


def run(user_code, filename="<app>"):
    import tkinter  # noqa
    _patch(sys.modules["tkinter"])
    _install_rtl(sys.modules["tkinter"])

    g = {"__name__": "__main__", "__file__": filename}
    exec(compile(user_code, filename, "exec"), g)

    root = getattr(sys.modules["tkinter"], "_default_root", None)
    if root is not None:
        try:
            root.mainloop()
        except Exception:
            pass


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "app.py"
    with open(path, "r", encoding="utf-8") as f:
        code = f.read()
    run(code, path)
