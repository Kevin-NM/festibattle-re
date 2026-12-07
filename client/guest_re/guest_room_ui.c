/* Render the NPC control in the game's room canvas, beside the team editor. */

#define LOCAL __attribute__((visibility("hidden")))

typedef struct { float x, y; } Point;
typedef struct UnityString String;

extern LOCAL const char *read_setting(const char *);
extern LOCAL int room_pipe_number(const char *);
extern LOCAL long room_pipe_write(int, const void *, unsigned long);
extern LOCAL String *unity_string(const char *);
extern LOCAL _Bool unity_strings_equal(String *, String *, void *);
extern LOCAL void *unity_type(String *, void *);
extern LOCAL void *unity_component(void *, void *, void *);
extern LOCAL void *unity_transform(void *, void *);
extern LOCAL void *unity_find(void *, String *, void *);
extern LOCAL void *unity_game_object(void *, void *);
extern LOCAL void *unity_object_transform(void *, void *);
extern LOCAL void *unity_clone(void *, void *, _Bool, void *);
extern LOCAL String *unity_object_name(void *, void *);
extern LOCAL void unity_set_name(void *, String *, void *);
extern LOCAL _Bool unity_is_active(void *, void *);
extern LOCAL void unity_set_active(void *, _Bool, void *);
extern LOCAL void unity_set_enabled(void *, _Bool, void *);
extern LOCAL void unity_set_interactable(void *, _Bool, void *);
extern LOCAL Point unity_anchored_position(void *, void *);
extern LOCAL void unity_set_anchored_position(void *, Point, void *);
extern LOCAL Point unity_size(void *, void *);
extern LOCAL void unity_set_size(void *, Point, void *);
extern LOCAL String *unity_label(void *, void *);
extern LOCAL void unity_set_label(void *, String *, void *);
extern LOCAL Point unity_pointer_position(void *, void *);
extern LOCAL void *unity_press_camera(void *, void *);
extern LOCAL _Bool unity_screen_to_local(void *, Point, void *, Point *, void *);

static const char control_name[] = "RoomNpcControl";
static const char state_key[] = "FESTI_NPC_CONTROL";
static const char settings_name[] = "RoomBattleSettings";
static const char settings_key[] = "FESTI_ROOM_SETTINGS_CONTROL";

static void *find(void *parent, const char *name) {
    return unity_find(parent, unity_string(name), 0);
}

static void *component(void *game_object, const char *name) {
    void *type = unity_type(unity_string(name), 0);
    return type ? unity_component(game_object, type, 0) : 0;
}

static void disable(void *game_object, const char *name) {
    void *script = component(game_object, name);
    if (script) {
        unity_set_enabled(script, 0, 0);
    }
}

static void narrow(void *rect) {
    Point size = unity_size(rect, 0);
    size.x -= 28;
    unity_set_size(rect, size, 0);
}

static void *clone_button(void *team, void *parent, const char *name, Point anchor) {
    void *clone = unity_clone(unity_game_object(team, 0), parent, 0, 0);
    if (!clone) {
        return 0;
    }
    unity_set_name(clone, unity_string(name), 0);
    void *rect = unity_object_transform(clone, 0);
    unity_set_anchored_position(rect, anchor, 0);
    narrow(rect);
    narrow(find(rect, "Image"));
    narrow(find(rect, "Shadow"));
    void *filter = find(rect, "Filter");
    unity_set_active(unity_game_object(filter, 0), 0, 0);
    disable(clone, "Colopl.DataBinding.ButtonClickEventCommand, upkg-firstpass");
    void *text = unity_game_object(find(rect, "Text (TMP)"), 0);
    disable(text, "App.TextReplacer, client.common");
    return rect;
}

static void update_button(void *rect, _Bool editable, const char *caption) {
    void *button = component(unity_game_object(rect, 0), "App.SingleTouchButton, client.common");
    if (button) {
        unity_set_interactable(button, editable, 0);
    }
    void *text = unity_game_object(find(rect, "Text (TMP)"), 0);
    void *label = component(text, "TMPro.TextMeshProUGUI, Unity.TextMeshPro");
    if (label) {
        String *message = unity_string(caption);
        if (!unity_strings_equal(unity_label(label, 0), message, 0)) {
            unity_set_label(label, message, 0);
        }
    }
}

static void update_settings(void *mask, void *team, _Bool in_room) {
    const char *state = read_setting(settings_key);
    _Bool show = in_room && state && *state == '1';
    void *header = find(unity_transform(mask, 0), "Content/SelectingRuleInfo/Top");
    if (!header) {
        return;
    }
    void *rect = find(header, settings_name);
    if (!rect && show && team) {
        rect = clone_button(team, header, settings_name, (Point){350, 0});
        if (rect) {
            Point size = unity_size(rect, 0);
            unity_set_size(rect, (Point){size.x, 62}, 0);
        }
    }
    if (rect) {
        void *control = unity_game_object(rect, 0);
        if (unity_is_active(control, 0) != show) {
            unity_set_active(control, show, 0);
        }
        if (show) {
            update_button(rect, 1, "対戦設定");
        }
    }
}

LOCAL void guest_room_layout(void *mask) {
    const char *active = read_setting("FESTI_NPC_ROOM");
    if (!active) {
        return;
    }
    const char *state = read_setting(state_key);
    _Bool show = *active == '1' && state && *state;
    void *row = find(unity_transform(mask, 0), "Content/MemberContents/Bottom");
    if (!row) {
        return;
    }
    void *team = find(row, "ButtonUI_SwitchTeam");
    update_settings(mask, team, *active == '1');
    void *rect = find(row, control_name);
    if (!rect && show && team) {
        Point anchor = unity_anchored_position(team, 0);
        anchor.x -= 218;
        rect = clone_button(team, row, control_name, anchor);
    }
    if (!rect) {
        return;
    }
    void *control = unity_game_object(rect, 0);
    if (unity_is_active(control, 0) != show) {
        unity_set_active(control, show, 0);
    }
    if (show) {
        update_button(rect, *state == '1', state + 1);
    }
}

/* SingleTouchButton and the scroll view already cancel clicks when a press becomes a drag. */
LOCAL int guest_room_pointer(void *button, void *event, int down) {
    const char *scene = read_setting("FESTI_NPC_ROOM");
    if (!scene || *scene != '1') {
        return 0;
    }
    String *name = unity_object_name(button, 0);
    _Bool settings = unity_strings_equal(name, unity_string(settings_name), 0);
    if (!settings && !unity_strings_equal(name, unity_string(control_name), 0)) {
        return 0;
    }
    const char *state = read_setting(settings ? settings_key : state_key);
    if (event && state && *state == '1') {
        const char *descriptor = read_setting("FESTI_NPC_ACTION_FD");
        if (descriptor) {
            int fd = room_pipe_number(descriptor);
            if (fd > 2) {
                char action = settings ? 'S' : 'P';
                if (!down && !settings) {
                    Point local;
                    Point screen = unity_pointer_position(event, 0);
                    void *camera = unity_press_camera(event, 0);
                    _Bool projected = unity_screen_to_local(unity_transform(button, 0), screen, camera, &local, 0);
                    action = projected && local.x > 54 ? 'M' : 'A';
                }
                if (!settings || !down) {
                    room_pipe_write(fd, &action, 1);
                }
            }
        }
    }
    return !down;
}
