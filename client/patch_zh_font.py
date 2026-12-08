#!/usr/bin/env python3
"""Add Traditional Chinese glyphs to the game font in split_UnityDataAssetPack.

The game draws text with TextMesh Pro: a static atlas of common Japanese
characters ("FOT-RodinNTLGPro-DB SDF_New"), then a dynamic fallback
("FOT-RodinNTLGPro-DB_SDF_FallBack") that renders any other character from the
Rodin font file at run time.  Rodin is a Japanese font: about 11% of common
Traditional Chinese characters (她, 絕, 跑, 您, 嗎 ...) are missing and show as
a box.  This tool:

1. Converts the Rodin font file to TrueType outlines and appends the CJK
   characters it lacks from a Traditional Chinese donor (Noto Sans TC, OFL,
   instanced at a weight close to Rodin DB).  Every glyph Rodin already has is
   kept, so Japanese text looks the same.
2. Turns on multi-atlas textures for the dynamic fallback, so it adds atlas
   pages instead of dropping characters once its single 512x512 page is full
   (Chinese text needs far more fallback characters than Japanese).

The split APK is rebuilt with the same entry order, compression and 4-byte
alignment; the APK signing block is copied as it was.  Like the earlier title
label patch, the result is meant to overwrite the installed split on a rooted
emulator, where Android does not re-verify the signature at app start.

    python client/patch_zh_font.py data/apk/split_UnityDataAssetPack.apk work/zh_font/split_UnityDataAssetPack.apk
"""

import argparse
import io
from pathlib import Path
import struct
import sys
import warnings
import zipfile
import zlib

