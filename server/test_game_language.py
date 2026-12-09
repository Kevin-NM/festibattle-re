"""Game text language: per-client choice and translated fixed-data tables."""

from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import msgpack

import game_language as gl

ZH = "zh-TW"


def table(rows):
    return {"fixedDataList": {"charas": rows}}


def chara(row_id, name, description="説明\n二行目"):
    return {"id": row_id, "name": name, "profile": {"description": description, "voice": "声"}}


class LanguageTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        fixed = self.temp / "fixed"
        fixed.mkdir()
        self.enterContext(patch.object(gl, "STATE_PATH", str(self.temp / "game_language.json")))
        self.enterContext(patch.object(gl, "FIXED_DATA_DIR", str(fixed)))
        self.enterContext(patch.object(gl, "I18N_DIR", str(self.temp / "i18n")))
        self.enterContext(patch.dict(gl._CACHE, clear=True))
        self.enterContext(redirect_stdout(StringIO()))
        self.original = msgpack.packb(table([chara(1, "アイリス"), chara(2, "ノア")]),
                                      use_bin_type=True)
        (fixed / "101.msgpack").write_bytes(self.original)
        (fixed / "102.msgpack").write_bytes(msgpack.packb(table([]), use_bin_type=True))

    def translate(self, entries, data_type=101):
        path = self.temp / "i18n" / ZH / "fixed-data" / f"{data_type}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"charas": entries}, ensure_ascii=False), encoding="utf-8")
        return path


class ChoiceTest(LanguageTestCase):
    def test_everyone_starts_in_japanese(self):
        self.assertEqual(gl.language_for(True, "127.0.0.1"), "ja")
        self.assertEqual(gl.language_for(False, "192.168.1.50"), "ja")

    def test_main_and_lan_devices_choose_separately(self):
        gl.set_main_language(ZH)
        gl.set_peer_language("192.168.1.50", ZH)
        self.assertEqual(gl.language_for(True, "127.0.0.1"), ZH)
        self.assertEqual(gl.language_for(False, "192.168.1.50"), ZH)
        self.assertEqual(gl.language_for(False, "192.168.1.51"), "ja")
        gl.set_peer_language("192.168.1.50", "ja")
        self.assertEqual(gl.load_state()["peers"], {})

    def test_unknown_language_is_refused(self):
        with self.assertRaises(gl.LanguageError):
            gl.set_main_language("en")
        self.assertEqual(gl.main_language(), "ja")


class TranslationTest(LanguageTestCase):
    def test_translated_fields_replace_only_their_source(self):
        self.translate({"1": {"name": {"source": "アイリス", "text": "愛莉絲"},
                              "profile.description": {"source": "説明\n二行目",
                                                      "text": "說明\n第二行"}}})
        data = msgpack.unpackb(gl.localized_fixed_data(101, ZH), raw=False)
        iris, noah = data["fixedDataList"]["charas"]
        self.assertEqual(iris["name"], "愛莉絲")
        self.assertEqual(iris["profile"], {"description": "說明\n第二行", "voice": "声"})
        self.assertEqual(noah, chara(2, "ノア"))

    def test_list_elements_and_rows_without_id_are_found_by_their_id_field(self):
        data = {"fixedDataList": {
            "charaSkins": [{"id": 101, "name": "服", "colors": [
                {"id": 10101, "name": "赤"}, {"id": 10102, "name": "青"}]}],
            "charaSkinTokens": [{"charaSkinId": 101, "name": "服ジェム"}]}}
        skipped = gl.apply_translations(data, {
            "charaSkins": {"101": {"colors.10102.name": {"source": "青", "text": "藍"},
                                   "colors.10199.name": {"source": "緑", "text": "綠"}}},
            "charaSkinTokens": {"101": {"name": {"source": "服ジェム", "text": "服裝寶石"}}}})
        tables = data["fixedDataList"]
        self.assertEqual([c["name"] for c in tables["charaSkins"][0]["colors"]], ["赤", "藍"])
        self.assertEqual(tables["charaSkinTokens"][0]["name"], "服裝寶石")
        self.assertEqual(skipped, ["charaSkins/101/colors.10199.name: missing"])

    def test_changed_original_keeps_the_japanese_text(self):
        self.translate({"1": {"name": {"source": "旧アイリス", "text": "愛莉絲"}},
                        "9": {"name": {"source": "誰", "text": "誰"}}})
        data = msgpack.unpackb(gl.localized_fixed_data(101, ZH), raw=False)
        self.assertEqual(data["fixedDataList"]["charas"][0]["name"], "アイリス")

    def test_entry_without_text_is_an_error(self):
        self.translate({"1": {"name": {"source": "アイリス"}}})
        with self.assertRaises(gl.LanguageError):
            gl.localized_fixed_data(101, ZH)

    def test_japanese_and_untranslated_tables_use_the_original_file(self):
        self.translate({"1": {"name": {"source": "アイリス", "text": "愛莉絲"}}})
        self.assertIsNone(gl.localized_fixed_data(101, "ja"))
        self.assertIsNone(gl.localized_fixed_data(102, ZH))

    def test_edited_translation_is_picked_up(self):
        path = self.translate({"1": {"name": {"source": "アイリス", "text": "艾莉絲"}}})
        first = gl.localized_fixed_data(101, ZH)
        self.translate({"1": {"name": {"source": "アイリス", "text": "愛莉絲"}}})
        stamp = path.stat().st_mtime_ns + 1_000_000
        os.utime(path, ns=(stamp, stamp))
        second = gl.localized_fixed_data(101, ZH)
        self.assertNotEqual(first, second)
        self.assertIn("愛莉絲".encode(), second)


