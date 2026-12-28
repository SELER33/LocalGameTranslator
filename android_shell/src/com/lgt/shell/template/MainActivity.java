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
import android.widget.HorizontalScrollView;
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
 * Lightweight MITNC-1.0 Android WebView shell for Tier-1 HTML5 games.
 */
public class MainActivity extends Activity {
    private static final String VIRTUAL_HOST = "appassets.androidplatform.net";
    private static final String VIRTUAL_ORIGIN = "https://" + VIRTUAL_HOST + "/";
    private static final String ASSETS_PREFIX = "www/";
    private static final String CASE_MAP_ASSET = "www/_lgt_case_map.json";

    private static final float[] PAD_ALPHAS = new float[]{0.88f, 0.56f, 0.28f};

    private WebView webView;
    private AssetManager assets;
    private String entryPath = "index.html";
    private final Map<String, String> lowerCaseMap = new HashMap<String, String>();
    private long lastBackMs = 0L;

    private boolean padVisible = false;
    private boolean extraVisible = false;
    private boolean wasdMode = false;
    private boolean shiftLocked = false;
    private boolean ctrlLocked = false;
    private int opacityIndex = 0;

    private LinearLayout dpadPanel;
    private LinearLayout actionPanel;
    private HorizontalScrollView extraScroll;
    private TextView btnMore;
    private TextView btnAlpha;
    private TextView btnShift;
    private TextView btnCtrl;
    private TextView btnDpadMode;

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

    private static final class Press {
        final String key, code;
        final int number, idle;
        final View button;
        Press(View view, String k, String c, int n, int color) {
            button = view; key = k; code = c; number = n; idle = color;
        }
    }

    private final Map<Integer, Press> fingers = new HashMap<>();
    private final Map<Integer, Runnable> pending = new HashMap<>();
    private final View[] directions = new View[4];
    private final java.util.Set<View> strip = new java.util.HashSet<>();
    private final java.util.Set<Integer> sliding = new java.util.HashSet<>();

    private boolean held(int number) {
        for (Press p : fingers.values()) if (p.number == number) return true;
        return false;
    }

    private void press(int id, Press p, int color) {
        boolean alreadyDown = held(p.number);
        fingers.put(id, p);
        p.button.setBackground(pillBg(color));
        if (!alreadyDown) sendJsKey("keydown", p.key, p.code, p.number);
    }

    private void lift(int id) {
        pending.remove(id);
        Press p = fingers.remove(id);
        if (p == null) return;
        if (!held(p.number)) sendJsKey("keyup", p.key, p.code, p.number);
        for (Press other : fingers.values()) if (other.button == p.button) return;
        p.button.setBackground(pillBg(p.idle));
    }

    private void releaseAllKeys() {
        sliding.clear();
        pending.clear();
        for (int id : new java.util.ArrayList<Integer>(fingers.keySet())) lift(id);
        releaseLockedModifiers();
    }

    private int directionAt(View from, MotionEvent ev, int index) {
        int[] xy = new int[2];
        from.getLocationOnScreen(xy);
        float x = xy[0] + ev.getX(index) * dpadPanel.getScaleX();
        float y = xy[1] + ev.getY(index) * dpadPanel.getScaleY();
        for (int d = 0; d < directions.length; d++) {
            View b = directions[d];
            b.getLocationOnScreen(xy);
            if (x >= xy[0] && x < xy[0] + b.getWidth() * dpadPanel.getScaleX()
                    && y >= xy[1] && y < xy[1] + b.getHeight() * dpadPanel.getScaleY()) return d;
        }
        return -1;
    }

