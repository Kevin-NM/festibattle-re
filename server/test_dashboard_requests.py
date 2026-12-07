"""The dashboard API only accepts changes from its own page on this PC."""

from email.message import Message
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import gacha_lib as gl
import savedata_lib as sd
import savedata_server as dashboard


class DashboardRequestTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.slot = sd.create_slot("victim")

    def call(self, method, path, body=None, headers=None, host=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        data = json.dumps(body).encode() if body is not None else b""
        sent = {"Content-Type": "application/json", **(headers or {})} if body is not None else dict(headers or {})
        for key, value in sent.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        response = conn.getresponse()
        return response.status, json.loads(response.read() or b"{}")

    def slot_ids(self):
        return [s["id"] for s in sd.load_state()["slots"]]

    def test_get_cannot_change_state(self):
        status, _ = self.call("GET", f"/api/delete?id={self.slot['id']}")
        self.assertEqual(status, 405)
        self.assertEqual(self.call("GET", "/api/gacha_filter?query=x")[0], 405)
        self.assertIn(self.slot["id"], self.slot_ids())

    def test_reads_still_work_with_get(self):
        status, state = self.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn(self.slot["id"], [s["id"] for s in state["slots"]])

    def test_post_from_other_sites_or_hosts_is_refused(self):
        delete = {"id": self.slot["id"]}
        for headers, host in (
            ({"Origin": "http://evil.example"}, None),
            ({"Sec-Fetch-Site": "cross-site"}, None),
            ({"Content-Type": "text/plain"}, None),
            ({}, f"evil.example:{self.port}"),  # DNS rebinding
        ):
            with self.subTest(headers=headers, host=host):
                self.assertEqual(self.call("POST", "/api/delete", delete, headers, host)[0], 403)
        self.assertIn(self.slot["id"], self.slot_ids())

    def test_own_page_can_change_state(self):
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"}
        status, result = self.call("POST", "/api/delete", {"id": self.slot["id"]}, headers)
        self.assertEqual((status, result["ok"]), (200, True))
        self.assertNotIn(self.slot["id"], self.slot_ids())


class CrossSiteTest(unittest.TestCase):
    def headers(self, **values):
        message = Message()
        message["Host"] = "game.example"
        for key, value in values.items():
            message[key.replace("_", "-")] = value
        return message

    def test_webview_requests_are_judged_by_origin_and_fetch_site(self):
        https = ("http", "https")
        self.assertFalse(dashboard.cross_site(self.headers(), https))
        self.assertFalse(dashboard.cross_site(self.headers(Sec_Fetch_Site="same-origin"), https))
        self.assertFalse(dashboard.cross_site(self.headers(Origin="https://game.example"), https))
        self.assertTrue(dashboard.cross_site(self.headers(Origin="https://evil.example"), https))
        self.assertTrue(dashboard.cross_site(self.headers(Sec_Fetch_Site="cross-site"), https))
        self.assertTrue(dashboard.cross_site(self.headers(Sec_Fetch_Site="same-site"), https))


if __name__ == "__main__":
    unittest.main()
