#!/usr/bin/env bash
# تثبيت Pyra IDE محليًا أو على أي خادم Linux
set -e
echo "🐍 التحقق من بايثون…"
python3 -V

echo "📦 تثبيت المتطلبات…"
python3 -m pip install --upgrade pip --quiet
python3 -m pip install -r requirements.txt --quiet

# أدوات وضع "النافذة الحقيقية" (اختيارية — تعمل turtle/tkinter داخل المتصفح)
if command -v apt-get >/dev/null 2>&1; then
  if [ -z "$SKIP_APT" ] && sudo -n true 2>/dev/null; then
    echo "🖼️ تثبيت Xvfb + ImageMagick + xdotool (وضع النافذة الحقيقية)…"
    sudo apt-get update -qq
    sudo apt-get install -y -qq xvfb imagemagick xdotool fonts-dejavu
  else
    echo "ℹ️ تخطّي أدوات النافذة الحقيقية (sudo غير متاح). وضع Light يعمل بلا مشاكل."
  fi
fi

echo "🚀 التشغيل:"
echo "   python3 server.py --port 8000            # ثم افتح http://127.0.0.1:8000"
echo "   python3 server.py --port 8000 --password كلمتك"
