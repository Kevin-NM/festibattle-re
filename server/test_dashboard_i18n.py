"""The dashboard page has the same text in zh-TW and ja-JP, server errors included."""

import json
from pathlib import Path
import re
import unittest

import account_presets
import gacha_filter

HERE = Path(__file__).resolve().parent
PAGE = (HERE / "dashboard_page.html").read_text(encoding="utf-8")
LANGS = ("zh-TW", "ja-JP")


def page_text():
    block = re.search(r'<script type="application/json" id="i18n">(.*?)</script>', PAGE, re.S)
    return json.loads(block.group(1))


def server_messages():
    """Fixed error texts the dashboard API can send back to the page."""
    sources = [HERE / name for name in ("savedata_server.py", "device_registry.py", "savedata_lib.py")]
    found = set()
    for source in sources:
        text = source.read_text(encoding="utf-8")
        found.update(re.findall(r'"error": "([^"{}%]+)"', text))
        found.update(re.findall(r'raise ValueError\("([^"{}%]+)"\)', text))
        found.update(re.findall(r'return \{\}, "([^"]+)"', text))
        found.update(re.findall(r'_trusted\([^,]+, "([^"]+)"\)', text))
        found.update(re.findall(r'def _trusted\(self, method, message="([^"]+)"\)', text))
        found.update(re.findall(r'BadRequest\(400, "([^"]+)"\)', text))
    found.discard("not found")
    return found


class DashboardTextTest(unittest.TestCase):
    def setUp(self):
        self.text = page_text()

    def test_both_languages_have_the_same_keys(self):
        zh, ja = (set(self.text[lang]) for lang in LANGS)
        self.assertEqual(zh - ja, set(), "missing in ja-JP")
        self.assertEqual(ja - zh, set(), "missing in zh-TW")

    def test_placeholders_match_between_languages(self):
        for key, zh in self.text["zh-TW"].items():
            ja = self.text["ja-JP"][key]
            self.assertEqual(sorted(re.findall(r"\{(\w+)\}", zh)),
                             sorted(re.findall(r"\{(\w+)\}", ja)), key)

    def test_every_key_the_page_uses_exists(self):
        used = set(re.findall(r'data-i18n(?:-html|-ph)?="([^"]+)"', PAGE))
        used.update(re.findall(r"\bt\('([^']+)'[,)]", PAGE))
        used.update(f"preset.{preset}" for preset in account_presets.LABELS)
        used.update(f"device.status.{status}"
                    for status in ("device", "offline", "unauthorized", "unknown"))
        self.assertEqual(used - set(self.text["zh-TW"]), set())

    def test_gacha_series_have_names_in_both_languages(self):
        for key in gacha_filter.GROUP_LABELS:
            self.assertIn(f"group.{key}", self.text["zh-TW"])

    def test_server_errors_are_translated(self):
        known = {message for row in self.text["server"] for message in row}
        messages = server_messages()
        self.assertGreater(len(messages), 20)
        self.assertEqual(messages - known, set())
        for row in self.text["server"]:
            self.assertGreaterEqual(len(row), 2, row)

    def test_server_patterns_cover_messages_with_values(self):
        patterns = [re.compile(row[0]) for row in self.text["serverPatterns"]]
        for sample in ("Legend 目前 RP 須至少為 6000", "請求內容不是有效的 JSON：Expecting value",
                       "adb shell am 失敗（127.0.0.1:16416）：exit 1"):
            self.assertTrue(any(p.match(sample) for p in patterns), sample)


if __name__ == "__main__":
    unittest.main()
