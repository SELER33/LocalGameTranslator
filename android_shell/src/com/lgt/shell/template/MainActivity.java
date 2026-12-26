package com.lgt.shell.template;

import android.app.Activity;
import android.content.res.AssetFileDescriptor;
import android.content.res.AssetManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Locale;
import java.util.Map;

/**
 * Lightweight MITNC-1.0 Android WebView shell for Tier-1 HTML5 games
 * (RPG Maker MV/MZ, TyranoBuilder, Twine, general HTML5).
 * Pure Android Framework APIs only — zero AndroidX / zero external dependencies.
 */
public class MainActivity extends Activity {
    private static final String VIRTUAL_HOST = "appassets.androidplatform.net";
    private static final String VIRTUAL_ORIGIN = "https://" + VIRTUAL_HOST + "/";
    private static final String ASSETS_PREFIX = "www/";
    private static final String CASE_MAP_ASSET = "www/_lgt_case_map.json";

    private WebView webView;
    private AssetManager assets;
    private String entryPath = "index.html";
    private final Map<String, String> lowerCaseMap = new HashMap<String, String>();
    private long lastBackMs = 0L;
    private LinearLayout virtualPad;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        hideSystemUi();

        assets = getAssets();
        loadCaseMap();

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.BLACK);
        configureWebView(webView);
        root.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
        ));

        buildVirtualOverlay(root);
        setContentView(root);

        String url = VIRTUAL_ORIGIN + encodePathSegments(entryPath);
        webView.loadUrl(url);
    }

    private void loadCaseMap() {
        InputStream in = null;
        try {
            in = assets.open(CASE_MAP_ASSET);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) != -1) {
                out.write(buf, 0, n);
            }
            JSONObject obj = new JSONObject(out.toString("UTF-8"));
            String ep = obj.optString("entry", "index.html");
            if (ep != null && !ep.isEmpty()) {
                entryPath = ep.replace('\\', '/');
            }
            JSONObject mapObj = obj.optJSONObject("map");
            if (mapObj != null) {
                Iterator<String> keys = mapObj.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    lowerCaseMap.put(k.toLowerCase(Locale.ROOT), mapObj.getString(k));
                }
            }
        } catch (Exception ignored) {
            entryPath = "index.html";
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (IOException ignored) {
                }
            }
        }
    }

    private void configureWebView(WebView wv) {
        WebSettings s = wv.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setSupportZoom(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        }

        wv.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage cm) {
                return true;
            }
        });

        wv.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null || !VIRTUAL_HOST.equalsIgnoreCase(uri.getHost())) {
                    return super.shouldInterceptRequest(view, request);
                }
                return handleVirtualAssetRequest(uri, request.getRequestHeaders());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri != null && VIRTUAL_HOST.equalsIgnoreCase(uri.getHost())) {
                    return false;
                }
                return true;
            }
        });
    }

    private WebResourceResponse handleVirtualAssetRequest(Uri uri, Map<String, String> headers) {
        String rawPath = uri.getEncodedPath();
        if (rawPath == null || rawPath.isEmpty() || "/".equals(rawPath)) {
            rawPath = "/" + entryPath;
        }
        String decoded;
        try {
            decoded = URLDecoder.decode(rawPath.replace("+", "%2B"), "UTF-8");
        } catch (Exception e) {
            decoded = rawPath;
        }
        if (decoded.startsWith("/")) {
            decoded = decoded.substring(1);
        }
        decoded = decoded.replace('\\', '/');
        if (decoded.contains("..") || decoded.startsWith("/")) {
            return emptyResponse(403, "Forbidden");
        }

        String resolved = resolveAssetRelPath(decoded);
        if (resolved == null) {
            return emptyResponse(404, "Not Found");
        }

        String assetName = ASSETS_PREFIX + resolved;
        String mime = guessMime(resolved);
        String encoding = isTextMime(mime) ? "UTF-8" : null;

        Map<String, String> respHeaders = new HashMap<String, String>();
        respHeaders.put("Access-Control-Allow-Origin", "*");
        respHeaders.put("Accept-Ranges", "bytes");
        respHeaders.put("Cache-Control", "no-store");

        String rangeHeader = null;
        if (headers != null) {
            for (Map.Entry<String, String> en : headers.entrySet()) {
                if ("range".equalsIgnoreCase(en.getKey())) {
                    rangeHeader = en.getValue();
                    break;
                }
            }
        }

        if (rangeHeader != null && rangeHeader.toLowerCase(Locale.ROOT).startsWith("bytes=")) {
            WebResourceResponse partial = tryHandleRange(assetName, mime, encoding, rangeHeader, respHeaders);
            if (partial != null) {
                return partial;
            }
        }

        try {
            InputStream stream = assets.open(assetName);
            return new WebResourceResponse(mime, encoding, 200, "OK", respHeaders, stream);
        } catch (IOException e) {
            return emptyResponse(404, "Not Found");
        }
    }

    private WebResourceResponse tryHandleRange(
            String assetName,
            String mime,
            String encoding,
            String rangeHeader,
            Map<String, String> respHeaders
    ) {
        AssetFileDescriptor afd = null;
        try {
            afd = assets.openFd(assetName);
            long total = afd.getLength();
            if (total <= 0) {
                afd.close();
                return null;
            }
            String spec = rangeHeader.substring(6).trim();
            int comma = spec.indexOf(',');
            if (comma >= 0) {
                spec = spec.substring(0, comma).trim();
            }
            int dash = spec.indexOf('-');
            if (dash < 0) {
                afd.close();
                return null;
            }
            String startStr = spec.substring(0, dash).trim();
            String endStr = spec.substring(dash + 1).trim();
            long start;
            long end;
            if (startStr.isEmpty()) {
                long suffix = Long.parseLong(endStr);
                start = Math.max(0, total - suffix);
                end = total - 1;
            } else {
                start = Long.parseLong(startStr);
                end = endStr.isEmpty() ? total - 1 : Math.min(Long.parseLong(endStr), total - 1);
            }
            if (start < 0 || start >= total || end < start) {
                afd.close();
                respHeaders.put("Content-Range", "bytes */" + total);
                return new WebResourceResponse("text/plain", "UTF-8", 416, "Range Not Satisfiable", respHeaders,
                        new ByteArrayInputStream(new byte[0]));
            }
            long len = end - start + 1;
            InputStream fis = afd.createInputStream();
            skipFully(fis, start);
            InputStream bounded = new BoundedInputStream(fis, len);
            respHeaders.put("Content-Range", "bytes " + start + "-" + end + "/" + total);
            respHeaders.put("Content-Length", String.valueOf(len));
            return new WebResourceResponse(mime, encoding, 206, "Partial Content", respHeaders, bounded);
        } catch (Exception ignored) {
            if (afd != null) {
                try {
                    afd.close();
                } catch (IOException ignored2) {
                }
            }
            return null;
        }
    }

    private static void skipFully(InputStream in, long n) throws IOException {
        long rem = n;
        while (rem > 0) {
            long skipped = in.skip(rem);
            if (skipped <= 0) {
                if (in.read() == -1) {
                    break;
                }
                rem -= 1;
            } else {
                rem -= skipped;
            }
        }
    }

    private String resolveAssetRelPath(String path) {
        if (path.isEmpty()) {
            return entryPath;
        }
        String mapped = lowerCaseMap.get(path.toLowerCase(Locale.ROOT));
        if (mapped != null) {
            return mapped;
        }
        return path;
    }

    private static WebResourceResponse emptyResponse(int status, String reason) {
        Map<String, String> headers = new HashMap<String, String>();
        headers.put("Access-Control-Allow-Origin", "*");
        return new WebResourceResponse(
                "text/plain",
                "UTF-8",
                status,
                reason,
                headers,
                new ByteArrayInputStream(new byte[0])
        );
    }

    private static String encodePathSegments(String rel) {
        String[] parts = rel.split("/");
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < parts.length; i++) {
            if (i > 0) sb.append('/');
            sb.append(Uri.encode(parts[i]));
        }
        return sb.toString();
    }

    private static boolean isTextMime(String mime) {
        return mime.startsWith("text/")
                || "application/javascript".equals(mime)
                || "application/json".equals(mime);
    }

    private static String guessMime(String path) {
        int dot = path.lastIndexOf('.');
        if (dot < 0) return "application/octet-stream";
        String ext = path.substring(dot + 1).toLowerCase(Locale.ROOT);
        switch (ext) {
            case "html":
            case "htm":
                return "text/html";
            case "js":
            case "mjs":
                return "application/javascript";
            case "css":
                return "text/css";
            case "json":
                return "application/json";
            case "png":
                return "image/png";
            case "jpg":
            case "jpeg":
                return "image/jpeg";
            case "gif":
                return "image/gif";
            case "webp":
                return "image/webp";
            case "svg":
                return "image/svg+xml";
            case "ico":
                return "image/x-icon";
            case "ogg":
            case "ogg_":
                return "audio/ogg";
            case "m4a":
            case "m4a_":
                return "audio/mp4";
            case "mp3":
                return "audio/mpeg";
            case "wav":
                return "audio/wav";
            case "mp4":
                return "video/mp4";
            case "webm":
                return "video/webm";
            case "woff":
                return "font/woff";
            case "woff2":
                return "font/woff2";
            case "ttf":
                return "font/ttf";
            case "otf":
                return "font/otf";
            case "wasm":
                return "application/wasm";
            case "rpgmvp":
            case "rpgmvo":
            case "rpgmvm":
                return "application/octet-stream";
            default:
                return "application/octet-stream";
        }
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable pillBg(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(8));
        d.setStroke(dp(1), Color.argb(120, 180, 190, 205));
        return d;
    }

    private TextView makeKeyBtn(String label, final String jsKey, final String jsCode, final int keyCode) {
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(13f);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pillBg(Color.argb(145, 38, 42, 48)));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(44), dp(38));
        lp.setMargins(dp(3), dp(3), dp(3), dp(3));
        tv.setLayoutParams(lp);
        tv.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View v, MotionEvent ev) {
                int act = ev.getActionMasked();
                if (act == MotionEvent.ACTION_DOWN) {
                    v.setBackground(pillBg(Color.argb(205, 56, 85, 115)));
                    sendJsKey("keydown", jsKey, jsCode, keyCode);
                    return true;
                } else if (act == MotionEvent.ACTION_UP || act == MotionEvent.ACTION_CANCEL) {
                    v.setBackground(pillBg(Color.argb(145, 38, 42, 48)));
                    sendJsKey("keyup", jsKey, jsCode, keyCode);
                    return true;
                }
                return false;
            }
        });
        return tv;
    }

    private void buildVirtualOverlay(FrameLayout root) {
        // Collapsible compact toolbar tucked at bottom-left
        virtualPad = new LinearLayout(this);
        virtualPad.setOrientation(LinearLayout.HORIZONTAL);
        virtualPad.setGravity(Gravity.CENTER_VERTICAL);
        virtualPad.setVisibility(View.GONE);
        virtualPad.addView(makeKeyBtn("←", "ArrowLeft", "ArrowLeft", 37));
        virtualPad.addView(makeKeyBtn("↑", "ArrowUp", "ArrowUp", 38));
        virtualPad.addView(makeKeyBtn("↓", "ArrowDown", "ArrowDown", 40));
        virtualPad.addView(makeKeyBtn("→", "ArrowRight", "ArrowRight", 39));
        virtualPad.addView(makeKeyBtn("确定", "Enter", "Enter", 13));
        virtualPad.addView(makeKeyBtn("菜单", "Escape", "Escape", 27));

        FrameLayout.LayoutParams padLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.START
        );
        padLp.setMargins(dp(56), 0, 0, dp(10));
        root.addView(virtualPad, padLp);

        // Minimal corner toggle button
        TextView toggle = new TextView(this);
        toggle.setText("键");
        toggle.setTextColor(Color.argb(220, 240, 242, 245));
        toggle.setTextSize(13f);
        toggle.setGravity(Gravity.CENTER);
        toggle.setBackground(pillBg(Color.argb(120, 35, 37, 42)));
        FrameLayout.LayoutParams togLp = new FrameLayout.LayoutParams(dp(38), dp(38), Gravity.BOTTOM | Gravity.START);
        togLp.setMargins(dp(10), 0, 0, dp(10));
        toggle.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                virtualPad.setVisibility(virtualPad.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE);
            }
        });
        root.addView(toggle, togLp);
    }

    private void sendJsKey(String type, String key, String code, int keyCode) {
        if (webView == null) return;
        String js = "(function(){try{var e=new KeyboardEvent('" + type + "',"
                + "{key:'" + key + "',code:'" + code + "',keyCode:" + keyCode
                + ",which:" + keyCode + ",bubbles:true,cancelable:true});"
                + "document.dispatchEvent(e);window.dispatchEvent(e);}catch(_){}})();";
        webView.evaluateJavascript(js, null);
    }

    private void hideSystemUi() {
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                        | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
        );
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            hideSystemUi();
        }
    }

    @Override
    public void onBackPressed() {
        sendJsKey("keydown", "Escape", "Escape", 27);
        sendJsKey("keyup", "Escape", "Escape", 27);
        long now = SystemClock.uptimeMillis();
        if (now - lastBackMs < 1800L) {
            super.onBackPressed();
        } else {
            lastBackMs = now;
            Toast.makeText(this, "再按一次返回键退出", Toast.LENGTH_SHORT).show();
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (webView != null) webView.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        hideSystemUi();
        if (webView != null) webView.onResume();
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    private static final class BoundedInputStream extends FilterInputStream {
        private long remaining;

        BoundedInputStream(InputStream in, long remaining) {
            super(in);
            this.remaining = remaining;
        }

        @Override
        public int read() throws IOException {
            if (remaining <= 0) return -1;
            int b = super.read();
            if (b >= 0) remaining--;
            return b;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            if (remaining <= 0) return -1;
            int toRead = (int) Math.min(len, remaining);
            int n = super.read(b, off, toRead);
            if (n > 0) remaining -= n;
            return n;
        }
    }
}
