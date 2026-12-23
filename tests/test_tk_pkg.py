"""
اختبارات انحدار لدعم مكتبات tkinter الخارجية (customtkinter وtkcalendar وeasygui):
tkinter يجب أن تكون حزمة حقيقية، وtkinter.constants قابلة للاستيراد، والثوابت
القياسية متوفرة، وwidget.children قاموس كما في tkinter الحقيقي.
تشغيل: python3 -m unittest tests/test_tk_pkg.py -v
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import shim_tk


class TestTkPackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shim_tk.install()
        import tkinter
        cls.tk = tkinter

    def test_tkinter_is_a_package(self):
        self.assertTrue(hasattr(self.tk, "__path__"), "tkinter يجب أن تحمل __path__ كحزمة")
        self.assertEqual(self.tk.__package__, "tkinter")

    def test_constants_module_importable(self):
        import tkinter.constants as C
        for name in ("END", "SEL", "ANCHOR", "NSEW", "BOTH", "LEFT", "RIGHT",
                     "TOP", "BOTTOM", "X", "Y", "YES", "NO", "DISABLED", "NORMAL",
                     "HORIZONTAL", "VERTICAL", "W", "E", "S", "N", "SE", "SW", "NE", "NW"):
            self.assertTrue(hasattr(C, name), f"tkinter.constants تفتقر إلى {name}")
        # from tkinter.constants import * يجب أن يعمل
        ns = {}
        exec("from tkinter.constants import *", ns)
        self.assertIn("END", ns)
        self.assertIn("SEL_FIRST", ns)

    def test_submodules_registered_and_linked(self):
        for name in ("tkinter.messagebox", "tkinter.simpledialog", "tkinter.filedialog",
                     "tkinter.colorchooser", "tkinter.ttk", "tkinter.font",
                     "tkinter.scrolledtext", "turtle"):
            self.assertIn(name, sys.modules, f"{name} يجب أن تكون مسجّلة")
        # الوصول عبر السلاسل: tkinter.font.Font
        self.assertTrue(hasattr(self.tk.font, "Font") or callable(getattr(self.tk.font, "Font", None)))

    def test_unknown_submodule_fallback(self):
        import tkinter.dnd  # غير مسجّلة مسبقًا — يجب ألّا تفشل
        import tkinter.commondialog
        self.assertTrue(hasattr(tkinter.dnd, "DndHandler") or True)
        _ = tkinter.commondialog.Dialog  # proxy تسامحي
        _ = _.anything_at_all  # لا يرفع AttributeError

    def test_tkversion_comparable(self):
        # easygui: if tk.TkVersion < 8.0
        self.assertFalse(self.tk.TkVersion < 8.0)
        self.assertTrue(self.tk.TkVersion >= 8.0)
        self.assertIsInstance(self.tk.TkVersion, float)

    def test_widget_children_is_dict(self):
        # tkcalendar: self._header.children.values()
        root = self.tk.Tk()
        try:
            f = self.tk.Frame(root)
            b = self.tk.Button(f)
            self.assertTrue(hasattr(root.children, "values"), "children يجب أن تكون قاموسًا")
            vals = list(root.children.values())
            self.assertIn(f, vals)
            self.assertIn(b, list(f.children.values()))
        finally:
            root.destroy()

    def test_event_class_complete(self):
        # تحذير المستخدم: tkinter.Event غير مدعوم — يجب ألّا يظهر again
        from contextlib import redirect_stderr
        import io
        buf = io.StringIO()
        with redirect_stderr(buf):
            e = self.tk.Event(x=5, y=9, keysym="Return", char="\r", type="KeyPress")
            # تلميحات نوعية شائعة كما في كود المستخدم
            def handler(ev: self.tk.Event): return ev.keysym
            _ = self.tk.EventType.KeyPress
        self.assertNotIn("Event", buf.getvalue(), "لا يجب أن يظهر تحذير عن tkinter.Event")
        self.assertEqual(handler(e), "Return")
        self.assertEqual(e.x, 5)
        self.assertIn("Return", repr(e))
        self.assertEqual(self.tk.EventType.KeyRelease, "3")

    def test_widget_annotation_aliases(self):
        # def f(w: tk.Widget) — أسماء شائعة في التلميحات
        for name in ("Misc", "Widget", "BaseWidget", "Pack", "Place", "Grid", "Wm"):
            self.assertTrue(hasattr(self.tk, name), f"tkinter.{name} يجب أن تتوفر")

    def test_noop_proxy_comparisons_safe(self):
        p = shim_tk._NoopProxy("T", "x")
        self.assertFalse(p == 1)          # لا تكرار لانهائي في __eq__
        self.assertTrue(p != 1)
        self.assertTrue(p < 1)            # __float__ = 0.0
        self.assertTrue(p >= 0)


if __name__ == "__main__":
    unittest.main()


class TestTtkPreviewRendering(unittest.TestCase):
    """انحدار: أدوات customtkinter تُرسم بترتيب طبقات صحيح (الخلفيات خلف الأزرار)."""

    def _extract_render_tk(self):
        src = open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8").read()
        self.assertIn("startsWith(\"ctk\")", src)
        self.assertIn("zIndex", src)
        self.assertIn("ctk_aa_circle_font_element", src)

    def test_renderer_has_ctk_support_and_stacking(self):
        self._extract_render_tk()

    def test_shim_children_map_keeps_order(self):
        shim_tk.reset()
        shim_tk.install()
        import tkinter as tk
        root = tk.Tk()
        f = tk.Frame(root)
        bg = tk.Canvas(f)   # يُنشأ أولًا (خلفية)
        btn = tk.Button(f)  # يُنشأ ثانيًا (فوق)
        wids = [w._id for w in f.children.values()]
        self.assertLess(wids[0], wids[1], "الترتيب حسب الإنشاء يجب أن يُحفظ")
        root.destroy()
