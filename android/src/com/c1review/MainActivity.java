package com.c1review;

import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.View;
import android.view.WindowManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;
import android.widget.Toast;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/**
 * Thin WebView shell around the review server.
 *
 * On first launch it scans the local /24 for a host answering on PORT and
 * remembers the address; the gear button lets you type one by hand.
 */
public class MainActivity extends android.app.Activity {

    private static final int PORT = 6866;
    // Capture One's own "Publish to web" page is served on a port it picks;
    // 5566 is what this machine used. Both kinds of server are accepted.
    private static final int[] C1_PORTS = {5566, 8080, 8081, 8090, 8765};
    private static final String PREFS = "c1review";
    private static final String KEY_URL = "server_url";

    private WebView web;
    private TextView status;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        web = findViewById(R.id.web);
        status = findViewById(R.id.status);
        Button settings = findViewById(R.id.settings);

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
                status.setVisibility(View.GONE);
            }

            @Override
            public void onReceivedError(WebView view, int code, String desc, String failingUrl) {
                showStatus("连不上服务器\n" + failingUrl + "\n点右上角 ⚙ 改地址，或检查防火墙");
            }
        });

        settings.setOnClickListener(v -> askAddress());

        String saved = prefs().getString(KEY_URL, null);
        if (saved != null && !saved.isEmpty()) {
            load(saved);
        } else {
            discover();
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private void load(String url) {
        showStatus("正在连接 " + url);
        web.loadUrl(url);
    }

    private void showStatus(String text) {
        status.setText(text);
        status.setVisibility(View.VISIBLE);
    }

    private void save(String url) {
        prefs().edit().putString(KEY_URL, url).apply();
        load(url);
    }

    private void askAddress() {
        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("http://192.168.1.10:6866/  或  http://192.168.1.10:5566/");
        String current = prefs().getString(KEY_URL, "");
        input.setText(current);
        input.setSelection(input.getText().length());

        new AlertDialog.Builder(this)
                .setTitle("服务器地址")
                .setMessage("填局域网地址：我们的服务（端口 6866）或 Capture One 发布页地址都可以")
                .setView(input)
                .setPositiveButton("保存", (d, w) -> {
                    String url = input.getText().toString().trim();
                    if (url.isEmpty()) {
                        discover();
                        return;
                    }
                    if (!url.startsWith("http")) url = "http://" + url;
                    if (!url.endsWith("/")) url = url + "/";
                    save(url);
                })
                .setNeutralButton("自动查找", (d, w) -> {
                    prefs().edit().remove(KEY_URL).apply();
                    discover();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    // ------------------------------------------------------------ discovery
    private void discover() {
        showStatus("正在查找局域网里的服务器…");
        new Thread(() -> {
            String found = scan();
            ui.post(() -> {
                if (found == null) {
                    showStatus("没有找到服务器\n点右上角 ⚙ 手动填地址");
                } else {
                    save(found);
                }
            });
        }).start();
    }

    private String scan() {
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
        if (prefixes.isEmpty()) return null;

        // Our own server first (it is the one with the tailored UI), then the
        // Capture One publishing page.
        String mine = scanPorts(prefixes, new int[]{PORT});
        if (mine != null) return mine;
        return scanPorts(prefixes, C1_PORTS);
    }

    private String scanPorts(List<String> prefixes, int[] ports) {
        ExecutorService pool = Executors.newFixedThreadPool(48);
        CompletionService<String> done = new ExecutorCompletionService<>(pool);
        int total = 0;
        for (String prefix : prefixes) {
            for (int i = 1; i <= 254; i++) {
                final String host = prefix + i;
                for (final int port : ports) {
                    done.submit(() -> {
                        try (Socket socket = new Socket()) {
                            socket.connect(new InetSocketAddress(host, port), 180);
                        } catch (Exception e) {
                            return null;
                        }
                        // Port is open: make sure it really serves a page.
                        try {
                            java.net.HttpURLConnection c = (java.net.HttpURLConnection)
                                    new java.net.URL("http://" + host + ":" + port + "/").openConnection();
                            c.setConnectTimeout(700);
                            c.setReadTimeout(700);
                            c.setInstanceFollowRedirects(false);
                            int code = c.getResponseCode();
                            c.disconnect();
                            if (code >= 200 && code < 400) {
                                return "http://" + host + ":" + port + "/";
                            }
                        } catch (Exception ignored) {
                        }
                        return null;
                    });
                    total++;
                }
            }
        }
        for (int i = 0; i < total; i++) {
            try {
                Future<String> f = done.take();
                String url = f.get();
                if (url != null) {
                    pool.shutdownNow();
                    return url;
                }
            } catch (Exception ignored) {
            }
        }
        pool.shutdownNow();
        return null;
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) {
            web.goBack();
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
