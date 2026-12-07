"""Episode catalogue and playback state for the offline unlock presets."""

from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import re

import gacha_lib as gl


CHAPTER_LIST = "/api/episode/chapter-list"
SCENARIO_LIST = "/api/episode/scenario-list"
PLAY = "/api/episode/play-scenario"
FINISH = "/api/episode/finish-scenario"
VIEW = "/api/episode/view-chapter"
ROUTES = {CHAPTER_LIST, SCENARIO_LIST, PLAY, FINISH, VIEW}

MAIN, EVENT, HERO = 1, 2, 3
OPENED, PLAYED = 1, 2
COMPLETE = 3

# The main episode's public chapter numbers differ from its scenario bundles.
# 10004009 is a variant of the eighth episode, not a separate story.
MAIN_SCENARIOS = {10001: range(10003000, 10003013), 10002: range(10004001, 10004009)}
# These event reruns are absent from the archived account's list. Their chapter
# art and scenario bundles are still present in the active client manifest.
ADDITIONAL_EVENTS = (20003, 20007, 20013)


@lru_cache(maxsize=1)
def catalogue(raw_dir, assets_dir, manifest_hash):
    raw = Path(raw_dir)
    assets = Path(assets_dir, "a")
    manifest = (assets / "__manifests" / f"manifest_{manifest_hash}.abbm").read_bytes()
    listed = {int(value) for value in re.findall(rb"scenario/data/([1-3][0-9]{7})\.ab", manifest)}
    bundled = defaultdict(list)
    for path in sorted((assets / "scenario" / "data").glob("*.ab")):
        asset = re.fullmatch(r"([1-3][0-9]{7})_[a-f0-9]{32}", path.stem)
        if asset and int(asset[1]) in listed:
            scenario_id = int(asset[1])
            bundled[scenario_id // 1000].append(scenario_id)

    archive = next(iter(sorted(raw.glob("*_api_episode_chapter-list.res.bin"))), None)
    if archive is None:
        raise FileNotFoundError("episode chapter-list capture is missing")
    chapters = gl._unpack_file(archive)["chapterList"]
    captured = defaultdict(dict)
    for path in sorted(raw.glob("*_api_episode_scenario-list.res.bin")):
        response = gl._unpack_file(path)
        chapter = response.get("chapter")
        if chapter:
            captured[chapter["id"]].update((row["scenarioId"], row) for row in response["scenarioList"])

    for chapter_id in ADDITIONAL_EVENTS:
        if chapter_id in bundled and not any(chapter["id"] == chapter_id for chapter in chapters):
            chapters.append({"id": chapter_id, "episodeType": EVENT, "isMemory": True,
                             "title": f"イベントエピソード {chapter_id % 100:02}"})

    scenarios = {}
    chapter_by_scenario = {}
    text_ids = {row["id"] for row in gl._master(601)}
    for chapter in chapters:
        chapter_id = chapter["id"]
        episode_type = chapter["episodeType"]
        if episode_type == MAIN:
            ids = [scenario_id for scenario_id in MAIN_SCENARIOS[chapter_id]
                   if scenario_id in bundled[scenario_id // 1000]]
        else:
            ids = bundled[chapter_id]
        rows = []
        for scenario_id in sorted(set(ids)):
            number = scenario_id % 1000
            chapter_scenario_id = chapter_id * 1000 + number
            original = captured[chapter_id].get(scenario_id, {})
            row = {"id": original.get("id", chapter_scenario_id), "scenarioId": scenario_id,
                   "scenarioNo": original.get("scenarioNo", number),
                   "title": original.get("title") or (f"第{number}話" if number else "プロローグ")}
            if scenario_id in text_ids:
                row["textDataId"] = scenario_id
            rows.append(row)
            chapter_by_scenario[row["id"]] = chapter_id
        chapter.pop("lockTexts", None)
        chapter.pop("pickupReward", None)
        chapter.pop("isPickupRewardReceived", None)
        chapter["scenarioCount"] = chapter["openScenarioCount"] = len(rows)
        scenarios[chapter_id] = rows
    return {chapter["id"]: chapter for chapter in chapters}, scenarios, chapter_by_scenario


def handle(path, request, slot_id, raw_dir, assets_dir, manifest_hash):
    chapters, scenarios, chapter_by_scenario = catalogue(raw_dir, assets_dir, manifest_hash)
    if path == VIEW:
        return []
    if path in (PLAY, FINISH):
        scenario_id = request["episodeChapterScenarioId"]
        chapter_id = chapter_by_scenario[scenario_id]
    elif path == SCENARIO_LIST:
        chapter_id = request["episodeChapterId"]
    if path == FINISH:
        return []

    with gl._LOCK:
        state = gl.load_state()
        slot_state = gl.slot_state(state, slot_id)
        played = set(slot_state.get("playedEpisodes", ()))
        # The client expects the played status as soon as play-scenario returns.
        if path == PLAY and scenario_id not in played:
            played.add(scenario_id)
            slot_state["playedEpisodes"] = sorted(played)
            gl.save_state(state)

    def chapter_status(chapter):
        rows = scenarios[chapter["id"]]
        complete = bool(rows) and all(row["id"] in played for row in rows)
        return dict(chapter, notificationBadgeType=COMPLETE if complete else 0)

    if path != SCENARIO_LIST:
        result = {"chapterList": [chapter_status(chapter) for chapter in chapters.values()],
                  "notificationList": [{"episodeType": kind, "badgeType": 0}
                                       for kind in (MAIN, EVENT, HERO)]}
        if path == CHAPTER_LIST:
            return dict(result, limitedTermInfoList=[])
    rows = [dict(row, status=PLAYED if row["id"] in played else OPENED)
            for row in scenarios[chapter_id]]
    if path == SCENARIO_LIST:
        return {"chapter": chapter_status(chapters[chapter_id]), "scenarioList": rows}
    index = next(i for i, row in enumerate(rows) if row["id"] == scenario_id)
    return dict(result, scenarioList=rows, nextScenario=next(iter(rows[index + 1:]), None))
