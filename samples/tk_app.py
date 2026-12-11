# 🪟 واجهة tkinter — تُعرض داخل صفحة Pyra
import tkinter as tk

root = tk.Tk()
root.title("عداد النقرات — Pyra")

count = 0

title = tk.Label(root, text="اضغط الزر لتزيد العداد", font=("Arial", 13))
title.pack(padx=24, pady=(18, 8))

number = tk.Label(root, text="0", font=("Arial", 36, "bold"))
number.pack(pady=6)

def increment():
    global count
    count += 1
    number.config(text=str(count))

btn = tk.Button(root, text="➕ زيد", command=increment, font=("Arial", 14))
btn.pack(padx=24, pady=6)

reset = tk.Button(root, text="↺ تصفير", font=("Arial", 12))
reset.pack(pady=(0, 18))

root.mainloop()
