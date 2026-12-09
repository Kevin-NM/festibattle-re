#!/bin/sh
# Reboot the game, wait, tap TAP TO START, capture logcat + screenshot.
# Usage: boot_capture.sh <tag> [pre_tap_wait] [post_tap_wait]
ADB="C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe"
DEV="127.0.0.1:16416"
OUT="$(cd "$(dirname "$0")/.." && pwd)/data/capture"
TAG="${1:-run}"
PRE="${2:-50}"
POST="${3:-35}"
"$ADB" -s "$DEV" logcat -c
"$ADB" -s "$DEV" shell am force-stop jp.colopl.gvg
sleep 2
"$ADB" -s "$DEV" shell monkey -p jp.colopl.gvg -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
sleep "$PRE"
"$ADB" -s "$DEV" shell input tap 540 1560
sleep "$POST"
"$ADB" -s "$DEV" logcat -d -v time > "$OUT/logcat_$TAG.txt"
"$ADB" -s "$DEV" exec-out screencap -p > "$OUT/shot_$TAG.png" 2>/dev/null
echo "=== asset/download errors ==="
grep -E "\[Error:Client\]|responseCode|AssetBundleDownloadException|url https" "$OUT/logcat_$TAG.txt" | tail -12
echo "=== API calls ==="
grep -oE "url https://api\.gvg\.colopl\.jp[^ ]*" "$OUT/logcat_$TAG.txt" | sort | uniq -c | tail -20
