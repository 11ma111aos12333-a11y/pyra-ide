package com.pyra.ide;

import android.content.Context;
import android.util.Log;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * PyBridge — يربط التطبيق بمفسّر بايثون المدمج (libpyra_embed.so + libpython3.10.so).
 *
 * التدفق:
 *   unpack()  ← يستخرج assets/pyra_env.zip إلى filesDir/python (stdlib + web + workspace)
 *   boot()    ← يضبط PYRA_DATA_DIR/PYRA_NATIVE_DIR ثم Py_Initialize + تشغيل pyra_bootstrap.py
 *
 * الشيمات (tkinter/turtle) في stdlib؛ وحدات C تحمّلها bootstrap من nativeLibraryDir.
 */
public final class PyBridge {

    private static final String TAG = "PyraBridge";
    private static final String ENV_VERSION = "v9-pymo-3.10.19";
    private static volatile boolean loaded = false;
    private static final AtomicBoolean BOOT_STARTED = new AtomicBoolean(false);

    public static boolean isBootStarted() { return BOOT_STARTED.get(); }

    static {
        try {
            System.loadLibrary("pyra_embed");
            loaded = true;
        } catch (Throwable t) {
            Log.e(TAG, "فشل تحميل libpyra_embed: " + t);
        }
    }

    private PyBridge() {}

    public static boolean isReady() { return loaded; }

    public static native boolean nativeSetup(String dataDir, String nativeDir);
    public static native int nativeRun(String file);
    public static native int nativeRunCode(String code);
    public static native String nativePyVersion();
    public static native void nativeFinalize();

    /** يستخرج بيئة بايثون من assets مرة واحدة (أو عند تغيير ENV_VERSION). */
    public static synchronized File unpack(Context ctx) throws Exception {
        File out = new File(ctx.getFilesDir(), "python");
        File stamp = new File(out, ".env_version");
        if (stamp.isFile() && ENV_VERSION.equals(readText(stamp).trim())) {
            return out;
        }
        // قبل حذف البيئة القديمة: انقل مشاريع المستخدم وحزم pip المثبتة.
        File oldSitepkg = new File(out, "sitepkg");
        File savedSitepkg = new File(ctx.getFilesDir(), "pymo_sitepkg_backup");
        try {
            String[] installed = oldSitepkg.list();
            if (oldSitepkg.isDirectory() && installed != null && installed.length > 0) {
                deleteRecursive(savedSitepkg);
                if (!oldSitepkg.renameTo(savedSitepkg)) copyDir(oldSitepkg, savedSitepkg);
            }
        } catch (Exception e) {
            Log.w(TAG, "تعذّر حفظ حزم pip: " + e);
        }
        File oldWs = new File(out, "workspace");
        File newWs = new File(ctx.getFilesDir(), "workspace");
        try {
            String[] kids = newWs.list();
            if (oldWs.isDirectory() && (kids == null || kids.length == 0)) {
                copyDir(oldWs, newWs);
                Log.i(TAG, "نقل مجلد المشاريع القديم → " + newWs);
            }
        } catch (Exception e) {
            Log.w(TAG, "تعذّر نقل مجلد المشاريع: " + e);
        }
        deleteRecursive(out);
        out.mkdirs();
        Log.i(TAG, "استخراج pyra_env.zip…");
        try (InputStream is = ctx.getAssets().open("pyra_env.zip");
             ZipInputStream zis = new ZipInputStream(is)) {
            ZipEntry e;
            byte[] buf = new byte[1 << 16];
            int nFiles = 0;
            while ((e = zis.getNextEntry()) != null) {
                if ((nFiles++ % 200) == 0) Log.i(TAG, "استخراج… " + nFiles + " ملف");
                File f = new File(out, e.getName());
                if (e.isDirectory()) {
                    f.mkdirs();
                    continue;
                }
                File parent = f.getParentFile();
                if (parent != null) parent.mkdirs();
                try (FileOutputStream fos = new FileOutputStream(f)) {
                    int n;
                    while ((n = zis.read(buf)) > 0) fos.write(buf, 0, n);
                }
                zis.closeEntry();
            }
        }
        // الملف الحاسم: stdlib.zip (المحرك نفسه) — نسخ ملف واحد سريع
        File stdlib = new File(out, "stdlib.zip");
        try (InputStream is = ctx.getAssets().open("stdlib.zip");
             FileOutputStream fo = new FileOutputStream(stdlib)) {
            byte[] buf = new byte[1 << 16];
            int n;
            while ((n = is.read(buf)) > 0) fo.write(buf, 0, n);
        }
        Log.i(TAG, "stdlib.zip → " + stdlib.length() + " بايت");
        if (savedSitepkg.isDirectory()) {
            File newSitepkg = new File(out, "sitepkg");
            deleteRecursive(newSitepkg);
            try {
                if (!savedSitepkg.renameTo(newSitepkg)) copyDir(savedSitepkg, newSitepkg);
                deleteRecursive(savedSitepkg);
                Log.i(TAG, "استعادة حزم pip → " + newSitepkg);
            } catch (Exception e) {
                Log.w(TAG, "تعذّرت استعادة حزم pip: " + e);
            }
        }
        FileOutputStream fos = new FileOutputStream(stamp);
        fos.write(ENV_VERSION.getBytes("UTF-8"));
        fos.close();
        Log.i(TAG, "اكتمل الاستخراج → " + out);
        return out;
    }

