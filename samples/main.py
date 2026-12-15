# ⚡ مرحبًا في PyMo — استوديو بايثون كامل في المتصفح
# اضغط ▶ تشغيل أو Ctrl+Enter

import sys
print("🐍 بايثون", sys.version.split()[0], "يعمل داخل PyMo!")
print()
print("جرّب هذه الأفكار من القائمة الجانبية:")
print("  🐢  turtle  — رسم تفاعلي داخل المتصفح")
print("  🪟  tkinter — واجهات رسومية حقيقية")
print("  📦  pip     — ثبّت أي حزمة بايثون بضغطة")
print()

name = input("ما اسمك؟ ")
print(f"أهلًا {name}! 👋 جاهز للإبداع؟")

for i in range(1, 6):
    print("⭐" * i)
