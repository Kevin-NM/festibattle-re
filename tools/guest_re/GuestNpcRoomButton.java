package re.fest.guest.setup;

import android.app.Activity;
import android.app.Application;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.system.Os;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;

/** Displays the local lobby's NPC control on the RE private-room screen. */
final class GuestNpcRoomButton implements Application.ActivityLifecycleCallbacks {
    private static final String GAME_ACTIVITY = "jp.colopl.app.activity.StartActivity";
    private static final String NPC_PATH = "/api/custom-match/npcs";
    private static final long POLL_MS = 1500;
    private static boolean installed;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final Runnable tick = this::refresh;
    private Activity game;
    private LinearLayout control;
    private Button button;
    private Button modeButton;
    private View divider;
    private RoomState state;
    private boolean busy;
    private boolean fillMode;
    private String modeRoom;
    private long pollAfter;
    private String authorization;

    static void install(Application application) {
        if (!installed) {
            installed = true;
            application.registerActivityLifecycleCallbacks(new GuestNpcRoomButton());
        }
    }

    @Override
    public void onActivityResumed(Activity activity) {
        if (!GAME_ACTIVITY.equals(activity.getClass().getName())) {
            return;
        }
        game = activity;
        pollAfter = 0;
        ui.removeCallbacks(tick);
        ui.post(tick);
    }

    @Override
    public void onActivityPaused(Activity activity) {
        if (activity == game) {
            ui.removeCallbacks(tick);
            game = null;
            state = null;
            if (control != null && control.getParent() instanceof ViewGroup) {
                ((ViewGroup) control.getParent()).removeView(control);
            }
            control = null;
        }
    }

    @Override public void onActivityCreated(Activity activity, Bundle state) {}
    @Override public void onActivityStarted(Activity activity) {}
    @Override public void onActivityStopped(Activity activity) {}
    @Override public void onActivitySaveInstanceState(Activity activity, Bundle state) {}
    @Override public void onActivityDestroyed(Activity activity) {}

    private boolean roomVisible() {
        return game != null && "1".equals(Os.getenv("FESTI_NPC_ROOM"));
    }

    private void refresh() {
        if (roomVisible()) {
            if (!busy && SystemClock.uptimeMillis() >= pollAfter) {
                request(null, -1);
            }
        } else {
            state = null;
            pollAfter = 0;
            render();
        }
        ui.postDelayed(tick, 300);
    }

    private void request(RoomState previous, int count) {
        Activity requestedFrom = game;
        busy = true;
        if (previous != null) {
            render();
        }
        network.execute(() -> {
            RoomState updated = null;
            try {
                updated = loadState(previous, count);
            } catch (IOException | JSONException unavailable) {
                authorization = null;
            }
            RoomState result = updated;
            ui.post(() -> {
                busy = false;
                pollAfter = SystemClock.uptimeMillis() + POLL_MS;
                if (requestedFrom == game && roomVisible()) {
                    if (result != null && !result.roomId.equals(modeRoom)) {
                        modeRoom = result.roomId;
                        fillMode = false;
                    }
                    state = result;
                    render();
                }
            });
        });
    }

