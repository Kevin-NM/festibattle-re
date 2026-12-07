"""Local gacha simulator for the Festibattle private revival.

Replaces the old behaviour of replaying one recorded /api/gacha/spin response
(which made every banner give the same 10 results and reset the wallet to the
recorded value).  This module:

  * keeps the real /api/gacha/top banners + products (captured payload),
  * rolls rewards per banner from the local fixed-data master tables,
  * deducts the product cost from the active save slot,
  * persists acquired items/skins/accessories/badges/EX skills into
    server/gacha_state.json and merges them into /api/user/top on boot,
  * advances the stamp card per spin and honours ★ guarantees.

Only used offline against the user's own mock server.
"""
import json
import os
import random
import re
import time
import traceback
import uuid
from collections import OrderedDict
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import savedata_lib as sd
import state_store
import gacha_archive as ga
import gacha_filter as gf
import rank_lib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
RAW_DIR = os.path.join(ROOT, "data", "capture", "raw")
ASSETS_DIR = os.path.join(ROOT, "data", "assets")
MASTER_DIR = os.path.join(ASSETS_DIR, "api", "fixed-data", "load")
# MD5 of the ABBM served to the client by the local bootstrap.
MANIFEST_HASH = "193c75084c49f19c927aefc9762f3655"
TOP_FILE = os.path.join(RAW_DIR, "0004_api_user_top.res.bin")
GACHA_TOP_FILE = os.path.join(RAW_DIR, "0087_api_gacha_top.res.bin")
STATE_PATH = os.path.join(HERE, "gacha_state.json")

# One lock for every local state file, shared with the dashboard process.
_LOCK = sd._LOCK
_RNG = random.SystemRandom()

# ResourceType enum (dump/cs/DiffableCs/net/Game/Net/ResourceType.cs)
RT_JEWEL = 2
RT_ITEM = 4
RT_PAID_JEWEL = 10
RT_GACHA_TICKET = 11
RT_CHARA_SKIN = 12
RT_CHARA_ACCESSORY = 13
RT_BADGE = 14
RT_EXTRA_SKILL = 24

# Official provision ratios for a single pull on character banners:
#   ★5 3.2% (battle wear) / ★4 10% / ★3 30% / ★2 56.8%  (sum = 100)
# transcribed from the in-game disclosure (★4 = chip 5 + accessory 5,
# ★3 = chip 20 + accessory 10; the simulator maps the chip filler share
# onto badges, matching the captured official spin 0088).
# Sources: https://appmedia.jp/festibattle/78109538 (ガチャ提供割合) and
# https://hokope.com/archives/147591 (collab: chara 0.4% each, accessory
# 0.375% each).
RARITY_WEIGHTS = ((5, 3.2), (4, 10), (3, 30), (2, 56.8))
# EX-skill chip banners keep the earlier simulator profile (no official
# disclosure was captured for them).
SKILL_RARITY_WEIGHTS = ((5, 4), (4, 14), (3, 32), (2, 50))
# Official per-item pickup rate for featured ★5 wear (percent).
PICKUP_RATE = 0.4

# gachaId -> simulator profile
GACHA_KIND = {
    99001: "chara",
    99012: "chara",
    99032: "chara",
    99005: "skill:1",
    99006: "skill:2",
    99007: "skill:3",
    99008: "skill:4",
    10001: "chara",
    40001: "chara",
}

# Collab character groups (charaId from master 101).  A themed banner only
# draws costumes/accessories belonging to its own group.
COLLAB_GROUPS = {
    "monst": {21, 22, 23, 25, 37},
    "shiro": {8, 10, 18, 20, 31, 32, 43},
    "nyanco": {26, 27, 28, 29, 30},
    "miku": {34, 20014},
    "aot": {39, 45},
    "rezero": {40},
    "tokyo": {41},
    "toaru": {42},
    "tensura": {44},
}
COLLAB_CHARAS = {cid for ids in COLLAB_GROUPS.values() for cid in ids}

# Item names that identify a collab theme even when the item has no collab
# charaId (shared accessories such as ミクチャンリュック are stored under
# chara 0) or no chara at all (badges such as 奇跡を呼ぶ歌姫).
THEME_KEYWORDS = {
    "monst": ("モンスト", "モンスターストライク"),
    "shiro": ("白猫", "セラフィム", "彼方を観る少女", "超越者たちの昼下がり"),
    "nyanco": ("にゃんこ", "ネコムート", "フィーバーニャイト",
               "侵略するにゃ", "小さくて可愛いの"),
    "miku": ("初音", "歌姫", "ミクチャン", "ディーヴァ"),
    "aot": ("巨人", "調査兵団", "エレン", "リヴァイ", "ミカサ", "アルミン",
            "マフラー", "進み続け", "壁の外"),
    "rezero": ("リゼロ", "レム", "エミリア", "スバル", "ベアトリス"),
    "tokyo": ("東京卍", "マイキー", "タケミチ", "千冬"),
    "toaru": ("とある", "御坂", "一方通行", "インデックス", "食蜂"),
    "tensura": ("転スラ", "リムル", "ミリム", "ベニマル"),
    # VSPO (ぶいすぽっ!) collab commemorative chips: event goods, no gacha
    # banner of their own, so they stay out of every pool.
    "vspo": ("ぶいすぽ",),
}

# Banner text: "1、3、5回目は★5確定" on the two selection banners.  The
# 1st, 3rd and 5th 10-pull of the product contain a guaranteed featured ★5.
STEP_UP_FIVE_STAR = {
    99012: (1, 3, 5),
    99032: (1, 3, 5),
}

# server/gacha_limit_mode.json {"mode": "refill"} (default) starts a fresh
# 5-pull cycle when a TotalCount product hits 0, so the "5回限定" paid
# banner stays usable offline.  "real" keeps the original one-shot limit.
LIMIT_MODE_PATH = os.path.join(HERE, "gacha_limit_mode.json")

_MASTERS = {}


# ---------------------------------------------------------------------------
# master data
# ---------------------------------------------------------------------------
def _unpack_file(path):
    import msgpack
    with open(path, "rb") as f:
        return msgpack.unpackb(f.read(), raw=False, strict_map_key=False)


def _master(num):
    if num not in _MASTERS:
        data = _unpack_file(os.path.join(MASTER_DIR, f"{num}.msgpack"))
        lst = data["fixedDataList"]
        _MASTERS[num] = list(lst.values())[0]
    return _MASTERS[num]


def skins():
    return _master(102)


def accessories():
    return _master(104)


@lru_cache(maxsize=1)
def _accessory_icon_ids():
    manifest = Path(ASSETS_DIR, "a", "__manifests", f"manifest_{MANIFEST_HASH}.abbm")
    try:
        data = manifest.read_bytes()
    except OSError:
        return None
    # ABBM stores logical bundle paths in its string table. The accessory
    # list asks for icon 1; prototype weapons with no entry cannot render.
    ids = re.findall(rb"sprites/accessory/acs_icn_([0-9]+)_1\.ab", data, re.IGNORECASE)
    return frozenset(map(int, ids)) or None


def _accessory_has_icon(accessory_id):
    icons = _accessory_icon_ids()
    return icons is None or accessory_id in icons


def selectable_accessories():
    return [row for row in accessories() if _accessory_has_icon(row["id"])]


def visible_accessory_equipment(equipment):
    """Use the hero's default model for accessory slots with no icon bundle."""
    if not isinstance(equipment, dict):
        return equipment
    visible = equipment
    for slot in ("head", "back", "weapon"):
        id_key = f"{slot}AccessoryId"
        if equipment.get(id_key) and not _accessory_has_icon(equipment[id_key]):
            if visible is equipment:
                visible = dict(equipment)
            visible.pop(id_key)
            visible.pop(f"{slot}AccessoryColorId", None)
    return visible if visible is equipment or visible else []


def badges():
    return _master(202)


def extra_skills():
    return _master(213)


def charas():
    return _master(101)


def _index(lst, key="id"):
    return {str(x.get(key)): x for x in lst if isinstance(x, dict)}


def gacha_top():
    return _unpack_file(GACHA_TOP_FILE)


