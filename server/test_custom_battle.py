"""Invariants for the competitive seed; run: python -m unittest discover -s dgs -p test_custom_battle.py."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs

import unittest
from collections import Counter
import copy
from pathlib import Path
import random
import sys
import tempfile
from unittest.mock import Mock, patch

import msgpack

import battle_lib
import cannon_escort
import custom_battle
import prizm_server

# The launcher modules interpret argv[1] as their HTTP port.
with patch.object(sys, 'argv', sys.argv[:1]):
    import bootstrap_server


class CustomBattleDataTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(custom_battle, 'ROOM_START_PATH',
                                       Path(directory) / 'pending_custom_start.json'))

    def test_cpus_use_the_per_character_antenna_ai(self):
        self.assertEqual(custom_battle.DEFAULTS['assistAiId'], 3)
        config = custom_battle.load_config()
        config.update(matchRuleId=custom_battle.ANTENNA_RULE_ID, randomCpuCharacters=False,
                      cpuCharaIds=[1, 3, 19, 22, 25, 32, 37, 1, 3, 19, 22])
        with patch.object(custom_battle, 'load_config', return_value=config):
            players = custom_battle.local_start()['players']
        self.assertNotIn('playerAi', players[0])
        expected = [custom_battle.ANTENNA_AI_BY_CHARA[p['playerChara']['charaId']]
                    for p in players[1:]]
        self.assertEqual([p['playerAi']['charaAiId'] for p in players[1:]], expected)
        self.assertEqual(expected, [201, 203, 219, 222, 225, 232, 237, 201, 203, 219, 222])
        self.assertTrue(all(p['playerAi']['assistAiId'] == 3 for p in players[1:]))

    def test_random_objective_modes_balance_specialists_between_teams(self):
        config = custom_battle.load_config()
        config.update(randomCpuCharacters=True, localCannonEscort=True)
        with patch.object(custom_battle, 'load_config', return_value=config):
            for rule_id, trees in ((custom_battle.ANTENNA_RULE_ID, custom_battle.ANTENNA_AI_BY_CHARA),
                                   (custom_battle.CANNON_ESCORT_RULE_ID, custom_battle.CANNON_ESCORT_AI_BY_CHARA)):
                for human in (1, 4):
                    with self.subTest(rule_id=rule_id, human=human):
                        players = custom_battle.local_start(human, rule_id=rule_id, rng=random.Random(7))['players']
                        ids = [p['playerChara']['charaId'] for p in players]
                        self.assertEqual(len(set(ids)), len(players))
                        eligible = {int(cid) for cid in custom_battle.fighter_presets()}
                        self.assertEqual(set(ids[1:]) & trees.keys(), (eligible & trees.keys()) - {human})
                        specialists = Counter()
                        for cpu, cid in zip(players[1:], ids[1:]):
                            self.assertEqual(cpu['playerAi']['charaAiId'], trees.get(cid, 2))
                            if cid in trees:
                                specialists[cpu['team']] += 1
                        self.assertGreaterEqual(min(specialists[0], specialists[1]), 3)
                        self.assertLessEqual(abs(specialists[0] - specialists[1]), 1)

    def test_live_match_presets_are_available_for_matching_npcs(self):
        presets = custom_battle.fighter_presets()
        # These heroes only appear as live matching NPCs, not in the archived
        # account's chara library; the capture must fill them in completely.
        for cid in ('2', '6', '19', '22', '25', '32', '37'):
            self.assertIn(cid, presets)
            self.assertTrue(presets[cid]['battleParam']['normalAttackList'])
            self.assertEqual(presets[cid]['playerChara']['charaId'], int(cid))

    def test_competitive_roster_and_rules_are_consistent(self):
        data = custom_battle.local_start()
        players = data['players']
        rule = data['matchFixedData']['matchData']['rule']
        self.assertEqual(len(players), rule['teamCount'] * rule['teamPlayerCount'])
        self.assertEqual(sum(p['playerType'] == 1 for p in players), 1)
        self.assertEqual(len({p['playerId'] for p in players}), 12)
        self.assertEqual(len({p['userId'] for p in players}), 12)
        for team in range(rule['teamCount']):
            self.assertEqual(sum(p['team'] == team for p in players), rule['teamPlayerCount'])
        self.assertEqual(rule['matchRuleType'], custom_battle.RULE_SEEDS[custom_battle.room_rule()][1])
        self.assertGreater(rule['gameTime'], 0)
        for player in players:
            self.assertEqual(player['userId'], player['playerChara']['userId'])
            self.assertNotIn('userIconPath', player)
            self.assertTrue(player['battleParam']['normalAttackList'])
            if player['playerType'] == 2:
                self.assertGreater(player['playerAi']['charaAiId'], 0)

    def test_crystal_hunt_uses_the_village_stage_seed_and_crystal_ai(self):
        config = custom_battle.load_config()
        config.update(matchRuleId=custom_battle.CRYSTAL_RULE_ID, randomCpuCharacters=True)
        config.pop('gameTime', None)
        with patch.object(custom_battle, 'load_config', return_value=config):
            data = custom_battle.local_start(rng=random.Random(7))
        fixed = data['matchFixedData']
        source = custom_battle._capture(
            'session1/raw/0035_api_match_dgs-info.res.bin')['matchFixedData']
        self.assertEqual(fixed, source)
        match = fixed['matchData']
        self.assertEqual(match['stageSetting']['stage']['id'], 1)
        self.assertEqual(match['stageSetting']['setId'], 1)
        self.assertEqual(match['rule']['gameTime'], 180)
        self.assertTrue(match['rule']['runeHuntSetting'])
        self.assertNotIn('territorySuppressionSetting', match['rule'])
        cpus = data['players'][1:]
        self.assertEqual(len(cpus), 11)
        for player in cpus:
            self.assertEqual(player['playerAi'], {'charaAiId': 3, 'assistAiId': 3})

    def test_room_switches_between_all_maps_and_modes_without_editing_the_default(self):
        session = prizm_server.PrizmSession(None, None)
        session.is_leader = session.is_battle_ready = True
        session.send_rpc = Mock()
        session.send_notification = Mock()
        default = custom_battle.CANNON_ESCORT_RULE_ID
        config = custom_battle.load_config()
        config.update(matchRuleId=default, localTeamSurvival=True, localCannonEscort=True)
        unpack = lambda data: msgpack.unpackb(data, raw=False, strict_map_key=False)
        with patch.object(custom_battle, 'load_config', return_value=config):
            session.on_custom_match_rpc(3, 7, 4001, 1, b'')
            self.assertEqual(unpack(session.send_rpc.call_args.args[-1])[2], {1: True, 2: default})
            for rule_id, (_, rule_type, stage_id, set_id) in custom_battle.RULE_SEEDS.items():
                session.on_custom_match_rpc(3, 7, 4035, 2, msgpack.packb({1: rule_id}))
                self.assertEqual(unpack(session.send_rpc.call_args.args[-1]), {1: 0})
                session.send_notification.assert_called_with(401, 4036, msgpack.packb({1: rule_id}))
                self.assertIsNone(custom_battle.pending_room_start())

                request = msgpack.packb({1: rule_id, 2: [], 3: [], 4: []})
                session.on_custom_match_rpc(3, 7, 4051, 3, request)
                self.assertEqual(unpack(session.send_rpc.call_args.args[-1]), {1: 0})
                session.send_notification.assert_called_with(401, 4052, msgpack.packb({1: rule_id}))
                pending = custom_battle.pending_room_start()
                self.assertEqual(pending['matchRuleId'], rule_id)
                self.assertFalse(custom_battle.publish_room_start('other-session', default))
                obj = custom_battle.local_start(rule_id=pending['matchRuleId'])
                match = obj['matchFixedData']['matchData']
                stage = match['stageSetting']
                self.assertEqual((match['rule']['matchRuleType'], stage['stage']['id'], stage['setId']),
                                 (rule_type, stage_id, set_id))
                shape = (6, 1) if rule_type == 5 else (2, 6)
                self.assertEqual(Counter(p['team'] for p in obj['players']),
                                 {team: shape[1] for team in range(shape[0])})
                self.assertEqual(len({p['playerChara']['charaId'] for p in obj['players']}),
                                 len(obj['players']))
                for cpu in obj['players'][1:]:
                    cid = cpu['playerChara']['charaId']
                    expected_ai = {1: 3, 2: custom_battle.ANTENNA_AI_BY_CHARA.get(cid, 2), 3: 2,
                                   4: custom_battle.CANNON_ESCORT_AI_BY_CHARA.get(cid, 2), 5: 2}[rule_type]
                    self.assertEqual(cpu['playerAi']['charaAiId'], expected_ai)
                self.assertEqual(config['matchRuleId'], default)
            session.on_custom_match_rpc(3, 7, 4011, 4, msgpack.packb({}))
        self.assertIsNone(custom_battle.pending_room_start())

    def test_room_catalogue_and_prizm_reject_unavailable_or_wrong_map(self):
        config = custom_battle.load_config()
        config.update(localTeamSurvival=True, localCannonEscort=True)
        session = prizm_server.PrizmSession(None, None)
        session.is_leader = session.is_battle_ready = True
        session.send_rpc = Mock()
        session.send_notification = Mock()
        unsupported = 99999999
        with patch.object(custom_battle, 'load_config', return_value=config):
            body, _ = bootstrap_server.response_for('/api/custom-match/info')
            catalogue = msgpack.unpackb(body, raw=False, strict_map_key=False)
            self.assertEqual({r['matchRuleId'] for r in catalogue['customMatchRuleSummaries']},
                             set(custom_battle.RULE_SEEDS))
            self.assertEqual({r['type'] for r in catalogue['matchRuleTypeInfo']}, {1, 2, 3, 4, 5})
            self.assertEqual(Counter(r['matchRuleType'] for r in catalogue['customMatchRuleSummaries']),
                             {1: 13, 2: 10, 3: 14, 4: 8, 5: 4})
            local_maps = {}
            for rule in catalogue['customMatchRuleSummaries']:
                if rule['matchRuleId'] >= 91000000 and rule['matchRuleType'] != 5:
                    local_maps.setdefault(rule['stage']['id'], set()).add(rule['matchRuleType'])
            self.assertEqual(local_maps, {
                3: {1, 3}, 6: {1, 3}, 8: {2, 3}, 13: {2, 4}, 15: {1, 2, 3, 4},
                112: {1, 2, 3, 4}, 202: {1, 3},
            })
            session.on_custom_match_rpc(3, 7, 4001, 1, b'')
            selected = session.match_rule_id
            session.on_custom_match_rpc(3, 7, 4035, 2, msgpack.packb({1: unsupported}))
            self.assertEqual(msgpack.unpackb(session.send_rpc.call_args.args[-1], strict_map_key=False), {1: 1})
            self.assertEqual(session.match_rule_id, selected)
            another = next(r for r in custom_battle.RULE_SEEDS if r != selected)
            session.on_custom_match_rpc(3, 7, 4051, 3, msgpack.packb({1: another, 2: [], 3: [], 4: []}))
            self.assertEqual(msgpack.unpackb(session.send_rpc.call_args.args[-1], strict_map_key=False), {1: 10})
        session.send_notification.assert_not_called()
        self.assertIsNone(custom_battle.pending_room_start())

    def test_last_hero_result_preserves_all_six_players_and_native_winner(self):
        uid = 'solo-test-player'
        players = [
            {'userId': uid if team == 0 else f'cpu-{team}', 'playerId': team + 1,
             'team': team, 'totalScore': 100 + team, 'totalScoreRanking': 6 - team}
            for team in range(6)
        ]
        match = {'finishCause': 3, 'winTeam': 5, 'soloBattleRoyaleResult': {'killLogs': []}}
        finish = {'battleMatchId': 'solo-test', 'result': {
            'matchResult': match, 'playerResults': players, 'overallResult': {},
        }}
        with patch.object(bootstrap_server, '_LOCAL_CUSTOM_RULE_TYPE', 5), \
                patch.object(bootstrap_server, '_LAST_DGS_FINISH', finish), \
                patch.object(bootstrap_server, '_load_register_user', return_value={'userId': uid}):
            battle = msgpack.unpackb(bootstrap_server.client_battle_finish_body('solo-test'),
                                     raw=False, strict_map_key=False)['battleResult']
            self.assertEqual(battle['matchResult'], match)
            self.assertEqual([row['team'] for row in battle['playerRanking']], [5, 4, 3, 2, 1, 0])
            self.assertEqual(battle['playerResult']['userId'], uid)
            with self.assertRaises(bootstrap_server.LastHeroSettlementError):
                bootstrap_server.client_battle_finish_body('another-match')

    def test_salty_port_uses_its_own_points_and_advertised_deck(self):
        rule_id = 11014001
        fixed = custom_battle.local_start(rule_id=rule_id, rng=random.Random(7))['matchFixedData']
        match = fixed['matchData']
        stage = match['stageSetting']
        catalogue = custom_battle._capture('session1/raw/0042_api_custom-match_info.res.bin')
        entry = next(row for row in catalogue['customMatchRuleSummaries']
                     if row['matchRuleId'] == rule_id)
        self.assertEqual(stage['stage'], entry['stage'])
        self.assertEqual((stage['setId'], stage['aiId']), (1, 1))
        self.assertEqual({row['skillId'] for row in match['rule']['drawSkillDecks'][0]['elements']},
                         set(entry['drawSkillIds']))
        crystals = [row for row in stage['gimmickSpawnSettings'] if row['gimmickId'] == 801]
        self.assertEqual({row['spawnPointGroupId'] for row in crystals}, set(range(1001, 1006)))
        self.assertNotIn(7, {row['spawnPointGroupId'] for row in stage['monsterSpawnSettings']})
        self.assertEqual(match['rule']['runeHuntSetting']['needRuneCount'], 12)

    def test_team_survival_requires_fixed_data_before_room_join_or_start(self):
        config = custom_battle.load_config()
        config.update(matchRuleId=custom_battle.TEAM_SURVIVAL_RULE_ID, localTeamSurvival=False)
        session = prizm_server.PrizmSession(None, None)
        session.is_leader = session.is_battle_ready = True
        session.send_rpc = Mock()
        session.send_notification = Mock()
        request = msgpack.packb({1: config['matchRuleId'], 2: [], 3: [], 4: []})
        presets = custom_battle.fighter_presets()
        with patch.object(custom_battle, 'load_config', return_value=config), \
                patch.object(custom_battle, 'fighter_presets', return_value=presets), \
                patch.object(custom_battle, '_capture', side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, 'team_survival_dgs_info'):
                custom_battle.local_start()
            session.on_custom_match_rpc(3, 7, 4001, 1, b'')
            response = msgpack.unpackb(session.send_rpc.call_args.args[-1], strict_map_key=False)
            self.assertEqual(response[3], 1)
            self.assertFalse(response[2][1])
            session.on_custom_match_rpc(3, 7, 4051, 2, request)
            response = msgpack.unpackb(session.send_rpc.call_args.args[-1], strict_map_key=False)
            self.assertEqual(response, {1: 1})
        session.send_notification.assert_not_called()

    def test_team_survival_local_start_uses_its_seed_and_cpu_ai(self):
        config = custom_battle.load_config()
        config.update(matchRuleId=custom_battle.TEAM_SURVIVAL_RULE_ID,
                      localTeamSurvival=True, gameTime=180)
        # A synthetic packet exercises plumbing only. It is never used as a real seed.
        stage = {'stage': {'id': 1}, 'setId': 2, 'aiId': 2,
                 'stageEventBehaviourTreeId': 4, 'monsterUnits': [{'id': 1}],
                 'monsterSpawnSettings': [{'spawnPointGroupId': 1}],
                 'gimmickSpawnSettings': [{'spawnPointGroupId': 250}],
                 'drawSkillChests': [{'id': 1}]}
        rule = {'matchRuleType': 3, 'teamCount': 2, 'teamPlayerCount': 6, 'gameTime': 300}
        event = {'eventNo': 1, 'event': {'type': 3}}
        match = {'rule': rule, 'stageSetting': stage, 'battleEventSetting': {'data': [event]}}
        fixed = {'matchFixedData': {'matchData': match}}
        read_capture = custom_battle._capture
        seed_name = custom_battle.RULE_SEEDS[config['matchRuleId']][0]
        with patch.object(custom_battle, 'load_config', return_value=config), \
                patch.object(custom_battle, '_capture', side_effect=lambda name: (
                    copy.deepcopy(fixed) if name == seed_name else read_capture(name))):
            with self.assertRaisesRegex(ValueError, 'Incomplete Team Survival'):
                custom_battle.room_rule()
            rule['battleRoyaleSetting'] = {'dropPowerStoneChestGimmickId': 391490,
                                           'playerEnableRespawnTime': 145,
                                           'survivalPhaseStartTime': 150,
                                           'survivalPhaseBgmId': 1}
            stage['setId'] = 1
            with self.assertRaisesRegex(ValueError, 'do not match rule'):
                custom_battle.room_rule()
            stage['setId'] = 2
            self.assertEqual(custom_battle.room_rule(), config['matchRuleId'])
            start = custom_battle.local_start(rng=random.Random(7))
        self.assertEqual(start['matchFixedData'], fixed['matchFixedData'])
        self.assertEqual([p['team'] for p in start['players']], [0] * 6 + [1] * 6)
        self.assertNotIn('playerAi', start['players'][0])
        self.assertTrue(all(p['playerAi'] == {'charaAiId': 2, 'assistAiId': 3}
                            for p in start['players'][1:]))

    def test_local_team_survival_runs_from_room_with_village_assets(self):
        config = custom_battle.load_config()
        rule_id = custom_battle.TEAM_SURVIVAL_RULE_ID
        config.update(matchRuleId=rule_id, localTeamSurvival=True, gameTime=180)
        archived_seed = custom_battle.RULE_SEEDS[rule_id][0]
        read_capture = custom_battle._capture

        def missing_official_seed(name):
            if name == archived_seed:
                raise FileNotFoundError(name)
            return read_capture(name)

        session = prizm_server.PrizmSession(None, None)
        session.is_leader = session.is_battle_ready = True
        session.send_rpc = Mock()
        session.send_notification = Mock()
        with patch.object(custom_battle, 'load_config', return_value=config), \
                patch.object(custom_battle, '_capture', side_effect=missing_official_seed):
            session.on_custom_match_rpc(3, 7, 4001, 1, b'')
            joined = msgpack.unpackb(session.send_rpc.call_args.args[-1], strict_map_key=False)
            self.assertEqual(joined[2], {1: True, 2: rule_id})
            request = msgpack.packb({1: rule_id, 2: [], 3: [], 4: []})
            session.on_custom_match_rpc(3, 7, 4051, 2, request)
            self.assertEqual(msgpack.unpackb(session.send_rpc.call_args.args[-1],
                                             strict_map_key=False), {1: 0})
            session.send_notification.assert_called_once_with(401, 4052, msgpack.packb({1: rule_id}))
            start = custom_battle.local_start(rng=random.Random(7))
            another = custom_battle.local_start(rng=random.Random(8))

        match = start['matchFixedData']['matchData']
        stage = match['stageSetting']
        rule = match['rule']
        self.assertEqual((stage['stage']['id'], stage['setId'], stage['aiId']), (1, 2, 2))
        self.assertNotEqual(stage['seed'], another['matchFixedData']['matchData']['stageSetting']['seed'])
        self.assertEqual((rule['matchRuleType'], rule['gameTime']), (3, 240))
        self.assertEqual(rule['respawnSetting']['respawnTime'], 5)
        self.assertEqual(rule['battleRoyaleSetting']['playerEnableRespawnTime'], 150)
        self.assertEqual(rule['battleRoyaleSetting']['survivalPhaseStartTime'], 150)
        self.assertNotIn('runeHuntSetting', rule)
        self.assertEqual([p['team'] for p in start['players']], [0] * 6 + [1] * 6)
        self.assertTrue(all(p['playerAi']['charaAiId'] == 2 for p in start['players'][1:]))

        event, = match['battleEventSetting']['data']
        self.assertEqual((event['eventStartTime'], event['event']['type']), (30, 3))
        ring_rows = event['event']['gimmickSpawnSettings']
        self.assertEqual([(r['spawnPointGroupId'], r['gimmickId']) for r in ring_rows],
                         [(2001, 391301), (2000, 391302)])
        self.assertEqual(event['event']['params'], [float(ring_rows[1]['gimmickId'])])
        spheres = [r for r in stage['gimmickSpawnSettings'] if 391491 <= r['gimmickId'] <= 391496]
        self.assertEqual({r['spawnPointGroupId'] for r in spheres}, {250, 251, 252})
        waves = Counter()
        for row in spheres:
            self.assertFalse(row['initialSpawn'])
            self.assertEqual(row['spawnCount'], row['maxSpawnCount'])
            waves[row['initialSpawnTime']] += row['spawnCount']
        self.assertEqual(waves, {5: 36, 35: 18, 70: 18, 105: 18, 140: 18})

    def test_cannon_escort_uses_astra_ruins_objectives_and_matching_cpu_trees(self):
        config = custom_battle.load_config()
        config.update(matchRuleId=custom_battle.CANNON_ESCORT_RULE_ID,
                      localCannonEscort=True, randomCpuCharacters=True)
        with patch.object(custom_battle, 'load_config', return_value=config):
            self.assertEqual(custom_battle.room_rule(), 14101101)
            response = custom_battle.local_start(rng=random.Random(24))
        match = response['matchFixedData']['matchData']
        rule, stage = match['rule'], match['stageSetting']
        self.assertEqual((rule['matchRuleType'], stage['stage']['id'], stage['setId'], stage['aiId']),
                         (4, 101, 2, 1))
        self.assertEqual(rule['gameTime'], cannon_escort.GAME_TIME)
        self.assertEqual(rule['tankEscortSetting']['overtimeDuration'], cannon_escort.OVERTIME_DURATION)
        self.assertEqual({row['skillId'] for deck in rule['drawSkillDecks'] for row in deck['elements']},
                         {1004, 1040, 1042, 1045, 1049, 1052, 1075, 1079, 1082})
        rows = stage['gimmickSpawnSettings']
        core_groups = {group for group, _, _, _ in cannon_escort.OBJECTIVES}
        self.assertEqual([(row['spawnPointGroupId'], row['gimmickId'], row['team'], row['spawnCount'])
                          for row in rows if row['spawnPointGroupId'] in core_groups],
                         list(cannon_escort.OBJECTIVES))
        self.assertEqual(Counter(p['team'] for p in response['players']), {0: 6, 1: 6})
        for player in response['players'][1:]:
            cid = player['playerChara']['charaId']
            self.assertEqual(player['playerAi']['charaAiId'],
                             custom_battle.CANNON_ESCORT_AI_BY_CHARA.get(cid, 2))

    def test_cannon_escort_rejects_a_capture_without_objectives(self):
        rule_id = custom_battle.CANNON_ESCORT_RULE_ID
        capture = custom_battle.RULE_SEEDS[rule_id][0]
        read = custom_battle._capture
        seed = cannon_escort.build(read, rule_id)
        seed['matchData']['stageSetting']['gimmickSpawnSettings'].pop(0)
        with patch.object(custom_battle, '_capture', side_effect=lambda name:
                          {'matchFixedData': seed} if name == capture else read(name)):
            with self.assertRaisesRegex(ValueError, 'Missing Cannon Escort objectives'):
                custom_battle._fixed_data(rule_id, use_local_cannon=True)

    def test_cannon_escort_settlement_uses_native_outcome_and_rejects_stale_matches(self):
        human = {'playerId': 1, 'team': 0, 'userId': 'human', 'totalScore': 42, 'totalScoreRanking': 1}
        cpu = {'playerId': 7, 'team': 1, 'userId': 'cpu', 'totalScore': 35, 'totalScoreRanking': 2}
        result = {'playerResults': [human, cpu], 'matchMvpPlayerId': 1,
                  'overallResult': {'tankRepairCountAverage': 2.0}}
        finish = {'battleMatchId': 'escort-test', 'result': result}
        with patch.object(bootstrap_server, '_LOCAL_CUSTOM_RULE_TYPE', 4), \
                patch.object(bootstrap_server, '_LAST_DGS_FINISH', finish), \
                patch.object(bootstrap_server, '_load_register_user', return_value={'userId': 'human'}):
            with self.assertRaises(bootstrap_server.CannonEscortSettlementError):
                bootstrap_server.client_battle_finish_body('escort-test')
            for cause, team, progress in ((11, 0, (100, 32)), (4, 1, (20, 45)),
                                          (4, -1, (0, 0)), (10, 1, (51, 52))):
                with self.subTest(cause=cause, team=team):
                    result['matchResult'] = {'finishCause': cause, 'winTeam': team,
                                             'resultType': 3 if team == -1 else 4, 'elapsedTime': 300.0,
                                             'tankEscortResult': {'progressCountA': progress[0],
                                                                  'progressCountB': progress[1]}}
                    data = bootstrap_server.client_battle_finish_body('escort-test')
                    battle = msgpack.unpackb(data, raw=False, strict_map_key=False)['battleResult']
                    self.assertEqual(battle['matchResult'], result['matchResult'])
                    self.assertEqual(battle['overallResult'], result['overallResult'])
                    self.assertEqual(battle['playerResult'], human)
                    self.assertEqual(battle['mvpPlayerInfo']['playerId'], 1)
            with self.assertRaisesRegex(bootstrap_server.CannonEscortSettlementError, 'another match'):
                bootstrap_server.client_battle_finish_body('different-test')
            bootstrap_server.remember_local_start(4)
            with self.assertRaises(bootstrap_server.CannonEscortSettlementError):
                bootstrap_server.client_battle_finish_body('escort-test')

    def test_native_settlement_selects_the_authenticated_player_instead_of_the_archive(self):
        players = [{'playerId': 1, 'team': 0, 'userId': 'main', 'totalScore': 42},
                   {'playerId': 2, 'team': 1, 'userId': 'guest', 'totalScore': 35}]
        finish = {'battleMatchId': 'two-users', 'result': {
            'playerResults': players, 'overallResult': {},
            'matchResult': {'finishCause': 4, 'winTeam': -1,
                            'tankEscortResult': {'progressCountA': 0, 'progressCountB': 0}}}}
        with patch.object(bootstrap_server, '_LOCAL_CUSTOM_RULE_TYPE', 4), \
                patch.object(bootstrap_server, '_LAST_DGS_FINISH', finish), \
                patch.object(bootstrap_server, '_load_register_user', return_value={'userId': 'archived'}):
            for player in players:
                with self.subTest(user=player['userId']):
                    data = msgpack.unpackb(bootstrap_server.client_battle_finish_body(
                        'two-users', user_id=player['userId']), raw=False, strict_map_key=False)
                    self.assertEqual(data['battleResult']['playerResult'], player)
                    self.assertEqual(len(data['battleResult']['playerRanking']), 2)
            with self.assertRaises(bootstrap_server.CannonEscortSettlementError):
                bootstrap_server.client_battle_finish_body('two-users', user_id='not-in-this-room')

    def test_crystal_settlement_uses_rune_hunt_result_and_averages(self):
        source = custom_battle._capture('session1/raw/0040_api_match_battle-finish.res.bin')
        archived = source['battleResult']
        match = archived['matchResult'].copy()
        match['elapsedTime'] = 100.0
        player = {**archived['playerResult'], 'userId': 'test-player', 'totalScore': 42}
        finish = {'result': {'matchResult': match, 'playerResults': [player]}}
        with patch.object(bootstrap_server, '_LAST_DGS_FINISH', finish), \
                patch.object(bootstrap_server, '_load_register_user', return_value={'userId': 'test-player'}):
            body = bootstrap_server.client_battle_finish_body()
        battle = msgpack.unpackb(body, raw=False, strict_map_key=False)['battleResult']
        self.assertEqual(battle['matchResult'], match)
        self.assertIn('totalRuneCountAverage', battle['overallResult'])
        self.assertNotIn('territorySuppressionCountAverage', battle['overallResult'])
        self.assertEqual(battle['playerRanking'][0]['score'], 42)

    def test_team_survival_settlement_preserves_native_outcome_and_ranking(self):
        survival = {'restPlayerCountA': 0, 'restPlayerCountB': 2, 'survivalPhaseKillLogs': []}
        match = {'finishCause': 7, 'winTeam': 1, 'resultType': 2, 'elapsedTime': 201.0,
                 'battleRoyaleResult': survival}
        human = {'playerId': 1, 'team': 0, 'userId': 'human', 'totalScore': 42,
                 'totalScoreRanking': 1, 'aliveTimeRanking': 2}
        cpu = {'playerId': 7, 'team': 1, 'userId': 'cpu', 'totalScore': 42,
               'totalScoreRanking': 1, 'aliveTimeRanking': 1}
        finish = {'result': {'matchResult': match, 'playerResults': [human, cpu],
                             'overallResult': {'survivalTimeAverage': 81.0},
                             'matchMvpPlayerId': 7}}
        with patch.object(bootstrap_server, '_LAST_DGS_FINISH', finish), \
                patch.object(bootstrap_server, '_load_register_user', return_value={'userId': 'human'}):
            body = bootstrap_server.client_battle_finish_body()
            response = msgpack.unpackb(body, raw=False, strict_map_key=False)
            battle = response['battleResult']
            self.assertEqual(battle['matchResult'], match)
            self.assertEqual(battle['playerResult'], human)
            self.assertEqual(battle['overallResult'], {'survivalTimeAverage': 81.0})
            self.assertEqual(battle['mvpPlayerInfo']['playerId'], 7)
            self.assertEqual([p['rank'] for p in battle['playerRanking']], [1, 1])
            self.assertEqual([p['userId'] for p in response['battleMembers']], ['human', 'cpu'])
            self.assertEqual(battle['playerResultSummaries'], [])
            draw = {**match, 'finishCause': 8, 'winTeam': -1, 'resultType': 3}
            finish['result'].update(matchResult=draw, matchMvpPlayerId=None)
            battle = msgpack.unpackb(bootstrap_server.client_battle_finish_body())['battleResult']
            self.assertEqual(battle['matchResult'], draw)
            self.assertNotIn('mvpPlayerInfo', battle)
            del finish['result']['overallResult']
            with self.assertRaises(bootstrap_server.TeamSurvivalSettlementError):
                bootstrap_server.client_battle_finish_body()

    def test_character_selection_copies_skills_and_loadout_together(self):
        presets = custom_battle.fighter_presets()
        for cid in presets:
            human = custom_battle.local_start(int(cid))['players'][0]
            self.assertEqual(human['playerChara']['charaId'], int(cid))
            self.assertEqual(human['battleParam'], presets[cid]['battleParam'])

    def test_start_does_not_mutate_archived_data_or_practice_ground(self):
        before = battle_lib.training_start(4)
        first = custom_battle.local_start()
        first['players'][0]['battleParam'].clear()
        first['matchFixedData']['matchData']['rule']['gameTime'] = -1
        second = custom_battle.local_start()
        self.assertTrue(second['players'][0]['battleParam'])
        self.assertGreater(second['matchFixedData']['matchData']['rule']['gameTime'], 0)
        self.assertEqual(battle_lib.training_start(4), before)
        self.assertEqual(before['matchFixedData']['matchData']['stageSetting']['stage']['id'], 7)

    def test_unsupported_characters_fail_instead_of_reusing_wrong_skills(self):
        with self.assertRaises(ValueError):
            custom_battle.local_start(999999)

    def test_active_account_hero_and_cosmetics_replace_archived_appearance(self):
        account = {'user': {'userId': 'local-user', 'name': 'Local', 'playerCharaId': 'owned-4'},
                   'charas': [{'userChara': {'userCharaId': 'owned-4', 'charaId': 4,
                               'equipSkinId': 404, 'equipSkinColorId': 40401,
                               'equipAccessoryInfo': {'weaponAccessoryId': 32000004001}}}]}
        before = copy.deepcopy(account)
        player = custom_battle.local_start(account=account)['players'][0]
        self.assertEqual(player['userId'], 'local-user')
        self.assertEqual(player['name'], 'Local')
        self.assertEqual(player['playerChara']['charaId'], 4)
        self.assertEqual(player['playerChara']['equipSkinId'], 404)
        self.assertEqual(player['playerChara']['equipSkinColorId'], 40401)
        self.assertEqual(player['battleParam'], custom_battle.fighter_presets()['4']['battleParam'])
        player['playerChara']['equipAccessoryInfo'].clear()
        self.assertEqual(account, before)

    def test_explicit_hero_does_not_inherit_another_heroes_cosmetics(self):
        account = {'user': {'playerCharaId': 'owned-4'},
                   'charas': [{'userChara': {'userCharaId': 'owned-4', 'charaId': 4,
                                            'equipSkinId': 404, 'equipSkinColorId': 40401}}]}
        player = custom_battle.local_start(1, account=account)['players'][0]
        self.assertEqual(player['playerChara'], custom_battle.local_start(1)['players'][0]['playerChara'])

    def test_active_hero_selection_overrides_room_default(self):
        account = {'user': {'playerCharaId': 'owned-1'},
                   'charas': [{'userChara': {'userCharaId': 'owned-1', 'charaId': 1}}]}
        player = custom_battle.local_start(account=account)['players'][0]
        self.assertEqual(player['playerChara']['charaId'], 1)
        self.assertEqual(player['battleParam'], custom_battle.fighter_presets()['1']['battleParam'])

    def test_active_owned_character_has_appearance_priority(self):
        account = {'user': {'playerCharaId': 'active-4'},
                   'charas': [{'userChara': {'userCharaId': 'other-4', 'charaId': 4,
                                            'equipSkinId': 401}},
                              {'userChara': {'userCharaId': 'active-4', 'charaId': 4,
                                            'equipSkinId': 404}}]}
        player = custom_battle.local_start(account=account)['players'][0]
        self.assertEqual(player['playerChara']['equipSkinId'], 404)

    def test_unsupported_account_hero_is_not_silently_replaced(self):
        account = {'user': {'playerCharaId': 'owned-999999'},
                   'charas': [{'userChara': {'userCharaId': 'owned-999999', 'charaId': 999999}}]}
        with self.assertRaises(ValueError):
            custom_battle.local_start(account=account)

    def test_random_cpus_keep_complete_compatible_presets(self):
        presets = custom_battle.fighter_presets()
        first = custom_battle.local_start(rng=random.Random(11))['players'][1:]
        second = custom_battle.local_start(rng=random.Random(12))['players'][1:]
        self.assertNotEqual([p['playerChara']['charaId'] for p in first],
                            [p['playerChara']['charaId'] for p in second])
        self.assertEqual(first, custom_battle.local_start(rng=random.Random(11))['players'][1:])
        for player in first + second:
            cid = str(player['playerChara']['charaId'])
            self.assertEqual(player['battleParam'], presets[cid]['battleParam'])
            self.assertEqual(player['playerChara']['equipSkinId'], presets[cid]['playerChara']['equipSkinId'])

    def test_fixed_cpu_configuration_is_still_supported(self):
        config = custom_battle.load_config()
        config['randomCpuCharacters'] = False
        with patch.object(custom_battle, 'load_config', return_value=config):
            cpus = custom_battle.local_start()['players'][1:]
        self.assertEqual([p['playerChara']['charaId'] for p in cpus], config['cpuCharaIds'])

    def test_invalid_configuration_is_rejected(self):
        for update in ({'cpuCharaIds': []}, {'matchRuleId': 13016001}, {'gameTime': 0},
                       {'randomCpuCharacters': 'true'}, {'localTeamSurvival': 1}):
            with self.subTest(update=update), patch.object(custom_battle.CONFIG_PATH.__class__, 'exists', return_value=True), patch.object(custom_battle.CONFIG_PATH.__class__, 'read_text') as read:
                import json
                read.return_value = json.dumps(update)
                # This case must not replace the separately read fighter library.
                with patch.object(custom_battle, 'fighter_presets', return_value={str(i): {} for i in (1, 3, 19, 22, 25, 32, 37)}):
                    with self.assertRaises(ValueError):
                        custom_battle.load_config()


if __name__ == '__main__':
    unittest.main()
