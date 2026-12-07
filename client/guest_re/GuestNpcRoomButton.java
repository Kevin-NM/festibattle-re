package re.fest.guest.setup;

import android.app.Activity;
import android.app.Application;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;

/** Connects the native room control to the local lobby API. */
final class GuestNpcRoomButton implements Application.ActivityLifecycleCallbacks {
    private static final String GAME_ACTIVITY = "jp.colopl.app.activity.StartActivity";
    private static final String NPC_PATH = "/api/custom-match/npcs";
    private static final String SETTINGS_PATH = "/api/custom-match/battle-settings";
    private static final long POLL_MS = 1500;
    private static boolean installed;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    // Keep the process-owned pipe alive while the Unity button can send actions.
    private final ParcelFileDescriptor actionWriter;
    private final InputStream actions;
    private final Runnable tick = this::refresh;
    private Activity game;
    private RoomState state;
    private boolean busy;
    private boolean fillMode;
    private String modeRoom;
    private long pollAfter;
    private long pressedAt;
    private String authorization;
    private String published = "";
    private GuestBattleSettings settings;
    private boolean settingsAvailable;
    private boolean settingsProbeRunning;
    private long settingsProbeAfter;
    private int roomGeneration;

    static void install(Application application) {
        if (installed) {
            return;
        }
        ParcelFileDescriptor[] pipe = null;
        GuestNpcRoomButton listener;
        try {
            pipe = ParcelFileDescriptor.createPipe();
            listener = new GuestNpcRoomButton(pipe);
        } catch (IOException | ErrnoException failure) {
            if (pipe != null) {
                for (ParcelFileDescriptor end : pipe) {
                    try { end.close(); } catch (IOException ignored) {}
                }
            }
            return;
        }
        installed = true;
        application.registerActivityLifecycleCallbacks(listener);
        new Thread(listener::readActions, "RE room NPC actions").start();
    }

    private GuestNpcRoomButton(ParcelFileDescriptor[] pipe) throws ErrnoException {
        actionWriter = pipe[1];
        Os.fcntlInt(actionWriter.getFileDescriptor(), OsConstants.F_SETFL, OsConstants.O_NONBLOCK);
        Os.setenv("FESTI_NPC_ACTION_FD", Integer.toString(actionWriter.getFd()), true);
        actions = new BufferedInputStream(new ParcelFileDescriptor.AutoCloseInputStream(pipe[0]));
    }