DATA = "assets/bin/Data/"
FONT_FILE = DATA + "3555491b4b783eb4e9db40f68ebc96d4"
FALLBACK_FILE = DATA + "f0a46d49037644c258054e26181d88a9"
FONT_NAME = "FOT-RodinNTLGPro-DB"
FALLBACK_NAME = b"FOT-RodinNTLGPro-DB_SDF_FallBack"
DONOR = Path(r"C:\Windows\Fonts\NotoSansTC-VF.ttf")
WEIGHT = 650
UNITY_VERSION = "2022.3.57f1"
# Characters taken from the donor when Rodin lacks them: CJK ideographs and
# the CJK punctuation, symbol, Bopomofo and full-width blocks.
RANGES = ((0x2000, 0x206F), (0x2E80, 0x2FDF), (0x3000, 0x303F), (0x3100, 0x312F),
          (0x31A0, 0x31BF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
          (0xFE10, 0xFE1F), (0xFE30, 0xFE4F), (0xFF00, 0xFFEF))
ALIGNMENT = 4
ANDROID_ALIGN_EXTRA = 0xD935


# ---------------------------------------------------------------- font merge

def _to_truetype(font):
    """Replace CFF outlines with quadratic TrueType outlines, in place."""
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable

    order = font.getGlyphOrder()
    glyph_set = font.getGlyphSet()
    glyf = newTable("glyf")
    glyf.glyphOrder = order
    glyf.glyphs = {}
    for name in order:
        pen = TTGlyphPen(None)
        glyph_set[name].draw(Cu2QuPen(pen, max_err=1.0, reverse_direction=True))
        glyf[name] = pen.glyph()
    font["loca"] = newTable("loca")
    font["glyf"] = glyf
    for tag in ("CFF ", "VORG"):
        if tag in font:
            del font[tag]
    maxp = font["maxp"]
    maxp.tableVersion = 0x00010000
    for field in ("maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs",
                  "maxStackElements", "maxSizeOfInstructions", "maxComponentElements",
                  "maxComponentDepth"):
        setattr(maxp, field, 0)
    maxp.maxZones = 1
    font["head"].glyphDataFormat = 0
    font["post"].formatType = 3.0
    font.sfntVersion = "\x00\x01\x00\x00"


def wanted(codepoint):
    return any(low <= codepoint <= high for low, high in RANGES)


def merge_font(rodin_bytes, donor_path=DONOR, weight=WEIGHT):
    """Rodin plus the donor's CJK characters Rodin lacks; returns (bytes, added)."""
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont

    rodin = TTFont(io.BytesIO(rodin_bytes), fontNumber=0)
    donor = TTFont(str(donor_path))
    if "fvar" in donor:
        from fontTools.varLib import instancer
        donor = instancer.instantiateVariableFont(donor, {"wght": weight})
    if rodin["head"].unitsPerEm != donor["head"].unitsPerEm:
        raise ValueError("donor font has a different units-per-em")
    _to_truetype(rodin)
    have = rodin.getBestCmap()
    donor_cmap = donor.getBestCmap()
    donor_glyphs = donor.getGlyphSet()
    added = sorted(cp for cp in donor_cmap if cp not in have and wanted(cp))
    order = rodin.getGlyphOrder()
    glyf, hmtx = rodin["glyf"], rodin["hmtx"]
    vmtx = rodin["vmtx"] if "vmtx" in rodin else None
    ascent = rodin["vhea"].ascent if "vhea" in rodin else 880
    unicode_tables = [table for table in rodin["cmap"].tables if table.isUnicode()]
    for codepoint in added:
        source = donor_cmap[codepoint]
        name = f"zh{codepoint:05X}"
        pen = TTGlyphPen(None)
        donor_glyphs[source].draw(pen)
        glyph = pen.glyph()
        glyph.recalcBounds(glyf)
        order.append(name)
        glyf[name] = glyph
        hmtx[name] = (donor["hmtx"][source][0], getattr(glyph, "xMin", 0))
        if vmtx is not None:
            vmtx[name] = (rodin["head"].unitsPerEm, ascent - getattr(glyph, "yMax", 0))
        for table in unicode_tables:
            if codepoint <= 0xFFFF or table.format in (12, 13):
                table.cmap[codepoint] = name
    rodin.setGlyphOrder(order)
    glyf.glyphOrder = order
    output = io.BytesIO()
    rodin.save(output)
    return output.getvalue(), added


# ------------------------------------------------------------- Unity assets

def _unity():
    import UnityPy
    UnityPy.config.FALLBACK_UNITY_VERSION = UNITY_VERSION
    warnings.filterwarnings("ignore", module="UnityPy")
    return UnityPy


def font_bytes(serialized):
    """The Rodin font file stored in the font's serialized file."""
    (font,) = (obj.read() for obj in _unity().load(serialized).objects if obj.type.name == "Font")
    if font.m_Name != FONT_NAME:
        raise ValueError(f"unexpected font {font.m_Name!r}")
    return bytes(font.m_FontData)


def replace_font(serialized, data):
    env = _unity().load(serialized)
    (obj,) = (obj for obj in env.objects if obj.type.name == "Font")
    font = obj.read()
    font.m_FontData = data
    font.save()
    (file,) = env.files.values()
    result = file.save()
    if font_bytes(result) != data:
        raise ValueError("font did not round-trip")
    return result


def multi_atlas_offset(raw):
    """Offset of m_IsMultiAtlasTexturesEnabled in the fallback TMP_FontAsset.

    Layout (TMP 3.x): MonoBehaviour header, m_Name, hashCode, material,
    materialHashCode, m_Version, m_SourceFontFileGUID, m_SourceFontFile,
    m_AtlasPopulationMode, m_FaceInfo, m_GlyphTable, m_CharacterTable,
    m_AtlasTextures, m_AtlasTextureIndex, then the flag.
    """
    def string(at):
        length = struct.unpack_from("<i", raw, at)[0]
        return raw[at + 4:at + 4 + length], at + 4 + (length + 3) // 4 * 4

    at = 28  # m_GameObject, m_Enabled, m_Script (PPtrs and a padded bool)
    name, at = string(at)
    if name != FALLBACK_NAME:
        raise ValueError(f"unexpected font asset {name!r}")
    at += 4 + 12 + 4          # hashCode, material, materialHashCode
    _, at = string(at)        # m_Version
    _, at = string(at)        # m_SourceFontFileGUID
    at += 12                  # m_SourceFontFile
    if struct.unpack_from("<i", raw, at)[0] != 1:
        raise ValueError("fallback font asset is not dynamic")
    at += 4
    at += 4                   # m_FaceInfo.m_FaceIndex
    _, at = string(at)        # m_FamilyName
    _, at = string(at)        # m_StyleName
    at += 4 * 18              # point size, scale, units per em, line height ... tab width
    count = struct.unpack_from("<i", raw, at)[0]
    at += 4 + count * 52      # m_GlyphTable
    count = struct.unpack_from("<i", raw, at)[0]
    at += 4 + count * 16      # m_CharacterTable
    count = struct.unpack_from("<i", raw, at)[0]
    at += 4 + count * 12      # m_AtlasTextures
    at += 4                   # m_AtlasTextureIndex
    if raw[at] not in (0, 1):
        raise ValueError("unexpected multi-atlas flag value")
    return at


def enable_multi_atlas(serialized):
    """Set the fallback font asset's multi-atlas flag; same length, in place."""
    (obj,) = (obj for obj in _unity().load(serialized).objects if obj.type.name == "MonoBehaviour")
    raw = obj.get_raw_data()
    at = multi_atlas_offset(raw)
    if serialized.count(raw) != 1:
        raise ValueError("font asset data is not unique in its file")
    start = serialized.index(raw) + at
    patched = bytearray(serialized)
    patched[start] = 1
    return bytes(patched)


# --------------------------------------------------------------------- zip

def _signing_block(data, central_directory):
    """Bytes of the APK Signing Block that ends at the central directory."""
    magic = b"APK Sig Block 42"
    if data[central_directory - 16:central_directory] != magic:
        return b""
    size = struct.unpack_from("<Q", data, central_directory - 24)[0]
    return data[central_directory - size - 8:central_directory]


def rebuild_zip(source, replacements):
    """Copy a zip, swapping the contents of some entries (written STORED).

    Entry order, compression and the APK signing block are kept; stored data
    starts on a 4-byte boundary, padded with Android's alignment extra field.
    """
    data = Path(source).read_bytes() if not isinstance(source, bytes) else source
    archive = zipfile.ZipFile(io.BytesIO(data))
    unknown = set(replacements) - set(archive.namelist())
    if unknown:
        raise KeyError(f"not in the archive: {sorted(unknown)}")
    eocd = data.rindex(b"PK\x05\x06")
    central_directory = struct.unpack_from("<I", data, eocd + 16)[0]
    out = bytearray()
    records = []
    for info in archive.infolist():
        name = info.filename.encode("utf-8") if info.flag_bits & 0x800 else info.filename.encode("cp437")
        if info.filename in replacements:
            payload = replacements[info.filename]
            method, crc, size = zipfile.ZIP_STORED, zlib.crc32(payload), len(payload)
            compressed = payload
        else:
            header = data[info.header_offset:info.header_offset + 30]
            name_length, extra_length = struct.unpack_from("<HH", header, 26)
            start = info.header_offset + 30 + name_length + extra_length
            compressed = data[start:start + info.compress_size]
            method, crc, size = info.compress_type, info.CRC, info.file_size
        flags = info.flag_bits & ~0x08
        offset = len(out)
        extra = b""
        if method == zipfile.ZIP_STORED:
            unaligned = offset + 30 + len(name)
            padding = -(unaligned + 6) % ALIGNMENT
            extra = struct.pack("<HHH", ANDROID_ALIGN_EXTRA, 2 + padding, ALIGNMENT) + b"\0" * padding
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, info.extract_version, flags, method,
                           *_dos_time(info), crc, len(compressed), size, len(name), len(extra))
        out += name + extra + compressed
        records.append((info, name, flags, method, crc, len(compressed), size, offset))
    out += _signing_block(data, central_directory)
    directory = len(out)
    for info, name, flags, method, crc, compressed_size, size, offset in records:
        out += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, info.create_version | (info.create_system << 8),
                           info.extract_version, flags, method, *_dos_time(info), crc, compressed_size,
                           size, len(name), 0, 0, 0, info.internal_attr, info.external_attr, offset)
        out += name
    out += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(records), len(records),
                       len(out) - directory, directory, 0)
    return bytes(out)


