package com.c1review;

import android.app.Activity;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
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
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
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
    private Button gear;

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
        setContentView(R.layout.activity_main);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        setup = findViewById(R.id.setup);
        ipEdit = findViewById(R.id.ip);
        portEdit = findViewById(R.id.port);
        status = findViewById(R.id.status);
        list = findViewById(R.id.list);
        web = findViewById(R.id.web);
        gear = findViewById(R.id.gear);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        web.setBackgroundColor(Color.parseColor("#0d0f12"));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                String host = view.getUrl();
                if (host != null && host.startsWith("http")) {
                    saveAddress(ipEdit.getText().toString().trim(),
                            parseInt(portEdit.getText().toString(), DEFAULT_PORT));
                }
            }

            @Override
            public void onReceivedError(WebView view, int code, String desc, String failingUrl) {
                Toast.makeText(MainActivity.this,
                        "连不上服务器，检查 IP、端口和电脑防火墙", Toast.LENGTH_LONG).show();
            }
        });

        adapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, new ArrayList<String>());
        list.setAdapter(adapter);
        list.setOnItemClickListener((parent, view, position, id) -> {
            if (position < 0 || position >= found.size()) return;
            Found f = found.get(position);
            ipEdit.setText(f.ip);
            portEdit.setText(String.valueOf(f.port));
            setStatus("已填入 " + f.ip + ":" + f.port + "，点「连接」进入");
        });

        findViewById(R.id.connect).setOnClickListener(v -> connect());
        findViewById(R.id.scan).setOnClickListener(v -> scan());
        gear.setOnClickListener(v -> showSetup());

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
        gear.setVisibility(View.GONE);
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
        gear.setVisibility(View.VISIBLE);
        web.setVisibility(View.VISIBLE);
        web.loadUrl(url);
    }

    // ------------------------------------------------------------- scanning
    private void scan() {
        final int defaultPort = parseInt(portEdit.getText().toString(), DEFAULT_PORT);
        scan(defaultPort);
    }

    private void scan(final int defaultPort) {
        setStatus("正在扫描局域网…");
        adapter.clear();
        found.clear();
        new Thread(() -> {
            final List<Found> hits = scanLan(defaultPort);
            ui.post(() -> {
                found.clear();
                found.addAll(hits);
                adapter.clear();
                for (Found f : found) {
                    adapter.add(f.ip + ":" + f.port + "    ·    " + f.folder +
                            "    ·    " + f.items + " 张    ·    v" + f.version);
                }
                adapter.notifyDataSetChanged();
                setStatus(found.isEmpty()
                        ? "没有找到 C1 Local Review 服务端"
                        : "找到 " + found.size() + " 个服务端，点选后自动填入地址");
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
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
