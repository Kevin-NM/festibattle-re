"""Server-side filter for the restored gacha list.

The native ガチャ一覧 dialog has no search box and the client posts an empty
body to /api/gacha/top, so the only place a filter can live is the mock
server.  The dashboard and the in-game filter page write
server/gacha_filter.json, one config per save, and the next gacha-top request
of that save reshapes the list.  The client fetches the list again when the
gacha scene is rebuilt (leave ガチャ for another tab and come back).

The in-game page sits behind the gacha screen's 特定商取引法の表示 button and
cannot send the login token with its own requests, so the page carries a
short-lived signed token (issue_token / verify_token) naming its save.

Config keys
-----------
hide_revival : drop banners whose name contains "復刻" (the duplicates that
               repeat an earlier banner)
query        : case-insensitive substring over name + infoText
group        : "monst" / "shiro" / ... or "original" for non-collab banners
year_from    : first banner year to keep (0 = no limit)
year_to      : last banner year to keep (0 = no limit)
"""

import hashlib
import hmac
import json
import os
import shutil
import threading
import time

import gacha_archive as ga

HERE = os.path.dirname(os.path.abspath(__file__))
FILTER_PATH = os.path.join(HERE, "gacha_filter.json")
FILE_VERSION = 2
TOKEN_TTL = 30 * 60
_FILE_LOCK = threading.Lock()

DEFAULTS = {
    "hide_revival": False,
    "query": "",
    "group": "",
    "year_from": 0,
    "year_to": 0,
}

# dashboard label for each collab/group key (zh-TW; users may not read JP)
GROUP_LABELS = {
    "monst": "怪物彈珠",
    "shiro": "白貓",
    "nyanco": "貓咪大戰爭",
    "miku": "初音未來",
    "aot": "進擊的巨人",
    "rezero": "Re:從零開始",
    "tokyo": "東京復仇者",
    "toaru": "科學超電磁砲",
    "tensura": "轉生史萊姆",
    "original": "原創（非合作）",
}

GROUP_LABELS_JA = {
    "monst": "モンスターストライク",
    "shiro": "白猫プロジェクト",
    "nyanco": "にゃんこ大戦争",
    "miku": "初音ミク",
    "aot": "進撃の巨人",
    "rezero": "Re:ゼロから始める異世界生活",
    "tokyo": "東京リベンジャーズ",
    "toaru": "とある科学の超電磁砲",
    "tensura": "転生したらスライムだった件",
    "original": "オリジナル（コラボ以外）",
}

# Typing Japanese is hard for the user, so the search box also accepts
# Chinese/English aliases; a hit selects that series instead of a literal
# substring match.  "復刻" is special: show revivals only.
QUERY_ALIASES = {
    "初音未來": "miku", "初音": "miku", "miku": "miku",
    "白貓": "shiro", "白猫": "shiro",
    "怪物彈珠": "monst", "彈珠": "monst",
    "貓咪大戰爭": "nyanco", "貓咪": "nyanco",
    "進擊的巨人": "aot", "進擊": "aot", "巨人": "aot",
    "從零開始": "rezero", "從零": "rezero", "rezero": "rezero",
    "東京復仇者": "tokyo", "東京": "tokyo",
    "科學超電磁砲": "toaru", "電磁砲": "toaru",
    "轉生史萊姆": "tensura", "史萊姆": "tensura",
    "復刻": "__revival__",
}

_META = None


def _meta():
    global _META
    if _META is None:
        _META = {m["id"]: m for m in ga.load()}
    return _META


def _as_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _clean(cfg):
    clean = dict(DEFAULTS)
    if isinstance(cfg, dict):
        for key in clean:
            if key in cfg:
                clean[key] = cfg[key]
    clean["hide_revival"] = _as_bool(clean.get("hide_revival"))
    clean["query"] = str(clean.get("query") or "").strip()
    clean["group"] = str(clean.get("group") or "")
    for key in ("year_from", "year_to"):
        try:
            clean[key] = int(clean.get(key) or 0)
        except (TypeError, ValueError):
            clean[key] = 0
    return clean


def main_save_id():
    """The save the Main emulator (and the dashboard) is using."""
    import savedata_lib as sd
    token = sd.REQUEST_SLOT.set(None)
    try:
        return sd.get_active_slot()["id"]
    finally:
        sd.REQUEST_SLOT.reset(token)


