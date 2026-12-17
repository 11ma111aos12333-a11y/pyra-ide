package com.pyra.ide;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.DocumentsContract;
import android.provider.Settings;
import android.util.Log;
import android.view.KeyEvent;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.webkit.JavascriptInterface;
import android.window.OnBackInvokedCallback;
import android.window.OnBackInvokedDispatcher;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.concurrent.atomic.AtomicBoolean;

import org.json.JSONObject;

/**
 * PyMo IDE — تطبيق أندرويد يعرض استوديو PyMo (محرر أكواد + تشغيل بايثون + pip + turtle/tkinter).
 *
 * طريقة العمل (v2 — المدمجة بالكامل):
 *  1) عند أول تشغيل يستخرج التطبيق بيئة بايثون الكاملة (CPython 3.10 + stdlib)
 *     من assets/pyra_env.zip إلى filesDir/python — لا Termux ولا أي تثبيت خارجي.
 *  2) يبدأ المفسّر داخل العملية نفسها عبر libpyra_embed.so (JNI) ويشغّل
 *     pyra_server.py الذي يخدم الواجهة على 127.0.0.1:8000.
 *  3) يفتح WebView على http://127.0.0.1:8000 — محرر + تشغيل + turtle/tkinter + pip.
 *
 * يبقى وضع "خادم خارجي" مدعومًا: فتح رابط pyra://connect?url=... يفتح أي خادم PyMo.
 */
public class MainActivity extends Activity {

    private static final String TAG = "PyMoMain";
    public static final String PREFS = "pyra_prefs";
    public static final String KEY_URL = "server_url";
    public static final String DEFAULT_URL = "http://127.0.0.1:8000";

