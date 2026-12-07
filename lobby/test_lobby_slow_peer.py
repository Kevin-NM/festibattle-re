"""A stalled client must not hold the lobby lock while frames are sent."""

import threading
import time
from types import SimpleNamespace
import unittest

from local_room_lobby import Account, CREATE, NPCS, Lobby, RoomSession


class StalledSocket:
    """sendall blocks until released, like a client that stopped reading."""

    def __init__(self):
        self.release = threading.Event()
        self.sent = []

    def sendall(self, data):
        self.release.wait(10)
        self.sent.append(data)

    def shutdown(self, how):
        pass


class SlowPeerTest(unittest.TestCase):
    def test_room_requests_do_not_wait_for_a_stalled_client(self):
        lobby = Lobby(14101101)
        lobby.npc_rules[lobby.rule] = {1, 3, 5}
        lobby.npc_characters = tuple({"charaId": chara_id} for chara_id in range(1, 14))
        main = Account(1, {"user": {"userId": "main", "name": "Main"}})
        guest = Account(2, {"user": {"userId": "guest", "name": "Guest"}})
        lobby.request(CREATE, main, {}, "tcp", "udp")
        room = next(iter(lobby.rooms.values()))
        stalled = StalledSocket()
        peer = RoomSession(stalled, ("127.0.0.1", 0), lobby)
        peer.account, peer.team = guest, 1
        peer.start_writer()
        room.members[main.player_id] = SimpleNamespace(
            account=main, team=0, send_notification=lambda *args: None)
        room.members[guest.player_id] = peer

        started = time.monotonic()
        status, body = lobby.request(NPCS, main, {"roomId": room.id, "count": 2}, "tcp", "udp")
        self.assertEqual((status, body["count"]), (200, 2))
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(lobby.lock.acquire(timeout=1))
        lobby.lock.release()
        self.assertEqual(stalled.sent, [])

        stalled.release.set()
        peer.stop_writer()
        self.assertEqual(len(stalled.sent), 2)  # one PLAYER_JOINED frame per NPC


if __name__ == "__main__":
    unittest.main()
