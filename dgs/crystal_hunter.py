"""Local Crystal Hunter layouts for the additional archived custom-room maps."""
from itertools import cycle

from custom_maps import CRYSTAL_CAPTURE, update_deck

# (stage, set, crystal point counts from group 1001, monster counts from group 1,
#  additional placements). Counts come from each stage's Unity set manifest.
LAYOUTS = {
    11002001: (2, 1, (12, 13, 54, 13, 5, 8), (4, 2, 2, 1, 1, 2, 2),
               ((1, 1, 8),)),
    11004001: (4, 2, (9, 9, 13, 23, 6), (4, 4, 2, 2, 1, 4), ()),
    11005001: (5, 2, (6, 6, 7, 7, 10, 13), (1, 1, 1, 1, 1, 1, 1), ()),
    11012001: (12, 2, (7, 7, 14, 12, 12, 12), (1, 1, 1, 1, 1, 1, 1), ()),
    11014001: (14, 1, (12, 15, 12, 11, 12), (1, 1, 1, 1, 1, 5, 0),
               ((118, 1403, 2),)),
    11016001: (16, 2, (6, 6, 12, 9, 9, 12), (1, 1, 1, 1, 1, 1, 1), ()),
    11204001: (204, 2, (12, 12, 5, 8, 4, 13, 13), (4, 4, 2, 1, 1, 4, 4), ()),
    91006001: (6, 1, (12, 15, 12, 11, 12), (1, 1, 1, 1, 1, 5, 0), ((118, 1403, 2),)),
    91015002: (15, 2, (7, 7, 14, 12, 12, 12), (1, 1, 1, 1, 1, 1, 1), ()),
    91003001: (3, 1, (3, 3, 7, 7, 10, 13, 3, 3), (1, 1, 1, 1, 1, 1, 1), ()),
    91011202: (112, 2, (7, 7, 14, 12, 12, 12), (1, 1, 1, 1, 1, 1, 1), ()),
    91020201: (202, 1, (12, 13, 54, 13, 5, 8), (4, 2, 2, 1, 1, 2, 2),
               ((1, 1, 8),)),
}

def build(root, capture, entry, *, rng=None):
    _, set_id, crystal_counts, monster_counts, placements = LAYOUTS[entry['matchRuleId']]
    fixed = capture(CRYSTAL_CAPTURE)['matchFixedData']
    match = fixed['matchData']
    stage = match['stageSetting']
    update_deck(root, match['rule'], entry['drawSkillIds'])

    # Keep the Village crystal wave timings. In later waves, rotate through
    # the additional neutral groups in this map, bounded by authored points.
    neutral_groups = cycle(range(1003, 1001 + len(crystal_counts)))
    waves = []
    for row in stage['gimmickSpawnSettings']:
        if row['gimmickId'] != 801:
            continue
        group = row['spawnPointGroupId']
        if group == 1003:
            group = next(neutral_groups)
        capacity = crystal_counts[group - 1001]
        row.update(spawnPointGroupId=group, spawnCount=min(row['spawnCount'], capacity),
                   maxSpawnCount=min(row['maxSpawnCount'], capacity))
        waves.append(row)
    for group, gimmick, count in ((4100, 2401, 4), *placements):
        waves.append({
            'id': 102000 + group, 'groupId': 102, 'spawnPointGroupId': group,
            'gimmickId': gimmick, 'initialSpawn': True, 'initialSpawnTime': 0,
            'spawnTime': 0, 'spawnCount': count, 'maxSpawnCount': count,
            'maxSpawnNumberOfTimes': 1, 'team': -1,
        })

    monster_capacity = dict(enumerate(monster_counts, start=1))
    monsters = []
    for row in stage['monsterSpawnSettings']:
        capacity = monster_capacity.get(row['spawnPointGroupId'], 0)
        if capacity:
            monsters.append(dict(row, maxSpawnCount=min(row['maxSpawnCount'], capacity)))
    stage.update(stage=entry['stage'], setId=set_id, aiId=entry['aiId'],
                 stageEventBehaviourTreeId=0, monsterSpawnSettings=monsters,
                 gimmickSpawnSettings=waves)
    # The captured Village event schedule references Village-specific groups.
    # Crystal collection, countdown, death drops and skill chests are native.
    match['battleEventSetting'] = {'data': []}
    if rng is not None:
        match['seed'] = rng.getrandbits(32)
    return fixed
