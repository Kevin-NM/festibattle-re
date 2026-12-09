"""The dashboard API only accepts changes from its own page on this PC."""

from email.message import Message
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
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

    def test_password_is_required_and_lets_other_hosts_in(self):
        import base64
        import local_settings
        self.enterContext(patch.object(local_settings, "DASHBOARD_PASSWORD", "s3cret"))
        host = f"100.64.0.5:{self.port}"
        good = {"Authorization": "Basic " + base64.b64encode(b"me:s3cret").decode()}
        bad = {"Authorization": "Basic " + base64.b64encode(b"me:wrong").decode()}
        self.assertEqual(self.call("GET", "/api/state")[0], 401)
        self.assertEqual(self.call("GET", "/api/state", headers=bad)[0], 401)
        self.assertEqual(self.call("POST", "/api/delete", {"id": self.slot["id"]}, bad, host)[0], 401)
        self.assertIn(self.slot["id"], self.slot_ids())
        self.assertEqual(self.call("GET", "/api/state", headers=good, host=host)[0], 200)
        # Cross-site pages stay refused even with the password.
        evil = dict(good, Origin="http://evil.example")
        self.assertEqual(self.call("POST", "/api/delete", {"id": self.slot["id"]}, evil, host)[0], 403)
        self.assertEqual(self.call("POST", "/api/delete", {"id": self.slot["id"]}, good, host)[0], 200)
        self.assertNotIn(self.slot["id"], self.slot_ids())

    def test_transfer_code_issue_and_revoke(self):
        headers = {"Origin": f"http://127.0.0.1:{self.port}"}
        status, result = self.call("POST", "/api/transfer-code", {"id": self.slot["id"]}, headers)
        self.assertEqual(status, 200)
        code = result["code"]
        self.assertEqual(len(str(code["number"])), 12)
        state = self.call("GET", "/api/state")[1]
        self.assertEqual(state["transfer"][self.slot["id"]]["code"], code)
        self.assertEqual(self.call("GET", f"/api/transfer-code?id={self.slot['id']}")[0], 405)
        self.assertEqual(self.call("POST", "/api/transfer-code", {"id": "missing"}, headers)[0], 404)
        self.call("POST", "/api/transfer-code", {"id": self.slot["id"], "action": "revoke"}, headers)
        self.assertNotIn(self.slot["id"], self.call("GET", "/api/state")[1]["transfer"])

    def test_own_page_can_change_state(self):
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"}
        status, result = self.call("POST", "/api/delete", {"id": self.slot["id"]}, headers)
        self.assertEqual((status, result["ok"]), (200, True))
        self.assertNotIn(self.slot["id"], self.slot_ids())


class BodyLengthTest(DashboardRequestTest):
    def raw_post(self, length_header):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as conn:
            conn.sendall((f"POST /api/delete HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                          f"Content-Type: application/json\r\n"
                          f"Content-Length: {length_header}\r\n\r\n").encode())
            return conn.recv(4096).split(b" ", 2)[1]

    def test_bad_content_length_is_rejected_without_waiting(self):
        # Before the fix "-1" made rfile.read wait for the client to hang up.
        self.assertEqual(self.raw_post("-1"), b"400")
        self.assertEqual(self.raw_post("abc"), b"400")
        self.assertEqual(self.raw_post(str(dashboard.MAX_BODY_BYTES + 1)), b"413")
        self.assertIn(self.slot["id"], self.slot_ids())

    def test_body_that_is_not_a_json_object_is_rejected(self):
        for raw in (b"{not json", b"[1, 2]", b"\xff\xfe"):
            with self.subTest(raw=raw):
                with socket.create_connection(("127.0.0.1", self.port), timeout=5) as conn:
                    conn.sendall(b"POST /api/delete HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                                 b"Content-Type: application/json\r\nContent-Length: %d\r\n\r\n"
                                 % (self.port, len(raw)) + raw)
                    self.assertEqual(conn.recv(4096).split(b" ", 2)[1], b"400")
        self.assertIn(self.slot["id"], self.slot_ids())


class LaunchTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.hook = self.enterContext(patch.object(dashboard, "_ensure_hook_daemon"))
        self.sync = self.enterContext(patch.object(dashboard, "_sync_main_ui_text"))
        self.split = self.enterContext(patch.object(dashboard, "_sync_main_split"))
        dashboard._set_dirty(True)

    def launch(self, *results):
        replies = iter(results)

        def run(args, **kwargs):
            code, out, err = next(replies)
            return subprocess.CompletedProcess(args, code, out, err)

        with patch.object(dashboard.subprocess, "run", side_effect=run):
            return dashboard.api_dispatch("/api/launch", {})

    def test_success_clears_pending_changes(self):
        status, result = self.launch((0, "", ""), (0, "Starting: Intent { cmp=x }", ""))
        self.assertEqual((status, result), (200, {"ok": True}))
        self.assertFalse(sd.load_state()["dirty"])
        self.hook.assert_called_once()
        self.sync.assert_called_once()
        self.split.assert_called_once()

    def test_adb_failures_are_reported_and_keep_pending_changes(self):
        for results, shown in (
            ([(1, "", "adb: device '127.0.0.1:16416' not found")], "not found"),
            ([(0, "", ""), (0, "Starting: Intent\nError: Activity class {x} does not exist.", "")],
             "does not exist"),
        ):
            with self.subTest(results=results):
                status, result = self.launch(*results)
                self.assertEqual(status, 200)
                self.assertFalse(result["ok"])
                self.assertIn(shown, result["error"])
                self.assertTrue(sd.load_state()["dirty"])
        self.hook.assert_not_called()

    def test_missing_adb_is_reported(self):
        with patch.object(dashboard.subprocess, "run", side_effect=FileNotFoundError("adb.exe")):
            status, result = dashboard.api_dispatch("/api/launch", {})
        self.assertFalse(result["ok"])
        self.assertTrue(sd.load_state()["dirty"])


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
