from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from guest_re import asset_splits


class GuestAssetSplitsTest(unittest.TestCase):
    def test_signed_split_index_matches_cache_paths(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            assets, output = root / "assets", root / "output"
            output.mkdir()
            version = "a" * 32
            paths = [assets / "a" / "__manifests" / f"manifest_{version}.abbm",
                     assets / "a" / "__settings" / f"asset_bundle_builder_runtime_setting_{version}.ab",
                     assets / "a" / "characters" / f"example_{version}.ab"]
            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"test asset")

            template = asset_splits.ORIGINAL_SPLIT.encode("utf-16le")
            with patch.object(asset_splits, "game_bundles", return_value=iter(paths)), \
                 patch.object(asset_splits, "MAX_SPLIT_ENTRIES", 2):
                index = asset_splits.build_asset_splits(assets, template, root, output, shutil.copyfile)

            rows = [line.split("\t") for line in index.decode("ascii").splitlines()]
            self.assertEqual([row[2] for row in rows], ["2", "1"])
            entries = []
            for name, digest, count in rows:
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
                with ZipFile(output / f"split_{name}.apk") as split:
                    self.assertEqual(split.read("AndroidManifest.xml"), name.encode("utf-16le"))
                    split_entries = split.namelist()[1:]
                    self.assertEqual(len(split_entries), int(count))
                    self.assertIsNone(split.testzip())
                    entries.extend(split_entries)
            self.assertEqual(entries, [f"assets/guest-cache/__manifests/manifest.abbm.{version}",
                                       f"assets/guest-cache/__settings/asset_bundle_builder_runtime_setting.ab.{version}",
                                       f"assets/guest-cache/characters/example.ab.{version}"])

    def test_too_large_entry_stops_packaging(self):
        with TemporaryDirectory() as temporary:
            asset = Path(temporary) / "example.ab"
            asset.write_bytes(b"test")
            with patch.object(asset_splits, "MAX_SPLIT_BYTES", 32), self.assertRaises(ValueError):
                list(asset_splits.asset_groups([(asset, "assets/guest-cache/example.ab")]))


if __name__ == "__main__":
    unittest.main()
