"""Local changes to the game's fixed-data (master) tables, for every language.

game_language.localized_fixed_data applies these after any translation, and
localize_check_version gives the changed tables their own hash, size and
data version, so the game downloads them again.

Current changes:

* 101 charas: collaboration heroes (Nyanko, Hatsune Miku, Levi, Emilia,
  Mikey, Misaka Mikoto, Rimuru, Eren) may be used as 3D models in the
  profile icon editor.  The original tables left canUse3dModelInUgc out for
  them only (licensing); the client then shows "コラボヒーローは使えません".
"""

# Bump when a change below changes its output, so cached bytes are rebuilt.
VERSION = 1
TYPES = {"101"}


def _charas(data):
    tables = data.get("fixedDataList") if isinstance(data, dict) else None
    rows = tables.get("charas") if isinstance(tables, dict) else None
    return rows if isinstance(rows, list) else []


def unlock_collab_3d_models(data):
    """Playable heroes usable in the editor get their 3D model too; returns
    the ids changed."""
    changed = []
    for row in _charas(data):
        if (isinstance(row, dict) and row.get("category") == 1 and row.get("canUseInUgc") is True
                and row.get("canUse3dModelInUgc") is not True):
            row["canUse3dModelInUgc"] = True
            changed.append(row.get("id"))
    return changed


def applies_to(data_type):
    return str(data_type) in TYPES


def apply(data_type, data):
    """Change a decoded table in place; True when anything changed."""
    if str(data_type) == "101":
        return bool(unlock_collab_3d_models(data))
    return False