    private RoomState loadState(RoomState previous, int count) throws IOException, JSONException {
        if (authorization == null) {
            HttpsURLConnection login = GuestWebRoute.openGameApi("/api/user/login");
            try {
                send(login, "application/msgpack", new byte[]{(byte) 0x80});
                if (login.getResponseCode() != 200) {
                    throw new IOException("The local login was unavailable");
                }
                authorization = login.getHeaderField("Authorization");
                if (authorization == null) {
                    throw new IOException("The local login returned no session");
                }
            } finally {
                login.disconnect();
            }
        }

        HttpsURLConnection request = GuestWebRoute.openGameApi(NPC_PATH);
        try {
            request.setRequestProperty("Authorization", authorization);
            if (previous != null) {
                JSONObject selection = new JSONObject();
                selection.put("roomId", previous.roomId);
                selection.put("count", count);
                send(request, "application/json", selection.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = request.getResponseCode();
            if (status == 404 || status == 409) {
                return null;
            }
            if (status != 200) {
                throw new IOException("The NPC control was unavailable");
            }
            try (InputStream input = request.getInputStream()) {
                ByteArrayOutputStream body = new ByteArrayOutputStream();
                byte[] chunk = new byte[256];
                int read;
                while ((read = input.read(chunk)) != -1) {
                    if (body.size() + read > 2048) {
                        throw new IOException("The NPC response exceeded the expected size");
                    }
                    body.write(chunk, 0, read);
                }
                JSONObject data = new JSONObject(new String(body.toByteArray(), StandardCharsets.UTF_8));
                return new RoomState(data.getString("roomId"), data.getInt("count"),
                                     data.getInt("maxCount"), data.getBoolean("editable"));
            }
        } finally {
            request.disconnect();
        }
    }

    private static void send(HttpsURLConnection connection, String contentType, byte[] wire) throws IOException {
        connection.setRequestMethod("POST");
        connection.setDoOutput(true);
        connection.setRequestProperty("Content-Type", contentType);
        connection.setFixedLengthStreamingMode(wire.length);
        try (OutputStream stream = connection.getOutputStream()) {
            stream.write(wire);
        }
    }

    private void render() {
        if (!roomVisible() || state == null) {
            if (control != null) {
                control.setVisibility(View.GONE);
            }
            return;
        }
        FrameLayout frame = game.findViewById(android.R.id.content);
        if (frame == null || frame.getWidth() == 0 || frame.getWidth() >= frame.getHeight()) {
            return;
        }
        if (control == null || control.getParent() != frame) {
            installControl(frame);
        }
        int width = frame.getWidth();
        int height = frame.getHeight();
        FrameLayout.LayoutParams layout = new FrameLayout.LayoutParams(
            Math.round(width * 0.173f), Math.round(height * 0.041f), Gravity.TOP | Gravity.LEFT);
        layout.leftMargin = Math.round(width * 0.559f);
        layout.topMargin = Math.round(height * 0.584f);
        control.setLayoutParams(layout);
        GradientDrawable capsule = new GradientDrawable();
        capsule.setColor(state.count == 0 ? Color.WHITE : 0xffe0f9fa);
        capsule.setStroke(Math.max(1, width / 450), state.count == 0 ? 0xff6a5bbd : 0xff139ba5);
        capsule.setCornerRadius(layout.height / 2f);
        control.setBackground(capsule);
        button.setTextSize(TypedValue.COMPLEX_UNIT_PX, width * 0.026f);
        modeButton.setTextSize(TypedValue.COMPLEX_UNIT_PX, width * 0.020f);
        modeButton.setLayoutParams(new LinearLayout.LayoutParams(
            Math.round(width * 0.045f), ViewGroup.LayoutParams.MATCH_PARENT));
        String count = "NPC " + state.count + "/" + state.maxCount;
        boolean full = state.count >= state.maxCount;
        String action = full ? "NPC解除" : fillMode ? "一括追加" : "NPC追加";
        button.setText(state.editable ? action : count);
        if (state.editable) {
            button.setContentDescription(action + "、" + count);
        } else {
            button.setContentDescription(count);
        }
        divider.setVisibility(state.editable ? View.VISIBLE : View.GONE);
        modeButton.setVisibility(state.editable ? View.VISIBLE : View.GONE);
        modeButton.setText(state.count == 0 ? "▾" : state.count + " ▾");
        modeButton.setContentDescription(fillMode ? "1体ずつ追加に切り替える" : "一括追加に切り替える");
        modeButton.setEnabled(state.editable && !full);
        button.setEnabled(state.editable && !busy);
        control.setVisibility(View.VISIBLE);
    }

    private void installControl(FrameLayout frame) {
        control = new LinearLayout(game);
        control.setOrientation(LinearLayout.HORIZONTAL);
        control.setGravity(Gravity.CENTER_VERTICAL);
        control.setElevation(4 * frame.getResources().getDisplayMetrics().density);
        button = roomButton();
        control.addView(button, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1));
        divider = new View(game);
        divider.setBackgroundColor(0x556a5bbd);
        control.addView(divider, new LinearLayout.LayoutParams(1, frame.getWidth() / 28));
        modeButton = roomButton();
        control.addView(modeButton);
        button.setOnClickListener(view -> {
            if (canChangeCount()) {
                int count = state.count >= state.maxCount ? 0 : fillMode ? state.maxCount : state.count + 1;
                request(state, count);
            }
        });
        button.setOnLongClickListener(view -> {
            if (canChangeCount() && state.count > 0) {
                request(state, 0);
                return true;
            }
            return false;
        });
        modeButton.setOnClickListener(view -> {
            fillMode = !fillMode;
            render();
        });
        frame.addView(control);
    }

    private boolean canChangeCount() {
        return roomVisible() && state != null && state.editable && !busy;
    }

    private Button roomButton() {
        Button result = new Button(game);
        result.setAllCaps(false);
        result.setSingleLine();
        result.setIncludeFontPadding(false);
        result.setTextLocale(Locale.JAPAN);
        result.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        result.setTextColor(0xff25264a);
        result.setBackgroundColor(Color.TRANSPARENT);
        result.setMinWidth(0);
        result.setMinimumWidth(0);
        result.setMinHeight(0);
        result.setMinimumHeight(0);
        result.setPadding(0, 0, 0, 0);
        result.setGravity(Gravity.CENTER);
        return result;
    }

    private static final class RoomState {
        final String roomId;
        final int count;
        final int maxCount;
        final boolean editable;

        RoomState(String roomId, int count, int maxCount, boolean editable) {
            this.roomId = roomId;
            this.count = count;
            this.maxCount = maxCount;
            this.editable = editable;
        }
    }
}
