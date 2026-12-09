"""Hero missions rebuilt from the save (chara_missions.py)."""

import io
import contextlib
from pathlib import Path
import unittest
from unittest.mock import patch

import msgpack

import chara_missions as cm

HAVE_MASTER = (Path(cm.FIXED_DATA_DIR) / "101.msgpack").is_file()


def save(*heroes):
    return {"charas": [{"charaId": cid, "userChara": {"charaId": cid, "level": level,
                                                       "bondPoint": bond}}
                       for cid, level, bond in heroes]}


@unittest.skipUnless(HAVE_MASTER, "needs the fixed-data master tables")
class CharaMissionsTest(unittest.TestCase):
    def test_noah_matches_the_archived_ids_texts_and_rewards(self):
        missions = cm.missions(4, save((4, 25, 12000)))
        by_id = {m["missionStepId"]: m for m in missions}
        self.assertEqual(len(missions), 15)
        self.assertEqual(by_id[604000101]["description"], "[ノア]ヒーローLvを10にしよう")
        self.assertEqual(by_id[604010101]["description"], "[ノア]バトルを25回プレイ")
        self.assertEqual(by_id[604000601]["description"], "[ノア]絆ポイントを10,000ptにしよう")
        self.assertEqual(by_id[604000601]["rewardList"],
                         [{"referenceType": 13, "referenceId": 32000004002, "referenceAmount": 1}])
        self.assertEqual(by_id[604000801]["rewardList"],
                         [{"referenceType": 4, "referenceId": 74003, "referenceAmount": 10}])
        self.assertEqual(by_id[604001301]["rewardList"],
                         [{"referenceType": 6, "referenceId": 7000051, "referenceAmount": 1}])
        self.assertTrue(by_id[604000801]["isPickUp"])

    def test_progress_comes_from_the_save_and_nothing_is_claimable(self):
        by_id = {m["missionStepId"]: m for m in cm.missions(4, save((4, 25, 12000)))}
        self.assertEqual((by_id[604000201]["amount"], by_id[604000201]["status"]), (20, cm.RECEIVED))
        self.assertEqual((by_id[604000301]["amount"], by_id[604000301]["status"]), (25, cm.IN_PROGRESS))
        self.assertEqual((by_id[604000601]["amount"], by_id[604000601]["status"]), (10000, cm.RECEIVED))
        self.assertEqual(by_id[604000701]["amount"], 12000)
        self.assertEqual(by_id[604010101]["amount"], 0)
        statuses = {m["status"] for m in cm.missions(4, save((4, 25, 12000)))}
        self.assertEqual(statuses, {cm.RECEIVED, cm.IN_PROGRESS})
        self.assertFalse(any(m["isNew"] for m in cm.missions(4, save((4, 25, 12000)))))

    def test_collab_heroes_fall_back_to_jewels_and_unowned_heroes_have_none(self):
        missions = cm.missions(39, save((39, 1, 0)))
        self.assertEqual(missions[0]["description"], "[リヴァイ]ヒーローLvを10にしよう")
        self.assertTrue(all(m["rewardList"] == [cm.JEWELS] for m in missions))
        self.assertEqual(cm.missions(12, save((4, 1, 0))), [])

    def test_badges_list_owned_heroes_without_new_marks(self):
        self.assertEqual(cm.top_body(save((4, 1, 0), (12, 1, 0))),
                         {"charaMissionNotificationBadges": [{"charaId": 4, "type": 0},
                                                             {"charaId": 12, "type": 0}]})

    def test_server_answers_the_list_with_the_query(self):
        with contextlib.redirect_stdout(io.StringIO()):
            import bootstrap_server as bootstrap
        merged = (save((4, 25, 12000)), None, None, None)
        with patch.object(bootstrap, "_merged_top", return_value=merged):
            body, _ = bootstrap.response_for("/api/chara-mission/list?charaId=4")
            top, _ = bootstrap.response_for("/api/chara-mission/top")
        answer = msgpack.unpackb(body, raw=False)
        self.assertEqual(len(answer["userCharaMissions"]), 15)
        self.assertEqual(msgpack.unpackb(top, raw=False)["charaMissionNotificationBadges"],
                         [{"charaId": 4, "type": 0}])


if __name__ == "__main__":
    unittest.main()
