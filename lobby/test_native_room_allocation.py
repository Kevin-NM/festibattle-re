from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from local_room_lobby import Lobby, Room, RoomNpc, SPECTATOR_TEAM


spec = spec_from_file_location(
    "room_allocation_probe", Path(__file__).resolve().parents[1] / "client/native_re/lab/probe-battle-allocation.py"
)
probe = module_from_spec(spec)
spec.loader.exec_module(probe)


class NativeRoomAllocationTests(unittest.TestCase):
    def make_room(self, host_team, guest_team, npc_teams):
        room = Room(host=1, rule=42)
        lobby = Lobby(room.rule)
        lobby.begin_battle = Mock()
        for index, team in enumerate((host_team, guest_team), start=1):
            room.members[index] = SimpleNamespace(
                room=room, lobby=lobby, code="123456", team=team, is_battle_ready=True,
                account=SimpleNamespace(player_id=index, user={"userId": f"human-{index}"}),
                send_rpc=Mock(), send_notification=Mock(),
            )
        room.npcs = [RoomNpc(index, f"npc-{index}", "NPC", team, {})
                     for index, team in enumerate(npc_teams, start=3)]
        return room

    def send(self, peer, command, body):
        probe.on_rpc(peer, 3, 0, command, 1, probe.app.msgpack.packb(body))
        return probe.app.msgpack.unpackb(peer.send_rpc.call_args.args[-1], strict_map_key=False)[1]

    def test_role_combinations_allocate_the_same_match_with_separate_routes(self):
        cases = (
            (0, 1, []),
            (0, SPECTATOR_TEAM, [0] * 5 + [1] * 6),
            (SPECTATOR_TEAM, 1, [0]),
            (SPECTATOR_TEAM, SPECTATOR_TEAM, [0, 1, 1]),
        )
        for host_team, guest_team, npc_teams in cases:
            with self.subTest(host=host_team, guest=guest_team, npcs=npc_teams):
                room = self.make_room(host_team, guest_team, npc_teams)
                peers = tuple(room.members.values())
                fighters = tuple(peer for peer in peers if peer.team != SPECTATOR_TEAM)
                watchers = tuple(peer for peer in peers if peer.team == SPECTATOR_TEAM)
                roster = {"players": [peer.account.user for peer in fighters]}
                with (patch.object(probe, "sequences", {}),
                      patch.object(probe, "assignments", {}),
                      patch.object(probe, "match_roster", return_value=roster) as build_roster,
                      patch.object(probe, "match_fixed_data", return_value={}),
                      patch.object(probe, "prepare_allocation") as prepare):
                    self.assertEqual(self.send(peers[0], probe.START_SEQUENCE, {1: room.rule}), 0)
                    self.assertEqual(self.send(peers[0], probe.START_MATCHING, {}), 0)
                    build_roster.assert_called_once_with(room, fighters)
                    prepare.assert_called_once()
                    _, _, allocation, assigned_roster, spectators = prepare.call_args.args
                    self.assertIs(assigned_roster, roster)
                    self.assertEqual(spectators, watchers)
                    for peer in peers:
                        assignment = probe.assignments[peer.account.user["userId"]]
                        self.assertIs(assignment.allocation, allocation)
                        self.assertEqual(assignment.spectator, peer in watchers)

    def test_empty_or_unbalanced_teams_cannot_start(self):
        for npc_teams in ([], [0, 0, 1], [SPECTATOR_TEAM]):
            with self.subTest(npcs=npc_teams), patch.object(probe, "sequences", {}):
                room = self.make_room(0, SPECTATOR_TEAM, npc_teams)
                self.assertEqual(self.send(room.members[1], probe.START_SEQUENCE, {1: room.rule}), 8)
                self.assertFalse(probe.sequences)

    def test_solo_rule_uses_participant_limit_without_team_balance(self):
        for teams, expected in (([0] * 4, 0), ([0] * 5, 8)):
            with self.subTest(npcs=teams), patch.object(probe, "sequences", {}):
                room = self.make_room(0, 0, teams)
                host = room.members[1]
                host.lobby.settings_catalog[room.rule] = {"modeId": 5, "playerLimit": 6}
                self.assertEqual(self.send(host, probe.START_SEQUENCE, {1: room.rule}), expected)


if __name__ == "__main__":
    unittest.main()
