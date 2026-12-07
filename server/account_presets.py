"""Account presets for dedicated offline save slots.

`collection` and `max-level` fill ownership on top of the archived account.
`fresh` instead rebuilds the archive as a new player who skipped the tutorial.
"""

from uuid import NAMESPACE_URL, uuid5

COLLECTION = "collection"
MAX_LEVEL = "max-level"
FRESH = "fresh"
LABELS = {COLLECTION: "圖鑑全開", MAX_LEVEL: "滿等測試帳號", FRESH: "新帳號"}
PLAYER_NAMES = {COLLECTION: "Collection-Test", MAX_LEVEL: "Max-Test", FRESH: "New-Player"}
# Presets that add ownership (and unlock every episode) via apply().
FILL = (COLLECTION, MAX_LEVEL)


def _index(rows, key):
    return {row[key]: row for row in rows if isinstance(row, dict) and key in row}


def _identity(slot_id, collection, master_id):
    return str(uuid5(NAMESPACE_URL, f"festibattle/{slot_id}/{collection}/{master_id}"))


def _highest(rows):
    return max(rows, key=lambda row: row["level"])


def apply(pdata, slot):
    """Fill missing ownership and apply caps to the merged local profile."""
    import gacha_lib as gl

    preset = slot["preset"]
    max_level = preset == MAX_LEVEL
    slot_id = slot["id"]
    heroes = {row["id"]: row for row in gl.charas() if row.get("levelParameters")}
    skins = {row["id"]: row for row in gl.skins() if row["charaId"] in heroes}
    chara_cap = _highest(gl._master(107))
    inv = gl._Inventory(pdata, {})

    charas = pdata.setdefault("charas", [])
    for hero_id, hero in heroes.items():
        entry = inv.owned_charas.get(str(hero_id))
        if entry is None or not entry.get("userChara"):
            skin = skins[hero["defaultSkinId"]]
            unlocked = gl._make_chara_entry(hero_id, skin["id"])
            unlocked["userChara"].update(
                userCharaId=_identity(slot_id, "hero", hero_id),
                equipStyleCardId=skin["styleCardId"],
            )
            if entry is None:
                charas.append(unlocked)
                entry = unlocked
            else:
                entry.update(unlocked)
        if max_level:
            skill_cap = _highest(hero["skillLevelParameters"])
            entry["userChara"].update(
                level=chara_cap["level"], exp=chara_cap.get("exp", 0),
                skillLevel=skill_cap["level"], skillExp=skill_cap.get("exp", 0),
            )

    owned_skins = pdata.setdefault("charaSkins", [])
    for skin_id, skin in skins.items():
        entry = inv.owned_skins.get(str(skin_id))
        if entry is None:
            entry = {"charaSkinId": skin_id, "equipSkinColorId": skin["colors"][0]["id"],
                     "unlockedColors": [], "stockCount": 0}
            owned_skins.append(entry)
        colors = entry.setdefault("unlockedColors", [])
        owned_colors = _index(colors, "charaSkinColorId")
        for color in skin["colors"]:
            if color["id"] not in owned_colors:
                colors.append({"charaSkinColorId": color["id"], "level": 0})

    for acc in gl.selectable_accessories():
        key = str(acc["id"])
        if key not in inv.owned_acc:
            inv.grant(gl.RT_CHARA_ACCESSORY, acc["id"], 1, acc.get("rarity", 1))
        colors = inv.owned_acc[key].setdefault("unlockedColorIds", [])
        colors.extend(color["id"] for color in acc["colors"] if color["id"] not in colors)

    cards = pdata.setdefault("charaStyleCards", [])
    owned_cards = _index(cards, "charaStyleCardId")
    card_masters = _index(gl._master(103), "id")
    for card_id in card_masters:
        if card_id not in owned_cards:
            cards.append({"userCharaStyleCardId": _identity(slot_id, "style", card_id),
                          "charaStyleCardId": card_id, "level": 1})
    if max_level:
        for entry in cards:
            master = card_masters.get(entry.get("charaStyleCardId"))
            if master:
                entry["level"] = _highest(master["levelParameters"])["level"]

    for masters, owned, ref_type, settings_table in (
        (gl.badges(), inv.owned_badges, gl.RT_BADGE, 207),
        (gl.extra_skills(), inv.owned_skills, gl.RT_EXTRA_SKILL, 214),
    ):
        level_settings = _index(gl._master(settings_table), "groupId") if max_level else {}
        for master in masters:
            master_id = master["id"]
            key = str(master_id)
            if key not in owned:
                inv.grant(ref_type, master_id, 1, master.get("rarity", 1))
                if ref_type == gl.RT_BADGE:
                    owned[key]["userBadgeId"] = _identity(slot_id, "badge", master_id)
            if max_level:
                levels = level_settings[master["levelSettingGroupId"]]["settings"]
                cap = _highest(levels)
                owned[key].update(level=cap["level"], exp=cap.get("exp", 0))

    for field, key, table in (
        ("charaEmotes", "charaEmoteId", 105),
        ("emblems", "emblemId", 208),
    ):
        entries = pdata.setdefault(field, [])
        known = _index(entries, key)
        entries.extend({key: row["id"]} for row in gl._master(table) if row["id"] not in known)

    if max_level:
        # Use the local player progression table as the offline account cap.
        # The archived UserLevel uses different EXP thresholds.
        cap = _highest(gl._master(402))
        exp = cap.get("requirePoint", 0)
        pdata["user"]["level"].update(
            level=cap["level"], exp=exp, currentLevelExp=exp, nextLevelExp=None,
        )


