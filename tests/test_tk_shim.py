"""
اختبارات الانحدار لطبقة توافق tkinter/ttk والمحلل الساكن pyra_tk_lint في PyMo IDE.
تشغيل: python3 -m unittest tests/test_tk_shim.py -v
"""

import ast
import io
import os
import queue
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import shim_tk
import pyra_tk_lint


class TestTkShimRegression(unittest.TestCase):
    def setUp(self):
        os.environ.pop("PYRA_TK_STRICT", None)
        os.environ.pop("PYRA_UI_EVENTS", None)
        shim_tk.reset()
        shim_tk.install()
        import tkinter as tk
        from tkinter import ttk, messagebox, simpledialog, colorchooser, filedialog, font, scrolledtext
        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox
        self.simpledialog = simpledialog
        self.colorchooser = colorchooser
        self.filedialog = filedialog
        self.font = font
        self.scrolledtext = scrolledtext

    def test_01_root_title_geometry_winfo(self):
        r = self.tk.Tk()
        r.title("تجربة")
        r.geometry("500x320")
        self.assertEqual(r.title(), "تجربة")
        self.assertEqual(r.winfo_width(), 500)
        self.assertEqual(r.winfo_height(), 320)

    def test_02_option_add_global_and_class(self):
        r = self.tk.Tk()
        r.option_add("*Font", ("Cairo", 12))
        r.option_add("*Label.foreground", "#FF0000")
        lbl = self.tk.Label(r, text="مرحبًا")
        spec = lbl._spec("label")
        self.assertEqual(spec["font"], ["Cairo", 12])
        self.assertEqual(spec["fg"], "#ff0000")

    def test_03_grid_row_col_configure_uniform_pad(self):
        r = self.tk.Tk()
        f = self.tk.Frame(r)
        f.columnconfigure(0, weight=2, minsize=100, uniform="g1", pad=4)
        f.rowconfigure((0, 1), weight=1)
        self.assertEqual(f.columnconfigure(0)["uniform"], "g1")
        self.assertEqual(f.rowconfigure(1)["weight"], 1)
        lbl = self.tk.Label(f, text="A")
        lbl.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self.assertEqual(f.grid_size(), (2, 1))
        self.assertEqual(len(f.grid_slaves(row=0)), 1)

    def test_04_pack_and_place_managers(self):
        r = self.tk.Tk()
        b1 = self.tk.Button(r, text="1")
        b1.pack(side="left", fill="x", expand=True)
        b2 = self.tk.Button(r, text="2")
        b2.place(relx=0.5, rely=0.5, anchor="center")
        self.assertEqual(len(r.pack_slaves()), 1)
        self.assertEqual(len(r.place_slaves()), 1)
        b1.pack_forget()
        self.assertTrue(b1.pack_info().get("_hidden"))

    def test_05_noop_proxy_lenient_mode_iterable_safe(self):
        r = self.tk.Tk()
        buf = io.StringIO()
        with redirect_stderr(buf):
            res = r.totally_missing_method("x")
            self.assertEqual(list(res), [])
            self.assertEqual(len(res), 0)
            self.assertEqual(int(res), 0)
            self.assertEqual(float(res), 0.0)
            self.assertFalse(bool(res))
            r.totally_missing_method("y")
        self.assertEqual(buf.getvalue().count("totally_missing_method"), 1)
        self.assertTrue(any("totally_missing_method" in w["key"] for w in shim_tk.get_compat_warnings()))

    def test_06_strict_mode_raises_attribute_error(self):
        os.environ["PYRA_TK_STRICT"] = "1"
        r = self.tk.Tk()
        with self.assertRaises(AttributeError):
            _ = r.definitely_missing_strict_attr

    def test_07_ttk_style_inheritance_and_theme_settings(self):
        r = self.tk.Tk()
        s = self.ttk.Style(r)
        s.theme_use("clam")
        s.configure(".", font=("Arial", 10))
        s.configure("TButton", padding=8, foreground="#112233")
        s.configure("Gold.TButton", background="#F59E0B")
        b = self.ttk.Button(r, text="ذهب", style="Gold.TButton")
        spec = b._spec()
        self.assertEqual(spec["background"], "#f59e0b")
        self.assertEqual(spec["foreground"], "#112233")
        self.assertEqual(spec["padding"], 8)
        self.assertEqual(spec["font"], ["Arial", 10])
        s.theme_settings("clam", {"TLabel": {"configure": {"foreground": "#00AA00"}}})
        self.assertEqual(s.lookup("TLabel", "foreground"), "#00AA00")

    def test_08_ttk_combobox_values_cget_current_set(self):
        r = self.tk.Tk()
        cb = self.ttk.Combobox(r, values=("24", "21", "18"))
        self.assertEqual(cb.cget("values"), ("24", "21", "18"))
        cb.current(1)
        self.assertEqual(cb.get(), "21")
        cb.set("18")
        self.assertEqual(cb.current(), 2)
        cb.configure(values=("A", "B"))
        self.assertEqual(cb.cget("values"), ("A", "B"))

    def test_09_spinbox_set_and_command(self):
        r = self.tk.Tk()
        called = []
        sp = self.tk.Spinbox(r, from_=1, to=10, command=lambda: called.append(sp.get()))
        sp.set(7)
        self.assertEqual(sp.get(), "7")
        self.assertEqual(called, ["7"])

    def test_10_entry_insert_delete_index_and_var(self):
        r = self.tk.Tk()
        v = self.tk.StringVar(value="abc")
        e = self.tk.Entry(r, textvariable=v)
        e.insert("end", "def")
        self.assertEqual(e.get(), "abcdef")
        self.assertEqual(v.get(), "abcdef")
        e.delete(1, 3)
        self.assertEqual(e.get(), "adef")

    def test_11_stringvar_trace_and_label_sync(self):
        r = self.tk.Tk()
        v = self.tk.StringVar(value="0")
        events = []
        tid = v.trace_add("write", lambda *a: events.append(v.get()))
        lbl = self.tk.Label(r, textvariable=v)
        v.set("42")
        self.assertEqual(lbl._spec("label")["text"], "42")
        self.assertEqual(events, ["42"])
        v.trace_remove("write", tid)
        v.set("99")
        self.assertEqual(events, ["42"])

    def test_12_listbox_delete_specific_index_fixed(self):
        r = self.tk.Tk()
        lb = self.tk.Listbox(r)
        lb.insert("end", "zero", "one", "two", "three", "four")
        lb.delete(3)
        self.assertEqual(lb.get(0, "end"), ("zero", "one", "two", "four"))
        lb.delete(1, 2)
        self.assertEqual(lb.get(0, "end"), ("zero", "four"))

    def test_13_listbox_listvariable_support(self):
        r = self.tk.Tk()
        lv = self.tk.Variable(value=("gold", "silver", "platinum"))
        lb = self.tk.Listbox(r, listvariable=lv)
        self.assertEqual(lb.size(), 3)
        self.assertEqual(lb.get(1), "silver")

    def test_14_text_index_search_replace_tags(self):
        r = self.tk.Tk()
        t = self.tk.Text(r)
        t.insert("1.0", "line1\nhello world\nline3")
        self.assertEqual(t.search("world", "1.0"), "2.6")
        self.assertEqual(t.index("end"), "3.5")
        t.tag_configure("hl", foreground="red")
        self.assertIn("hl", t.tag_names())
        t.replace("2.6", "2.11", "pymo")
        self.assertIn("hello pymo", t.get("1.0", "end"))

    def test_15_scrolledtext_grid_pack(self):
        r = self.tk.Tk()
        st = self.scrolledtext.ScrolledText(r)
        st.grid(row=0, column=0, sticky="nsew")
        st.insert("end", "ok")
        self.assertEqual(st.get("1.0", "end"), "ok")

    def test_16_canvas_shapes_dash_arrow_tags(self):
        r = self.tk.Tk()
        c = self.tk.Canvas(r, width=300, height=200)
        ln = c.create_line(0, 0, 100, 100, fill="gold", width=2, dash=(4, 2), arrow="last", tags="g1")
        rc = c.create_rectangle(10, 10, 50, 50, fill="blue", tags="g2")
        self.assertEqual(c.gettags(ln), ("g1",))
        self.assertEqual(c.itemcget(ln, "fill"), "#ffd700")
        c.itemconfig(rc, fill="")
        self.assertEqual(c.itemcget(rc, "fill"), "")
        spec = c._spec()
        self.assertEqual(spec["items"][0]["dash"], [4, 2])
        self.assertEqual(spec["items"][0]["arrow"], "last")

    def test_17_canvas_tag_raise_lower_z_order(self):
        r = self.tk.Tk()
        c = self.tk.Canvas(r)
        a = c.create_rectangle(0, 0, 10, 10, tags="a")
        b = c.create_rectangle(5, 5, 15, 15, tags="b")
        d = c.create_rectangle(10, 10, 20, 20, tags="d")
        c.tag_raise("a")
        self.assertEqual(c.find_all(), (b, d, a))
        c.tag_lower("a")
        self.assertEqual(c.find_all(), (a, b, d))
        self.assertEqual(c.find_above(a), (b,))
        self.assertEqual(c.find_below(d), (b,))

    def test_18_canvas_find_overlapping_enclosed_closest_scale(self):
        r = self.tk.Tk()
        c = self.tk.Canvas(r)
        i1 = c.create_rectangle(10, 10, 30, 30)
        i2 = c.create_rectangle(100, 100, 140, 140)
        self.assertEqual(c.find_overlapping(0, 0, 35, 35), (i1,))
        self.assertEqual(c.find_enclosed(90, 90, 150, 150), (i2,))
        self.assertEqual(c.find_closest(120, 120), (i2,))
        c.scale(i1, 0, 0, 2, 2)
        self.assertEqual(c.coords(i1), [20, 20, 60, 60])

    def test_19_canvas_move_coords_delete_tag_bind(self):
        r = self.tk.Tk()
        c = self.tk.Canvas(r)
        ov = c.create_oval(10, 10, 30, 30, tags="ball")
        c.move("ball", 5, 10)
        self.assertEqual(c.coords(ov), [15, 20, 35, 40])
        cid = c.tag_bind("ball", "<Button-1>", lambda e: None)
        self.assertTrue(cid)
        c.delete("ball")
        self.assertEqual(c.find_all(), ())

    def test_20_after_cancel_race_condition_fixed(self):
        r = self.tk.Tk()
        ran = []
        j_b = [None]
        def job_a():
            ran.append("A")
            r.after_cancel(j_b[0])
        def job_b():
            ran.append("B")
        r.after(0, job_a)
        j_b[0] = r.after(0, job_b)
        time.sleep(0.01)
        shim_tk._run_after_jobs()
        self.assertEqual(ran, ["A"])
        self.assertEqual(r.after_info(), ())

    def test_21_after_callback_exception_is_reported(self):
        r = self.tk.Tk()
        r.after(0, lambda: 1 / 0)
        time.sleep(0.01)
        buf = io.StringIO()
        with redirect_stderr(buf):
            shim_tk._run_after_jobs()
        self.assertIn("ZeroDivisionError", buf.getvalue())

    def test_22_notebook_tabs_add_select_forget(self):
        r = self.tk.Tk()
        nb = self.ttk.Notebook(r)
        f1 = self.ttk.Frame(nb)
        f2 = self.ttk.Frame(nb)
        nb.add(f1, text="الأول")
        nb.add(f2, text="الثاني")
        self.assertEqual(len(nb.tabs()), 2)
        nb.select(f2)
        self.assertEqual(nb.select(), str(f2._id))
        nb.forget(f1)
        self.assertEqual(len(nb.tabs()), 1)

    def test_23_treeview_heading_string_and_recursive_delete(self):
        r = self.tk.Tk()
        tv = self.ttk.Treeview(r, columns=("price",), show="tree headings")
        tv.heading("price", text="السعر")
        self.assertEqual(tv.heading("price", "text"), "السعر")
        p = tv.insert("", "end", iid="p1", text="مجموعة")
        ch = tv.insert(p, "end", iid="c1", values=("100",))
        self.assertTrue(tv.exists(ch))
        tv.delete(p)
        self.assertFalse(tv.exists(p))
        self.assertFalse(tv.exists(ch))

    def test_24_progressbar_step_and_spec(self):
        r = self.tk.Tk()
        pb = self.ttk.Progressbar(r, maximum=100, value=20)
        pb.step(30)
        self.assertEqual(pb._spec()["value"], 50.0)

    def test_25_checkbutton_radiobutton_scale(self):
        r = self.tk.Tk()
        cv = self.tk.IntVar(value=0)
        cb = self.tk.Checkbutton(r, text="ok", variable=cv)
        cb.select()
        self.assertEqual(cv.get(), 1)
        rv = self.tk.StringVar(value="a")
        rb = self.tk.Radiobutton(r, text="B", variable=rv, value="b")
        rb.select()
        self.assertEqual(rv.get(), "b")
        sc = self.tk.Scale(r, from_=0, to=100)
        sc.set(45)
        self.assertEqual(sc.get(), 45)

    def test_26_toplevel_menu_panedwindow(self):
        r = self.tk.Tk()
        top = self.tk.Toplevel(r)
        top.title("ثانوية")
        m = self.tk.Menu(r)
        m.add_command(label="حفظ")
        m.add_separator()
        pw = self.ttk.PanedWindow(r, orient="horizontal")
        pw.add(self.tk.Frame(pw), weight=1)
        self.assertEqual(len(pw.panes()), 1)
        top.destroy()

    def test_27_clipboard_bell_focus(self):
        r = self.tk.Tk()
        r.clipboard_clear()
        r.clipboard_append("PyMo")
        self.assertEqual(r.clipboard_get(), "PyMo")
        r.bell()
        r.focus_set()
        self.assertIsNotNone(r.focus_get())

    def test_28_font_metrics_and_measure(self):
        f = self.font.Font(family="Arial", size=14, weight="bold")
        self.assertEqual(f.actual()["weight"], "bold")
        self.assertGreater(f.measure("Gold"), 0)
        self.assertGreater(f.metrics()["linespace"], 10)

    def test_29_filedialog_and_dialog_fallbacks_no_crash(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            self.assertEqual(self.filedialog.askopenfilename(), "")
            self.assertEqual(self.filedialog.askopenfilenames(), [])
        self.assertIn("غير مدعوم على أندرويد", buf.getvalue())
        self.assertEqual(self.simpledialog.askstring("t", "p", initialvalue="ok"), "ok")
        self.assertEqual(self.colorchooser.askcolor("#112233")[1], "#112233")

    def test_30_threading_queue_after_integration(self):
        r = self.tk.Tk()
        q = queue.Queue()
        out = []
        def worker():
            q.put("price:3850")
        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=2)
        def drain():
            while not q.empty():
                out.append(q.get_nowait())
        r.after(0, drain)
        time.sleep(0.01)
        shim_tk._run_after_jobs()
        self.assertEqual(out, ["price:3850"])

    def test_31_ast_tk_lint_detects_filedialog_and_na_calls(self):
        src = (
            "import tkinter as tk\n"
            "from tkinter import filedialog, ttk\n"
            "r = tk.Tk()\n"
            "r.overrideredirect(True)\n"
            "p = filedialog.askopenfilename()\n"
            "s = ttk.Style()\n"
            "s.theme_use('vista')\n"
        )
        warns = pyra_tk_lint.check_tk_compat(ast.parse(src))
        msgs = " ".join(w["msg"] for w in warns)
        self.assertIn("overrideredirect", msgs)
        self.assertIn("askopenfilename", msgs)
        self.assertIn("vista", msgs)
        self.assertTrue(all(w.get("quickFix") for w in warns))

    def test_32_gold_monitor_acceptance_program(self):
        sample_path = os.path.join(ROOT, "samples", "gold_monitor_gui.py")
        with open(sample_path, "r", encoding="utf-8") as f:
            src = f.read()
        warns = pyra_tk_lint.check_tk_compat(ast.parse(src))
        self.assertEqual(warns, [])
        ns = {"__name__": "__not_main__"}
        exec(compile(src, sample_path, "exec"), ns)
        app = ns["GoldApp"]()
        app._push_sample()
        time.sleep(0.25)
        shim_tk._run_after_jobs()
        self.assertGreaterEqual(len(app.tree.get_children()), 1)
        app._on_close()
        self.assertTrue(app._destroyed)

    def test_33_widget_batch_coalesces_snapshots(self):
        r = self.tk.Tk()
        canvas = self.tk.Canvas(r)
        emitted = []
        original_emit = shim_tk._emit
        shim_tk._emit = emitted.append
        try:
            shim_tk._begin_widget_batch()
            canvas.create_rectangle(0, 0, 10, 10)
            canvas.create_oval(20, 20, 30, 30)
            self.assertEqual(emitted, [])

            shim_tk._flush_widgets_if_dirty()
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0]["type"], "tk")

            canvas.create_line(0, 0, 20, 20)
            r.update()
            self.assertEqual(len(emitted), 2)
            shim_tk._end_widget_batch()
            self.assertEqual(len(emitted), 2)
        finally:
            shim_tk._end_widget_batch()
            shim_tk._emit = original_emit
            r.destroy()


if __name__ == "__main__":
    unittest.main()
