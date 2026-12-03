"""Real Prizm handshakes after a DGS handoff preserve the reserved room."""

from contextlib import ExitStack
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import msgpack

from local_room_lobby import Account, CREATE, INFO, JOIN_AFTER_BATTLE, NPCS, RECONNECT
from local_room_lobby import PLAYER_JOINED, PLAYER_LEFT, SPECTATOR_TEAM
from local_room_lobby import Lobby, RoomSession
from test_local_room_lobby import Player, serving
from socketserver import BaseRequestHandler, ThreadingTCPServer


class RoomReconnectTest(unittest.TestCase):
    def test_room_npc_count_requires_the_current_room_host(self):
        lobby = Lobby(14101101)
        lobby.npc_rule = lobby.rule
        lobby.npc_characters = tuple({"charaId": chara_id} for chara_id in range(1, 14))
        lobby.npc_objective_characters = {1, 3, 5}
        main = Account(1, {"user": {"userId": "main", "name": "Main"}})
        guest = Account(2, {"user": {"userId": "guest", "name": "Guest"}})
        lobby.request(CREATE, main, {}, "tcp", "udp")
        room = next(iter(lobby.rooms.values()))
        room.members.update({account.player_id: SimpleNamespace(
            account=account, team=team, send_notification=Mock())
            for team, account in enumerate((main, guest))})

        def request(account, body=None):
            return lobby.request(NPCS, account, body or {}, "tcp", "udp")

        self.assertEqual(request(main), (200, {"roomId": room.id, "count": 0, "maxCount": 10, "editable": True}))
        self.assertEqual(request(guest, {"roomId": room.id, "count": 2})[0], 403)
        self.assertEqual(request(main, {"roomId": "old", "count": 2})[0], 409)
        self.assertEqual(request(main, {"roomId": room.id, "count": True})[0], 400)
        self.assertEqual(request(main, {"roomId": room.id, "count": 11})[0], 400)
        self.assertEqual(request(main, {"roomId": room.id, "count": 1})[1]["count"], 1)
        first_npc = room.npcs[0]
        self.assertIn(first_npc.chara["charaId"], lobby.npc_objective_characters)
        for peer in room.members.values():
            service, command, body = peer.send_notification.call_args.args
            self.assertEqual((service, command), (401, PLAYER_JOINED))
            self.assertEqual(msgpack.unpackb(body, strict_map_key=False), {1: first_npc.entry(), 2: "NPC 1"})
        self.assertEqual(request(main, {"roomId": room.id, "count": 10})[1]["count"], 10)
        self.assertEqual(room.npcs[0], first_npc)
        self.assertEqual(room.team_sizes(), [6, 6])
        heroes = [npc.chara["charaId"] for npc in room.npcs]
        self.assertEqual(len(set(heroes)), 10)
        self.assertEqual(set(heroes[:3]), lobby.npc_objective_characters)
        for account in (main, guest):
            _, info = lobby.request(INFO, account, {}, "tcp", "udp")
            players = info["customMatch"]["players"]
            self.assertEqual(len(players), 12)
            self.assertEqual([row["user"]["userId"] for row in players[2:]], [npc.user_id for npc in room.npcs])
        self.assertEqual(room.battle_accounts, {})
        self.assertEqual(request(guest), (200, {"roomId": room.id, "count": 10, "maxCount": 10, "editable": False}))
        lobby.npcs_locked = lambda _: True
        self.assertEqual(request(main, {"roomId": room.id, "count": 0})[0], 409)
        lobby.npcs_locked = lambda _: False
        self.assertEqual(request(main, {"roomId": room.id, "count": 0})[1]["count"], 0)
        for peer in room.members.values():
            self.assertEqual([call.args[1] for call in peer.send_notification.call_args_list],
                             [PLAYER_JOINED] * 10 + [PLAYER_LEFT] * 10)
        self.assertEqual(request(main, {"roomId": room.id, "count": 1})[1]["count"], 1)
        self.assertNotEqual(room.npcs[0].user_id, first_npc.user_id)

    def test_room_npc_fill_uses_only_fighter_vacancies(self):
        lobby = Lobby(14101101)
        lobby.npc_rule = lobby.rule
        lobby.npc_characters = tuple({"charaId": chara_id} for chara_id in range(1, 18))
        lobby.npc_objective_characters = {1, 3, 5}
        main = Account(1, {"user": {"userId": "main", "name": "Main"}})
        guest = Account(2, {"user": {"userId": "guest", "name": "Guest"}})
        lobby.request(CREATE, main, {}, "tcp", "udp")
        room = next(iter(lobby.rooms.values()))
        room.members.update({account.player_id: SimpleNamespace(
            account=account, team=team, is_battle_ready=False, send_notification=Mock())
            for team, account in enumerate((main, guest))})

        def request(body=None):
            return lobby.request(NPCS, main, body or {}, "tcp", "udp")

        def fill(expected):
            self.assertEqual(request()[1]["maxCount"], expected)
            self.assertEqual(request({"roomId": room.id, "count": expected + 1})[0], 400)
            self.assertEqual(request({"roomId": room.id, "count": expected})[1]["count"], expected)
            self.assertEqual(room.team_sizes(), [6, 6])

        fill(10)
        original_npcs = tuple(room.npcs)
        self.assertEqual(room.change_teams({3: [guest.player_id]}), (0, True))
        fill(11)
        self.assertEqual(room.change_teams({3: [main.player_id]}), (0, True))
        fill(12)
        self.assertEqual(tuple(room.npcs[:10]), original_npcs)

        spectators = [npc.player_id for npc in room.npcs[:2]]
        self.assertEqual(room.change_teams({3: spectators}), (0, True))
        fill(14)
        self.assertEqual([npc.player_id for npc in room.npcs if npc.team == SPECTATOR_TEAM], spectators)
        self.assertEqual(len({npc.chara["charaId"] for npc in room.npcs}), 14)
        self.assertEqual(request({"roomId": room.id, "count": 0})[1]["maxCount"], 12)
        self.assertEqual(room.team_sizes(), [0, 0])

    def test_real_participants_rejoin_with_fresh_single_use_tickets(self):
        lobby = Lobby(14101101)
        main = Account(1, {"user": {"userId": "main", "name": "Main"}})
        guest = Account(2, {"user": {"userId": "guest", "name": "Guest"}})
        outsider = Account(3, {"user": {"userId": "other", "name": "Other"}})
        _, data = lobby.request(CREATE, main, {}, "tcp", "udp")
        room = next(iter(lobby.rooms.values()))
        room.battle_accounts = {1: main, 2: guest}
        room.battle_teams = {1: 1, 2: 0}
        lobby.npc_characters = ({"charaId": 1},) * 10
        with lobby.lock:
            lobby.set_npc_count(room, 10)
        self.assertEqual([npc.chara["charaId"] for npc in room.npcs], [1] * 10)
        room.expires += 900
        self.assertEqual(lobby.request(RECONNECT, outsider, {}, "tcp", "udp")[0], 404)
        self.assertEqual(lobby.request(RECONNECT, guest, {"connectionFailedRoomId": "wrong"}, "tcp", "udp")[0], 404)

        class Handler(BaseRequestHandler):
            def handle(self):
                RoomSession(self.request, self.client_address, lobby).run()

        class Server(ThreadingTCPServer):
            daemon_threads = True

        with ExitStack() as stack:
            port = stack.enter_context(serving(Server(("127.0.0.1", 0), Handler)))
            for account in (main, guest):
                status, data = lobby.request(RECONNECT, account, {}, "tcp", "udp")
                self.assertEqual(status, 200)
                self.assertEqual(data["prizmRoom"]["roomId"], room.id)
                sock = stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=3))
                player = Player(sock, data["prizmRoom"]["tcpToken"])
                self.assertEqual(player.hello(), account.player_id)
                result = player.command(JOIN_AFTER_BATTLE, {1: account.user["name"]})
                self.assertEqual(result[3], 0)
                self.assertEqual(result[1][-10:], [npc.entry() for npc in room.npcs])
                self.assertEqual(room.members[account.player_id].team, room.battle_teams[account.player_id])
                self.assertIsNone(lobby.consume(data["prizmRoom"]["tcpToken"]))
            self.assertEqual(set(room.members), {1, 2})
            self.assertEqual({peer.team for peer in room.members.values()}, {0, 1})
            peer = room.members[2]
            peer._leave()
            self.assertIn(2, room.battle_accounts)
            peer = room.members[1]
            peer._leave(explicit=True)
            self.assertNotIn(room, lobby.rooms.values())

    def test_expired_reservations_do_not_reconnect(self):
        lobby = Lobby(1)
        account = Account(1, {"user": {"userId": "main"}})
        lobby.request(CREATE, account, {}, "tcp", "udp")
        room = next(iter(lobby.rooms.values()))
        room.battle_accounts[1] = account
        room.expires = 0
        self.assertEqual(lobby.request(RECONNECT, account, {}, "tcp", "udp")[0], 404)


if __name__ == "__main__":
    unittest.main()
