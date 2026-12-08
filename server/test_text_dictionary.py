"""Whole-text dictionary: exact texts, {chara} templates, game data and responses."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import msgpack

import bootstrap_server
import game_language as gl
import text_dictionary as td

ZH = "zh-TW"
NAMES = {"ルシファー": "路西法", "アーサー": "亞瑟"}


class DictionaryTest(unittest.TestCase):
    def setUp(self):
        self.words = td.Dictionary({
            "バトルを10回プレイする": "進行 10 場對戰",
            "{chara}で勝利する": "使用{chara}獲勝",
            "{chara}と{chara}のカード": "{chara}與{chara}的卡片",
        }, NAMES)

    def test_exact_text(self):
        self.assertEqual(self.words.translate("バトルを10回プレイする"), "進行 10 場對戰")
        self.assertIsNone(self.words.translate("バトルを11回プレイする"))

    def test_hero_names_come_back_translated_in_order(self):
        self.assertEqual(self.words.translate("ルシファーで勝利する"), "使用路西法獲勝")
        self.assertEqual(self.words.translate("アーサーとルシファーのカード"), "亞瑟與路西法的卡片")

    def test_names_inside_other_katakana_words_are_not_heroes(self):
        pattern = td.name_pattern(["エル", "ネコ", "ジン", "ネオ"])
        for word in ("ジュエル", "ネコムート", "エンジン", "ネオン", "ノエル", "ネコカン"):
            self.assertEqual(td.template(word, pattern), (word, []))
        self.assertEqual(td.template("エルで勝利", pattern), ("{chara}で勝利", ["エル"]))
        self.assertEqual(td.template("ネコ・ジン", pattern), ("{chara}・{chara}", ["ネコ", "ジン"]))

    def test_confirmed_entry_can_still_join_a_name_to_katakana(self):
        words = td.Dictionary({"{chara}ウェアメダル": "{chara}服裝獎章", "ジュ{chara}": ""}, NAMES)
        self.assertEqual(words.translate("アーサーウェアメダル"), "亞瑟服裝獎章")
        self.assertIsNone(td.Dictionary({}, {"エル": "艾爾"}).translate("ジュエル"))

    def test_template_needs_the_same_number_of_heroes(self):
        words = td.Dictionary({"{chara}で勝利する": "獲勝"}, NAMES)
        self.assertIsNone(words.translate("ルシファーで勝利する"))

    def test_apply_walks_nested_data_and_counts(self):
        data = {"a": ["ルシファーで勝利する", 3, {"b": "プレイヤー名"}], "c": "バトルを10回プレイする"}
        self.assertEqual(self.words.apply(data), 2)
        self.assertEqual(data, {"a": ["使用路西法獲勝", 3, {"b": "プレイヤー名"}], "c": "進行 10 場對戰"})


class FilesTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.i18n = self.temp / "i18n"
        (self.i18n / ZH / "dictionary").mkdir(parents=True)
        (self.i18n / ZH / "fixed-data").mkdir(parents=True)
        heroes = {"charas": {"1": {"name": {"source": "ルシファー", "text": "路西法"}}}}
        (self.i18n / ZH / "fixed-data" / "101.json").write_text(json.dumps(heroes), encoding="utf-8")

    def write(self, name, entries):
        (self.i18n / ZH / "dictionary" / name).write_text(json.dumps(entries), encoding="utf-8")


class LoadTest(FilesTestCase):
    def test_files_merge_and_blank_or_untranslated_entries_are_ignored(self):
        self.write("a.json", {"一": "壹", "二": ""})
        self.write("b.json", {"三": "三", "{chara}で": "用{chara}"})
        words = td.load(str(self.i18n), ZH)
        self.assertEqual(words.entries, {"一": "壹", "{chara}で": "用{chara}"})
        self.assertEqual(words.translate("ルシファーで"), "用路西法")

    def test_malformed_file_is_an_error(self):
        self.write("a.json", {"一": 1})
        with self.assertRaises(td.DictionaryError):
            td.load(str(self.i18n), ZH)


class GameLanguageTest(FilesTestCase):
    def setUp(self):
        super().setUp()
        fixed = self.temp / "fixed"
        fixed.mkdir()
        self.enterContext(patch.object(gl, "FIXED_DATA_DIR", str(fixed)))
        self.enterContext(patch.object(gl, "I18N_DIR", str(self.i18n)))
        self.enterContext(patch.dict(gl._CACHE, clear=True))
        self.enterContext(redirect_stdout(StringIO()))
        rows = [{"id": 1, "name": "ルシファーで勝利", "description": "未訳"}]
        (fixed / "208.msgpack").write_bytes(
            msgpack.packb({"fixedDataList": {"emblems": rows}}, use_bin_type=True))

    def test_table_without_field_translations_uses_the_dictionary(self):
        self.assertIsNone(gl.localized_fixed_data(208, ZH))
        self.write("a.json", {"{chara}で勝利": "用{chara}獲勝"})
        data = msgpack.unpackb(gl.localized_fixed_data(208, ZH), raw=False)
        self.assertEqual(data["fixedDataList"]["emblems"][0],
                         {"id": 1, "name": "用路西法獲勝", "description": "未訳"})

    def test_responses_are_translated_and_japanese_is_untouched(self):
        self.write("a.json", {"任務": "任務A"})
        body = msgpack.packb({"missions": [{"name": "任務", "count": 2}]}, use_bin_type=True)
        self.assertIs(gl.localize_response(body, gl.ORIGINAL), body)
        translated = msgpack.unpackb(gl.localize_response(body, ZH), raw=False)
        self.assertEqual(translated, {"missions": [{"name": "任務A", "count": 2}]})
        self.assertIs(gl.localize_response(b"\xc1", ZH), b"\xc1")

    def test_buffered_http_response_gets_a_new_length(self):
        self.write("a.json", {"任務": "任務的中文"})
        body = msgpack.packb({"name": "任務"}, use_bin_type=True)
        crlf = bytes((13, 10))
        head = crlf.join([b"HTTP/1.1 200 OK", b"Content-Type: application/msgpack",
                          b"Content-Length: " + str(len(body)).encode()])
        raw = head + crlf + crlf + body
        result = bootstrap_server.localize_raw_response(raw, ZH, "/api/mission/list")
        new_head, _, new_body = result.partition(crlf + crlf)
        self.assertEqual(msgpack.unpackb(new_body, raw=False), {"name": "任務的中文"})
        self.assertIn(b"Content-Length: " + str(len(new_body)).encode(), new_head)
        self.assertEqual(bootstrap_server.localize_raw_response(raw, ZH, "/api/fixed-data/208"), raw)


if __name__ == "__main__":
    unittest.main()
