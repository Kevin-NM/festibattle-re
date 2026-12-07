"""Per-slot hero RP for the local revival."""
from copy import deepcopy
from functools import lru_cache
from pathlib import Path


# UserCharaGrade.Point and UserGrade.Point are signed Int32s. The aggregate
# is checked independently because it is the sum of all owned heroes' bests.
MAX_POINT = 2**31 - 1
LOCAL_MATCH_RP = 50
ORIGINAL_SLOT = "noah"
MAX_LEVEL_PRESET = "max-level"
HOME_PATH = "/api/home/info"
TOP_PATH = "/api/grade/top"
OVERALL_PATH = "/api/grade/user-grade"
ROUTES = (HOME_PATH, TOP_PATH, OVERALL_PATH)
HERO_RANKINGS = {"/api/grade/chara-ranking", "/api/grade/chara-friend-ranking"}
FRIEND_RANKINGS = {"/api/grade/chara-friend-ranking", "/api/grade/user-friend-ranking"}
RANKING_ROUTES = HERO_RANKINGS | FRIEND_RANKINGS | {"/api/grade/user-ranking"}
RANKING_PAGE_SIZE = 50


@lru_cache(maxsize=1)
def _hero_thresholds():
    from gacha_lib import _master

    return sorted(
        (sub.get("requireValue", 0), grade["id"], sub["id"], sub["name"])
        for grade in _master(401)
        for sub in grade["subGradeList"]
        if sub["requireValueType"] == 1
    )


@lru_cache(maxsize=1)
def _legend():
    from gacha_lib import _master

    master = next(row for row in _master(401) if row["id"] == 1)
    sub = next(sub for sub in master["subGradeList"] if sub["requireValueType"] == 2)
    return master["id"], sub["id"], sub["requireValue"], sub["name"]


@lru_cache(maxsize=1)
def _overall_thresholds():
    from gacha_lib import _master

    return sorted((row.get("requirePoint", 0), row["id"], row["level"])
                  for row in _master(402))


@lru_cache(maxsize=1)
def _archived_bests():
    import msgpack
    from gacha_lib import RAW_DIR

    raw = Path(RAW_DIR, "0105_api_grade_top.res.bin").read_bytes()
    data = msgpack.unpackb(raw, raw=False, strict_map_key=False)
    return {row["charaId"]: row for row in data["maxUserCharaGrades"]
            if row["playerCharaType"] == 1}


def legend_minimum():
    return _hero_thresholds()[-1][0]


