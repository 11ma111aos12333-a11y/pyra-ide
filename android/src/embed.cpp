// ═══════════════════════════════════════════════════════════════════════
// Pyra IDE — جسر JNI لبايثون المدمج (CPython 3.10 من Chaquopy، صراحة كاملة)
//
// libpyra_embed.so يُحزم في jniLibs (قراءة فقط) بجانب libpython3.10.so.
// يضبط Java قبل الاستدعاء:
//   PYRA_DATA_DIR   ← filesDir/python  (stdlib مستخرجة + sitepkg + workspace)
//   PYRA_NATIVE_DIR ← nativeLibraryDir (وحدات C باسم lib<mod>_py.so)
// ثم يشغّل pyra_bootstrap.py الذي يضبط sys.path + المحمّل ويقلع الخادم.
// ═══════════════════════════════════════════════════════════════════════
#include <jni.h>
#include <Python.h>
#include <unistd.h>
#include <cstdlib>
#include <cstdio>

static bool g_started = false;

static void set_env(const char *k, const char *v) { setenv(k, v, 1); }

extern "C" JNIEXPORT jboolean JNICALL
Java_com_pyra_ide_PyBridge_nativeSetup(JNIEnv *env, jclass,
                                       jstring jData, jstring jNative) {
    const char *data = env->GetStringUTFChars(jData, nullptr);
    const char *nat = env->GetStringUTFChars(jNative, nullptr);

    set_env("PYRA_DATA_DIR", data);
    set_env("PYRA_NATIVE_DIR", nat);
    set_env("PYTHONUTF8", "1");
    set_env("PYTHONDONTWRITEBYTECODE", "1");
    set_env("MPLBACKEND", "Agg");
    // لا HOME افتراضي في أندرويد — pip يحتاجه
    set_env("HOME", data);

    // PYTHONHOME = <data>/lib/python3.10  (حيث rest of the stdlib)
    char home[4096];
    snprintf(home, sizeof home, "%s/lib/python3.10", data);
    set_env("PYTHONHOME", home);

    // PYTHONPATH: stdlib + sitepkg + مجلد الشيمات (كلها تحت data)
    char pp[8192];
    snprintf(pp, sizeof pp, "%s:%s/sitepkg", home, data);
    set_env("PYTHONPATH", pp);

    if (!g_started) {
        Py_InitializeEx(0);
        g_started = true;
    }
    jboolean ok = Py_IsInitialized() ? JNI_TRUE : JNI_FALSE;

    env->ReleaseStringUTFChars(jData, data);
    env->ReleaseStringUTFChars(jNative, nat);
    return ok;
}

// تشغيل سكربت (pyra_bootstrap.py) — يرجع رمز 0 عند النجاح
extern "C" JNIEXPORT jint JNICALL
Java_com_pyra_ide_PyBridge_nativeRun(JNIEnv *env, jclass, jstring jFile) {
    const char *file = env->GetStringUTFChars(jFile, nullptr);
    FILE *fp = fopen(file, "r");
    int rc;
    if (!fp) {
        env->ReleaseStringUTFChars(jFile, file);
        return -1;
    }
    // PyRun_SimpleFile ينفّذ ويطبع الاستثناءات إلى stderr
    rc = PyRun_SimpleFileEx(fp, file, 1 /*closeit*/);
    env->ReleaseStringUTFChars(jFile, file);
    return rc;
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_pyra_ide_PyBridge_nativePyVersion(JNIEnv *env, jclass) {
    const char *v = Py_IsInitialized() ? Py_GetVersion() : "not-started";
    return env->NewStringUTF(v);
}

extern "C" JNIEXPORT void JNICALL
Java_com_pyra_ide_PyBridge_nativeFinalize(JNIEnv *, jclass) {
    if (g_started && Py_IsInitialized()) {
        Py_FinalizeEx();
        g_started = false;
    }
}
