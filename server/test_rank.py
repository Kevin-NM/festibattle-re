"""Regression coverage for per-slot hero RP across the Dashboard and game."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs

from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import msgpack

import assist_lib
import bootstrap_server as bootstrap
import gacha_lib
import rank_lib
import savedata_lib as sd


class RankTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gacha_lib, "STATE_PATH", str(temp / "gacha.json")))
        self.enterContext(patch.object(bootstrap.profile_lib, "seed_client_artwork"))
        self.enterContext(patch.object(bootstrap.friend_lib.LocalFriends, "record_login"))
        self.enterContext(redirect_stdout(StringIO()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def dashboard(self, slot, **data):
        query = urlencode(dict(data, id=slot))
        with urlopen(self.url + "/web/savedata/api/rank?" + query, timeout=5) as response:
            return json.load(response)

    def game(self, path, body=None):
        request = Request(self.url + path, data=None if body is None else msgpack.packb(body))
        with urlopen(request, timeout=5) as response:
            return msgpack.unpackb(response.read(), raw=False, strict_map_key=False)

    @staticmethod
    def hero(rows, chara_id=4):
        return next(row for row in rows if row.get("charaId", row.get("id")) == chara_id)

    def test_original_is_preserved_and_other_slots_start_with_their_own_rank(self):
        original = self.dashboard("noah")
        self.assertEqual(original["overall"], {"level": 9, "point": 668})
        self.assertEqual(self.hero(original["heroes"])["current"], 600)
        for preset in (None, "collection"):
            slot = sd.create_slot(preset=preset)["id"]
            sd.select_slot(slot)
            view = self.dashboard(slot)
            self.assertEqual(view["overall"], {"level": 1, "point": 0})
            self.assertEqual(self.hero(view["heroes"])["current"], 0)
            page = self.game(rank_lib.TOP_PATH)
            self.assertEqual(len(page["currentUserCharaGrades"]), len(view["heroes"]))
            self.assertEqual(self.hero(page["currentUserCharaGrades"])["subGradeId"], 63)

    def test_assist_inventory_follows_overall_rank_and_hero_requirements(self):
        def owned():
            return {row["assistUnitId"] for row in self.game(assist_lib.TOP)["userAssistUnits"]}

        self.assertEqual(owned(), {3, 4, 7, 8, 11, 23})
        slot = sd.create_slot()["id"]
        sd.select_slot(slot)
        starters = {3, 4, 7, 8, 11}
        self.assertEqual(owned(), starters)
        self.dashboard(slot, charaId=4, current=249, best=249)
        self.assertEqual(owned(), starters)
        self.dashboard(slot, charaId=4, current=250, best=250)
        self.assertEqual(owned(), starters | {23})
        self.dashboard(slot, charaId=4, current=1025, best=1025)
        self.assertEqual(owned(), starters | {23, 10})
        self.dashboard(slot, charaId=4, current=1920, best=1920)
        self.assertNotIn(5, owned())
        other = next(row["id"] for row in self.dashboard(slot)["heroes"] if row["id"] != 4)
        self.dashboard(slot, charaId=other, current=300, best=300)
        self.assertIn(5, owned())
        reward_status = {row["gradeId"]: row["status"]
                         for row in self.game(rank_lib.OVERALL_PATH)["gradeRewardInfos"]}
        self.assertEqual((reward_status[5], reward_status[18], reward_status[82]), (3, 3, 1))
        sd.select_slot(sd.create_slot(preset="max-level")["id"])
        self.assertEqual(len(owned()), 21)
        self.assertFalse(owned() & {9, 4301})

    def test_assist_deck_persists_and_is_used_by_the_played_hero(self):
        slot = sd.create_slot()["id"]
        sd.select_slot(slot)
        self.dashboard(slot, charaId=4, current=250, best=250)
        top = self.game(assist_lib.TOP)
        owned = {row["assistUnitId"]: row["userAssistUnitId"] for row in top["userAssistUnits"]}
        units = [3, 4, 7, 23, 11]
        ids = [owned[unit] for unit in units]
        with self.assertRaises(HTTPError) as error:
            self.game(assist_lib.EDIT, {"deckNo": 2, "userAssistUnitIds": [ids[0]] * 5})
        self.assertEqual(error.exception.code, 400)
        self.game(assist_lib.EDIT, {"deckNo": 2, "userAssistUnitIds": ids})
        self.game(assist_lib.RENAME, {"deckNo": 2, "name": "Test deck"})
        self.game(assist_lib.EQUIP, {"deckNo": 2})
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertEqual(self.game(assist_lib.TOP)["equipDeckNo"], 1)
        sd.select_slot(slot)
        top = self.game(assist_lib.TOP)
        self.assertEqual(top["equipDeckNo"], 2)
        self.assertEqual(top["userDecks"][1], {"deckNo": 2, "name": "Test deck", "userAssistUnitIds": ids})
        pending = {"sessionId": "assist-test", "expiresAt": 1, "matchRuleId": 91011202}
        self.enterContext(patch.object(bootstrap.custom_battle, "pending_room_start", return_value=pending))
        for field in ("_LOCAL_HISTORY_MATCH", "_LOCAL_CUSTOM_RULE_TYPE", "_LAST_DGS_FINISH", "_LOCAL_RANK_UPDATE"):
            self.enterContext(patch.object(bootstrap, field, None))
        start = self.game("/api/custom-match/local-start?charaId=4")
        self.assertEqual(start["players"][0]["playerChara"]["assistUnitIds"], units)

    def test_completed_custom_matches_advance_rank_once_on_the_starting_save(self):
        slot = sd.create_slot()["id"]
        self.dashboard(slot, charaId=4, current=0, best=100)
        pending = {"sessionId": "rank-test", "expiresAt": 0, "matchRuleId": 91011202}
        self.enterContext(patch.object(bootstrap.custom_battle, "pending_room_start", return_value=pending))
        for field in ("_LOCAL_HISTORY_MATCH", "_LOCAL_CUSTOM_RULE_TYPE", "_LAST_DGS_FINISH", "_LOCAL_RANK_UPDATE"):
            self.enterContext(patch.object(bootstrap, field, None))
        self.enterContext(patch.object(bootstrap, "_FINISH_SNAPSHOT_PATH", str(Path(sd.STATE_PATH).with_name("finish.json"))))
        for index, (kind, winner, cause) in enumerate([(1, 0, 5), (2, 1, 5), (3, -1, 5), (1, 0, 12)], 1):
            pending["expiresAt"] = index
            sd.select_slot(slot)
            player = self.game("/api/custom-match/local-start?charaId=4")["players"][0]
            sd.select_slot(sd.DEFAULT_SLOT["id"])
            settlement = {"battleMatchId": f"rank-test-{index}", "result": {
                "matchResult": {"finishCause": cause, "winTeam": winner, "resultType": kind,
                                "runeHuntResult": {"teamInfoA": {"runeCount": 7},
                                                   "teamInfoB": {"runeCount": 2}}},
                "playerResults": [dict(player, totalScore=0, totalScoreRanking=1)],
            }}
            self.game("/internal/dgs/battle-finish", settlement)
            self.game("/internal/dgs/battle-finish", settlement)
            finish = self.game("/api/match/battle-finish", {"battleMatchId": settlement["battleMatchId"]})
            point = 100 + min(index, 3) * rank_lib.LOCAL_MATCH_RP
            if cause == 5:
                update = finish["userCharaGradeUpdateInfo"]
                self.assertEqual(update["newUserCharaGrade"]["point"], point)
                self.assertEqual(update["matchResultPoint"], 50)
            else:
                self.assertNotIn("userCharaGradeUpdateInfo", finish)
            self.assertEqual(self.dashboard(slot)["overall"]["point"], point)
            self.assertEqual(self.dashboard(sd.DEFAULT_SLOT["id"])["overall"]["point"], 668)
        sd.select_slot(slot)
        self.assertIn(23, {row["assistUnitId"] for row in self.game(assist_lib.TOP)["userAssistUnits"]})

    def test_max_level_preset_and_bulk_edit_produce_legend_on_every_hero(self):
        preset = sd.create_slot(preset="max-level")["id"]
        sd.select_slot(preset)
        view = self.dashboard(preset)
        self.assertEqual(len(view["heroes"]), 43)
        point = view["fullLegendPoint"]
        self.assertEqual(view["overall"], {"level": 500, "point": point * 43})
        self.assertTrue(all(row["legend"] and row["current"] == point for row in view["heroes"]))
        page = self.game(rank_lib.TOP_PATH)
        for group, rank in (("currentUserCharaGrades", 1), ("maxUserCharaGrades", 500)):
            self.assertEqual(len(page[group]), 43)
            self.assertTrue(all((row["gradeId"], row["subGradeId"], row["rank"]) == (1, 11, rank)
                                for row in page[group]))
        self.assertEqual(self.game(rank_lib.HOME_PATH)["gradeInfo"]["playerCharaGrade"]["gradeId"], 1)
        changed = self.dashboard(preset, charaId=4, current=700, best=1100, legend=0)
        self.assertFalse(self.hero(changed["heroes"])["legend"])
        bulk = self.dashboard(preset, allLegend=1)
        self.assertTrue(all(row["legend"] for row in bulk["heroes"]))
        self.assertEqual(self.dashboard(preset)["overall"], {"level": 500, "point": point * 43})
        self.assertEqual(self.hero(self.dashboard("noah")["heroes"])["current"], 600)

    def test_dashboard_edit_updates_login_selected_hero_and_both_rank_pages(self):
        slot = sd.create_slot()["id"]
        sd.select_slot(slot)
        updated = self.dashboard(slot, charaId=4, current=700, best=1100)
        self.assertTrue(updated["dirty"])
        self.assertEqual(self.dashboard(slot), {k: v for k, v in updated.items() if k != "dirty"})
        login = self.game("/api/user/top", {})["userPersistentData"]
        entry = next(row for row in login["charas"] if (row.get("userChara") or {}).get("charaId") == 4)
        grade = entry["userCharaGrade"]
        self.assertEqual((grade["point"], grade["gradeId"], grade["subGradeId"]), (700, 4, 44))
        selected = self.game("/api/chara/set-player", {"userCharaId": entry["userChara"]["userCharaId"]})
        self.assertEqual(selected["userCharaGrade"], grade)
        home = self.game(rank_lib.HOME_PATH)["gradeInfo"]
        self.assertEqual(home["playerCharaGrade"], grade)
        page = self.game(rank_lib.TOP_PATH)
        self.assertEqual(self.hero(page["currentUserCharaGrades"]), grade)
        self.assertEqual(self.hero(page["maxUserCharaGrades"])["subGradeId"], 35)
        overall = self.game(rank_lib.OVERALL_PATH)
        self.assertEqual(overall["userGrade"], page["userGrade"])
        self.assertEqual(home["userGrade"], page["userGrade"])
        self.assertEqual(overall["userGrade"]["point"], 1100)
        self.assertEqual(self.hero(overall["maxUserCharaGradePoints"])["point"], 1100)
        self.assertEqual(self.hero(self.dashboard("noah")["heroes"])["current"], 600)
        legend = self.dashboard(slot, charaId=4, current=1600, best=1700, legend=1)
        self.assertTrue(self.hero(legend["heroes"])["legend"])
        self.assertEqual(self.game(rank_lib.HOME_PATH)["gradeInfo"]["playerCharaGrade"]["subGradeId"], 11)

    def test_invalid_edits_do_not_persist(self):
        slot = sd.create_slot()["id"]
        for data in ({"current": -1, "best": 0}, {"current": 400, "best": 300},
                     {"current": 1.5, "best": 300}, {"current": 0, "best": 2**31},
                     {"current": 1599, "best": 1600, "legend": 1},
                     {"charaId": 999, "current": 0, "best": 0}):
            with self.subTest(data=data), self.assertRaises(HTTPError) as error:
                self.dashboard(slot, **dict({"charaId": 4}, **data))
            self.assertEqual(error.exception.code, 400)
        self.assertEqual(self.dashboard(slot)["overall"]["point"], 0)
        self.assertNotIn("rankPoints", next(row for row in sd.load_state()["slots"] if row["id"] == slot))

    def test_local_world_rankings_use_current_hero_and_total_best_points(self):
        challenger = sd.create_slot()["id"]
        newcomer = sd.create_slot()["id"]
        sd.update_slot(challenger, overrides={"name": "挑戰者"})
        self.dashboard(challenger, charaId=4, current=600, best=900)
        sd.select_slot(challenger)
        hero = "/api/grade/chara-ranking?charaId=4&playerCharaType=1"
        world = self.game(hero)
        rows = world["rankingUsers"]
        self.assertEqual(sorted((row["rank"], row["point"]) for row in rows),
                         [(1, 600), (1, 600), (3, 0)])
        self.assertEqual(world["myRanking"]["rank"], 1)
        self.assertEqual(world["pagination"], {"total": 3, "perPage": 50, "currentPage": 1, "lastPage": 1})
        me = next(row for row in rows if row["userName"] == "挑戰者")
        self.assertEqual(me["userId"], self.game("/api/user/top", {})["userPersistentData"]["user"]["userId"])
        self.assertEqual(len({row["userId"] for row in rows}), 3)
        overall = self.game("/api/grade/user-ranking")
        self.assertEqual([row["point"] for row in overall["rankingUsers"]], [900, 668, 0])
        self.assertEqual(overall["myRanking"]["rank"], 1)
        self.assertEqual(self.game(hero + "&page=2")["rankingUsers"], [])
        self.assertTrue(sd.delete_slot(newcomer))
        self.dashboard(challenger, charaId=4, current=500, best=900)
        world = self.game(hero)
        self.assertEqual([row["point"] for row in world["rankingUsers"]], [600, 500])
        self.assertEqual(world["myRanking"]["rank"], 2)

    def test_local_friends_rankings_and_unowned_hero(self):
        new_slot = sd.create_slot()["id"]
        max_slot = sd.create_slot(preset="max-level")["id"]
        sd.select_slot(new_slot)
        friends = bootstrap.friend_lib.LocalFriends(sd.load_state())
        max_peer = next(peer for peer, slot in friends.slots.items() if slot["id"] == max_slot)
        self.dashboard(new_slot, charaId=4, current=1600, best=1600, legend=1)
        world = self.game("/api/grade/chara-ranking?charaId=4")
        self.assertEqual(world["myRanking"]["rank"], 2)
        self.assertEqual(self.game(rank_lib.HOME_PATH)["gradeInfo"]["playerCharaGrade"]["rank"], 2)
        self.assertEqual(self.hero(self.game(rank_lib.TOP_PATH)["currentUserCharaGrades"])["rank"], 2)
        login = self.game("/api/user/top", {})["userPersistentData"]
        entry = next(row for row in login["charas"] if (row.get("userChara") or {}).get("charaId") == 4)
        self.assertEqual(entry["userCharaGrade"]["rank"], 2)
        selected = self.game("/api/chara/set-player", {"userCharaId": entry["userChara"]["userCharaId"]})
        self.assertEqual(selected["userCharaGrade"]["rank"], 2)
        owned = {row["id"] for row in self.dashboard(new_slot)["heroes"]}
        unowned = next(row["id"] for row in self.dashboard(max_slot)["heroes"] if row["id"] not in owned)
        chara = f"?charaId={unowned}&playerCharaType=1"
        world = self.game("/api/grade/chara-ranking" + chara)
        self.assertNotIn("rank", world["myRanking"])
        self.assertEqual(world["rankingUsers"][0]["userId"], max_peer)
        friend_chara = "/api/grade/chara-friend-ranking"
        friend_total = "/api/grade/user-friend-ranking"
        self.assertEqual(self.game(friend_chara + chara)["rankingUsers"], [])
        self.assertEqual(len(self.game(friend_total)["rankingUsers"]), 1)
        self.game("/api/friend-request/send", {"relUserId": max_peer})
        sd.select_slot(max_slot)
        self.game("/api/friend-request/accept", {"relUserId": friends.active})
        sd.select_slot(new_slot)
        self.assertEqual(self.game(friend_chara + chara)["rankingUsers"][0]["userId"], max_peer)
        self.assertEqual(len(self.game(friend_total)["rankingUsers"]), 2)
        for query in ("?page=0", "?charaId=4&playerCharaType=99"):
            with self.assertRaises(HTTPError) as error:
                self.game("/api/grade/chara-ranking" + query)
            self.assertEqual(error.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
