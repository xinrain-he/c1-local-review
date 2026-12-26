package com.c1review;

import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/**
 * Main screen: IP + port + Connect on top, LAN scan list below.
 *
 * Only hosts that answer /api/health with "app": "c1-local-review" are
 * listed, so unrelated HTTP servers on the network never show up.
 */
public class MainActivity extends Activity {

    private static final int DEFAULT_PORT = 6866;
    private static final String APP_ID = "c1-local-review";
    private static final String META_PREFIX = "meta:";

    private EditText ipEdit;
    private EditText portEdit;
    private TextView status;
    private ListView list;
    private View setup;
    private WebView web;
    private Button scanBtn;
    private boolean scanning;
    private String serverBaseUrl;
    private static final int REQ_RAW_STORAGE = 9001;
    private String pendingRawId;
    private String pendingRawName;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private ArrayAdapter<String> adapter;
    private final List<Found> found = new ArrayList<>();

    private static class Found {
        String ip;
        int port;
        String folder;
        int items;
        String version;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window window = getWindow();
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false);
        } else {
            window.getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
            window.setStatusBarColor(Color.TRANSPARENT);
            window.setNavigationBarColor(Color.TRANSPARENT);
        }
        if (Build.VERSION.SDK_INT >= 29) {
            window.setNavigationBarContrastEnforced(false);
        }
        setContentView(R.layout.activity_main);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        applySystemBarInsets();

        setup = findViewById(R.id.setup);
        ipEdit = findViewById(R.id.ip);
        portEdit = findViewById(R.id.port);
        status = findViewById(R.id.status);
        list = findViewById(R.id.list);
        web = findViewById(R.id.web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSaveFormData(false);
        // View-only client: don't persist rendered photos in WebView cache.
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        web.setBackgroundColor(Color.parseColor("#0d0f12"));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return serveLocalAsset(request);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                status.setVisibility(View.GONE);
            }

            @Override
            public void onReceivedError(WebView view, int code, String desc, String failingUrl) {
                Toast.makeText(MainActivity.this,
                        "连不上服务器，检查 IP、端口和电脑防火墙", Toast.LENGTH_LONG).show();
            }
        });
        web.setLongClickable(false);
        web.setOnLongClickListener(v -> true);
        web.setOnCreateContextMenuListener((view, menu, menuInfo) -> {});
        web.setHapticFeedbackEnabled(false);
        web.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) ->
                Toast.makeText(MainActivity.this, "图片已保护，不能下载",
                        Toast.LENGTH_SHORT).show());
        // The bundled page's "刷新" button calls back into Java to rebuild
        // the local UI instead of navigating to the server's (possibly old)
        // index.html.
        web.addJavascriptInterface(new Object() {
            @JavascriptInterface
            public void reloadUi() {
                ui.post(() -> {
                    if (serverBaseUrl != null) loadBundledUi(serverBaseUrl);
                });
            }
            @JavascriptInterface
            public void openSetup() {
                ui.post(MainActivity.this::showSetup);
            }
            @JavascriptInterface
            public boolean isPro() {
                return Edition.PRO;
            }
            @JavascriptInterface
            public void downloadRaw(String id, String name) {
                if (!Edition.PRO) return;
                ui.post(() -> startRawDownload(id, name));
            }
        }, "C1Host");

        adapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, new ArrayList<String>());
        list.setAdapter(adapter);
        list.setOnItemClickListener((parent, view, position, id) -> {
            if (position < 0 || position >= found.size()) return;
            Found f = found.get(position);
            ipEdit.setText(f.ip);
            portEdit.setText(String.valueOf(f.port));
            setStatus("已填入 " + f.ip + ":" + f.port + "，点「连接」进入");
        });

        scanBtn = findViewById(R.id.scan);
        findViewById(R.id.connect).setOnClickListener(v -> connect());
        scanBtn.setOnClickListener(v -> scan());

        SharedPreferences p = prefs();
        ipEdit.setText(p.getString("ip", ""));
        portEdit.setText(String.valueOf(p.getInt("port", DEFAULT_PORT)));
    }

    private SharedPreferences prefs() {
        return getSharedPreferences("c1review", MODE_PRIVATE);
    }

    private void saveAddress(String ip, int port) {
        prefs().edit().putString("ip", ip).putInt("port", port).apply();
    }

    private static int parseInt(String s, int fallback) {
        try {
            return Integer.parseInt(s.trim());
        } catch (Exception e) {
            return fallback;
        }
    }

    private void setStatus(String text) {
        status.setText(text);
    }

    private void showSetup() {
        try { web.clearCache(true); } catch (Exception ignored) {}
        web.setVisibility(View.GONE);
        setup.setVisibility(View.VISIBLE);
        setStatus("修改地址后点「连接」");
    }

    private void connect() {
        String ip = ipEdit.getText().toString().trim();
        int port = parseInt(portEdit.getText().toString(), -1);
        if (ip.isEmpty()) {
            setStatus("请填写 IP 地址");
            return;
        }
        if (port < 1 || port > 65535) {
            setStatus("端口要在 1–65535 之间");
            return;
        }
        if (ip.startsWith("http://") || ip.startsWith("https://")) {
            ip = ip.replaceFirst("^https?://", "").replaceAll("/.*$", "");
        }
        saveAddress(ip, port);
        String url = "http://" + ip + ":" + port + "/";
        setup.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        try { web.clearCache(true); } catch (Exception ignored) {}
        loadBundledUi(url);
    }

    /** High-spec edition only: download the original RAW through /raw/<id>. */
    private void startRawDownload(String id, String name) {
        if (!Edition.PRO || serverBaseUrl == null || id == null || !id.matches("[0-9a-fA-F]+")) return;
        String safe = name == null ? "" : name.replaceAll("[\\\\/:*?\"<>|\\r\\n]", "_").trim();
        if (safe.isEmpty() || safe.equals(".") || safe.equals("..")) safe = "raw-" + id;
        if (Build.VERSION.SDK_INT < 29
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    != PackageManager.PERMISSION_GRANTED) {
            pendingRawId = id;
            pendingRawName = safe;
            requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, REQ_RAW_STORAGE);
            return;
        }
        enqueueRawDownload(id, safe);
    }

    private void enqueueRawDownload(String id, String safeName) {
        try {
            String base = serverBaseUrl.endsWith("/") ? serverBaseUrl : serverBaseUrl + "/";
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(base + "raw/" + id));
            req.addRequestHeader("X-CLReview-Pro", "raw-v1");
            req.setTitle(safeName);
            req.setDescription("CL Review Pro：下载原始 RAW 文件");
            req.setMimeType("application/octet-stream");
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            req.setAllowedOverMetered(true);
            req.setAllowedOverRoaming(false);
            req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "CLReview/" + safeName);
            DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            if (dm == null) throw new IllegalStateException("DownloadManager unavailable");
            dm.enqueue(req);
            Toast.makeText(this, "开始下载 RAW：" + safeName, Toast.LENGTH_SHORT).show();
        } catch (Exception e) {
            Toast.makeText(this, "下载 RAW 失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQ_RAW_STORAGE) return;
        if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED
                && pendingRawId != null) {
            String id = pendingRawId, name = pendingRawName;
            pendingRawId = null;
            pendingRawName = null;
            enqueueRawDownload(id, name);
        } else {
            pendingRawId = null;
            pendingRawName = null;
            Toast.makeText(this, "需要存储权限才能保存 RAW 到 Downloads", Toast.LENGTH_LONG).show();
        }
    }

    /**
     * Loads the UI bundled in the APK directly via loadDataWithBaseURL, with
     * the server URL as base/history URL. The document origin is therefore
     * the server origin, so fetch('/api/...'), EventSource('/events') and
     * /img requests stay same-origin - but the HTML/JS/CSS never come from
     * the server and cannot be replaced by an old server's static files.
     */
    private void loadBundledUi(String baseUrl) {
        serverBaseUrl = baseUrl;
        try {
            String html = buildBundledPage();
            web.loadDataWithBaseURL(baseUrl, html, "text/html", "UTF-8", baseUrl);
        } catch (Exception e) {
            web.loadUrl(baseUrl);       // assets missing: fall back to server
        }
    }

    private String readAssetText(String path) throws IOException {
        try (InputStream in = getAssets().open(path)) {
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int n;
            while ((n = in.read(chunk)) > 0) buf.write(chunk, 0, n);
            return new String(buf.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    /** Bundles index.html + style.css + app.js into one self-contained page. */
    private String buildBundledPage() throws IOException {
        String html = readAssetText("web/index.html");
        String css = readAssetText("web/style.css");
        String js = readAssetText("web/app.js");
        // The native root view already applies the system-bar insets.
        String insetReset = ":root{--safe-t:0px;--safe-b:0px;--safe-l:0px;--safe-r:0px;}";
        String styleTag = "<link rel=\"stylesheet\" href=\"/style.css\">";
        if (!html.contains(styleTag)) throw new IOException("style tag not found");
        html = html.replace(styleTag, "<style>\n" + css + "\n" + insetReset + "\n</style>");
        // Don't request manifest/icons from the server; they are irrelevant
        // inside the WebView and might 404 on older servers.
        html = html.replace("<link rel=\"manifest\" href=\"/manifest.webmanifest\">\n", "");
        html = html.replace("<link rel=\"apple-touch-icon\" href=\"/icon-180.png\">\n", "");
        String scriptTag = "<script src=\"/app.js\"></script>";
        if (!html.contains(scriptTag)) throw new IOException("script tag not found");
        String safeJs = js.replace("</script", "<\\/script");
        html = html.replace(scriptTag,
                "<script>window.C1_NO_SW = true;</script>\n<script>\n" + safeJs + "\n</script>");
        return html;
    }

    // ---------------------------------------------------------- system bars
    /**
     * Android 15 draws apps edge-to-edge behind the status and navigation
     * bars, and WebView does not expose those insets to CSS safe-area env().
     * Pad our root view by the real system-bar/cutout/ime insets so the page
     * header sits below the status bar and the controls stay above the
     * gesture/three-button navigation bar. CSS safe-area vars are neutralised
     * in the bundled page (see serveLocalAsset) to avoid double padding.
     */
    private void applySystemBarInsets() {
        final View root = findViewById(R.id.root);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int left, top, right, bottom;
            if (Build.VERSION.SDK_INT >= 30) {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout()
                        | WindowInsets.Type.ime());
                left = bars.left;
                top = bars.top;
                right = bars.right;
                bottom = bars.bottom;
            } else {
                left = insets.getSystemWindowInsetLeft();
                top = insets.getSystemWindowInsetTop();
                right = insets.getSystemWindowInsetRight();
                bottom = insets.getSystemWindowInsetBottom();
            }
            v.setPadding(left, top, right, bottom);
            return insets;
        });
        root.requestApplyInsets();
    }

    // ---------------------------------------------------------- bundled UI
    /**
     * The page UI (histograms, heatmap, swipe animation, styling) ships inside
     * the APK, so client features do not depend on which server build is
     * running. Only the data endpoints (/api, /img, /events) reach the server;
     * the origin stays http://<server>:<port>/ so fetch/SSE remain same-origin.
     */
    private WebResourceResponse serveLocalAsset(WebResourceRequest request) {
        if (!"GET".equalsIgnoreCase(request.getMethod())) return null;
        String path = request.getUrl().getPath();
        if (path == null) return null;
        switch (path) {
            case "/":
            case "/index.html":
                return localIndexPage();
            case "/app.js":
                return localAsset("web/app.js", "application/javascript");
            case "/style.css":
                return localAsset("web/style.css", "text/css");
            case "/manifest.webmanifest":
                return localAsset("web/manifest.webmanifest", "application/manifest+json");
            case "/icon-180.png":
                return localAsset("web/icon-180.png", "image/png");
            case "/icon-192.png":
                return localAsset("web/icon-192.png", "image/png");
            case "/icon-512.png":
                return localAsset("web/icon-512.png", "image/png");
            case "/icon.svg":
                return localAsset("web/icon.svg", "image/svg+xml");
            case "/sw.js":
                // No-op worker: an older server's sw.js must never cache or
                // replace the UI bundled in this APK.
                return localScript("self.addEventListener('install',function(){self.skipWaiting();});");
            default:
                return null;            // /api, /img, /events -> server
        }
    }

    /**
     * Bundled index.html with the CSS safe-area variables zeroed: the native
     * root view already applies system-bar insets, so in the APK the page must
     * not add env(safe-area-inset-*) again.
     */
    private WebResourceResponse localIndexPage() {
        try (InputStream in = getAssets().open("web/index.html")) {
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int n;
            while ((n = in.read(chunk)) > 0) buf.write(chunk, 0, n);
            String html = new String(buf.toByteArray(), StandardCharsets.UTF_8);
            String reset = "<style id=\"c1-native-insets\">"
                    + ":root{--safe-t:0px;--safe-b:0px;--safe-l:0px;--safe-r:0px;}"
                    + "</style>\n</head>";
            html = html.replace("</head>", reset);
            WebResourceResponse response = new WebResourceResponse("text/html", "UTF-8",
                    new ByteArrayInputStream(html.getBytes(StandardCharsets.UTF_8)));
            Map<String, String> headers = new HashMap<>();
            headers.put("Cache-Control", "no-cache, no-store");
            response.setResponseHeaders(headers);
            return response;
        } catch (IOException e) {
            return null;
        }
    }

    private WebResourceResponse localAsset(String assetPath, String mime) {
        try {
            InputStream in = getAssets().open(assetPath);
            WebResourceResponse response = new WebResourceResponse(mime, "UTF-8", in);
            Map<String, String> headers = new HashMap<>();
            headers.put("Cache-Control", "no-cache, no-store");
            response.setResponseHeaders(headers);
            return response;
        } catch (IOException e) {
            return null;                // fall back to the server's copy
        }
    }

    private static WebResourceResponse localScript(String body) {
        return new WebResourceResponse("application/javascript", "UTF-8",
                new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
    }

    // ------------------------------------------------------------- scanning
    private void scan() {
        if (scanning) return;
        final int defaultPort = parseInt(portEdit.getText().toString(), DEFAULT_PORT);
        scanning = true;
        scanBtn.setEnabled(false);
        scanBtn.setText("扫描中…");
        adapter.clear();
        found.clear();
        adapter.notifyDataSetChanged();
        String startMsg = "正在扫描局域网…（端口 " + defaultPort + "，请稍候）";
        setStatus(startMsg);
        Toast.makeText(this, "正在扫描局域网…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            final List<Found> hits = scanLan(defaultPort);
            ui.post(() -> {
                scanning = false;
                scanBtn.setEnabled(true);
                scanBtn.setText("扫描局域网");
                found.clear();
                found.addAll(hits);
                adapter.clear();
                for (Found f : found) {
                    adapter.add(f.ip + ":" + f.port + "    ·    " + f.folder +
                            "    ·    " + f.items + " 张    ·    v" + f.version);
                }
                adapter.notifyDataSetChanged();
                final String msg;
                final String toast;
                if (found.isEmpty()) {
                    msg = "扫描结束：没有找到 CL Review 服务端\n请确认电脑端已启动、手机和电脑在同一局域网、端口为 " + defaultPort;
                    toast = "扫描结束：没有找到服务端";
                } else {
                    msg = "扫描结束：找到 " + found.size() + " 个服务端，点选后自动填入地址，再点「连接」";
                    toast = "扫描结束：找到 " + found.size() + " 个服务端";
                }
                setStatus(msg);
                Toast.makeText(MainActivity.this, toast, Toast.LENGTH_LONG).show();
            });
        }).start();
    }

    private static List<String> localPrefixes() {
        List<String> prefixes = new ArrayList<>();
        try {
            for (NetworkInterface nif : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!nif.isUp() || nif.isLoopback()) continue;
                for (InetAddress addr : Collections.list(nif.getInetAddresses())) {
                    if (!(addr instanceof Inet4Address) || addr.isLoopbackAddress()) continue;
                    String ip = addr.getHostAddress();
                    if (ip.startsWith("169.254.")) continue;
                    String prefix = ip.substring(0, ip.lastIndexOf('.') + 1);
                    if (!prefixes.contains(prefix)) prefixes.add(prefix);
                }
            }
        } catch (Exception ignored) {
        }
        return prefixes;
    }

    private List<Found> scanLan(int defaultPort) {
        List<Found> result = new ArrayList<>();
        List<String> prefixes = localPrefixes();
        if (prefixes.isEmpty()) return result;

        int[] ports;
        if (defaultPort == DEFAULT_PORT) {
            ports = new int[]{DEFAULT_PORT};
        } else {
            ports = new int[]{DEFAULT_PORT, defaultPort};
        }

        ExecutorService pool = Executors.newFixedThreadPool(48);
        CompletionService<Found> done = new ExecutorCompletionService<>(pool);
        int total = 0;
        for (String prefix : prefixes) {
            for (int i = 1; i <= 254; i++) {
                final String host = prefix + i;
                for (final int port : ports) {
                    done.submit(() -> probe(host, port));
                    total++;
                }
            }
        }
        for (int i = 0; i < total; i++) {
            try {
                Future<Found> f = done.take();
                Found hit = f.get();
                if (hit != null) result.add(hit);
            } catch (Exception ignored) {
            }
        }
        pool.shutdownNow();
        return result;
    }

    /** Identify a host: TCP open, then /api/health must carry our app marker. */
    private Found probe(String host, int port) {
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress(host, port), 150);
        } catch (Exception e) {
            return null;
        }
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://" + host + ":" + port + "/api/health").openConnection();
            c.setConnectTimeout(500);
            c.setReadTimeout(800);
            if (c.getResponseCode() != 200) return null;
            StringBuilder body = new StringBuilder();
            try (BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"))) {
                String line;
                while ((line = r.readLine()) != null && body.length() < 4096) body.append(line);
            }
            JSONObject j = new JSONObject(body.toString());
            if (!APP_ID.equals(j.optString("app"))) return null;
            Found f = new Found();
            f.ip = host;
            f.port = port;
            f.folder = j.optString("folder", "");
            f.items = j.optInt("items", 0);
            f.version = j.optString("version", "");
            return f;
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    @Override
    public void onBackPressed() {
        if (web.getVisibility() == View.VISIBLE) {
            if (web.canGoBack()) {
                web.goBack();
            } else {
                showSetup();
            }
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            try { web.clearCache(true); } catch (Exception ignored) {}
            try { web.clearHistory(); } catch (Exception ignored) {}
            web.destroy();
        }
        super.onDestroy();
    }
}