    private void steer(int id, int dir, int idle, int color) {
        Press old = fingers.get(id);
        if (dir >= 0 && old != null && old.button == directions[dir]) return;
        lift(id);
        if (dir < 0) return;
        String key = (wasdMode ? new String[]{"w","s","a","d"}
                               : new String[]{"ArrowUp","ArrowDown","ArrowLeft","ArrowRight"})[dir];
        int number = (wasdMode ? new int[]{87,83,65,68} : new int[]{38,40,37,39})[dir];
        press(id, new Press(directions[dir], key, wasdMode ? "Key" + key.toUpperCase(Locale.US) : key,
                number, idle), color);
    }

    // Mapping is local to this APK, keyed by original button code.
    private final Map<TextView, Press> defaults = new java.util.LinkedHashMap<>();
    private final Map<View, Press> bindings = new HashMap<>();
    private final Map<TextView, String> labels = new HashMap<>();

    private void bindKey(TextView button, int n) {
        Press def = defaults.get(button);
        String label = labels.get(button);
        Press binding = def;
        if ((n >= 65 && n <= 90) || (n >= 48 && n <= 57)) {
            label = Character.toString((char) n);
            binding = new Press(button, label.toLowerCase(Locale.US),
                    (n >= 65 ? "Key" : "Digit") + label, n, def.idle);
        }
        bindings.put(button, binding);
        button.setText(label);
    }

    private void applyControlPreset(int preset) {
        TextView[] buttons = defaults.keySet().toArray(new TextView[0]);
        if (preset == 0) {
            wasdMode = false;
            getPreferences(MODE_PRIVATE).edit().putBoolean("wasd", false).apply();
            if (btnDpadMode != null) btnDpadMode.setText("十");
            for (TextView button : buttons) saveBinding(button, 0);
            Toast.makeText(this, "已应用预设：RPGM 探索（默认）", Toast.LENGTH_SHORT).show();
        } else if (preset == 1) {
            wasdMode = false;
            getPreferences(MODE_PRIVATE).edit().putBoolean("wasd", false).apply();
            if (btnDpadMode != null) btnDpadMode.setText("十");
            int[] vnKeys = new int[]{0, 0, 'H', 'S', 'L', 'A', 0, 0};
            for (int i = 0; i < buttons.length; i++) {
                saveBinding(buttons[i], i < vnKeys.length ? vnKeys[i] : 0);
            }
            Toast.makeText(this, "已应用预设：视觉小说（H隐藏/S存档/L读档/A自动）", Toast.LENGTH_SHORT).show();
        } else if (preset == 2) {
            wasdMode = true;
            getPreferences(MODE_PRIVATE).edit().putBoolean("wasd", true).apply();
            if (btnDpadMode != null) btnDpadMode.setText("W");
            int[] actKeys = new int[]{'J', 'K', 'L', 'U', 'I', 'O', 0, 0};
            for (int i = 0; i < buttons.length; i++) {
                saveBinding(buttons[i], i < actKeys.length ? actKeys[i] : 0);
            }
            Toast.makeText(this, "已应用预设：动作类（WASD + J/K/L/U/I/O）", Toast.LENGTH_SHORT).show();
        }
    }

    private void configureKeys() {
        releaseAllKeys();
        final TextView[] buttons = defaults.keySet().toArray(new TextView[0]);
        final String[] presets = new String[]{
            "预设：RPGM 探索（默认）",
            "预设：视觉小说（快进/隐藏/存取档）",
            "预设：动作类（WASD + J/K/L/U/I/O）"
        };
        final String[] rows = new String[presets.length + buttons.length + 1];
        System.arraycopy(presets, 0, rows, 0, presets.length);
        for (int i = 0; i < buttons.length; i++)
            rows[presets.length + i] = labels.get(buttons[i]) + "   →   " + buttons[i].getText();
        rows[rows.length - 1] = "恢复全部默认键位";
        new android.app.AlertDialog.Builder(this).setTitle("主操作区按键与预设")
            .setItems(rows, new android.content.DialogInterface.OnClickListener() {
                @Override public void onClick(android.content.DialogInterface dialog, int which) {
                    if (which < presets.length) {
                        applyControlPreset(which);
                        return;
                    }
                    if (which == rows.length - 1) {
                        for (TextView button : buttons) saveBinding(button, 0);
                        return;
                    }
                    final TextView chosen = buttons[which - presets.length];
                    final String symbols = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
                    String[] choices = new String[symbols.length() + 1];
                    choices[0] = "默认 · " + labels.get(chosen);
                    for (int i = 0; i < symbols.length(); i++) choices[i+1] = symbols.substring(i, i+1);
                    new android.app.AlertDialog.Builder(MainActivity.this)
                        .setTitle("替换按键 · " + labels.get(chosen))
                        .setItems(choices, new android.content.DialogInterface.OnClickListener() {
                            @Override public void onClick(android.content.DialogInterface d, int pos) {
                                saveBinding(chosen, pos == 0 ? 0 : symbols.charAt(pos - 1));
                            }
                        }).setNegativeButton("取消", null).show();
                }
            }).setNegativeButton("关闭", null).show();
    }

