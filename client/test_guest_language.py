from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client" / "guest_re"))
sys.path.insert(0, str(ROOT / "server"))
import build  # noqa: E402
import game_language  # noqa: E402

LAUNCHER = ROOT / "client" / "guest_re" / "GuestSettingsActivity.java"


class LauncherLanguageTest(unittest.TestCase):
    def test_languages_match_the_server(self):
        java = LAUNCHER.read_text(encoding="utf-8")
        listed = re.search(r"static final String\[\] LANGUAGES = \{([^}]*)\}", java)[1]
        self.assertEqual(tuple(re.findall(r'"([^"]+)"', listed)), game_language.LANGUAGES)

    def test_registers_through_the_server_endpoint(self):
        java = LAUNCHER.read_text(encoding="utf-8")
        server = (ROOT / "server" / "bootstrap_server.py").read_text(encoding="utf-8")
        self.assertIn('openGameApi("/re/game-language?lang=" + gameLanguage)', java)
        self.assertIn('"/re/game-language"', server)

    def test_game_starts_only_after_the_language_is_set(self):
        java = LAUNCHER.read_text(encoding="utf-8")
        ready = java.split("GuestWebRoute.configure(")[1]
        self.assertLess(ready.index("registerLanguage(gameLanguage"), ready.index("startGame("))
        # The game itself starts only in startGame, after the language answer.
        self.assertEqual(java.count("startActivity(game)"), 1)
        self.assertIn("startActivity(game)", java.split("private void startGame(")[1].split("\n    }")[0])

    def test_switches_to_the_port_of_the_language(self):
        java = LAUNCHER.read_text(encoding="utf-8")
        self.assertIn('answer.optInt("port", serverPort)', java)
        switch = java.split("int gamePort = languagePort;")[1]
        # Another port: the game and its web pages move there before it starts.
        self.assertLess(switch.index('Os.setenv("FESTI_GUEST_PORT"'), switch.index("() -> startGame("))
        self.assertIn("GuestWebRoute.configure(target, targetPort", switch)
        self.assertIn("? GuestRelay.start(ipv4, gamePort, deviceKey()) : gamePort;", switch)


@unittest.skipUnless((ROOT / "data" / "apk" / "base.apk").is_file(), "needs data/apk/base.apk")
class LauncherLabelTest(unittest.TestCase):
    def test_launcher_icon_has_the_chinese_name(self):
        with ZipFile(ROOT / "data" / "apk" / "base.apk") as base:
            patched = build.manifest(base.read("AndroidManifest.xml"), True)
        label = build.LAUNCHER_LABEL.encode("utf-16le")
        self.assertEqual(patched.count(label), 1)
        self.assertNotIn("Guest RE".encode("utf-16le"), patched)

    def test_dtls_anchor_replaces_both_shipped_roots(self):
        ca = ROOT / "server" / "certs" / "guest_dtls_ca.crt"
        if not ca.is_file():
            self.skipTest("needs server/certs/guest_dtls_ca.crt")
        with ZipFile(ROOT / "data" / "apk" / "base.apk") as base:
            original = base.read(build.DTLS_METADATA)
        start, size = build.DTLS_TRUST_OFFSET, build.DTLS_TRUST_SLOT_SIZE
        patched = build.replace_dtls_anchor(original, ca.read_bytes())
        self.assertEqual(len(patched), len(original))
        self.assertEqual(patched[start:start + size], patched[start + size:start + 2 * size])
        self.assertEqual(patched[:start], original[:start])
        self.assertEqual(patched[start + 2 * size:], original[start + 2 * size:])


class EdgeToEdgeTest(unittest.TestCase):
    def test_form_stays_clear_of_the_system_bars(self):
        # Android 15 draws apps edge to edge; the form must not slide under the bars.
        java = LAUNCHER.read_text(encoding="utf-8")
        create = java.split("protected void onCreate(")[1].split("private void connect(")[0]
        self.assertIn("getActionBar().hide()", create)
        self.assertIn("setOnApplyWindowInsetsListener", create)
        self.assertIn("WindowInsets.Type.systemBars()", create)
        self.assertIn("setContentView(page)", create)


