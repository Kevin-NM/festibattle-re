#!/usr/bin/env python3
"""Turn a Guest RE build (build.py output) into one installable APK plus asset packs.

The split set needs an installer that takes several APKs (adb, SAI); this
makes a single APK that any Android installer accepts:

- base.apk with the native libraries of split_config.arm64_v8a.apk and the
  Unity data of split_UnityDataAssetPack.apk (about 350 MB), and the
  manifest's requiredSplitTypes cleared so Android installs it alone;
- the asset splits copied as packs/GuestCacheAssetsNN.zip, to be served over
  HTTPS (Cloudflare R2 ...). On first start the launcher downloads the packs
  it lacks from the address the server names (local_settings
  guest_asset_base) and checks them against the index inside the APK.

    python client/guest_re/one_apk.py <build output> <out folder> --build-tools <dir> --keystore <p12>

GUEST_RE_KS_PASS holds the keystore password, as for build.py.
"""

import argparse
import hashlib
from pathlib import Path
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ARM64_SPLIT = "split_config.arm64_v8a.apk"
UNITY_SPLIT = "split_UnityDataAssetPack.apk"
PACK_PREFIX = "split_GuestCacheAssets"
REQUIRED_SPLITS = 0x0101064E  # android:requiredSplitTypes


def _signature_file(name):
    return name == "META-INF/MANIFEST.MF" or (
        name.startswith("META-INF/") and name.endswith((".RSA", ".DSA", ".EC", ".SF")))


def clear_required_splits(manifest):
    """Binary AndroidManifest.xml with android:requiredSplitTypes set to an empty string.

    The value string is shortened in place (UTF-16 pool), so no offsets move.
    """
    if struct.unpack_from("<HH", manifest)[0] != 3:
        raise ValueError("not a binary Android XML file")
    pool_at = 8
    kind, header, size, count, styles, flags, start, _ = struct.unpack_from("<HH6I", manifest, pool_at)
    if kind != 1 or flags & 0x100:
        raise ValueError("expected a UTF-16 string pool")
    offsets = struct.unpack_from(f"<{count}I", manifest, pool_at + header)
    at = pool_at + size
    resource_ids = []
    if struct.unpack_from("<H", manifest, at)[0] == 0x0180:
        chunk = struct.unpack_from("<I", manifest, at + 4)[0]
        resource_ids = list(struct.unpack_from(f"<{(chunk - 8) // 4}I", manifest, at + 8))
    if REQUIRED_SPLITS not in resource_ids:
        return manifest  # nothing to clear
    name_index = resource_ids.index(REQUIRED_SPLITS)
    # The attribute's raw value is a string-pool index; find it on the manifest element.
    out = bytearray(manifest)
    cleared = 0
    while at < len(manifest):
        chunk_type, chunk_header, chunk_size = struct.unpack_from("<HHI", manifest, at)
        if chunk_type == 0x0102:  # start element
            attr_start, attr_size, attr_count = struct.unpack_from("<3H", manifest, at + 24)
            for index in range(attr_count):
                attr = at + 16 + attr_start + index * attr_size
                name = struct.unpack_from("<I", manifest, attr + 4)[0]
                if name == name_index:
                    value = struct.unpack_from("<I", manifest, attr + 8)[0]
                    text = pool_at + start + offsets[value]
                    length = struct.unpack_from("<H", manifest, text)[0]
                    struct.pack_into("<H", out, text, 0)
                    out[text + 2:text + 4 + 2 * length] = b"\0" * (2 + 2 * length)
                    cleared += 1
        at += chunk_size
    if cleared != 1:
        raise ValueError(f"expected one requiredSplitTypes attribute, found {cleared}")
    return bytes(out)


def merge(build, unsigned):
    """Write base + arm64 libraries + Unity data into one unsigned APK."""
    with ZipFile(build / "base.apk") as base, ZipFile(unsigned, "w") as target:
        names = set()
        for entry in base.infolist():
            if _signature_file(entry.filename):
                continue
            data = base.read(entry)
            if entry.filename == "AndroidManifest.xml":
                data = clear_required_splits(data)
            target.writestr(entry, data)
            names.add(entry.filename)
        for split, prefix in ((ARM64_SPLIT, "lib/"), (UNITY_SPLIT, "assets/")):
            with ZipFile(build / split) as source:
                for entry in source.infolist():
                    if not entry.filename.startswith(prefix):
                        continue
                    if entry.filename in names:
                        raise ValueError(f"{entry.filename} is in two APKs")
                    target.writestr(entry, source.read(entry))
                    names.add(entry.filename)


def copy_packs(build, packs):
    """Copy the asset splits as GuestCacheAssetsNN.zip; returns their SHA-256 by name."""
    packs.mkdir(parents=True, exist_ok=True)
    digests = {}
    for split in sorted(build.glob(f"{PACK_PREFIX}*.apk")):
        name = split.name[len("split_"):-len(".apk")] + ".zip"
        try:
            os.link(split, packs / name)  # same bytes: share them when the disk allows
        except OSError:
            shutil.copyfile(split, packs / name)
        digests[name] = hashlib.sha256((packs / name).read_bytes()).hexdigest()
    if not digests:
        raise ValueError("the build has no asset splits")
    return digests


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("build", type=Path, help="build.py output folder")
    parser.add_argument("output", type=Path, help="new folder for the APK and packs/")
    parser.add_argument("--build-tools", type=Path, required=True)
    parser.add_argument("--keystore", type=Path, required=True)
    parser.add_argument("--name", default="festibattle-guest.apk")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    for required in ("base.apk", ARM64_SPLIT, UNITY_SPLIT):
        if not (args.build / required).is_file():
            parser.error(f"{required} missing from the build")
    args.output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=args.output) as temp:
        unsigned, aligned = Path(temp) / "unsigned.apk", Path(temp) / "aligned.apk"
        merge(args.build, unsigned)
        signer = args.build_tools / "lib" / "apksigner.jar"
        subprocess.run([str(args.build_tools / "zipalign.exe"), "-P", "16", "-f", "4",
                        str(unsigned), str(aligned)], check=True)
        out = args.output / args.name
        subprocess.run(["java", "-jar", str(signer), "sign", "--ks", str(args.keystore),
                        "--ks-pass", "env:GUEST_RE_KS_PASS", "--ks-key-alias", "guest-re",
                        "--v4-signing-enabled", "false", "--out", str(out), str(aligned)], check=True)
        subprocess.run(["java", "-jar", str(signer), "verify", str(out)], check=True)
    packs = copy_packs(args.build, args.output / "packs")
    (args.output / "packs" / "SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, digest in sorted(packs.items())), encoding="ascii")
    print(f"{out} ({out.stat().st_size // (1 << 20)} MB) and {len(packs)} packs in {args.output / 'packs'}")


if __name__ == "__main__":
    sys.exit(main())
