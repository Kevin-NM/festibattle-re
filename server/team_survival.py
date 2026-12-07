"""Local Team Survival layouts using existing client battle assets."""
from custom_maps import CATALOGUE_CAPTURE, CRYSTAL_CAPTURE, update_deck

GAME_TIME = 240
SURVIVAL_PHASE_START = 150
SHRINK_START = 30
SHRINK_AREA_ID = 391301
SHRINK_DESTINATION_ID = 391302
POWER_SPHERE_IDS = range(391491, 391497)
POWER_SPHERE_WAVES = ((5, 2), (35, 1), (70, 1), (105, 1), (140, 1))
# (stage, set, float group, float count, sphere groups, monster groups, arena objects)
LAYOUTS = {
    13002001: (2, 2, 4101, 12, range(201, 213), range(1, 23), ((1, 1, 14), (118, 1403, 4))),
    13004001: (4, 1, 4101, 12, range(201, 213), range(1, 9), ()),
    13005001: (5, 1, 4101, 12, range(201, 226), range(1, 18), ()),
    13204001: (204, 1, 4101, 12, range(201, 213), range(1, 9), ()),
    13212001: (12, 3, 4100, 12, range(201, 221), range(1, 20), ()),
    13016001: (16, 3, 4100, 4, (), range(1, 20), ((1, 1, 4),)),
    13014001: (14, 2, 4101, 12, range(201, 221), (*range(1, 7), *range(11, 18)), ((118, 1403, 2),)),
    93006002: (6, 2, 4101, 12, range(201, 221), (*range(1, 7), *range(11, 18)), ((118, 1403, 2),)),
    93008002: (8, 2, 4100, 12, range(201, 221), range(1, 21), ()),
    93015003: (15, 3, 4100, 12, range(201, 221), range(1, 20), ()),
    93003002: (3, 2, 4101, 12, range(201, 226), range(1, 18), ()),
    93011203: (112, 3, 4100, 12, range(201, 221), range(1, 20), ()),
    93020202: (202, 2, 4101, 12, range(201, 213), range(1, 23), ((1, 1, 14), (117, 1403, 4))),
}


def _gimmick_spawn(row_id, point_group, gimmick, count, *, time=0, initial=True):
    return {
        'id': row_id, 'groupId': row_id, 'spawnPointGroupId': point_group,
        'gimmickId': gimmick, 'initialSpawn': initial, 'initialSpawnTime': time,
        'spawnTime': 0, 'spawnCount': count, 'maxSpawnCount': count,
        'maxSpawnNumberOfTimes': 1, 'team': -1,
    }


def _monster_spawn(point_group, unit, time):
    return {'spawnTime': time, 'spawnPointGroupId': point_group,
            'monsterUnitId': unit, 'maxSpawnCount': 1}