def full_legend_points(hero_count):
    if not hero_count:
        return 0
    top_point = _overall_thresholds()[-1][0]
    return max(legend_minimum(), (top_point + hero_count - 1) // hero_count)


def _hero_grade(chara_id, point, legend=False):
    if legend:
        grade_id, sub_grade_id, position, _ = _legend()
        return {"playerCharaType": 1, "charaId": chara_id, "gradeId": grade_id,
                "subGradeId": sub_grade_id, "point": point, "rank": position}
    _, grade_id, sub_grade_id, _ = next(
        row for row in reversed(_hero_thresholds()) if point >= row[0])
    return {"playerCharaType": 1, "charaId": chara_id, "gradeId": grade_id,
            "subGradeId": sub_grade_id, "point": point}


def _hero_points(slot, pdata):
    edits = slot.get("rankPoints", {})
    original = slot.get("id") == ORIGINAL_SLOT
    archived_bests = _archived_bests() if original else {}
    owned = [(entry, entry["userChara"]["charaId"]) for entry in pdata.get("charas") or []
             if isinstance(entry, dict) and (entry.get("userChara") or {}).get("charaId") is not None]
    max_preset = slot.get("preset") == MAX_LEVEL_PRESET
    preset_point = full_legend_points(len(owned)) if max_preset else 0
    for entry, chara_id in owned:
        edited = edits.get(str(chara_id))
        grade = entry.get("userCharaGrade") or {}
        if edited is not None:
            legend = edited.get("legend", False)
            current = _hero_grade(chara_id, edited["current"], legend)
            best = _hero_grade(chara_id, edited["best"], legend)
        elif max_preset:
            current = best = _hero_grade(chara_id, preset_point, True)
        elif original:
            current = grade or _hero_grade(chara_id, 0)
            archived = archived_bests.get(chara_id)
            best = archived if archived and archived["point"] >= current["point"] else current
        else:
            current = best = _hero_grade(chara_id, 0)
        yield entry, current, best


def apply_hero_grades(slot, pdata):
    """Apply rank after inventory and presets have supplied the owned heroes."""
    if slot:
        for entry, current, _ in _hero_points(slot, pdata):
            entry["userCharaGrade"] = dict(current)


def _current_grades(pdata):
    return {grade["charaId"]: grade for entry in pdata.get("charas") or []
            if isinstance(entry, dict) and (grade := entry.get("userCharaGrade"))}


def apply_local_legend_positions(pdata, other_profiles):
    """Set visible Legend positions using the same tie rule as the world board."""
    legend_id = _legend()[0]
    legends = {cid: grade for cid, grade in _current_grades(pdata).items()
               if grade["gradeId"] == legend_id}
    if not legends:
        return
    for grade in legends.values():
        grade["rank"] = 1
    for profile in other_profiles:
        for cid, other in _current_grades(profile).items():
            if cid in legends and other["point"] > legends[cid]["point"]:
                legends[cid]["rank"] += 1


def snapshot(slot, pdata):
    heroes = {current["charaId"]: (dict(current), dict(best))
              for _, current, best in _hero_points(slot, pdata)}
    point = sum(best["point"] for _, best in heroes.values())
    _, grade_id, level = next(
        row for row in reversed(_overall_thresholds()) if point >= row[0])
    return heroes, {"gradeId": grade_id, "point": point}, level


def credit_local_match(slot, pdata, chara_id, match_id):
    """Advance the played hero's best RP once for a completed local match."""
    receipts = slot.get("rankedMatchIds", [])
    if match_id in receipts:
        return None
    heroes, overall, _ = snapshot(slot, pdata)
    if chara_id not in heroes:
        return None
    best = heroes[chara_id][1]
    gain = min(LOCAL_MATCH_RP, MAX_POINT - overall["point"])
    if gain <= 0:
        return None
    point = best["point"] + gain
    legend = best["gradeId"] == _legend()[0]
    new = _hero_grade(chara_id, point, legend)
    slot.setdefault("rankPoints", {})[str(chara_id)] = {
        "current": point, "best": point, "legend": legend,
    }
    slot.setdefault("rankedMatchIds", []).append(match_id)
    promotions = [{"gradeId": grade, "subGradeId": subgrade, "rewards": []}
                  for threshold, grade, subgrade, _ in _hero_thresholds()
                  if not legend and best["point"] < threshold <= point]
    return {
        "oldUserCharaGrade": best, "newUserCharaGrade": new,
        "gradeChangeProgressList": promotions,
        "oldSubGradeRewardStatusList": [], "newSubGradeRewardStatusList": [],
        "pastMaxGradePoint": best["point"], "matchResultPoint": gain,
    }


def local_ranking(path, request, accounts, active, friends):
    """Build the client's world or friend leaderboard from local save snapshots."""
    is_hero = path in HERO_RANKINGS
    page = int(request.get("page", 1))
    chara_id = int(request["charaId"]) if is_hero else None
    chara_type = int(request.get("playerCharaType", 1)) if is_hero else None
    if page < 1 or (is_hero and (chara_id < 1 or chara_type != 1)):
        raise ValueError("invalid ranking query")

    my_grade = _hero_grade(chara_id, 0) if is_hero else {"gradeId": 1, "point": 0}
    rows = []
    for peer, slot, pdata in accounts:
        if path in FRIEND_RANKINGS and peer != active and friends.status(peer)["friend"] != 3:
            continue
        if is_hero:
            grade = _current_grades(pdata).get(chara_id)
            if grade is None:
                continue
        else:
            _, grade, _ = snapshot(slot, pdata)
        user = pdata["user"]
        row = {"userId": user["userId"] if peer == active else peer,
               "userName": user["name"], "gradeId": grade["gradeId"], "point": grade["point"]}
        if is_hero:
            row["subGradeId"] = grade["subGradeId"]
        for field in ("iconPath", "emblemId"):
            if field in user:
                row[field] = user[field]
        rows.append((peer, row))
        if peer == active:
            my_grade = {key: value for key, value in grade.items() if key != "rank"}

    rows.sort(key=lambda entry: (-entry[1]["point"], entry[0]))
    previous_point = None
    for position, (peer, row) in enumerate(rows, start=1):
        if row["point"] != previous_point:
            rank = position
            previous_point = row["point"]
        row["rank"] = rank
        if peer == active:
            my_grade["rank"] = rank

    start = (page - 1) * RANKING_PAGE_SIZE
    return {
        "myRanking": my_grade,
        "rankingUsers": [row for _, row in rows[start:start + RANKING_PAGE_SIZE]],
        "pagination": {"total": len(rows), "perPage": RANKING_PAGE_SIZE, "currentPage": page,
                       "lastPage": max(1, (len(rows) + RANKING_PAGE_SIZE - 1) // RANKING_PAGE_SIZE)},
    }


def dashboard_view(slot, pdata):
    from gacha_lib import charas

    heroes, overall, level = snapshot(slot, pdata)
    names = {row["id"]: row["name"] for row in charas()}
    grades = {row[2]: row[3] for row in _hero_thresholds()}
    legend_id, legend_sub_id, _, legend_name = _legend()
    grades[legend_sub_id] = legend_name
    return {
        "overall": {"level": level, "point": overall["point"]},
        "legendMinimum": legend_minimum(),
        "fullLegendPoint": full_legend_points(len(heroes)),
        "heroes": [
            {"id": cid, "name": names.get(cid, str(cid)), "current": current["point"],
             "best": best["point"], "rank": grades.get(current["subGradeId"], ""),
             "legend": current["gradeId"] == legend_id}
            for cid, (current, best) in sorted(heroes.items())
        ],
    }


def patch_response(path, data, slot, pdata):
    grade_info = data["gradeInfo"] if path == HOME_PATH else data
    heroes, overall, _ = snapshot(slot, pdata)
    if path != OVERALL_PATH:
        for cid, grade in _current_grades(pdata).items():
            if cid in heroes and grade["gradeId"] == _legend()[0] and "rank" in grade:
                heroes[cid][0]["rank"] = grade["rank"]
    original = slot.get("id") == ORIGINAL_SLOT
    archived = grade_info.get("userGrade", {})
    if original and not slot.get("rankPoints") and archived.get("point") == overall["point"]:
        overall = dict(archived)
    grade_info["userGrade"] = overall
    if path == HOME_PATH:
        selected = (pdata.get("user") or {}).get("playerCharaId")
        selected_id = next((entry["userChara"]["charaId"] for entry in pdata.get("charas") or []
                            if isinstance(entry, dict) and selected
                            and (entry.get("userChara") or {}).get("userCharaId") == selected), None)
        current = heroes[selected_id][0] if selected_id in heroes else None
        if current is None and heroes:
            current = next(iter(heroes.values()))[0]
        if current is None:
            grade_info.pop("playerCharaGrade", None)
        else:
            grade_info["playerCharaGrade"] = current
    elif path == TOP_PATH:
        data["currentUserCharaGrades"] = [current for current, _ in heroes.values()]
        data["maxUserCharaGrades"] = [best for _, best in heroes.values()]
        _patch_hero_rewards(data, heroes, original)
    elif path == OVERALL_PATH:
        data["maxUserCharaGradePoints"] = [
            {"charaId": cid, "point": best["point"]} for cid, (_, best) in heroes.items()
        ]
        if not original:
            for reward in data.get("gradeRewardInfos", []):
                reward["status"] = 1


def _patch_hero_rewards(data, heroes, original):
    by_hero = {}
    for row in data.get("charaGradeRewardStatuses") or []:
        by_hero.setdefault(row["charaId"], []).append(row)
    template = next(iter(by_hero.values()), [])
    rows = []
    for cid in heroes:
        existing = by_hero.get(cid)
        for row in deepcopy(existing or template):
            row["charaId"] = cid
            if not existing:
                row.pop("seasonRewards", None)
                row.pop("isReceivedSeasonReward", None)
            elif not original and "isReceivedSeasonReward" in row:
                row["isReceivedSeasonReward"] = False
            for sub in row.get("subGrades", []):
                sub["charaId"] = cid
                if not original or not existing:
                    for field in ("isReceivedFirstPromotionReward",
                                  "isReceivedRepeatPromotionReward"):
                        if field in sub:
                            sub[field] = False
            rows.append(row)
    data["charaGradeRewardStatuses"] = rows
