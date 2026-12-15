"""Exercise both HTTPS and native Prizm TLS listeners with isolated saves."""

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from contextlib import ExitStack, redirect_stdout
from http.client import HTTPConnection, HTTPSConnection
from io import StringIO
import json
from pathlib import Path
import socket
import ssl
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import msgpack

from local_room_lobby import CREATE, INFO, JOIN_BY_CODE, JOIN_CREATED, LEAVE, LOOKUP, PLAYER_JOINED, PLAYER_LEFT
from local_room_lobby import CHANGE_READY, READY_CHANGED, RECONNECT
from test_local_room_lobby import Player, serving
import device_registry
import friend_lib
import gacha_lib
import lan_room_server
import network_config as net
import prizm_server
import savedata_lib as sd



_JAPANESE = patch("game_language.language_for", return_value="ja")


def setUpModule():
    # Replayed answers are compared with the Japanese originals, whatever
    # game text language this machine's Main emulator is set to.
    _JAPANESE.start()


def tearDownModule():
    # pytest does not run unittest module cleanups.
    _JAPANESE.stop()

class Relayed(HTTPSConnection):
    """A connection that starts like the Guest launcher's relay: the device
    key line, then TLS."""

    def __init__(self, port, device, context):
        super().__init__("127.0.0.1", port, timeout=10, context=context)
        self.device = device

    def connect(self):
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        raw.sendall(b"FESTI-DEVICE " + self.device + b"\r\n")
        self.sock = self._context.wrap_socket(raw, server_hostname="api.gvg.colopl.jp")


def relayed_request(port, device, context, path, body=None, auth=None):
    connection = Relayed(port, device, context)
    try:
        connection.request("GET" if body is None else "POST", path,
                           None if body is None else msgpack.packb(body),
                           {"Authorization": auth} if auth else {})
        response = connection.getresponse()
        return response.status, response.read(), response.getheader("Authorization")
    finally:
        connection.close()


