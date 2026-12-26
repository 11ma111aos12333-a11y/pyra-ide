#!/usr/bin/env bash
# اختبار المحاكي: ينتظر إقلاع الخادم المدمج ثم يجلب الواجهة عبر adb forward
set -u
APK="$1"

# بعض إصدارات adb تتوقف بلاtimeout عند emulator غير مستجيب. حدّ زمني
# يضمن وصول CI إلى diagnostics ونتيجة الاختبار بدل انتظار لا نهائي.
adb_cmd() { timeout 15 adb "$@"; }
adb_poll() { timeout 5 adb "$@"; }
adb_install() { timeout 90 adb install -r "$APK"; }

echo "── فحص اتصال adb قبل أي انتظار ──"
if ! adb_poll shell echo ADB_READY 2>/dev/null | grep -q ADB_READY; then
  adb_cmd devices || true
  echo "::error title=Android adb preflight::adb device is not ready; no APK test was run"
  exit 1
fi
echo "✓ adb device ready"
# انتظر جاهزية خدمة الحزم (TCG قد يُقلع بشكل متقطع)
echo "── انتظار خدمة package ──"
for i in $(seq 1 40); do
  adb_poll shell "service check package 2>/dev/null" | grep -q "found" && echo "✓ package service جاهزة ($((i*10))ث)" && break
  sleep 10
done
adb_install || (sleep 30 && adb_install) || (sleep 45 && adb_install)
# انتظر ظهور الحزمة فعليًا (TCG قد يعلن النجاح قبل اكتمال pm)
for i in $(seq 1 30); do
  if adb_poll shell pm list packages 2>/dev/null | grep -q com.pyra.ide; then
    echo "✓ الحزمة مثبّتة بعد $((i*5))ث"
    break
  fi
  sleep 5
done
adb_cmd shell am start -n com.pyra.ide/.MainActivity
# انتظر بدء عملية التطبيق فعليًا (TCG بطيء في بدء العمليات)
for i in $(seq 1 30); do
  adb_poll shell "ps -A | grep -q com.pyra.ide" && echo "✓ العملية بدأت ($((i*10))ث)" && break
  sleep 10
done

LOG=/data/data/com.pyra.ide/files/pyra_py.log
echo "── انتظار إقلاع بايثون+الخادم (حتى 15 دقيقة) ──"
for i in $(seq 1 120); do
  if adb_poll shell "grep -q 'embedded server on' $LOG 2>/dev/null"; then
    echo "✓ الخادم أعلن جاهزيته بعد $((i*10))ث"
    break
  fi
  sleep 10
done

echo "── هل التطبيق يعمل؟ ──"
adb_cmd shell "ps -A | grep pyra" || echo "✗ عملية التطبيق غير موجودة"
adb_cmd shell "ls -la /data/data/com.pyra.ide/files/ 2>/dev/null" || echo "✗ لا مجلد files"
echo "── آخر logcat للتطبيق ──"
adb_cmd logcat -d -s PyraBridge:* PyMoPython:* PyMoUI:* 2>/dev/null | tail -25
echo "── وقت الاختبار ──"
adb_cmd shell date
echo "── سجل بايثون ──"
adb_cmd shell "cat $LOG 2>/dev/null" | tail -12

echo "── سجل الخادم الداخلي ──"
adb_cmd shell "ls -la /data/data/com.pyra.ide/files/" 2>/dev/null || echo "(مجلد files غير متاح)"
adb_cmd shell "cat /data/data/com.pyra.ide/files/pyra_srv.log 2>/dev/null" | tail -10 || echo "(لا pyra_srv.log)"
adb_cmd shell "cat /data/data/com.pyra.ide/files/pyra_py.log 2>/dev/null" | tail -6 || echo "(لا pyra_py.log)"
echo "── إثبات HTTP: adb forward → curl ──"
adb_cmd forward tcp:18000 tcp:8000 || true
sleep 2
# Optional live provider probe: uses only a dummy key and never a user credential.
if [ "${PYRA_LIVE_PROVIDER_PROBE:-0}" = "1" ] || [ "${PYRA_LIVE_PROVIDER_PROBE:-0}" = "true" ]; then
  echo "── حي OpenRouter: مفتاح مزيّف فقط ──"
  python3 android/tools/provider_probe.py "http://127.0.0.1:18000" || exit $?
