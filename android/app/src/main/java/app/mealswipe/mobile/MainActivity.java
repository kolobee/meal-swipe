package app.mealswipe.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

public final class MainActivity extends Activity {
    private LinearLayout root;
    private WebView web;
    private Uri server;
    private GeolocationPermissions.Callback locationCallback;
    private String locationOrigin;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(250, 248, 244));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });
        setContentView(root);
        String url = getPreferences(MODE_PRIVATE).getString("server", "");
        if (url.isEmpty()) connect(""); else open(Uri.parse(url), saved);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void connect(String error) {
        if (locationCallback != null) finishLocation(false);
        root.removeAllViews();
        if (web != null) {
            web.destroy();
            web = null;
        }
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(24), dp(40), dp(24), dp(24));
        root.addView(panel);
        TextView title = new TextView(this);
        title.setText("В меню");
        title.setTextColor(Color.rgb(35, 77, 55));
        title.setTextSize(36);
        panel.addView(title);
        TextView label = new TextView(this);
        label.setText("Введите HTTPS-адрес, который компьютер показывает после запуска приложения.");
        label.setPadding(0, dp(15), 0, dp(12));
        panel.addView(label);
        EditText field = new EditText(this);
        field.setSingleLine();
        field.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        field.setHint("https://192.168.0.200:8443");
        field.setText(getPreferences(MODE_PRIVATE).getString("server", ""));
        panel.addView(field);
        Button go = new Button(this);
        go.setText("Подключиться");
        panel.addView(go);
        TextView note = new TextView(this);
        note.setText(error);
        panel.addView(note);
        go.setOnClickListener(v -> {
            Uri url = Uri.parse(field.getText().toString().trim());
            if (!"https".equals(url.getScheme()) || url.getHost() == null || url.getUserInfo() != null) {
                field.setError("Введите HTTPS-адрес сервера");
                return;
            }
            Uri base = url.buildUpon().path("/").clearQuery().fragment(null).build();
            getPreferences(MODE_PRIVATE).edit().putString("server", base.toString()).apply();
            open(base, null);
        });
    }

    private boolean own(Uri url) {
        return "https".equals(url.getScheme()) && server.getHost().equalsIgnoreCase(url.getHost())
                && (server.getPort() < 0 ? 443 : server.getPort()) == (url.getPort() < 0 ? 443 : url.getPort());
    }

    private void open(Uri base, Bundle saved) {
        server = base;
        root.removeAllViews();
        web = new WebView(this);
        root.addView(web, -1, -1);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setMixedContentMode(android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.getSettings().setUserAgentString(web.getSettings().getUserAgentString() + " MealSwipeAndroid/1");
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (!request.isForMainFrame()) return false;
                if (own(url)) {
                    if ("/android/connection".equals(url.getPath())) { view.post(() -> connect("")); return true; }
                    return false;
                }
                if ("https".equals(url.getScheme()) || "http".equals(url.getScheme())) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, url)); }
                    catch (android.content.ActivityNotFoundException ignored) { }
                }
                return true;
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) view.post(() -> {
                    if (web == view) connect("Проверьте Wi-Fi, адрес сервера и установленный сертификат домашнего сервера.");
                });
            }
            @Override public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler,
                                                    android.net.http.SslError error) {
                handler.cancel();
                if (own(Uri.parse(error.getUrl()))) view.post(() -> {
                    if (web == view) connect("Проверка HTTPS не пройдена. Установите сертификат домашнего сервера и проверьте адрес.");
                });
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback callback) {
                if (!own(Uri.parse(origin))) { callback.invoke(origin, false, false); return; }
                if (locationCallback != null) finishLocation(false);
                locationCallback = callback;
                locationOrigin = origin;
                if (canLocate()) finishLocation(true);
                else requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.ACCESS_FINE_LOCATION}, 1);
            }
        });
        if (saved == null || web.restoreState(saved) == null) web.loadUrl(base.toString());
    }

    private boolean canLocate() {
        return checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private void finishLocation(boolean granted) {
        if (locationCallback != null) locationCallback.invoke(locationOrigin, granted, false);
        locationCallback = null;
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code == 1) finishLocation(canLocate());
    }
    @Override public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack(); else super.onBackPressed();
    }
    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (web != null) web.saveState(out);
    }
    @Override protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();
    }
}
