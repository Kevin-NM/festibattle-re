import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from server import MatchServer, simulate


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.server = MatchServer(("127.0.0.1", 0))
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.stop = threading.Event()
        self.http = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.ticks = threading.Thread(target=simulate, args=(self.server.matches, self.stop), daemon=True)
        self.http.start()
        self.ticks.start()

    def tearDown(self):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.http.join()
        self.ticks.join()

    def post(self, path, player, data=None, expected=200):
        token = player * 32
        request = urllib.request.Request(self.address + path, json.dumps(data or {}).encode(), {
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        })
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = json.load(response)
            self.assertEqual(response.status, expected, body)
            return body

    def test_two_players_share_movement_and_completion(self):
        host = self.post("/v1/rooms", "a")
        self.assertEqual(host["phase"], "waiting")
        self.assertEqual(self.post("/v1/rooms", "a"), host)
        room = f"/v1/rooms/{host['code']}"
        guest = self.post(room + "/join", "b")
        self.assertEqual(guest["phase"], "playing")
        self.assertEqual(self.post(room + "/join", "b")["slot"], 1)
        self.post(room + "/join", "c", expected=409)
        state = room + "/state"
        self.post(state, "c", {"sequence": 1, "dx": 0, "dz": 1}, expected=403)
        self.post(state, "a", {"sequence": 1, "dx": 9, "dz": 0}, expected=400)
        self.post(state, "a", {"sequence": True, "dx": 0, "dz": 0}, expected=400)
        self.post(state, "a", {"sequence": 2, "dx": 0, "dz": 1})
        replay = {"sequence": 1, "dx": 1, "dz": 0}
        self.post(state, "a", replay)
        time.sleep(0.55)
        stopped = self.post(state, "a", replay)["players"][0]
        self.assertEqual(stopped["x"], -2)
        self.assertGreater(stopped["z"], -2)
        time.sleep(0.15)
        self.assertEqual(self.post(state, "a", replay)["players"][0], stopped)

        views = [self.post(state, player, {"sequence": 3, "dx": 0, "dz": 0}) for player in "ab"]
        for sequence in range(4, 100):
            for slot, player in enumerate("ab"):
                position = views[slot]["players"][slot]
                distance = position["padZ"] - position["z"]
                dz = int(distance > 0.35) - int(distance < -0.35)
                views[slot] = self.post(state, player, {"sequence": sequence, "dx": 0, "dz": dz})
            if all(view["phase"] == "complete" for view in views):
                break
            time.sleep(0.06)
        for slot, view in enumerate(views):
            self.assertEqual(view["phase"], "complete", views)
            self.assertEqual(view["slot"], slot)
            self.assertEqual(view["code"], host["code"])
            self.assertEqual(view["holdProgress"], 1)
        self.assertEqual(views[0]["players"], views[1]["players"])
        self.post(room + "/leave", "a")
        self.post(room + "/leave", "a")
        self.post(state, "b", {"sequence": 100, "dx": 0, "dz": 0}, expected=404)


if __name__ == "__main__":
    unittest.main()