# ---------------------------------------------------------------------------
# Fresh account
#
# No capture of a newly registered account exists (the archive logged in
# through a data transfer), so the starting inventory is inferred from it:
# every launch hero (category 1, displayStartAt at service start) sits at
# Lv1 owning only its "ユニフォームウェア" costume and that costume's style
# card, while later heroes are listed without a userChara.  The tutorial is
# marked finished because the local server does not implement its APIs.
LAUNCH_AT = "2024-01-01T00:00:00.000+09:00"
UNIFORM_SKIN_TYPE = 2
STARTER_EMBLEM = 10000101  # ハロー！フェスティバトル
STARTER_PLAYER_CHARA = 1   # 赤髪のヒーロー


def starter_heroes():
    import gacha_lib as gl

    return [row for row in gl.charas()
            if row.get("category") == 1 and row.get("displayStartAt") == LAUNCH_AT]


def _uniform(skins, chara_id):
    return next(skin for skin in skins
                if skin["charaId"] == chara_id and skin.get("type") == UNIFORM_SKIN_TYPE)


def _fresh_chara(template, slot_id, chara_id, skin):
    uc = template.get("userChara") or {}
    return {
        "charaId": chara_id,
        "userChara": {
            "userCharaId": _identity(slot_id, "hero", chara_id),
            "charaId": chara_id,
            "level": 1, "exp": 0, "skillLevel": 1, "skillExp": 0,
            "equipSkinId": skin["id"],
            "equipSkinColorId": skin["colors"][0]["id"],
            "equipStyleCardId": skin["styleCardId"],
            "subStyleCardSlots": [{"slotNo": n} for n in range(1, 6)],
            "badgeSlots": [{"slotNo": n} for n in range(1, 5)],
            "extraSkillSlots": [{"slotNo": n} for n in range(1, 3)],
            "equipAccessoryInfo": [],
            "emotes": dict(uc.get("emotes") or
                           {"emoteId1": 1, "emoteId2": 2, "emoteId3": 3, "emoteId4": 4}),
            "bondPoint": 0,
        },
        # Same unranked grade the archive and gacha unlocks use; rank_lib
        # recomputes it, and its presence keeps _ensure_chara_unlocks from
        # replacing the starter entry.
        "userCharaGrade": {"playerCharaType": 1, "charaId": chara_id,
                           "gradeId": 6, "subGradeId": 63, "point": 0},
    }


def reset_fresh(pdata, slot):
    """Rebuild the archived userPersistentData as a brand-new player.

    Runs before slot overrides and gacha inventory are merged, so anything
    the player later edits or pulls is layered on top as usual.
    """
    import gacha_lib as gl

    slot_id = slot["id"]
    skins = gl.skins()
    archived = {row.get("charaId"): row for row in pdata.get("charas") or []
                if isinstance(row, dict)}
    starters = {row["id"]: _uniform(skins, row["id"]) for row in starter_heroes()}

    charas = []
    for hero in sorted((row for row in gl.charas() if row.get("category") == 1),
                       key=lambda row: (row.get("orderNo") or 0, row["id"])):
        chara_id = hero["id"]
        if chara_id in starters:
            charas.append(_fresh_chara(archived.get(chara_id, {}), slot_id,
                                       chara_id, starters[chara_id]))
        else:
            charas.append({"charaId": chara_id})
    pdata["charas"] = charas
    pdata["charaSkins"] = [
        {"charaSkinId": skin["id"], "equipSkinColorId": skin["colors"][0]["id"],
         "unlockedColors": [{"charaSkinColorId": skin["colors"][0]["id"], "level": 0}],
         "stockCount": 0}
        for skin in starters.values()]
    pdata["charaStyleCards"] = [
        {"userCharaStyleCardId": _identity(slot_id, "style", skin["styleCardId"]),
         "charaStyleCardId": skin["styleCardId"], "level": 1}
        for skin in starters.values()]
    for field in ("resources", "charaSkinTokens", "charaAccessories", "badges",
                  "extraSkills", "charaEmotes", "gachaTickets",
                  "battleRewardBoosterOptions"):
        pdata[field] = []
    pdata["emblems"] = [{"emblemId": STARTER_EMBLEM}]
    pdata["jewel"] = {"paid": 0, "free": 0}
    pdata["mannersPoint"] = {"point": 100, "penalties": []}

    user = pdata.setdefault("user", {})
    for key in ("iconPath", "imagePath"):
        user.pop(key, None)
    first_grade = sorted(gl._master(402), key=lambda row: row["level"])
    next_exp = first_grade[1].get("requirePoint") if len(first_grade) > 1 else None
    user.update(
        level={"level": 1, "exp": 0, "currentLevelExp": 0, "nextLevelExp": next_exp},
        expItemGauge=dict(user.get("expItemGauge") or {}, currentGauge=0),
        playerCharaId=_identity(slot_id, "hero", STARTER_PLAYER_CHARA),
        emblemId=STARTER_EMBLEM,
        subEmblemIds=[],
        tutorialStep=13,
    )
    return pdata
