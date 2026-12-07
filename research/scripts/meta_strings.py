"""Dump identifier strings and string literals from an IL2CPP global-metadata.dat (v29-v31).

Usage: python -I meta_strings.py <global-metadata.dat> <out_dir>
Writes identifiers.txt (type/method/field/namespace names) and literals.txt (C# string literals).
"""
import struct
import sys
from pathlib import Path


def main(meta_path: str, out_dir: str) -> None:
    data = Path(meta_path).read_bytes()
    sanity, version = struct.unpack_from("<Ii", data, 0)
    if sanity != 0xFAB11BAF:
        raise SystemExit(f"bad sanity {sanity:#x} (encrypted metadata?)")
    (lit_off, lit_size, lit_data_off, lit_data_size, str_off, str_size) = struct.unpack_from("<6i", data, 8)
    print(f"version={version} literals={lit_size // 8} strings_bytes={str_size}")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Identifier string table: null-terminated UTF-8 strings.
    blob = data[str_off:str_off + str_size]
    idents = [s.decode("utf-8", "replace") for s in blob.split(b"\x00") if s]
    (out / "identifiers.txt").write_text("\n".join(idents), encoding="utf-8")

    # String literals: {uint32 length, int32 dataIndex} entries.
    lits = []
    for i in range(lit_size // 8):
        length, idx = struct.unpack_from("<Ii", data, lit_off + i * 8)
        raw = data[lit_data_off + idx: lit_data_off + idx + length]
        s = raw.decode("utf-8", "replace").replace("\r", "\\r").replace("\n", "\\n")
        lits.append(s)
    (out / "literals.txt").write_text("\n".join(lits), encoding="utf-8")
    print(f"identifiers={len(idents)} literals_written={len(lits)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