def _dos_time(info):
    year, month, day, hour, minute, second = info.date_time
    return ((hour << 11) | (minute << 5) | (second // 2),
            ((year - 1980) << 9) | (month << 5) | day)


# --------------------------------------------------------------------- main

def font_replacements(archive, donor=DONOR, weight=WEIGHT, log=print):
    """New contents of the two patched entries of an open split archive."""
    donor = Path(donor)
    if not donor.is_file():
        raise FileNotFoundError(f"donor font not found: {donor}")
    serialized = archive.read(FONT_FILE)
    log(f"Rodin font: {len(font_bytes(serialized)):,} bytes; merging {donor.name} at weight {weight}")
    merged, added = merge_font(font_bytes(serialized), donor, weight)
    log(f"Added {len(added):,} characters; font is now {len(merged):,} bytes")
    return {
        FONT_FILE: replace_font(serialized, merged),
        FALLBACK_FILE: enable_multi_atlas(archive.read(FALLBACK_FILE)),
    }


def patch_split(source, donor=DONOR, weight=WEIGHT, log=print):
    data = Path(source).read_bytes()
    replacements = font_replacements(zipfile.ZipFile(io.BytesIO(data)), donor, weight, log)
    result = rebuild_zip(data, replacements)
    verify(result, data, replacements)
    return result


def verify(result, original, replacements):
    patched, before = zipfile.ZipFile(io.BytesIO(result)), zipfile.ZipFile(io.BytesIO(original))
    if patched.testzip() is not None:
        raise ValueError("rebuilt zip has a bad entry")
    if patched.namelist() != before.namelist():
        raise ValueError("entry list changed")
    for info in patched.infolist():
        if info.compress_type == zipfile.ZIP_STORED:
            header = result[info.header_offset:info.header_offset + 30]
            name_length, extra_length = struct.unpack_from("<HH", header, 26)
            if (info.header_offset + 30 + name_length + extra_length) % ALIGNMENT:
                raise ValueError(f"{info.filename} is not aligned")
        expected = replacements.get(info.filename)
        if expected is None and info.CRC != before.getinfo(info.filename).CRC:
            raise ValueError(f"{info.filename} changed unexpectedly")
        if expected is not None and patched.read(info) != expected:
            raise ValueError(f"{info.filename} was not replaced")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("split", type=Path, help="split_UnityDataAssetPack.apk to patch")
    parser.add_argument("output", type=Path)
    parser.add_argument("--donor", type=Path, default=DONOR)
    parser.add_argument("--weight", type=float, default=WEIGHT)
    args = parser.parse_args()
    if not args.donor.is_file():
        sys.exit(f"donor font not found: {args.donor}")
    result = patch_split(args.split, args.donor, args.weight)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(result)
    print(f"Wrote {args.output} ({len(result):,} bytes)")


if __name__ == "__main__":
    main()
