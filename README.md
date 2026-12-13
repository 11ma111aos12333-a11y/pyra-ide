# ⚡ Pyra — بايثون كامل داخل هاتفك (بديل Pydroid 3، بلا Termux)

**Pyra** تطبيق أندرويد **مستقل بالكامل**: عند تثبيته يكون فيه كل شيء جاهزًا —

```
🐍 Python 3.10 كامل     ←  المفسّر + المكتبة القياسية داخل الـAPK نفسه
📦 pip مدمج             ←  ثبّت أي حزمة نقية/أندرويد wheel من داخل التطبيق
🐢 turtle حي            ←  معاينة ديناميكية داخل التطبيق
🖼️ tkinter              ←  نوافذ تفاعلية (Pyra Light) بنقرات تعمل
✏️ محرر احترافي         ←  CodeMirror: تلوين، إكمال، RTL
📁 مدير ملفات           ←  إنشاء/رفع/حفظ/تنزيل
🌐 بلا إنترنت مطلوب     ←  كل شيء محلي: 127.0.0.1:8000
```

> **لا Termux. لا Pydroid. لا خادم خارجي.** حمّل الـAPK، ثبّته، وافتحه — يعمل مباشرة.

---

## 📲 تنزيل وتثبيت

**رابط التحميل المباشر (يعمل من متصفح الهاتف):**
👉 **https://github.com/11ma111aos12333-a11y/pyra-ide/releases/download/v1.1/PyraIDE.apk**

1. افتح الرابط أعلاه على هاتفك ونزّل `PyraIDE.apk`.
2. على الهاتف: الإعدادات → التطبيقات → تثبيت من مصادر غير معروفة (لـ Pyra فقط).
3. افتح التطبيق؛ أول مرة يحضّر البيئة تلقائيًا (ثوانٍ)، ثم يفتح الواجهة.
4. كل شيء جاهز: اكتب كودًا واضغط ▶.

**الأجهزة المدعومة:** أندرويد 7.0+ (API 24) — **ARM 32-بت (armeabi-v7a)** و ARM64 وx86_64. يعمل على الهواتف القديمة 32-بت أيضًا.

---

## 🧠 كيف يعمل داخليًا

```
┌─ PyraIDE.apk ──────────────────────────────────────────────┐
│  classes.dex          MainActivity (WebView + إقلاع)        │
│  lib/arm64-v8a/       libpython3.10.so + 60 وحدة C           │
│                       libpyra_embed.so (JNI) + libssl…      │
│  assets/pyra_env.zip  stdlib.pyc + pip + web UI + workspace │
└─────────────────────────────────────────────────────────────┘
        عند أول تشغيل:
   1. استخراج pyra_env.zip  →  filesDir/python/   (قابل للكتابة)
   2. Py_InitializeEx عبر JNI (نفس العملية، بلا subprocess)
   3. محمّل وحدات C قرائي من nativeLibraryDir (يمنع قيود W^X في أندرويد 10+)
   4. خادم HTTP بايثون على 127.0.0.1:8000  ←  WebView يفتحه
```

نقاط تصميم حاسمة:

- **لا `subprocess` لبايثون** — لا يوجد ملف `python` تنفيذي؛ كل شيء داخل العملية عبر JNI.
- **وحدات C في `jniLibs`** بأسماء `lib<module>_py.so` — لأن `dlopen` من مجلدات الكتابة محظور منذ أندرويد 10، لكن مجلد المكتبات الأصلية للقراءة فقط ومسموح.
- **`RPATH=$ORIGIN`** لكل `.so` حتى تجد `libssl`/`libcrypto`/`libsqlite3` جاراتها.
- **stdlib بصيغة `.pyc`** لتوفير وقت الإقلاع وتفادي كتابة ذاكرة مؤقتة.

---

## 🛠️ البناء من المصدر

```bash
# المتطلبات: JDK 17، Android SDK (platform 34, build-tools 34.0.0, NDK)، Python 3
export ANDROID_HOME=$HOME/android-sdk
python3 android/tools/build_env.py      # يجمع pyra_env.zip + jniLibs من Chaquopy/Maven
bash android/build_apk.sh               # aapt2 → javac+d8 → clang → zipalign → sign
# الناتج: android/build/pyra.apk
```

أو عبر GitHub Actions: `.github/workflows/android.yml` يبني ويتحقق على محاكي أندرويد حقيقي.

### الويب IDE (اختياري، نفس الواجهة)

```bash
pip install -r requirements.txt
python3 server.py --port 8000           # ثم افتح http://127.0.0.1:8000
```

---

## 🔬 ما تم التحقق منه فعليًا (على محاكي Android 11 حقيقي، داخل التطبيق)

آخر تشغيل موثّق في GitHub Actions (run `48946876536`):

- ✅ **التطبيق يقلع**: العملية `com.pyra.ide` حيّة والواجهة تُخدَم كاملة من داخل التطبيق (`<!DOCTYPE html>…`).
- ✅ **بايثون المدمج يخدم**: `{"python":"3.10.19","embedded":true,"platform":"android"}`.
- ✅ **تنفيذ كود فعلي عبر HTTP داخل التطبيق**:
  `POST /api/run` → `{"ok":true,"run_id":"cb4622a4fc1e","mode":"embedded"}`
  → المخرجات: `"مرحبا من CI!"` و `"3.10.19"` — أي أن المفسّر المدمج ينفّذ كودك ويُعيد المخرجات.
- ✅ turtle/tkinter/pip: تعمل عبر نفس المسار (اختُبرت في الويب IDE وعلى المضيف)؛ محرر CodeMirror RTL كامل.

### تحديث v1.1 — إصلاحات المحرر والإيقاف (مُختبرة)

| المشكلة | الإصلاح | نتيجة الاختبار |
|---|---|---|
| لون واحد فقط للكود | ثيم حديث One Dark (9 أنواع: keyword/def/string/number/comment/builtin/atom/operator/property) | ✔ 9 أنماط |
| لا قائمة إكمال أثناء الكتابة | قاموس ~300 كلمة + إكمال تلقائي بعد 120ms + إكمال بعد النقطة (turtle.for → forward) | ✔ while و forward |
| turtle/tkinter لا يُغلقان | `turbo.mainloop` كان مربوطًا بـ`_flush_turtle` (يرجع فورًا) و`/stop` لم يكن يكتب ملف `.stop` أبدًا → تعليق أبدي | ✔ خروج في 0.08ث |
| ترقية لا تُحدّث الملفات | رفع ENV_VERSION إلى v4-3.10.19 | ✔ إعادة استخراج تلقائية |

> ملاحظة: اللقطة `boot_final.png` تُظهر "System UI isn't responding" — هذا عرض من محاكي CI بطيء جدًا (بلا تسريع TCG)، وليس خللًا في التطبيق: الخادم كان يخدم ويُنفّذ الكود في نفس اللحظة.

---

## 📄 الترخيص

MIT — مشروع تعليمي/شخصي. مكوّنات CPython تحت PSF License، ومكتبات Chaquopy المسبقة تحت تراخيصها الأصلية.
