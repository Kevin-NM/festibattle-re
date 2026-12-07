"""Custom-room local-authority data, independent of the practice ground.

Competitive battle settings use local captures or configured local setups.
Fighter presets include both appearance/loadout AND their captured battle
parameters; swapping only charaId would give the new hero the old hero's skills.
"""
import copy
import json
import os
import random
import tempfile
import threading
import time
from pathlib import Path

import msgpack

import antenna_hack
import cannon_escort
import crystal_hunter
import custom_maps
import last_hero
import team_survival

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG_PATH = HERE / 'custom_battle.json'
ROOM_START_PATH = HERE / 'pending_custom_start.json'
ROOM_START_TTL = 300
_room_start_lock = threading.Lock()
ANTENNA_RULE_ID = 12016001
CRYSTAL_RULE_ID = 11001001
TEAM_SURVIVAL_RULE_ID = 13001001
CANNON_ESCORT_RULE_ID = 14101101
TEAM_SURVIVAL_AI_ID = 2
CANNON_ESCORT_AI_BY_CHARA = {cid: 400 + cid for cid in (1, 3, 5, 19, 22, 25, 32, 37)}
# Custom-room rule ID -> (competitive capture if known, rule type, stage ID, set ID).
RULE_SEEDS = {
    ANTENNA_RULE_ID: ('raw/0216_api_match_dgs-info.res.bin', 2, 16, 4),
    CRYSTAL_RULE_ID: ('session1/raw/0035_api_match_dgs-info.res.bin', 1, 1, 1),
    TEAM_SURVIVAL_RULE_ID: ('team_survival_dgs_info.res.bin', 3, 1, 2),
    CANNON_ESCORT_RULE_ID: ('cannon_escort_dgs_info.res.bin', 4, 101, 2),
    **{rid: (None, rule_type, layout[0], layout[1])
       for rule_type, module in enumerate((crystal_hunter, antenna_hack, team_survival,
                                           cannon_escort, last_hero), start=1)
       for rid, layout in module.LAYOUTS.items()},
}
CRYSTAL_AI_ID = 3
# The client resolves playerAi.charaAiId to the behaviour bundle chr_bbt_<id>.
# The antenna-mode trees are the 2xx family, authored per playable character
# (last two digits = charaId). The 0xx trees - including the live 0037
# capture's id 3 - belong to other rules: id 3 is a crystal/stone tree and
# never captures antennas, which is why both teams stayed at 0%.
ANTENNA_AI_BY_CHARA = {
    1: 201,
    3: 203,
    5: 205,
    19: 219,
    22: 222,
    25: 225,
    32: 232,
    37: 237,
}
# Eleven NPC slots; only those eight characters have an antenna tree.
DEFAULT_CPU_CHARAS = [1, 3, 19, 22, 25, 32, 37, 1, 19, 25, 32]
DEFAULTS = {
    'enabled': True,
    'matchRuleId': ANTENNA_RULE_ID,
    'playerCharaId': 4,
    'randomCpuCharacters': True,
    'cpuCharaIds': DEFAULT_CPU_CHARAS,
    'charaAiId': 201,
    'assistAiId': 3,
    'localTeamSurvival': False,
    'localCannonEscort': False,
}


def _capture(name):
    return msgpack.unpackb((ROOT / 'data' / 'capture' / name).read_bytes(),
                           raw=False, strict_map_key=False)


def _preset_of(player):
    return {key: copy.deepcopy(player[key]) for key in
            ('playerChara', 'battleParam', 'userIconPath', 'chatTexts')
            if key in player}


def fighter_presets():
    result = json.loads((ROOT / 'data' / 'chara_lib.json').read_text(encoding='utf-8'))
    # Live match captures carry complete presets for the matching NPCs
    # (2, 6, 19, 22, 25, 32, 37, ...). Add only heroes we did not already have.
    for source in (ROOT / 'data' / 'capture' / 'session1' / 'raw', ROOT / 'data' / 'capture' / 'raw'):
        for path in sorted(source.glob('*match_info.json')):
            try:
                live = json.loads(path.read_text(encoding='utf-8'))
                players = live['res']['players']
            except (OSError, KeyError, ValueError):
                continue
            for player in players:
                if player.get('playerType') != 2 or not player.get('battleParam'):
                    continue
                cid = str(player['playerChara']['charaId'])
                result.setdefault(cid, _preset_of(player))
    # Prefer the archived local account's full record for its original hero.
    for player in _capture('raw/0280_api_training_start.res.bin')['players']:
        if player['playerType'] == 1:
            result[str(player['playerChara']['charaId'])] = _preset_of(player)
    return result