fi
ENV_JSON=$(curl -s -m 30 http://127.0.0.1:18000/api/env || true)
echo "ENV: $ENV_JSON"
if echo "$ENV_JSON" | grep -q '"embedded": true'; then
  echo "✅✅ دليل قاطع: خادم بايثون المدمج يخدم داخل التطبيق"
else
  echo "⚠ لم أستطع تأكيد /api/env؛ سأواصل فحص AI المستقل"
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
else
  echo "⚠ فحص التشغيل القديم غير حاسم؛ سأواصل فحص AI المستقل"
fi
echo "── صفحة الواجهة (أول 200 حرف) ──"
curl -s -m 30 http://127.0.0.1:18000/ | head -c 200 || true
echo

echo "── قبول AI داخل أندرويد: assets + approvals + files + lint + run ──"
python3 - <<'PY'
import json
import urllib.request

BASE = "http://127.0.0.1:18000"

def request(path, payload=None, token=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Pyra-Token"] = token
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=45) as response:
        raw = response.read()
        if path.endswith(".js") or path.endswith(".css") or path == "/":
            return raw.decode("utf-8", errors="replace")
        return json.loads(raw.decode("utf-8"))

token = request("/api/pyra-token")["token"]
selected = request("/api/workspace/select", {"name": "my_workspace"}, token)
assert selected.get("ok"), selected
providers = request("/api/ai/providers")
assert providers.get("ok") and len(providers.get("providers", [])) == 5, providers
assert next(p for p in providers["providers"] if p["id"] == "groq")["default_model"] == "openai/gpt-oss-120b"
html = request("/")
javascript = request("/static/ai.js")
assert 'id="btnAI"' in html and "/static/ai.js" in html
assert "openArtifact" in javascript and "askApproval" in javascript
request("/static/ai.css")

def tool(name, args):
    result = request("/api/ai/tool", {"workspace": "my_workspace", "tool": name, "args": args}, token)
    assert result.get("ok") is not False, result
    return result

def approve(pending, confirmed=True):
    assert pending.get("approval_required") and pending.get("approval_id"), pending
    return request("/api/ai/approve", {"approval_id": pending["approval_id"], "confirmed": confirmed}, token)

name = "ci_ai_test.py"
existing = tool("read_file", {"path": name})
if existing.get("exists"):
    assert approve(tool("delete_file", {"path": name})).get("deleted")

content = "print('android-ai-ok')\n"
pending = tool("write_file", {"path": name, "content": content})
cancelled = approve(pending, False)
assert cancelled.get("cancelled"), cancelled
assert not tool("read_file", {"path": name}).get("exists")

pending = tool("write_file", {"path": name, "content": content})
written = approve(pending)
assert written.get("written"), written
assert tool("read_file", {"path": name}).get("content") == content
assert tool("lint_file", {"path": name}).get("errors") == []

pending = tool("run_file", {"path": name})
ran = approve(pending)
assert ran.get("ok") and "android-ai-ok" in ran.get("output", ""), ran
assert approve(tool("delete_file", {"path": name})).get("deleted")
assert not tool("read_file", {"path": name}).get("exists")
print("ANDROID_AI_ACCEPTANCE_OK: 5 providers, UI assets, cancel/confirm, write/read/lint/run/delete")
PY
if [ $? -eq 0 ]; then
  touch emulator-ai-ok
else
  echo "✗ فشل قبول AI داخل أندرويد"
  exit 1
fi

echo "── اختبار رسم customtkinter في متصفح حقيقي (متغيرات V1/V2/V3) ──"
adb_cmd shell am start -a android.intent.action.VIEW -d "http://127.0.0.1:8000/static/tk_test.html" >/dev/null 2>&1 || true
sleep 14
adb_cmd exec-out screencap -p > tk_test.png
adb_cmd shell input swipe 540 1500 540 300 300
sleep 2
adb_cmd exec-out screencap -p > tk_test2.png
echo "tk_test.png saved ($(wc -c < tk_test.png) bytes), tk_test2.png ($(wc -c < tk_test2.png) bytes)"
echo "── ترميز اللقطات base64 لاستخراجها من السجل ──"
echo "===TK64_1==="
base64 -w0 tk_test.png | fold -w 4000
echo "===TK64_1END==="
echo "===TK64_2==="
base64 -w0 tk_test2.png | fold -w 4000
echo "===TK64_2END==="
adb_cmd exec-out screencap -p > boot_final.png
echo "done"
