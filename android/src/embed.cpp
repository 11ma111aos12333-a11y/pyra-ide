// ═══════════════════════════════════════════════════════════════════════
// Pyra IDE — جسر JNI لبايثون المدمج (CPython 3.10 من Chaquopy، صراحة كاملة)
//
// libpyra_embed.so يُحزم في lib/<abi>/ (مجلد القراءة فقط: nativeLibraryDir).
// يضبط Java قبل الاستدعاء:
//   PYRA_DATA_DIR   ← filesDir/python  (stdlib مستخرجة + sitepkg + workspace)
//   PYRA_NATIVE_DIR ← nativeLibraryDir (وحدات C باسم lib<mod>_py.so)
//
// نهج الإقلاع الحتمي (لا يعتمد على PYTHONHOME/getpath):
//   Py_SetProgramName("<data>/python")
//   Py_SetPath("<zip>:<lib/python3.10>:<lib/python3.10/lib-dynload>:<sitepkg>")
//   → PYTHONPATH يضيف مجلد الشيمات ونهايات مطلقة.
// ثم يشغّل pyra_bootstrap.py الذي يثبّت محمّل وحدات C ويقلع الخادم.
// ═══════════════════════════════════════════════════════════════════════
#include <jni.h>
#include <Python.h>
#include <unistd.h>
#include <cstdlib>
#include <cstdio>
#include <cstring>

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
    set_env("HOME", data);                 // pip يحتاج HOME
    set_env("PYTHONHOME", data);           // احتياط

    // وجّه stdout/stderr إلى ملف (لا يوجد طرفية في أندرويد)
    static char errpath[4096];
    snprintf(errpath, sizeof errpath, "%s/../pyra_native.log", data);
    FILE *elog = fopen(errpath, "a");
    if (elog) {
        dup2(fileno(elog), 2);   // stderr → ملف
        setvbuf(stderr, nullptr, _IOLBF, 0);
    }
    fprintf(stderr, "=== native setup: data=%s native=%s ===\n", data, nat);
    fflush(stderr);

    if (!g_started) {
        // ── مسار حتمي: zip أولًا ثم مجلدات stdlib
        char prog[4096];
        snprintf(prog, sizeof prog, "%s/python", data);
        static wchar_t prog_copy[4096];
        swprintf(prog_copy, sizeof(prog_copy)/sizeof(wchar_t), L"%s", prog);
        Py_SetProgramName(prog_copy);

        static char path8[16384];
        snprintf(path8, sizeof path8,
                 "%s/stdlib.zip"                 // zipimport: stdlib + pip + pyra
                 ":%s/lib/python3.10"            // (للتوافق مع أي ملفات متبقية)
                 ":%s/lib/python3.10/lib-dynload"
                 ":%s/sitepkg",
                 data, data, data, data);
        static wchar_t pathw[16384];
        swprintf(pathw, sizeof(pathw)/sizeof(wchar_t), L"%s", path8);
        Py_SetPath(pathw);

        Py_InitializeEx(0);
        g_started = true;
    }
    jboolean ok = Py_IsInitialized() ? JNI_TRUE : JNI_FALSE;

    env->ReleaseStringUTFChars(jData, data);
    env->ReleaseStringUTFChars(jNative, nat);
    return ok;
}

// تشغيل سكربت (pyra_bootstrap.py) — يرجع 0 عند النجاح
extern "C" JNIEXPORT jint JNICALL
Java_com_pyra_ide_PyBridge_nativeRun(JNIEnv *env, jclass, jstring jFile) {
    const char *file = env->GetStringUTFChars(jFile, nullptr);
    FILE *fp = fopen(file, "r");
    int rc;
    if (!fp) {
        env->ReleaseStringUTFChars(jFile, file);
        return -1;
    }
    rc = PyRun_SimpleFileEx(fp, file, 1 /*closeit*/);
    env->ReleaseStringUTFChars(jFile, file);
    return rc;
}

// تنفيذ كود نصي (bootstrap من داخل stdlib.zip)
extern "C" JNIEXPORT jint JNICALL
Java_com_pyra_ide_PyBridge_nativeRunCode(JNIEnv *env, jclass, jstring jCode) {
    const char *code = env->GetStringUTFChars(jCode, nullptr);
    int rc = PyRun_SimpleString(code);
    env->ReleaseStringUTFChars(jCode, code);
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
