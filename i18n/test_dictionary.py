import unittest

import dictionary


class ImportTest(unittest.TestCase):
    def test_valid_entries_are_kept_and_broken_ones_reported(self):
        entries, problems = dictionary.build({
            "{chara}で勝利": "用{chara}獲勝",
            "{chara}と{chara}": "{chara}",
            "<color=red>赤</color>": "紅",
            "空": "",
            "{chara}": "{chara}",
            "一行\r\n二行": "第一行\n第二行",
        })
        self.assertEqual(entries, {"{chara}で勝利": "用{chara}獲勝", "一行\r\n二行": "第一行\r\n第二行"})
        self.assertEqual(len(problems), 2)


class PlayerTextTest(unittest.TestCase):
    def test_player_names_and_comments_are_not_exported(self):
        self.assertTrue(dictionary.is_player_text(("rankingUsers", "userName")))
        self.assertTrue(dictionary.is_player_text(("user", "name")))
        self.assertTrue(dictionary.is_player_text(("live", "broadcaster", "comment")))
        self.assertFalse(dictionary.is_player_text(("missionList", "missions", "mission", "description")))
        self.assertFalse(dictionary.is_player_text(("matchRuleList", "name")))


if __name__ == "__main__":
    unittest.main()
