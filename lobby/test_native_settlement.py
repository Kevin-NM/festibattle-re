"""The native result belongs to the authenticated participant, not the archive."""

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs

import unittest  # noqa: E402
from unittest.mock import patch  # noqa: E402

import msgpack  # noqa: E402

import bootstrap_server as bootstrap  # noqa: E402


class NativeSettlementTest(unittest.TestCase):
    def test_each_authenticated_player_gets_their_own_native_result(self):
        players = [{"playerId": 1, "team": 0, "userId": "main", "totalScore": 42},
                   {"playerId": 2, "team": 1, "userId": "guest", "totalScore": 35}]
        finish = {"battleMatchId": "two-users", "result": {
            "playerResults": players, "overallResult": {},
            "matchResult": {"finishCause": 4, "winTeam": -1,
                            "tankEscortResult": {"progressCountA": 0, "progressCountB": 0}}}}
        with patch.object(bootstrap, "_LOCAL_CUSTOM_RULE_TYPE", 4), \
                patch.object(bootstrap, "_LOCAL_RANK_UPDATE", None), \
                patch.object(bootstrap, "_LAST_DGS_FINISH", finish), \
                patch.object(bootstrap, "_load_register_user", return_value={"userId": "archived"}):
            for player in players:
                with self.subTest(user=player["userId"]):
                    data = msgpack.unpackb(bootstrap.client_battle_finish_body(
                        "two-users", user_id=player["userId"]), raw=False, strict_map_key=False)
                    self.assertEqual(data["battleResult"]["playerResult"], player)
                    self.assertEqual(len(data["battleResult"]["playerRanking"]), 2)
            with self.assertRaises(bootstrap.CannonEscortSettlementError):
                bootstrap.client_battle_finish_body("two-users", user_id="not-in-this-room")


if __name__ == "__main__":
    unittest.main()
