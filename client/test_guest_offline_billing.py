from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "guest_re"))
import build  # noqa: E402

SOURCE = Path(__file__).resolve().parent / "guest_re"


def metadata(*literals):
    """A minimal il2cpp metadata image: header, literal table, literal data."""
    table = 0x100
    data = table + 8 * len(literals)
    entries, blob = b"", b""
    for literal in literals:
        entries += struct.pack("<II", len(literal), len(blob))
        blob += literal
    header = struct.pack("<6I", 0xFAB11BAF, 31, table, len(entries), data, len(blob))
    return header + bytes(table - len(header)) + entries + blob


class RedirectBillingHelperTest(unittest.TestCase):
    def test_points_the_one_literal_at_offline_helper(self):
        image = metadata(b"jp.colopl.libs", b"billing.BillingHelper", b"billing.ResourceManager")
        patched = build.redirect_billing_helper(image)
        self.assertEqual(len(patched), len(image))
        self.assertIn(b"billing.OfflineHelper", patched)
        self.assertNotIn(b"billing.BillingHelper", patched)
        self.assertIn(b"billing.ResourceManager", patched)

    def test_refuses_missing_or_repeated_literal(self):
        for image in (metadata(b"jp.colopl.libs"),
                      metadata(b"billing.BillingHelper", b"billing.BillingHelper")):
            with self.assertRaises(ValueError):
                build.redirect_billing_helper(image)

    def test_ignores_matching_bytes_outside_literals(self):
        image = metadata(b"other") + b"billing.BillingHelper"
        with self.assertRaises(ValueError):
            build.redirect_billing_helper(image)

    def test_refuses_unknown_metadata(self):
        with self.assertRaises(ValueError):
            build.redirect_billing_helper(b"\0" * 0x200)


class OfflineHelperSourceTest(unittest.TestCase):
    """The Java class must match the literal and keep the game's static API."""

    def test_class_name_matches_literal(self):
        java = (SOURCE / "OfflineHelper.java").read_text(encoding="utf-8")
        self.assertIn("package jp.colopl.libs.billing;", java)
        self.assertIn("public final class OfflineHelper", java)
        self.assertEqual(build.OFFLINE_BILLING_LITERAL, b"billing.OfflineHelper")

    def test_keeps_billing_helper_api(self):
        java = (SOURCE / "OfflineHelper.java").read_text(encoding="utf-8")
        for method in ("Init(Activity", "IsServiceConnected()", "CheckPending()", "CheckInventory(boolean",
                       "GetProductNameById(String", "GetPurchaseType()", "QueryProductDetails(List",
                       "StartBilling(String", "ConsumePurchase(String", "destroy()", "resetRunning()"):
            self.assertIn("public static", java.split(method)[0].rsplit("\n", 1)[-1], method)

    def test_pending_check_finishes_the_billing_context(self):
        java = (SOURCE / "OfflineHelper.java").read_text(encoding="utf-8")
        pending = java.split("public static void CheckPending()")[1].split("public static")[0]
        self.assertIn("onCheckedPending(false, true)", pending)
        self.assertIn("onFinished()", pending)


if __name__ == "__main__":
    unittest.main()
