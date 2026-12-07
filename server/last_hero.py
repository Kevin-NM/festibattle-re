"""Local six-player Last Hero using the client's native solo rules."""
from custom_maps import CRYSTAL_CAPTURE, update_deck
from team_survival import _gimmick_spawn, _monster_spawn

# (stage, set, regular-monster count, (gold group, count),
#  boss group, (sphere opening count, later count), wire count)
LAYOUTS = {
    95001003: (1, 3, 15, (2, 3), 3, (9, 6), 4),
    95002003: (2, 3, 15, (21, 5), 30, (9, 6), 4),
    95005003: (5, 3, 17, (2, 3), 3, (8, 10), 3),
    95016005: (16, 5, 16, (2, 3), 3, (5, 5), 4),
}
SPHERE = 391497
DROP_SPHERE = 391498
GAME_TIME = 240


def build(root, capture, entry, *, rng=None):
    _, set_id, regulars, (gold_group, golds), boss, (opening, later), wires = (
        LAYOUTS[entry['matchRuleId']])
    fixed = capture(CRYSTAL_CAPTURE)['matchFixedData']
    match = fixed['matchData']
    rule, stage = match['rule'], match['stageSetting']
    update_deck(root, rule, entry['drawSkillIds'])
    rule.pop('runeHuntSetting')
    rule.update(
        matchRuleType=5, teamCount=6, teamPlayerCount=1, gameTime=GAME_TIME,
        respawnSetting=dict(rule['respawnSetting'], respawnTime=GAME_TIME + 1),
        teamMvpScoreId=None, teamMvpAchievementId=None, deathPointGimmickId=None,
        soloBattleRoyaleSetting={
            'defaultPowerStoneChestGimmickIds': [SPHERE],
            'dropPowerStoneChestGimmickId': DROP_SPHERE,
            'gradePointValuationGroups': [], 'gradePointValuationDetails': [],
        },
        commonCharaAbilityIds=[aid for aid in rule['commonCharaAbilityIds']
                              if aid not in (900007, 900030)],
    )
    match['battleEventSetting'] = {'data': []}
    # These solo sets have a single authored ring anchor in group 2000 and
    # two distinct groups of sphere locations. Keep ranked grade tables empty.
    stage.update(
        stage=entry['stage'], setId=set_id, aiId=entry['aiId'], stageEventBehaviourTreeId=0,
        gimmickSpawnSettings=[
            _gimmick_spawn(9500001, 1, 1, wires),
            _gimmick_spawn(9500002, 4101, 2401, 6),
            _gimmick_spawn(9500003, 2000, 391391, 1, initial=False, time=20),
            _gimmick_spawn(9500006, 2000, 391392, 1, initial=False, time=18),
            _gimmick_spawn(9500004, 2001, SPHERE, opening, initial=False, time=5),
            _gimmick_spawn(9500005, 2002, SPHERE, later, initial=False, time=65),
        ],
        monsterSpawnSettings=[
            dict(_monster_spawn(1, 1, 0), maxSpawnCount=regulars),
            dict(_monster_spawn(gold_group, 21, 45), maxSpawnCount=golds),
            _monster_spawn(boss, 56, 90),
        ],
    )
    if rng is not None:
        match['seed'] = rng.getrandbits(32)
    return fixed
