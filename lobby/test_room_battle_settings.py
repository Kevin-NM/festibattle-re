import unittest
from types import SimpleNamespace

from local_room_lobby import Account, BATTLE_SETTINGS, Lobby, NPCS, PLAYER_JOINED, Room, RULE_CHANGED
from room_battle_settings import BattleSettings, FAST_CHESTS, FEWER_MONSTERS, STANDARD, apply_settings, stage_presets


class RoomBattleSettingsTests(unittest.TestCase):
    def setUp(self):
        self.lobby = Lobby(1)
        self.lobby.npc_rules = {1: {10}}
        self.lobby.npc_characters = ({"charaId": 10}, {"charaId": 20})
        self.lobby.settings_catalog = {
            1: {"id": 1, "presets": [STANDARD, FAST_CHESTS]},
            2: {"id": 2, "presets": [STANDARD, FEWER_MONSTERS]},
        }
        self.host, self.guest, self.other = (Account(i, {}) for i in range(1, 4))
        self.room = Room(1, 1)
        self.other_room = Room(3, 1)
        self.lobby.rooms.update(first=self.room, second=self.other_room)
        self.events = []
        for room, accounts in ((self.room, (self.host, self.guest)), (self.other_room, (self.other,))):
            for team, account in enumerate(accounts):
                def record(service, cmd, payload, account=account):
                    self.events.append((account.player_id, service, cmd))
                room.members[account.player_id] = SimpleNamespace(team=team, send_notification=record)

    def request(self, account, body=None):
        return self.lobby.request(BATTLE_SETTINGS, account, body or {}, "", "")

    def test_settings_are_room_scoped_and_survive_reentry(self):
        status, initial = self.request(self.host)
        self.assertEqual(status, 200)
        update = {"roomId": self.room.id, "revision": initial["revision"], "ruleId": 1,
                  "seconds": 120, "stagePreset": FAST_CHESTS, "npcCount": 2}
        self.assertEqual(self.request(self.guest, update)[0], 403)
        self.assertEqual(self.request(self.other, update)[0], 409)
        self.assertEqual(self.request(self.host, {**update, "npcCount": 9})[0], 400)
        self.assertEqual(self.room.settings, BattleSettings())
        self.assertEqual(self.request(self.host, update)[0], 200)
        self.assertEqual(self.request(self.host, update)[0], 409)
        self.assertEqual(self.room.settings, BattleSettings(120, FAST_CHESTS))
        self.assertEqual(len(self.room.npcs), 2)
        self.assertFalse(self.request(self.guest)[1]["editable"])
        self.assertEqual(self.request(self.guest)[1]["seconds"], 120)
        self.assertEqual(self.request(self.other)[1]["seconds"], 0)
        peer = self.room.members.pop(self.host.player_id)
        self.assertEqual(self.request(self.host)[0], 404)
        self.room.members[self.host.player_id] = peer
        self.assertEqual(self.request(self.host)[1]["stagePreset"], FAST_CHESTS)

    def test_rule_change_is_locked_at_start_and_broadcast_on_apply(self):
        change = {"roomId": self.room.id, "revision": 0, "ruleId": 2,
                  "seconds": 60, "stagePreset": FEWER_MONSTERS}
        self.lobby.npcs_locked = lambda room: True
        self.assertEqual(self.request(self.host, change)[0], 409)
        self.assertEqual(self.room.rule, 1)
        self.lobby.npcs_locked = lambda room: False
        self.assertEqual(self.request(self.host, {**change, "stagePreset": FAST_CHESTS})[0], 400)
        self.assertEqual(self.request(self.host, change)[0], 200)
        self.assertEqual(self.room.rule, 2)
        self.assertEqual(self.events, [(1, 401, RULE_CHANGED), (2, 401, RULE_CHANGED)])
        self.lobby.change_rule(self.room, 1)
        self.assertEqual(self.room.settings, BattleSettings(60, STANDARD))

    def test_npc_limits_and_character_pool_follow_the_selected_rule(self):
        self.lobby.npc_rules[2] = {20}
        self.lobby.npc_characters = tuple({"charaId": chara} for chara in (10, 20, 30, 40, 50))
        self.lobby.settings_catalog[2].update(modeId=5, playerLimit=6)
        _, initial = self.request(self.host)
        self.assertEqual([rule["npcMax"] for rule in initial["rules"]], [5, 4])
        change = {"roomId": self.room.id, "revision": initial["revision"], "ruleId": 2,
                  "seconds": 60, "stagePreset": FEWER_MONSTERS, "npcCount": 1}
        self.assertEqual(self.request(self.host, {**change, "npcCount": 5})[0], 400)
        self.assertEqual(self.request(self.host, change)[0], 200)
        self.assertEqual(self.room.npcs[0].chara["charaId"], 20)
        _, npc = self.lobby.request(NPCS, self.host, {}, "", "")
        self.assertEqual((npc["count"], npc["maxCount"]), (1, 4))
        self.assertEqual(self.events, [(1, 401, PLAYER_JOINED), (2, 401, PLAYER_JOINED),
                                      (1, 401, RULE_CHANGED), (2, 401, RULE_CHANGED)])

    def test_only_recurring_neutral_draw_skill_chests_change(self):
        base = {"gimmickId": 901, "spawnTime": 31, "maxSpawnNumberOfTimes": 4, "team": -1}
        spawns = [base.copy(), dict(base, gimmickId=2001), dict(base, team=0),
                  dict(base, spawnTime=0), dict(base, maxSpawnNumberOfTimes=1)]
        match = {"rule": {}, "stageSetting": {"drawSkillChests": [{"chestGimmickId": 901}],
                 "gimmickSpawnSettings": spawns, "monsterSpawnSettings": []}}
        self.assertEqual(stage_presets(match), [STANDARD, FAST_CHESTS])
        apply_settings(match, BattleSettings(120, FAST_CHESTS), 300)
        self.assertEqual(match["rule"]["gameTime"], 120)
        self.assertEqual([row["spawnTime"] for row in spawns], [15, 31, 31, 0, 31])

    def test_fewer_monsters_preserves_each_type_and_wave(self):
        base = {"monsterUnitId": 1, "spawnTime": 0, "maxSpawnCount": 1}
        stage = {"drawSkillChests": [], "gimmickSpawnSettings": [],
                 "monsterSpawnSettings": [base.copy(), base.copy(), dict(base, spawnTime=60),
                                          dict(base, maxSpawnCount=4), dict(base, monsterUnitId=56)]}
        match = {"rule": {}, "stageSetting": stage}
        self.assertEqual(stage_presets(match), [STANDARD, FEWER_MONSTERS])
        apply_settings(match, BattleSettings(0, FEWER_MONSTERS), 300)
        self.assertEqual(match["rule"]["gameTime"], 300)
        self.assertEqual(stage["monsterSpawnSettings"], [base, dict(base, spawnTime=60),
                         dict(base, maxSpawnCount=2), dict(base, monsterUnitId=56)])

    def test_short_survival_round_keeps_both_phases(self):
        survival = {"survivalPhaseStartTime": 150, "playerEnableRespawnTime": 150}
        rule = {"gameTime": 240, "battleRoyaleSetting": survival}
        apply_settings({"rule": rule, "stageSetting": {}}, BattleSettings(60), 300)
        self.assertEqual(rule["gameTime"], 60)
        self.assertEqual(survival, {"survivalPhaseStartTime": 37, "playerEnableRespawnTime": 37})
