import hashlib
import json
import os
import struct
import tempfile
import unittest
from unittest import mock

import local_data  # noqa: E402
import ui_text


def table(name, pairs):
    return ui_text.write_table(b"\0" * ui_text.MONO_HEADER, name, pairs)


def manifest(paths):
    """A minimal ABBM: header, one record per path, then the name table."""
    names, records = b"", b""
    for path in paths:
        encoded = path.encode()
        records += ui_text.ABBM_RECORD.pack(len(names), len(encoded), bytes(16), 1, 10, 0, 0)
        names += encoded
    header_size = ui_text.ABBM_HEADER.size
    names_at = header_size + len(records)
    header = ui_text.ABBM_HEADER.pack(b"ABBM", 1, header_size, ui_text.ABBM_RECORD.size, header_size,
                                      len(paths), names_at, len(names), 0, 0)
    return header + records + names


class TextTableTest(unittest.TestCase):
    def test_round_trip_with_padding(self):
        raw = table("Outgame", [("Party", "パーティ"), ("A", ""), ("Long", "x" * 7)])
        header, name, pairs = ui_text.read_table(raw)
        self.assertEqual(name, "Outgame")
        self.assertEqual(pairs, [("Party", "パーティ"), ("A", ""), ("Long", "x" * 7)])
        self.assertEqual(ui_text.write_table(header, name, pairs), raw)

    def test_error_message_table_keeps_its_stamp_and_numeric_codes(self):
        stamp = struct.pack("<q", 1767951634)
        raw = ui_text.write_table(b"\0" * ui_text.MONO_HEADER + stamp, ui_text.ERROR_TABLE,
                                  [("101001", "失敗しました"), ("101002", "")])
        header, name, pairs = ui_text.read_table(raw)
        self.assertEqual(pairs, [("101001", "失敗しました"), ("101002", "")])
        self.assertEqual(header[ui_text.MONO_HEADER:], stamp)
        changed = ui_text.write_table(header, name, [("101001", "失敗"), ("101002", "")])
        self.assertEqual(ui_text.read_table(changed)[2], [("101001", "失敗"), ("101002", "")])

    def test_rejects_trailing_data(self):
        with self.assertRaises(ui_text.UiTextError):
            ui_text.read_table(table("T", [("k", "v")]) + b"\0\0\0\0")

    def test_translates_only_matching_sources(self):
        pairs, stale = ui_text.translate_pairs(
            [("Party", "パーティ"), ("Friend", "フレンド（新）"), ("Other", "その他")],
            {"Party": {"source": "パーティ", "text": "隊伍"},
             "Friend": {"source": "フレンド", "text": "好友"}})
        self.assertEqual(pairs, [("Party", "隊伍"), ("Friend", "フレンド（新）"), ("Other", "その他")])
        self.assertEqual(stale, ["Friend"])


class ManifestTest(unittest.TestCase):
    def test_cache_names(self):
        version = "0123456789abcdef0123456789abcdef"
        self.assertEqual(ui_text.cache_name(f"__manifests/manifest_{version}.abbm"),
                         f"__manifests/manifest.abbm.{version}")
        self.assertEqual(ui_text.cache_name(f"lang_ja/texts/ui/outgame_{version}.ab"),
                         f"lang_ja/texts/ui/outgame.ab.{version}")

    def test_patches_only_translated_text_records(self):
        data = manifest(["lang_ja/texts/ui/outgame.ab", "lang_ja/texts/ui/menu.ab", "chara/x.ab"])
        written = {}
        with tempfile.TemporaryDirectory() as assets, \
                mock.patch.object(ui_text, "translate_bundle", return_value=(b"new bundle", 77, ["Old"])):
            folder = os.path.join(assets, "a", "lang_ja", "texts", "ui")
            os.makedirs(folder)
            with open(os.path.join(folder, f"outgame_{bytes(16).hex()}.ab"), "wb") as f:
                f.write(b"old bundle")
            patched, stale = ui_text.build_manifest(
                data, assets, {"lang_ja/texts/ui/outgame.ab": {}}, written.__setitem__)
        version = hashlib.md5(b"new bundle").digest()
        self.assertEqual(list(written), [f"lang_ja/texts/ui/outgame_{version.hex()}.ab"])
        self.assertEqual(stale, {"lang_ja/texts/ui/outgame.ab": ["Old"]})
        records = ui_text.manifest_records(patched)
        self.assertEqual(records[0][2], version)
        self.assertEqual(struct.unpack_from("<IQ", patched, records[0][0] + 24), (77, len(b"new bundle")))
        self.assertEqual(patched[records[0][0] + 24 + 12:], data[records[0][0] + 24 + 12:])
        self.assertEqual(patched[:records[0][0] + 8], data[:records[0][0] + 8])

    def test_unknown_bundle_is_an_error(self):
        with self.assertRaises(ui_text.UiTextError):
            ui_text.build_manifest(manifest(["chara/x.ab"]), "unused",
                                   {"lang_ja/texts/ui/missing.ab": {}}, lambda *_: None)


