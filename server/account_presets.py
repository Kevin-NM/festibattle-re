"""Collection and level presets for dedicated offline save slots."""

from uuid import NAMESPACE_URL, uuid5

COLLECTION = "collection"
MAX_LEVEL = "max-level"
LABELS = {COLLECTION: "圖鑑全開", MAX_LEVEL: "滿等測試帳號"}
PLAYER_NAMES = {COLLECTION: "Collection-Test", MAX_LEVEL: "Max-Test"}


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
