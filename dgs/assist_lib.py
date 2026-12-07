"""Assist inventory and decks for local save slots."""
from collections import Counter
from functools import lru_cache
from pathlib import Path

import msgpack

import account_presets
import gacha_lib
import rank_lib


TOP = "/api/assist-unit/top"
EDIT = "/api/assist-unit/edit-deck"
RENAME = "/api/assist-unit/change-deck-name"
EQUIP = "/api/assist-unit/equip-deck"
WRITE_ROUTES = (EDIT, RENAME, EQUIP)
DECK_SLOTS = {1: 2, 2: 1, 3: 2}


@lru_cache(maxsize=1)
def _catalog():
    types = {row["id"]: row["slotType"] for row in gacha_lib._master(203)
             if row.get("slotType") in DECK_SLOTS}
    rewards = {row["reward"]["referenceId"]: row for row in gacha_lib._master(402)
               if row.get("reward", {}).get("referenceType") == 3
               and row["reward"]["referenceId"] in types}
    return types, rewards


@lru_cache(maxsize=1)
def _archive():
    path = Path(gacha_lib.RAW_DIR, "0074_api_assist-unit_top.res.bin")
    return msgpack.unpackb(path.read_bytes(), raw=False, strict_map_key=False)


def inventory(slot, pdata):
    types, rewards = _catalog()
    original = slot["id"] == rank_lib.ORIGINAL_SLOT
    archived_ids = {row["assistUnitId"]: row["userAssistUnitId"]
                    for row in _archive()["userAssistUnits"]} if original else {}
    heroes, overall, level = rank_lib.snapshot(slot, pdata)
    unit_ids = set(types) - rewards.keys() | archived_ids.keys()
    for unit_id, reward in rewards.items():
        if level < reward["level"] or overall["point"] < reward.get("requirePoint", 0):
            continue
        minimum_grade = reward.get("unlockRewardPlayerCharaGradeId")
        minimum_heroes = reward.get("unlockRewardReachedGradeCharaCount", 0)
        if minimum_grade and sum(best["gradeId"] <= minimum_grade for _, best in heroes.values()) < minimum_heroes:
            continue
        unit_ids.add(unit_id)
    return {unit_id: archived_ids.get(unit_id) or account_presets._identity(slot["id"], "assist", unit_id)
            for unit_id in sorted(unit_ids)}


def _valid_deck(unit_ids, owned):
    types, _ = _catalog()
    return (len(unit_ids) == sum(DECK_SLOTS.values()) == len(set(unit_ids))
            and all(unit_id in owned for unit_id in unit_ids)
            and Counter(types[unit_id] for unit_id in unit_ids) == DECK_SLOTS)


def top(slot, pdata):
    archive = _archive()
    owned = inventory(slot, pdata)
    saved = slot.get("assist", {})
    master_ids = {row["userAssistUnitId"]: row["assistUnitId"] for row in archive["userAssistUnits"]}
    decks = []
    for template in archive["userDecks"]:
        number = template["deckNo"]
        edited = saved.get("decks", {}).get(str(number), {})
        unit_ids = edited.get("unitIds", [])
        if not _valid_deck(unit_ids, owned):
            unit_ids = [master_ids[uid] for uid in template["userAssistUnitIds"]]
        decks.append({"deckNo": number, "name": edited.get("name", template["name"]),
                      "userAssistUnitIds": [owned[unit_id] for unit_id in unit_ids]})
    return {"equipDeckNo": saved.get("equipDeckNo", archive["equipDeckNo"]),
            "userAssistUnits": [{"assistUnitId": unit_id, "userAssistUnitId": uid}
                                for unit_id, uid in owned.items()],
            "unlockableAssistUnits": [], "userDecks": decks}


def equipped_unit_ids(slot, pdata):
    data = top(slot, pdata)
    master_ids = {row["userAssistUnitId"]: row["assistUnitId"] for row in data["userAssistUnits"]}
    deck = next(row for row in data["userDecks"] if row["deckNo"] == data["equipDeckNo"])
    return [master_ids[uid] for uid in deck["userAssistUnitIds"]]


def mark_rank_rewards(data, slot, pdata):
    _, rewards = _catalog()
    owned = inventory(slot, pdata)
    statuses = {row["id"]: 3 if unit_id in owned else 1 for unit_id, row in rewards.items()}
    for reward in data.get("gradeRewardInfos", []):
        if reward["gradeId"] in statuses:
            reward["status"] = statuses[reward["gradeId"]]


def edit(path, request, slot, pdata):
    data = top(slot, pdata)
    deck_no = request.get("deckNo")
    deck = next((row for row in data["userDecks"] if row["deckNo"] == deck_no), None)
    if type(deck_no) is not int or deck is None:
        raise ValueError("invalid Assist deck")
    if path == EDIT:
        ids = request.get("userAssistUnitIds")
        master_ids = {row["userAssistUnitId"]: row["assistUnitId"] for row in data["userAssistUnits"]}
        if not isinstance(ids, list) or not all(isinstance(uid, str) and uid in master_ids for uid in ids):
            raise ValueError("Assist deck contains an unowned unit")
        unit_ids = [master_ids[uid] for uid in ids]
        if not _valid_deck(unit_ids, unit_ids):
            raise ValueError("invalid Assist deck composition")
        update = {"unitIds": unit_ids}
        response = {"userDeck": dict(deck, userAssistUnitIds=ids)}
    elif path == RENAME:
        name = request.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("invalid Assist deck name")
        update = {"name": name}
        response = {"name": name}
    else:
        slot.setdefault("assist", {})["equipDeckNo"] = deck_no
        return {}
    slot.setdefault("assist", {}).setdefault("decks", {}).setdefault(str(deck_no), {}).update(update)
    return response