class SharedLanRoomTest(unittest.TestCase):
    def test_guest_port_relays_devices(self):
        """Both MuMu instances reach the PC Guest port from one address; the
        relay key lets the NPC button's background login find each save."""
        with ExitStack() as stack:
            state = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.object(sd, "STATE_PATH", str(state / "slots.json")))
            stack.enter_context(patch.object(gacha_lib, "STATE_PATH", str(state / "gacha_state.json")))
            stack.enter_context(patch.object(device_registry, "REGISTRY_PATH", state / "devices.json"))
            stack.enter_context(patch.object(net, "LAN_HOST", None))
            stack.enter_context(patch.object(net, "LAN_PEERS", {}))
            peer_language = stack.enter_context(patch("game_language.set_peer_language"))
            main_language = stack.enter_context(patch("game_language.set_main_language"))
            stack.enter_context(redirect_stdout(StringIO()))
            first, second = sd.create_slot("First Guest"), sd.create_slot("Second Guest")
            args = SimpleNamespace(
                guest_host="127.0.0.1", guest_peer=None, guest_serial="guest-adb",
                guest_prizm_cert=prizm_server.CERT, guest_prizm_key=prizm_server.KEY,
                main_https=0, main_prizm=0, guest_https=0, guest_prizm=0,
                guest_artwork_port=None,
            )
            _, guest, *_ = [stack.enter_context(serving(listener))
                            for listener in lan_room_server.listeners(stack, args)]
            context = ssl.create_default_context()
            context.load_verify_locations(Path(prizm_server.CERT).parent / "apica.crt")
            context.check_hostname = False

            # The launcher's first request goes straight to the port.
            connection = HTTPSConnection("127.0.0.1", guest, timeout=10, context=context)
            try:
                connection.request("GET", "/re/game-language?lang=zh-TW")
                response = connection.getresponse()
                answer = json.loads(response.read())
            finally:
                connection.close()
            self.assertEqual(response.status, 200)
            self.assertTrue(answer["deviceRelay"])
            self.assertNotIn("port", answer)
            # One port serves every language, so the address still keeps it.
            peer_language.assert_called_once_with("127.0.0.1", "zh-TW")
            main_language.assert_not_called()

            accounts = lan_room_server.bootstrap.account_lib
            tokens = []
            for device, slot in ((b"a" * 64, first), (b"b" * 64, second)):
                status, _, auth = relayed_request(guest, device, context, "/api/user/login",
                                                  {"loginId": accounts.legacy_login_id(slot)})
                self.assertEqual(status, 200)
                status, _, background = relayed_request(guest, device, context,
                                                        "/api/user/login", {})
                self.assertEqual((status, background), (200, auth))
                tokens.append(auth)
            self.assertNotEqual(*tokens)
            # Without the relay the background login has no save to find.
            self.assertEqual(relayed_request(guest, b"c" * 64, context, "/api/user/login", {})[0], 400)

    def test_both_directions(self):
        with ExitStack() as stack:
            state = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.object(sd, "STATE_PATH", str(state / "slots.json")))
            stack.enter_context(patch.object(gacha_lib, "STATE_PATH", str(state / "gacha_state.json")))
            registry = state / "devices.json"
            stack.enter_context(patch.object(device_registry, "REGISTRY_PATH", registry))
            stack.enter_context(patch.object(net, "LAN_HOST", None))
            stack.enter_context(patch.object(net, "LAN_PEERS", {}))
            stack.enter_context(redirect_stdout(StringIO()))
            stack.enter_context(patch.object(lan_room_server.profile_lib, "IMAGE_DIR", state))
            artwork_file = state / ("a" * 64 + ".png")
            artwork_file.write_bytes(b"\x89PNG\r\n\x1a\n test artwork")
            guest = self.guest = sd.create_slot("Guest test")
            registry.write_text(json.dumps({
                "guest-adb": {"slotId": guest["id"], "playerId": friend_lib.public_id(guest)}
            }), encoding="utf-8")
            args = SimpleNamespace(
                guest_host="127.0.0.1", guest_peer=None, guest_serial="guest-adb",
                guest_prizm_cert=prizm_server.CERT, guest_prizm_key=prizm_server.KEY,
                main_https=0, main_prizm=0, guest_https=0, guest_prizm=0,
                guest_artwork_port=0,
            )
            ports = [stack.enter_context(serving(listener))
                     for listener in lan_room_server.listeners(stack, args)]
            self.assertTrue(lan_room_server.shared_room_running(ports[0]))
            self.assertFalse(lan_room_server.shared_room_running(ports[1]))
            self.exercise(*ports, artwork_file)

    def exercise(self, main_https, guest_https, main_prizm, guest_prizm, artwork, artwork_file):
        context = ssl.create_default_context()
        context.load_verify_locations(Path(prizm_server.CERT).parent / "apica.crt")
        context.load_verify_locations(prizm_server.CERT)
        context.check_hostname = False  # loopback addresses are ephemeral fixtures

        def api(port, method, path, body=None, auth=None):
            connection = HTTPSConnection("127.0.0.1", port, timeout=5, context=context)
            try:
                connection.request(method, path, None if body is None else msgpack.packb(body),
                                   {"Authorization": auth} if auth else {})
                response = connection.getresponse()
                return (response.status, msgpack.unpackb(response.read(), raw=False),
                        response.getheader("Authorization"))
            finally:
                connection.close()

        def connect(port, room, sockets):
            sock = sockets.enter_context(socket.create_connection(("127.0.0.1", port), timeout=5))
            tls = sockets.enter_context(context.wrap_socket(sock))
            return Player(tls, room["tcpToken"])

        origin = f"http://127.0.0.1:{artwork}/prd"
        main_provision = api(main_https, "GET", "/api/game/provision")[1]
        guest_provision = api(guest_https, "GET", "/api/game/provision")[1]
        self.assertNotEqual(main_provision["constValue"]["imageCdnBaseUrl"], origin)
        self.assertEqual(guest_provision["constValue"]["imageCdnBaseUrl"], origin)
        self.assertEqual(guest_provision["constValue"]["assetCdnBaseUrl"],
                         main_provision["constValue"]["assetCdnBaseUrl"])
        image = HTTPConnection("127.0.0.1", artwork, timeout=5)
        try:
            image.request("GET", f"/prd/ugc/local-profile/{artwork_file.name}?v=1")
            response = image.getresponse()
            self.assertEqual((response.status, response.getheader("Content-Type")), (200, "image/png"))
            self.assertEqual(response.read(), artwork_file.read_bytes())
            image.request("GET", "/api/game/provision")
            self.assertEqual(image.getresponse().status, 404)
        finally:
            image.close()

        main_auth = api(main_https, "POST", "/api/user/login", {})[2]
        guest_login = {"loginId": lan_room_server.bootstrap.account_lib.legacy_login_id(self.guest)}
        guest_auth = api(guest_https, "POST", "/api/user/login", guest_login)[2]
        self.assertTrue(main_auth and guest_auth)
        self.assertNotEqual(main_auth, guest_auth)
        # The token, not the port, says who is calling; unknown tokens get nothing.
        for port in (main_https, guest_https):
            self.assertEqual(api(port, "POST", CREATE, {}, "Bearer forged")[0], 401)
            self.assertEqual(api(port, "GET", RECONNECT, auth="Bearer forged")[0], 401)
        self.assertEqual(api(main_https, "POST", RECONNECT, {}, main_auth)[0], 405)
        self.assertEqual(api(main_https, "GET", RECONNECT, auth=main_auth)[0], 404)
        catalogue = msgpack.unpackb(lan_room_server.bootstrap.response_for(INFO, "127.0.0.1")[0], raw=False)
        self.assertGreaterEqual(len(catalogue["customMatchRuleSummaries"]), 49)
        endpoints = (("Main", main_https, main_prizm, main_auth),
                     ("Guest", guest_https, guest_prizm, guest_auth))
        for (host_label, host_http, host_tcp, host_auth), (_, join_http, join_tcp, join_auth) in (
                endpoints, endpoints[::-1]):
            with self.subTest(host=host_label), ExitStack() as sockets:
                status, created, _ = api(host_http, "POST", CREATE, {}, host_auth)
                self.assertEqual(status, 200)
                room = created["prizmRoom"]
                self.assertEqual(int(room["tcpAddress"].rsplit(":", 1)[1]), host_tcp)
                host = connect(host_tcp, room, sockets)
                host_id = host.hello()
                self.assertEqual(host.command(JOIN_CREATED, {})[3], 0)
                _, info, _ = api(host_http, "GET", INFO, auth=host_auth)
                code = info["customMatch"]["customMatchCode"]
                self.assertRegex(code, r"^[0-9]{6}$")
                for field in ("matchRuleTypeInfo", "customMatchRuleSummaries"):
                    self.assertEqual(info[field], catalogue[field])
                status, looked_up, _ = api(join_http, "POST", LOOKUP, {"code": code}, join_auth)
                self.assertEqual(status, 200)
                joining_room = looked_up["prizmRoom"]
                self.assertEqual(joining_room["roomId"], room["roomId"])
                self.assertEqual(int(joining_room["tcpAddress"].rsplit(":", 1)[1]), join_tcp)
                joiner = connect(join_tcp, joining_room, sockets)
                joiner_id = joiner.hello()
                self.assertNotEqual(host_id, joiner_id)
                joined = joiner.command(JOIN_BY_CODE, {2: code})
                self.assertEqual(joined[3], 0)
                identities = [entry[1][2] for entry in joined[1]]
                self.assertEqual(len(set(identities)), 2)
                self.assertEqual(host.notification(PLAYER_JOINED)[1][1][1], joiner_id)
                _, owner_info, _ = api(host_http, "GET", INFO, auth=host_auth)
                _, member_info, _ = api(join_http, "GET", INFO, auth=join_auth)
                self.assertEqual(owner_info, member_info)
                match = owner_info["customMatch"]
                self.assertEqual((match["customMatchId"], match["customMatchCode"]), (room["roomId"], code))
                self.assertEqual([row["user"]["userId"] for row in match["players"]], identities)
                self.assertEqual([row["isLeader"] for row in match["players"]], [True, False])
                for ready in (True, False):
                    self.assertEqual(joiner.command(CHANGE_READY, {1: ready}), {1: 0})
                    for player in (host, joiner):
                        entry = player.notification(READY_CHANGED)[1]
                        self.assertEqual((entry[1][1], entry[3]), (joiner_id, ready))
                self.assertEqual(joiner.command(LEAVE, {}), {1: 0})
                self.assertEqual(host.notification(PLAYER_LEFT)[1][1][1], joiner_id)
                self.assertEqual(host.command(LEAVE, {}), {1: 0})
                self.assertEqual(api(join_http, "POST", LOOKUP, {"code": code}, join_auth)[:2], (200, {}))


