package re.fest.guest.setup;

import android.app.Activity;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.function.Consumer;

/** A settings screen attached to the game Activity, opened from the Unity room. */
final class GuestBattleSettings {
    interface Requests {
        void send(JSONObject selection, Consumer<GuestNpcRoomButton.RoomResponse> receiver);
    }

    private static final int INK = 0xff242940;
    private static final int MUTED = 0xff555b75;
    private static final int ACCENT = 0xff5143a0;
    private static final int PALE = 0xffeeecfa;
    private static final int WHITE = 0xffffffff;
    private static final int FILL = ViewGroup.LayoutParams.MATCH_PARENT;
    private static final int FIT = ViewGroup.LayoutParams.WRAP_CONTENT;

    private final Activity game;
    private final Requests requests;
    private final Runnable closed;
    private final FrameLayout overlay;
    private final LinearLayout body;
    private final TextView status;
    private final TextView closeButton;
    private final TextView saveButton;
    private JSONObject snapshot;
    private List<Rule> rules;
    private List<Rule> stageChoices;
    private Spinner mode;
    private Spinner stage;
    private Spinner time;
    private Spinner preset;
    private Spinner npc;
    private LinearLayout presetsRow;
    private LinearLayout npcRow;
    private String[] presetIds;
    private Rule selectedRule;
    private boolean editable;
    private boolean saving;
    private boolean dismissed;

    GuestBattleSettings(Activity game, Requests requests, Runnable closed) {
        this.game = game;
        this.requests = requests;
        this.closed = closed;
        overlay = new FrameLayout(game);
        overlay.setBackgroundColor(0xb321253b);
        overlay.setClickable(true);
        overlay.setFocusableInTouchMode(true);
        overlay.setOnKeyListener((view, key, event) -> {
            if (key != KeyEvent.KEYCODE_BACK) {
                return false;
            }
            if (event.getAction() == KeyEvent.ACTION_UP && !saving) {
                close();
            }
            return true;
        });

        LinearLayout panel = column();
        panel.setBackground(shape(WHITE, 20));
        panel.setElevation(dp(12));
        int width = Math.min(dp(430), game.getResources().getDisplayMetrics().widthPixels - dp(36));
        FrameLayout.LayoutParams frame = new FrameLayout.LayoutParams(width, FILL, Gravity.CENTER);
        frame.setMargins(0, dp(28), 0, dp(28));
        overlay.addView(panel, frame);
        panel.setPadding(dp(20), dp(18), dp(20), dp(16));

        TextView title = label("対戦設定", 25, INK);
        title.setTypeface(null, Typeface.BOLD);
        panel.addView(title, new LinearLayout.LayoutParams(FILL, FIT));
        status = label("読み込み中…", 14, MUTED);
        status.setPadding(0, dp(6), 0, dp(9));
        panel.addView(status, new LinearLayout.LayoutParams(FILL, FIT));

        ScrollView scroll = new ScrollView(game);
        scroll.setFillViewport(false);
        body = column();
        scroll.addView(body, new ScrollView.LayoutParams(FILL, FIT));
        panel.addView(scroll, new LinearLayout.LayoutParams(FILL, 0, 1));

        LinearLayout footer = new LinearLayout(game);
        panel.addView(footer, new LinearLayout.LayoutParams(FILL, FIT));
        closeButton = button("とじる", PALE, ACCENT, this::close);
        saveButton = button("適用する", ACCENT, WHITE, this::save);
        footer.addView(closeButton, new LinearLayout.LayoutParams(0, dp(46), 1));
        LinearLayout.LayoutParams apply = new LinearLayout.LayoutParams(0, dp(46), 1);
        apply.setMarginStart(dp(10));
        footer.addView(saveButton, apply);
        saveButton.setEnabled(false);
        saveButton.setVisibility(View.GONE);
    }

    void open() {
        game.addContentView(overlay, new ViewGroup.LayoutParams(FILL, FILL));
        overlay.requestFocus();
        load("");
    }

    void close() {
        if (!dismissed) {
            dismissed = true;
            ViewGroup parent = (ViewGroup) overlay.getParent();
            if (parent != null) {
                parent.removeView(overlay);
            }
            closed.run();
        }
    }

    private void load(String message) {
        requests.send(null, response -> {
            if (dismissed) {
                return;
            }
            try {
                if (response.status == 200) {
                    snapshot = response.data;
                    editable = snapshot.getBoolean("editable");
                    JSONArray catalog = snapshot.getJSONArray("rules");
                    rules = new ArrayList<>();
                    for (int i = 0; i < catalog.length(); i++) {
                        rules.add(new Rule(catalog.getJSONObject(i)));
                    }
                    showForm(false);
                    status.setText(!message.isEmpty() ? message : editable ? "このルームの次の対戦から適用されます。"
                                                                          : "閲覧のみ。変更できるのはルームのホストです。");
                    return;
                }
            } catch (JSONException | IllegalArgumentException invalidSettings) {
                // The room closed or the data could not be rendered. Allow a fresh request.
            }
            status.setText("対戦設定を読み込めませんでした。");
            saveButton.setVisibility(View.GONE);
            body.removeAllViews();
            body.addView(button("再読み込み", PALE, ACCENT, () -> load("")),
                         new LinearLayout.LayoutParams(FILL, dp(44)));
        });
    }

