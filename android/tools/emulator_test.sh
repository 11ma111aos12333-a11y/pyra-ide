#!/usr/bin/env bash
# اختبار المحاكي: ينتظر إقلاع الخادم المدمج ثم يجلب الواجهة عبر adb forward
set -u
APK="$1"
# انتظر جاهزية خدمة الحزم (TCG قد يُقلع بشكل متقطع)
echo "── انتظار خدمة package ──"
for i in $(seq 1 40); do
  adb shell "service check package 2>/dev/null" | grep -q "found" && echo "✓ package service جاهزة ($((i*10))ث)" && break
  sleep 10
done
adb install -r "$APK" || (sleep 30 && adb install -r "$APK") || (sleep 45 && adb install -r "$APK")
# انتظر ظهور الحزمة فعليًا (TCG قد يعلن النجاح قبل اكتمال pm)
for i in $(seq 1 30); do
  if adb shell pm list packages 2>/dev/null | grep -q com.pyra.ide; then
    echo "✓ الحزمة مثبّتة بعد $((i*5))ث"
    break
  fi
  sleep 5
done
adb shell am start -n com.pyra.ide/.MainActivity
# انتظر بدء عملية التطبيق فعليًا (TCG بطيء في بدء العمليات)
for i in $(seq 1 30); do
  adb shell "ps -A | grep -q com.pyra.ide" && echo "✓ العملية بدأت ($((i*10))ث)" && break
  sleep 10
done

LOG=/data/data/com.pyra.ide/files/pyra_py.log
echo "── انتظار إقلاع بايثون+الخادم (حتى 15 دقيقة) ──"
for i in $(seq 1 120); do
  if adb shell "grep -q 'embedded server on' $LOG 2>/dev/null"; then
    echo "✓ الخادم أعلن جاهزيته بعد $((i*10))ث"
    break
  fi
  sleep 10
done

echo "── هل التطبيق يعمل؟ ──"
adb shell "ps -A | grep pyra" || echo "✗ عملية التطبيق غير موجودة"
adb shell "ls -la /data/data/com.pyra.ide/files/ 2>/dev/null" || echo "✗ لا مجلد files"
echo "── آخر logcat للتطبيق ──"
adb logcat -d -s PyraBridge:* PyMoPython:* PyMoUI:* 2>/dev/null | tail -25
echo "── وقت الاختبار ──"
adb shell date
echo "── سجل بايثون ──"
adb shell "cat $LOG 2>/dev/null" | tail -12

echo "── سجل الخادم الداخلي ──"
adb shell "ls -la /data/data/com.pyra.ide/files/" 2>/dev/null || echo "(مجلد files غير متاح)"
adb shell "cat /data/data/com.pyra.ide/files/pyra_srv.log 2>/dev/null" | tail -10 || echo "(لا pyra_srv.log)"
adb shell "cat /data/data/com.pyra.ide/files/pyra_py.log 2>/dev/null" | tail -6 || echo "(لا pyra_py.log)"
echo "── إثبات HTTP: adb forward → curl ──"
adb forward tcp:18000 tcp:8000 || true
sleep 2
ENV_JSON=$(curl -s -m 30 http://127.0.0.1:18000/api/env || true)
echo "ENV: $ENV_JSON"
if echo "$ENV_JSON" | grep -q '"embedded": true'; then
  echo "✅✅ دليل قاطع: خادم بايثون المدمج يخدم داخل التطبيق"
else
  echo "⚠ لم أستطع تأكيد /api/env"
fi
echo "── اختبار تشغيل كود فعلي عبر HTTP ──"
TOKEN=$(curl -s -m 30 http://127.0.0.1:18000/api/pyra-token | python3 -c "import sys,json;print(json.load(sys.stdin).get('token',''))")
RUN_RESP=$(curl -s -m 30 -X POST -H "Content-Type: application/json" -H "X-Pyra-Token: $TOKEN" \
  -d '{"name":"ci_test.py","code":"print(\"مرحبا من CI!\")\nimport sys\nprint(sys.version.split()[0])"}' \
  http://127.0.0.1:18000/api/run)
echo "RUN_RESP: $RUN_RESP"
RID=$(echo "$RUN_RESP" | python3 -c "import sys,json;print(json.load(sys.stdin).get('run_id',''))" 2>/dev/null || true)
echo "run_id=$RID (token len=${#TOKEN})"
sleep 8
POLL=$(curl -s -m 30 "http://127.0.0.1:18000/api/run/$RID/poll?pos=0")
echo "POLL: $POLL" | head -c 400
if echo "$POLL" | grep -q "مرحبا من CI"; then
  echo "✅✅✅ تنفيذ كود بايثون داخل التطبيق يعمل عبر HTTP"
fi
echo "── صفحة الواجهة (أول 200 حرف) ──"
curl -s -m 30 http://127.0.0.1:18000/ | head -c 200 || true
echo

echo "── اختبار رسم customtkinter في متصفح حقيقي (متغيرات V1/V2/V3) ──"
adb shell am start -a android.intent.action.VIEW -d "http://127.0.0.1:8000/static/tk_test.html" >/dev/null 2>&1 || true
sleep 14
adb exec-out screencap -p > tk_test.png
adb shell input swipe 540 1500 540 300 300
sleep 2
adb exec-out screencap -p > tk_test2.png
echo "tk_test.png saved ($(wc -c < tk_test.png) bytes), tk_test2.png ($(wc -c < tk_test2.png) bytes)"
echo "── ترميز اللقطات base64 لاستخراجها من السجل ──"
echo "===TK64_1==="
base64 -w0 tk_test.png | fold -w 4000
echo "===TK64_1END==="
echo "===TK64_2==="
base64 -w0 tk_test2.png | fold -w 4000
echo "===TK64_2END==="
adb exec-out screencap -p > boot_final.png
echo "done"