    private void readActions() {
        try {
            int action;
            while ((action = actions.read()) != -1) {
                final int event = action;
                long time = SystemClock.uptimeMillis();
                ui.post(() -> perform(event, time));
            }
        } catch (IOException closed) {
            ui.post(() -> {
                state = null;
                render();
            });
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
            leaveSettings();
            render();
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
            if (!settingsAvailable && !settingsProbeRunning && SystemClock.uptimeMillis() >= settingsProbeAfter) {
                probeSettings();
            }
        } else {
            state = null;
            pollAfter = 0;
            leaveSettings();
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
        JSONObject selection = null;
        if (previous != null) {
            selection = new JSONObject();
            selection.put("roomId", previous.roomId);
            selection.put("count", count);
        }
        RoomResponse response = requestJson(NPC_PATH, selection, 2048);
        if (response.status == 404 || response.status == 409) {
            return null;
        }
        if (response.status != 200) {
            throw new IOException("The NPC control was unavailable");
        }
        JSONObject data = response.data;
        return new RoomState(data.getString("roomId"), data.getInt("count"),
                             data.getInt("maxCount"), data.getBoolean("editable"));
    }

    private RoomResponse requestJson(String path, JSONObject selection, int limit) throws IOException, JSONException {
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

        HttpsURLConnection request = GuestWebRoute.openGameApi(path);
        try {
            request.setRequestProperty("Authorization", authorization);
            if (selection != null) {
                send(request, "application/json", selection.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = request.getResponseCode();
            if (status != 200) {
                if (status == 401) {
                    authorization = null;
                }
                return new RoomResponse(status, null);
            }
            try (InputStream input = request.getInputStream()) {
                ByteArrayOutputStream body = new ByteArrayOutputStream();
                byte[] chunk = new byte[256];
                int read;
                while ((read = input.read(chunk)) != -1) {
                    if (body.size() + read > limit) {
                        throw new IOException("The room response exceeded the expected size");
                    }
                    body.write(chunk, 0, read);
                }
                return new RoomResponse(status, new JSONObject(new String(body.toByteArray(), StandardCharsets.UTF_8)));
            }
        } finally {
            request.disconnect();
        }
    }

    private void probeSettings() {
        settingsProbeRunning = true;
        int generation = roomGeneration;
        requestSettings(null, response -> {
            if (generation != roomGeneration) {
                return;
            }
            settingsProbeRunning = false;
            settingsProbeAfter = SystemClock.uptimeMillis() + POLL_MS;
            if (response.status == 200 && roomVisible()) {
                setSettingsAvailable(true);
            }
        });
    }

    private void leaveSettings() {
        if (settings != null) {
            settings.close();
            settings = null;
        }
        if (settingsAvailable || settingsProbeRunning) {
            roomGeneration++;
            settingsProbeRunning = false;
            settingsProbeAfter = 0;
            setSettingsAvailable(false);
        }
    }

    private void setSettingsAvailable(boolean available) {
        try {
            Os.setenv("FESTI_ROOM_SETTINGS_CONTROL", available ? "1" : "0", true);
            settingsAvailable = available;
        } catch (ErrnoException ignored) {
            // Retry on the next room update.
        }
    }

    private void requestSettings(JSONObject selection, java.util.function.Consumer<RoomResponse> callback) {
        network.execute(() -> {
            RoomResponse response;
            try {
                response = requestJson(SETTINGS_PATH, selection, 32768);
            } catch (IOException | JSONException unavailable) {
                authorization = null;
                response = new RoomResponse(0, null);
            }
            RoomResponse result = response;
            ui.post(() -> callback.accept(result));
        });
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
        String display = "";
        if (roomVisible() && state != null) {
            boolean full = state.count >= state.maxCount;
            boolean editable = state.editable && !busy;
            String label = "NPC " + state.count + "/" + state.maxCount;
            if (state.editable) {
                label = full ? "NPC解除" : fillMode ? "一括追加" : "NPC追加";
                if (!full) {
                    String suffix = (state.count == 0 ? "" : Integer.toString(state.count)) + "▼";
                    label += " <size=75%>" + suffix + "</size>";
                }
            }
            display = (editable ? "1" : "0") + label;
        } else {
            pressedAt = 0;
        }
        if (!display.equals(published)) {
            try {
                Os.setenv("FESTI_NPC_CONTROL", display, true);
                published = display;
            } catch (ErrnoException ignored) {
                // Retry on the next room update.
            }
        }
    }

    private void perform(int action, long time) {
        if (action == 'S') {
            if (roomVisible() && settingsAvailable && settings == null) {
                settings = new GuestBattleSettings(game, this::requestSettings, () -> settings = null);
                settings.open();
            }
            return;
        }
        if (!roomVisible() || state == null || !state.editable || busy) {
            pressedAt = 0;
            return;
        }
        if (action == 'P') {
            pressedAt = time;
            return;
        }
        if (pressedAt == 0) {
            return;
        }
        boolean held = time - pressedAt >= 500;
        pressedAt = 0;
        boolean full = state.count >= state.maxCount;
        if (action == 'M' && !full) {
            fillMode = !fillMode;
            render();
        } else if (action == 'A' || full) {
            int count = full || (held && state.count > 0) ? 0 : fillMode ? state.maxCount : state.count + 1;
            request(state, count);
        }
    }

    static final class RoomResponse {
        final int status;
        final JSONObject data;

        RoomResponse(int status, JSONObject data) {
            this.status = status;
            this.data = data;
        }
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