def _read_store():
    """{"version": 2, "saves": {save_id: cfg}} plus "legacy" for the old file.

    The first version kept one flat config for every save.  It is read as
    the config of the save Main is using, so nothing is lost on upgrade.
    """
    try:
        with open(FILTER_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        raw = None
    if isinstance(raw, dict) and raw.get("version") == FILE_VERSION             and isinstance(raw.get("saves"), dict):
        saves = {str(k): _clean(v) for k, v in raw["saves"].items()}
        return {"version": FILE_VERSION, "saves": saves, "legacy": False}
    saves = {}
    if isinstance(raw, dict):
        saves[main_save_id()] = _clean(raw)
    return {"version": FILE_VERSION, "saves": saves, "legacy": isinstance(raw, dict)}


def load_filter(save_id=None):
    """Filter config of a save (default: the save Main is using)."""
    if save_id is None:
        save_id = main_save_id()
    return dict(_read_store()["saves"].get(str(save_id)) or DEFAULTS)


def save_filter(save_id, cfg):
    """Store the filter of one save and return the cleaned config."""
    clean = _clean(cfg)
    with _FILE_LOCK:
        store = _read_store()
        if store["legacy"] and os.path.exists(FILTER_PATH):
            shutil.copyfile(FILTER_PATH, FILTER_PATH + ".v1.bak")
        store["saves"][str(save_id)] = clean
        out = {"version": FILE_VERSION, "saves": store["saves"]}
        tmp = FILTER_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, FILTER_PATH)
    return clean


def _signature(save_id, expiry):
    import account_lib
    message = f"gacha-filter|{save_id}|{expiry}".encode("utf-8")
    return hmac.new(account_lib.secret().encode("utf-8"), message,
                    hashlib.sha256).hexdigest()[:32]


def issue_token(save_id, now=None):
    """Token that lets the in-game filter page change one save's filter."""
    expiry = int((time.time() if now is None else now) + TOKEN_TTL)
    return f"{save_id}.{expiry}.{_signature(save_id, expiry)}"


def verify_token(token, now=None):
    """The save a token was issued for, or None if it is forged or expired."""
    try:
        save_id, expiry, signature = str(token or "").rsplit(".", 2)
    except ValueError:
        return None
    if not save_id or not expiry.isdigit():
        return None
    if int(expiry) < (time.time() if now is None else now):
        return None
    if not hmac.compare_digest(signature, _signature(save_id, int(expiry))):
        return None
    return save_id


def group_of(name):
    return ga._group_for(str(name or ""))


def _entry_year(entry):
    """Banner year: archive start date, else gacha/product startAt."""
    meta = _meta().get(entry.get("id")) or {}
    stamp = meta.get("start") or entry.get("startAt")
    if not stamp:
        for prod in entry.get("products") or []:
            stamp = prod.get("startAt")
            if stamp:
                break
    text = str(stamp or "")
    if len(text) >= 4 and text[:4].isdigit():
        return int(text[:4])
    return 0


def filter_entries(entries, cfg=None):
    cfg = cfg or load_filter()
    query = cfg["query"].casefold()
    group = cfg["group"]
    year_from = cfg["year_from"]
    year_to = cfg["year_to"]

    # A Chinese/English series name in the search box acts as a group filter.
    alias = None
    if query:
        for key in sorted(QUERY_ALIASES, key=len, reverse=True):
            if key.casefold() in query:
                alias = QUERY_ALIASES[key]
                break
    if alias == "__revival__":
        group = ""
    elif alias and not group:
        group = alias
    hide_revival = cfg["hide_revival"] and alias != "__revival__"

    out = []
    for entry in entries:
        name = str(entry.get("name") or "")
        if hide_revival and "復刻" in name:
            continue
        if alias == "__revival__" and "復刻" not in name:
            continue
        if query and not alias:
            hay = (name + " " + str(entry.get("infoText") or "")).casefold()
            if query not in hay:
                continue
        if group:
            matched = group_of(name)
            if group == "original":
                if matched is not None:
                    continue
            elif matched != group:
                continue
        if year_from or year_to:
            year = _entry_year(entry)
            if not year:
                continue
            if year_from and year < year_from:
                continue
            if year_to and year > year_to:
                continue
        out.append(entry)
    return out


def apply_filter(entries, cfg=None):
    """Filter with a safety fallback.

    An empty gachaList deadlocks the native client: GachaTopScene rebuilds
    with no banner to render and every button (including the way back to
    this filter) stops responding.  When the condition matches nothing,
    fall back to the full list and report it so the UIs can explain.
    Returns (entries_to_serve, fell_back).
    """
    out = filter_entries(entries, cfg)
    if out:
        return out, False
    return list(entries), True
