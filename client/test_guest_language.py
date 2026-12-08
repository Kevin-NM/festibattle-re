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
        self.assertIn("GuestWebRoute.configure(ipv4, gamePort", switch)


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
