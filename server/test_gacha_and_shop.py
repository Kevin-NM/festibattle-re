"""Gacha charges and pity, jewel purchases, and dashboard save-slot actions."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs

from http.client import HTTPConnection  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402
from tempfile import TemporaryDirectory  # noqa: E402
import unittest  # noqa: E402
from unittest.mock import patch  # noqa: E402

import msgpack  # noqa: E402

import bootstrap_server as bootstrap  # noqa: E402
import gacha_lib as gl  # noqa: E402
import savedata_lib as sd  # noqa: E402
import savedata_server as dashboard  # noqa: E402

NOAH = sd.DEFAULT_SLOT["id"]


class LocalStateTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))
        self.enterContext(patch("builtins.print"))

    def jewels(self, slot_id=NOAH):
        slot = next(s for s in sd.load_state()["slots"] if s["id"] == slot_id)
        return slot["overrides"].get("freeJewel"), slot["overrides"].get("paidJewel")


class GachaSpinTest(LocalStateTest):
    def product(self, cost_type, spin_count):
        for gacha in gl.gacha_top()["gachaList"]:
            for product in gacha["products"]:
                if (product.get("costType"), product.get("spinCount")) == (cost_type, spin_count) \
                        and product.get("costAmount"):
                    return product
        self.skipTest(f"no product with costType={cost_type} spinCount={spin_count}")

    def spin(self, product):
        body = msgpack.packb({"gachaProductId": product["id"]})
        return gl.handle_spin(body, msgpack)

    def test_free_jewel_ten_pull_charges_once_and_guarantees_three_star(self):
        product = self.product(gl.RT_JEWEL, 10)
        sd.set_jewels(NOAH, free=5000, paid=7)
        for spins in range(1, 6):
            result = self.spin(product)
            rewards = result["gachaRewards"]
            self.assertEqual(len(rewards), 10)
            self.assertTrue(any(r.get("rarity", 0) >= 3 for r in self.history()[-1]["rewards"]))
            self.assertEqual(self.jewels(), (5000 - spins * product["costAmount"], 7))
            jewel = result["commonData"]["userPersistentData"]["jewel"]
            self.assertEqual((jewel["free"], jewel["paid"]), self.jewels())
        self.assertEqual(len(self.history()), 5)

    def test_paid_jewel_pull_charges_paid_jewels_only(self):
        product = self.product(gl.RT_PAID_JEWEL, 1)
        sd.set_jewels(NOAH, free=300, paid=200)
        self.spin(product)
        self.assertEqual(self.jewels(), (300, 200 - product["costAmount"]))

    def test_pulled_items_reach_the_next_login(self):
        product = self.product(gl.RT_JEWEL, 10)
        sd.set_jewels(NOAH, free=5000, paid=0)
        self.spin(product)
        inventory = gl.slot_state(gl.load_state(), NOAH)
        profile = gl.apply_slot_profile(gl._unpack_file(gl.TOP_FILE), sd.get_active_slot(), inventory)
        owned_skins = {r["charaSkinId"] for r in profile["userPersistentData"]["charaSkins"]}
        self.assertTrue(set(map(int, inventory["charaSkins"])) <= owned_skins)

    def test_failed_item_save_refunds_the_charge(self):
        product = self.product(gl.RT_JEWEL, 10)
        sd.set_jewels(NOAH, free=5000, paid=7)
        charge = patch.object(sd, "set_jewels", wraps=sd.set_jewels)
        with patch.object(gl, "save_state", side_effect=PermissionError("locked")), charge as charged:
            with self.assertRaises(PermissionError):
                self.spin(product)
        charged.assert_called_once()  # the charge happened, then was refunded
        self.assertEqual(self.jewels(), (5000, 7))
        self.assertEqual(self.history(), [])

    def test_refund_restores_the_stored_overrides_exactly(self):
        sd.set_jewels(NOAH, free=40, paid=3)
        saved = sd.jewel_overrides(NOAH)
        sd.set_jewels(NOAH, free=1, paid=2)
        sd.restore_jewels(NOAH, saved)
        self.assertEqual(self.jewels(), (40, 3))
        # A slot that never stored a balance gets none back either.
        sd.restore_jewels(NOAH, {})
        self.assertEqual(self.jewels(), (None, None))

    def test_short_balance_is_refused_without_charge(self):
        product = self.product(gl.RT_JEWEL, 10)
        cost = product["costAmount"]
        sd.set_jewels(NOAH, free=cost - 2, paid=1)
        with self.assertRaises(gl.SpinRefused):
            self.spin(product)
        self.assertEqual(self.jewels(), (cost - 2, 1))
        self.assertEqual(self.history(), [])

        paid_product = self.product(gl.RT_PAID_JEWEL, 1)
        sd.set_jewels(NOAH, free=99999, paid=paid_product["costAmount"] - 1)
        with self.assertRaises(gl.SpinRefused):
            self.spin(paid_product)  # free jewels never pay for a paid-only pull
        self.assertEqual(self.history(), [])

    def test_free_jewel_cost_uses_paid_jewels_for_the_rest(self):
        product = self.product(gl.RT_JEWEL, 10)
        cost = product["costAmount"]
        sd.set_jewels(NOAH, free=cost - 30, paid=50)
        self.spin(product)
        self.assertEqual(self.jewels(), (0, 20))

    def test_unknown_product_is_refused(self):
        sd.set_jewels(NOAH, free=5000, paid=0)
        with self.assertRaises(gl.SpinRefused):
            gl.handle_spin(msgpack.packb({"gachaProductId": 987654321}), msgpack)
        self.assertEqual(self.jewels(), (5000, 0))

    def history(self):
        return gl.slot_state(gl.load_state(), NOAH)["history"]


class GameApiErrorTest(LocalStateTest):
    """Failed game API calls answer with an HTTP error, not an empty 200."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(bootstrap.traceback, "print_exc"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_port

    def post(self, path, payload):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", path, msgpack.packb(payload),
                     {"Content-Type": "application/msgpack"})
        response = conn.getresponse()
        response.read()
        return response.status

    def test_short_balance_spin_gets_409(self):
        sd.set_jewels(NOAH, free=0, paid=0)
        product = next(p for g in gl.gacha_top()["gachaList"] for p in g["products"]
                       if p.get("costType") == gl.RT_JEWEL and p.get("costAmount"))
        self.assertEqual(self.post("/api/gacha/spin", {"gachaProductId": product["id"]}), 409)
        self.assertEqual(self.jewels(), (0, 0))

    def test_failing_chara_route_gets_500(self):
        path = next(iter(bootstrap._CHARA_WRITE_ROUTES))
        failing = dict(bootstrap._CHARA_WRITE_ROUTES, **{path: lambda body: 1 / 0})
        with patch.object(bootstrap, "_CHARA_WRITE_ROUTES", failing):
            self.assertEqual(self.post(path, {}), 500)
        with patch.object(bootstrap, "chara_set_player", side_effect=KeyError("x")):
            self.assertEqual(self.post("/api/chara/set-player", {}), 500)


