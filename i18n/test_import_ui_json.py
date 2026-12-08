import unittest

import import_ui_json as ui


class ImportTest(unittest.TestCase):
    ORIGINALS = {
        "Party": "パーティ",
        "Confirm": "{0}を<color=#ff366a>{1}個</color>消費します",
        "Lines": "一行目\r\n二行目",
        "Ruby": "<ruby=かんじ>漢字</ruby>です",
        "Lv": "Lv",
    }

    def test_valid_translations_keep_their_japanese_source(self):
        entries, problems = ui.build({
            "Party": "隊伍",
            "Confirm": "要消耗<color=#ff366a>{1}個</color>{0}",
            "Lines": "第一行\n第二行",
            "Ruby": "漢字",
            "Lv": "Lv",
        }, self.ORIGINALS)
        self.assertEqual(problems, [])
        self.assertEqual(entries["Party"], {"source": "パーティ", "text": "隊伍"})
        self.assertEqual(entries["Lines"]["text"], "第一行\r\n第二行")
        self.assertEqual(entries["Ruby"]["text"], "漢字")
        self.assertNotIn("Lv", entries)

    def test_broken_entries_are_rejected_one_by_one(self):
        entries, problems = ui.build({
            "Party": "隊伍",
            "Confirm": "要消耗{1}個{0}",
            "Missing": "?",
        }, self.ORIGINALS)
        self.assertEqual(list(entries), ["Party"])
        self.assertEqual(problems, ["Confirm: markup differs from the original", "Missing: no such key"])

    def test_placeholders_must_all_stay(self):
        self.assertEqual(ui.check("{0}を{1}個", "{0}"), "placeholders differ from the original")

    def test_file_name_is_the_bundle_path(self):
        self.assertEqual(ui.table_path("x/texts.ui.outgame.json"), "texts/ui/outgame")


if __name__ == "__main__":
    unittest.main()
