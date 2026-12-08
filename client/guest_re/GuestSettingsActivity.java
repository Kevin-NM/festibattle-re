package re.fest.guest.setup;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.system.ErrnoException;
import android.system.Os;
import android.text.InputType;
import android.util.Log;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.TextView;

import java.io.IOException;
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

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        preferences = getSharedPreferences("lan-server", MODE_PRIVATE);
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        int padding = Math.round(24 * getResources().getDisplayMetrics().density);
        form.setPadding(padding, padding, padding, padding);
        TextView title = new TextView(this);
        title.setText("Guest RE");
        title.setTextSize(24);
        form.addView(title);
        address = new EditText(this);
        address.setSingleLine();
        address.setInputType(InputType.TYPE_CLASS_PHONE);
        address.setHint("本機伺服器 IPv4 位址");
        address.setText(preferences.getString("address", ""));
        form.addView(address);
        port = new EditText(this);
        port.setSingleLine();
        port.setInputType(InputType.TYPE_CLASS_NUMBER);
        port.setHint("HTTPS 通訊埠");
        port.setText(preferences.getString("port", "443"));
        form.addView(port);
        TextView languageLabel = new TextView(this);
        languageLabel.setText("遊戲文字");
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
        start.setText("連線");
        start.setOnClickListener(view -> connect(start));
        form.addView(start);
        status = new TextView(this);
        form.addView(status);
        setContentView(form);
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
            status.setText("正在準備安裝包內的資產…");
            ASSET_IMPORT.execute(() -> {
                try {
                    GuestAssets.prepare(this, percent -> runOnUiThread(() ->
                        status.setText("正在準備安裝包內的資產… " + percent + "%")));
                    runOnUiThread(() -> launchGame(start, ipv4, serverPort, portText, gameLanguage));
                } catch (IOException error) {
                    Log.e("GuestRE", "Could not prepare installed assets", error);
                    runOnUiThread(() -> {
                        status.setText("無法準備本機資產。請確認已安裝完整 APK 組，並保留足夠空間。");
                        start.setEnabled(true);
                    });
                }
            });
        } catch (IllegalArgumentException invalid) {
            status.setText("請輸入區網 IPv4 位址和有效的 HTTPS 通訊埠。");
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
                status.setText("正在設定遊戲文字語言…");
                ASSET_IMPORT.execute(() -> {
                    String failure = registerLanguage(gameLanguage);
                    runOnUiThread(() -> {
                        if (isFinishing() || isDestroyed()) {
                            return;
                        }
                        if (failure != null) {
                            status.setText(failure);
                            start.setEnabled(true);
                            return;
                        }
                        preferences.edit().putString("address", ipv4).putString("port", portText)
                            .putString("language", gameLanguage).apply();
                        GuestNpcRoomButton.install(getApplication());
                        Intent game = new Intent().setClassName(this, "jp.colopl.app.activity.StartActivity");
                        startActivity(game);
                        finish();
                    });
                });
            });
        } catch (ErrnoException error) {
            start.setEnabled(true);
            status.setText("無法設定本機伺服器位址。");
        } catch (IOException error) {
            start.setEnabled(true);
            status.setText("無法設定遊戲內網頁的本機連線。");
        }
    }

    /**
     * Tells the local server which language this device reads. The server keeps
     * the choice per LAN address and serves translated game data to it.
     * Returns null on success, otherwise the message to show.
     */
    private static String registerLanguage(String gameLanguage) {
        try {
            HttpsURLConnection request = GuestWebRoute.openGameApi("/re/game-language?lang=" + gameLanguage);
            try {
                int code = request.getResponseCode();
                if (code == 200 || (code == 404 && LANGUAGES[0].equals(gameLanguage))) {
                    return null;  // A server without language support only has Japanese.
                }
                Log.w("GuestRE", "Game language request returned HTTP " + code);
                return code == 404 ? "這台伺服器不支援中文。請更新伺服器，或改選日本語。"
                                   : "伺服器無法設定遊戲文字語言（HTTP " + code + "）。";
            } finally {
                request.disconnect();
            }
        } catch (IOException error) {
            Log.w("GuestRE", "Could not set the game language", error);
            return "無法連到本機伺服器。請確認位址、通訊埠，並確認伺服器已啟動。";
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
        if (!(octets[0] == 10
            || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
            || (octets[0] == 192 && octets[1] == 168))) {
            throw new IllegalArgumentException();
        }
        return octets[0] + "." + octets[1] + "." + octets[2] + "." + octets[3];
    }
}
