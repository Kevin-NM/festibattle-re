#!/bin/sh
# Seed one asset bundle into the game's own download cache (EmbeddedVersionToName layout).
# Usage: seed_cache.sh <local_file> <relative_name> <version>
# Example: seed_cache.sh data/assets/a/__settings/x_<hash>.ab __settings/x.ab <hash>
# Device cache file becomes: files/cache/caches/<relative_name>.<version>
set -e
# Same environment overrides as server/local_settings.py.
ADB="${DGS_ADB:-C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe}"
DEV="${DGS_SERIAL:-127.0.0.1:16416}"
BASE="/sdcard/Android/data/jp.colopl.gvg/files/cache/caches"
LOCAL="$1"; REL="$2"; VER="$3"
[ -n "$LOCAL" ] && [ -n "$REL" ] && [ -n "$VER" ] || { echo "usage: $0 <local_file> <relative_name> <version>"; exit 2; }
DEST="$BASE/$REL.$VER"
MSYS_NO_PATHCONV=1 "$ADB" -s "$DEV" shell "mkdir -p \"\$(dirname '$DEST')\"" >/dev/null
MSYS_NO_PATHCONV=1 "$ADB" -s "$DEV" push "$LOCAL" "$DEST" | tail -1
"$ADB" -s "$DEV" shell "su -c 'chown u0_a55:ext_data_rw \"$DEST\" && chmod 660 \"$DEST\" && ls -l \"$DEST\"'"
