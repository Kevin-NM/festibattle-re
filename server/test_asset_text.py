import glob
import json
import os
import struct
import unittest

import local_data  # noqa: F401
import asset_text
import ui_text


def script(strings, rest=b"\x0a\x01\x00rest"):
    body = b"".join(b"\x0c" + struct.pack("<H", len(s.encode())) + s.encode() for s in strings)
    return b"\x01\x00\x0a" + struct.pack("<H", len(strings)) + body + rest


class ScenarioTableTest(unittest.TestCase):
    def test_round_trip_and_rewrite(self):
        raw = script(["App.Client.Scenario.TalkCommand", "おっす！", "Message"])
        strings, rest = asset_text.read_scenario(raw)
        self.assertEqual(strings[1], "おっす！")
        self.assertEqual(asset_text.write_scenario(strings, rest), raw)
        changed = asset_text.write_scenario(["App.Client.Scenario.TalkCommand", "嗨！你好", "Message"], rest)
        self.assertEqual(asset_text.read_scenario(changed), (
            ["App.Client.Scenario.TalkCommand", "嗨！你好", "Message"], rest))

    def test_rejects_other_data(self):
        with self.assertRaises(asset_text.AssetTextError):
            asset_text.read_scenario(b"\x00\x01\x02\x03\x04")
        with self.assertRaises(asset_text.AssetTextError):
            asset_text.read_scenario(script(["あ"])[:-5][:7])

    def test_handles_only_story_and_tutorial_bundles(self):
        self.assertTrue(asset_text.handles("scenario/data/001.ab"))
        self.assertTrue(asset_text.handles("tutorial/dialogdata/tutorial_hero_dialog.ab"))
        self.assertTrue(asset_text.handles("result/screen_root.ab"))
        self.assertTrue(asset_text.handles("ui/battleevent/battle_event_information_ui_001.ab"))
        self.assertFalse(asset_text.handles("ui/home/x.ab"))
        self.assertFalse(asset_text.handles("scenario/images/001.ab"))
        self.assertFalse(asset_text.handles("lang_ja/texts/ui/outgame.ab"))


def _bundle(stem):
    (path,) = glob.glob(os.path.join(ui_text.ASSETS_DIR, "a", stem + "_*.ab"))
    with open(path, "rb") as f:
        return f.read()


@local_data.needs_local_data
class RealBundleTest(unittest.TestCase):
    def test_story_bundle(self):
        data = _bundle("scenario/data/10003000")
        texts = asset_text.texts(data, "scenario/data/10003000.ab")
        self.assertTrue(texts and all(asset_text.JAPANESE.search(t) for t in texts))
        line = next(t for t in texts if "\n" in t)
        bundle, crc, count = asset_text.translate(data, "scenario/data/10003000.ab", {line: "測試台詞", "x": ""})
        self.assertEqual(count, 1)
        self.assertNotEqual(crc, 0)
        after = asset_text.texts(bundle, "scenario/data/10003000.ab")
        self.assertIn("測試台詞", after)
        self.assertNotIn(line, after)
        self.assertEqual(len(after), len(texts))

    def test_tutorial_bundle(self):
        path = "tutorial/dialogdata/tutorial_battlepass1_dialog.ab"
        data = _bundle(path[:-3])
        self.assertIn("バトルパスを進めよう", asset_text.texts(data, path))
        bundle, _, count = asset_text.translate(data, path, {"バトルパスを進めよう": "推進戰鬥通行證吧"})
        self.assertEqual(count, 1)
        unity = ui_text._unity()
        (obj,) = (o for o in unity.load(bundle).objects if o.type.name == "MonoBehaviour")
        tree = obj.read_typetree()
        self.assertEqual(tree["Title"], "推進戰鬥通行證吧")
        self.assertEqual(tree["m_Name"], "tutorial_battlepass1_dialog")

    def test_prefab_bundle(self):
        path = "result/screen_root.ab"
        data = _bundle(path[:-3])
        texts = asset_text.texts(data, path)
        self.assertIn("これ以上は降格しません", texts)
        bundle, _, count = asset_text.translate(data, path, {"これ以上は降格しません": "不會再繼續降級"})
        self.assertGreaterEqual(count, 1)
        after = asset_text.texts(bundle, path)
        self.assertIn("不會再繼續降級", after)
        self.assertNotIn("これ以上は降格しません", after)
        # Every other object of the prefab is byte for byte the same.
        unity = ui_text._unity()
        before = {o.path_id: o.get_raw_data() for o in unity.load(data).objects}
        changed = {o.path_id for o in unity.load(bundle).objects if o.get_raw_data() != before[o.path_id]}
        self.assertEqual(len(changed), count)

    def test_crc_matches_the_manifest(self):
        # Dialogs with images keep a .resS file; the CRC covers both files.
        import gacha_lib
        manifest_path = os.path.join(ui_text.ASSETS_DIR, "a", "__manifests",
                                     f"manifest_{gacha_lib.MANIFEST_HASH}.abbm")
        with open(manifest_path, "rb") as f:
            manifest = f.read()
        wanted = {"tutorial/dialogdata/tutorial_battlepass1_dialog.ab",
                  "tutorial/dialogdata/tutorial_sideways_dialog.ab"}
        for offset, path, _ in ui_text.manifest_records(manifest):
            if path not in wanted:
                continue
            wanted.discard(path)
            with self.subTest(path=path):
                _, crc, _ = struct.unpack_from("<16sIQ", manifest, offset + ui_text.RECORD_VERSION)
                original = ui_text._unity().load(_bundle(path[:-3]))
                self.assertEqual(asset_text.bundle_crc(original), crc)
                # The images survive translation unchanged.
                bundle, _, _ = asset_text.translate(_bundle(path[:-3]), path, {})
                resources = lambda b: {k: bytes(f.bytes) for k, f in b.file.files.items()
                                       if k.endswith(".resS")}
                self.assertEqual(resources(ui_text._unity().load(bundle)), resources(original))
        self.assertFalse(wanted)

    def test_stored_translations_match_the_bundles(self):
        root = ui_text.game_language.I18N_DIR
        for language in os.listdir(root):
            for logical, full in ui_text._translation_files(language).items():
                if not asset_text.handles(logical):
                    continue
                with self.subTest(file=full):
                    with open(full, encoding="utf-8") as f:
                        mapping = json.load(f)
                    known = set(asset_text.texts(_bundle(logical[:-3]), logical))
                    self.assertFalse(set(mapping) - known)


if __name__ == "__main__":
    unittest.main()