class SyncDeviceTest(unittest.TestCase):
    def test_copies_only_files_that_differ(self):
        good, stale = "a" * 32, "b" * 32
        files = [{"cache": f"__manifests/manifest.abbm.{good}", "md5": good, "local": "m"},
                 {"cache": f"lang_ja/texts/ui/outgame.ab.{stale}", "md5": stale, "local": "b"}]
        commands, pushed, staged, on_device = [], [], [], {good}

        def shell(command):
            commands.append(command)
            if command.startswith("stat"):
                return "10055:1078\n"
            if command.startswith("cd '/cache' && find "):
                return "".join(f"{entry['md5']}  {entry['cache']}\n"
                               for entry in files if entry["md5"] in on_device)
            if command.startswith(f"cd '{ui_text.DEVICE_STAGING}'"):
                self.assertIn("chown 10055:1078", command)
                on_device.update(path.rsplit(".", 1)[1] for path in staged)
            return ""

        def push(local, remote):
            pushed.append(remote)
            for folder, _, names in os.walk(local):
                for name in names:
                    full = os.path.join(folder, name)
                    staged.append(os.path.relpath(full, local).replace(os.sep, "/"))
                    with open(full, encoding="utf-8") as f:
                        self.assertEqual(f.read(), "bundle b")

        with tempfile.TemporaryDirectory() as folder:
            for entry, text in zip(files, ("manifest", "bundle b")):
                entry["local"] = os.path.join(folder, entry["local"])
                with open(entry["local"], "w", encoding="utf-8") as f:
                    f.write(text)
            result = ui_text.sync_device(shell, push, "/cache", files)
        self.assertEqual(result, [files[1]["cache"]])
        self.assertEqual(pushed, [ui_text.DEVICE_STAGING])
        self.assertEqual(staged, [files[1]["cache"]])
        # A fixed number of device calls however many files change.
        self.assertEqual(len(commands), 5)
        self.assertEqual(ui_text.sync_device(shell, push, "/cache", files), [])

    def test_reports_a_failed_copy(self):
        entry = {"cache": "lang_ja/texts/ui/outgame.ab." + "b" * 32, "md5": "b" * 32}
        with tempfile.TemporaryDirectory() as folder:
            entry["local"] = os.path.join(folder, "b")
            open(entry["local"], "wb").close()
            with self.assertRaises(ui_text.UiTextError):
                ui_text.sync_device(lambda command: "1:1" if command.startswith("stat") else "",
                                    lambda *_: None, "/cache", [entry])

    def test_rejects_paths_outside_the_cache(self):
        with self.assertRaises(ui_text.UiTextError):
            ui_text.sync_device(lambda command: "1:1", lambda *_: None, "/cache",
                                [{"cache": "../../etc/hosts.ab." + "a" * 32, "md5": "", "local": ""}])

    def test_cache_path_rule(self):
        version = "." + "a" * 32
        for good in ("result/screen_root.ab", "ui/battleevent/battle_event_information_ui_001.ab",
                     "tutorial/dialogdata/tutorial_item_weargemfragment _dialog.ab"):
            self.assertTrue(ui_text.CACHE_PATH.fullmatch(good + version), good)
        for bad in ("tutorial/dialogdata/x'y.ab", "tutorial/dialogdata/ x.ab", "tutorial/dialogdata/x  y.ab",
                    "result/../../x.ab", "character/x.ab"):
            self.assertFalse(ui_text.CACHE_PATH.fullmatch(bad + version), bad)


@local_data.needs_local_data
class RealBundleTest(unittest.TestCase):
    def test_translated_outgame_bundle(self):
        import glob
        (path,) = glob.glob(os.path.join(ui_text.ASSETS_DIR, "a", "lang_ja", "texts", "ui", "outgame_*.ab"))
        with open(path, "rb") as f:
            original = f.read()
        version = os.path.basename(path)[len("outgame_"):-len(".ab")]
        bundle, crc, stale = ui_text.translate_bundle(original, {
            "Party": {"source": "パーティ", "text": "隊伍"},
            "Friend": {"source": "wrong", "text": "好友"}})
        self.assertEqual(stale, ["Friend"])
        unity = ui_text._unity()
        (obj,) = (o for o in unity.load(bundle).objects if o.type.name == "MonoBehaviour")
        pairs = dict(ui_text.read_table(obj.get_raw_data())[2])
        self.assertEqual(pairs["Party"], "隊伍")
        self.assertEqual(pairs["Friend"], "フレンド")
        # The CRC is computed like the manifest's: over the original it matches.
        import zlib
        (serialized,) = unity.load(original).file.files.values()
        with open(os.path.join(ui_text.ASSETS_DIR, "a", "__manifests",
                               f"manifest_{__import__('gacha_lib').MANIFEST_HASH}.abbm"), "rb") as f:
            data = f.read()
        record = next(r for r in ui_text.manifest_records(data) if r[1] == "lang_ja/texts/ui/outgame.ab")
        self.assertEqual(record[2].hex(), version)
        self.assertEqual(struct.unpack_from("<I", data, record[0] + 24)[0], zlib.crc32(serialized.reader.bytes))
        self.assertNotEqual(crc, 0)

    def test_stored_translations_match_the_bundles(self):
        root = os.path.join(ui_text.game_language.I18N_DIR)
        for language in os.listdir(root):
            for logical, full in ui_text._translation_files(language).items():
                if ui_text.asset_text.handles(logical):
                    continue   # checked in test_asset_text
                with self.subTest(file=full):
                    table_data = ui_text._load_translations(full)
                    import glob
                    stem = logical[:-len(".ab")]
                    (bundle,) = glob.glob(os.path.join(ui_text.ASSETS_DIR, "a", stem + "_*.ab"))
                    unity = ui_text._unity()
                    (obj,) = (o for o in unity.load(bundle).objects if o.type.name == "MonoBehaviour")
                    pairs = dict(ui_text.read_table(obj.get_raw_data())[2])
                    for key, entry in table_data.items():
                        self.assertEqual(pairs.get(key), entry["source"], key)


if __name__ == "__main__":
    unittest.main()
