"""Local Antenna Hack maps using their authored objective and monster groups."""
from custom_maps import ANTENNA_CAPTURE, update_deck

# (stage, set, antennas, monster point groups, authored supporting objects)
LAYOUTS = {
    12101101: (101, 1, (1101, 1102, 1103), tuple(range(1, 10)),
               ((1, 1, 2), *((g, 1403, 1) for g in range(11, 15)))),
    12102101: (102, 1, (1101, 1102, 1103), (*range(1, 17), 18, 19, 20),
               ((1, 1, 6),)),
    12104101: (104, 1, (1040025, 1040026, 1040027), tuple(range(1, 18)), ((1, 1, 1),)),
    12105101: (105, 1, (1101, 1102, 1103), tuple(range(1, 16)), ()),
    12101201: (12, 1, (1101, 1102, 1103), tuple(range(1, 20)), ()),
    92008001: (8, 1, (1040025, 1040026, 1040027), tuple(range(1, 21)), ((1, 1, 1),)),
    92013001: (13, 1, (1101, 1102, 1103), tuple(range(1, 16)), ((1, 1, 12),)),
    92015001: (15, 1, (1101, 1102, 1103), tuple(range(1, 20)), ()),
    92011201: (112, 1, (1101, 1102, 1103), tuple(range(1, 20)), ()),
}


def build(root, capture, entry, *, rng=None):
    stage_id, set_id, antennas, monster_groups, extras = LAYOUTS[entry['matchRuleId']]
    fixed = capture(ANTENNA_CAPTURE)['matchFixedData']
    match = fixed['matchData']
    stage = match['stageSetting']
    update_deck(root, match['rule'], entry['drawSkillIds'])
    template = next(row for row in stage['gimmickSpawnSettings'] if row['spawnPointGroupId'] == 2)
    placements = [*zip((2, 3, 4), antennas, (1, 1, 1)), (4100, 2401, 4), *extras]
    stage.update(
        stage=entry['stage'], setId=set_id, aiId=entry['aiId'], stageEventBehaviourTreeId=0,
        gimmickSpawnSettings=[
            dict(template, id=120000 + group, groupId=120000 + group,
                 spawnPointGroupId=group, gimmickId=gimmick,
                 spawnCount=count, maxSpawnCount=count)
            for group, gimmick, count in placements
        ],
        monsterSpawnSettings=[
            {'spawnTime': 0 if index < len(monster_groups) // 2 else 90,
             'spawnPointGroupId': group, 'maxSpawnCount': 1,
             'monsterUnitId': 59 if index == len(monster_groups) - 1 else
                              42 if index < len(monster_groups) // 2 else 19}
            for index, group in enumerate(monster_groups)
        ],
    )
    # These sets all have authored Antenna event candidates (SelectablePoint type 2).
    match['battleEventSetting']['data'] = [
        row for row in match['battleEventSetting']['data'] if row['event']['type'] == 2
    ]
    if rng is not None:
        match['seed'] = rng.getrandbits(32)
    return fixed
