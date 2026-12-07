"""Device settings: environment over settings.local.json over defaults."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import local_settings


class LocalSettingsTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "settings.local.json"

    def load(self, environ=None, stored=None):
        if stored is not None:
            self.path.write_text(json.dumps(stored), encoding="utf-8")
        return {key: value for key, (value, _) in local_settings.load(str(self.path), environ or {}).items()}

    def test_defaults_match_the_original_mumu_setup(self):
        values = self.load()
        self.assertEqual((values["main_serial"], values["guest_serial"], values["guest_host"]),
                         ("127.0.0.1:16416", "127.0.0.1:16384", "192.168.1.114"))

    def test_file_overrides_defaults_and_environment_overrides_file(self):
        stored = {"main_serial": "127.0.0.1:5555", "guest_host": "10.0.0.2"}
        self.assertEqual(self.load(stored=stored)["main_serial"], "127.0.0.1:5555")
        values = self.load({"DGS_SERIAL": "emulator-5554"})
        self.assertEqual((values["main_serial"], values["guest_host"]), ("emulator-5554", "10.0.0.2"))

    def test_older_variable_names_still_work_but_lose_to_new_ones(self):
        legacy = {"FESTIB_SERIAL": "old", "FESTIBATTLE_LAN_HOST": "10.0.0.3", "FESTIB_ADB": "adb-old"}
        values = self.load(legacy)
        self.assertEqual((values["main_serial"], values["guest_host"], values["adb"]),
                         ("old", "10.0.0.3", "adb-old"))
        self.assertEqual(self.load(dict(legacy, DGS_SERIAL="new"))["main_serial"], "new")

    def test_bad_file_is_reported(self):
        for stored in ([], {"main_serial": 5}, {"serial": "typo"}):
            with self.subTest(stored=stored), self.assertRaises(local_settings.SettingsError):
                self.load(stored=stored)
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(local_settings.SettingsError):
            local_settings.load(str(self.path), {})


if __name__ == "__main__":
    unittest.main()