class PurchaseTest(LocalStateTest):
    def shop_product(self):
        products = [p for p in dashboard._load_shop() if int(p.get("jewelAmount") or 0)]
        if not products:
            self.skipTest("no jewel products in the captured shop list")
        return products[0]

    def test_android_deposit_credits_once_and_records_the_purchase(self):
        product = self.shop_product()
        before = self.jewels()
        receipt = json.dumps({"productId": product["productId"]})
        result = bootstrap.android_deposit(msgpack.packb({"receiptData": receipt}))
        self.assertEqual(result["paymentResult"], 101)
        paid = int(product.get("jewelAmount") or 0)
        free = int(product.get("bonusJewelAmount") or 0)
        self.assertEqual(self.jewels(), (before[0] + free, before[1] + paid))
        jewel = result["commonData"]["userPersistentData"]["jewel"]
        self.assertEqual((jewel["free"], jewel["paid"]), self.jewels())
        purchases = sd.get_active_slot()["purchases"]
        self.assertEqual([p["productId"] for p in purchases], [product["productId"]])

    def test_unknown_receipt_is_refused_without_credit(self):
        before = self.jewels()
        receipt = json.dumps({"productId": "not-a-product"})
        result = bootstrap.android_deposit(msgpack.packb({"receiptData": receipt}))
        self.assertEqual(result, {"paymentResult": 202})
        self.assertEqual(self.jewels(), before)

    def test_dashboard_buy_and_grant_add_to_the_balance(self):
        product = self.shop_product()
        before = self.jewels()
        status, result = dashboard.api_dispatch("/api/buy", {"productId": product["productId"]})
        self.assertEqual((status, result["ok"]), (200, True))
        status, result = dashboard.api_dispatch("/api/grant", {"free": "100", "paid": "0"})
        self.assertTrue(result["ok"])
        paid = int(product.get("jewelAmount") or 0)
        free = int(product.get("bonusJewelAmount") or 0)
        self.assertEqual(self.jewels(), (before[0] + free + 100, before[1] + paid))
        self.assertFalse(dashboard.api_dispatch("/api/grant", {"free": "x"})[1]["ok"])


class SlotActionTest(LocalStateTest):
    def test_create_select_and_delete(self):
        _, created = dashboard.api_dispatch("/api/create", {"label": "second"})
        slot_id = created["slot"]["id"]
        self.assertTrue(dashboard.api_dispatch("/api/select", {"id": slot_id})[1]["ok"])
        self.assertEqual(sd.get_active_slot()["id"], slot_id)
        self.assertFalse(dashboard.api_dispatch("/api/select", {"id": "missing"})[1]["ok"])

        # Deleting the active save falls back to the first one.
        self.assertTrue(dashboard.api_dispatch("/api/delete", {"id": slot_id})[1]["ok"])
        self.assertEqual(sd.get_active_slot()["id"], NOAH)
        # The original archive save can never be deleted.
        self.assertFalse(dashboard.api_dispatch("/api/delete", {"id": NOAH})[1]["ok"])
        self.assertEqual([s["id"] for s in sd.load_state()["slots"]], [NOAH])

    def test_update_rejects_invalid_extra_json(self):
        _, created = dashboard.api_dispatch("/api/create", {"label": "edit me"})
        slot_id = created["slot"]["id"]
        _, result = dashboard.api_dispatch("/api/update", {"id": slot_id, "extra": "[1, 2]"})
        self.assertFalse(result["ok"])
        _, result = dashboard.api_dispatch("/api/update", {"id": slot_id, "name": "Renamed",
                                                           "extra": '{"user": {"tutorialStep": 13}}'})
        self.assertTrue(result["ok"])
        slot = next(s for s in sd.load_state()["slots"] if s["id"] == slot_id)
        self.assertEqual(slot["overrides"]["name"], "Renamed")
        self.assertEqual(slot["overrides"]["extra"], {"user": {"tutorialStep": 13}})


if __name__ == "__main__":
    unittest.main()
