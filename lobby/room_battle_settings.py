"""Room-scoped overrides for the native match data."""

from collections import Counter
from dataclasses import dataclass


ROOM_TIMES = (0, 60, 120, 180, 240, 300)
STANDARD = "standard"
FAST_CHESTS = "fastChests"
FEWER_MONSTERS = "fewerMonsters"


@dataclass(frozen=True)
class BattleSettings:
    seconds: int = 0
    stage_preset: str = STANDARD


def _recurring_chests(stage):
    chest_ids = {row["chestGimmickId"] for row in stage["drawSkillChests"]}
    return [row for row in stage["gimmickSpawnSettings"]
            if row["gimmickId"] in chest_ids and row["spawnTime"] > 1
            and row["maxSpawnNumberOfTimes"] > 1 and row["team"] == -1]


def _wave(row):
    return row["monsterUnitId"], row["spawnTime"]


def stage_presets(match):
    stage = match["stageSetting"]
    presets = [STANDARD]
    if _recurring_chests(stage):
        presets.append(FAST_CHESTS)
    monsters = stage["monsterSpawnSettings"]
    if any(row["maxSpawnCount"] > 1 for row in monsters) or any(
        count > 1 for count in Counter(map(_wave, monsters)).values()
    ):
        presets.append(FEWER_MONSTERS)
    return presets


def apply_settings(match, settings, default_seconds):
    """Apply overrides to a fresh match payload, leaving map assets untouched."""
    rule = match["rule"]
    duration = settings.seconds or default_seconds
    survival = rule.get("battleRoyaleSetting")
    if survival and settings.seconds:
        # Keep the original split between preparation and survival when shortening a round.
        original_duration = rule["gameTime"]
        for key in ("playerEnableRespawnTime", "survivalPhaseStartTime"):
            cutoff = survival[key]
            survival[key] = min(duration - 1, cutoff * duration // original_duration)
    if rule.get("soloBattleRoyaleSetting"):
        rule["respawnSetting"]["respawnTime"] = duration + 1
    rule["gameTime"] = duration
    stage = match["stageSetting"]
    if settings.stage_preset == FAST_CHESTS:
        for row in _recurring_chests(stage):
            row["spawnTime"] = max(1, row["spawnTime"] // 2)
    elif settings.stage_preset == FEWER_MONSTERS:
        # Preserve each monster type and timing wave, including single bosses.
        rows = []
        single_groups = Counter()
        for row in stage["monsterSpawnSettings"]:
            if row["maxSpawnCount"] > 1:
                rows.append(dict(row, maxSpawnCount=(row["maxSpawnCount"] + 1) // 2))
            else:
                wave = _wave(row)
                if single_groups[wave] % 2 == 0:
                    rows.append(row)
                single_groups[wave] += 1
        stage["monsterSpawnSettings"] = rows
