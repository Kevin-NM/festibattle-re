"""Exercise the episode routes through the same HTTP handler as the client."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

import msgpack

import account_presets
import bootstrap_server as bootstrap
import episode_lib as episode
import gacha_lib as gl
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

class EpisodeTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))
        self.enterContext(redirect_stdout(StringIO()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def request(self, route, **body):
        request = Request(self.url + route, data=msgpack.packb(body, use_bin_type=True))
        with urlopen(request, timeout=5) as response:
            return msgpack.unpackb(response.read(), raw=False)

    def select_preset(self, preset):
        sd.select_slot(sd.create_slot(preset=preset)["id"])

    def test_both_presets_unlock_each_chapter_and_serve_its_own_playable_scenarios(self):
        asset_root = Path(bootstrap.ASSETS_DIR, "a", "scenario", "data")
        for preset in account_presets.FILL:
            self.select_preset(preset)
            chapters = self.request(episode.CHAPTER_LIST)["chapterList"]
            self.assertEqual({row["episodeType"] for row in chapters}, {1, 2, 3})
            self.assertTrue({10001, 10002, 20003, 20007, 20013, 30001, 30002, 30045}
                            <= {row["id"] for row in chapters})
            scenario_ids = set()
            for chapter in chapters:
                detail = self.request(episode.SCENARIO_LIST, episodeChapterId=chapter["id"],
                                      isMemory=chapter["isMemory"])
                rows = detail["scenarioList"]
                self.assertEqual(detail["chapter"], chapter)
                self.assertEqual(len(rows), chapter["scenarioCount"])
                self.assertEqual(len(rows), chapter["openScenarioCount"])
                self.assertNotIn("lockTexts", chapter)
                self.assertGreater(len(rows), 0)
                for row in rows:
                    self.assertEqual(row["status"], episode.OPENED)
                    self.assertNotIn(row["id"], scenario_ids)
                    scenario_ids.add(row["id"])
                    self.assertTrue(any(asset_root.glob(f"{row['scenarioId']}_*.ab")))

    def test_play_returns_matching_followup_and_persists_by_slot(self):
        self.select_preset(account_presets.COLLECTION)
        collection_id = sd.get_active_slot()["id"]
        for chapter_id, first_asset in ((10002, 10004001), (20012, 20012001), (30002, 30002001)):
            detail = self.request(episode.SCENARIO_LIST, episodeChapterId=chapter_id)
            first, second = detail["scenarioList"][:2]
            self.assertEqual(first["scenarioId"], first_asset)
            play = self.request(episode.PLAY, episodeChapterScenarioId=first["id"],
                                isMemory=detail["chapter"]["isMemory"])
            self.assertEqual(play["scenarioList"][0], dict(first, status=episode.PLAYED))
            self.assertEqual(play["nextScenario"], second)
            self.assertNotIn("rewardReceiveResults", play)
            self.assertEqual(self.request(episode.FINISH, episodeChapterScenarioId=first["id"]), [])
            last = detail["scenarioList"][-1]
            replay = self.request(episode.PLAY, episodeChapterScenarioId=last["id"])
            self.assertIsNone(replay["nextScenario"])
        self.select_preset(account_presets.MAX_LEVEL)
        self.assertEqual(self.request(episode.SCENARIO_LIST, episodeChapterId=30002)
                         ["scenarioList"][0]["status"], episode.OPENED)
        sd.select_slot(collection_id)
        self.assertEqual(self.request(episode.SCENARIO_LIST, episodeChapterId=30002)
                         ["scenarioList"][0]["status"], episode.PLAYED)

    def test_regular_save_uses_original_response_and_invalid_ids_fail(self):
        archive, _ = bootstrap._response_for_base(episode.CHAPTER_LIST)
        self.assertEqual(self.request(episode.CHAPTER_LIST), msgpack.unpackb(archive, raw=False))
        self.select_preset(account_presets.MAX_LEVEL)
        for request, status in (({}, 400), ({"episodeChapterId": 99999}, 404),
                                ({"episodeChapterId": "10001"}, 400)):
            with self.assertRaises(HTTPError) as response:
                self.request(episode.SCENARIO_LIST, **request)
            self.assertEqual(response.exception.code, status)
            response.exception.close()
        self.assertEqual(gl.load_state(), {"slots": {}})

    def test_dashboard_can_override_episode_unlock_for_each_save(self):
        ordinary_id = sd.DEFAULT_SLOT["id"]
        collection_id = sd.create_slot(preset=account_presets.COLLECTION)["id"]
        max_id = sd.create_slot(preset=account_presets.MAX_LEVEL)["id"]

        def dashboard_settings():
            status, result = dashboard.api_dispatch("/api/state")
            self.assertEqual(status, 200)
            return {slot["id"]: slot["unlockEpisodes"] for slot in result["slots"]}

        def toggle(slot_id, enabled):
            status, result = dashboard.api_dispatch("/api/episode-unlock", {
                "id": slot_id, "enabled": "1" if enabled else "0",
            })
            self.assertEqual((status, result), (200, {"ok": True, "unlockEpisodes": enabled}))

        self.assertEqual(dashboard_settings(), {ordinary_id: False, collection_id: True, max_id: True})
        original = self.request(episode.CHAPTER_LIST)
        toggle(ordinary_id, True)
        chapters = self.request(episode.CHAPTER_LIST)["chapterList"]
        self.assertTrue(all(row["openScenarioCount"] == row["scenarioCount"] for row in chapters))

        play = self.request(episode.PLAY, episodeChapterScenarioId=30002002)
        self.assertEqual(play["scenarioList"][1]["status"], episode.PLAYED)
        toggle(ordinary_id, False)
        self.assertEqual(self.request(episode.CHAPTER_LIST), original)
        toggle(ordinary_id, True)
        rows = self.request(episode.SCENARIO_LIST, episodeChapterId=30002)["scenarioList"]
        self.assertEqual(rows[1]["status"], episode.PLAYED)

        sd.select_slot(max_id)
        self.assertEqual(self.request(episode.CHAPTER_LIST)["chapterList"], chapters)
        toggle(max_id, False)
        self.assertEqual(self.request(episode.CHAPTER_LIST), original)
        self.assertEqual(self.request("/api/user/top")["userPersistentData"]["user"]["level"]["level"], 500)
        self.assertEqual(dashboard_settings(), {ordinary_id: True, collection_id: True, max_id: False})
        self.assertFalse(sd.load_state().get("dirty", False))

        snapshot = sd.load_state()
        status, _ = dashboard.api_dispatch("/api/episode-unlock", {"id": max_id, "enabled": "yes"})
        self.assertEqual(status, 400)
        status, _ = dashboard.api_dispatch("/api/episode-unlock", {"id": "missing", "enabled": "1"})
        self.assertEqual(status, 404)
        self.assertEqual(sd.load_state(), snapshot)
