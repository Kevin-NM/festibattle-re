"""Exercise the character editor through the local MessagePack API."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

import msgpack

import bootstrap_server as bootstrap
import gacha_lib as gl
import savedata_lib as sd
import savedata_server as dashboard


class CharaEquipmentTest(unittest.TestCase):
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

    def request(self, path, data=None, **query):
        url = self.url + path + ("?" + urlencode(query) if query else "")
        payload = None if data is None else msgpack.packb(data, use_bin_type=True)
        with urlopen(Request(url, data=payload), timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "application/msgpack")
            return msgpack.unpackb(response.read(), raw=False, strict_map_key=False)

    def profile(self):
        return self.request("/api/user/top", {})["userPersistentData"]

    def hero(self, chara=4):
        return next(row["userChara"] for row in self.profile()["charas"]
                    if row["charaId"] == chara)

    def equip(self, route, ucid, **equipment):
        result = self.request(f"/api/chara/{route}", {"userCharaId": ucid, **equipment})
        return result["commonData"]["userPersistentData"]["charas"][0]["userChara"]

    def preset(self, mode):
        status, result = dashboard._create_preset({"preset": mode})
        self.assertEqual(status, 201)
        sd.select_slot(result["slot"]["id"])

    def test_style_badge_and_extra_skill_persist_independently(self):
        original = self.hero()
        self.preset("max-level")
        ucid = self.hero()["userCharaId"]
        badges = self.request("/api/chara/recommend-badge", charaId=4, playerCharaType=1)
        self.assertEqual(len(set(badges.values())), 4)
        self.assertTrue(set(badges.values()) <= {row["badgeId"] for row in self.profile()["badges"]})
        style = dict(zip((f"charaSubStyleCardId{n}" for n in range(1, 6)),
                         (28001, 5005, 4001, 4002, 34002)))
        with ThreadPoolExecutor(max_workers=3) as pool:
            style_save = pool.submit(self.equip, "change-style-card", ucid,
                                     charaStyleCardId=4004, **style)
            badge_save = pool.submit(self.equip, "equip-badge", ucid, **badges)
            skill_save = pool.submit(self.equip, "equip-extra-skill", ucid,
                                     extraSkillId1=5100001, extraSkillId2=5100002)
            for field, result in (("subStyleCardSlots", style_save), ("badgeSlots", badge_save),
                                  ("extraSkillSlots", skill_save)):
                self.assertEqual(result.result()[field], self.hero()[field])
        equipped = self.hero()
        self.assertEqual(equipped["equipStyleCardId"], 4004)
        self.assertEqual([r["styleCardId"] for r in equipped["subStyleCardSlots"]], list(style.values()))
        self.assertEqual([r["badgeId"] for r in equipped["badgeSlots"]], list(badges.values()))
        self.assertEqual([r["extraSkillId"] for r in equipped["extraSkillSlots"]], [5100001, 5100002])

        self.equip("change-style-card", ucid, charaStyleCardId=4004, charaSubStyleCardId5=34002)
        self.equip("equip-badge", ucid, badgeId2=badges["badgeId2"], badgeId4=None)
        equipped = self.hero()
        self.assertEqual(equipped["subStyleCardSlots"], [{"slotNo": n} for n in range(1, 5)] +
                         [{"slotNo": 5, "styleCardId": 34002}])
        self.assertEqual(equipped["badgeSlots"], [{"slotNo": 1},
                         {"slotNo": 2, "badgeId": badges["badgeId2"]}, {"slotNo": 3}, {"slotNo": 4}])
        sd.select_slot(sd.DEFAULT_SLOT["id"])
        self.assertEqual(self.hero(), original)

    def test_emote_tab_returns_settings_and_persists_empty_positions(self):
        self.preset("collection")
        chara = self.hero(1)
        query = {"userCharaId": chara["userCharaId"]}
        route = "/api/chara/communication-settings"
        settings = self.request(route, **query)
        self.assertEqual(settings["userCharaEmoteSetting"], chara["emotes"])
        self.assertIn({"emoteId": 1001, "lockStatus": 1}, settings["emotes"])
        self.assertNotIn(4001, {row["emoteId"] for row in settings["emotes"]})
        response = self.request("/api/chara/save-communication-settings",
                                dict(query, emoteId2=1001, emoteId4=2))
        expected = {"emoteId2": 1001, "emoteId4": 2}
        self.assertEqual(response["userCharaEmoteSetting"], expected)
        self.assertEqual(self.request(route, **query)["userCharaEmoteSetting"], expected)
        self.assertEqual(self.hero(1)["emotes"], expected)

    def test_emote_unlock_persists_and_deducts_currency_once(self):
        state = gl.load_state()
        wallet = {"referenceType": 4, "referenceId": 20001, "referenceAmount": 500}
        gl.slot_state(state, sd.DEFAULT_SLOT["id"])["resources"]["4:20001"] = wallet
        gl.save_state(state)
        ucid = self.hero()["userCharaId"]
        route = "/api/chara/unlock-emote"
        request = {"userCharaId": ucid, "emoteId": 5}
        unlocked = {"emoteId": 5, "lockStatus": 1}
        for _ in range(2):
            self.assertEqual(self.request(route, request)["emote"], unlocked)
        profile = self.profile()
        self.assertIn({"charaEmoteId": 5}, profile["charaEmotes"])
        self.assertIn(dict(wallet, referenceAmount=200), profile["resources"])
        self.assertIn(unlocked, self.request("/api/chara/communication-settings",
                                              userCharaId=ucid)["emotes"])
