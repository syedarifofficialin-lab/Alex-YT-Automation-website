package com.alex.ytautomation;

import android.annotation.SuppressLint;
import android.app.DownloadManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.appcompat.app.AlertDialog;
import androidx.appcompat.app.AppCompatActivity;
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends AppCompatActivity {

    private static final String PREFS = "alex_yt_prefs";
    private static final String KEY_URL = "backend_url";
    private static final String DEFAULT_URL = "http://10.0.2.2:8000";

    private WebView webView;
    private SwipeRefreshLayout swipeRefresh;
    private TextView statusBadge;
    private SharedPreferences prefs;
    private ValueCallback<Uri[]> filePathCallback;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Runnable pingTask = new Runnable() {
        @Override
        public void run() {
            pingBackend();
            mainHandler.postDelayed(this, 15000);
        }
    };

    private final ActivityResultLauncher<Intent> fileChooserLauncher =
            registerForActivityResult(new ActivityResultContracts.StartActivityForResult(), result -> {
                if (filePathCallback == null) return;
                Uri[] results = null;
                if (result.getResultCode() == RESULT_OK && result.getData() != null) {
                    Uri dataUri = result.getData().getData();
                    if (dataUri != null) {
                        results = new Uri[]{dataUri};
                    }
                }
                filePathCallback.onReceiveValue(results);
                filePathCallback = null;
            });

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        webView = findViewById(R.id.webView);
        swipeRefresh = findViewById(R.id.swipeRefresh);
        statusBadge = findViewById(R.id.statusBadge);

        findViewById(R.id.btnServer).setOnClickListener(v -> showServerUrlDialog(false));
        findViewById(R.id.btnReload).setOnClickListener(v -> loadConfiguredUrl());

        swipeRefresh.setOnRefreshListener(() -> {
            webView.reload();
            pingBackend();
        });

        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setAllowFileAccess(true);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost() != null ? uri.getHost() : "";
                if (host.contains("accounts.google.com") || host.contains("youtube.com") || host.contains("youtu.be")) {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                    return true;
                }
                return false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                swipeRefresh.setRefreshing(false);
                pingBackend();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    swipeRefresh.setRefreshing(false);
                    updateBadge(false, "Offline");
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    fileChooserLauncher.launch(params.createIntent());
                    return true;
                } catch (Exception e) {
                    filePathCallback = null;
                    Toast.makeText(MainActivity.this, "Cannot open file picker", Toast.LENGTH_SHORT).show();
                    return false;
                }
            }
        });

        webView.setDownloadListener((url, userAgent, contentDisposition, mimeType, contentLength) -> {
            try {
                DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                req.setMimeType(mimeType);
                req.addRequestHeader("User-Agent", userAgent);
                req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
                req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
                DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                if (dm != null) {
                    dm.enqueue(req);
                    Toast.makeText(this, "Downloading " + name + "…", Toast.LENGTH_SHORT).show();
                }
            } catch (Exception e) {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
            }
        });

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (webView.canGoBack()) {
                    webView.goBack();
                } else {
                    finish();
                }
            }
        });

        if (!prefs.contains(KEY_URL)) {
            showServerUrlDialog(true);
        } else {
            loadConfiguredUrl();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        mainHandler.removeCallbacks(pingTask);
        mainHandler.post(pingTask);
        webView.evaluateJavascript("if (window.loadHealth) window.loadHealth();", null);
    }

    @Override
    protected void onPause() {
        super.onPause();
        mainHandler.removeCallbacks(pingTask);
    }

    private String getBackendUrl() {
        String raw = prefs.getString(KEY_URL, DEFAULT_URL).trim();
        while (raw.endsWith("/")) {
            raw = raw.substring(0, raw.length() - 1);
        }
        return raw.isEmpty() ? DEFAULT_URL : raw;
    }

    private void loadConfiguredUrl() {
        String url = getBackendUrl();
        updateBadge(false, "Connecting…");
        webView.loadUrl(url);
    }

    private void pingBackend() {
        String base = getBackendUrl();
        executor.execute(() -> {
            try {
                HttpURLConnection conn = (HttpURLConnection) new URL(base + "/api/ping").openConnection();
                conn.setConnectTimeout(4000);
                conn.setReadTimeout(4000);
                int code = conn.getResponseCode();
                if (code == 200) {
                    BufferedReader br = new BufferedReader(new InputStreamReader(conn.getInputStream()));
                    StringBuilder sb = new StringBuilder();
                    String line;
                    while ((line = br.readLine()) != null) sb.append(line);
                    br.close();
                    JSONObject obj = new JSONObject(sb.toString());
                    boolean active = obj.optBoolean("scheduler_running", false) && obj.optBoolean("scheduler_enabled", true);
                    mainHandler.post(() -> updateBadge(true, active ? "24/7 Live ✔" : "Online (Paused)"));
                } else {
                    mainHandler.post(() -> updateBadge(false, "HTTP " + code));
                }
                conn.disconnect();
            } catch (Exception e) {
                mainHandler.post(() -> updateBadge(false, "Offline"));
            }
        });
    }

    private void updateBadge(boolean ok, String text) {
        statusBadge.setText(text);
        statusBadge.setTextColor(Color.parseColor(ok ? "#2EE59D" : "#FFB020"));
    }

    private void showServerUrlDialog(boolean isFirstRun) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (18 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad / 2, pad, 0);

        TextView hint = new TextView(this);
        hint.setText("Enter your 24/7 Cloud URL (e.g. https://your-app.onrender.com) or PC Wi-Fi URL (e.g. http://192.168.1.5:8000):");
        hint.setTextSize(13f);
        layout.addView(hint);

        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(prefs.getString(KEY_URL, DEFAULT_URL));
        layout.addView(input);

        AlertDialog.Builder builder = new AlertDialog.Builder(this)
                .setTitle("Backend Server URL")
                .setView(layout)
                .setPositiveButton("Save & Connect", (d, w) -> {
                    String val = input.getText().toString().trim();
                    if (!val.startsWith("http://") && !val.startsWith("https://")) {
                        val = "https://" + val;
                    }
                    prefs.edit().putString(KEY_URL, val).apply();
                    loadConfiguredUrl();
                });

        if (!isFirstRun) {
            builder.setNegativeButton("Cancel", null);
        } else {
            builder.setCancelable(false);
        }
        builder.show();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        executor.shutdownNow();
    }
}