    private void saveBinding(TextView button, int n) {
        getPreferences(MODE_PRIVATE).edit().putInt("mapping_" + defaults.get(button).number, n).apply();
        bindKey(button, n);
    }

    private TextView makeKeyBtn(String label, final String jsKey, final String jsCode, final int keyCode, int wDp, int hDp, final int baseColor, final int pressColor) {
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(12f);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pillBg(baseColor));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(wDp), dp(hDp));
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        tv.setLayoutParams(lp);
        if (hDp == 38) {
            defaults.put(tv, new Press(tv, jsKey, jsCode, keyCode, baseColor));
            labels.put(tv, label);
            bindKey(tv, getPreferences(MODE_PRIVATE).getInt("mapping_" + keyCode, 0));
        }
        tv.setOnTouchListener(new View.OnTouchListener() {
            @Override public boolean onTouch(final View v, MotionEvent ev) {
                int act = ev.getActionMasked();
                final int id = ev.getPointerId(ev.getActionIndex());
                if (act == MotionEvent.ACTION_DOWN || act == MotionEvent.ACTION_POINTER_DOWN) {
                    final Press p = bindings.containsKey(v) ? bindings.get(v) : new Press(v, jsKey, jsCode, keyCode, baseColor);
                    if (strip.contains(v)) {
                        Runnable task = new Runnable() {
                            @Override public void run() {
                                if (pending.get(id) != this) return;
                                pending.remove(id);
                                press(id, p, pressColor);
                            }
                        };
                        pending.put(id, task);
                        v.postDelayed(task, android.view.ViewConfiguration.getTapTimeout());
                    } else press(id, p, pressColor);
                } else if (act == MotionEvent.ACTION_MOVE) {
                    for (int i = 0; i < ev.getPointerCount(); i++) {
                        if (ev.getX(i) < 0 || ev.getX(i) >= v.getWidth()
                                || ev.getY(i) < 0 || ev.getY(i) >= v.getHeight()) lift(ev.getPointerId(i));
                    }
                } else if (act == MotionEvent.ACTION_UP || act == MotionEvent.ACTION_POINTER_UP) {
                    Runnable task = pending.get(id);
                    if (task != null) task.run();
                    lift(id);
                } else if (act == MotionEvent.ACTION_CANCEL) {
                    for (int i = 0; i < ev.getPointerCount(); i++) lift(ev.getPointerId(i));
                }
                return true;
            }
        });
        return tv;
    }

    private TextView makeKeyBtn(String label, String jsKey, String jsCode, int keyCode) {
        return makeKeyBtn(label, jsKey, jsCode, keyCode, 46, 38,
                Color.argb(150, 38, 42, 48), Color.argb(215, 56, 85, 115));
    }

    private TextView makeDpadBtn(String label, final int dir) {
        final int baseColor = Color.argb(150, 38, 42, 48);
        final int pressColor = Color.argb(215, 56, 85, 115);
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(14f);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pillBg(baseColor));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(46), dp(40));
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        tv.setLayoutParams(lp);
        directions[dir] = tv;
        tv.setOnTouchListener(new View.OnTouchListener() {
            @Override public boolean onTouch(View v, MotionEvent ev) {
                int act = ev.getActionMasked();
                int id = ev.getPointerId(ev.getActionIndex());
                if (act == MotionEvent.ACTION_DOWN || act == MotionEvent.ACTION_POINTER_DOWN) {
                    sliding.add(id);
                    steer(id, dir, baseColor, pressColor);
                } else if (act == MotionEvent.ACTION_MOVE) {
                    for (int i = 0; i < ev.getPointerCount(); i++) {
                        int finger = ev.getPointerId(i);
                        if (sliding.contains(finger)) steer(finger, directionAt(v, ev, i), baseColor, pressColor);
                    }
                } else if (act == MotionEvent.ACTION_UP || act == MotionEvent.ACTION_POINTER_UP) {
                    sliding.remove(id);
                    lift(id);
                } else if (act == MotionEvent.ACTION_CANCEL) {
                    for (int i = 0; i < ev.getPointerCount(); i++) {
                        sliding.remove(ev.getPointerId(i));
                        lift(ev.getPointerId(i));
                    }
                }
                return true;
            }
        });
        return tv;
    }

    private View makeSpacer(int wDp, int hDp) {
        View sp = new View(this);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(wDp), dp(hDp));
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        sp.setLayoutParams(lp);
        return sp;
    }

    private TextView makeSmallCtrlPill(String label, int wDp, int hDp) {
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextColor(Color.argb(230, 240, 242, 245));
        tv.setTextSize(12f);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pillBg(Color.argb(135, 35, 37, 42)));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(wDp), dp(hDp));
        lp.setMargins(dp(2), 0, dp(2), 0);
        tv.setLayoutParams(lp);
        return tv;
    }

    private TextView makeLockModifierBtn(final String baseLabel, final String jsKey, final String jsCode, final int keyCode, final boolean isShift) {
        final TextView tv = new TextView(this);
        tv.setText(baseLabel);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(12f);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pillBg(Color.argb(150, 38, 42, 48)));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(48), dp(38));
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        tv.setLayoutParams(lp);
        tv.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (isShift) {
                    shiftLocked = !shiftLocked;
                    updateModifierVisual(tv, baseLabel, shiftLocked);
                    sendJsKey(shiftLocked ? "keydown" : "keyup", jsKey, jsCode, keyCode);
                } else {
                    ctrlLocked = !ctrlLocked;
                    updateModifierVisual(tv, baseLabel, ctrlLocked);
                    sendJsKey(ctrlLocked ? "keydown" : "keyup", jsKey, jsCode, keyCode);
                }
            }
        });
        return tv;
    }

    private void updateModifierVisual(TextView tv, String baseLabel, boolean locked) {
        if (tv == null) return;
        tv.setText(locked ? baseLabel + "●" : baseLabel);
        tv.setBackground(pillBg(locked ? Color.argb(215, 146, 116, 48) : Color.argb(150, 38, 42, 48)));
    }

    private void releaseLockedModifiers() {
        if (shiftLocked) {
            shiftLocked = false;
            updateModifierVisual(btnShift, "冲刺", false);
            sendJsKey("keyup", "Shift", "ShiftLeft", 16);
        }
        if (ctrlLocked) {
            ctrlLocked = false;
            updateModifierVisual(btnCtrl, "快进", false);
            sendJsKey("keyup", "Control", "ControlLeft", 17);
        }
    }

    private void applyOverlayOpacity() {
        float a = PAD_ALPHAS[opacityIndex];
        if (dpadPanel != null) dpadPanel.setAlpha(a);
        if (actionPanel != null) actionPanel.setAlpha(a);
        if (extraScroll != null) extraScroll.setAlpha(a);
    }

    private void syncOverlayVisibility() {
        int vis = padVisible ? View.VISIBLE : View.GONE;
        if (dpadPanel != null) dpadPanel.setVisibility(vis);
        if (actionPanel != null) actionPanel.setVisibility(vis);
        if (btnMore != null) btnMore.setVisibility(vis);
        if (btnAlpha != null) btnAlpha.setVisibility(vis);
        if (extraScroll != null) extraScroll.setVisibility(padVisible && extraVisible ? View.VISIBLE : View.GONE);
        if (!padVisible) {
            releaseAllKeys();
        }
    }

    private void buildVirtualOverlay(FrameLayout root) {
        wasdMode = getPreferences(MODE_PRIVATE).getBoolean("wasd", false);
        opacityIndex = getPreferences(MODE_PRIVATE).getInt("opacity", 0);
        // Left D-Pad
        dpadPanel = new LinearLayout(this);
        dpadPanel.setOrientation(LinearLayout.VERTICAL);
        dpadPanel.setGravity(Gravity.CENTER);

        LinearLayout dRow1 = new LinearLayout(this);
        dRow1.setOrientation(LinearLayout.HORIZONTAL);
        dRow1.addView(makeSpacer(46, 40));
        dRow1.addView(makeDpadBtn("↑", 0));
        dRow1.addView(makeSpacer(46, 40));

        LinearLayout dRow2 = new LinearLayout(this);
        dRow2.setOrientation(LinearLayout.HORIZONTAL);
        dRow2.addView(makeDpadBtn("←", 2));
        btnDpadMode = new TextView(this);
        btnDpadMode.setText(wasdMode ? "W" : "十");
        btnDpadMode.setTextColor(Color.argb(230, 220, 226, 236));
        btnDpadMode.setTextSize(12f);
        btnDpadMode.setGravity(Gravity.CENTER);
        btnDpadMode.setBackground(pillBg(Color.argb(125, 48, 52, 60)));
        LinearLayout.LayoutParams modeLp = new LinearLayout.LayoutParams(dp(46), dp(40));
        modeLp.setMargins(dp(2), dp(2), dp(2), dp(2));
        btnDpadMode.setLayoutParams(modeLp);
        btnDpadMode.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                wasdMode = !wasdMode;
                getPreferences(MODE_PRIVATE).edit().putBoolean("wasd", wasdMode).apply();
                btnDpadMode.setText(wasdMode ? "W" : "十");
                Toast.makeText(MainActivity.this, wasdMode ? "方向键已切换为 WASD" : "方向键已切换为箭头", Toast.LENGTH_SHORT).show();
            }
        });
        dRow2.addView(btnDpadMode);
        dRow2.addView(makeDpadBtn("→", 3));

        LinearLayout dRow3 = new LinearLayout(this);
        dRow3.setOrientation(LinearLayout.HORIZONTAL);
        dRow3.addView(makeSpacer(46, 40));
        dRow3.addView(makeDpadBtn("↓", 1));
        dRow3.addView(makeSpacer(46, 40));

        dpadPanel.addView(dRow1);
        dpadPanel.addView(dRow2);
        dpadPanel.addView(dRow3);

        FrameLayout.LayoutParams dpadLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.START
        );
        dpadLp.setMargins(dp(10), 0, 0, dp(48));
        root.addView(dpadPanel, dpadLp);

        // Right action cluster
        actionPanel = new LinearLayout(this);
        actionPanel.setOrientation(LinearLayout.VERTICAL);
        actionPanel.setGravity(Gravity.END);

        LinearLayout aRow1 = new LinearLayout(this);
        aRow1.setOrientation(LinearLayout.HORIZONTAL);
        aRow1.addView(makeKeyBtn("确定", "Enter", "Enter", 13, 48, 38,
                Color.argb(185, 56, 85, 115), Color.argb(230, 74, 112, 150)));
        aRow1.addView(makeKeyBtn("取消", "Escape", "Escape", 27, 48, 38,
                Color.argb(185, 138, 51, 51), Color.argb(230, 174, 68, 68)));
        aRow1.addView(makeKeyBtn("Z", "z", "KeyZ", 90));
        aRow1.addView(makeKeyBtn("X", "x", "KeyX", 88));

        LinearLayout aRow2 = new LinearLayout(this);
        aRow2.setOrientation(LinearLayout.HORIZONTAL);
        btnShift = makeLockModifierBtn("冲刺", "Shift", "ShiftLeft", 16, true);
        btnCtrl = makeLockModifierBtn("快进", "Control", "ControlLeft", 17, false);
        aRow2.addView(btnShift);
        aRow2.addView(btnCtrl);
        aRow2.addView(makeKeyBtn("空格", " ", "Space", 32));
        aRow2.addView(makeKeyBtn("Tab", "Tab", "Tab", 9));

        actionPanel.addView(aRow1);
        actionPanel.addView(aRow2);

        FrameLayout.LayoutParams actLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.END
        );
        actLp.setMargins(0, 0, dp(10), dp(8));
        root.addView(actionPanel, actLp);

        // Extra keys strip
        extraScroll = new HorizontalScrollView(this);
        extraScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout extraRow = new LinearLayout(this);
        extraRow.setOrientation(LinearLayout.HORIZONTAL);
        extraRow.setGravity(Gravity.CENTER_VERTICAL);
        extraRow.setPadding(dp(4), dp(2), dp(4), dp(2));

        String[] exLabels = new String[]{
                "PgUp", "PgDn", "Q", "W", "E", "R", "A", "S", "D", "F", "C", "V",
                "1", "2", "3", "4", "5", "6", "Alt", "F1", "F2", "F5"
        };
        String[] exKeys = new String[]{
                "PageUp", "PageDown", "q", "w", "e", "r", "a", "s", "d", "f", "c", "v",
                "1", "2", "3", "4", "5", "6", "Alt", "F1", "F2", "F5"
        };
        String[] exCodes = new String[]{
                "PageUp", "PageDown", "KeyQ", "KeyW", "KeyE", "KeyR", "KeyA", "KeyS", "KeyD", "KeyF", "KeyC", "KeyV",
                "Digit1", "Digit2", "Digit3", "Digit4", "Digit5", "Digit6", "AltLeft", "F1", "F2", "F5"
        };
        int[] exKeyCodes = new int[]{
                33, 34, 81, 87, 69, 82, 65, 83, 68, 70, 67, 86,
                49, 50, 51, 52, 53, 54, 18, 112, 113, 116
        };
        int exBase = Color.argb(150, 38, 42, 48);
        int exPress = Color.argb(215, 56, 85, 115);
        for (int i = 0; i < exLabels.length; i++) {
            View button = makeKeyBtn(exLabels[i], exKeys[i], exCodes[i], exKeyCodes[i], 42, 34, exBase, exPress);
            strip.add(button);
            extraRow.addView(button);
        }
        extraScroll.addView(extraRow);

        FrameLayout.LayoutParams exLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP | Gravity.CENTER_HORIZONTAL
        );
        exLp.setMargins(dp(10), dp(8), dp(10), 0);
        root.addView(extraScroll, exLp);

        // Master control bar
        LinearLayout ctrlBar = new LinearLayout(this);
        ctrlBar.setOrientation(LinearLayout.HORIZONTAL);
        ctrlBar.setGravity(Gravity.CENTER_VERTICAL);

        TextView toggle = makeSmallCtrlPill("键", 38, 34);
        toggle.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                padVisible = !padVisible;
                if (padVisible && !getPreferences(MODE_PRIVATE).getBoolean("keyTip", false)) {
                    Toast.makeText(MainActivity.this, "长按「更多」可自定义主按键", Toast.LENGTH_SHORT).show();
                    getPreferences(MODE_PRIVATE).edit().putBoolean("keyTip", true).apply();
                }
                syncOverlayVisibility();
            }
        });

        btnMore = makeSmallCtrlPill("更多", 44, 34);
        btnMore.setContentDescription("更多按键，长按可改键");
        btnMore.setOnLongClickListener(new View.OnLongClickListener() {
            @Override public boolean onLongClick(View v) {
                configureKeys();
                return true;
            }
        });
        btnMore.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (extraVisible) {
                    pending.clear();
                    for (int id : new java.util.ArrayList<Integer>(fingers.keySet()))
                        if (strip.contains(fingers.get(id).button)) lift(id);
                }
                extraVisible = !extraVisible;
                syncOverlayVisibility();
            }
        });

        btnAlpha = makeSmallCtrlPill("透", 34, 34);
        btnAlpha.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                opacityIndex = (opacityIndex + 1) % PAD_ALPHAS.length;
                getPreferences(MODE_PRIVATE).edit().putInt("opacity", opacityIndex).apply();
                applyOverlayOpacity();
            }
        });

        ctrlBar.addView(toggle);
        ctrlBar.addView(btnMore);
        ctrlBar.addView(btnAlpha);

        FrameLayout.LayoutParams ctrlLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.START
        );
        ctrlLp.setMargins(dp(8), 0, 0, dp(8));
        root.addView(ctrlBar, ctrlLp);
        View.OnLayoutChangeListener fit = new View.OnLayoutChangeListener() {
            @Override public void onLayoutChange(View view, int l, int t, int r, int b,
                    int oldL, int oldT, int oldR, int oldB) {
                float available = Math.max(0f, root.getWidth() - dp(24));
                float scale = Math.min(1f, available / (float) dp(358));
                for (View panel : new View[]{dpadPanel, actionPanel, ctrlBar}) {
                    panel.setPivotX(panel == actionPanel ? panel.getWidth() : 0);
                    panel.setPivotY(panel.getHeight());
                    panel.setScaleX(scale);
                    panel.setScaleY(scale);
                }
            }
        };
        root.addOnLayoutChangeListener(fit);
        dpadPanel.addOnLayoutChangeListener(fit);
        actionPanel.addOnLayoutChangeListener(fit);
        ctrlBar.addOnLayoutChangeListener(fit);

        applyOverlayOpacity();
        syncOverlayVisibility();
    }

    private static String escapeJsSingle(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("'", "\\'");
    }

    private void sendJsKey(String type, String key, String code, int keyCode) {
        if (webView == null) return;
        boolean sKey = shiftLocked;
        boolean cKey = ctrlLocked;
        boolean aKey = held(18);
        String safeType = escapeJsSingle(type);
        String safeKey = escapeJsSingle(key);
        String safeCode = escapeJsSingle(code);
        String js = "(function(){try{var kc=" + keyCode + ";"
                + "var e=new KeyboardEvent('" + safeType + "',"
                + "{key:'" + safeKey + "',code:'" + safeCode + "',keyCode:kc,which:kc,"
                + "shiftKey:" + sKey + ",ctrlKey:" + cKey + ",altKey:" + aKey + ","
                + "bubbles:true,cancelable:true});"
                + "try{Object.defineProperty(e,'keyCode',{get:function(){return kc;}});}catch(_1){}"
                + "try{Object.defineProperty(e,'which',{get:function(){return kc;}});}catch(_2){}"
                + "var target=document.activeElement||document.body||document;"
                + "var down=window.__lgtDown||(window.__lgtDown=Object.create(null));"
                + "if(e.type==='keyup'){if(!down[kc])return;delete down[kc];}"
                + "if(target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)){"
                + "if(e.type==='keydown')return;target=document;}"
                + "if(e.type==='keydown')down[kc]=true;"
                + "target.dispatchEvent(e);}catch(_){}})();";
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
        if (!hasFocus) releaseAllKeys();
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
        releaseAllKeys();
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
