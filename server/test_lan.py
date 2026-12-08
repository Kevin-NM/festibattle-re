"""Regression coverage for LAN routing and native endpoint advertising."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from contextlib import redirect_stdout
from base64 import urlsafe_b64decode
from http.server import ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import msgpack

import bootstrap_server as bootstrap
import device_registry
import friend_lib
import gacha_lib
import game_language
import guest_prizm
import network_config as net
import savedata_lib as sd


class LanRoutingTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gacha_lib, "STATE_PATH", str(temp / "gacha.json")))
        # Main's text language is the user's choice; these tests expect Japanese.
        self.enterContext(patch.object(game_language, "STATE_PATH", str(temp / "game_language.json")))
        registry = temp / "devices.json"
        self.enterContext(patch.object(device_registry, "REGISTRY_PATH", registry))
        slot = sd.create_slot("Visitor")
        self.guest = sd.update_slot(slot["id"], overrides={"name": "Guest"})
        self.peer_id = friend_lib.public_id(self.guest)
        registry.write_text(json.dumps({"guest-adb": {"slotId": self.guest["id"], "playerId": self.peer_id}}))
        self.enterContext(patch.object(net, "LAN_HOST", "127.0.0.1"))
        self.enterContext(patch.object(net, "LAN_PEERS", {"127.0.0.1": "guest-adb"}))
        self.enterContext(patch.object(bootstrap.profile_lib, "_client_cache", (["adb"], "unused")))
        self.cache_command = self.enterContext(patch.object(bootstrap.profile_lib.subprocess, "run"))
        self.enterContext(redirect_stdout(StringIO()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def game(self, route, data=None, auth=None):
        headers = {"Authorization": auth} if auth else {}
        request = Request(self.url + route, data=None if data is None else msgpack.packb(data),
                          headers=headers)
        with urlopen(request, timeout=5) as response:
            return msgpack.unpackb(response.read(), raw=False, strict_map_key=False), response.headers

    def api_error(self, route, data=None, auth=None):
        """Return (type, message) of the 422 ApiError a refused call answers."""
        with self.assertRaises(HTTPError) as caught:
            self.game(route, data, auth)
        self.assertEqual(caught.exception.code, 422)
        error = msgpack.unpackb(caught.exception.read(), raw=False)
        self.assertEqual(error["code"], 422)
        return error["type"], error["message"]

    def assert_refused_then_reboot(self, message, route, data=None, auth=None):
        # Type 0: the client shows the message, then reboots to the title,
        # instead of the generic 「エラーが発生しました」.
        self.assertEqual(self.api_error(route, data, auth), (0, message))

    def assert_transfer_refused(self, data):
        # Type 5: the transfer dialog shows its own failure message and
        # stays open instead of the generic reboot.
        self.assertEqual(self.api_error("/api/account-auth/auth-migration-number", data),
                         (5, bootstrap.TRANSFER_FAILED_TEXT))

    def test_existing_guest_logs_in_with_its_legacy_login_id(self):
        boot, _ = self.game("/api/game/bootstrap", {})
        self.assertEqual((boot["bootType"], boot["sunsetTexts"]), (1, []))
        login, headers = self.game("/api/user/login",
                                   {"loginId": bootstrap.account_lib.legacy_login_id(self.guest)})
        self.assertEqual(login, [])
        with patch.object(net, "LAN_PEERS", {}):  # the token alone identifies the save
            guest, _ = self.game("/api/user/top", {}, headers["Authorization"])
        user = guest["userPersistentData"]["user"]
        self.assertEqual((user["name"], user["userId"]), ("Guest", self.peer_id))
        self.cache_command.assert_not_called()
        self.assertEqual(sd.load_state()["active"], "noah")
        with patch.object(net, "LAN_HOST", None):
            main_boot, _ = self.game("/api/game/bootstrap")
            main, _ = self.game("/api/user/top", {})
            _, main_headers = self.game("/api/user/login", {})
        self.assertEqual(main_boot, msgpack.unpackb(bootstrap._response_for_base("/api/game/bootstrap")[0], raw=False))
        self.assertNotEqual(main_headers["Authorization"], headers["Authorization"])
        self.assertNotEqual(main["userPersistentData"]["user"]["userId"], self.peer_id)

    def test_register_creates_a_brand_new_save(self):
        with patch.object(net, "LAN_PEERS", {}):  # a phone the Dashboard never saw
            before = {s["id"] for s in sd.load_state()["slots"]}
            register, registration_headers = self.game("/api/user/register", {})
            created = [s for s in sd.load_state()["slots"] if s["id"] not in before]
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0]["preset"], "fresh")
            self.assertEqual(register["user"]["userId"], friend_lib.public_id(created[0]))
            self.assertNotEqual(register["loginId"], bootstrap.account_lib.legacy_login_id(created[0]))
            _, headers = self.game("/api/user/login", {"loginId": register["loginId"]})
            self.assertEqual(headers["Authorization"], registration_headers["Authorization"])
            top, _ = self.game("/api/user/top", {}, headers["Authorization"])
        self.assertEqual(top["userPersistentData"]["user"]["userId"], register["user"]["userId"])

    def test_transfer_code_moves_a_save_to_a_new_device(self):
        code = bootstrap.account_lib.issue_code(self.guest["id"])
        legacy = bootstrap.account_lib.legacy_login_id(self.guest)
        with patch.object(net, "LAN_PEERS", {}):
            wrong = {"number": code["number"], "password": "nope"}
            self.assert_transfer_refused(wrong)
            moved, _ = self.game("/api/account-auth/auth-migration-number",
                                 {"number": code["number"], "password": code["password"]})
            # Single use, and the old device's loginId stops working.
            self.assert_transfer_refused({"number": code["number"], "password": code["password"]})
            self.assert_refused_then_reboot(bootstrap.UNKNOWN_ACCOUNT_TEXT,
                                            "/api/user/login", {"loginId": legacy})
            _, headers = self.game("/api/user/login", {"loginId": moved["loginId"]})
            top, _ = self.game("/api/user/top", {}, headers["Authorization"])
        self.assertEqual(top["userPersistentData"]["user"]["userId"], self.peer_id)

    def test_device_without_login_only_reaches_the_title(self):
        with patch.object(net, "LAN_PEERS", {}):
            boot, _ = self.game("/api/game/bootstrap")
            self.assertEqual(boot["bootType"], 1)
            self.assert_refused_then_reboot(bootstrap.NOT_LOGGED_IN_TEXT, "/api/user/top", {})
            self.assert_refused_then_reboot(bootstrap.NOT_LOGGED_IN_TEXT, "/api/user/top", {},
                                            "Bearer forged")
            self.assert_refused_then_reboot(bootstrap.UNKNOWN_ACCOUNT_TEXT,
                                            "/api/user/login", {"loginId": "unknown"})

    def test_login_to_the_save_open_on_main_is_refused(self):
        legacy = bootstrap.account_lib.legacy_login_id(self.guest)
        # The title still starts after the reboot, so the reason is shown
        # once per tap to start instead of on every boot.
        _, headers = self.game("/api/user/login", {"loginId": legacy})  # Main has another save
        sd.select_slot(self.guest["id"])
        self.game("/api/game/provision", {}, headers["Authorization"])
        boot, _ = self.game("/api/game/bootstrap", {}, headers["Authorization"])
        self.assertEqual(boot["bootType"], 1)
        self.assert_refused_then_reboot(bootstrap.OPEN_ON_MAIN_TEXT,
                                        "/api/user/login", {"loginId": legacy})
        self.assert_refused_then_reboot(bootstrap.OPEN_ON_MAIN_TEXT, "/api/user/top", {},
                                        headers["Authorization"])

    def test_guest_gets_local_notices(self):
        provision, _ = self.game("/api/game/provision")
        notices = provision["tosVersions"]
        self.assertEqual([entry["type"] for entry in notices], [1, 2])
        for route, entry, text in zip(("terms", "privacy"), notices,
                                      ("新しいアカウントが作成されます", "ローカル環境"), strict=True):
            with urlopen(f"{self.url}/web/tos/{route}/?version={entry['version']}", timeout=5) as response:
                self.assertEqual(response.headers.get_content_type(), "text/html")
                self.assertIn(text, response.read().decode("utf-8"))
        with patch.object(net, "LAN_HOST", None):
            main_provision, _ = self.game("/api/game/provision")
        captured = bootstrap._response_for_base("/api/game/provision")[0]
        self.assertEqual(main_provision, msgpack.unpackb(captured, raw=False))

    def test_guest_endpoints_and_denied_routes(self):
        room, _ = self.game("/api/custom-match/create", {})
        self.assertEqual(room["prizmRoom"]["tcpAddress"], "127.0.0.1:7888")
        self.assertEqual(room["prizmRoom"]["udpAddress"], "127.0.0.1:7943")
        info, _ = self.game("/api/match/dgs-info", {})
        self.assertEqual((info["gameServer"]["host"], info["gameServer"]["port"]),
                         ("127.0.0.1", net.BATTLE_PORT))
        self.assertIn("matchFixedData", info)
        with patch.object(net, "LAN_HOST", None):
            main, _ = self.game("/api/match/dgs-info", {})
        self.assertEqual(main["gameServer"]["host"], net.MUMU_HOST)
        for route in ("/web/contact", "/web/savedata/api/select-slot", "/api/custom-match/local-start"):
            with self.subTest(route=route), self.assertRaises(HTTPError) as error:
                urlopen(self.url + route, timeout=5)
            self.assertEqual(error.exception.code, 403)
        with patch.object(net, "LAN_PEERS", {}):
            self.assert_refused_then_reboot(bootstrap.NOT_LOGGED_IN_TEXT, "/api/user/top", {})
        sd.select_slot(self.guest["id"])
        self.assert_refused_then_reboot(bootstrap.OPEN_ON_MAIN_TEXT, "/api/user/top", {})
        # Anything outside the game API still gets a plain HTTP error.
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/web/notice", timeout=5)
        self.assertEqual(error.exception.code, 409)

    def test_guest_custom_room_uses_the_dashboard_identity(self):
        created, _ = self.game("/api/custom-match/create", {})
        info, _ = self.game("/api/custom-match/info")
        room = created["prizmRoom"]
        ticket = room["tcpToken"]
        self.assertTrue(guest_prizm.accepts(ticket, bootstrap.ACCOUNT_TOKEN))
        self.assertFalse(guest_prizm.accepts(ticket, "different-key"))
        encoded = ticket.split(".")[1]
        payload = json.loads(urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        encoded = payload["props"]
        props = json.loads(urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        match = info["customMatch"]
        self.assertEqual(props["userId"], self.peer_id)
        self.assertEqual(match["players"][0]["user"]["userId"], self.peer_id)
        self.assertEqual(room["roomId"], match["customMatchId"])
        self.assertEqual(props["customMatchId"], match["customMatchId"])
        self.assertRegex(match["customMatchCode"], r"^[0-9]{6}$")


if __name__ == "__main__":
    unittest.main()
