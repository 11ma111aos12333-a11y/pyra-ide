# -*- coding: utf-8 -*-
"""
pyra_bootstrap.py — نقطة الدخول الأولى داخل المفسّر المدمج.

يُستدعى من JNI بعد Py_Initialize. وظيفته:
  1) إعداد sys.path ليشمل stdlib (المستخرجة في filesDir/python/lib/python3.10)
     ومجلد sitepkg (حزم pip).
  2) تفعيل محمّل وحدات C من مجلد nativeLibraryDir (jniLibs في APK)
     حيث أسماء الوحدات مثل libmath_py.so بدل math.cpython-310.so
     — لأن dlopen ممنوع من مجلدات الكتابة على أندرويد 10+.
  3) تشغيل pyra_server.py.

المتغيرات التي يضبطها Kotlin/Java قبل Py_Initialize:
  PYRA_DATA_DIR      ← filesDir/python (مجلد قابل للكتابة)
  PYRA_NATIVE_DIR    ← nativeLibraryDir (يحتوي libmath_py.so…)
"""
import importlib.machinery
import os
import sys

_LOGF = os.path.join(os.environ.get("PYRA_DATA_DIR", "/data"), "..", "pyra_py.log")


def _say(msg):
    try:
        with open(_LOGF, "a", encoding="utf-8") as f:
            f.write(str(msg) + "\n")
    except Exception:
        pass
    try:
        sys.stderr.write("[pyra] " + str(msg) + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def setup_paths():
    data = os.environ.get("PYRA_DATA_DIR", "")
    native = os.environ.get("PYRA_NATIVE_DIR", "")
    stdlib = os.path.join(data, "lib", "python3.10")
    sitepkg = os.path.join(data, "sitepkg")
    ziplib = os.path.join(data, "stdlib.zip")

    for p in (stdlib, sitepkg):
        if p not in sys.path:
            sys.path.insert(0, p)
    if os.path.isfile(ziplib):
        sys.path.insert(0, ziplib)
    return stdlib, native


EXT = ".cpython-310.so"


def install_native_loader(native_dir):
    """يجعل import يجد lib<mod>_py.so من nativeLibraryDir."""
    if not native_dir or not os.path.isdir(native_dir):
        return

    class NativeLoader:
        _loaded = {}

        def find_spec(self, fullname, path=None, target=None):
            if "." in fullname:
                return None
            so = os.path.join(native_dir, "lib" + fullname + "_py.so")
            if os.path.isfile(so):
                loader = importlib.machinery.ExtensionFileLoader(fullname, so)
                return importlib.machinery.ModuleSpec(fullname, loader, origin=so)
            return None

    sys.meta_path.insert(0, NativeLoader())
    sys.stderr.write("[pyra] native loader → %s\n" % native_dir)


def main():
    _say("=== bootstrap start ===")
    _say("data=" + str(os.environ.get("PYRA_DATA_DIR")))
    _say("native=" + str(os.environ.get("PYRA_NATIVE_DIR")))
    try:
        stdlib, native = setup_paths()
        _say("stdlib=" + stdlib + " exists=" + str(os.path.isdir(stdlib)))
        install_native_loader(native)
        import json, http.server, socketserver  # فحص سريع للمكتبات الحيوية
        _say("vital imports OK; sys.path=" + repr(sys.path[:5]))
        server = os.path.join(stdlib, "pyra_server.py")
        _say("server exists=" + str(os.path.isfile(server)))
        g = {"__name__": "__main__", "__file__": server}
        with open(server, "r", encoding="utf-8") as f:
            code = compile(f.read(), server, "exec")
        _say("exec server…")
        exec(code, g)
    except BaseException as e:
        import traceback
        _say("FATAL " + traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