class CheckVersionTest(LanguageTestCase):
    def check_version(self):
        summaries = [{"type": kind, "hash": "x", "size": 1} for kind in (101, 102)]
        return msgpack.packb({"dataVersion": 1772416800, "dataSummaries": summaries},
                             use_bin_type=True)

    def test_translated_tables_get_their_own_hash_and_version(self):
        self.translate({"1": {"name": {"source": "アイリス", "text": "愛莉絲"}}})
        answer = msgpack.unpackb(gl.localize_check_version(self.check_version(), ZH), raw=False)
        translated, untouched = answer["dataSummaries"]
        body = gl.localized_fixed_data(101, ZH)
        self.assertEqual(translated["hash"], hashlib.sha256(body).hexdigest())
        self.assertEqual(translated["size"], len(body))
        self.assertEqual(untouched, {"type": 102, "hash": "x", "size": 1})
        self.assertGreater(answer["dataVersion"], 1772416800)
        self.assertLess(answer["dataVersion"], 1772416800 + 86402)

    def test_japanese_answer_is_unchanged(self):
        self.translate({"1": {"name": {"source": "アイリス", "text": "愛莉絲"}}})
        body = self.check_version()
        self.assertIs(gl.localize_check_version(body, "ja"), body)

    def test_language_without_translations_is_unchanged(self):
        body = self.check_version()
        self.assertEqual(gl.localize_check_version(body, ZH), body)


class FixedOverridesTest(LanguageTestCase):
    """fixed_overrides: collab heroes get their 3D model in the icon editor."""

    def write_charas(self, rows):
        path = Path(gl.FIXED_DATA_DIR) / "101.msgpack"
        path.write_bytes(msgpack.packb({"fixedDataList": {"charas": rows}}, use_bin_type=True))

    def test_collab_heroes_get_their_3d_model_in_every_language(self):
        collab = {"id": 39, "name": "リヴァイ", "category": 1, "canUseInUgc": True}
        hero = {"id": 1, "name": "アイリス", "category": 1, "canUseInUgc": True,
                "canUse3dModelInUgc": True}
        npc = {"id": 991, "name": "ドクター", "category": 3, "canUseInUgc": True}
        self.write_charas([collab, hero, npc])
        for language in ("ja", ZH):
            with self.subTest(language=language):
                body = gl.localized_fixed_data(101, language)
                rows = msgpack.unpackb(body, raw=False)["fixedDataList"]["charas"]
                self.assertEqual([row.get("canUse3dModelInUgc") for row in rows], [True, True, None])
                summaries = [{"type": 101, "hash": "x", "size": 1}, {"type": 102, "hash": "y", "size": 2}]
                answer = msgpack.unpackb(gl.localize_check_version(msgpack.packb(
                    {"dataVersion": 1772416800, "dataSummaries": summaries}, use_bin_type=True),
                    language), raw=False)
                self.assertEqual(answer["dataSummaries"][0]["hash"], hashlib.sha256(body).hexdigest())
                self.assertEqual(answer["dataSummaries"][1], {"type": 102, "hash": "y", "size": 2})
                self.assertGreater(answer["dataVersion"], 1772416800)

    def test_tables_without_collab_heroes_stay_the_original(self):
        self.write_charas([{"id": 1, "name": "アイリス", "category": 1, "canUseInUgc": True,
                            "canUse3dModelInUgc": True}])
        self.assertIsNone(gl.localized_fixed_data(101, "ja"))


if __name__ == "__main__":
    unittest.main()
