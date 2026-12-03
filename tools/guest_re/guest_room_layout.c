/* Publish the Unity room row and its scroll mask in screen-relative coordinates. */

#define LOCAL __attribute__((visibility("hidden")))

typedef struct { float x, y; } Point;
typedef struct { float x, y, z; } Vector;
typedef struct { float x, y, width, height; } Rect;
typedef struct UnityString String;

extern LOCAL const char *read_setting(const char *);
extern LOCAL int room_pipe_number(const char *);
extern LOCAL long room_pipe_write(int, const void *, unsigned long);
extern LOCAL String *unity_string(const char *);
extern LOCAL void *unity_transform(void *, void *);
extern LOCAL void *unity_find(void *, String *, void *);
extern LOCAL Rect unity_rect(void *, void *);
extern LOCAL Vector unity_transform_point(void *, Vector, void *);
extern LOCAL Point unity_screen_point(void *, Vector, void *);
extern LOCAL int unity_width(void *);
extern LOCAL int unity_height(void *);
extern LOCAL void *unity_mask_canvas(void *, void *);
extern LOCAL int unity_canvas_mode(void *, void *);
extern LOCAL void *unity_canvas_camera(void *, void *);

/* The Android process owns this nonblocking pipe for the lifetime of the game. */
static void publish_bounds(const int bounds[8]) {
    const char *descriptor = read_setting("FESTI_NPC_BOUNDS_FD");
    if (descriptor) {
        int fd = room_pipe_number(descriptor);
        if (fd > 2) {
            room_pipe_write(fd, bounds, 8 * sizeof(int));
        }
    }
}

LOCAL void guest_room_clear_layout(void) {
    const int empty[8] = {0};
    publish_bounds(empty);
}

static Point corner(void *transform, void *camera, Rect rect, int upper) {
    Vector local = {rect.x, rect.y, 0};
    if (upper) {
        local.x += rect.width;
        local.y += rect.height;
    }
    return unity_screen_point(camera, unity_transform_point(transform, local, 0), 0);
}

LOCAL void guest_room_layout(void *mask) {
    const char *active = read_setting("FESTI_NPC_ROOM");
    if (!active || *active != '1') {
        return;
    }
    void *viewport = unity_transform(mask, 0);
    void *anchor = unity_find(viewport, unity_string("Content/MemberContents/Bottom/ButtonUI_SwitchTeam"), 0);
    if (!anchor) {
        return;
    }
    void *canvas = unity_mask_canvas(mask, 0);
    if (!canvas) {
        guest_room_clear_layout();
        return;
    }
    void *camera = unity_canvas_mode(canvas, 0) == 0 ? 0 : unity_canvas_camera(canvas, 0);
    Rect mask_rect = unity_rect(viewport, 0);
    Rect anchor_rect = unity_rect(anchor, 0);
    Point mask_bottom = corner(viewport, camera, mask_rect, 0);
    Point mask_top = corner(viewport, camera, mask_rect, 1);
    Point button_bottom = corner(anchor, camera, anchor_rect, 0);
    Point button_top = corner(anchor, camera, anchor_rect, 1);
    int width = unity_width(0);
    int height = unity_height(0);
    /* 8 little-endian int32s, written together to preserve the frame's geometry. */
    const int bounds[] = {
        width, height, (int)button_bottom.x, height - (int)button_top.y,
        (int)button_top.x, height - (int)button_bottom.y,
        height - (int)mask_top.y, height - (int)mask_bottom.y,
    };
    publish_bounds(bounds);
}