# ---------------------------------------------------------------------------
# historical banner archive (server/gacha_archive.py)
# ---------------------------------------------------------------------------
_ARCHIVE_META = None
_ARCHIVE_ENTRIES = None
_COLLAB_STARTS = None


def _archive_meta():
    global _ARCHIVE_META
    if _ARCHIVE_META is None:
        _ARCHIVE_META = {m["id"]: m for m in ga.load()}
    return _ARCHIVE_META


def _archive_start(meta):
    """Banner start as a tz-aware datetime (the masters use +09:00)."""
    text = meta.get("start")
    if not text:
        return None
    if len(text) == 10:
        text += "T16:00:00+09:00"
    return _parse_dt(text)


def _collab_starts():
    """{group: [banner start datetime, ...]} from the archive."""
    global _COLLAB_STARTS
    if _COLLAB_STARTS is None:
        out = {}
        for m in _archive_meta().values():
            group = m.get("group")
            if not group:
                continue
            d = _archive_start(m)
            if d is not None:
                out.setdefault(group, []).append(d)
        _COLLAB_STARTS = out
    return _COLLAB_STARTS


def _era_match(item, start, release):
    if start is None:
        return True
    d = release(item)
    return d is not None and abs((d - start).days) <= 4


# GachaTopShowcaseController creates the showcase model only after it has
# streamed that reward's demonstration movie.  The movie bundles live in
# a/video/gacha/{skin,extraskill}; when the bundle is absent the async chain
# faults and the pedestal stays empty (verified in game: with the movies
# 404'd, page 3 never shows a character).  Only advertise rewards whose
# movie is actually in the asset set.
VIDEO_DIR = os.path.join(ROOT, "data", "assets", "a", "video", "gacha")

_VIDEO_IDS = None


def _video_ids():
    """{ResourceType: {referenceId}} for rewards with a showcase movie."""
    global _VIDEO_IDS
    if _VIDEO_IDS is None:
        found = {}
        for ref_type, sub, pattern in (
                (RT_CHARA_SKIN, "skin", r"^skin_(\d+)_"),
                (RT_EXTRA_SKILL, "extraskill", r"^ecp_(\d+)_")):
            ids = set()
            try:
                names = os.listdir(os.path.join(VIDEO_DIR, sub))
            except OSError:
                names = []
            for name in names:
                m = re.match(pattern, name)
                if m:
                    ids.add(int(m.group(1)))
            found[ref_type] = ids
        _VIDEO_IDS = found
    return _VIDEO_IDS


def _showcase_capable(items):
    """Drop recommended rewards whose demonstration movie is missing."""
    have = _video_ids()
    keep = [it for it in items
            if it[1] in have.get(it[0], ())]
    return keep or items


def _archive_featured(meta):
    """Pick-up rewards advertised on an archived banner."""
    kind = meta.get("kind") or "chara"
    if kind.startswith("skill"):
        try:
            ctype = _to_int(kind.split(":", 1)[1])
        except Exception:
            ctype = 0
        pool = [s for s in extra_skills()
                if not ctype or _to_int(s.get("charaType")) == ctype]
        pool.sort(key=lambda s: _to_int(s.get("id")))
        return _showcase_capable(
            [(RT_EXTRA_SKILL, s["id"]) for s in pool[:6]])

    skin_by_id = _index(skins())
    chara_by_id = _index(charas())
    start = _archive_start(meta)
    group = meta.get("group")
    scope = COLLAB_GROUPS.get(group) if group else None

    def release(s):
        d = _parse_dt(s.get("displayStartAt"))
        if d is None:
            ch = chara_by_id.get(str(s.get("charaId")))
            if ch is not None:
                d = _parse_dt(ch.get("displayStartAt"))
        return d

    def five_star(s):
        return _to_int(s.get("rarity")) >= 5 and _to_int(s.get("type")) == 1

    if meta.get("select") and scope:
        pool = [s for s in skins() if five_star(s)
                and _to_int(s.get("charaId")) in scope]
        if start:
            pool = [s for s in pool
                    if release(s) is None or release(s) <= start]
        pool.sort(key=lambda s: _to_int(s.get("id")))
        return _showcase_capable(
            [(RT_CHARA_SKIN, s["id"]) for s in pool[:12]])

    if group:
        base = [s for s in skins() if five_star(s)
                and _to_int(s.get("charaId")) in scope]
        pool = base
        if start:
            # New hero skins released with the collab, including original
            # heroes wearing a collab outfit (e.g. the AoT survey corps).
            era = [s for s in skins() if five_star(s)
                   and _era_match(s, start, release)]
            if era:
                pool = era
        pool.sort(key=lambda s: _to_int(s.get("id")))
        return _showcase_capable(
            [(RT_CHARA_SKIN, s["id"]) for s in pool[:12]])

    # original-cast event, campaign or all-star banner
    pool = []
    for s in skins():
        if not five_star(s):
            continue
        if meta.get("allstar"):
            pool.append(s)
        elif _era_match(s, start, release):
            pool.append(s)
    if not pool:
        pool = [s for s in skins() if five_star(s)]
    pool.sort(key=lambda s: _to_int(s.get("id")))
    return _showcase_capable(
        [(RT_CHARA_SKIN, s["id"]) for s in pool[:12]])


def _archive_entries():
    global _ARCHIVE_ENTRIES
    if _ARCHIVE_ENTRIES is None:
        _ARCHIVE_ENTRIES = [ga.client_entry(m, _archive_featured(m))
                            for m in ga.load()]
    return _ARCHIVE_ENTRIES


_PRODUCTS = None


def _products():
    global _PRODUCTS
    if _PRODUCTS is None:
        out = {}
        for g in gacha_top().get("gachaList") or []:
            for p in g.get("products") or []:
                out[p.get("id")] = (g, p)
        for g in _archive_entries():
            for p in g.get("products") or []:
                out[p.get("id")] = (g, p)
        _PRODUCTS = out
    return _PRODUCTS


# ---------------------------------------------------------------------------
# persistent state (per save slot)
# ---------------------------------------------------------------------------
def _empty_slot_state():
    return {
        "resources": {},
        "charas": {},
        "charaSkins": {},
        "charaAccessories": {},
        "badges": {},
        "extraSkills": {},
        "charaStyleCards": {},
        "charaEmotes": {},
        "stamps": {},
        "history": [],
    }


def load_state():
    # A damaged file is kept and restored from its backup; returning an empty
    # state here would let the next save wipe every pulled item.
    return state_store.read_json(
        STATE_PATH, lambda: {"slots": {}},
        lambda st: isinstance(st, dict) and isinstance(st.get("slots"), dict))


def save_state(st):
    state_store.write_json(STATE_PATH, st, indent=1)


def slot_state(st, slot_id):
    s = st.setdefault("slots", {}).setdefault(slot_id, {})
    base = _empty_slot_state()
    for k, v in base.items():
        s.setdefault(k, v)
    return s


# ---------------------------------------------------------------------------
# merge helpers (state -> /api/user/top userPersistentData)
# ---------------------------------------------------------------------------
def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def merge_inventory(pdata, slot):
    """Apply persisted gacha acquisitions on top of an archive user object."""
    if not isinstance(pdata, dict) or not slot:
        return pdata
    res = pdata.get("resources")
    if isinstance(res, list):
        by_key = {(r.get("referenceType"), r.get("referenceId")): r
                  for r in res if isinstance(r, dict)}
        for k, entry in (slot.get("resources") or {}).items():
            t, _, i = k.partition(":")
            key = (_to_int(t), _to_int(i))
            cur = by_key.get(key)
            if cur is None:
                cur = {"referenceType": key[0], "referenceId": key[1],
                       "referenceAmount": 0}
                res.append(cur)
                by_key[key] = cur
            cur["referenceAmount"] = _to_int(entry.get("referenceAmount"))
    _merge_list(pdata, "charaSkins", slot.get("charaSkins"), "charaSkinId")
    _merge_list(pdata, "charaAccessories", slot.get("charaAccessories"),
                "charaAccessoryId")
    _merge_list(pdata, "badges", slot.get("badges"), "badgeId")
    _merge_list(pdata, "extraSkills", slot.get("extraSkills"), "extraSkillId")
    _merge_list(pdata, "charaStyleCards", slot.get("charaStyleCards"),
                "userCharaStyleCardId")
    _merge_list(pdata, "charaEmotes", slot.get("charaEmotes"), "charaEmoteId")
    _merge_list(pdata, "charas", slot.get("charas"), "charaId")
    # A pulled costume also unlocks its hero.  Older saves stored the skin
    # without the chara entry, so derive the missing unlocks from the owned
    # skins (and remember them so a later spin persists them).
    _ensure_chara_unlocks(pdata, slot)
    return pdata


