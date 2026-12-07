import io
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
import zipfile

import patch_zh_font


def _font(path, glyphs, cff):
    """A tiny font: glyphs maps codepoint -> square size."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    order = [".notdef"] + [f"g{codepoint:X}" for codepoint in glyphs]
    builder = FontBuilder(1000, isTTF=not cff)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({codepoint: f"g{codepoint:X}" for codepoint in glyphs})
    sizes = {".notdef": 100, **{f"g{codepoint:X}": size for codepoint, size in glyphs.items()}}
    drawn = {}
    for name, size in sizes.items():
        pen = T2CharStringPen(1000, None) if cff else TTGlyphPen(None)
        pen.moveTo((0, 0))
        pen.lineTo((0, size))
        pen.lineTo((size, size))
        pen.lineTo((size, 0))
        pen.closePath()
        drawn[name] = pen.getCharString() if cff else pen.glyph()
    if cff:
        builder.setupCFF("Test", {"FullName": "Test"}, drawn, {})
    else:
        builder.setupGlyf(drawn)
    builder.setupHorizontalMetrics({name: (1000, 0) for name in order})
    builder.setupHorizontalHeader(ascent=880, descent=-120)
    builder.setupNameTable({"familyName": "Test", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    builder.save(path)


class MergeFontTest(unittest.TestCase):
    def test_adds_missing_cjk_and_keeps_existing_outlines(self):
        from fontTools.ttLib import TTFont

        with TemporaryDirectory() as temporary:
            rodin, donor = Path(temporary) / "rodin.otf", Path(temporary) / "donor.ttf"
            _font(rodin, {0x41: 500, 0x65E5: 700}, cff=True)
            _font(donor, {0x41: 300, 0x65E5: 300, 0x7D55: 600, 0x1F600: 400}, cff=False)
            merged, added = patch_zh_font.merge_font(rodin.read_bytes(), donor)

        self.assertEqual(added, [0x7D55])  # outside RANGES (emoji) is not taken
        font = TTFont(io.BytesIO(merged))
        self.assertIn("glyf", font)
        self.assertNotIn("CFF ", font)
        cmap = font.getBestCmap()
        self.assertEqual(font["glyf"][cmap[0x65E5]].yMax, 700)
        self.assertEqual(font["glyf"][cmap[0x7D55]].yMax, 600)
        self.assertEqual(font["hmtx"][cmap[0x7D55]], (1000, 0))


class MultiAtlasTest(unittest.TestCase):
    @staticmethod
    def _string(value):
        return struct.pack("<i", len(value)) + value + b"\0" * (-len(value) % 4)

    def _asset(self, flag, mode=1):
        raw = b"\0" * 28 + self._string(patch_zh_font.FALLBACK_NAME)
        raw += b"\0" * 20 + self._string(b"1.1.0") + self._string(b"a" * 32) + b"\0" * 12
        raw += struct.pack("<ii", mode, 0) + self._string(b"Family") + self._string(b"DB")
        raw += b"\0" * 72
        raw += struct.pack("<i", 2) + b"\0" * 104 + struct.pack("<i", 1) + b"\0" * 16
        raw += struct.pack("<i", 1) + b"\0" * 12 + b"\0" * 4
        return raw + bytes([flag, 0, 0, 0]) + b"\0" * 32, len(raw)

    def test_finds_flag(self):
        raw, expected = self._asset(0)
        self.assertEqual(patch_zh_font.multi_atlas_offset(raw), expected)

    def test_rejects_static_asset(self):
        raw, _ = self._asset(0, mode=0)
        with self.assertRaises(ValueError):
            patch_zh_font.multi_atlas_offset(raw)


class RebuildZipTest(unittest.TestCase):
    def _apk(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"manifest" * 50, zipfile.ZIP_DEFLATED)
            archive.writestr("a", b"x" * 3, zipfile.ZIP_STORED)
            archive.writestr("b", b"y" * 10, zipfile.ZIP_STORED)
            archive.writestr("c", b"z" * 7, zipfile.ZIP_STORED)
        data = buffer.getvalue()
        eocd = data.rindex(b"PK\x05\x06")
        directory = struct.unpack_from("<I", data, eocd + 16)[0]
        payload = b"\x01\x02\x03\x04" * 5
        size = len(payload) + 8 + 16
        block = struct.pack("<Q", size) + payload + struct.pack("<Q", size) + b"APK Sig Block 42"
        eocd_record = bytearray(data[eocd:])
        struct.pack_into("<I", eocd_record, 16, directory + len(block))
        return data[:directory] + block + data[directory:eocd] + bytes(eocd_record), block

    def test_replaces_entry_keeps_rest_and_aligns(self):
        apk, block = self._apk()
        result = patch_zh_font.rebuild_zip(apk, {"b": b"replacement!"})
        patch_zh_font.verify(result, apk, {"b": b"replacement!"})
        archive = zipfile.ZipFile(io.BytesIO(result))
        self.assertEqual(archive.namelist(), ["AndroidManifest.xml", "a", "b", "c"])
        self.assertEqual(archive.read("b"), b"replacement!")
        self.assertEqual(archive.getinfo("AndroidManifest.xml").compress_type, zipfile.ZIP_DEFLATED)
        directory = struct.unpack_from("<I", result, result.rindex(b"PK\x05\x06") + 16)[0]
        self.assertEqual(result[directory - len(block):directory], block)

    def test_unknown_entry_is_an_error(self):
        apk, _ = self._apk()
        with self.assertRaises(KeyError):
            patch_zh_font.rebuild_zip(apk, {"missing": b""})


if __name__ == "__main__":
    unittest.main()