def load_config():
    config = copy.deepcopy(DEFAULTS)
    if CONFIG_PATH.exists():
        config.update(json.loads(CONFIG_PATH.read_text(encoding='utf-8')))
    rule_id = config['matchRuleId']
    if type(rule_id) is not int or rule_id not in RULE_SEEDS:
        raise ValueError('Unknown local custom battle rule')
    presets = fighter_presets()
    for key in ('randomCpuCharacters', 'localTeamSurvival', 'localCannonEscort'):
        if type(config[key]) is not bool:
            raise ValueError(f'{key} must be a boolean')
    if str(config['playerCharaId']) not in presets:
        raise ValueError('Player character has no complete battle preset')
    cpu_ids = config['cpuCharaIds']
    if not isinstance(cpu_ids, list) or len(cpu_ids) != 11:
        raise ValueError('The 6v6 room requires exactly eleven CPU presets')
    if any(str(cid) not in presets for cid in cpu_ids):
        raise ValueError('CPU character has no complete battle preset')
    for key in ('charaAiId', 'assistAiId'):
        if type(config[key]) is not int or config[key] <= 0:
            raise ValueError(f'{key} must be a positive integer')
    if 'gameTime' in config and (type(config['gameTime']) is not int or config['gameTime'] <= 0):
        raise ValueError('gameTime must be a positive integer')
    return config


def _data_for_rule(rule_id, config, *, rng=None):
    if not config['enabled']:
        raise ValueError('Local custom battles are disabled')
    if type(rule_id) is not int or rule_id not in RULE_SEEDS:
        raise ValueError(f'Unsupported local custom battle rule {rule_id}')
    if (RULE_SEEDS[rule_id][1] == 4 and not config['randomCpuCharacters']
            and any(cid not in CANNON_ESCORT_AI_BY_CHARA for cid in config['cpuCharaIds'])):
        raise ValueError('CPU character has no Cannon Escort behavior tree')
    return _fixed_data(rule_id, use_local_survival=config['localTeamSurvival'],
                       use_local_cannon=config['localCannonEscort'], rng=rng)


def room_rule(rule_id=None):
    config = load_config()
    if rule_id is None:
        rule_id = config['matchRuleId']
    _data_for_rule(rule_id, config)
    return rule_id


def available_room_rules():
    """Playable choices, with the initial room selection first."""
    config = load_config()
    available = []
    for rule_id in dict.fromkeys((config['matchRuleId'], *RULE_SEEDS)):
        try:
            _data_for_rule(rule_id, config)
        except ValueError:
            continue
        available.append(rule_id)
    return available


def pending_room_start():
    try:
        pending = json.loads(ROOM_START_PATH.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    return pending if pending['expiresAt'] > time.time() else None


def publish_room_start(session_id, rule_id):
    """Bridge Prizm to the existing Android GET, which carries no room ID."""
    with _room_start_lock:
        current = pending_room_start()
        if current and current['sessionId'] != session_id:
            return False
        pending = {'sessionId': session_id, 'matchRuleId': rule_id,
                   'expiresAt': time.time() + ROOM_START_TTL}
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', delete=False,
                                         dir=ROOM_START_PATH.parent) as f:
            path = Path(f.name)
            try:
                json.dump(pending, f)
                f.close()
                os.replace(path, ROOM_START_PATH)
            finally:
                path.unlink(missing_ok=True)
        return True


def clear_room_start(session_id=None):
    with _room_start_lock:
        if session_id is None:
            ROOM_START_PATH.unlink(missing_ok=True)
            return
        pending = pending_room_start()
        if pending and pending['sessionId'] == session_id:
            ROOM_START_PATH.unlink(missing_ok=True)


def cpu_ai_id(chara_id, rule_id, config):
    if RULE_SEEDS[rule_id][1] == 1:
        return CRYSTAL_AI_ID
    if RULE_SEEDS[rule_id][1] in (3, 5):
        return TEAM_SURVIVAL_AI_ID
    if RULE_SEEDS[rule_id][1] == 4:
        return CANNON_ESCORT_AI_BY_CHARA.get(chara_id, TEAM_SURVIVAL_AI_ID)
    fallback = TEAM_SURVIVAL_AI_ID if config['randomCpuCharacters'] else config['charaAiId']
    return ANTENNA_AI_BY_CHARA.get(chara_id, fallback)