def apply_slot_profile(data, slot, inventory):
    """Build the same profile for login, character actions, gacha and preview."""
    import account_presets
    preset = slot.get("preset") if slot else None
    pdata = data.get("userPersistentData") if isinstance(data, dict) else None
    if isinstance(pdata, dict) and preset == account_presets.FRESH:
        account_presets.reset_fresh(pdata, slot)
    data = sd.apply_user_top(data, slot)
    pdata = data.get("userPersistentData")
    merge_inventory(pdata, inventory)
    if isinstance(pdata, dict) and preset in account_presets.FILL:
        account_presets.apply(pdata, slot)
    if isinstance(pdata, dict):
        rank_lib.apply_hero_grades(slot, pdata)
        materials = pdata.setdefault("ugcMaterials", [])
        owned = {row["ugcMaterialId"] for row in materials}
        materials.extend({"ugcMaterialId": row["id"]} for row in _master(205)
                         if row["id"] not in owned)
    if isinstance(pdata, dict) and _accessory_icon_ids() is not None:
        if isinstance(pdata.get("charaAccessories"), list):
            pdata["charaAccessories"] = [row for row in pdata["charaAccessories"]
                                         if isinstance(row, dict)
                                         and _accessory_has_icon(row.get("charaAccessoryId"))]
        charas = pdata.get("charas") or []
        for index, entry in enumerate(charas):
            if not isinstance(entry, dict):
                continue
            uc = entry.get("userChara") or {}
            equipped = uc.get("equipAccessoryInfo")
            visible = visible_accessory_equipment(equipped)
            if visible is not equipped:
                charas[index] = dict(entry, userChara=dict(uc, equipAccessoryInfo=visible))
    return data


def _chara_index(pdata):
    return {str(c.get("charaId")): c for c in (pdata.get("charas") or [])
            if isinstance(c, dict)}


def _make_chara_entry(chara_id, skin_id):
    """Unlocked `charas` entry: userChara + userCharaGrade (server shape)."""
    cm = _index(charas()).get(str(chara_id)) or {}
    sm = _index(skins()).get(str(skin_id)) or {}
    colors = sm.get("colors") or []
    color_id = _to_int(colors[0].get("id")) if colors else skin_id * 100 + 1
    skin_no = _to_int(sm.get("skinNo")) or 1
    style_id = chara_id * 1000 + skin_no
    return {
        "charaId": chara_id,
        "userChara": {
            "userCharaId": str(uuid.uuid5(uuid.NAMESPACE_URL,
                                          "festibattle/chara/%d" % chara_id)),
            "charaId": chara_id,
            "level": 1,
            "exp": 0,
            "skillLevel": 1,
            "skillExp": 0,
            "equipSkinId": skin_id,
            "equipSkinColorId": color_id,
            "equipStyleCardId": style_id,
            "subStyleCardSlots": [{"slotNo": n} for n in range(1, 6)],
            "badgeSlots": [{"slotNo": n} for n in range(1, 5)],
            "extraSkillSlots": [{"slotNo": n} for n in range(1, 3)],
            "equipAccessoryInfo": [],
            "emotes": {"emoteId1": 1, "emoteId2": 2,
                       "emoteId3": 3, "emoteId4": 4},
            "bondPoint": 0,
        },
        "userCharaGrade": {
            "playerCharaType": 1,
            "charaId": chara_id,
            "gradeId": 6,
            "subGradeId": 63,
            "point": 0,
        },
    }


def _ensure_chara_unlocks(pdata, slot):
    """Give every owned skin's hero a chara entry if it is still locked."""
    owned = pdata.get("charaSkins") or []
    if not isinstance(owned, list) or not owned:
        return {}
    idx = _chara_index(pdata)
    charas_list = pdata.get("charas")
    if not isinstance(charas_list, list):
        charas_list = []
        pdata["charas"] = charas_list
    skin_by_id = _index(skins())
    added = {}
    for s in owned:
        if not isinstance(s, dict):
            continue
        skin_id = _to_int(s.get("charaSkinId"))
        sm = skin_by_id.get(str(skin_id)) or {}
        chara_id = _to_int(sm.get("charaId"))
        if not chara_id:
            continue
        cur = idx.get(str(chara_id))
        if cur is not None and _to_int((cur.get("userCharaGrade") or {})
                                       .get("gradeId")):
            continue
        entry = _make_chara_entry(chara_id, skin_id)
        if cur is None:
            charas_list.append(entry)
            idx[str(chara_id)] = entry
        else:
            cur.update(entry)
        added[str(chara_id)] = entry
    if added:
        slot.setdefault("charas", {}).update(added)
    return added


def _merge_list(pdata, field, stored, key):
    if not stored:
        return
    lst = pdata.get(field)
    if not isinstance(lst, list):
        if not isinstance(stored, dict):
            return
        lst = []
        pdata[field] = lst
    idx = {str(x.get(key)): x for x in lst if isinstance(x, dict)}
    for k, entry in stored.items():
        cur = idx.get(str(k))
        if cur is None:
            lst.append(entry)
        else:
            cur.update(entry)


# ---------------------------------------------------------------------------
# candidate pools
# ---------------------------------------------------------------------------
def _featured(gacha, ref_type):
    out = []
    for rr in gacha.get("recommendedRewardList") or []:
        r = rr.get("reward") or {}
        if r.get("referenceType") == ref_type:
            out.append(r.get("referenceId"))
    return out


def _owned_sets(pdata):
    return {
        "skins": {s.get("charaSkinId") for s in (pdata.get("charaSkins") or [])
                  if isinstance(s, dict)},
        "accessories": {a.get("charaAccessoryId")
                        for a in (pdata.get("charaAccessories") or [])
                        if isinstance(a, dict)},
        "badges": {b.get("badgeId") for b in (pdata.get("badges") or [])
                   if isinstance(b, dict)},
        "skills": {e.get("extraSkillId") for e in (pdata.get("extraSkills") or [])
                   if isinstance(e, dict)},
        "charas": {c.get("charaId") for c in (pdata.get("charas") or [])
                   if isinstance(c, dict)},
    }


def _make_reward(ref_type, ref_id, amount=1, rarity=3, weight=1):
    return {"referenceType": ref_type, "referenceId": ref_id,
            "referenceAmount": max(1, _to_int(amount)), "rarity": rarity,
            "weight": weight}


# The reveal animation (GachaPerformanceBadgeViewModel) writes a badge name
# one character at a time into the badge element's fixed name rows
# (GachaPerformanceBaseViewModel ABBMN=10 / ABBMO=7).  A badge name longer
# than 10 characters overflows the first row and throws
# ArgumentOutOfRangeException inside SetNameChars, which leaves the gacha
# scene stuck on a black screen.  Skins and accessories use larger prefabs
# (verified with a 13-char 5★ skin and a 12-char accessory), so only badges
# need this guard.
BADGE_NAME_MAX = 10


def _badge_reveal_safe(badge):
    name = badge.get("name") or ""
    return bool(name) and len(name) <= BADGE_NAME_MAX


