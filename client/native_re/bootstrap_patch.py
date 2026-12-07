"""Apply the narrowly scoped account-selection fix to the local bootstrap source.

The baseline bootstrap and its local credentials are intentionally not in Git.
Only these credential-free edits are distributed with the native RE lab.
"""

EDITS = (
    ("def _apply_this_match(data, result):", "def _apply_this_match(data, result, user_id=None):"),
    ('uid = _load_register_user().get("userId")',
     'uid = user_id if user_id is not None else _load_register_user().get("userId")'),
    ("def _apply_team_survival_finish(data, result):",
     "def _apply_team_survival_finish(data, result, user_id=None):"),
    ('_apply_native_finish(data, result, TeamSurvivalSettlementError, "Team Survival")',
     '_apply_native_finish(data, result, TeamSurvivalSettlementError, "Team Survival", user_id)'),
    ("def _apply_native_finish(data, result, error_type, mode):",
     "def _apply_native_finish(data, result, error_type, mode, user_id=None):"),
    ("_apply_this_match(data, result)", "_apply_this_match(data, result, user_id)"),
    ("def client_battle_finish_body(battle_match_id=None):",
     "def client_battle_finish_body(battle_match_id=None, user_id=None):"),
    ('_apply_native_finish(data, result, CannonEscortSettlementError, "Cannon Escort")',
     '_apply_native_finish(data, result, CannonEscortSettlementError, "Cannon Escort", user_id)'),
    ('_apply_native_finish(data, result, LastHeroSettlementError, "Last Hero")',
     '_apply_native_finish(data, result, LastHeroSettlementError, "Last Hero", user_id)'),
    ("_apply_team_survival_finish(data, result)", "_apply_team_survival_finish(data, result, user_id)"),
)


def patched_source(source):
    for before, after in EDITS:
        if before in source and after not in source:
            source = source.replace(before, after)
        elif after not in source or before in source:
            raise ValueError("Unrecognized local bootstrap version; review the settlement functions")
    compile(source, "bootstrap_server.py", "exec")
    return source
