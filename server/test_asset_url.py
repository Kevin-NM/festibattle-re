"""Pack download addresses: SigV4 presigning and the public fallback."""

import datetime
from types import SimpleNamespace
import unittest
import urllib.parse

import asset_url


class PresignTest(unittest.TestCase):
    def test_matches_the_aws_documented_example(self):
        # "Authenticating Requests: Using Query Parameters" (Amazon S3, SigV4).
        url = asset_url.presign(
            "https://examplebucket.s3.amazonaws.com/test.txt",
            "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            expires=86400, now=datetime.datetime(2013, 5, 24, tzinfo=datetime.timezone.utc),
            region="us-east-1")
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual(query["X-Amz-Signature"],
                         "aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")
        self.assertEqual(query["X-Amz-Credential"],
                         "AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request")
        self.assertTrue(url.startswith("https://examplebucket.s3.amazonaws.com/test.txt?"))

    def test_rejects_unusable_addresses(self):
        for url in ("http://bucket.example/a.zip", "https://bucket.example/a.zip?x=1", "https:///a"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                asset_url.presign(url, "id", "secret")
        with self.assertRaises(ValueError):
            asset_url.presign("https://bucket.example/a.zip", "id", "secret", expires=8 * 24 * 3600)


class PackUrlTest(unittest.TestCase):
    NOW = datetime.datetime(2026, 12, 8, 1, 2, 3, tzinfo=datetime.timezone.utc)

    def settings(self, base="https://acct.r2.cloudflarestorage.com/bucket/v1/", key_id="", secret=""):
        return SimpleNamespace(GUEST_ASSET_BASE=base, GUEST_ASSET_KEY_ID=key_id,
                               GUEST_ASSET_SECRET=secret)

    def test_private_bucket_gets_an_expiring_address(self):
        url = asset_url.pack_url("GuestCacheAssets07", self.settings(key_id="KEY", secret="SECRET"),
                                 now=self.NOW)
        parts = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(parts.query))
        self.assertEqual(parts.path, "/bucket/v1/GuestCacheAssets07.zip")
        self.assertEqual(query["X-Amz-Expires"], str(asset_url.EXPIRES))
        self.assertEqual(query["X-Amz-Credential"], "KEY/20261208/auto/s3/aws4_request")
        self.assertNotIn("SECRET", url)

    def test_public_folder_without_a_key(self):
        self.assertEqual(asset_url.pack_url("GuestCacheAssets01", self.settings("https://pub.example/x/")),
                         "https://pub.example/x/GuestCacheAssets01.zip")

    def test_unconfigured_and_bad_names(self):
        self.assertIsNone(asset_url.pack_url("GuestCacheAssets01", self.settings("")))
        for pack in ("", "GuestCacheAssets1", "../secret", "GuestCacheAssets01.zip"):
            with self.subTest(pack=pack), self.assertRaises(ValueError):
                asset_url.pack_url(pack, self.settings())


if __name__ == "__main__":
    unittest.main()