def _parse_dt(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _released_at(item, cutoff, chara_by_id):
    """True when the item existed on the banner's start date.

    Only charas and accessories carry displayStartAt; a skin inherits its
    character's date.  Items with no date at all are always allowed.
    """
    if cutoff is None:
        return True
    d = _parse_dt(item.get("displayStartAt"))
    if d is None:
        ch = chara_by_id.get(str(item.get("charaId")))
        if ch is not None:
            d = _parse_dt(ch.get("displayStartAt"))
    return d is None or d <= cutoff


def _banner_chara_scope(gacha, skin_by_id):
    """Character ids allowed in this banner's 2-4★ pools.

    The featured ★5 skins identify the banner's theme.  A selection banner
    (MonSt / 白猫) is limited to that collab group; an all-star or special
    banner also includes the original cast when an original character is
    featured.  Returns None when the banner has no featured skins.
    """
    featured = set()
    groups = set()
    for rr in gacha.get("recommendedRewardList") or []:
        r = rr.get("reward") or {}
        if r.get("referenceType") != RT_CHARA_SKIN:
            continue
        sk = skin_by_id.get(str(r.get("referenceId")))
        if not sk:
            continue
        cid = _to_int(sk.get("charaId"))
        if not cid:
            continue
        featured.add(cid)
        for name, ids in COLLAB_GROUPS.items():
            if cid in ids:
                groups.add(name)
    if not featured:
        return None
    scope = set()
    for name in groups:
        scope |= COLLAB_GROUPS[name]
    if featured - COLLAB_CHARAS:
        # an original character is featured, so the original cast is in scope
        scope |= {_to_int(s.get("charaId")) for s in skin_by_id.values()} \
                 - COLLAB_CHARAS
    return scope


def _acc_chara(item):
    """Character id encoded in an accessory id.

    Accessory ids are <subEquipType>*1e8 + <charaId>*1000 + <seq>, so e.g.
    30000001001 is chara 1's first weapon and 11000000005 is a common
    headwear item (chara 0).  Accessories carry no charaId field, so this is
    the only way to keep a themed banner's accessory pool on-theme.
    """
    try:
        sub = _to_int(item.get("subEquipType"))
        aid = _to_int(item.get("id"))
        if not sub or not aid:
            return 0
        return max(0, (aid - sub * 100000000) // 1000)
    except Exception:
        return 0


# Bare ネコ / エル are substrings of ordinary words (猫たちの… / ジュエルフラワー),
# so matching them would mis-tag original badges.  The full collab names
# (覚醒のネコムート, ネコヴァルキリー・真, …) still catch those badges.
_GENERIC_COLLAB_NAMES = {"ネコ", "エル"}
_COLLAB_NAME_KEYS = None


def _collab_name_keys():
    """Collab character name -> group, for flavor-text attribution."""
    global _COLLAB_NAME_KEYS
    if _COLLAB_NAME_KEYS is None:
        cb = _index(charas())
        keys = {}
        for group, ids in COLLAB_GROUPS.items():
            for cid in ids:
                n = (cb.get(str(cid)) or {}).get("name")
                if n and n not in _GENERIC_COLLAB_NAMES:
                    keys[n] = group
        _COLLAB_NAME_KEYS = keys
    return _COLLAB_NAME_KEYS


def _item_theme(item):
    """Collab group an item belongs to, or None for generic/original items.

    Resolution order: collab keyword in the name, collab charaId (skins and
    character accessories), collab keyword / character name in the flavor
    text, then release date close to a collab banner start (shared chara-0
    accessories and other collab-only goods).  Badges carry neither charaId
    nor displayStartAt, so for them the flavor text is the only attribution
    signal (e.g. 最後の戦い = リヴァイ = 進撃の巨人 badge).
    """
    if not isinstance(item, dict):
        return None
    name = item.get("name") or ""
    for group, keys in THEME_KEYWORDS.items():
        if any(k and k in name for k in keys):
            return group
    cid = _to_int(item.get("charaId")) or _acc_chara(item)
    if cid:
        for group, ids in COLLAB_GROUPS.items():
            if cid in ids:
                return group
        return None
    flavor = item.get("flavorText") or ""
    text = (name + " " + flavor).strip()
    if text:
        for group, keys in THEME_KEYWORDS.items():
            if any(k and k in text for k in keys):
                return group
        for cname, group in _collab_name_keys().items():
            if cname in text:
                return group
    d = _parse_dt(item.get("displayStartAt"))
    if d is not None:
        for group, starts in _collab_starts().items():
            if any(abs((d - s).days) <= 4 for s in starts):
                return group
    return None


def _featured_theme(gacha, skin_by_id, acc_by_id, badge_by_id):
    """(groups, has_original, found) advertised by a live banner."""
    groups = set()
    has_original = False
    found = False
    for rr in gacha.get("recommendedRewardList") or []:
        r = rr.get("reward") or {}
        rt = _to_int(r.get("referenceType"))
        rid = str(r.get("referenceId"))
        if rt == RT_CHARA_SKIN:
            obj = skin_by_id.get(rid)
        elif rt == RT_CHARA_ACCESSORY:
            obj = acc_by_id.get(rid)
        elif rt == RT_BADGE:
            obj = badge_by_id.get(rid)
        elif rt == RT_EXTRA_SKILL:
            found = True
            continue
        else:
            obj = None
        if not obj:
            continue
        found = True
        theme = _item_theme(obj)
        if theme:
            groups.add(theme)
        else:
            has_original = True
    return groups, has_original, found


def build_pools(gacha, pdata):
    """Return {rarity: [reward dicts]} for a banner.

    Strict pool-validity rules (official-like):
      * collab items only drop on banners of their own collab group;
      * normal / all-star / special / event banners draw original cast only
        (even when the captured pickup list advertised a collab skin);
      * uniforms (type 2) only drop on the uniform banner;
      * nothing released after the banner's start date may drop;
      * rarity totals follow the official disclosure (3.2/10/30/56.8) and
        featured ★5 wear keep the 0.4% per-item pickup rate, the rest of the
        ★5 share is spread over the whole eligible lineup so a jackpot is
        no longer "every ★5 roll".
    """
    gid = _to_int(gacha.get("id"))
    meta = _archive_meta().get(gid)
    kind = (meta or {}).get("kind") or GACHA_KIND.get(gid, "chara")
    skin_by_id = _index(skins())
    chara_by_id = _index(charas())
    acc_by_id = _index(selectable_accessories())
    badge_by_id = _index(badges())
    skill_by_id = _index(extra_skills())
    groups = {5: OrderedDict(), 4: OrderedDict(), 3: OrderedDict(), 2: OrderedDict()}

    if meta is not None:
        # archived banners honour their own recorded theme / start
        cutoff = _archive_start(meta)
        allow_groups = {meta["group"]} if meta.get("group") else set()
    else:
        name = gacha.get("name") or ""
        cutoff = _parse_dt(gacha.get("startAt"))
        fg, has_orig, found = _featured_theme(
            gacha, skin_by_id, acc_by_id, badge_by_id)
        # a collab banner only when the advertised lineup is purely one
        # collab group; mixed / all-star lineups stay original-only
        allow_groups = set(fg) if (found and fg and not has_orig) else set()
    uniform = gid == 40001 or "ユニフォーム" in (gacha.get("name") or "")

    def allowed(item):
        theme = _item_theme(item)
        if theme is not None:
            return theme in allow_groups
        return _released_at(item, cutoff, chara_by_id)

    def add(rarity, reward):
        groups[rarity][(reward["referenceType"], reward["referenceId"])] = reward

    if kind.startswith("skill:"):
        ctype = _to_int(kind.split(":", 1)[1])
        feat = [i for i in _featured(gacha, RT_EXTRA_SKILL) if str(i) in skill_by_id]
        for sid in feat:
            add(5, _make_reward(RT_EXTRA_SKILL, sid, 1, 5))
        feat_set = {str(x) for x in feat}
        for sid, sk in skill_by_id.items():
            if ctype and _to_int(sk.get("charaType")) != ctype:
                continue
            r = 5 if sid in feat_set else 4
            add(r, _make_reward(RT_EXTRA_SKILL, sk["id"], 1, r,
                                weight=4 if r == 4 else 1))
        for bid, b in badge_by_id.items():
            if ctype and _to_int(b.get("charaType")) != ctype:
                continue
            if not _badge_reveal_safe(b):
                continue
            if not allowed(b):
                continue
            br = _to_int(b.get("rarity"))
            if br >= 4:
                add(4, _make_reward(RT_BADGE, b["id"], 1, 4))
            elif br == 3:
                add(3, _make_reward(RT_BADGE, b["id"], 1, 3, weight=3))
            else:
                # low-rarity badges are the 2★ filler (the result screen has
                # card elements for badges but not for plain items)
                add(2, _make_reward(RT_BADGE, b["id"], 1, 2, weight=6))
        # featured chips stay rare: promote the rest of the featured banner
        return groups

    # character / outfit banners
    feat_skins = [i for i in _featured(gacha, RT_CHARA_SKIN)
                  if str(i) in skin_by_id]
    if uniform:
        pool5 = [s for s in skin_by_id.values()
                 if _to_int(s.get("type")) == 2 and allowed(s)]
    elif allow_groups:
        pool5 = [s for s in skin_by_id.values()
                 if _to_int(s.get("type")) == 1
                 and _to_int(s.get("rarity")) >= 5
                 and _item_theme(s) in allow_groups
                 and _released_at(s, cutoff, chara_by_id)]
    else:
        pool5 = [s for s in skin_by_id.values()
                 if _to_int(s.get("type")) == 1
                 and _to_int(s.get("rarity")) >= 5
                 and _item_theme(s) is None
                 and _released_at(s, cutoff, chara_by_id)]
    if not pool5:
        # very early cutoff: fall back to the launch original lineup
        pool5 = [s for s in skin_by_id.values()
                 if _to_int(s.get("type")) == 1
                 and _to_int(s.get("rarity")) >= 5
                 and _item_theme(s) is None]
    # NPC / captain skins (chara category != 1) never drop in the gacha
    pool5 = [s for s in pool5
             if _to_int((chara_by_id.get(str(s.get("charaId"))) or {})
                        .get("category")) == 1]
    pool5.sort(key=lambda s: _to_int(s.get("id")))
    feat_set = {str(i) for i in feat_skins} & {str(s["id"]) for s in pool5}
    n, f = len(pool5), len(feat_set)
    # Weights are absolute per-item percentages.  Collab lineups keep the
    # official 0.4% per skin (scaled down only if the group alone would
    # exceed the 3.2% ★5 ceiling).  Original / uniform lineups give featured
    # wear 0.4% each (capped so the rest keeps >= 0.8%) and spread the
    # remainder evenly over every other ★5, so a jackpot is no longer
    # "every ★5 roll".
    if allow_groups and not uniform:
        each = min(PICKUP_RATE, 3.2 / n) if n else 0.0
        for s in pool5:
            add(5, _make_reward(RT_CHARA_SKIN, s["id"], 1, 5, weight=each))
    else:
        each_f = PICKUP_RATE
        if f and each_f * f > 2.4:
            each_f = 2.4 / f
        if n == f:
            each_f = 3.2 / n if n else 0.0
        rest = max(0.8, 3.2 - each_f * f) if n > f else 0.0
        for s in pool5:
            w = each_f if str(s["id"]) in feat_set else rest / (n - f)
            add(5, _make_reward(RT_CHARA_SKIN, s["id"], 1, 5, weight=w))

    # ★4 = accessories (official accessory share; the chip share is mapped
    # onto badges below, as in the captured official spin 0088).
    acc4 = [a for a in acc_by_id.values()
            if _to_int(a.get("rarity")) >= 4 and allowed(a)]
    acc3 = [a for a in acc_by_id.values()
            if _to_int(a.get("rarity")) == 3 and allowed(a)]
    badge3 = [b for b in badge_by_id.values()
              if _badge_reveal_safe(b) and allowed(b)
              and _to_int(b.get("rarity")) >= 3]
    badge2 = [b for b in badge_by_id.values()
              if _badge_reveal_safe(b) and allowed(b)
              and _to_int(b.get("rarity")) <= 2]
    for a in acc4:
        add(4, _make_reward(RT_CHARA_ACCESSORY, a["id"], 1, 4,
                            weight=10.0 / max(1, len(acc4))))
    for a in acc3:
        add(3, _make_reward(RT_CHARA_ACCESSORY, a["id"], 1, 3,
                            weight=10.0 / max(1, len(acc3))))
    for b in badge3:
        add(3, _make_reward(RT_BADGE, b["id"], 1, 3,
                            weight=20.0 / max(1, len(badge3))))
    for b in badge2:
        add(2, _make_reward(RT_BADGE, b["id"], 1, 2,
                            weight=56.8 / max(1, len(badge2))))
    return groups


def _pick(groups, rarity):
    pool = list(groups.get(rarity, {}).values())
    if not pool:
        # fall back to the nearest available rarity
        for r in (rarity - 1, rarity + 1, 3, 4, 5, 2):
            pool = list(groups.get(r, {}).values())
            if pool:
                break
    if not pool:
        # last resort: a low-rarity badge still renders as a result card
        badge = next((b for b in badges()
                      if _to_int(b.get("rarity")) <= 2 and _badge_reveal_safe(b)),
                     None)
        if badge is not None:
            return _make_reward(RT_BADGE, badge["id"], 1, 2)
        acc = next(iter(selectable_accessories()), None)
        if acc is not None:
            return _make_reward(RT_CHARA_ACCESSORY, acc["id"], 1, 3)
        return _make_reward(RT_ITEM, 10005, 10, 2)
    total = sum(max(1e-9, float(r.get("weight") or 1)) for r in pool)
    x = _RNG.uniform(0, total)
    upto = 0
    for r in pool:
        upto += max(1e-9, float(r.get("weight") or 1))
        if x <= upto:
            return dict(r)
    return dict(pool[-1])


def _roll_rarity(min_rarity=2, weights=None):
    choices = [(r, w) for r, w in (weights or RARITY_WEIGHTS) if r >= min_rarity]
    total = sum(w for _, w in choices)
    x = _RNG.uniform(0, total)
    upto = 0
    for r, w in choices:
        upto += w
        if x <= upto:
            return r
    return choices[-1][0]


def rarity_weights(groups, kind="chara"):
    """Per-banner rarity roll weights.

    build_pools stores ★5 weights as absolute per-item percentages, so the
    ★5 total is their sum (3.2 for original / uniform lineups, n*0.4 for
    collab lineups).  The lower rarities keep the official 10/30/56.8 shape
    scaled to fill the remaining share of 100%.
    """
    if kind.startswith("skill:"):
        return SKILL_RARITY_WEIGHTS
    sum5 = min(3.2, sum(float(r.get("weight") or 0)
                        for r in groups.get(5, {}).values()))
    scale = (100.0 - sum5) / 96.8
    return ((5, sum5), (4, 10 * scale), (3, 30 * scale), (2, 56.8 * scale))


# ---------------------------------------------------------------------------
# stamp card
# ---------------------------------------------------------------------------
def _stamp_for_card(card, cur):
    sheet = _to_int(cur.get("sheetNo")) or 1
    stamp = _to_int(cur.get("stampNo")) or 0
    loop = _to_int(cur.get("loopCount")) or 0
    stamps_per_sheet = max(
        [_to_int(r.get("stampNo")) for r in card.get("rewards") or []] or [10])
    stamp += 1
    if stamp > stamps_per_sheet:
        stamp = 1
        sheet += 1
        loop += 1
    reward = None
    for r in card.get("rewards") or []:
        if _to_int(r.get("sheetNo")) == sheet and _to_int(r.get("stampNo")) == stamp:
            reward = r
            break
    return {"sheetNo": sheet, "stampNo": stamp, "loopCount": loop}, reward


# ---------------------------------------------------------------------------
# spin
# ---------------------------------------------------------------------------
def _new_token(n=8):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz0123456789"
    return "".join(_RNG.choice(alphabet) for _ in range(n))


def _limit_key(product):
    return str(_to_int(product.get("id")))


_LIMIT_CAPS = None


def _limit_caps():
    """Captured TotalCount caps per product (the snapshot's original rest)."""
    global _LIMIT_CAPS
    if _LIMIT_CAPS is None:
        caps = {}
        for g in gacha_top().get("gachaList") or []:
            for p in g.get("products") or []:
                if p.get("limitType") is not None:
                    caps[str(_to_int(p.get("id")))] = _to_int(
                        p.get("limitRestValue"))
        _LIMIT_CAPS = caps
    return _LIMIT_CAPS


def _limit_mode():
    try:
        with open(LIMIT_MODE_PATH, encoding="utf-8") as f:
            return (json.load(f).get("mode") or "refill").lower()
    except Exception:
        return "refill"


def _remaining(product, ss):
    """Remaining purchases for a limited product (None = unlimited).

    The captured top payload is a snapshot, so for a product that has no
    stored counter yet we subtract the spins already recorded in this slot's
    history.  That way the "あとN回" button matches what has been pulled
    offline instead of staying frozen at the capture value.

    GachaLimitType: 1 = TotalCount (whole period), 2 = DailyCount.
    Daily products count only today's spins, so "1日1回" comes back each day.
    In refill mode a TotalCount product that reaches 0 restarts its captured
    cycle (e.g. the 5-pull selection banner shows あと5回 again).
    """
    if product.get("limitType") is None:
        return None
    key = _limit_key(product)
    pid = _to_int(product.get("id"))
    history = ss.get("history") or []

    if _to_int(product.get("limitType")) == 2:
        cap = max(1, _to_int(_limit_caps().get(key)))
        today = time.strftime("%Y-%m-%d")
        used = sum(1 for h in history
                   if _to_int(h.get("productId")) == pid
                   and str(h.get("ts") or "")[:10] == today)
        return max(0, cap - used)

    stored = (ss.get("limits") or {}).get(key)
    if stored is not None:
        stored = _to_int(stored)
        if stored > 0:
            return stored
        if _limit_mode() == "refill":
            return _to_int(_limit_caps().get(key))
        return 0
    rest = _to_int(_limit_caps().get(key, product.get("limitRestValue")))
    used = sum(1 for h in history if _to_int(h.get("productId")) == pid)
    return max(0, rest - used)


def _apply_limit(product, ss):
    rest = _remaining(product, ss)
    if rest is not None:
        product["limitRestValue"] = rest
    return rest


def patch_gacha_top(data):
    """Offline fixes for the captured gacha top payload.

    * The client's 10-pull confirm locks up when a product carries a
      stampCard (its stamp UI never finishes initialising).  Drop it.
    * Re-apply the per-product purchase limits from the local save slot so
      "あとN回" counts down like the real server did.
    """
    st = load_state()
    slot = sd.get_active_slot()
    ss = slot_state(st, slot.get("id") if slot else "noah")
    for g in data.get("gachaList") or []:
        for p in g.get("products") or []:
            p.pop("stampCard", None)
            _apply_limit(p, ss)

    # Keep the advertised pickup carousel consistent with the strict pools:
    # a non-collab banner must not advertise collab wear it can never drop.
    skin_by_id = _index(skins())
    acc_by_id = _index(accessories())
    badge_by_id = _index(badges())
    for g in data.get("gachaList") or []:
        if _archive_meta().get(_to_int(g.get("id"))):
            continue  # archived entries already carry their own themed list
        groups, has_orig, found = _featured_theme(
            g, skin_by_id, acc_by_id, badge_by_id)
        allow = set(groups) if (found and groups and not has_orig) else set()
        kept = []
        for e in g.get("recommendedRewardList") or []:
            r = e.get("reward") or {}
            ref_type = _to_int(r.get("referenceType"))
            if ref_type == RT_CHARA_ACCESSORY and not _accessory_has_icon(r.get("referenceId")):
                continue
            idx = {RT_CHARA_SKIN: skin_by_id, RT_CHARA_ACCESSORY: acc_by_id,
                   RT_BADGE: badge_by_id}.get(ref_type)
            obj = (idx or {}).get(str(r.get("referenceId")))
            th = _item_theme(obj) if obj else None
            if th is None or th in allow:
                kept.append(e)
        g["recommendedRewardList"] = kept

    # Re-append every historical banner that is not running any more.  The
    # client maps a banner to its artwork by id (bnr_<id>_1.ab), so reusing
    # the original ids restores the original banner images.
    present = {g.get("id") for g in data.get("gachaList") or []}
    for entry in _archive_entries():
        if entry["id"] in present:
            continue
        data.setdefault("gachaList", []).append(entry)

    # Per-save filter (search / series / year / hide revivals) set from the
    # dashboard or the in-game filter page.  The client keeps this list until
    # the gacha scene is rebuilt.  An empty list deadlocks the native cabinet
    # scene -> fall back to all.
    save_id = slot.get("id") if slot else "noah"
    data["gachaList"], _fb = gf.apply_filter(data.get("gachaList") or [],
                                             gf.load_filter(save_id))
    return data


def filter_summary(cfg):
    """How a filter config shapes the full gacha list (live + archive)."""
    universe = list(gacha_top().get("gachaList") or []) + _archive_entries()
    shown, fallback = gf.apply_filter(universe, cfg)
    return {
        "total": len(universe),
        "shown": len(shown),
        "matched": len(gf.filter_entries(universe, cfg)),
        "fallback": fallback,
        "years": sorted({y for y in map(gf._entry_year, universe) if y}),
    }


def handle_spin(body, msgpack):
    """POST /api/gacha/spin -> response dict (msgpack-encodable)."""
    try:
        req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    except Exception:
        req = {}
    product_id = _to_int(req.get("gachaProductId") or req.get("GachaProductId"))
    with _LOCK:
        st = load_state()
        slot = sd.get_active_slot()
        slot_id = slot.get("id") if slot else "noah"
        ss = slot_state(st, slot_id)

        data = apply_slot_profile(_unpack_file(TOP_FILE), slot, ss)
        pdata = data.get("userPersistentData") or {}

        gacha, product = _products().get(product_id, (None, None))
        if product is None:
            # The client only offers products from gacha/top, so anything else
            # is a stale or forged request; it used to become a free pull.
            raise SpinRefused(f"unknown gachaProductId {product_id}")
        gid = _to_int(product.get("gachaId"))

        # Stamp cards are disabled offline: the client's 10-pull confirm
        # screen deadlocks when a stampCard is present (see patch_gacha_top).
        product = {k: v for k, v in product.items() if k != "stampCard"}

        inv = _Inventory(pdata, ss)
        jewel = pdata.setdefault("jewel", {"paid": 0, "free": 0})
        paid = _to_int(jewel.get("paid"))
        free = _to_int(jewel.get("free"))
        cost_type = _to_int(product.get("costType"))
        cost = max(0, _to_int(product.get("costAmount")))
        ticket_delta = {}
        if cost_type == RT_PAID_JEWEL:
            if paid < cost:
                raise SpinRefused(f"paid jewels {paid} < cost {cost}")
            paid -= cost
        elif cost_type == RT_GACHA_TICKET:
            ticket_id = _to_int(product.get("costId"))
            if _ticket_balance(pdata, ticket_id) < cost:
                raise SpinRefused(f"gacha ticket {ticket_id}: {_ticket_balance(pdata, ticket_id)} < cost {cost}")
            ticket_delta = _consume_ticket(pdata, ticket_id, cost)
        elif cost_type == RT_JEWEL:
            # Free jewels first, the rest from paid ones: the client's confirm
            # dialog shows this split (GachaCostDiff "AdditionalAmount") and
            # offers the jewel shop (GoShop) when even the total is short.
            if free + paid < cost:
                raise SpinRefused(f"jewels {free}+{paid} < cost {cost}")
            from_free = min(free, cost)
            free -= from_free
            paid -= cost - from_free
        jewel["paid"] = paid
        jewel["free"] = free

        spin_count = max(1, _to_int(product.get("spinCount")) or 1)
        groups = build_pools(gacha, pdata)
        meta = _archive_meta().get(gid)
        kind = (meta or {}).get("kind") or GACHA_KIND.get(gid, "chara")
        weights = rarity_weights(groups, kind)
        rewards = []
        used = set()
        for _ in range(spin_count):
            rarity = 2
            reward = None
            for _try in range(10):
                rarity = _roll_rarity(2, weights)
                reward = _pick(groups, rarity)
                key = (reward.get("referenceType"), reward.get("referenceId"))
                if key not in used:
                    break
            used.add((reward.get("referenceType"), reward.get("referenceId")))
            reward["rarity"] = rarity
            rewards.append(reward)

        # Step-up banner: 1st / 3rd / 5th 10-pull guarantees a featured ★5.
        # With limit refill the cycle restarts, so the count wraps at the cap.
        prior = sum(1 for h in ss.get("history") or []
                    if _to_int(h.get("productId")) == product_id)
        steps = STEP_UP_FIVE_STAR.get(gid, ())
        step = prior + 1
        if steps and _limit_mode() == "refill" \
                and _to_int(product.get("limitType")) == 1:
            cycle = max(1, _to_int(_limit_caps().get(
                _limit_key(product))) or max(steps))
            step = prior % cycle + 1
        if spin_count >= 10 and step in steps \
                and not any(r["rarity"] >= 5 for r in rewards):
            rewards[-1] = _pick(groups, 5)
            rewards[-1]["rarity"] = 5

        # ★3+ guarantee on multi-pulls
        if spin_count >= 10 and not any(r["rarity"] >= 3 for r in rewards):
            rewards[-1] = _pick(groups, 3)
            rewards[-1]["rarity"] = 3

        # Debug override: server/gacha_force.json {"rewards": [[type,id,rarity],...]}
        force_path = Path(STATE_PATH).with_name("gacha_force.json")
        if force_path.exists():
            try:
                spec = json.loads(force_path.read_text(encoding="utf-8"))
                forced = spec.get("rewards") or []
                if forced:
                    rewards = []
                    for f in forced:
                        # [type, id, rarity] or [type, id, amount, rarity]
                        t, i = int(f[0]), int(f[1])
                        a, r = (1, int(f[2])) if len(f) == 3 else (int(f[2]), int(f[3]))
                        rewards.append({"referenceType": t, "referenceId": i,
                                        "referenceAmount": a, "rarity": r})
                    spin_count = len(rewards)
            except Exception:
                traceback.print_exc()
            finally:
                try:
                    force_path.unlink()
                except OSError:
                    pass

        # stamp card
        stamp_result = None
        card = product.get("stampCard")
        if isinstance(card, dict):
            user_stamp, stamp_reward = _stamp_for_card(
                card, ss.get("stamps", {}).get(str(gid), {}))
            ss.setdefault("stamps", {})[str(gid)] = user_stamp
            if isinstance(stamp_reward, dict):
                guarantee = stamp_reward.get("gachaGuarantee")
                if isinstance(guarantee, dict):
                    need = _to_int(guarantee.get("rarityEqual")) or 4
                    if not any(r["rarity"] >= need for r in rewards):
                        rewards[-1] = _pick(groups, need)
                        rewards[-1]["rarity"] = max(need, 4)
                res = stamp_reward.get("resource")
                if isinstance(res, dict):
                    inv.grant(res.get("referenceType"), res.get("referenceId"),
                              res.get("referenceAmount") or 1,
                              stamp_reward.get("rarity") or 3)
            stamp_result = {
                "stampReward": stamp_reward,
                "userGachaStamp": user_stamp,
            }

        # apply pulled rewards (after all guarantee checks)
        results = []
        for r in rewards:
            out = inv.grant(r["referenceType"], r["referenceId"],
                            r["referenceAmount"], r["rarity"])
            if out is not None:
                results.append(out)

        if ticket_delta:
            pdata.setdefault("gachaTickets", [])
            for t in pdata["gachaTickets"]:
                if t.get("userGachaTicketId") in ticket_delta:
                    t["amount"] = ticket_delta[t["userGachaTicketId"]]

        # persist wallet + acquisitions (same state dict we loaded above)
        inv.persist(ss)
        # Count this purchase against the product's limit ("あとN回").
        # _remaining() still sees the old history here, so this spin is
        # subtracted exactly once.
        rest = _remaining(product, ss)
        if rest is not None:
            rest = max(0, rest - 1)
            ss.setdefault("limits", {})[_limit_key(product)] = rest
            product["limitRestValue"] = rest
        ss.setdefault("history", []).append({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "productId": product_id,
            "gachaId": gid,
            "spinCount": spin_count,
            "costType": cost_type,
            "costAmount": cost,
            "rewards": [
                {"referenceType": r.get("referenceType"),
                 "referenceId": r.get("referenceId"),
                 "referenceAmount": r.get("referenceAmount"),
                 "rarity": r.get("rarity")}
                for r in rewards
            ],
        })
        del ss["history"][:-100]
        # Charge first, then hand out the items; if saving the items fails,
        # refund so a failed write never leaves free items or lost jewels.
        charged_from = sd.jewel_overrides(slot_id)
        sd.set_jewels(slot_id, free=free, paid=paid)
        try:
            save_state(st)
        except Exception:
            sd.restore_jewels(slot_id, charged_from)
            raise

        product_out = dict(product)
        if isinstance(card, dict) and stamp_result:
            card_out = dict(card)
            card_out["userStamp"] = stamp_result["userGachaStamp"]
            product_out["stampCard"] = card_out

        delta = inv.delta()
        delta["jewel"] = {"paid": paid, "free": free}
        if ticket_delta:
            delta["gachaTickets"] = [t for t in pdata.get("gachaTickets") or []
                                     if t.get("userGachaTicketId") in ticket_delta]
        # Same rule as the real server: the result screen only advertises
        # other *limited* products that still have spins left.  Stamp cards
        # are stripped here too because a stampCard without userStamp makes
        # the client's stamp UI hang (same bug as the confirm dialog).
        logo_products = []
        for p in gacha.get("products") or []:
            if _to_int(p.get("id")) == product_id:
                continue
            if p.get("limitType") is None:
                continue
            out = {k: v for k, v in p.items() if k != "stampCard"}
            rest = _apply_limit(out, ss)
            if rest is not None and rest <= 0:
                continue
            logo_products.append(out)
        return {
            "gachaProduct": product_out,
            "nextOneTimeToken": _new_token(),
            "gachaRewards": results,
            "stampResult": stamp_result,
            "gachaLogoInfo": {
                "gachaId": gid,
                "startAt": product.get("startAt"),
                "endAt": product.get("endAt"),
                "products": logo_products,
            },
            "commonData": {
                "userPersistentData": delta,
                "homeResume": True,
            },
        }


class SpinRefused(Exception):
    """A spin the client should not have sent (unknown product, balance short).

    Nothing is charged or saved; the server answers with an HTTP error.
    """


def _ticket_balance(pdata, ticket_id):
    return sum(_to_int(t.get("amount")) for t in pdata.get("gachaTickets") or []
               if not ticket_id or _to_int(t.get("gachaTicketId")) == ticket_id)


def _consume_ticket(pdata, ticket_id, amount):
    """Deduct gacha tickets; returns {userGachaTicketId: newAmount}."""
    changed = {}
    left = amount
    for t in pdata.get("gachaTickets") or []:
        if left <= 0:
            break
        if ticket_id and _to_int(t.get("gachaTicketId")) != ticket_id:
            continue
        have = _to_int(t.get("amount"))
        if have <= 0:
            continue
        use = min(have, left)
        t["amount"] = have - use
        left -= use
        changed[t.get("userGachaTicketId")] = t["amount"]
    return changed


class _Inventory:
    """Working copy of the user's inventory for one spin."""

    def __init__(self, pdata, slot_state_dict):
        self.pdata = pdata
        self.skin_by_id = _index(skins())
        self.acc_by_id = _index(accessories())
        self.badge_by_id = _index(badges())
        self.skill_by_id = _index(extra_skills())
        self.chara_by_id = _index(charas())
        self.owned_skins = self._list("charaSkins", "charaSkinId")
        self.owned_acc = self._list("charaAccessories", "charaAccessoryId")
        self.owned_badges = self._list("badges", "badgeId")
        self.owned_skills = self._list("extraSkills", "extraSkillId")
        self.owned_charas = self._list("charas", "charaId")
        self.style_cards = {str(c.get("charaStyleCardId")) for c in
                            (pdata.get("charaStyleCards") or []) if isinstance(c, dict)}
        self.changed = {"resources": {}, "charas": {}, "charaSkins": {},
                        "charaAccessories": {}, "badges": {},
                        "extraSkills": {}, "charaStyleCards": {}}
        self._slot = slot_state_dict

    def _list(self, field, key):
        return {str(x.get(key)): x for x in (self.pdata.get(field) or [])
                if isinstance(x, dict)}

    def grant(self, ref_type, ref_id, amount, rarity):
        ref_type = _to_int(ref_type)
        amount = max(1, _to_int(amount))
        if ref_type == RT_ITEM:
            self._add_resource(ref_type, ref_id, amount)
            return {"rarity": rarity,
                    "resource": {"referenceType": ref_type,
                                 "referenceId": _to_int(ref_id),
                                 "referenceAmount": amount}}
        if ref_type == RT_JEWEL:
            self._add_resource(ref_type, ref_id, amount)
            return {"rarity": rarity,
                    "resource": {"referenceType": ref_type,
                                 "referenceId": _to_int(ref_id),
                                 "referenceAmount": amount}}
        if ref_type == RT_CHARA_SKIN:
            return self._grant_skin(_to_int(ref_id), rarity)
        if ref_type == RT_CHARA_ACCESSORY:
            return self._grant_accessory(_to_int(ref_id), rarity)
        if ref_type == RT_BADGE:
            return self._grant_badge(_to_int(ref_id), rarity)
        if ref_type == RT_EXTRA_SKILL:
            return self._grant_skill(_to_int(ref_id), rarity)
        # unknown type: still return a resource-shaped result
        self._add_resource(ref_type, ref_id, amount)
        return {"rarity": rarity,
                "resource": {"referenceType": ref_type,
                             "referenceId": _to_int(ref_id),
                             "referenceAmount": amount}}

    def _add_resource(self, ref_type, ref_id, amount):
        key = f"{ref_type}:{_to_int(ref_id)}"
        res = self.pdata.setdefault("resources", [])
        cur = next((r for r in res if isinstance(r, dict)
                    and _to_int(r.get("referenceType")) == ref_type
                    and _to_int(r.get("referenceId")) == _to_int(ref_id)), None)
        if cur is None:
            cur = {"referenceType": ref_type, "referenceId": _to_int(ref_id),
                   "referenceAmount": amount}
            res.append(cur)
        else:
            cur["referenceAmount"] = _to_int(cur.get("referenceAmount")) + amount
        self.changed["resources"][key] = dict(cur)

    def _grant_skin(self, skin_id, rarity):
        master = self.skin_by_id.get(str(skin_id)) or {}
        cur = self.owned_skins.get(str(skin_id))
        style_id = None
        is_new = cur is None
        chara_id = _to_int(master.get("charaId"))
        skin_no = _to_int(master.get("skinNo"))
        if chara_id and skin_no:
            style_id = chara_id * 1000 + skin_no
        if cur is None:
            colors = master.get("colors") or []
            color_id = _to_int((colors[0] if colors else {}).get("id"))
            cur = {"charaSkinId": skin_id,
                   "equipSkinColorId": color_id,
                   "unlockedColors": [{"charaSkinColorId": color_id, "level": 0}],
                   "stockCount": 0}
            self.pdata.setdefault("charaSkins", []).append(cur)
            self.owned_skins[str(skin_id)] = cur
            if style_id is not None and str(style_id) not in self.style_cards:
                card = {"userCharaStyleCardId": str(uuid.uuid4()),
                        "charaStyleCardId": style_id, "level": 1}
                self.pdata.setdefault("charaStyleCards", []).append(card)
                self.style_cards.add(str(style_id))
                self.changed["charaStyleCards"][card["userCharaStyleCardId"]] = card
        else:
            cur["stockCount"] = _to_int(cur.get("stockCount")) + 1
        self.changed["charaSkins"][str(skin_id)] = dict(cur)
        # Pulling a costume for a hero the player does not own yet also
        # unlocks that hero (server: addCharaSkinResult.isUnlockChara).
        unlocked = False
        if chara_id:
            entry = self.owned_charas.get(str(chara_id)) or {}
            if not _to_int((entry.get("userCharaGrade") or {}).get("gradeId")):
                new_entry = _make_chara_entry(chara_id, skin_id)
                if entry:
                    entry.update(new_entry)
                else:
                    self.pdata.setdefault("charas", []).append(new_entry)
                self.owned_charas[str(chara_id)] = new_entry
                self.changed["charas"][str(chara_id)] = new_entry
                unlocked = True
        out = {"charaSkinId": skin_id, "isNew": is_new,
               "storehouseCount": 0, "isUnlockChara": unlocked}
        if style_id is not None:
            out["unlockCharaStyleCardId"] = style_id
        return {"rarity": rarity,
                "resource": {"referenceType": RT_CHARA_SKIN,
                             "referenceId": skin_id, "referenceAmount": 1},
                "addCharaSkinResult": out}

    def _grant_accessory(self, acc_id, rarity):
        master = self.acc_by_id.get(str(acc_id)) or {}
        cur = self.owned_acc.get(str(acc_id))
        is_new = cur is None
        if cur is None:
            colors = master.get("colors") or []
            color_id = _to_int((colors[0] if colors else {}).get("id"))
            cur = {"charaAccessoryId": acc_id,
                   "unlockedColorIds": [color_id], "stockCount": 0}
            self.pdata.setdefault("charaAccessories", []).append(cur)
            self.owned_acc[str(acc_id)] = cur
        else:
            cur["stockCount"] = _to_int(cur.get("stockCount")) + 1
        self.changed["charaAccessories"][str(acc_id)] = dict(cur)
        return {"rarity": rarity,
                "resource": {"referenceType": RT_CHARA_ACCESSORY,
                             "referenceId": acc_id, "referenceAmount": 1},
                "addCharaAccessoryResult": {
                    "charaAccessoryId": acc_id, "isNew": is_new,
                    "storehouseCount": _to_int(cur.get("stockCount"))}}

    def _grant_badge(self, badge_id, rarity):
        cur = self.owned_badges.get(str(badge_id))
        is_new = cur is None
        if cur is None:
            cur = {"userBadgeId": str(uuid.uuid4()), "badgeId": badge_id,
                   "level": 1, "exp": 0, "stockCount": 0}
            self.pdata.setdefault("badges", []).append(cur)
            self.owned_badges[str(badge_id)] = cur
        else:
            cur["stockCount"] = _to_int(cur.get("stockCount")) + 1
        self.changed["badges"][str(badge_id)] = dict(cur)
        return {"rarity": rarity,
                "resource": {"referenceType": RT_BADGE,
                             "referenceId": badge_id, "referenceAmount": 1},
                "addBadgeResult": {"badgeId": badge_id, "isNew": is_new,
                                   "storehouseCount": _to_int(cur.get("stockCount"))}}

    def _grant_skill(self, skill_id, rarity):
        cur = self.owned_skills.get(str(skill_id))
        is_new = cur is None
        if cur is None:
            cur = {"extraSkillId": skill_id, "level": 1, "exp": 0, "stockCount": 0}
            self.pdata.setdefault("extraSkills", []).append(cur)
            self.owned_skills[str(skill_id)] = cur
        else:
            cur["stockCount"] = _to_int(cur.get("stockCount")) + 1
        self.changed["extraSkills"][str(skill_id)] = dict(cur)
        return {"rarity": rarity,
                "resource": {"referenceType": RT_EXTRA_SKILL,
                             "referenceId": skill_id, "referenceAmount": 1},
                "addExtraSkillResult": {
                    "extraSkillId": skill_id, "isNew": is_new,
                    "storehouseCount": _to_int(cur.get("stockCount"))}}

    def persist(self, slot_state_dict):
        for field, entries in self.changed.items():
            bucket = slot_state_dict.setdefault(field, {})
            for k, v in entries.items():
                bucket[k] = v

    def delta(self):
        return {k: list(v.values()) for k, v in self.changed.items() if v}