class TailscaleAddressTest(unittest.TestCase):
    def test_launcher_and_native_redirect_accept_the_same_ranges(self):
        # The launcher accepted 100.64.0.0/10 while the game's native redirect
        # refused it, so every game request failed on a Tailscale address.
        java = LAUNCHER.read_text(encoding="utf-8")
        native = (ROOT / "client" / "guest_re" / "guest_network.c").read_text(encoding="utf-8")
        self.assertIn("octets[0] == 100 && octets[1] >= 64 && octets[1] <= 127", java)
        self.assertIn("address[0] == 100 && 64 <= address[1] && address[1] <= 127", native)
        for first in ("10", "172", "192"):
            self.assertIn(f"octets[0] == {first}", java)
            self.assertIn(f"address[0] == {first}", native)


class DeviceRelayTest(unittest.TestCase):
    def test_relay_only_when_the_server_asks_and_preface_matches_the_server(self):
        java = LAUNCHER.read_text(encoding="utf-8")
        relay = (ROOT / "client" / "guest_re" / "GuestRelay.java").read_text(encoding="utf-8")
        native = (ROOT / "client" / "guest_re" / "guest_network.c").read_text(encoding="utf-8")
        self.assertIn('deviceRelay = answer.optBoolean("deviceRelay", false);', java)
        self.assertIn("GuestRelay.start(ipv4, gamePort, deviceKey())", java)
        self.assertIn('String target = deviceRelay ? "127.0.0.1" : ipv4;', java)
        # The native redirect must accept the relay's loopback address.
        self.assertIn("address[0] == 127", native)
        # The relay's preface is what the server parses.
        sys.path.insert(0, str(ROOT / "lobby"))
        sys.path.insert(0, str(ROOT / "server"))
        import lan_room_server
        self.assertIn('"FESTI-DEVICE " + deviceKey + "\\r\\n"', relay)
        sample = b"FESTI-DEVICE " + b"0" * 64 + b"\r\n"
        self.assertEqual(len(sample), lan_room_server.DEVICE_PREFACE_SIZE)
        self.assertTrue(lan_room_server.DEVICE_PREFACE.fullmatch(sample))


class OneApkTest(unittest.TestCase):
    def test_assets_come_before_the_language(self):
        java = LAUNCHER.read_text(encoding="utf-8")
        ready = java.split("GuestWebRoute.configure(")[1]
        self.assertLess(ready.index("prepareAssets()"), ready.index("registerLanguage(gameLanguage"))
        self.assertIn('openGameApi("/re/asset-url?pack=" + pack)', java)

    def test_downloads_only_packs_without_a_split(self):
        java = (ROOT / "client" / "guest_re" / "GuestAssets.java").read_text(encoding="utf-8")
        branch = java.split("String split = installed.get(pack[0]);")[1]
        self.assertLess(branch.index("unpack(split"), branch.index("source.packUrl(pack[0])"))
        # A downloaded pack is checked like a split before it counts as done.
        self.assertLess(branch.index("download(address,"), branch.index("unpack(download.toString()"))

    @unittest.skipUnless((ROOT / "data" / "apk" / "base.apk").is_file(), "needs data/apk/base.apk")
    def test_clears_required_split_types(self):
        sys.path.insert(0, str(ROOT / "client" / "guest_re"))
        import one_apk
        with ZipFile(ROOT / "data" / "apk" / "base.apk") as base:
            original = base.read("AndroidManifest.xml")
        cleared = one_apk.clear_required_splits(original)
        self.assertEqual(len(cleared), len(original))
        self.assertIn("base__abi,base__density".encode("utf-16le"), original)
        self.assertNotIn("base__abi,base__density".encode("utf-16le"), cleared)
        self.assertEqual(one_apk.clear_required_splits(cleared), cleared)


class RepackReplacementTest(unittest.TestCase):
    def test_replaces_named_entries_and_keeps_compression(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            split, unsigned = root / build.UNITY_DATA_SPLIT, root / "unsigned.apk"
            with ZipFile(split, "w") as archive:
                archive.writestr("assets/bin/Data/font", b"old font", ZIP_STORED)
                archive.writestr("assets/bin/Data/other", b"same", ZIP_STORED)
                archive.writestr("res/raw.txt", b"text" * 20, ZIP_DEFLATED)
            build.repack(split, unsigned, b"", root, b"", b"",
                         replacements={"assets/bin/Data/font": b"new font"})
            with ZipFile(unsigned) as archive:
                self.assertEqual(archive.read("assets/bin/Data/font"), b"new font")
                self.assertEqual(archive.read("assets/bin/Data/other"), b"same")
                self.assertEqual(archive.getinfo("assets/bin/Data/font").compress_type, ZIP_STORED)
                self.assertEqual(archive.getinfo("res/raw.txt").compress_type, ZIP_DEFLATED)


if __name__ == "__main__":
    unittest.main()