    /** يبدأ بايثون + خادم Pyra على خيط خلفي مع تشخيص كامل في logcat وملف. */
    public static void boot(Context ctx) {
        if (!BOOT_STARTED.compareAndSet(false, true)) {
            Log.i(TAG, "boot already active; waiting for existing server");
            return;
        }
        final File data = new File(ctx.getFilesDir(), "python");
        final File logf = new File(ctx.getFilesDir(), "pyra_boot.log");
        final String nativeDir = ctx.getApplicationInfo().nativeLibraryDir;
        Thread t = new Thread(() -> {
            StringBuilder sb = new StringBuilder();
            java.util.function.Consumer<String> mark = (m) -> {
                Log.i(TAG, m);
                sb.append(m).append('\n');
            };
            try {
                mark.accept("[boot] loaded=" + loaded + " nativeDir=" + nativeDir);
                if (!loaded) throw new IllegalStateException("مكتبة المحرك غير محمّلة");
                mark.accept("[boot] Py_Initialize…");
                boolean ok = nativeSetup(data.getAbsolutePath(), nativeDir);
                mark.accept("[boot] nativeSetup=" + ok + " py=" + nativePyVersion());
                if (!ok) throw new IllegalStateException("فشل Py_Initialize");
                // bootstrap داخل stdlib.zip (zipimport) — لا استخراج له
                int rc = nativeRunCode(
                        "import sys, os, pyra_bootstrap\n"
                        + "pyra_bootstrap.main()\n");
                mark.accept("[boot] pyra_bootstrap rc=" + rc);
            } catch (Throwable e) {
                Log.e(TAG, "boot failed", e);
                sb.append("[boot] EXCEPTION ").append(e).append('\n');
            } finally {
                try (FileOutputStream fo = new FileOutputStream(logf)) {
                    fo.write(sb.toString().getBytes("UTF-8"));
                } catch (Exception ignored) { }
                BOOT_STARTED.set(false);
            }
        }, "pyra-python");
        t.setDaemon(true);
        t.start();
    }

    private static String readText(File f) {
        try (FileInputStream is = new FileInputStream(f)) {
            byte[] b = new byte[(int) Math.min(f.length(), 4096)];
            int n = is.read(b);
            return new String(b, 0, Math.max(n, 0), "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    private static void copyDir(File src, File dst) throws Exception {
        if (src == null || !src.isDirectory()) return;
        if (!dst.exists() && !dst.mkdirs()) throw new Exception("mkdirs failed: " + dst);
        File[] kids = src.listFiles();
        if (kids == null) return;
        for (File k : kids) {
            File target = new File(dst, k.getName());
            if (k.isDirectory()) copyDir(k, target);
            else {
                try (FileInputStream in = new FileInputStream(k);
                     FileOutputStream out = new FileOutputStream(target)) {
                    byte[] buf = new byte[1 << 16];
                    int n;
                    while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                }
            }
        }
    }

    private static void deleteRecursive(File f) {
        if (f == null || !f.exists()) return;
        File[] kids = f.listFiles();
        if (kids != null) for (File k : kids) deleteRecursive(k);
        f.delete();
    }
}
