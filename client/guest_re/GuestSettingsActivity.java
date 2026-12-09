package re.fest.guest.setup;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.system.ErrnoException;
import android.system.Os;
import android.text.InputType;
import android.util.Log;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class GuestSettingsActivity extends Activity {
    private static final ExecutorService ASSET_IMPORT = Executors.newSingleThreadExecutor();
    /** Game text languages the local server knows; the first is the original Japanese. */
    static final String[] LANGUAGES = {"ja", "zh-TW"};
    private static final String[] LANGUAGE_NAMES = {"日本語", "繁體中文"};
    private EditText address;
    private EditText port;
    private RadioGroup language;
    private TextView status;
    private SharedPreferences preferences;
    /** HTTPS port of the chosen language; a standalone server has one per language. */
    private volatile int languagePort;
    /** The server wants every connection through GuestRelay (standalone server). */
    private volatile boolean deviceRelay;

    /** Launcher text in Japanese, then Traditional Chinese. */
    private static String both(String japanese, String chinese) {
        return japanese + "\n" + chinese;
    }

    private static String label(String japanese, String chinese) {
        return japanese + "（" + chinese + "）";
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        preferences = getSharedPreferences("lan-server", MODE_PRIVATE);
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        int padding = Math.round(24 * getResources().getDisplayMetrics().density);
        form.setPadding(padding, padding, padding, padding);
        TextView title = new TextView(this);
        title.setText(getTitle());
        title.setTextSize(24);
        form.addView(title);
        address = new EditText(this);
        address.setSingleLine();
        address.setInputType(InputType.TYPE_CLASS_PHONE);
        address.setHint(label("サーバーの IPv4 アドレス", "伺服器 IPv4 位址"));
        address.setText(preferences.getString("address", ""));
        form.addView(address);
        port = new EditText(this);
        port.setSingleLine();
        port.setInputType(InputType.TYPE_CLASS_NUMBER);
        port.setHint(label("HTTPS ポート", "HTTPS 通訊埠"));
        port.setText(preferences.getString("port", "443"));
        form.addView(port);
        TextView languageLabel = new TextView(this);
        languageLabel.setText(label("ゲームの言語", "遊戲文字"));
        form.addView(languageLabel);
        language = new RadioGroup(this);
        language.setOrientation(LinearLayout.HORIZONTAL);
        String saved = preferences.getString("language", LANGUAGES[0]);
        for (int i = 0; i < LANGUAGES.length; i++) {
            RadioButton option = new RadioButton(this);
            option.setId(View.generateViewId());
            option.setText(LANGUAGE_NAMES[i]);
            language.addView(option);
            if (i == 0 || LANGUAGES[i].equals(saved)) {
                language.check(option.getId());
            }
        }
        form.addView(language);
        Button start = new Button(this);
        start.setText(label("接続", "連線"));
        start.setOnClickListener(view -> connect(start));
        form.addView(start);
        status = new TextView(this);
        form.addView(status);
        // Android 15 draws apps edge to edge: drop the action bar (the form has
        // its own title) and keep the form clear of the system bars, the cutout
        // and the keyboard; scroll when it does not fit (landscape, small screens).
        if (getActionBar() != null) {
            getActionBar().hide();
        }
        ScrollView page = new ScrollView(this);
        page.setFillViewport(true);
        page.addView(form);
        page.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            } else {
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            }
            return insets;
        });
        setContentView(page);
    }

    private void connect(Button start) {
        try {
            String ipv4 = privateAddress(address.getText().toString().trim());
            int serverPort = Integer.parseInt(port.getText().toString().trim());
            if (serverPort < 1 || serverPort > 65535) {
                throw new IllegalArgumentException();
            }
            String portText = Integer.toString(serverPort);
            String gameLanguage = selectedLanguage();
            start.setEnabled(false);
            launchGame(start, ipv4, serverPort, portText, gameLanguage);
        } catch (IllegalArgumentException invalid) {
            status.setText(both("サーバーの IPv4 アドレスと正しい HTTPS ポートを入力してください。",
                                "請輸入伺服器的 IPv4 位址和有效的 HTTPS 通訊埠。"));
        }
    }

    private String selectedLanguage() {
        int index = language.indexOfChild(language.findViewById(language.getCheckedRadioButtonId()));
        return LANGUAGES[Math.max(index, 0)];
    }

    private void launchGame(Button start, String ipv4, int serverPort, String portText, String gameLanguage) {
        if (isFinishing() || isDestroyed()) {
            return;
        }
        try {
            Os.setenv("FESTI_GUEST_ADDRESS", ipv4, true);
            Os.setenv("FESTI_GUEST_PORT", portText, true);
            GuestWebRoute.configure(ipv4, serverPort, getMainExecutor(), () -> {
                if (isFinishing() || isDestroyed()) {
                    return;
                }
                status.setText(both("アセットを準備しています…", "正在準備遊戲資料…"));
                ASSET_IMPORT.execute(() -> {
                    // Assets first (the one-APK build asks the server where to
                    // download them), then the game text language.
                    String failure = prepareAssets();
                    if (failure == null) {
                        runOnUiThread(() -> status.setText(
                            both("ゲームの言語を設定しています…", "正在設定遊戲文字語言…")));
                        failure = registerLanguage(gameLanguage, serverPort);
                    }
                    String result = failure;
                    runOnUiThread(() -> {
                        if (isFinishing() || isDestroyed()) {
                            return;
                        }
                        if (result != null) {
                            status.setText(result);
                            start.setEnabled(true);
                            return;
                        }
                        int gamePort = languagePort;
                        if (gamePort == serverPort && !deviceRelay) {
                            startGame(ipv4, portText, gameLanguage);
                            return;
                        }
                        // A standalone server answers each language on its own
                        // port, and tells phones apart only by the relay's key.
                        try {
                            String target = deviceRelay ? "127.0.0.1" : ipv4;
                            int targetPort = deviceRelay
                                ? GuestRelay.start(ipv4, gamePort, deviceKey()) : gamePort;
                            Os.setenv("FESTI_GUEST_ADDRESS", target, true);
                            Os.setenv("FESTI_GUEST_PORT", Integer.toString(targetPort), true);
                            GuestWebRoute.configure(target, targetPort, getMainExecutor(),
                                () -> startGame(ipv4, portText, gameLanguage));
                        } catch (ErrnoException | IOException error) {
                            start.setEnabled(true);
                            status.setText(both("サーバーのアドレスを設定できませんでした。", "無法設定伺服器位址。"));
                        }
                    });
                });
            });
        } catch (ErrnoException error) {
            start.setEnabled(true);
            status.setText(both("サーバーのアドレスを設定できませんでした。", "無法設定伺服器位址。"));
        } catch (IOException error) {
            start.setEnabled(true);
            status.setText(both("ゲーム内ページの接続を設定できませんでした。", "無法設定遊戲內網頁的連線。"));
        }
    }

    /** Unpacks or downloads the game assets; returns null on success, otherwise the message to show. */
    private String prepareAssets() {
        try {
            GuestAssets.prepare(this, this::packUrl, percent -> runOnUiThread(() ->
                status.setText(both("アセットを準備しています… ", "正在準備遊戲資料… ") + percent + "%")));
            return null;
        } catch (IOException error) {
            Log.e("GuestRE", "Could not prepare the game assets", error);
            return both("アセットを準備できませんでした。ネットワークと空き容量を確認して、もう一度お試しください。",
                        "無法準備遊戲資料。請確認網路連線和剩餘空間後再試一次。");
        }
    }

    /** Download address of one asset pack, from the server (one-APK build only). */
    private String packUrl(String pack) throws IOException {
        HttpsURLConnection request = GuestWebRoute.openGameApi("/re/asset-url?pack=" + pack);
        try {
            int code = request.getResponseCode();
            if (code != 200) {
                throw new IOException("The server names no asset download (HTTP " + code + ")");
            }
            return new JSONObject(readSmall(request.getInputStream())).getString("url");
        } catch (JSONException invalid) {
            throw new IOException("Invalid asset download answer", invalid);
        } finally {
            request.disconnect();
        }
    }

    private void startGame(String ipv4, String portText, String gameLanguage) {
        if (isFinishing() || isDestroyed()) {
            return;
        }
        preferences.edit().putString("address", ipv4).putString("port", portText)
            .putString("language", gameLanguage).apply();
        GuestNpcRoomButton.install(getApplication());
        Intent game = new Intent().setClassName(this, "jp.colopl.app.activity.StartActivity");
        startActivity(game);
        finish();
    }

    /**
     * Tells the server which language this device reads, then copies the
     * asset manifest and UI text bundles of that language into the game cache.
     * A LAN server keeps the choice per address; a standalone server names the
     * HTTPS port of that language instead (languagePort). Returns null on
     * success, otherwise the message to show.
     */
    private String registerLanguage(String gameLanguage, int serverPort) {
        languagePort = serverPort;
        deviceRelay = false;
        JSONObject answer;
        try {
            HttpsURLConnection request = GuestWebRoute.openGameApi("/re/game-language?lang=" + gameLanguage);
            try {
                int code = request.getResponseCode();
                if (code == 404 && LANGUAGES[0].equals(gameLanguage)) {
                    return null;  // A server without language support only has Japanese.
                }
                if (code != 200) {
                    Log.w("GuestRE", "Game language request returned HTTP " + code);
                    return code == 404
                        ? both("このサーバーは中国語に対応していません。サーバーを更新するか、日本語を選んでください。",
                               "這台伺服器不支援中文。請更新伺服器，或改選日本語。")
                        : both("サーバーでゲームの言語を設定できませんでした（HTTP " + code + "）。",
                               "伺服器無法設定遊戲文字語言（HTTP " + code + "）。");
                }
                answer = new JSONObject(readSmall(request.getInputStream()));
                int named = answer.optInt("port", serverPort);
                if (named < 1 || named > 65535) {
                    throw new JSONException("bad port " + named);
                }
                languagePort = named;
                deviceRelay = answer.optBoolean("deviceRelay", false);
            } finally {
                request.disconnect();
            }
        } catch (IOException | JSONException error) {
            Log.w("GuestRE", "Could not set the game language", error);
            return both("サーバーに接続できません。アドレスとポート、サーバーが起動しているか確認してください。",
                        "無法連到伺服器。請確認位址、通訊埠，並確認伺服器已啟動。");
        }
        File files = getExternalFilesDir(null);
        if (files == null) {
            return both("Guest RE のストレージにアクセスできません。", "無法存取 Guest RE 的儲存空間。");
        }
        try {
            GuestUiText.install(files.toPath().resolve("cache/caches"), answer, percent -> runOnUiThread(() ->
                status.setText(both("ゲームのテキストを準備しています… ", "正在準備遊戲文字… ") + percent + "%")));
            return null;
        } catch (IOException error) {
            Log.w("GuestRE", "Could not install the game text files", error);
            return both("ゲームのテキストをダウンロードできませんでした。サーバーの起動と空き容量を確認してください。",
                        "無法下載遊戲文字檔案。請確認伺服器已啟動，並保留足夠空間。");
        }
    }

    /** Random key of this install, sent by GuestRelay so the server knows the device. */
    private String deviceKey() {
        String key = preferences.getString("device-key", "");
        if (!key.matches("[0-9a-f]{64}")) {
            byte[] random = new byte[32];
            new SecureRandom().nextBytes(random);
            StringBuilder hex = new StringBuilder(64);
            for (byte value : random) {
                hex.append(String.format(Locale.ROOT, "%02x", value & 0xff));
            }
            key = hex.toString();
            preferences.edit().putString("device-key", key).commit();
        }
        return key;
    }

    private static String readSmall(InputStream input) throws IOException {
        try (InputStream body = input) {
            ByteArrayOutputStream text = new ByteArrayOutputStream();
            byte[] buffer = new byte[4096];
            int count;
            while ((count = body.read(buffer)) != -1) {
                if (text.size() + count > 1 << 20) {
                    throw new IOException("The game language answer is too large");
                }
                text.write(buffer, 0, count);
            }
            return new String(text.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private static String privateAddress(String text) {
        String[] parts = text.split("\\.", -1);
        if (parts.length != 4) {
            throw new IllegalArgumentException();
        }
        int[] octets = new int[4];
        for (int i = 0; i < parts.length; i++) {
            if (!parts[i].matches("[0-9]{1,3}")) {
                throw new IllegalArgumentException();
            }
            octets[i] = Integer.parseInt(parts[i]);
            if (octets[i] > 255) {
                throw new IllegalArgumentException();
            }
        }
        // Private LAN ranges, and 100.64.0.0/10 for a server on a Tailscale network.
        if (!(octets[0] == 10
            || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
            || (octets[0] == 192 && octets[1] == 168)
            || (octets[0] == 100 && octets[1] >= 64 && octets[1] <= 127))) {
            throw new IllegalArgumentException();
        }
        return octets[0] + "." + octets[1] + "." + octets[2] + "." + octets[3];
    }
}
