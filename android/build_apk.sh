#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════
# بناء PyMo.apk المدمج بالكامل — بلا Gradle:
#   aapt2 ← موارد  |  javac+d8 ← classes.dex  |  clang NDK ← libpyra_embed.so
#   + jniLibs (محرك بايثون) + assets/pyra_env.zip  →  zipalign + apksigner
#
# المتطلبات: ANDROID_HOME فيه platforms;android-34، build-tools;34.0.0، ndk;*
# ═══════════════════════════════════════════════════════════════════════
set -euo pipefail

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
BT=$(ls -d "$SDK"/build-tools/* 2>/dev/null | sort -V | tail -1)
PLATFORM=$(ls -d "$SDK"/platforms/android-* 2>/dev/null | sort -V | tail -1)
NDK=$(ls -d "$SDK"/ndk/* 2>/dev/null | sort -V | tail -1)
[ -d "$BT" ] || { echo "✗ build-tools مفقودة"; exit 1; }
[ -f "$PLATFORM/android.jar" ] || { echo "✗ android.jar مفقود"; exit 1; }
[ -d "$NDK" ] || { echo "✗ NDK مفقود (مطلوب لبناء محرك JNI)"; exit 1; }
echo "SDK: $SDK"; echo "NDK: $NDK"

ROOT="$(cd "$(dirname "$0")" && pwd)"
BUILD="$ROOT/build"
rm -rf "$BUILD" && mkdir -p "$BUILD"/{gen,classes,dex,res-compiled,apk,jniLibs}

AAPT2="$BT/aapt2"; D8="$BT/d8"; ZIPALIGN="$BT/zipalign"; APKSIGNER="$BT/apksigner"
MIN_SDK=24; TARGET_SDK=34; VERSION_CODE=55; VERSION_NAME="5.5"

# ── 0) إعادة تجهيز الحزم المسبقة في البناء اليدوي.
# CI يبنيها مسبقًا ويعيّن PYRA_ENV_ALREADY_BUILT=1 لتجنّب تكرار التنزيل.
# لا نكتفي بوجود الملفات القديمة: قد تحتوي على stdlib/web من إصدار سابق.
if [ "${PYRA_ENV_ALREADY_BUILT:-0}" = "1" ]; then
  [ -f "$ROOT/assets/pyra_env.zip" ] && [ -f "$ROOT/assets/stdlib.zip" ] && [ -d "$ROOT/build_env/jniLibs" ] || {
    echo "✗ PYRA_ENV_ALREADY_BUILT=1 لكن حزم البيئة غير موجودة"; exit 1;
  }
else
  echo "── 0) إعادة تجهيز بيئة بايثون من المصدر الحالي ──"
  python3 "$ROOT/tools/build_env.py"
fi

# ── 0.5) صفحة الترحيب الاحتياطية
mkdir -p "$ROOT/res/raw" && cp "$ROOT/welcome.html" "$ROOT/res/raw/welcome.html" 2>/dev/null || true

echo "── 1) موارد (aapt2 compile/link) ──"
"$AAPT2" compile --dir "$ROOT/res" -o "$BUILD/res-compiled/res.zip"
"$AAPT2" link -o "$BUILD/apk/base.apk" \
  -I "$PLATFORM/android.jar" \
  --manifest "$ROOT/AndroidManifest.xml" \
  --java "$BUILD/gen" \
  --min-sdk-version $MIN_SDK --target-sdk-version $TARGET_SDK \
  --version-code $VERSION_CODE --version-name "$VERSION_NAME" \
  --auto-add-overlay "$BUILD/res-compiled/res.zip"

echo "── 2) محرك JNI (clang من NDK، ARM64 + x86_64) ──"
CC_ARM64="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android24-clang++"
CC_ARM32="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi24-clang++"
CC_X64="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/x86_64-linux-android24-clang++"
for abi in arm64-v8a armeabi-v7a x86_64; do
  [ -d "$ROOT/build_env/jniLibs/$abi" ] || continue
  mkdir -p "$BUILD/jniLibs/$abi"
  cp "$ROOT"/build_env/jniLibs/$abi/*.so "$BUILD/jniLibs/$abi/"
  # أضف RPATH=$ORIGIN لضمان finding المساعدات
  for so in "$BUILD/jniLibs/$abi/"*.so; do patchelf --set-rpath '$ORIGIN' "$so" 2>/dev/null || true; done
done
# ترويسات 32-بت: pyconfig.h الخاص بـarmeabi-v7a يختلف (SIZEOF_LONG=4)
INC_ARM64="$ROOT/include"
INC_ARM32="$ROOT/include-arm32"
if [ ! -f "$INC_ARM32/python3.10/pyconfig.h" ]; then
  mkdir -p "$INC_ARM32"
  cp -r "$ROOT/include/python3.10" "$INC_ARM32/" 2>/dev/null || true
  Z32="${TMPDIR:-/tmp}/pyra_env_cache/3.10.19/armeabi-v7a.zip"
  [ -f "$Z32" ] || Z32=$(ls "${TMPDIR:-/tmp}"/pyra_env_cache/*/armeabi-v7a.zip "$ROOT"/cache/*armeabi-v7a*.zip 2>/dev/null | head -1 || true)
  # إن لم تُنزَّل بعد (run جديد بلا كاش) نُنزّلها الآن
  if [ ! -f "${Z32:-}" ]; then
    Z32="${TMPDIR:-/tmp}/pyra_env_cache/3.10.19/armeabi-v7a.zip"
    mkdir -p "$(dirname "$Z32")"
    curl -sfL -o "$Z32" "https://repo1.maven.org/maven2/com/chaquo/python/target/3.10.19-0/target-3.10.19-0-armeabi-v7a.zip" || true
  fi
  if [ -n "${Z32:-}" ] && [ -f "${Z32:-}" ]; then
    rm -rf /tmp/a32h && mkdir -p /tmp/a32h
    if unzip -o -q "$Z32" "include/python3.10/pyconfig.h" -d /tmp/a32h; then
      cp /tmp/a32h/include/python3.10/pyconfig.h "$INC_ARM32/python3.10/pyconfig.h"
      echo "  ✓ pyconfig.h 32-bit جاهز (SIZEOF_LONG=4)"
    else
      echo "  ⚠ استخراج pyconfig.h 32-bit فشل — سيُستخدم arm64 (سيفشل البناء)"
    fi
  else
    echo "  ⚠ لا توجد حزمة armeabi-v7a في cache — تخطي arm32"
  fi
fi
for pair in "arm64-v8a:$CC_ARM64:$INC_ARM64" "armeabi-v7a:$CC_ARM32:$INC_ARM32" "x86_64:$CC_X64:$INC_ARM64"; do
  abi="${pair%%:*}"; rest="${pair#*:}"; cc="${rest%%:*}"; inc="${rest##*:}"
  [ -f "$cc" ] || { echo "  ⚠ لا يوجد مترجم لـ $abi — تخطي"; continue; }
  [ -f "$inc/python3.10/pyconfig.h" ] || { echo "  ⚠ لا توجد ترويسة لـ $abi — تخطي"; continue; }
  "$cc" -shared -fPIC -O2 -std=c++17 -static-libstdc++ \
    -I"$inc/python3.10" "$ROOT/src/embed.cpp" \
    -L"$BUILD/jniLibs/$abi" -lpython3.10 \
    -Wl,--no-undefined -Wl,-rpath,'\$ORIGIN' -Wl,-soname,libpyra_embed.so \
    -o "$BUILD/jniLibs/$abi/libpyra_embed.so" || { echo "✗ فشل بناء libpyra_embed ($abi)"; exit 1; }
done
patchelf --set-rpath '$ORIGIN' "$BUILD/jniLibs/arm64-v8a/libpyra_embed.so" 2>/dev/null || true

echo "── 3) تجميع الجافا ──"
find "$ROOT/src" "$BUILD/gen" -name "*.java" > "$BUILD/sources.txt"
javac -encoding UTF-8 -source 11 -target 11 -classpath "$PLATFORM/android.jar" \
  -d "$BUILD/classes" @"$BUILD/sources.txt" 2>&1 | tee "$BUILD/javac.log" || true
if [ -n "$(find "$BUILD/classes" -name '*.class' | head -1)" ]; then :; else echo "✗ فشل javac"; cat "$BUILD/javac.log"; exit 1; fi

echo "── 4) DEX (d8) ──"
find "$BUILD/classes" -name "*.class" > "$BUILD/classes.txt"
"$D8" --lib "$PLATFORM/android.jar" --min-api $MIN_SDK --output "$BUILD/dex" @"$BUILD/classes.txt"

echo "── 5) تجميع APK ──"
cp "$BUILD/apk/base.apk" "$BUILD/apk/unsigned.apk"
(cd "$BUILD/dex" && zip -qj "$BUILD/apk/unsigned.apk" classes.dex)
mkdir -p "$BUILD/assets"
cp "$ROOT/welcome.html" "$BUILD/assets/welcome.html"
[ -f "$ROOT/assets/pyra_env.zip" ] && cp "$ROOT/assets/pyra_env.zip" "$BUILD/assets/"
[ -f "$ROOT/assets/stdlib.zip" ] && cp "$ROOT/assets/stdlib.zip" "$BUILD/assets/"
(cd "$BUILD" && zip -qr "apk/unsigned.apk" assets)
# المكتبات الأصلية يجب أن تكون في lib/<abi>/ (هكذا يثبّتها أندرويد في nativeLibraryDir)
mkdir -p "$BUILD/lib"
(cd "$BUILD/jniLibs" && for abi in *; do mkdir -p "$BUILD/lib/$abi" && cp "$abi"/*.so "$BUILD/lib/$abi/"; done)
(cd "$BUILD" && zip -qr0 "apk/unsigned.apk" lib)
"$ZIPALIGN" -f -p 4 "$BUILD/apk/unsigned.apk" "$BUILD/apk/aligned.apk"
ls -la "$BUILD/assets" "$BUILD/jniLibs/arm64-v8a" | head -12

echo "── 6) توقيع ──"
if [ -n "${RELEASE_KEYSTORE_B64:-}" ] && [ -n "${RELEASE_KS_PASS:-}" ]; then
  echo "  → توقيع إصدار خاص (Release Keystore)"
  KS="$BUILD/release.jks"
  printf '%s' "$RELEASE_KEYSTORE_B64" | base64 -d > "$KS"
  "$APKSIGNER" sign --ks "$KS" --ks-pass "env:RELEASE_KS_PASS" --key-pass "env:RELEASE_KEY_PASS" \
    --ks-key-alias "${RELEASE_ALIAS:-pymo}" \
    --out "$BUILD/PyMo.apk" "$BUILD/apk/aligned.apk"
  rm -f "$KS"
else
  KS="$ROOT/keys/debug.jks"
  mkdir -p "$ROOT/keys"
  if [ ! -f "$KS" ]; then
    keytool -genkeypair -keystore "$KS" -storepass pyra123 -keypass pyra123 \
      -alias pyra -keyalg RSA -keysize 2048 -validity 10000 \
      -dname "CN=PyMo IDE, OU=PyMo, O=PyMo, L=Cairo, C=EG" >/dev/null 2>&1
  fi
  "$APKSIGNER" sign --ks "$KS" --ks-pass pass:pyra123 --key-pass pass:pyra123 \
    --out "$BUILD/PyMo.apk" "$BUILD/apk/aligned.apk"
fi
"$APKSIGNER" verify "$BUILD/PyMo.apk" && echo "✓ SIGNED"

echo
echo "🎉 APK: $BUILD/PyMo.apk"
ls -la "$BUILD/PyMo.apk"