class StandaloneTest(unittest.TestCase):
    """--standalone: Guest RE only, one HTTPS port per game language, no Main."""

    def test_language_ports_and_no_main(self):
        with ExitStack() as stack:
            state = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.object(sd, "STATE_PATH", str(state / "slots.json")))
            stack.enter_context(patch.object(gacha_lib, "STATE_PATH", str(state / "gacha_state.json")))
            stack.enter_context(patch.object(device_registry, "REGISTRY_PATH", state / "devices.json"))
            stack.enter_context(patch.object(net, "LAN_HOST", None))
            stack.enter_context(patch.object(net, "LAN_PEERS", {}))
            stack.enter_context(patch.object(lan_room_server.bootstrap, "MAIN_DEVICE", True))
            stack.enter_context(redirect_stdout(StringIO()))
            other = sd.create_slot("Phone")
            args = SimpleNamespace(
                guest_host="127.0.0.1", bind_host="127.0.0.1",
                guest_prizm_cert=prizm_server.CERT, guest_prizm_key=prizm_server.KEY,
                guest_https=0, guest_prizm=0, guest_artwork_port=None,
            )
            listeners = lan_room_server.standalone_listeners(stack, args)
            self.assertFalse(lan_room_server.bootstrap.MAIN_DEVICE)
            ja, zh, *_ = [stack.enter_context(serving(listener)) for listener in listeners]
            context = ssl.create_default_context()
            context.load_verify_locations(Path(prizm_server.CERT).parent / "apica.crt")
            context.check_hostname = False

            def get(port, path, body=None, auth=None):
                connection = HTTPSConnection("127.0.0.1", port, timeout=10, context=context)
                try:
                    connection.request("GET" if body is None else "POST", path,
                                       None if body is None else msgpack.packb(body),
                                       {"Authorization": auth} if auth else {})
                    response = connection.getresponse()
                    return response.status, response.read(), response.getheader("Authorization")
                finally:
                    connection.close()

            # The launcher learns the port of each language.
            for port in (ja, zh):
                status, raw, _ = get(port, "/re/game-language?lang=zh-TW")
                self.assertEqual((status, json.loads(raw)["port"]), (200, zh))
            self.assertEqual(json.loads(get(zh, "/re/game-language?lang=ja")[1])["port"], ja)
            provision = [msgpack.unpackb(get(port, "/api/game/provision")[1], raw=False)["assetHash"]
                         for port in (ja, zh)]
            self.assertEqual(provision[0], gacha_lib.MANIFEST_HASH)
            self.assertNotEqual(provision[1], gacha_lib.MANIFEST_HASH)
            # Loopback is not the Main emulator: no token, no save.
            self.assertNotEqual(get(ja, "/api/user/top")[0], 200)
            # The one-APK Guest asks for each asset pack's address.
            settings = lan_room_server.bootstrap.local_settings
            with patch.object(settings, "GUEST_ASSET_BASE", ""):
                self.assertEqual(get(ja, "/re/asset-url?pack=GuestCacheAssets01")[0], 404)
            base = "https://acct.r2.example/bucket/v1/"
            with patch.multiple(settings, GUEST_ASSET_BASE=base, GUEST_ASSET_KEY_ID="KEY",
                                GUEST_ASSET_SECRET="SECRET"):
                self.assertEqual(get(ja, "/re/asset-url?pack=../x")[0], 400)
                status, raw, _ = get(zh, "/re/asset-url?pack=GuestCacheAssets02")
                url = json.loads(raw)["url"]
                self.assertEqual(status, 200)
                self.assertTrue(url.startswith(base + "GuestCacheAssets02.zip?X-Amz-Algorithm="))
                self.assertNotIn("SECRET", url)
            # Master data is shared: the game loads it without its token.
            version = msgpack.unpackb(get(zh, "/api/fixed-data/check-version")[1], raw=False)
            self.assertEqual(get(zh, f"/api/fixed-data/load?dataVersion={version['dataVersion']}"
                                     "&dataType=101")[0], 200)
            # Every save can log in, the Dashboard's selected one included.
            accounts = lan_room_server.bootstrap.account_lib
            logins = (sorted(accounts.main_login_ids())[0], accounts.legacy_login_id(other))
            for login in logins:
                status, _, auth = get(ja, "/api/user/login", {"loginId": login})
                self.assertEqual(status, 200, login)
                self.assertTrue(auth)

            # The Guest relay names the device before TLS, so the launcher's
            # background login (NPC button, no loginId) finds the same save.
            class Relayed(HTTPSConnection):
                def __init__(self, port, device):
                    super().__init__("127.0.0.1", port, timeout=10, context=context)
                    self.device = device

                def connect(self):
                    raw = socket.create_connection(("127.0.0.1", self.port), timeout=10)
                    raw.sendall(b"FESTI-DEVICE " + self.device + b"\r\n")
                    self.sock = context.wrap_socket(raw, server_hostname="api.gvg.colopl.jp")

            def relayed(port, device, path, body=None, auth=None):
                connection = Relayed(port, device)
                try:
                    connection.request("GET" if body is None else "POST", path,
                                       None if body is None else msgpack.packb(body),
                                       {"Authorization": auth} if auth else {})
                    response = connection.getresponse()
                    return response.status, response.read(), response.getheader("Authorization")
                finally:
                    connection.close()

            phone, idle, later = b"a" * 64, b"b" * 64, b"c" * 64
            self.assertTrue(json.loads(relayed(zh, phone, "/re/game-language?lang=zh-TW")[1])
                            ["deviceRelay"])
            status, _, auth = relayed(ja, phone, "/api/user/login",
                                      {"loginId": accounts.legacy_login_id(other)})
            self.assertEqual(status, 200)
            status, _, background = relayed(zh, phone, "/api/user/login", {})
            self.assertEqual((status, background), (200, auth))
            # An unknown device, or no relay at all, still needs a loginId.
            self.assertEqual(relayed(ja, idle, "/api/user/login", {})[0], 400)
            self.assertEqual(get(ja, "/api/user/login", {})[0], 400)
            # A device that only used its session token is known too.
            self.assertEqual(relayed(ja, later, "/api/user/top", auth=auth)[0], 200)
            self.assertEqual(relayed(ja, later, "/api/user/login", {})[2], auth)
            # A malformed preface gets no TLS at all.
            with self.assertRaises((ssl.SSLError, OSError)):
                relayed(ja, b"z" * 64, "/re/game-language?lang=ja")
