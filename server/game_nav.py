"""Refresh the gacha list in place after applying a filter.

The filter panel lives in the game's own detail WebView dialog.  Closing that
dialog runs GachaTopScene's close callback, which (after the static b__2 patch)
refetches /api/gacha/top and rebuilds the scene's gacha cabinet in place.

If the ガチャ一覧 list modal happened to be open underneath the detail dialog,
that modal keeps its stale rows (its collection is built in the constructor),
so we close it and reopen it from the refreshed data via the ガチャ一覧 pill.

Only used by the in-game filter page (the request carries navigate=1); the
PC dashboard never triggers it.
"""
import io
import os
import re
import shutil
import subprocess
import threading
import time

_LOCK = threading.Lock()
_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nav.log")


def _log(msg):
    try:
        with open(_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass

def _resolve_adb(adb):
    """The configured ADB (DGS_ADB), or one on PATH when that path is absent."""
    if adb and os.path.isfile(adb):
        return adb
    return shutil.which(adb or "adb") or shutil.which("adb")


def _size(adb, serial):
    try:
        out = subprocess.run([adb, "-s", serial, "shell", "wm", "size"],
                             capture_output=True, text=True, timeout=8).stdout
        m = re.search(r"(\d+)x(\d+)", out)
        if m:
            return int(m.group(1)), int(m.group(2))
        _log("wm size: no size in %r; assuming 1080x1920" % out[-200:])
    except (OSError, subprocess.SubprocessError) as e:
        _log("wm size failed: %r; assuming 1080x1920" % e)
    return 1080, 1920


def _run(adb, serial, *args):
    try:
        r = subprocess.run([adb, "-s", serial] + list(args), capture_output=True,
                           timeout=15)
        if r.returncode:
            _log("adb %s exit %d: %r" % (" ".join(args[:3]), r.returncode,
                                         (r.stderr or r.stdout)[-200:]))
    except (OSError, subprocess.SubprocessError) as e:
        _log("adb %s failed: %r" % (" ".join(args[:3]), e))


def _screencap(adb, serial):
    try:
        raw = subprocess.run([adb, "-s", serial, "exec-out", "screencap", "-p"],
                             capture_output=True, timeout=15).stdout
        if not raw:
            _log("screencap returned nothing")
            return None
        from PIL import Image
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception as e:  # adb, PIL import or a truncated PNG
        _log("screencap failed: %r" % e)
        return None


def _white_header_band(img):
    """Length (px) of the full-width white header strip of the list modal.

    The modal's header (with the ガチャ一覧 logo) is a white band spanning the
    dialog width.  It sits at the top of the dialog, so this works whether the
    list is short (2 rows) or tall (157 rows scrolling).  The cabinet's white
    pill is narrow and the detail dialog's header band is shorter.
    """
    w, h = img.size
    xs = range(int(w * 0.12), int(w * 0.88), 8)
    run = best = 0
    for y in range(int(h * 0.05), int(h * 0.75), 4):
        frac = sum(1 for x in xs if min(img.getpixel((x, y))) >= 248) / len(xs)
        if frac >= 0.9:
            run += 4
            best = max(best, run)
        else:
            run = 0
    return best


def _is_detail_page(img):
    """Inside the ガチャ詳細 WebView dialog (navy 提供内容 or white ガチャ詳細)."""
    w, h = img.size
    y = int(h * 0.45)
    px = [img.getpixel((int(w * fx), y)) for fx in (0.3, 0.5, 0.7)]
    navy = all(abs(p[0] - 21) <= 14 and abs(p[1] - 28) <= 14
               and abs(p[2] - 61) <= 14 for p in px)
    white = all(min(p) >= 245 for p in px)
    return navy or white


def _screen_state(img):
    if img is None:
        return "unknown"
    if _is_detail_page(img):
        return "detail"
    if _white_header_band(img) >= 44:
        return "list"
    return "cabinet"


def _tojiru_y(img):
    """Centre y of the white とじる pill inside the list modal."""
    w, h = img.size
    rows = []
    x0, x1 = int(w * 0.389), int(w * 0.612)
    for y in range(int(h * 0.30), int(h * 0.95)):
        if all(min(img.getpixel((x, y))) >= 245 for x in range(x0, x1, 6)):
            rows.append(y)
    # とじる glyph splits the pill into two white bands; merge gaps <= 40px.
    groups = []
    for y in rows:
        if groups and y - groups[-1][1] <= 40:
            groups[-1][1] = y
        else:
            groups.append([y, y])
    groups = [g for g in groups if g[1] - g[0] >= 50]
    if not groups:
        return None
    g = groups[-1]
    return (g[0] + g[1]) // 2


def _settle(adb, serial, w, h, attempts=10, step=0.7):
    """After the detail dialog closes: reopen the list modal if it is stale."""
    for _ in range(attempts):
        time.sleep(step)
        img = _screencap(adb, serial)
        state = _screen_state(img)
        _log("settle: state=%s" % state)
        if state == "detail":
            continue
        if state == "cabinet":
            # No list modal was open; the refreshed cabinet is already visible.
            return
        if state == "unknown":
            continue
        try:
            img.save(os.path.join(os.path.dirname(_LOG_PATH), "nav_shot.png"))
        except Exception:
            pass
        pill_y = _tojiru_y(img)
        if pill_y is None:
            continue
        _run(adb, serial, "shell", "input", "tap",
             str(int(w * 0.5)), str(pill_y))
        _log("settle: tapped list tojiru at y=%d" % pill_y)
        time.sleep(1.0)
        # ガチャ一覧 pill at the top of the refreshed cabinet.
        _run(adb, serial, "shell", "input", "tap",
             str(int(w * 0.52)), str(int(h * 0.039)))
        _log("settle: tapped gacha list pill")
        return
    _log("settle: gave up")


def refresh_gacha(adb, serial, delay=0.6):
    """Schedule the in-place refresh (close dialog, reopen list) in background.

    `serial` must be the Main emulator (DGS_SERIAL): the filter page is only
    served to it, and picking the first `adb devices` entry would tap the
    Guest emulator's screen when both are connected.
    """
    adb = _resolve_adb(adb)
    if not adb or not serial:
        _log("refresh skipped: adb=%r serial=%r" % (adb, serial))
        return False
    if not _LOCK.acquire(blocking=False):
        return False

    def work():
        try:
            w, h = _size(adb, serial)
            time.sleep(delay)
            # とじる sits at the bottom centre of the gacha detail dialog.
            # Tapping it closes the dialog, whose close callback refetches
            # /api/gacha/top and rebuilds the cabinet in place.
            _run(adb, serial, "shell", "input", "tap",
                 str(int(w * 0.5)), str(int(h * 0.926)))
            _log("tapped detail tojiru")
            _settle(adb, serial, w, h)
        finally:
            _LOCK.release()

    threading.Thread(target=work, daemon=True).start()
    return True
