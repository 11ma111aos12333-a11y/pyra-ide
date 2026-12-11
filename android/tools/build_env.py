#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_env.py — يجمع محرك بايثون المدمج لتطبيق Pyra على أندرويد.

المخرجات:
  android/build_env/jniLibs/<abi>/lib*.so
      ← libpython3.10.so + libssl/libcrypto/libsqlite3 + وحدات lib-dynload
        معاد تسميتها lib<module>_py.so (لأن dlopen من مجلدات الكتابة ممنوع
        منذ أندرويد 10؛ مجلد nativeLibraryDir للقراءة فقط ومسموح).
  android/assets/pyra_env.zip
      ← stdlib (pyc) + خادم Pyra + شيمات + واجهة الويب + مساحة عمل مبدئية.

المصدر: حزم Chaquopy المنشورة على Maven Central (بدون حساب/توكن).
"""
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile

VER = "3.10.19-0"
ABIS = ["arm64-v8a", "x86_64"]
BASE = "https://repo1.maven.org/maven2/com/chaquo/python/target/" + VER

HERE = os.path.dirname(os.path.abspath(__file__))          # android/tools
ROOT = os.path.dirname(HERE)                               # android/
CACHE = os.path.join(tempfile.gettempdir(), "pyra_env_cache", VER)

# مكتبات مساعدة موجودة في jniLibs الخاص بـchaquopy
HELPER_LIBS = ["libssl_python.so", "libcrypto_python.so", "libsqlite3_python.so"]
MAIN_LIB = "libpython3.10.so"


def dl(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 1 << 16:
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    sys.stderr.write("  ⬇ %s\n" % os.path.basename(dest))
    urllib.request.urlretrieve(url, dest)
    return dest


def native_name(mod):
    """اسم ملف jniLibs لموديول C:  _json → lib_json_py.so"""
    return "lib" + mod.replace(".", "_").replace("-", "_") + "_py.so"


def main():
    os.makedirs(CACHE, exist_ok=True)

    stdlib_zip = dl(f"{BASE}/target-{VER}-stdlib-pyc.zip", os.path.join(CACHE, "stdlib-pyc.zip"))
    abi_zips = {a: dl(f"{BASE}/target-{VER}-{a}.zip", os.path.join(CACHE, a + ".zip")) for a in ABIS}

    jni_root = os.path.join(ROOT, "build_env", "jniLibs")
    if os.path.exists(jni_root):
        shutil.rmtree(jni_root)
    os.makedirs(jni_root)

    py_root = os.path.join(ROOT, "build_env", "python")
    if os.path.exists(py_root):
        shutil.rmtree(py_root)
    stdlib_dir = os.path.join(py_root, "lib", "python3.10")
    os.makedirs(stdlib_dir, exist_ok=True)

    # ── 1) stdlib: نُبقي الملفات مؤقتًا (للـweb/pip)، ونضغطها لاحقًا في stdlib.zip
    print("── stdlib (pyc) ──")
    with zipfile.ZipFile(stdlib_zip) as z:
        z.extractall(stdlib_dir)

    # نضيف ملفات Pyra والمكتبات النقية داخل stdlib.zip أيضًا (zipimport)
    # ── 1.5) رؤوس libpython (لازم لبناء embed.cpp لاحقًا)
    inc = os.path.join(ROOT, "include", "python3.10")
    if not os.path.isfile(os.path.join(inc, "Python.h")):
        print("── رؤوس python3.10 ──")
        with zipfile.ZipFile(abi_zips["arm64-v8a"]) as z:
            for n in z.namelist():
                if n.startswith("include/") and not n.endswith("/"):
                    dest = os.path.join(ROOT, os.path.normpath(n))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with z.open(n) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        print("  ✓ include/python3.10")

    # ── 2) لكل معمارية: مكتبات C إلى jniLibs
    for abi, zp in abi_zips.items():
        dest = os.path.join(jni_root, abi)
        os.makedirs(dest, exist_ok=True)
        count = 0
        with zipfile.ZipFile(zp) as z:
            for n in z.namelist():
                if n.endswith("/"):
                    continue
                # libpython + المكتبات المساعدة
                if n.startswith("jniLibs/" + abi + "/"):
                    fname = os.path.basename(n)
                    if "_chaquopy.so" in fname:
                        continue  # نسخ داخلية غير لازمة
                    with z.open(n) as src, open(os.path.join(dest, fname), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    count += 1
                # وحدات C
                elif n.startswith("lib-dynload/" + abi + "/"):
                    fname = os.path.basename(n)
                    if not fname.endswith(".so"):
                        continue
                    mod = fname.split(".cpython-")[0]
                    with z.open(n) as src, open(os.path.join(dest, native_name(mod)), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    count += 1
        print(f"  ✓ {abi}: {count} مكتبة")

    # ── 2.5) RPATH=$ORIGIN لكل مكتبة تحتاج مساعدات (ssl/crypto/sqlite)
    import subprocess
    for abi in ABIS:
        d = os.path.join(jni_root, abi)
        for f in os.listdir(d):
            fp = os.path.join(d, f)
            try:
                out = subprocess.run(["readelf", "-d", fp], capture_output=True, text=True, timeout=10).stdout
            except Exception:
                continue
            needs_help = ("libssl_python.so" in out or "libcrypto_python.so" in out
                          or "libsqlite3_python.so" in out)
            if f.endswith(".so") and (needs_help or "_py.so" in f):
                subprocess.run(["patchelf", "--set-rpath", "$ORIGIN", fp],
                               capture_output=True, timeout=15)
        print(f"  ✓ RPATH لكل مكتبات {abi}")

    # ── 3) ملفات Pyra (خادم + شيمات + bootstrap) داخل stdlib
    print("── ملفات Pyra ──")
    for f in ("pyra_server.py", "shim_tk.py", "pyra_runner.py", "pyra_bootstrap.py"):
        src = os.path.join(ROOT, "embedded", f)
        if os.path.exists(src):
            shutil.copy(src, stdlib_dir)
            print("  ✓", f)

    # ── 3.5) pip + أدواته + certifi (كله Python نقي — يعمل على أندرويد)
    print("── pip + certifi ──")
    sitepkg = os.path.join(py_root, "sitepkg")
    os.makedirs(sitepkg, exist_ok=True)
    import json as _json
    import re as _re

    def vkey(v):
        return tuple(int(x) for x in _re.findall(r"\d+", v)[:4])

    def compat(req, target=(3, 10)):
        if not req:
            return True
        try:
            for clause in req.split(","):
                clause = clause.strip()
                if clause.startswith(">="):
                    if target < vkey(clause[2:])[:2]: return False
                elif clause.startswith(">") :
                    if target <= vkey(clause[1:])[:2]: return False
                elif clause.startswith("<="):
                    if target > vkey(clause[2:])[:2]: return False
                elif clause.startswith("<"):
                    if target >= vkey(clause[1:])[:2]: return False
                elif clause.startswith("=="):
                    if len(vkey(clause[2:])) >= 2 and target != vkey(clause[2:])[:2]: return False
        except Exception:
            return True
        return True

    PYPI = "https://pypi.org/pypi"
    for name in ("pip", "setuptools", "wheel", "certifi"):
        try:
            with urllib.request.urlopen(f"{PYPI}/{name}/json", timeout=30) as r:
                meta = _json.load(r)
            best = None
            for ver, files in meta.get("releases", {}).items():
                for f in files:
                    fn = f.get("filename", "")
                    if not (fn.endswith(".whl") and "py3-none-any" in fn) or f.get("yanked"):
                        continue
                    req = (f.get("requires_python") or "")
                    if not compat(req):
                        continue
                    if best is None or vkey(ver) > vkey(best[0]):
                        best = (ver, f["url"], fn)
            if not best:
                print("  ⚠ لا wheel متوافق لـ", name); continue
            ver, url, fn = best
            whl = os.path.join(CACHE, fn)
            dl(url, whl)
            with zipfile.ZipFile(whl) as z:
                z.extractall(sitepkg)
            print(f"  ✓ {name} {ver}")
        except Exception as e:
            print(f"  ⚠ {name}: {e}")

    # ── 4) واجهة الويب
    web_src = os.path.join(ROOT, "embedded", "web")
    if os.path.isdir(web_src):
        shutil.copytree(web_src, os.path.join(py_root, "web"))
        print("  ✓ web/")

    # ── 5) مجلدات العمل
    os.makedirs(os.path.join(py_root, "sitepkg"), exist_ok=True)
    ws = os.path.join(py_root, "workspace")
    os.makedirs(ws, exist_ok=True)
    with open(os.path.join(ws, "main.py"), "w", encoding="utf-8") as f:
        f.write(
            '# ⚡ مرحبًا في Pyra — بايثون كامل داخل هاتفك (بدون Termux)\n'
            'import sys, math\n\n'
            'print("🐍 بايثون", sys.version.split()[0], "يعمل داخل Pyra!")\n'
            'print("√2 =", round(math.sqrt(2), 6))\n\n'
            'name = input("ما اسمك؟ ")\n'
            'print(f"أهلًا {name}! 👋")\n'
            'for i in range(1, 6):\n'
            '    print("⭐" * i)\n'
        )

    # ── 6) stdlib.zip (zipimport — بديل 1500 ملف مستخرجة)
    #     نضع فيه: stdlib pyc + ملفات Pyra + pip/setuptools/wheel/certifi
    print("── stdlib.zip ──")
    assets = os.path.join(ROOT, "assets")
    os.makedirs(assets, exist_ok=True)
    stdlib_zip_out = os.path.join(assets, "stdlib.zip")
    with zipfile.ZipFile(stdlib_zip_out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        # كل stdlib
        for r, _d, files in os.walk(stdlib_dir):
            for fn in files:
                fp = os.path.join(r, fn)
                z.write(fp, os.path.relpath(fp, stdlib_dir))
        # ملفات Pyra
        for f in ("pyra_server.py", "shim_tk.py", "pyra_runner.py", "pyra_bootstrap.py"):
            src = os.path.join(ROOT, "embedded", f)
            if os.path.exists(src):
                z.write(src, f)
        # pip/… (من sitepkg المؤقتة)
        sp = os.path.join(py_root, "sitepkg")
        if os.path.isdir(sp):
            for r, _d, files in os.walk(sp):
                for fn in files:
                    fp = os.path.join(r, fn)
                    z.write(fp, os.path.relpath(fp, sp))
    print(f"  ✓ stdlib.zip {os.path.getsize(stdlib_zip_out)//1024} KB")

    # ── 7) pyra_env.zip صغير: web + workspace + sitepkg فارغ
    zpath = os.path.join(assets, "pyra_env.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        web_src = os.path.join(ROOT, "embedded", "web")
        if os.path.isdir(web_src):
            for r, _d, files in os.walk(web_src):
                for fn in files:
                    fp = os.path.join(r, fn)
                    z.write(fp, "web/" + os.path.relpath(fp, web_src))
        # workspace مبدئي
        z.writestr("workspace/main.py",
            '# ⚡ مرحبًا في Pyra — بايثون كامل داخل هاتفك (بدون Termux)\n'
            'import sys, math\n\n'
            'print("🐍 بايثون", sys.version.split()[0], "يعمل داخل Pyra!")\n'
            'print("√2 =", round(math.sqrt(2), 6))\n\n'
            'name = input("ما اسمك؟ ")\n'
            'print(f"أهلًا {name}! 👋")\n'
            'for i in range(1, 6):\n'
            '    print("⭐" * i)\n')
        z.writestr("sitepkg/.keep", "")
    n_small = len(zipfile.ZipFile(zpath).namelist())
    print(f"✓ pyra_env.zip: {os.path.getsize(zpath)//1024} KB / {n_small} ملف (فقط web+workspace)")
    for abi in ABIS:
        d = os.path.join(jni_root, abi)
        sz = sum(os.path.getsize(os.path.join(d, x)) for x in os.listdir(d))
        print(f"✓ jniLibs/{abi}: {len(os.listdir(d))} ملف / {sz//1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