    private void showForm(boolean reset) {
        body.removeAllViews();
        int desiredRuleId = snapshot.optInt(reset ? "defaultRuleId" : "ruleId");
        Rule desired = null;
        Map<Integer, String> modes = new LinkedHashMap<>();
        for (Rule rule : rules) {
            modes.putIfAbsent(rule.modeId, rule.mode);
            if (rule.id == desiredRuleId) {
                desired = rule;
            }
        }
        if (desired == null) {
            throw new IllegalArgumentException("The current rule is missing from the catalogue");
        }
        List<Integer> modeIds = new ArrayList<>(modes.keySet());
        mode = selector(row("モード"), new ArrayList<>(modes.values()), modeIds.indexOf(desired.modeId));
        LinearLayout stages = row("ステージ");
        LinearLayout timer = row("制限時間");
        List<String> timeLabels = new ArrayList<>();
        JSONArray times = snapshot.optJSONArray("times");
        int timeIndex = 0;
        for (int i = 0; i < times.length(); i++) {
            int seconds = times.optInt(i);
            timeLabels.add(seconds == 0 ? "既定（" + formattedTime(snapshot.optInt("defaultSeconds")) + "）"
                                        : formattedTime(seconds));
            if (!reset && seconds == snapshot.optInt("seconds")) {
                timeIndex = i;
            }
        }
        time = selector(timer, timeLabels, timeIndex);
        presetsRow = row("場内ギミック");
        npcRow = row("NPC 人数");
        if (editable) {
            body.addView(button("既定値に戻す", PALE, ACCENT, () -> showForm(true)),
                         new LinearLayout.LayoutParams(FILL, dp(43)));
        }
        showStages(stages, desired.modeId, desired.id,
                   reset ? "standard" : snapshot.optString("stagePreset"), reset ? 0 : snapshot.optInt("npcCount"));
        Spinner modeSelector = mode;
        listen(modeSelector, position -> {
            int modeId = modeIds.get(position);
            if (mode == modeSelector && selectedRule.modeId != modeId) {
                showStages(stages, modeId, 0, "standard", 0);
            }
        });
        saveButton.setVisibility(editable ? View.VISIBLE : View.GONE);
        saveButton.setEnabled(editable);
    }

    private void showStages(LinearLayout row, int modeId, int ruleId, String stagePreset, int npcCount) {
        clearSelection(row);
        stageChoices = new ArrayList<>();
        List<String> names = new ArrayList<>();
        Map<String, Integer> counts = new LinkedHashMap<>();
        int selectedIndex = 0;
        for (Rule rule : rules) {
            if (rule.modeId == modeId) {
                if (rule.id == ruleId) {
                    selectedIndex = stageChoices.size();
                }
                stageChoices.add(rule);
                counts.merge(rule.stage, 1, Integer::sum);
            }
        }
        Map<String, Integer> variants = new LinkedHashMap<>();
        for (Rule rule : stageChoices) {
            names.add(counts.get(rule.stage) == 1 ? rule.stage : rule.stage + "（" + variants.merge(rule.stage, 1, Integer::sum) + "）");
        }
        stage = selector(row, names, selectedIndex);
        showRuleOptions(stageChoices.get(selectedIndex), stagePreset, npcCount);
        Spinner stageSelector = stage;
        listen(stageSelector, position -> {
            if (stage == stageSelector && selectedRule != stageChoices.get(position)) {
                Rule rule = stageChoices.get(position);
                boolean sameRule = rule.id == snapshot.optInt("ruleId");
                showRuleOptions(rule, sameRule ? snapshot.optString("stagePreset") : "standard",
                                sameRule ? snapshot.optInt("npcCount") : 0);
            }
        });
    }

    private void showRuleOptions(Rule rule, String selectedPreset, int count) {
        selectedRule = rule;
        clearSelection(presetsRow);
        List<String> options = new ArrayList<>();
        presetIds = new String[rule.presets.length()];
        int position = 0;
        for (int i = 0; i < presetIds.length; i++) {
            String id = rule.presets.optString(i);
            presetIds[i] = id;
            if (id.equals(selectedPreset)) {
                position = i;
            }
            options.add("fastChests".equals(id) ? "宝箱の再出現が早い" :
                        "fewerMonsters".equals(id) ? "モンスター少なめ" : "標準");
        }
        preset = selector(presetsRow, options, position);
        preset.setEnabled(editable && presetIds.length > 1);

        clearSelection(npcRow);
        npc = null;
        int max = rule.npcMax;
        if (max == -2 && rule.id == snapshot.optInt("npcRuleId")) {
            max = snapshot.optInt(rule.id == snapshot.optInt("ruleId") ? "npcMax" : "npcMaxAfterRuleChange");
        }
        npcRow.setVisibility(max >= 0 ? View.VISIBLE : View.GONE);
        if (max >= 0) {
            List<String> amounts = new ArrayList<>();
            for (int i = 0; i <= max; i++) {
                amounts.add(i + " 人");
            }
            npc = selector(npcRow, amounts, Math.min(count, max));
        }
    }

