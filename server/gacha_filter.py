"""Server-side filter for the restored gacha list.

The native ガチャ一覧 dialog has no search box and the client posts an empty
body to /api/gacha/top, so the only place a filter can live is the mock
server.  The dashboard writes server/gacha_filter.json and the next gacha-top
request reshapes the list (the game caches the list until it is restarted).

Config keys
-----------
hide_revival : drop banners whose name contains "復刻" (the duplicates that
               repeat an earlier banner)
query        : case-insensitive substring over name + infoText
group        : "monst" / "shiro" / ... or "original" for non-collab banners
year_from    : first banner year to keep (0 = no limit)
year_to      : last banner year to keep (0 = no limit)
"""

import json
import os

import gacha_archive as ga

HERE = os.path.dirname(os.path.abspath(__file__))
FILTER_PATH = os.path.join(HERE, "gacha_filter.json")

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


def load_filter():
    cfg = dict(DEFAULTS)
    try:
        with open(FILTER_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for key in cfg:
                if key in raw:
                    cfg[key] = raw[key]
    except Exception:
        pass
    cfg["hide_revival"] = _as_bool(cfg.get("hide_revival"))
    cfg["query"] = str(cfg.get("query") or "").strip()
    cfg["group"] = str(cfg.get("group") or "")
    for key in ("year_from", "year_to"):
        try:
            cfg[key] = int(cfg.get(key) or 0)
        except (TypeError, ValueError):
            cfg[key] = 0
    return cfg


def save_filter(cfg):
    clean = dict(DEFAULTS)
    clean["hide_revival"] = _as_bool(cfg.get("hide_revival"))
    clean["query"] = str(cfg.get("query") or "").strip()
    clean["group"] = str(cfg.get("group") or "")
    for key in ("year_from", "year_to"):
        try:
            clean[key] = int(cfg.get(key) or 0)
        except (TypeError, ValueError):
            clean[key] = 0
    tmp = FILTER_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILTER_PATH)
    return clean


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