def build(capture, rule_id, *, rng=None, root=None, entry=None):
    if entry is None:
        catalogue = capture(CATALOGUE_CAPTURE)['customMatchRuleSummaries']
        entry = next(item for item in catalogue if item['matchRuleId'] == rule_id)
    fixed = capture(CRYSTAL_CAPTURE)['matchFixedData']
    match = fixed['matchData']
    stage = match['stageSetting']
    rule = match['rule']
    deck_skills = {element['skillId'] for deck in rule['drawSkillDecks']
                   for element in deck['elements']}
    if rule_id in LAYOUTS:
        update_deck(root, rule, entry['drawSkillIds'])
    elif deck_skills != set(entry['drawSkillIds']):
        raise ValueError('Local Team Survival draw skills no longer match the Village deck')

    rule.pop('runeHuntSetting')
    rule.update(
        matchRuleType=entry['matchRuleType'], gameTime=GAME_TIME,
        battleRoyaleSetting={
            'dropPowerStoneChestGimmickId': 391490,
            'playerEnableRespawnTime': SURVIVAL_PHASE_START,
            'survivalPhaseStartTime': SURVIVAL_PHASE_START,
            'survivalPhaseBgmId': 200030,
        },
        commonCharaAbilityIds=[ability_id for ability_id in rule['commonCharaAbilityIds']
                               if ability_id not in (900007, 900030)],
    )
    # Shared damage, healing, KO, survival, and monster/skill scoring.
    score_ids = {10003, 10004, 10005, 10006, 10007, 10012, 10014, 10017, 10018,
                 10019, 10023, 10025, 10103}
    rule['statsValuations'] = [row for row in rule['statsValuations']
                              if row.get('scoreId') in score_ids]
    result_score_ids = {20001, 20004}
    rule['statsResultValuations'] = [row for row in rule['statsResultValuations']
                                    if row.get('scoreId') in result_score_ids]
    score_ids.update(result_score_ids, (rule['teamMvpScoreId'],))
    rule['scores'] = [row for row in rule['scores'] if row['id'] in score_ids]
    for row in rule['scores']:
        if row['id'] == 10012:
            row['point'] = 100

    # These are authored Village set-2 point groups. The native spawner
    # chooses positions within each sphere group using the match seed.
    gimmicks = [
        _gimmick_spawn(1300101, 1, 1, 13),      # Wire points
        _gimmick_spawn(1300102, 118, 1403, 4),  # Healing spots
        _gimmick_spawn(1300103, 4101, 2401, 12),  # Starting platforms
    ]
    for group in (250, 251, 252):
        for index, gimmick in enumerate(POWER_SPHERE_IDS):
            for wave, (time, count) in enumerate(POWER_SPHERE_WAVES):
                gimmicks.append(_gimmick_spawn(
                    1301000 + group * 100 + index * 10 + wave, group, gimmick, count,
                    time=time, initial=False,
                ))

    monsters = [_monster_spawn(group, 1, 0) for group in range(1, 17)]
    monsters.extend(_monster_spawn(group, 21, 60) for group in range(17, 23))
    monsters.append(_monster_spawn(202, 56, 90))
    if rule_id in LAYOUTS:
        _, _, float_group, floats, spheres, monster_groups, arena = LAYOUTS[rule_id]
        gimmicks = [_gimmick_spawn(1300000 + group, group, gimmick, count)
                    for group, gimmick, count in ((float_group, 2401, floats), *arena)]
        for index, group in enumerate(spheres):
            for wave, (time, _) in enumerate(POWER_SPHERE_WAVES):
                gimmick = POWER_SPHERE_IDS[(index + wave) % len(POWER_SPHERE_IDS)]
                gimmicks.append(_gimmick_spawn(1310000 + group * 10 + wave, group, gimmick, 1,
                                               time=time, initial=False))
        monsters = [_monster_spawn(group, 1 if index < len(monster_groups) // 2 else 21,
                                   0 if index < len(monster_groups) // 2 else 60)
                    for index, group in enumerate(monster_groups[:-1])]
        monsters.append(_monster_spawn(monster_groups[-1], 56, 90))
    stage.update(
        stage=entry['stage'], setId=entry['stageSetId'], aiId=entry['aiId'],
        stageEventBehaviourTreeId=0 if rule_id in LAYOUTS else 31,
        monsterUnits=[unit for unit in stage['monsterUnits'] if unit['id'] in (1, 21, 56)],
        monsterSpawnSettings=monsters, gimmickSpawnSettings=gimmicks,
        seed=rng.getrandbits(32) if rng is not None else 0,
    )
    # The SafeArea event selects one of group 2000's authored destinations.
    # Its first parameter must name the locator gimmick from the spawn rows.
    match['battleEventSetting'] = {'data': [{
        'eventNo': 1, 'eventStartTime': SHRINK_START,
        'event': {
            'id': 3, 'type': 3,
            'gimmickSpawnSettings': [
                _gimmick_spawn(1300201, 2001, SHRINK_AREA_ID, 1, initial=False),
                _gimmick_spawn(1300202, 2000, SHRINK_DESTINATION_ID, 1, initial=False),
            ],
            'liveVoteEventDecorationTextId': 0,
            'eventAnnounceNotificationId': 0, 'eventStartNotificationId': 0,
            'eventAnnounceSeId': 0, 'eventStartSeId': 0,
            'params': [float(SHRINK_DESTINATION_ID)], 'levelSettings': [],
        },
    }]}
    if rule_id in LAYOUTS and rng is not None:
        match['seed'] = stage.pop('seed')
    return fixed
