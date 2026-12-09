"""Hero missions (任務 > 英雄), rebuilt for every hero from the save.

The original server defined these missions; the archive only holds the lists
of two heroes (Noah, Corn Pop), which show the pattern used here:

  6CC0SNN01  (CC hero id, S series, NN step)
  series 0, steps 1-5   hero Lv 10..50
  series 1, steps 1-2   play 25 battles, win 20 battles
  series 0, steps 6-13  bond points 10,000..80,000

Progress comes from the save (hero level and bond points).  Battles are not
counted here (a standalone server cannot even run them), so battle missions
stay at 0.  This server grants no mission rewards: finished missions are
reported as already received (status 3), so the game shows no claim button
it could not honour, and no "new" badges.  The rewards shown are the
original ones, found in the master data per hero where the archive shows a
hero-specific item.
"""

import os

import msgpack

HERE = os.path.dirname(os.path.abspath(__file__))
FIXED_DATA_DIR = os.path.join(os.path.dirname(HERE), "data", "assets", "api", "fixed-data", "load")

IN_PROGRESS, RECEIVED = 1, 3
JEWELS = {"referenceType": 2, "referenceAmount": 10}
ACCESSORY, ITEM, UGC_MATERIAL = 13, 4, 6
PICK_UP_STEPS = {8, 13}

_MASTER = None


def _table(data_type, name):
    with open(os.path.join(FIXED_DATA_DIR, f"{data_type}.msgpack"), "rb") as f:
        data = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
    return data["fixedDataList"][name]


def master():
    """{charaId: {"name", "accessory", "rainbow", "deco"}} of playable heroes."""
    global _MASTER
    if _MASTER is None:
        charas = [row for row in _table(101, "charas")
                  if row.get("category") == 1 and 0 < row.get("id", 0) < 100]
        accessories = _table(104, "charaAccessories")
        items = _table(201, "items")
        decos = {row.get("name"): row["id"] for row in _table(205, "ugcMaterials")
                 if row.get("category") == 7}
        heroes = {}
        for chara in charas:
            cid = chara["id"]
            weapon = next((row for row in accessories
                           if row.get("charaId") == cid and row.get("equipType") == 3
                           and row["id"] % 1000 == 2 and (row["id"] // 1000) % 1000 == cid), None)
            rainbow = None
            if weapon:
                rainbow = next((row["id"] for row in items if row.get("category") == 14
                                and f"「{weapon['name']}」" in (row.get("description") or "")), None)
            heroes[cid] = {"name": chara["name"],
                           "accessory": weapon["id"] if weapon else None,
                           "rainbow": rainbow,
                           "deco": decos.get(f"{chara['name']}（アイコンデコ）")}
        _MASTER = heroes
    return _MASTER


def _reward(hero, step):
    if step == 6 and hero["accessory"]:
        return {"referenceType": ACCESSORY, "referenceId": hero["accessory"], "referenceAmount": 1}
    if step == 8 and hero["rainbow"]:
        return {"referenceType": ITEM, "referenceId": hero["rainbow"], "referenceAmount": 10}
    if step == 13 and hero["deco"]:
        return {"referenceType": UGC_MATERIAL, "referenceId": hero["deco"], "referenceAmount": 1}
    return dict(JEWELS)


def _mission(cid, hero, series, step, required, amount, text):
    return {
        "missionStepId": 600000000 + cid * 1000000 + series * 10000 + step * 100 + 1,
        "charaId": cid,
        "amount": min(max(int(amount), 0), required),
        "requiredAmount": required,
        "description": f"[{hero['name']}]{text}",
        "rewardList": [_reward(hero, step)],
        "isNew": False,
        "isPickUp": step in PICK_UP_STEPS,
        "status": RECEIVED if amount >= required else IN_PROGRESS,
    }


def _owned(pdata):
    """{charaId: userChara} of the heroes in a merged save."""
    out = {}
    for row in (pdata or {}).get("charas") or []:
        if isinstance(row, dict) and isinstance(row.get("userChara"), dict):
            out[row.get("charaId")] = row["userChara"]
    return out


def missions(cid, pdata):
    """The mission list of one hero in the save, in the game's order."""
    hero = master().get(cid)
    chara = _owned(pdata).get(cid)
    if hero is None or chara is None:
        return []
    level, bond = chara.get("level") or 0, chara.get("bondPoint") or 0
    lv = [_mission(cid, hero, 0, n, 10 * n, level, f"ヒーローLvを{10 * n}にしよう") for n in range(1, 6)]
    battle = [_mission(cid, hero, 1, 1, 25, 0, "バトルを25回プレイ"),
              _mission(cid, hero, 1, 2, 20, 0, "バトルで20回勝利する")]
    bonds = [_mission(cid, hero, 0, n, (n - 5) * 10000, bond,
                      f"絆ポイントを{(n - 5) * 10000:,}ptにしよう") for n in range(6, 14)]
    return [lv[0], battle[0], lv[1], battle[1], lv[2], lv[3], lv[4], *bonds]


def badges(pdata):
    """No hero mission is ever new or claimable here."""
    return [{"charaId": cid, "type": 0} for cid in _owned(pdata) if cid in master()]


def list_body(cid, pdata):
    return {"userCharaMissions": missions(cid, pdata),
            "charaMissionNotificationBadges": badges(pdata),
            "missionNotificationBadgeInfo": {"missionNotificationBadgeType": 0,
                                             "charaMissionNotificationBadgeType": 0}}


def top_body(pdata):
    return {"charaMissionNotificationBadges": badges(pdata)}
