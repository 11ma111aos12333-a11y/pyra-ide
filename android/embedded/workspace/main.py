import tkinter as tk
root = tk.Tk()
root.title("اختبار")
lab = tk.Label(root, text="مرحبا من tkinter!")
lab.pack()
b = tk.Button(root, text="اضغطني")
b.pack()
print("tk ok")