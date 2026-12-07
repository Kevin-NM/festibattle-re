"""Package manifest-verified game bundles as Android install-time asset splits."""

import hashlib
from pathlib import Path
import re
import sys
from zipfile import ZIP_STORED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_re_data_pack import game_bundles


ENTRY_PREFIX = "assets/guest-cache/"
SPLIT_INDEX = "assets/guest-cache-index.tsv"
ORIGINAL_SPLIT = "UnityDataAssetPack"
MAX_SPLIT_BYTES = 512 * 1024 * 1024
MAX_SPLIT_ENTRIES = 16000
VERSIONED_NAME = re.compile(r"(.+)_([0-9a-f]{32})\.(ab|abbm)\Z")


def cache_entries(assets):
    bundles = list(game_bundles(assets))
    used = set(bundles)
    settings = sorted((assets / "a" / "__settings").glob("asset_bundle_builder_runtime_setting_*.ab"))
    if len(settings) != 1:
        raise ValueError("expected one runtime settings asset under assets/a/__settings")
    bundles.extend(path for path in settings if path not in used)
    for path in bundles:
        match = VERSIONED_NAME.fullmatch(path.name)
        if not match:
            raise ValueError(f"invalid versioned asset filename: {path.name}")
        stem, version, extension = match.groups()
        cache_path = path.relative_to(assets / "a").with_name(f"{stem}.{extension}.{version}")
        yield path, ENTRY_PREFIX + cache_path.as_posix()


def asset_groups(entries):
    group = []
    total = 0
    for path, entry in entries:
        size = path.stat().st_size + len(entry.encode("utf-8")) * 2 + 160
        if size > MAX_SPLIT_BYTES:
            raise ValueError(f"asset is too large for a Guest split: {entry}")
        if group and (total + size > MAX_SPLIT_BYTES or len(group) == MAX_SPLIT_ENTRIES):
            yield group
            group, total = [], 0
        group.append((path, entry))
        total += size
    if group:
        yield group


def build_asset_splits(assets, template, scratch, staged, sign_apk):
    unit = ORIGINAL_SPLIT.encode("utf-16le")
    if template.count(unit) != 1:
        raise ValueError("expected one install-time asset split name in the template manifest")
    index = []
    for number, group in enumerate(asset_groups(cache_entries(assets)), start=1):
        name = f"GuestCacheAssets{number:02}"
        if len(name) != len(ORIGINAL_SPLIT):
            raise ValueError("too many Guest APK splits")
        apk_manifest = template.replace(unit, name.encode("utf-16le"))
        draft = scratch / "asset-split.apk"
        digest = hashlib.sha256()
        with ZipFile(draft, "w", compression=ZIP_STORED, allowZip64=False) as archive:
            archive.writestr("AndroidManifest.xml", apk_manifest)
            for path, entry in group:
                archive.write(path, entry)
                info = archive.getinfo(entry)
                digest.update(f"{info.filename}\t{info.file_size}\t{info.CRC:08x}\n".encode("utf-8"))
        print(f"Building split_{name}.apk ({len(group):,} files)", flush=True)
        sign_apk(draft, staged / f"split_{name}.apk")
        index.append(f"{name}\t{digest.hexdigest()}\t{len(group)}\n")
    if not index:
        raise ValueError("no Guest assets to package")
    return "".join(index).encode("ascii")
