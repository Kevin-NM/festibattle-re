package re.fest.guest.setup;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.system.ErrnoException;
import android.system.Os;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

public final class GuestSettingsActivity extends Activity {
    private EditText address;
    private EditText port;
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
        Button start = new Button(this);
        start.setText("連線");
        start.setOnClickListener(view -> connect());
        form.addView(start);
        status = new TextView(this);
        form.addView(status);
        setContentView(form);
    }

    private void connect() {
        try {
            String ipv4 = privateAddress(address.getText().toString().trim());
            int serverPort = Integer.parseInt(port.getText().toString().trim());
            if (serverPort < 1 || serverPort > 65535) {
                throw new IllegalArgumentException();
            }
            String portText = Integer.toString(serverPort);
            Os.setenv("FESTI_GUEST_ADDRESS", ipv4, true);
            Os.setenv("FESTI_GUEST_PORT", portText, true);
            preferences.edit().putString("address", ipv4).putString("port", portText).apply();
            Intent game = new Intent().setClassName(this, "jp.colopl.app.activity.StartActivity");
            startActivity(game);
            finish();
        } catch (IllegalArgumentException invalid) {
            status.setText("請輸入區網 IPv4 位址和有效的 HTTPS 通訊埠。");
        } catch (ErrnoException error) {
            status.setText("無法儲存本機伺服器設定。");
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
