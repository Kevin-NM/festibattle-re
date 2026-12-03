package re.fest.guest.setup;

import android.app.Activity;
import android.app.Application;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.PopupWindow;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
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
    // Unity writes to the descriptor while this activity callback is registered.
    private final ParcelFileDescriptor boundsWriter;
    private final DataInputStream boundsReader;
    private final Runnable tick = this::refresh;
    private final Runnable placeOnFrame = this::placeControl;
    private Activity game;
    private FrameLayout roomFrame;
    private PopupWindow popup;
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
    private volatile int[] roomBounds;
    private int[] lastBounds;
    private int lastFrameWidth;
    private int lastFrameHeight;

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
        new Thread(listener::readBounds, "RE room viewport").start();
    }

    private GuestNpcRoomButton(ParcelFileDescriptor[] pipe) throws ErrnoException {
        boundsWriter = pipe[1];
        Os.fcntlInt(boundsWriter.getFileDescriptor(), OsConstants.F_SETFL, OsConstants.O_NONBLOCK);
        Os.setenv("FESTI_NPC_BOUNDS_FD", Integer.toString(boundsWriter.getFd()), true);
        boundsReader = new DataInputStream(new BufferedInputStream(new ParcelFileDescriptor.AutoCloseInputStream(pipe[0])));
    }

    private void readBounds() {
        try {
            while (true) {
                int[] geometry = new int[8];
                for (int i = 0; i < geometry.length; i++) {
                    geometry[i] = Integer.reverseBytes(boundsReader.readInt());
                }
                roomBounds = geometry[0] > 0 ? geometry : null;
            }
        } catch (IOException closed) {
            roomBounds = null;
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
            hideControl();
            popup = null;
            roomFrame = null;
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
            hideControl();
            return;
        }
        FrameLayout frame = game.findViewById(android.R.id.content);
        if (frame == null || frame.getChildCount() == 0) {
            return;
        }
        if (popup == null) {
            installControl(frame);
        }
        GradientDrawable capsule = new GradientDrawable();
        capsule.setColor(state.count == 0 ? Color.WHITE : 0xffe0f9fa);
        capsule.setStroke(Math.max(1, frame.getWidth() / 450), state.count == 0 ? 0xff6a5bbd : 0xff139ba5);
        capsule.setCornerRadius(control.getLayoutParams().height / 2f);
        control.setBackground(capsule);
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
        roomFrame.removeCallbacks(placeOnFrame);
        roomFrame.postOnAnimation(placeOnFrame);
    }

    private void hideControl() {
        if (popup != null) {
            roomFrame.removeCallbacks(placeOnFrame);
            popup.dismiss();
            lastBounds = null;
        }
    }

    private void placeControl() {
        if (state == null || !roomVisible()) {
            hideControl();
            return;
        }
        int width = roomFrame.getWidth();
        int height = roomFrame.getHeight();
        int[] bounds = roomBounds;
        if (!Arrays.equals(bounds, lastBounds) || width != lastFrameWidth || height != lastFrameHeight) {
            lastBounds = bounds;
            lastFrameWidth = width;
            lastFrameHeight = height;
            if (bounds == null || width == 0 || width >= height || !updateBounds(bounds, width, height)) {
                popup.dismiss();
            }
        }
        roomFrame.postOnAnimation(placeOnFrame);
    }

    private boolean updateBounds(int[] geometry, int width, int height) {
        int unityWidth = geometry[0];
        int unityHeight = geometry[1];
        if (unityWidth <= 0 || unityHeight <= unityWidth) {
            return false;
        }
        float scaleX = (float) width / unityWidth;
        float scaleY = (float) height / unityHeight;
        int anchorLeft = Math.round(geometry[2] * scaleX);
        int anchorTop = Math.round(geometry[3] * scaleY);
        int anchorWidth = Math.round((geometry[4] - geometry[2]) * scaleX);
        int anchorHeight = Math.round((geometry[5] - geometry[3]) * scaleY);
        int clipTop = Math.max(0, Math.round(geometry[6] * scaleY));
        int clipBottom = Math.min(height, Math.round(geometry[7] * scaleY));
        // Keep the capsule's label and touch targets together at the Unity scroll boundary.
        if (anchorWidth <= 0 || anchorHeight <= 0 || anchorTop < clipTop || anchorTop + anchorHeight > clipBottom) {
            return false;
        }
        // Match the team button's height and place the capsule just to its left.
        int controlWidth = Math.round(anchorWidth * 0.89f);
        int controlLeft = anchorLeft - controlWidth - Math.round(anchorWidth * 0.05f);
        if (controlWidth <= 0 || controlLeft < 0 || controlLeft + controlWidth > width) {
            return false;
        }
        ViewGroup.LayoutParams size = control.getLayoutParams();
        if (size.width != controlWidth || size.height != anchorHeight) {
            size.width = controlWidth;
            size.height = anchorHeight;
            control.setLayoutParams(size);
            ((GradientDrawable) control.getBackground()).setCornerRadius(anchorHeight / 2f);
            button.setTextSize(TypedValue.COMPLEX_UNIT_PX, anchorWidth * 0.13f);
            modeButton.setTextSize(TypedValue.COMPLEX_UNIT_PX, anchorWidth * 0.10f);
            ViewGroup.LayoutParams modeSize = modeButton.getLayoutParams();
            modeSize.width = Math.round(anchorWidth * 0.23f);
            modeButton.setLayoutParams(modeSize);
            setHeight(divider, Math.round(anchorHeight * 0.47f));
        }
        View content = popup.getContentView();
        int left = controlLeft - content.getPaddingLeft();
        int top = anchorTop - content.getPaddingTop();
        int windowWidth = controlWidth + content.getPaddingLeft() + content.getPaddingRight();
        int windowHeight = anchorHeight + content.getPaddingTop() + content.getPaddingBottom();
        if (popup.isShowing()) {
            popup.update(left, top, windowWidth, windowHeight);
        } else {
            popup.setWidth(windowWidth);
            popup.setHeight(windowHeight);
            popup.showAtLocation(roomFrame, Gravity.TOP | Gravity.LEFT, left, top);
        }
        return true;
    }

    private static void setHeight(View view, int height) {
        ViewGroup.LayoutParams size = view.getLayoutParams();
        if (size.height != height) {
            size.height = height;
            view.setLayoutParams(size);
        }
    }

    private void installControl(FrameLayout frame) {
        roomFrame = frame;
        lastBounds = null;
        ScrollViewport viewport = new ScrollViewport(frame.getChildAt(0));
        int shadow = Math.round(6 * frame.getResources().getDisplayMetrics().density);
        viewport.setPadding(shadow, shadow, shadow, shadow);
        viewport.setClipToPadding(false);
        control = new LinearLayout(game);
        control.setOrientation(LinearLayout.HORIZONTAL);
        control.setGravity(Gravity.CENTER_VERTICAL);
        control.setElevation(4 * frame.getResources().getDisplayMetrics().density);
        button = roomButton();
        control.addView(button, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1));
        divider = new View(game);
        divider.setBackgroundColor(0x556a5bbd);
        control.addView(divider, new LinearLayout.LayoutParams(1, 0));
        modeButton = roomButton();
        control.addView(modeButton, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT));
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
        viewport.addView(control, new FrameLayout.LayoutParams(0, 0, Gravity.TOP | Gravity.LEFT));
        // Keep the capsule in a separate window so Unity's SurfaceView and its scroll damage cannot clip it.
        popup = new PopupWindow(viewport, 0, 0, false);
        popup.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        popup.setAnimationStyle(0);
        popup.setClippingEnabled(false);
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

    /** Hand a drag that starts on the capsule to the same Unity scroll view as the rest of the row. */
    private static final class ScrollViewport extends FrameLayout {
        private final View gameView;
        private final int slop;
        private final int[] gameOrigin = new int[2];
        private MotionEvent press;
        private boolean dragging;

        ScrollViewport(View gameView) {
            super(gameView.getContext());
            this.gameView = gameView;
            slop = ViewConfiguration.get(getContext()).getScaledTouchSlop();
        }

        @Override
        public boolean dispatchTouchEvent(MotionEvent event) {
            int action = event.getActionMasked();
            if (action == MotionEvent.ACTION_DOWN) {
                resetGesture();
                if (!super.dispatchTouchEvent(event)) {
                    return false;
                }
                press = MotionEvent.obtain(event);
                return true;
            }
            if (press != null && !dragging && action == MotionEvent.ACTION_MOVE
                    && Math.abs(event.getRawY() - press.getRawY()) > slop) {
                MotionEvent cancel = MotionEvent.obtain(event);
                cancel.setAction(MotionEvent.ACTION_CANCEL);
                super.dispatchTouchEvent(cancel);
                cancel.recycle();
                dragging = true;
                dispatchToGame(press);
            }
            boolean handled = dragging || super.dispatchTouchEvent(event);
            if (dragging) {
                dispatchToGame(event);
            }
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                resetGesture();
            }
            return handled;
        }

        private void dispatchToGame(MotionEvent event) {
            gameView.getLocationOnScreen(gameOrigin);
            MotionEvent forwarded = MotionEvent.obtain(event);
            forwarded.offsetLocation(event.getRawX() - event.getX() - gameOrigin[0],
                                     event.getRawY() - event.getY() - gameOrigin[1]);
            gameView.dispatchTouchEvent(forwarded);
            forwarded.recycle();
        }

        private void resetGesture() {
            if (press != null) {
                press.recycle();
                press = null;
            }
            dragging = false;
        }

        @Override
        protected void onDetachedFromWindow() {
            resetGesture();
            super.onDetachedFromWindow();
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
