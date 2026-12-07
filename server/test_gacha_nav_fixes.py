"""Regression tests for the debug force file and the post-filter navigation."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import msgpack

import game_nav
from local_data import needs_local_data
import gacha_lib as gl
import savedata_lib as sd
import savedata_server as dashboard


@needs_local_data
class GachaForceFileTest(unittest.TestCase):
    def test_malformed_force_file_is_ignored_and_the_spin_still_succeeds(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))
        force = temp / "gacha_force.json"
        force.write_text("{not json", encoding="utf-8")
        sd.set_jewels(sd.DEFAULT_SLOT["id"], free=100000)
        product = gl.gacha_top()["gachaList"][0]["products"][0]
        with patch("traceback.print_exc"):
            result = gl.handle_spin(msgpack.packb({"gachaProductId": product["id"]}), msgpack)
        self.assertEqual(len(result["gachaRewards"]), product["spinCount"])
        self.assertFalse(force.exists())


class _InlineThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class GameNavTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.adb = temp / "adb.exe"
        self.adb.write_bytes(b"")

        def run(args, **kwargs):
            self.calls.append(args)
            return type("Done", (), {"stdout": "Physical size: 1080x1920\n", "returncode": 0})()

        self.enterContext(patch.object(game_nav.subprocess, "run", side_effect=run))
        self.enterContext(patch.object(game_nav.threading, "Thread", _InlineThread))
        self.enterContext(patch.object(game_nav, "_settle"))
        self.enterContext(patch.object(game_nav.time, "sleep"))

    def test_taps_only_the_configured_main_device(self):
        self.assertTrue(game_nav.refresh_gacha(str(self.adb), "127.0.0.1:16416", delay=0))
        self.assertTrue(self.calls)
        for args in self.calls:
            self.assertNotIn("devices", args)
            self.assertEqual(args[:3], [str(self.adb), "-s", "127.0.0.1:16416"])

    def test_skips_without_a_serial_or_adb(self):
        self.assertFalse(game_nav.refresh_gacha(str(self.adb), "", delay=0))
        with patch.object(game_nav.shutil, "which", return_value=None):
            self.assertFalse(game_nav.refresh_gacha("missing-adb.exe", "127.0.0.1:16416"))
        self.assertEqual(self.calls, [])

    @needs_local_data
    def test_dashboard_passes_its_adb_and_serial(self):
        with patch.object(game_nav, "refresh_gacha", return_value=True) as refresh, \
                patch("gacha_filter.save_filter", return_value={}):
            dashboard._gacha_filter_api({"query": "x", "navigate": "1"})
        refresh.assert_called_once_with(dashboard.ADB, dashboard.SERIAL)


if __name__ == "__main__":
    unittest.main()
