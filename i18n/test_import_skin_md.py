import unittest

import import_skin_md as skin

DRAFT = """# 譯稿

| 種類 | 日文 | 繁中 |
|---|---|---|
| 服裝 | 夢見る少年 | 夢想的少年 |
| 服裝說明 | 一行目<br>二行目 | 第一行<br>第二行 |
| 配色 | 赤 | 紅 |
| 配色 | 青 |  |
"""


class DraftTest(unittest.TestCase):
    def test_rows_become_a_japanese_to_translation_map(self):
        found, problems = skin.read_draft(DRAFT)
        self.assertEqual(problems, [])
        self.assertEqual(found, {"夢見る少年": "夢想的少年", "一行目\n二行目": "第一行\n第二行", "赤": "紅"})

    def test_the_same_text_translated_twice_differently_is_reported(self):
        _, problems = skin.read_draft(DRAFT + "| 配色 | 赤 | 朱 |\n")
        self.assertEqual(len(problems), 1)


class JsonDraftTest(unittest.TestCase):
    def test_groups_are_flattened_and_blank_rows_skipped(self):
        found, problems = skin.read_json_draft(
            '{"共用": {"赤": "紅", "青": ""}, "1 ヒーロー": {"一行目\\n二行目": "第一行\\n第二行"}}')
        self.assertEqual(problems, [])
        self.assertEqual(found, {"赤": "紅", "一行目\n二行目": "第一行\n第二行"})


class BuildTest(unittest.TestCase):
    def test_every_field_with_a_translated_text_is_filled(self):
        translations, _ = skin.read_draft(DRAFT)
        skins = [{"id": 101, "name": "夢見る少年", "description": "一行目\r\n二行目",
                  "colors": [{"id": 10101, "name": "赤", "description": "未訳"},
                             {"id": 10102, "name": "青"}]}]
        tokens = [{"charaSkinId": 101, "name": "夢見る少年ジェム"}, {"charaSkinId": 102, "name": "別ジェム"}]
        skins_out, tokens_out, problems = skin.build(translations, skins, tokens)
        self.assertEqual(problems, [])
        row = skins_out["charaSkins"]["101"]
        self.assertEqual(sorted(row), ["colors.10101.name", "description", "name"])
        self.assertEqual(row["description"], {"source": "一行目\r\n二行目", "text": "第一行\r\n第二行"})
        self.assertEqual(tokens_out, {"charaSkinTokens": {
            "101": {"name": {"source": "夢見る少年ジェム", "text": "夢想的少年" + skin.GEM}}}})

    def test_markup_must_match_the_original(self):
        skins = [{"id": 1, "name": "<color=red>赤</color>", "colors": []}]
        _, _, problems = skin.build({"<color=red>赤</color>": "紅"}, skins, [])
        self.assertEqual(problems, ["1/name: markup differs from the original"])


if __name__ == "__main__":
    unittest.main()
