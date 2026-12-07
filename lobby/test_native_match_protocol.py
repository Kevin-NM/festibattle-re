import copy
import unittest

from native_match_protocol import match_info_for_state, spectator_result, validate_native_result


class NativeMatchProtocolTests(unittest.TestCase):
    def setUp(self):
        self.roster = {"players": [{"playerId": 1, "userId": "one", "team": 0},
                                   {"playerId": 2, "userId": "two", "team": 1}],
                       "teamNameA": "A", "teamNameB": "B"}
        self.state = {"match_id": "match", "room_code": "123456", "joined": [0], "finished": False}

    def payload(self, state=None):
        return match_info_for_state(self.roster, state or self.state, "match", "123456")

    def test_waiting_response_contains_only_joined_users_without_final_teams(self):
        original = copy.deepcopy(self.roster)
        self.assertEqual(self.payload(), {"players": [{"playerId": 1, "userId": "one"}]})
        self.assertEqual(self.roster, original)

    def test_final_response_requires_every_real_user_and_keeps_teams(self):
        state = dict(self.state, joined=[0, 1], finished=True)
        self.assertEqual(self.payload(state), self.roster)
        state["joined"] = [0]
        with self.assertRaises(ValueError):
            self.payload(state)

    def test_stale_or_invalid_native_states_are_rejected(self):
        for change in ({"room_code": "999999"}, {"match_id": "old"}, {"joined": [2]},
                       {"joined": [0, 0]}, {"joined": [True]}, {"finished": "false"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.payload(dict(self.state, **change))

    def test_native_npcs_do_not_count_as_connected_clients(self):
        npc = {"playerId": 3, "userId": "npc", "playerType": 2, "team": 0}
        self.roster["players"].append(npc)
        self.assertEqual(len(self.payload()["players"]), 1)
        admitted = dict(self.state, dummies_joined=True)
        self.assertEqual(self.payload(admitted)["players"][-1],
                         {"playerId": 3, "userId": "npc", "playerType": 2})
        final = dict(admitted, joined=[0, 1], finished=True)
        self.assertEqual(self.payload(final), self.roster)
        for invalid in (dict(final, joined=[0, 1, 2]), dict(final, dummies_joined=False)):
            with self.assertRaises(ValueError):
                self.payload(invalid)

    def test_settlement_must_match_both_player_ids_and_user_ids(self):
        native = {"battleMatchId": "match", "result": {"playerResults": copy.deepcopy(self.roster["players"])}}
        validate_native_result(native, self.roster, "match")
        native["result"]["playerResults"][0]["team"] = 1
        with self.assertRaises(ValueError):
            validate_native_result(native, self.roster, "match")
        native["result"]["playerResults"][0]["team"] = 0
        native["result"]["playerResults"][0]["userId"] = "another-user"
        with self.assertRaises(ValueError):
            validate_native_result(native, self.roster, "match")
        native["battleMatchId"] = "old"
        with self.assertRaises(ValueError):
            validate_native_result(native, self.roster, "match")

    def test_spectator_result_only_contains_the_native_npc_participants(self):
        npcs = [{"playerId": index, "userId": f"npc{index}", "team": (index - 1) // 6, "playerType": 2}
                for index in range(1, 13)]
        self.roster["players"] = npcs
        state = dict(self.state, joined=[], dummies_joined=True, finished=True)
        self.assertEqual(self.payload(state), self.roster)
        with self.assertRaises(ValueError):
            self.payload(dict(state, dummies_joined=False))

        players = [dict(npc, totalScore=100 - rank, totalScoreRanking=rank, resultSummary={"playerId": rank})
                   for rank, npc in enumerate(npcs, start=1)]
        native = {"battleMatchId": "match", "result": {"matchResult": {"winTeam": 0}, "overallResult": {},
                  "playerResults": list(reversed(players)), "matchMvpPlayerId": 1}}
        validate_native_result(native, self.roster, "match")
        payload = spectator_result(native)
        self.assertNotIn("playerResult", payload["battleResult"])
        self.assertEqual([member["userId"] for member in payload["battleMembers"]], [npc["userId"] for npc in npcs])
        self.assertEqual([member["userId"] for member in payload["winTeamMemberSummaries"]],
                         [npc["userId"] for npc in npcs[:6]])
        self.assertEqual(payload["battleResult"]["mvpPlayerInfo"]["playerId"], 1)


if __name__ == "__main__":
    unittest.main()
