"""Archived rule summaries plus local IDs for stages missing from the archive."""
from statistics import mode

import msgpack

CATALOGUE_CAPTURE = 'session1/raw/0042_api_custom-match_info.res.bin'
CRYSTAL_CAPTURE = 'session1/raw/0035_api_match_dgs-info.res.bin'
ANTENNA_CAPTURE = 'raw/0216_api_match_dgs-info.res.bin'
SOLO_NAME = 'ラストヒーロー'

# Local rule ID -> (mode, stage, set, nav ID, archived rule supplying skills
# and audio, local stage label). An empty label keeps the archived stage name.
EXTRA_SUMMARIES = {
    91006001: (1, 6, 1, 1, 11014001, 'にゃんこ大戦争 コラボステージ'),
    93006002: (3, 6, 2, 2, 13014001, 'にゃんこ大戦争 コラボステージ'),
    92008001: (2, 8, 1, 1, 12104101, '初音ミク コラボステージ'),
    93008002: (3, 8, 2, 2, 13014001, '初音ミク コラボステージ'),
    92013001: (2, 13, 1, 1, 12105101, '進撃の巨人：孤島の街'),
    94013002: (4, 13, 2, 2, 14105101, '進撃の巨人：孤島の街'),
    92015001: (2, 15, 1, 1, 12101201, '決戦スタジアム'),
    91015002: (1, 15, 2, 2, 11012001, '決戦スタジアム'),
    93015003: (3, 15, 3, 3, 13212001, '決戦スタジアム'),
    94015004: (4, 15, 4, 4, 14012101, '決戦スタジアム'),
    91003001: (1, 3, 1, 2, 11005001, 'リゾート島'),
    93003002: (3, 3, 2, 2, 13005001, 'リゾート島'),
    92011201: (2, 112, 1, 1, 12101201, 'リベリオンスタジアム（MAO仕様）'),
    91011202: (1, 112, 2, 2, 11012001, 'リベリオンスタジアム（MAO仕様）'),
    93011203: (3, 112, 3, 3, 13212001, 'リベリオンスタジアム（MAO仕様）'),
    94011204: (4, 112, 4, 4, 14012101, 'リベリオンスタジアム（MAO仕様）'),
    91020201: (1, 202, 1, 1, 11002001, 'アオイの島：城下町（雪景色）'),
    93020202: (3, 202, 2, 2, 13002001, 'アオイの島：城下町（雪景色）'),
    95001003: (5, 1, 3, 3, 13001001, ''),
    95002003: (5, 2, 3, 3, 13002001, ''),
    95005003: (5, 5, 3, 3, 13005001, ''),
    95016005: (5, 16, 5, 5, 13016001, ''),
}


def extra_summaries(archived):
    by_id = {entry['matchRuleId']: entry for entry in archived}
    for rule_id, (rule_type, stage_id, set_id, ai_id, donor, stage_name) in EXTRA_SUMMARIES.items():
        entry = by_id.get(donor)
        if entry is None:
            continue
        stage = dict(entry['stage'], id=stage_id)
        if stage_name:
            stage.update(name=stage_name, mapPins=[])
        yield dict(entry, matchRuleId=rule_id, matchRuleType=rule_type,
                   stage=stage, stageSetId=set_id, aiId=ai_id,
                   name=SOLO_NAME if rule_type == 5 else entry['name'])


def map_summary(root, capture, rule_id):
    archived = capture(CATALOGUE_CAPTURE)['customMatchRuleSummaries']
    choices = extra_summaries(archived) if rule_id in EXTRA_SUMMARIES else archived
    entry = next(e for e in choices if e['matchRuleId'] == rule_id)
    stage, stage_set = entry['stage']['id'], entry['stageSetId']
    folder = root / 'data' / 'assets' / 'a' / 'stages' / f'stg_{stage:03d}'
    for native_id, suffix in ((stage_set, 'set_mft'), (entry['aiId'], 'level_ai_game')):
        prefix = f'stg_{stage:03d}_{native_id:03d}_{suffix}'
        if not any(folder.glob(f'{prefix}_*.ab')):
            raise ValueError(f'{prefix} native bundle is missing')
    return entry


def update_deck(root, rule, allowed_skill_ids):
    deck = rule['drawSkillDecks'][0]
    path = root / 'data' / 'assets' / 'api' / 'fixed-data' / 'load' / '302.msgpack'
    skills = msgpack.unpackb(path.read_bytes(), raw=False, strict_map_key=False)
    rarity = {row['id']: row['rarity'] for row in skills['fixedDataList']['skills']}
    weights = {row['skillId']: row['count'] for row in deck['elements']}
    by_rarity = {}
    for skill, weight in weights.items():
        by_rarity.setdefault(rarity[skill], []).append(weight)
    fallback = {1: 52, 2: 30, 3: 4, 4: 7, 5: 1}
    fallback.update({rank: mode(values) for rank, values in by_rarity.items()})
    deck['elements'] = [
        {'skillId': skill, 'count': weights.get(skill, fallback[rarity[skill]])}
        for skill in allowed_skill_ids
    ]
