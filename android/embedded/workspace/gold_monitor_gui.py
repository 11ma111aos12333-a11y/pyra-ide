"""
gold_monitor_gui.py — اختبار القبول الرئيسي لطبقة توافق tkinter/ttk في PyMo IDE.
يجمع:
- grid + columnconfigure / rowconfigure + weight + uniform + sticky + span
- option_add (عام + حسب الصنف)
- ttk.Style مع وراثة (Gold.TButton -> TButton -> '.')
- ttk.Combobox + Spinbox + Progressbar + Notebook + Treeview
- Canvas مع dash + arrow + move + tag_raise + نصوص متعددة الأسطر
- threading.Thread + queue.Queue + root.after() + protocol("WM_DELETE_WINDOW")
- messagebox.showinfo عند الحفظ/التنبيه
"""

import queue
import random
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk


class GoldApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("مراقب أسعار الذهب — Gold Monitor")
        self.geometry("680x590")
        self.configure(bg="#0F172A")

        # اختبار option_add العام وحسب الصنف
        self.option_add("*Font", ("Arial", 10))
        self.option_add("*TButton.font", ("Arial", 10, "bold"))

        # اختبار وراثة ttk.Style
        self.style = ttk.Style(self)
        self.style.theme_use("clam")
        self.style.configure(".", font=("Arial", 10))
        self.style.configure("TFrame", background="#0F172A")
        self.style.configure("TNotebook", background="#0F172A")
        self.style.configure("TButton", padding=6, background="#1E293B", foreground="#F8FAFC")
        self.style.configure("Gold.TButton", background="#F59E0B", foreground="#111827")

        self.karat_var = tk.StringVar(value="21")
        self.alert_var = tk.DoubleVar(value=3850.0)
        self.price_var = tk.StringVar(value="3,820.00 ج.م")
        self.status_var = tk.StringVar(value="جاهز للمراقبة")
        self.auto_var = tk.BooleanVar(value=True)

        self._running = True
        self._queue = queue.Queue()
        self._history = [3800, 3812, 3808, 3818, 3824, 3819, 3820]
        self._karat_factor = {"24": 1.1428, "21": 1.0, "18": 0.8571}

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # خيط خلفي آمن يغذّي queue فقط (لا يلمس الواجهة مباشرة)
        self._worker = threading.Thread(target=self._poll_prices, daemon=True)
        self._worker.start()

        # استهلاك الـ queue داخل خيط الواجهة عبر after()
        self._after_id = self.after(200, self._drain_queue)

    def _build_ui(self):
        # شبكة رئيسية مع أوزان ومجموعة uniform
        self.columnconfigure(0, weight=1, uniform="main")
        self.rowconfigure(1, weight=1)

        header = tk.Frame(self, bg="#1E293B", padx=12, pady=7)
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 3))
        header.columnconfigure(0, weight=1)
        header.columnconfigure(1, weight=0)

        tk.Label(
            header,
            text="⚡ مراقب أسعار الذهب (اختبار قبول PyMo)",
            fg="#FBBF24",
            bg="#1E293B",
            font=("Arial", 13, "bold"),
        ).grid(row=0, column=0, sticky="w")

        tk.Label(
            header,
            textvariable=self.price_var,
            fg="#10B981",
            bg="#1E293B",
            font=("Arial", 14, "bold"),
        ).grid(row=0, column=1, sticky="e")

        # Notebook بتبويبين: المراقبة + السجل
        nb = ttk.Notebook(self)
        nb.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)

        tab_live = ttk.Frame(nb)
        tab_log = ttk.Frame(nb)
        nb.add(tab_live, text="البث المباشر")
        nb.add(tab_log, text="سجل التغيرات")

        tab_live.columnconfigure(0, weight=1, uniform="ctrl")
        tab_live.columnconfigure(1, weight=1, uniform="ctrl")
        tab_live.rowconfigure(2, weight=1)

        # شريط التحكم: Combobox + Spinbox + Progressbar + زر
        tk.Label(tab_live, text="العيار:", fg="#E2E8F0", bg="#0F172A").grid(row=0, column=0, sticky="w", padx=6, pady=2)
        self.combo = ttk.Combobox(tab_live, textvariable=self.karat_var, values=("24", "21", "18"), state="readonly")
        self.combo.grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        self.combo.bind("<<ComboboxSelected>>", lambda e: self._refresh_display())

        tk.Label(tab_live, text="سعر التنبيه (ج.م):", fg="#E2E8F0", bg="#0F172A").grid(row=1, column=0, sticky="w", padx=6, pady=2)
        self.spin = ttk.Spinbox(tab_live, from_=2500, to=9000, increment=10, textvariable=self.alert_var)
        self.spin.grid(row=1, column=1, sticky="ew", padx=6, pady=2)

        # لوحة Canvas للرسم البياني مع dash + arrow + tag_raise
        self.canvas = tk.Canvas(tab_live, width=580, height=130, bg="#0B1120")
        self.canvas.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=6, pady=4)

        self.progress = ttk.Progressbar(tab_live, maximum=100, value=35)
        self.progress.grid(row=3, column=0, columnspan=2, sticky="ew", padx=6, pady=3)

        btns = tk.Frame(tab_live, bg="#0F172A")
        btns.grid(row=4, column=0, columnspan=2, sticky="ew", padx=6, pady=3)
        btns.columnconfigure((0, 1), weight=1, uniform="btns")
        ttk.Button(btns, text="تحديث فوري", style="Gold.TButton", command=self._push_sample).grid(row=0, column=0, sticky="ew", padx=4)
        ttk.Button(btns, text="تنبيه السعر", command=self._show_alert).grid(row=0, column=1, sticky="ew", padx=4)

        # تبويب السجل: Treeview + Scrollbar غير مدير لتأكيد عدم كسر grid
        tab_log.columnconfigure(0, weight=1)
        tab_log.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(tab_log, columns=("time", "karat", "price"), show="headings")
        self.tree.heading("time", text="الوقت")
        self.tree.heading("karat", text="العيار")
        self.tree.heading("price", text="السعر")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.sb = ttk.Scrollbar(tab_log, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=self.sb.set)

        tk.Label(self, textvariable=self.status_var, fg="#94A3B8", bg="#0F172A").grid(row=2, column=0, sticky="w", padx=10, pady=(2, 5))
        self._draw_chart()

    def _poll_prices(self):
        rng = random.Random()
        while self._running:
            time.sleep(1.2)
            base = self._history[-1] + rng.uniform(-12, 15)
            self._queue.put(round(max(3500.0, min(4200.0, base)), 2))

    def _push_sample(self):
        nxt = round(self._history[-1] + random.uniform(-10, 14), 2)
        self._queue.put(nxt)

    def _drain_queue(self):
        updated = False
        while True:
            try:
                val = self._queue.get_nowait()
            except queue.Empty:
                break
            self._history.append(val)
            self._history = self._history[-20:]
            factor = self._karat_factor.get(self.karat_var.get(), 1.0)
            shown = val * factor
            self.tree.insert("", "end", values=(time.strftime("%H:%M:%S"), f"عيار {self.karat_var.get()}", f"{shown:,.2f}"))
            self.progress.step(12)
            updated = True
        if updated:
            self._refresh_display()
        if self._running:
            self._after_id = self.after(250, self._drain_queue)

    def _refresh_display(self):
        factor = self._karat_factor.get(self.karat_var.get(), 1.0)
        shown = self._history[-1] * factor
        self.price_var.set(f"{shown:,.2f} ج.م")
        self.status_var.set(f"آخر تحديث: {time.strftime('%H:%M:%S')} — عيار {self.karat_var.get()}")
        self._draw_chart()

    def _draw_chart(self):
        c = self.canvas
        c.delete("all")
        w, h = 580, 130
        pad_x, pad_y = 32, 22
        factor = self._karat_factor.get(self.karat_var.get(), 1.0)
        vals = [v * factor for v in self._history]
        lo, hi = min(vals) - 10, max(vals) + 10
        span = max(1.0, hi - lo)

        # خطوط شبكة متقطعة
        for i in range(4):
            y = pad_y + i * ((h - 2 * pad_y) / 3)
            c.create_line(pad_x, y, w - pad_x, y, fill="#1E293B", dash=(4, 4), tags="grid")

        # خط السعر
        pts = []
        step = (w - 2 * pad_x) / max(1, len(vals) - 1)
        for i, v in enumerate(vals):
            x = pad_x + i * step
            y = h - pad_y - ((v - lo) / span) * (h - 2 * pad_y)
            pts.extend([x, y])
        if len(pts) >= 4:
            c.create_line(*pts, fill="#FBBF24", width=3, arrow="last", tags="series")
            c.create_oval(pts[-2] - 5, pts[-1] - 5, pts[-2] + 5, pts[-1] + 5, fill="#10B981", outline="#FFFFFF", tags="dot")
        c.create_text(w / 2, 14, text=f"حركة سعر عيار {self.karat_var.get()}\nالحد الأدنى {lo:,.0f} — الأعلى {hi:,.0f}", fill="#E2E8F0", font=("Arial", 10, "bold"), tags="label")
        c.tag_raise("dot")
        c.tag_raise("label")

    def _show_alert(self):
        factor = self._karat_factor.get(self.karat_var.get(), 1.0)
        cur = self._history[-1] * factor
        tgt = float(self.alert_var.get() or 0)
        messagebox.showinfo("تنبيه السعر", f"السعر الحالي: {cur:,.2f} ج.م\nهدف التنبيه: {tgt:,.2f} ج.م")

    def _on_close(self):
        self._running = False
        if self._after_id:
            self.after_cancel(self._after_id)
        self.destroy()


if __name__ == "__main__":
    app = GoldApp()
    app.mainloop()
