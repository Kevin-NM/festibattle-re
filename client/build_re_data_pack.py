"""Build a private, offline RE data pack from a local assets directory."""

import argparse
import os
import struct
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import ZIP_STORED, ZipFile


PROJECT = Path(__file__).resolve().parents[1]
ABBM_HEADER = struct.Struct("<4sIHH6I")
ABBM_RECORD = struct.Struct("<II16sIQII")


def game_bundles(assets):
    manifests = sorted((assets / "a" / "__manifests").glob("manifest_*.abbm"))
    if len(manifests) != 1:
        raise ValueError("Expected one active manifest in assets/a/__manifests")
    (manifest,) = manifests
    data = manifest.read_bytes()
    magic, version, header_size, record_size, records_at, count, names_at, names_size, *_ = (
        ABBM_HEADER.unpack_from(data)
    )
    if (magic != b"ABBM" or version != 1 or header_size != ABBM_HEADER.size
            or record_size != ABBM_RECORD.size or records_at != header_size
            or names_at != records_at + count * record_size
            or names_at + names_size > len(data) or not count):
        raise ValueError(f"Unsupported asset manifest: {manifest.name}")

    yield manifest
    seen = set()
    names = data[names_at:names_at + names_size]
    for index in range(count):
        offset = records_at + index * record_size
        name_at, name_size, bundle_version, _, size, _, _ = ABBM_RECORD.unpack_from(data, offset)
        name = names[name_at:name_at + name_size].decode("utf-8")
        logical = PurePosixPath(name)
        if (name_at + name_size > names_size or logical.suffix != ".ab"
                or logical.is_absolute() or ".." in logical.parts
                or "\\" in name or ":" in name):
            raise ValueError(f"Invalid bundle path in manifest: {name!r}")
        bundle = assets / "a" / logical.with_name(f"{logical.stem}_{bundle_version.hex()}.ab")
        if bundle in seen:
            raise ValueError(f"Duplicate bundle in manifest: {bundle.relative_to(assets)}")
        seen.add(bundle)
        if bundle.stat().st_size != size:
            raise ValueError(f"Bundle size differs from manifest: {bundle.relative_to(assets)}")
        yield bundle


def data_files(assets, directory, pattern):
    files = sorted(
        path for path in (assets / directory).rglob(pattern)
        if path.is_file() and path.name != ".gitkeep"
    )
    if not files:
        raise ValueError(f"No data files under assets/{directory}")
    return files


def build(assets, output):
    if output.exists():
        raise FileExistsError(output)
    if output.is_relative_to(assets):
        raise ValueError("Choose an output path outside the assets directory")
    files = list(game_bundles(assets))
    files.extend(data_files(assets, "api/fixed-data/load", "*.msgpack"))
    files.extend(data_files(assets, "contents", "*"))

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".zip.tmp", delete=False) as temp:
        draft = Path(temp.name)
    try:
        with ZipFile(draft, "w", compression=ZIP_STORED) as archive:
            for path in files:
                archive.write(path, (Path("assets") / path.relative_to(assets)).as_posix())
        with ZipFile(draft) as archive:
            bad_file = archive.testzip()
            if bad_file:
                raise ValueError(f"ZIP integrity check failed: {bad_file}")
        if os.name == "nt":
            # Windows rename fails if another build already published this path.
            draft.rename(output)
        else:
            os.link(draft, output)
    finally:
        draft.unlink(missing_ok=True)
    return len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="ZIP output path")
    parser.add_argument("--assets", type=Path, default=PROJECT / "data" / "assets")
    args = parser.parse_args()
    output = args.output.resolve()
    try:
        count = build(args.assets.resolve(), output)
    except (OSError, ValueError, struct.error) as exc:
        parser.exit(1, f"RE data pack: {exc}\n")
    print(f"{output} ({count:,} files, {output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