    private WebView web;
    private FrameLayout root;
    private volatile boolean localPage = true;
    private volatile boolean booting = false;
    private volatile boolean bootPage = false;
    private OnBackInvokedCallback backInvokedCallback;
    private final AtomicBoolean backPending = new AtomicBoolean(false);

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        root = new FrameLayout(this);
        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        configureWebView();
        if (Build.VERSION.SDK_INT >= 33) {
            backInvokedCallback = this::handleBackPressed;
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, backInvokedCallback);
        }

        // استقبال رابط من المتصفح (ConnectActivity أو pyra-connect)
        String url = getServerUrl();
        Intent it = getIntent();
        if (it != null && it.getData() != null) {
            String q = it.getData().getQueryParameter("url");
            if (q != null && (q.startsWith("http://") || q.startsWith("https://"))) {
                url = q;
                saveServerUrl(url);
            }
        }
        final String target = url;
        localPage = target.startsWith("http://127.0.0.1") || target.startsWith("http://localhost");

        if (target.startsWith("http://127.0.0.1") || target.startsWith("http://localhost")) {
            // الوضع المدمج: حمّل البيئة وأقلع بايثون إن لم يكن الخادم جاهزًا
            if (probe(target)) {
                loadLocal(target);
            } else {
                showBoot();
                bootEmbedded(target);
            }
        } else {
            loadLocal(target);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.postDelayed(() -> {
            try { web.evaluateJavascript("window.refreshAndroidWsUI&&window.refreshAndroidWsUI()", null); }
            catch (Exception ignored) { }
        }, 350);
    }

    @Override
    public void onBackPressed() {
        handleBackPressed();
    }

    private void finishBack() {
        super.onBackPressed();
    }

    private void handleBackPressed() {
        if (!backPending.compareAndSet(false, true)) return;
        if (booting) {
            backPending.set(false);
            Toast.makeText(this, "جارٍ تجهيز PyMo — انتظر حتى تفتح الواجهة", Toast.LENGTH_SHORT).show();
            return;
        }
        final WebView current = web;
        if (current == null) { backPending.set(false); finishBack(); return; }
        if (!localPage) {
            backPending.set(false);
            if (current.canGoBack()) current.goBack(); else finishBack();
            return;
        }
        final AtomicBoolean resolved = new AtomicBoolean(false);
        Runnable fallback = () -> {
            if (!resolved.compareAndSet(false, true)) return;
            backPending.set(false);
            if (current != web) return;
            if (current.canGoBack()) current.goBack(); else finishBack();
        };
        current.postDelayed(fallback, 1200);
        try {
            current.evaluateJavascript(
                    "(function(){try{return !!(window.__pyraHandleNativeBack&&window.__pyraHandleNativeBack())}catch(e){return false}})()",
                    value -> {
                        if (!resolved.compareAndSet(false, true)) return;
                        backPending.set(false);
                        if (current != web) return;
                        boolean consumed = "true".equals(value == null ? "" : value.replace("\\\"", ""));
                        if (consumed) return;
                        if (current.canGoBack()) current.goBack(); else finishBack();
                    });
        } catch (Exception e) {
            fallback.run();
        }
    }

    @Override
    protected void onDestroy() {
        if (Build.VERSION.SDK_INT >= 33 && backInvokedCallback != null) {
            try { getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(backInvokedCallback); }
            catch (Exception ignored) { }
        }
        super.onDestroy();
    }

    /** إعادة إنشاء WebView بعد انهيار renderer ثم إعادة فتح الواجهة. */
    private void recreateWebView() {
        String last = web != null && web.getUrl() != null ? web.getUrl() : getServerUrl();
        boolean wasLocal = localPage || last.startsWith("http://127.0.0.1")
                || last.startsWith("http://localhost");
        try {
            root.removeView(web);
            web.destroy();
        } catch (Exception ignored) { }
        web = new WebView(this);
        configureWebView();
        root.addView(web, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));
        if (wasLocal) {
            showBoot();
            // قد يبقى مفسّر بايثون حيًا بعد انهيار WebView؛ boot() idempotent
            // ويعيد تحميل الواجهة عند جاهزية الخادم بدل الرجوع إلى splash قديم.
            bootEmbedded(getServerUrl());
        } else {
            web.loadUrl(last.startsWith("http") ? last : getServerUrl());
        }
        Log.i("PyMoUI", "[ui] WebView recreated → " + last);
    }

    /** كل إعدادات WebView في مكان واحد (تُستخدم عند الإنشاء وإعادة الإنشاء). */
    private void configureWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        if (Build.VERSION.SDK_INT >= 21) {
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        }
        try {
            web.addJavascriptInterface(new PyraJsBridge(), "PyraAndroid");
        } catch (Throwable t) {
            Log.w("PyMoUI", "JS bridge: " + t);
        }
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                localPage = url != null && (url.startsWith("http://127.0.0.1")
                        || url.startsWith("http://localhost"));
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                if (url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost")
                        || url.startsWith(getServerUrl())) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) { }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                localPage = url != null && (url.startsWith("http://127.0.0.1")
                        || url.startsWith("http://localhost"));
                if (bootPage) {
                    // لا تسمح بزر/إيماءة الرجوع إلى splash القديمة بعد إقلاع الخادم.
                    view.clearHistory();
                } else if (localPage) {
                    booting = false;
                    view.clearHistory();
                }
                Log.i("PyMoUI", "[ui] page loaded: " + url);
                view.requestFocus();
            }

            // على المحاكيات/الأجهزة الضعيفة قد ينهار WebView renderer.
            // بدون هذا المعالج يقتل أندرويد التطبيق كله — معه نبني WebView جديدة ونكمل.
            @Override
            public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
                Log.e("PyMoUI", "[ui] renderer gone, didCrash=" + (detail != null && detail.didCrash()));
                recreateWebView();
                return true;
            }
        });
    }

    /** واجهة JS لأندرويد: صلاحية جميع الملفات واختيار مجلد. */
    private boolean isLocalPage() {
        // لا نلمس WebView من خيط الجسر؛ نحدّث العلم في onPageFinished
        return localPage;
    }

    private boolean hasAllFilesAccessNow() {
        if (Build.VERSION.SDK_INT >= 30) {
            return Environment.isExternalStorageManager();
        }
        return checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }

    private void evalJs(String code) {
        try { web.evaluateJavascript(code, null); } catch (Throwable ignored) { }
    }

    public class PyraJsBridge {
        @JavascriptInterface
        public boolean hasAllFilesAccess() {
            return isLocalPage() && hasAllFilesAccessNow();
        }

        @JavascriptInterface
        public String defaultWorkspace() {
            return new File(getFilesDir(), "workspace").getAbsolutePath();
        }

        @JavascriptInterface
        public String appFilesDir() {
            return getFilesDir().getAbsolutePath();
        }

        @JavascriptInterface
        public void requestAllFilesAccess() {
            runOnUiThread(() -> {
                if (!isLocalPage()) return;
                if (Build.VERSION.SDK_INT >= 30) {
                    try {
                        Intent i = new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                                Uri.parse("package:" + getPackageName()));
                        startActivity(i);
                    } catch (Exception e) {
                        try {
                            startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                        } catch (Exception ignored) { }
                    }
                } else {
                    requestPermissions(new String[]{
                            Manifest.permission.WRITE_EXTERNAL_STORAGE,
                            Manifest.permission.READ_EXTERNAL_STORAGE}, 77);
                }
            });
        }

        @JavascriptInterface
        public void pickFolder() {
            runOnUiThread(() -> {
                if (!isLocalPage()) return;
                try {
                    Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                    i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                            | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                    startActivityForResult(i, 78);
                } catch (Exception e) {
                    evalJs("window.__pyraFolderPickFailed&&window.__pyraFolderPickFailed('لا يوجد منتقي مجلدات')");
                }
            });
        }
    }

    /** تحويل URI مجلد SAF إلى مسار ملفات فعلي (مع صلاحية جميع الملفات). */
    private String treeUriToPath(Uri uri) {
        try {
            String docId = DocumentsContract.getTreeDocumentId(uri);
            if (docId.startsWith("raw:")) return docId.substring(4);
            String[] parts = docId.split(":", 2);
            String type = parts[0];
            String rel = parts.length > 1 ? parts[1] : "";
            if ("primary".equalsIgnoreCase(type) || "home".equalsIgnoreCase(type)) {
                return new File(Environment.getExternalStorageDirectory(), rel).getAbsolutePath();
            }
            return new File("/storage/" + type, rel).getAbsolutePath();
        } catch (Exception e) {
            return null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != 78) return;
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            evalJs("window.__pyraFolderPickFailed&&window.__pyraFolderPickFailed('تم إلغاء الاختيار')");
            return;
        }
        Uri uri = data.getData();
        try {
            getContentResolver().takePersistableUriPermission(uri,
                    data.getFlags() & (Intent.FLAG_GRANT_READ_URI_PERMISSION
                            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION));
        } catch (Exception ignored) { }
        String path = treeUriToPath(uri);
        if (path != null) {
            try {
                evalJs("window.__pyraFolderPicked&&window.__pyraFolderPicked("
                        + JSONObject.quote(path) + ")");
            } catch (Exception e) {
                evalJs("window.__pyraFolderPickFailed&&window.__pyraFolderPickFailed('تعذّر تمرير المسار')");
            }
        } else {
            evalJs("window.__pyraFolderPickFailed&&window.__pyraFolderPickFailed('تعذّر تحويل المجلد إلى مسار — اكتبه يدويًا')");
        }
    }

    /** صفحة إقلاع سريعة أثناء استخراج البيئة وتشغيل بايثون. */
    private void showBoot() {
        booting = true;
        bootPage = true;
        String html = "<!DOCTYPE html><html dir='rtl' lang='ar'><head><meta charset='utf-8'>"
                + "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{margin:0;height:100vh;display:flex;flex-direction:column;"
                + "align-items:center;justify-content:center;background:#0e1117;color:#e6edf3;"
                + "font-family:system-ui,sans-serif;text-align:center}"
                + ".s{width:54px;height:54px;border:4px solid #2d3748;border-top-color:#4ade80;"
                + "border-radius:50%;animation:r 1s linear infinite;margin-bottom:22px}"
                + "@keyframes r{to{transform:rotate(360deg)}}"
                + ".t{font-size:19px;font-weight:700}.d{font-size:13px;color:#8b949e;margin-top:8px;"
                + "max-width:280px;line-height:1.9}</style></head><body>"
                + "<div class='s'></div><div class='t'>⚡ PyMo يعمل لأول مرة</div>"
                + "<div class='d' id='d'>تجهيز بيئة بايثون داخل مساحة التطبيق…<br>أول تشغيل قد يستغرق دقيقة؛ اترك الشاشة مفتوحة</div>"
                + "<script>let t0=Date.now();setInterval(()=>{const s=Math.round((Date.now()-t0)/1000);"
                + "document.getElementById('d').innerHTML='تجهيز بيئة بايثون داخل مساحة التطبيق…<br>مرت '+s+' ثانية';},600);</script>"
                + "</body></html>";
        web.loadDataWithBaseURL("http://127.0.0.1/", html, "text/html", "UTF-8", null);
    }

    /** استخراج البيئة + قلع بايثون + إعادة التحميل عندما يصبح الخادم جاهزًا. */
    private void bootEmbedded(String target) {
        new Thread(() -> {
            try {
                PyBridge.unpack(this);
                PyBridge.boot(this);
                // انسخ سجل بايثون إلى logcat دوريًا (يسهل التشخيص عبر adb)
                new Thread(() -> {
                    File lf = new File(getFilesDir(), "pyra_py.log");
                    long printed = 0;
                    while (!isFinishing()) {
                        try {
                            Thread.sleep(3000);
                            if (lf.isFile()) {
                                long n = lf.length();
                                if (n > printed) {
                                    rafPrint(lf, printed);
                                    printed = n;
                                }
                            }
                        } catch (Exception ignored) { }
                    }
                }, "pyra-logcat").start();
                // انتظر جاهزية الخادم؛ الإقلاع الأول قد يأخذ بضع دقائق على الأجهزة البطيئة.
                long deadline = System.currentTimeMillis() + 180_000;
                long retryAt = System.currentTimeMillis() + 8_000;
                while (System.currentTimeMillis() < deadline) {
                    if (probe(target)) {
                        if (!isFinishing() && !isDestroyed()) runOnUiThread(() -> loadLocal(target));
                        return;
                    }
                    // إذا انتهت محاولة nativeRunCode مبكرًا، أعد محاولة الإقلاع بدل
                    // إبقاء شاشة التحميل إلى أجل غير محدد.
                    long now = System.currentTimeMillis();
                    if (!PyBridge.isBootStarted() && now >= retryAt) {
                        Log.w(TAG, "embedded server stopped before becoming ready; retry boot");
                        PyBridge.boot(this);
                        retryAt = now + 8_000;
                    }
                    Thread.sleep(400);
                }
                runOnUiThread(() -> {
                    Toast.makeText(this, "تعذّر بدء المحرك المدمج — عرض صفحة المساعدة", Toast.LENGTH_LONG).show();
                    loadAsset("welcome.html");
                });
            } catch (Throwable e) {
                Log.e(TAG, "boot failed", e);
                runOnUiThread(this::loadEmbedError);
            }
        }, "pyra-boot").start();
    }

    /** يطبع الجديد من ملف السجل إلى logcat. */
    private void rafPrint(File f, long from) {
        try (java.io.RandomAccessFile raf = new java.io.RandomAccessFile(f, "r")) {
            raf.seek(from);
            String line;
            while ((line = raf.readLine()) != null) {
                Log.i("PyMoPython", new String(line.getBytes("ISO-8859-1"), "UTF-8"));
            }
        } catch (Exception ignored) { }
    }

    private void loadEmbedError() {
        String html = "<!DOCTYPE html><html dir='rtl' lang='ar'><head><meta charset='utf-8'>"
                + "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{margin:0;padding:32px;background:#0e1117;color:#e6edf3;"
                + "font-family:system-ui;line-height:2}code{background:#1a2332;padding:2px 8px;border-radius:6px}"
                + "h2{color:#f87171}</style></head><body>"
                + "<h2>تعذّر إقلاع المحرك المدمج</h2>"
                + "<p>جرّب: إعادة تثبيت التطبيق، أو الاتصال بخادم خارجي من قائمة التطبيق.</p>"
                + "</body></html>";
        web.loadDataWithBaseURL("http://127.0.0.1/", html, "text/html", "UTF-8", null);
    }

    /** فحص سريع لمنفذ الخادم المحلي. */
    private boolean probe(String url) {
        try {
            java.net.URL u = new java.net.URL(url);
            int port = u.getPort() > 0 ? u.getPort() : 80;
            try (Socket s = new Socket()) {
                s.connect(new InetSocketAddress(u.getHost(), port), 1800);
                return true;
            }
        } catch (Exception e) {
            return false;
        }
    }

    private void loadLocal(String url) {
        bootPage = false;
        booting = false;
        localPage = url != null && (url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost"));
        web.loadUrl(url);
    }

    /** فتح صفحة داخلية من assets (صفحة الترحيب). */
    private void loadAsset(String name) {
        bootPage = false;
        booting = false;
        try {
            InputStream in = getAssets().open(name);
            byte[] buf = new byte[in.available()];
            int n = in.read(buf);
            in.close();
            String html = new String(buf, 0, n, "UTF-8");
            web.loadDataWithBaseURL("http://local.assets/", html, "text/html", "UTF-8", null);
        } catch (IOException e) {
            web.loadUrl("about:blank");
            Toast.makeText(this, "تعذّر فتح صفحة الترحيب", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (intent != null && intent.getData() != null) {
            String q = intent.getData().getQueryParameter("url");
            if (q != null && (q.startsWith("http://") || q.startsWith("https://"))) {
                saveServerUrl(q);
                load(q);
            }
        }
    }

    private String getServerUrl() {
        SharedPreferences p = getSharedPreferences(PREFS, MODE_PRIVATE);
        return p.getString(KEY_URL, DEFAULT_URL);
    }

    private void saveServerUrl(String url) {
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URL, url).apply();
    }

    private void load(String url) {
        web.loadUrl(url);
    }

    /** دعم الاتصال بلوحة مفاتيح داخل CodeMirror (critical for editor typing). */
    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (web != null && web.getUrl() != null && keyCode == KeyEvent.KEYCODE_BACK) {
            if (web.canGoBack()) { web.goBack(); return true; }
        }
        return super.onKeyDown(keyCode, event);
    }
}
