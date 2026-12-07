"""Install the Japanese local-ranking label in the CDN and Unity cache seed."""
from pathlib import Path
import struct
from tempfile import NamedTemporaryFile
from zlib import crc32

import UnityPy

from gacha_lib import MANIFEST_HASH


ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = Path("lang_ja/texts/ui")
VERSION = "9c7788ddd4b0dc8cd9641f0e168bec4f"
CDN = ROOT / "data/assets/a" / DIRECTORY / f"rank_{VERSION}.ab"
SEED = ROOT / "data/cache_seed" / DIRECTORY / f"rank.ab.{VERSION}"
MANIFEST = ROOT / "data/assets/a/__manifests" / f"manifest_{MANIFEST_HASH}.abbm"
MANIFEST_SEED = ROOT / "data/cache_seed/__manifests" / f"manifest.abbm.{MANIFEST_HASH}"
BACKUPS = ROOT / "work/local_ranking"
LABELS = (("ワールドランキング", "ローカルランキング"), ("ワールド", "ローカル"))


def replace_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        output.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def patch_bundle(data):
    UnityPy.config.FALLBACK_UNITY_VERSION = "2022.3.57f1"
    bundle = UnityPy.load(data)
    (table,) = (obj for obj in bundle.objects if obj.type.name == "MonoBehaviour")
    original = table.get_raw_data()
    changed = original
    for source, target in LABELS:
        source, target = source.encode(), target.encode()
        prefix = len(source).to_bytes(4, "little")
        if len(source) != len(target) or changed.count(prefix + source) != 1:
            raise ValueError("unexpected rank label serialization")
        changed = changed.replace(prefix + source, prefix + target, 1)
    table.set_raw_data(changed)
    result = bundle.file.save(packer="lz4")
    (verified,) = (obj.get_raw_data() for obj in UnityPy.load(result).objects
                   if obj.type.name == "MonoBehaviour")
    if verified != changed:
        raise ValueError("rank label bundle did not round-trip")
    return result


def manifest_record(bundle):
    # Rank is a single-file UnityFS bundle. Unity verifies the CRC of the
    # uncompressed serialized file, while ABBM stores the download size.
    (serialized,) = UnityPy.load(bundle).file.files.values()
    return bytes.fromhex(VERSION) + struct.pack("<IQ", crc32(serialized.reader.bytes), len(bundle))


def current_and_original(path):
    current = path.read_bytes()
    backup = BACKUPS / path.name
    return current, backup.read_bytes() if backup.is_file() else current


def main():
    current, original = current_and_original(CDN)
    current_manifest, original_manifest = current_and_original(MANIFEST)
    patched = patch_bundle(original)
    old_record = manifest_record(original)
    if not original_manifest.startswith(b"ABBM") or original_manifest.count(old_record) != 1:
        raise ValueError("rank CRC and size do not match the source manifest")
    new_record = manifest_record(patched)
    if (not current_manifest.startswith(b"ABBM")
            or current_manifest.count(old_record) + current_manifest.count(new_record) != 1):
        raise ValueError("unexpected rank record in the active manifest")
    patched_manifest = current_manifest.replace(old_record, new_record, 1)
    if current not in (original, patched):
        raise ValueError(f"unexpected version of {CDN}")
    for path, before in ((CDN, original), (MANIFEST, original_manifest)):
        if not (BACKUPS / path.name).exists():
            replace_file(BACKUPS / path.name, before)
    for path, desired in ((CDN, patched), (SEED, patched),
                          (MANIFEST, patched_manifest), (MANIFEST_SEED, patched_manifest)):
        if not path.exists() or path.read_bytes() != desired:
            replace_file(path, desired)
    print(f"Verified rank label bundle and ABBM record: {new_record.hex()}")


if __name__ == "__main__":
    main()