    private void save() {
        if (!editable || saving) {
            return;
        }
        JSONObject change = new JSONObject();
        try {
            change.put("roomId", snapshot.getString("roomId"));
            change.put("revision", snapshot.getInt("revision"));
            change.put("ruleId", selectedRule.id);
            change.put("seconds", snapshot.getJSONArray("times").getInt(time.getSelectedItemPosition()));
            change.put("stagePreset", presetIds[preset.getSelectedItemPosition()]);
            if (npc != null) {
                change.put("npcCount", npc.getSelectedItemPosition());
            }
        } catch (JSONException invalid) {
            status.setText("変更内容を読み込めませんでした。");
            return;
        }
        saving = true;
        closeButton.setEnabled(false);
        saveButton.setEnabled(false);
        status.setText("適用中…");
        requests.send(change, response -> {
            if (dismissed) {
                return;
            }
            saving = false;
            closeButton.setEnabled(true);
            if (response.status == 200) {
                close();
            } else if (response.status == 400 || response.status == 403 || response.status == 409) {
                load("ルームの状態が変わりました。設定を確認してください。");
            } else {
                status.setText("適用結果を確認できませんでした。再読み込みします。");
                load("対戦設定を再読み込みしました。");
            }
        });
    }

    private static void listen(Spinner spinner, Consumer<Integer> selected) {
        spinner.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                selected.accept(position);
            }
            @Override public void onNothingSelected(AdapterView<?> parent) {}
        });
    }

    private LinearLayout row(String title) {
        LinearLayout row = column();
        row.setPadding(0, 0, 0, dp(10));
        TextView caption = label(title, 14, MUTED);
        caption.setTypeface(null, Typeface.BOLD);
        row.addView(caption, new LinearLayout.LayoutParams(FILL, FIT));
        body.addView(row, new LinearLayout.LayoutParams(FILL, FIT));
        return row;
    }

    private static void clearSelection(LinearLayout row) {
        if (row.getChildCount() > 1) {
            row.removeViewAt(1);
        }
    }

    private Spinner selector(LinearLayout row, List<String> entries, int selection) {
        Spinner control = new Spinner(game, Spinner.MODE_DROPDOWN);
        control.setBackground(shape(PALE, 9));
        control.setPopupBackgroundDrawable(shape(WHITE, 9));
        ArrayAdapter<String> options = new ArrayAdapter<String>(game, android.R.layout.simple_spinner_item, entries) {
            @Override public View getView(int position, View recycled, ViewGroup parent) {
                TextView value = label(getItem(position) + (control.isEnabled() ? "  ▾" : ""), 16, INK);
                value.setGravity(Gravity.CENTER_VERTICAL);
                value.setPadding(dp(12), 0, dp(12), 0);
                return value;
            }
            @Override public View getDropDownView(int position, View recycled, ViewGroup parent) {
                TextView value = label(getItem(position), 16, INK);
                value.setGravity(Gravity.CENTER_VERTICAL);
                value.setMinHeight(dp(44));
                value.setPadding(dp(12), dp(5), dp(12), dp(5));
                return value;
            }
        };
        control.setAdapter(options);
        control.setEnabled(editable);
        control.setSelection(selection, false);
        control.setContentDescription(((TextView) row.getChildAt(0)).getText());
        row.addView(control, new LinearLayout.LayoutParams(FILL, dp(43)));
        return control;
    }

    private int dp(int value) {
        return Math.round(value * game.getResources().getDisplayMetrics().density);
    }

    private LinearLayout column() {
        LinearLayout result = new LinearLayout(game);
        result.setOrientation(LinearLayout.VERTICAL);
        return result;
    }

    private GradientDrawable shape(int color, int radius) {
        GradientDrawable background = new GradientDrawable();
        background.setColor(color);
        background.setCornerRadius(dp(radius));
        return background;
    }

    private TextView label(String text, int size, int color) {
        TextView label = new TextView(game);
        label.setText(text);
        label.setTextSize(size);
        label.setTextColor(color);
        return label;
    }

    private TextView button(String text, int background, int color, Runnable action) {
        TextView view = label(text, 15, color);
        view.setBackground(shape(background, 10));
        view.setGravity(Gravity.CENTER);
        view.setTypeface(null, Typeface.BOLD);
        view.setOnClickListener(ignored -> action.run());
        return view;
    }

    private static String formattedTime(int seconds) {
        return String.format(Locale.ROOT, "%d:%02d", seconds / 60, seconds % 60);
    }

    private static final class Rule {
        final int id;
        final int modeId;
        final int npcMax;
        final String mode;
        final String stage;
        final JSONArray presets;

        Rule(JSONObject data) throws JSONException {
            id = data.getInt("id");
            modeId = data.getInt("modeId");
            npcMax = data.optInt("npcMax", -2);
            mode = data.getString("mode");
            stage = data.getString("stage");
            presets = data.getJSONArray("presets");
        }
    }
}