def _random_cpu_ids(presets, selected, rule, rng):
    team_size = rule['teamPlayerCount']
    count = rule['teamCount'] * team_size - 1
    pool = sorted(int(cid) for cid in presets if int(cid) != selected)
    if len(pool) < count:
        raise ValueError(f'Random battle needs {count} different CPU presets besides the player')
    objective_ai = {2: ANTENNA_AI_BY_CHARA, 4: CANNON_ESCORT_AI_BY_CHARA}.get(rule['matchRuleType'])
    if objective_ai is None:
        return rng.sample(pool, count)

    # Share the heroes with objective-specific trees between both teams. Fill
    # the other slots with distinct heroes using the generic combat tree.
    objective = [cid for cid in pool if cid in objective_ai]
    objective = rng.sample(objective, min(len(objective), count))
    support = rng.sample([cid for cid in pool if cid not in objective_ai], count - len(objective))
    first_objective_count = min(team_size - 1, (len(objective) + rng.randrange(2)) // 2)
    first_support_count = team_size - 1 - first_objective_count
    first = objective[:first_objective_count] + support[:first_support_count]
    second = objective[first_objective_count:] + support[first_support_count:]
    rng.shuffle(first)
    rng.shuffle(second)
    return first + second


def _fixed_data(rule_id, *, use_local_survival=False, use_local_cannon=False, rng=None):
    capture, rule_type, stage_id, stage_set_id = RULE_SEEDS[rule_id]
    source = f'capture/{capture}' if capture else 'local map setup'
    try:
        if capture is None:
            if (rule_type == 3 and not use_local_survival) or (rule_type == 4 and not use_local_cannon):
                raise ValueError('Local mode setup is disabled')
            entry = custom_maps.map_summary(ROOT, _capture, rule_id)
            if rule_type == 1:
                fixed = crystal_hunter.build(ROOT, _capture, entry, rng=rng)
            elif rule_type == 2:
                fixed = antenna_hack.build(ROOT, _capture, entry, rng=rng)
            elif rule_type == 3:
                fixed = team_survival.build(_capture, rule_id, rng=rng, root=ROOT, entry=entry)
            elif rule_type == 4:
                fixed = cannon_escort.build(_capture, rule_id, rng=rng, root=ROOT, entry=entry)
            else:
                fixed = last_hero.build(ROOT, _capture, entry, rng=rng)
            if stage_id != entry['stage']['id'] or stage_set_id != entry['stageSetId']:
                raise ValueError('Archived room summary does not match local map setup')
        else:
            try:
                fixed = _capture(capture)['matchFixedData']
            except FileNotFoundError:
                if rule_id == TEAM_SURVIVAL_RULE_ID and use_local_survival:
                    source = 'local Team Survival setup'
                    fixed = team_survival.build(_capture, rule_id, rng=rng)
                elif rule_id == CANNON_ESCORT_RULE_ID and use_local_cannon:
                    source = 'local Cannon Escort setup'
                    fixed = cannon_escort.build(_capture, rule_id, rng=rng)
                else:
                    raise
        match = fixed['matchData']
        rule = match['rule']
        stage = match['stageSetting']
        actual = (rule['matchRuleType'], rule['teamCount'], rule['teamPlayerCount'],
                  stage['stage']['id'], stage['setId'])
    except (OSError, KeyError, StopIteration, TypeError, ValueError, msgpack.UnpackException) as exc:
        raise ValueError(f'Rule {rule_id} requires complete battle data in {source}') from exc
    teams, per_team = (6, 1) if rule_type == 5 else (2, 6)
    if actual != (rule_type, teams, per_team, stage_id, stage_set_id):
        raise ValueError(f'Archived battle settings do not match rule {rule_id}')
    if rule_type == 3:
        setting = rule.get('battleRoyaleSetting')
        events = match.get('battleEventSetting')
        fields = ('dropPowerStoneChestGimmickId', 'playerEnableRespawnTime',
                  'survivalPhaseStartTime', 'survivalPhaseBgmId')
        placements = ('monsterUnits', 'monsterSpawnSettings', 'gimmickSpawnSettings', 'drawSkillChests')
        if ((rule_id == TEAM_SURVIVAL_RULE_ID and stage.get('aiId') != TEAM_SURVIVAL_AI_ID)
                or not isinstance(setting, dict)
                or any(type(setting.get(key)) is not int for key in fields)
                or (rule_id == TEAM_SURVIVAL_RULE_ID and not stage.get('stageEventBehaviourTreeId'))
                or any(not isinstance(stage.get(key), list) for key in placements)
                or not isinstance(events, dict) or not isinstance(events.get('data'), list)
                or not events['data']
                or any(not isinstance(event, dict) or not event.get('event') for event in events['data'])
                or rule.get('runeHuntSetting') is not None
                or rule.get('territorySuppressionSetting') is not None):
            raise ValueError(f'Incomplete Team Survival settings in {source}')
    if rule_type == 4:
        setting = rule.get('tankEscortSetting')
        rows = stage.get('gimmickSpawnSettings')
        if ((rule_id == CANNON_ESCORT_RULE_ID and stage.get('aiId') != 1) or not isinstance(setting, dict)
                or type(setting.get('overtimeDuration')) is not int
                or setting['overtimeDuration'] < 0
                or type(setting.get('overtimeOnRepairing')) is not bool
                or not isinstance(rows, list)
                or any(rule.get(key) is not None for key in (
                    'runeHuntSetting', 'territorySuppressionSetting', 'battleRoyaleSetting'))):
            raise ValueError(f'Incomplete Cannon Escort settings in {source}')
        groups = {row.get('spawnPointGroupId') for row in rows if isinstance(row, dict)
                  and type(row.get('gimmickId')) is int and row.get('initialSpawn') is True}
        if not {group for group, _, _, _ in cannon_escort.OBJECTIVES} <= groups:
            raise ValueError(f'Missing Cannon Escort objectives in {source}')
    return fixed


def local_start(chara_id=0, chara_type=1, *, account=None, rule_id=None, rng=None):
    config = load_config()
    if rule_id is None:
        rule_id = config['matchRuleId']
    fixed = _data_for_rule(rule_id, config, rng=rng or random)
    presets = fighter_presets()
    account = account or {}
    user = account.get('user') or {}
    entries = [entry.get('userChara') or {} for entry in account.get('charas', [])
               if isinstance(entry, dict)]
    active = next((entry for entry in entries
                   if entry.get('userCharaId') == user.get('playerCharaId')), {})
    selected = chara_id or active.get('charaId') or config['playerCharaId']
    appearance = active if active.get('charaId') == selected else next(
        (entry for entry in entries if entry.get('charaId') == selected), {})
    if str(selected) not in presets:
        raise ValueError(f'Character {selected} has no captured battle preset')
    rule = fixed['matchData']['rule']
    rule_type = rule['matchRuleType']
    if 'gameTime' in config and rule_type in (1, 2):
        rule['gameTime'] = config['gameTime']
    cpu_count = rule['teamCount'] * rule['teamPlayerCount'] - 1
    local_account = next(p for p in _capture('raw/0280_api_training_start.res.bin')['players']
                         if p['playerType'] == 1)
    if config['randomCpuCharacters']:
        cpu_ids = _random_cpu_ids(presets, selected, rule, rng or random)
    else:
        cpu_ids = config['cpuCharaIds'][:cpu_count]
    ids = [selected] + cpu_ids
    players = []
    for index, cid in enumerate(ids):
        is_human = index == 0
        uid = (user.get('userId') or local_account['userId']) if is_human else f'custom-cpu-{index:02d}'
        p = copy.deepcopy(presets[str(cid)])
        p.update(userId=uid, name=(user.get('name') or local_account['name']) if is_human else f'CPU {index:02d}',
                 playerId=index + 1, playerType=1 if is_human else 2,
                 team=index // rule['teamPlayerCount'], isBroadcasting=False)
        p['playerChara']['userId'] = uid
        if is_human:
            # Keep captured skills/stats paired; account cosmetics are independent.
            for key in ('equipSkinId', 'equipSkinColorId', 'equipAccessoryInfo', 'emotes'):
                if key in appearance:
                    p['playerChara'][key] = copy.deepcopy(appearance[key])
        # Presets keep the archived player's CDN icon. The image host does not
        # answer, and the result screen's texture load then faults the return
        # home with the restart dialog. Character portraits do not use this.
        p.pop('userIconPath', None)
        if not is_human:
            p['playerAi'] = {'charaAiId': cpu_ai_id(cid, rule_id, config),
                             'assistAiId': config['assistAiId']}
        players.append(p)
    return {'matchFixedData': fixed, 'players': players}
