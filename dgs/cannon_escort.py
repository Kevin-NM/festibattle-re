"""Local Astra Ruins Cannon Escort setup using existing Unity assets."""

from custom_maps import CATALOGUE_CAPTURE, CRYSTAL_CAPTURE, update_deck

# Provisional local timing. The native match systems implement overtime.
GAME_TIME = 300
OVERTIME_DURATION = 30
OVERTIME_ON_REPAIRING = True

# (authored spawn point group, fixed-data gimmick, team, count)
OBJECTIVES = (
    (1000, 2001, -1, 1),
    (1011, 4101003, 0, 1), (1012, 4101005, 0, 1),
    (1021, 4101007, 1, 1), (1022, 4101009, 1, 1),
    (1003, 4101023, 0, 1), (1004, 4101023, 1, 1),
)


# (stage, set, gates/switches keyed to native team and cable IDs, base objects)
PALACE_GATES = ((1021, 4105003, 0, 1), (1022, 4105005, 0, 1),
                (1011, 4105007, 1, 1), (1012, 4105009, 1, 1))
STADIUM_GATES = ((1011, 1201007, 0, 1), (1012, 1201008, 0, 1),
                 (1021, 1201009, 1, 1), (1022, 1201010, 1, 1))
LAYOUTS = {
    14102101: (102, 2, ((1021, 4102001, 0, 1), (1022, 4102002, 0, 1),
                       (1011, 4102003, 1, 1), (1012, 4102004, 1, 1)),
               ((1, 1, -1, 6), (4100, 2401, -1, 4))),
    14105101: (105, 2, PALACE_GATES, ((4100, 2401, -1, 2),)),
    14012101: (12, 4, STADIUM_GATES, ((1, 1, -1, 2), (4100, 2401, -1, 4))),
    14016001: (16, 1, ((1011, 4106009, 0, 1), (1012, 4106025, 0, 1),
                       (1021, 4106009, 1, 1), (1022, 4106025, 1, 1)),
               ((1, 1, -1, 2), (4100, 2401, -1, 2))),
    94013002: (13, 2, PALACE_GATES, ((4100, 2401, -1, 2),)),
    94015004: (15, 4, STADIUM_GATES, ((1, 1, -1, 2), (4100, 2401, -1, 4))),
    94011204: (112, 4, STADIUM_GATES, ((1, 1, -1, 2), (4100, 2401, -1, 4))),
}


def _spawn_placements():
    placements = [*OBJECTIVES, (1, 1, -1, 4), (4100, 2401, -1, 4)]
    placements.extend((group, 1403, -1, 1) for group in range(11, 15))
    placements.extend(((15, 4101001, -1, 6), (16, 4101002, -1, 2),
                       (37, 4101026, -1, 1), (38, 4101027, -1, 1)))
    # Each warp's master-data offset matches the paired scene point.
    for pair in range(6):
        group, gimmick, team = 23 + pair * 2, 4101011 + pair * 2, pair % 2
        placements.extend(((group, gimmick, team, 1), (group + 1, gimmick + 1, team, 1)))
    return placements


def _spawn(row_id, group, gimmick, team, count, *, interval=0):
    return {
        'id': row_id, 'groupId': row_id, 'spawnPointGroupId': group,
        'gimmickId': gimmick, 'team': team, 'initialSpawn': True,
        'initialSpawnTime': 0, 'spawnTime': interval, 'spawnCount': count,
        'maxSpawnCount': count, 'maxSpawnNumberOfTimes': 1 if interval == 0 else 20,
    }


def build(capture, rule_id, *, rng=None, root=None, entry=None):
    if entry is None:
        catalogue = capture(CATALOGUE_CAPTURE)['customMatchRuleSummaries']
        entry = next(item for item in catalogue if item['matchRuleId'] == rule_id)
    fixed = capture(CRYSTAL_CAPTURE)['matchFixedData']
    match = fixed['matchData']
    rule = match['rule']
    stage = match['stageSetting']

    # The catalogue gives the native skill IDs. The weights and chest tiers
    # come from the captured deck with the same skill entries.
    deck = rule['drawSkillDecks'][0]
    if rule_id in LAYOUTS:
        update_deck(root, rule, entry['drawSkillIds'])
    else:
        deck['elements'] = [row for row in deck['elements'] if row['skillId'] in entry['drawSkillIds']]
        if {row['skillId'] for row in deck['elements']} != set(entry['drawSkillIds']):
            raise ValueError('Astra Ruins deck is missing a captured skill')

    rule.pop('runeHuntSetting')
    rule.update(
        matchRuleType=entry['matchRuleType'], gameTime=GAME_TIME,
        tankEscortSetting={'overtimeDuration': OVERTIME_DURATION,
                           'overtimeOnRepairing': OVERTIME_ON_REPAIRING},
        commonCharaAbilityIds=[aid for aid in rule['commonCharaAbilityIds']
                              if aid not in (900007, 900030)],
    )
    # Shared damage, healing, KO, skill and final result scoring.
    score_ids = {10003, 10004, 10005, 10006, 10007, 10014, 10017, 10018, 10025}
    rule['statsValuations'] = [row for row in rule['statsValuations']
                              if row.get('scoreId') in score_ids]
    rule['statsResultValuations'] = [row for row in rule['statsResultValuations']
                                    if row.get('scoreId') == 20001]
    score_ids.update((20001, rule['teamMvpScoreId']))
    rule['scores'] = [row for row in rule['scores'] if row['id'] in score_ids]
    # Crystal-mode notifications and bonus events do not apply here.
    notification_ids = {row.get('notificationId') for row in rule['statsValuations']}
    rule['notifications'] = [row for row in rule['notifications'] if row['id'] in notification_ids]
    rule['finePlays'] = []
    for row in rule['statsValuations']:
        row.pop('finePlayId', None)

    gimmicks = [_spawn(1410100 + group, group, gimmick, team, count)
                for group, gimmick, team, count in _spawn_placements()]
    for group, gimmick, team, count in (
        (17, 901, -1, 6), (18, 902, -1, 1), (19, 901, -1, 6), (20, 902, -1, 1),
        (21, 901, 0, 2), (22, 901, 1, 2), (35, 903, -1, 1), (36, 903, -1, 1),
    ):
        gimmicks.append(_spawn(1410100 + group, group, gimmick, team, count,
                               interval=30 if group not in (21, 22) else 0))
    if rule_id in LAYOUTS:
        _, _, gates, extras = LAYOUTS[rule_id]
        placements = [(1000, 2001, -1, 1), *gates, (1003, 2201, 0, 1),
                      (1004, 2201, 1, 1), *extras]
        gimmicks = [_spawn(1410100 + group, group, gimmick, team, count)
                    for group, gimmick, team, count in placements]
        # On these maps the native neutral chest groups differ.
        if entry['stage']['id'] in (12, 15, 16):
            for group, gimmick, count in ((17, 901, 4), (18, 902, 1),
                                          (19, 901, 4), (20, 902, 1),
                                          (35, 903, 1), (36, 903, 1)):
                gimmicks.append(_spawn(1410100 + group, group, gimmick, -1, count, interval=30))
    stage.update(
        stage=entry['stage'], setId=entry['stageSetId'], aiId=entry['aiId'],
        stageEventBehaviourTreeId=0, monsterUnits=[], monsterSpawnSettings=[],
        gimmickSpawnSettings=gimmicks,
    )
    fixed['monsters'] = []
    match['battleEventSetting'] = {'data': []}
    if rng is not None:
        match['seed'] = rng.getrandbits(32)
    return fixed
