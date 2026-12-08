import io
from pathlib import Path
import struct
import unittest
import zipfile

import patch_zh_text

SPLIT = Path(__file__).resolve().parents[1] / "data" / "apk" / "split_UnityDataAssetPack.apk"


def _string(text):
    data = text.encode("utf-8")
    return struct.pack("<I", len(data)) + data + b"\0" * (-len(data) % 4)


def _object(name, *fields):
    """Raw MonoBehaviour: m_GameObject, m_Enabled, m_Script, m_Name, then fields."""
    head = b"\1" * patch_zh_text.NAME_OFFSET
    return head + _string(name) + b"".join(fields)


class RawStringTest(unittest.TestCase):
    def test_finds_strings_but_not_the_name(self):
        raw = _object("ボタン", struct.pack("<i", 7), _string("とじる"), _string("OK"),
                      _string("詳細設定"), struct.pack("<f", 1.5))
        self.assertEqual([text for _, _, text in patch_zh_text.strings(raw)], ["とじる", "詳細設定"])

    def test_skips_fields_that_only_look_like_strings(self):
        bad = struct.pack("<I", 8) + "ア".encode() + b"\x0c\0\0\0" + b"\0" * 1
        raw = _object("", bad + b"\0" * (-len(bad) % 4))
        self.assertEqual(patch_zh_text.strings(raw), [])

    def test_replace_keeps_alignment_and_other_bytes(self):
        tail = struct.pack("<iif", 3, -1, 2.0)
        raw = _object("名前", _string("とじる"), struct.pack("<i", 42), _string("フレームレート設定"), tail)
        new, count = patch_zh_text.replace(raw, {"とじる": "關閉了啊", "フレームレート設定": "幀率", "名前": "x"})
        self.assertEqual(count, 2)
        self.assertEqual(new, _object("名前", _string("關閉了啊"), struct.pack("<i", 42), _string("幀率"), tail))
        self.assertEqual(patch_zh_text.replace(raw, {}), (raw, 0))


class BuildTest(unittest.TestCase):
    def test_checks_returned_translations(self):
        originals = {"あと{0}日", "とじる", "<b>注意</b>"}
        found, problems = patch_zh_text.build(
            {"あと{0}日": "還剩{0}天", "とじる": "", "<b>注意</b>": "注意", "ない": "無"}, originals)
        self.assertEqual(found, {"あと{0}日": "還剩{0}天"})
        self.assertEqual(len(problems), 2)


@unittest.skipUnless(SPLIT.is_file(), "needs data/apk/split_UnityDataAssetPack.apk")
class RealSplitTest(unittest.TestCase):
    NAME = patch_zh_text.DATA + "17dc3f0e53cd4fb42b0b4f44d4fcab70"

    def test_translates_one_label_and_nothing_else(self):
        archive = zipfile.ZipFile(SPLIT)
        mapping = {"フレームレート設定": "幀率設定"}
        replacements = patch_zh_text.translate(archive, mapping, log=lambda *_: None)
        self.assertIn(self.NAME, replacements)
        before = {obj.path_id: obj.get_raw_data() for obj in patch_zh_text._objects(archive.read(self.NAME))[1]}
        after = {obj.path_id: obj.get_raw_data() for obj in patch_zh_text._objects(replacements[self.NAME])[1]}
        self.assertEqual(before.keys(), after.keys())
        changed = [key for key in before if before[key] != after[key]]
        self.assertEqual(len(changed), 1)
        texts = [text for _, _, text in patch_zh_text.strings(after[changed[0]])]
        self.assertIn("幀率設定", texts)
        self.assertNotIn("フレームレート設定", texts)


if __name__ == "__main__":
    unittest.main()
