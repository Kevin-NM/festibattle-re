#!/usr/bin/env python3
"""Same-length in-place patches of title-menu labels inside STORED zip entries.

1. TitleUI_MenuDialogUI prefab (34f4...): お問い合わせ -> セーブデータ
2. Baked outgame text table (2d30...): the value of key TitleMenuInquiry

Both replacements are 18 UTF-8 bytes, so lengths, padding, offsets and the zip
layout stay identical; only the CRC-32 values are rewritten. Android does not
re-verify APK signatures at process start, so this works on a rooted emulator.
"""
import struct
import sys
import zipfile
import zlib

SRC = "お問い合わせ".encode("utf-8")
DST = "セーブデータ".encode("utf-8")
assert len(SRC) == len(DST) == 18

# (entry name, mode) -- mode 'first' or ('after', marker)
PATCHES = [
    ("assets/bin/Data/34f444783daf1d54eba300a5f742bae8", "first"),
    ("assets/bin/Data/2d3042958b1284c5f9ffb46300a9c025", ("after", b"TitleMenuInquiry")),
]


def find_central(data, eocd, name):
    cd_off = struct.unpack_from("<I", data, eocd + 16)[0]
    p = cd_off
    while p < eocd and data[p:p + 4] == b"PK\x01\x02":
        nl = struct.unpack_from("<H", data, p + 28)[0]
        el = struct.unpack_from("<H", data, p + 30)[0]
        cl = struct.unpack_from("<H", data, p + 32)[0]
        if bytes(data[p + 46:p + 46 + nl]).decode("utf-8", "replace") == name:
            return p
        p += 46 + nl + el + cl
    raise SystemExit(f"central directory record not found: {name}")


def main(src_path, dst_path):
    data = bytearray(open(src_path, "rb").read())
    eocd = data.rfind(b"PK\x05\x06")
    assert eocd > 0

    with zipfile.ZipFile(src_path) as z:
        for name, mode in PATCHES:
            info = z.getinfo(name)
            assert info.compress_type == zipfile.ZIP_STORED, f"{name} not STORED"
            nl = struct.unpack_from("<H", data, info.header_offset + 26)[0]
            el = struct.unpack_from("<H", data, info.header_offset + 28)[0]
            off = info.header_offset + 30 + nl + el
            entry = data[off:off + info.file_size]

            if mode == "first":
                hits = entry.count(SRC)
                if hits != 1:
                    raise SystemExit(f"{name}: expected 1 occurrence, found {hits}")
                pos = entry.find(SRC)
            else:
                _, marker = mode
                key = entry.find(marker)
                if key < 0:
                    raise SystemExit(f"{name}: marker not found")
                pos = entry.find(SRC, key)
                if pos < 0:
                    raise SystemExit(f"{name}: no value after marker")
                # value must start right after the 4-byte length prefix
                vlen = struct.unpack_from("<I", entry, pos - 4)[0]
                assert vlen == 18, vlen

            data[off + pos:off + pos + 18] = DST
            crc = zlib.crc32(bytes(data[off:off + info.file_size])) & 0xFFFFFFFF
            struct.pack_into("<I", data, info.header_offset + 14, crc)
            struct.pack_into("<I", data, find_central(data, eocd, name) + 16, crc)
            print(f"{name}: patched at +{pos}, crc {crc:08x}")

    open(dst_path, "wb").write(data)

    with zipfile.ZipFile(dst_path) as z:
        bad = z.testzip()
        assert bad is None, f"zip CRC failure at {bad}"
        for name, _ in PATCHES:
            payload = z.read(name)
            assert DST in payload
    print("verified zip integrity")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
