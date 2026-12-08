"""Regression coverage for the game's profile and artwork APIs."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch
from uuid import uuid4

import msgpack

import bootstrap_server as bootstrap
import friend_lib as friends
import gacha_lib as gl
import match_history
import profile_lib as profile
import savedata_lib as sd
import savedata_server as dashboard



_JAPANESE = patch("game_language.language_for", return_value="ja")


def setUpModule():
    # Replayed answers are compared with the Japanese originals, whatever
    # game text language this machine's Main emulator is set to.
    _JAPANESE.start()


def tearDownModule():
    # pytest does not run unittest module cleanups.
    _JAPANESE.stop()

class ProfileTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))
        self.enterContext(patch.object(profile, "IMAGE_DIR", temp / "artwork"))
        self.enterContext(patch.object(bootstrap, "_FINISH_SNAPSHOT_PATH", temp / "finish.json"))
        self.enterContext(redirect_stdout(StringIO()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def request(self, route, data=None, **query):
        url = self.url + "/api/" + route + ("?" + urlencode(query) if query else "")
        body = None if data is None else msgpack.packb(data, use_bin_type=True)
        with urlopen(Request(url, data=body), timeout=5) as response:
            return msgpack.unpackb(response.read(), raw=False, strict_map_key=False)

    def login(self):
        return self.request("user/top", {})["userPersistentData"]

    def test_custom_room_uses_the_active_saved_profile(self):
        original = self.request("custom-match/info")["customMatch"]
        peer = sd.create_slot(label="Room test")
        sd.update_slot(peer["id"], overrides={"name": "別のノア", "level": 23})
        icon = f"{sd.PROFILE_IMAGE_PREFIX}{'1' * 64}.png"
        card = f"{sd.PROFILE_IMAGE_PREFIX}{'2' * 64}.png"
        sd.update_profile(peer["id"], {"iconPath": icon, "imagePath": card,
                                       "comment": "Room profile", "emblemId": 20000404})
        sd.select_slot(peer["id"])
        pdata = self.login()
        hero = next(row["userChara"] for row in pdata["charas"] if row["charaId"] == 1)
        sd.update_slot(peer["id"], overrides={"playerCharaId": hero["userCharaId"]})

        with patch.object(profile, "seed_client_artwork") as seed:
            room = self.request("custom-match/info")["customMatch"]
        player, = room["players"]
        self.assertTrue(player["isLeader"])
        self.assertEqual(room["customMatchName"], "別のノアのルーム")
        self.assertEqual(room["customMatchCode"], original["customMatchCode"])
        user = player["user"]
        self.assertEqual(user["userId"], pdata["user"]["userId"])
        self.assertEqual((user["name"], user["level"], user["comment"], user["emblemId"]),
                         ("別のノア", 23, "Room profile", 20000404))
        self.assertEqual((user["iconPath"], user["imagePath"]), (f"{icon}?v=1", f"{card}?v=1"))
        self.assertEqual((user["playerCharaId"], player["chara"]["charaId"],
                          player["chara"]["skinId"], player["chara"]["skinColorId"]),
                         (1, 1, hero["equipSkinId"], hero["equipSkinColorId"]))
        seed.assert_called_once_with((user["iconPath"], user["imagePath"]))

        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertEqual(self.request("custom-match/info")["customMatch"], original)

    def test_match_history_preserves_original_and_records_for_the_starting_save(self):
        route = "user/match-history"
        archive = bootstrap.CAPTURE_INDEX[match_history.ROUTE]["file"]
        archived = msgpack.unpackb(Path(archive).read_bytes(), raw=False, strict_map_key=False)
        self.assertEqual(self.request(route), archived)

        peer = sd.create_slot(clone_from=sd.DEFAULT_SLOT["id"])
        sd.select_slot(peer["id"])
        blank = self.request(route)
        self.assertEqual(blank, {"matchHistories": [], "phaseWinCount": 0, "totalWinCount": 0,
                                 "phaseConsecutiveWinCount": 0})
        pending = {"sessionId": "history-test", "expiresAt": 1, "matchRuleId": 91011202}
        self.enterContext(patch.object(bootstrap.custom_battle, "pending_room_start", return_value=pending))
        for attr in ("_LOCAL_HISTORY_MATCH", "_LOCAL_CUSTOM_RULE_TYPE", "_LAST_DGS_FINISH"):
            self.enterContext(patch.object(bootstrap, attr, None))
        start = self.request("custom-match/local-start", charaId=4, playerCharaType=1)
        player = start["players"][0]
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        settlement = {"result": {
            "matchResult": {"finishCause": 5, "winTeam": 0, "resultType": 1,
                            "runeHuntResult": {"teamInfoA": {"runeCount": 7},
                                               "teamInfoB": {"runeCount": 2}}},
            "playerResults": [dict(player, totalScore=1200, totalScoreRanking=1)],
            "matchMvpPlayerId": player["playerId"],
            "disconnectedPlayers": [{"userId": player["userId"]}],
        }}

        def settle():
            req = Request(self.url + "/internal/dgs/battle-finish", data=msgpack.packb(settlement))
            with urlopen(req, timeout=5) as response:
                self.assertEqual(msgpack.unpackb(response.read()), {})

        settle()
        settle()
        self.assertEqual(self.request(route), archived)
        sd.select_slot(peer["id"])
        history = self.request(route, matchModeType=3)
        self.assertEqual(history["totalWinCount"], 1)
        self.assertEqual(history["phaseWinCount"], 0)
        self.assertEqual(len(history["matchHistories"]), 1)
        row = history["matchHistories"][0]
        self.assertEqual((row["matchRuleType"], row["matchResult"], row["myTeamScore"],
                          row["opponentTeamScore"], row["playerScore"], row["playerRanking"],
                          row["mvpType"], row["isDisconnected"]), (1, 1, 7, 2, 1200, 1, 1, True))
        self.assertEqual(row["stage"], start["matchFixedData"]["matchData"]["stageSetting"]["stage"])
        self.assertEqual(row["playerCharaSkinId"], player["playerChara"]["equipSkinId"])
        self.assertEqual(self.request(route, matchModeType=2)["matchHistories"], [])
        self.request("training/start")
        settle()
        self.assertEqual(self.request(route), history)

    def test_match_history_limits_rows_with_lifetime_wins(self):
        slot = sd.create_slot()
        sd.select_slot(slot["id"])
        local = match_history.LocalMatch(("test", 0), "", friends.public_id(slot), 3,
                                         {"id": 1}, "local-user", 1, 1, 401)
        settlement = {"result": {
            "matchResult": {"finishCause": 7, "winTeam": 1, "resultType": 2,
                            "battleRoyaleResult": {"restPlayerCountA": 0, "restPlayerCountB": 2}},
            "playerResults": [{"userId": "local-user", "playerId": 1, "team": 1,
                               "totalScore": 50, "totalScoreRanking": 2}],
        }}
        rows = [replace(local, match_id=str(uuid4())) for _ in range(52)]
        for match in rows:
            match_history.record(match, settlement)
        history = self.request("user/match-history")
        self.assertEqual(history["totalWinCount"], 52)
        self.assertEqual([row["matchId"] for row in history["matchHistories"]],
                         [match.match_id for match in reversed(rows[-50:])])
        self.assertEqual((history["matchHistories"][0]["myTeamScore"],
                          history["matchHistories"][0]["opponentTeamScore"]), (2, 0))
        sd.delete_slot(slot["id"])
        another = sd.create_slot()
        self.assertEqual(another["id"], slot["id"])
        sd.select_slot(another["id"])
        self.assertEqual(self.request("user/match-history")["matchHistories"], [])

    def test_friend_search_only_returns_other_local_slots(self):
        for route, query in (("friend/list", {}), ("friend-request/list", {"direction": 0}),
                             ("friend-request/list", {"direction": 1}), ("block/list", {}),
                             ("follow/list", {"direction": 1}), ("follow/list", {"direction": 2})):
            with self.subTest(route=route, query=query):
                result = self.request(route, page=1, **query)
                self.assertEqual(result["list"], [])
                self.assertEqual(result["pagination"], {"total": 0, "perPage": 30,
                                                        "currentPage": 1, "lastPage": 1})
                self.assertFalse(any(result["relationshipNotification"].values()))
        self.assertEqual(self.request("user/my-page")["relationshipCount"]["friendCount"], 0)

        peer = sd.create_slot(label="Dashboard label")
        peer_id = friends.public_id(peer)
        sd.update_slot(peer["id"], overrides={"name": "LocalPlayer", "level": 23})
        sd.update_profile(peer["id"], {"comment": "Local profile"})
        rows = self.request("user/search", namePrefix="  localP ")["list"]
        self.assertEqual([row["userId"] for row in rows], [peer_id])
        self.assertEqual((rows[0]["name"], rows[0]["level"]), ("LocalPlayer", 23))
        status = rows[0]["onlineStatus"]
        self.assertFalse(status["isOnline"])
        self.assertIsNotNone(datetime.fromisoformat(status["lastAccessAt"]).tzinfo)
        self.assertEqual(self.request("user/search", namePrefix=peer_id)["list"], rows)
        self.assertEqual(self.request("user/search", namePrefix="Dashboard")["list"], [])
        self.assertEqual(self.request("user/search", namePrefix="")["list"], [])
        self.assertEqual(self.request("user/profile", userId=peer_id)["user"], rows[0])
        foreign_id = next(iter(profile._public_profiles()))
        self.assertEqual(self.request("user/search", namePrefix=foreign_id)["list"], [])
        for target in (foreign_id, friends.public_id(sd.DEFAULT_SLOT)):
            with self.assertRaises(HTTPError) as error:
                self.request("friend-request/send", {"relUserId": target})
            self.assertEqual(error.exception.code, 404)
        sd.select_slot(peer["id"])
        self.assertEqual(self.request("user/search", namePrefix="LocalPlayer")["list"], [])
        self.login()
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        refreshed = self.request("user/search", namePrefix="localP")["list"][0]["onlineStatus"]
        self.assertGreaterEqual(datetime.fromisoformat(refreshed["lastAccessAt"]),
                                datetime.fromisoformat(status["lastAccessAt"]))

    def test_friend_lifecycle_and_favorites_survive_slot_switches(self):
        original_id = friends.public_id(sd.DEFAULT_SLOT)
        peer = sd.create_slot()
        peer_id = friends.public_id(peer)

        def switch(slot=sd.DEFAULT_SLOT):
            sd.select_slot(slot["id"])

        def change(route, target=peer_id):
            return self.request(route, {"relUserId": target})

        def listing(route, **query):
            return [row["userId"] for row in self.request(route, **query)["list"]]

        self.assertEqual(change("friend-request/send")["relationshipStatus"]["friend"], 1)
        self.assertEqual(listing("friend-request/list", direction=0), [peer_id])
        change("friend-request/cancel")
        self.assertEqual(listing("friend-request/list", direction=0), [])
        change("friend-request/send")
        switch(peer)
        incoming = self.request("friend-request/list", direction=1)
        self.assertEqual([row["userId"] for row in incoming["list"]], [original_id])
        self.assertTrue(incoming["relationshipNotification"]["hasNewFriendRequests"])
        change("friend-request/deny", original_id)
        self.assertEqual(listing("friend-request/list", direction=1), [])
        switch()
        change("friend-request/send")
        switch(peer)
        self.assertEqual(change("friend-request/accept", original_id)["relationshipStatus"]["friend"], 3)
        self.assertEqual(listing("friend/list"), [original_id])
        self.assertEqual(listing("friend-request/list", direction=1), [])
        switch()
        self.assertEqual(listing("friend/list"), [peer_id])
        self.assertEqual(self.request("user/profile", userId=peer_id)["relationshipCount"]["friendCount"], 1)
        self.assertEqual(change("follow/follow")["relationshipStatus"]["follow"], 1)
        self.assertEqual(listing("follow/list", direction=1), [peer_id])
        change("follow/unfollow")
        self.assertEqual(listing("follow/list", direction=1), [])
        change("follow/follow")
        switch(peer)
        self.assertEqual(listing("follow/list", direction=2), [original_id])
        change("friend/unfriend", original_id)
        self.assertEqual(listing("friend/list"), [])
        self.assertEqual(listing("follow/list", direction=2), [original_id])
        switch()
        change("friend-request/send")
        self.assertEqual(change("block/block")["relationshipStatus"], {"friend": 0, "follow": 0, "block": 1})
        self.assertEqual(listing("block/list"), [peer_id])
        switch(peer)
        self.assertEqual(listing("friend-request/list", direction=1), [])
        self.assertEqual(self.request("user/search", namePrefix=original_id)["list"], [])
        with self.assertRaises(HTTPError) as error:
            change("friend-request/send", original_id)
        self.assertEqual(error.exception.code, 400)
        switch()
        change("block/unblock")
        self.assertEqual(listing("block/list"), [])
        change("friend-request/send")
        sd.delete_slot(peer["id"])
        replacement = sd.create_slot()
        self.assertEqual(replacement["id"], peer["id"])
        self.assertNotEqual(friends.public_id(replacement), peer_id)
        self.assertEqual(listing("friend-request/list", direction=0), [])

    def test_profile_and_dashboard_share_names_and_edits_are_per_slot(self):
        original = self.request("user/my-page")["user"]
        other = sd.create_slot()
        sd.select_slot(other["id"])
        dashboard.api_dispatch("/api/update", {"id": other["id"], "name": "Dashboard"})
        self.assertEqual(self.request("user/my-page")["user"]["name"], "Dashboard")

        result = self.request("user/change-name", {"name": "遊戲暱稱"})
        self.assertEqual(result["commonData"]["userPersistentData"]["user"]["name"], "遊戲暱稱")
        self.request("user/change-comment", {"comment": "第一行\n第二行"})
        self.request("user/set-emblem", {"emblemId": 10001801, "subEmblemIds": [20000401]})
        captain = {"charaId": 999, "charaSkinId": 99901, "charaSkinColorId": 9990101}
        self.request("user/set-captain", captain)
        self.assertEqual(self.login()["captain"], captain)
        self.assertEqual(self.login()["user"]["name"], "遊戲暱稱")
        self.assertEqual(dashboard.api_dispatch("/api/state")[1]["account"]["name"], "遊戲暱稱")
        my_page = self.request("user/my-page")["user"]
        self.assertEqual(my_page, self.request("user/profile", userId=original["userId"])["user"])
        self.assertEqual(my_page["comment"], "第一行\n第二行")
        self.assertEqual((my_page["emblemId"], my_page["subEmblemIds"]), (10001801, [20000401]))
        foreign_id = next(iter(profile._public_profiles()))
        self.assertEqual(self.request("user/profile", userId=foreign_id)["user"]["userId"], foreign_id)

        self.request("user/change-comment", {"comment": ""})
        self.request("user/set-emblem", {"subEmblemIds": []})
        self.assertEqual(self.request("user/my-page")["user"]["comment"], "")
        self.assertNotIn("emblemId", self.login()["user"])
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertEqual(self.request("user/my-page")["user"], original)

    def test_chat_update_and_reset(self):
        rows = self.request("chat-text/edit")["chatTexts"]
        first, last = rows[0], rows[-1]
        self.request("chat-text/update", dict(first, text="更新第一格"))
        self.request("chat-text/update", dict(last, text="保留其他分類"))
        self.assertIn(dict(first, text="更新第一格"), self.login()["chatTexts"])
        self.request("chat-text/reset", {"type": first["type"]})
        saved = self.request("chat-text/edit")["chatTexts"]
        self.assertIn(first, saved)
        self.assertIn(dict(last, text="保留其他分類"), saved)

    def test_shared_catalog_in_both_editors(self):
        master = {row["id"]: row["category"] for row in gl._master(205)}
        sd.select_slot(sd.create_slot()["id"])
        for path, categories in (("edit-icon", {3, 7, 8, 9, 10, 11}),
                                 ("image-material-list", {2, 3, 4, 5, 8, 9, 10, 11})):
            rows = self.request("generated-contents/" + path)["availableUgcMaterials"]
            self.assertEqual({r["ugcMaterialId"] for r in rows},
                             {mid for mid, cat in master.items() if cat in categories})
            self.assertTrue(all(r["status"] == 1 and "unlockCost" not in r for r in rows))
        self.assertEqual({r["ugcMaterialId"] for r in self.login()["ugcMaterials"]}, master.keys())

    def test_upload_render_and_manage_card_slots(self):
        sd.select_slot(sd.create_slot()["id"])
        icon = profile._archive("0141_api_generated-contents_upload-icon.req.bin")
        card = profile._archive("0138_api_generated-contents_upload-image.req.bin")
        self.request("generated-contents/upload-icon", icon)
        edited = self.request("generated-contents/edit-icon")["userGeneratedIcon"]
        saved_icon = self.request("user/my-page")["user"]["iconPath"]
        self.assertEqual((edited["rawData"], edited["imagePath"]), (icon["rawData"], saved_icon))
        self.assertEqual(self.login()["user"]["iconPath"], saved_icon)
        self.assertTrue(saved_icon.endswith(".png?v=1"))

        self.request("generated-contents/upload-image", card)
        updated = self.request("generated-contents/change-image-slot-name",
                               {"slotNo": card["slotNo"], "slotName": "測試名片"})["userGeneratedImage"]
        self.assertEqual(updated["slotName"], "測試名片")
        self.request("generated-contents/set-profile-image-slot", {"slotNo": card["slotNo"]})
        self.request("generated-contents/move-image-slot", {"slotNo": card["slotNo"], "toSlotNo": 2})
        rows = self.request("generated-contents/image-list")["userGeneratedImages"]
        selected = next(row for row in rows if row["isProfileImage"])
        self.assertEqual((selected["slotNo"], selected["imageId"]), (2, updated["imageId"]))
        saved_card = self.request("user/my-page")["user"]["imagePath"]
        self.assertEqual(saved_card, selected["imagePath"])
        for path, upload in ((saved_icon, icon), (saved_card, card)):
            with urlopen(self.url + "/prd/" + path, timeout=5) as result:
                self.assertEqual(result.headers.get_content_type(), "image/png")
                self.assertEqual(result.read(), profile._decode_png(upload["base64EncodedImage"]))
        self.request("generated-contents/delete-image", {"slotNo": 2})
        self.assertNotIn("imagePath", self.login()["user"])
        self.assertNotIn("imagePath", self.request("user/my-page")["user"])
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertNotEqual(self.login()["user"]["iconPath"], saved_icon)

    def test_legacy_local_image_paths_gain_the_texture_cache_version(self):
        old_path = profile.IMAGE_ROUTE + "a" * 64 + ".png"
        sd.update_profile(sd.DEFAULT_SLOT["id"], {
            "iconPath": old_path,
            "icon": {"formatVersion": 1, "rawData": "{}", "imagePath": old_path},
        })
        expected = old_path + "?v=1"
        self.assertEqual(self.login()["user"]["iconPath"], expected)
        image = self.request("generated-contents/edit-icon")["userGeneratedIcon"]
        self.assertEqual(image["imagePath"], expected)

    def test_publish_png_to_unity_cache_before_upload_response(self):
        self.enterContext(patch.object(profile, "_client_cache", (["adb", "-s", "test"], "/cache/")))
        self.enterContext(patch.object(profile, "_cached_paths", set()))
        adb = self.enterContext(patch.object(profile.subprocess, "run"))
        upload = profile._archive("0141_api_generated-contents_upload-icon.req.bin")
        self.request("generated-contents/upload-icon", upload)
        icon_path = self.request("user/my-page")["user"]["iconPath"]
        filename, _, version = icon_path.rsplit("/", 1)[-1].partition("?")
        source = str(profile.IMAGE_DIR / filename)
        cache_path = "/cache/" + filename + "." + version
        self.assertEqual([call.args[0][3:] for call in adb.call_args_list],
                         [["shell", "mkdir", "-p", "/cache/"],
                          ["push", source, cache_path + ".tmp"],
                          ["shell", "mv", "-f", cache_path + ".tmp", cache_path]])
        self.login()
        self.assertEqual(adb.call_count, 6)


if __name__ == "__main__":
    unittest.main()
