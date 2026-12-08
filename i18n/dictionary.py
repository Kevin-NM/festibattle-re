#!/usr/bin/env python3
"""Export the game's remaining Japanese texts for translation, and import them.

    python i18n/dictionary.py export <folder>
    python i18n/dictionary.py import <file.json> ...
    python i18n/dictionary.py export <folder> --missing --blank <returned folder>

export writes {"<Japanese>": ""} files: fixed.<type>.<table>[.<part>].json for
the fixed-data tables (for the reviewed heroes and wears, 101, 102 and 109,
only what their own translations leave in Japanese)
and api.<route>.json for texts in the recorded server responses (player names,
comments and stream titles are left out). Every text is listed once. Hero
names inside a text are replaced by {chara} (see server/text_dictionary.py),
so "ルシファーで…" and "アーサーで…" are one entry.

import checks each returned file (placeholders such as {0} and {chara} and
markup must match the Japanese; empty or untranslated entries are skipped)
and merges the rest into i18n/<language>/dictionary/<file>.json, which the
server applies to the game data and its responses.
"""

import argparse
import json
from pathlib import Path
import re
import sys

import msgpack

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "i18n"))
import game_language  # noqa: E402
import text_dictionary  # noqa: E402
from import_ui_json import check  # noqa: E402

FIXED_DATA = ROOT / "data/assets/api/fixed-data/load"
CAPTURES = ROOT / "data/capture/raw"
REVIEWED = {101, 102, 109}
JAPANESE = re.compile(r"[ぁ-ゖァ-ヺ一-鿿]")
KANA = re.compile(r"[ぁ-ゖァ-ヺ]")
PART_SIZE = 15000           # characters per exported file
# Free text written by players, never translated.
PLAYER_KEYS = {"userName", "comment", "slotName", "welcomeAutoComment"}
PLAYER_PARTS = {"rankingUsers", "broadcaster", "partyMembers", "userGeneratedImages",
                "userGeneratedImage", "popularContents", "newContents", "contents"}
PLAYER_PATHS = {("user", "name"), ("players", "name"), ("live", "title")}
# Real people's names (voice actors), kept as written.
KEPT_KEYS = {"characterVoice"}


def strings(data, path=()):
    """(key path, text) of every Japanese string inside msgpack-like data."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield from strings(value, path + (str(key),))
    elif isinstance(data, list):
        for value in data:
            yield from strings(value, path)
    elif isinstance(data, str) and JAPANESE.search(data):
        yield path, data


def is_player_text(path):
    return (bool(path) and path[-1] in PLAYER_KEYS) or bool(PLAYER_PARTS & set(path)) \
        or tuple(path[-2:]) in PLAYER_PATHS


def _unpack(path):
    return msgpack.unpackb(path.read_bytes(), raw=False, strict_map_key=False)


def fixed_groups(language="zh-TW"):
    """[(group name, [texts])] for the fixed-data tables, in file order.

    The reviewed tables (heroes, wears) have their own per-field
    translations; only what those leave in Japanese is listed for them."""
    groups = []
    for file in sorted(FIXED_DATA.glob("*.msgpack"), key=lambda f: int(f.stem)):
        data = _unpack(file)
        reviewed_table = int(file.stem) in REVIEWED
        if reviewed_table:
            reviewed = ROOT / "i18n" / language / "fixed-data" / f"{file.stem}.json"
            if reviewed.exists():
                game_language.apply_translations(data, json.loads(reviewed.read_text(encoding="utf-8")))
        for table, rows in data["fixedDataList"].items():
            texts = [text for path, text in strings(rows) if not (path and path[-1] in KEPT_KEYS)
                     # translated Chinese has kanji but no kana
                     and not (reviewed_table and not KANA.search(text))]
            if texts:
                groups.append((f"fixed.{file.stem}.{table}", texts))
    return groups


def _route(file):
    """api_mission_list from 0123_api_mission_list.res.bin"""
    name = file.name[:-len(".res.bin")]
    return re.sub(r"^\d+_", "", name).split("?")[0]


def api_groups():
    groups = {}
    for file in sorted(CAPTURES.glob("*.res.bin")):
        try:
            data = _unpack(file)
        except (ValueError, msgpack.UnpackException):
            continue
        texts = [text for path, text in strings(data) if not is_player_text(path)]
        if texts:
            groups.setdefault(f"api.{_route(file)}", []).extend(texts)
    # Episode lists the server fills in itself (titles such as プロローグ).
    import episode_lib
    import gacha_lib
    chapters, scenarios, _ = episode_lib.catalogue(str(CAPTURES), str(ROOT / "data" / "assets"),
                                                   gacha_lib.MANIFEST_HASH)
    texts = [text for _, text in strings([chapters, scenarios])]
    if texts:
        groups.setdefault("api.api_episode_scenario-list", []).extend(texts)
    return sorted(groups.items())


def returned(folders):
    """(texts returned empty on purpose, texts kept as the Japanese)."""
    blank, same = set(), set()
    for folder in folders:
        for file in Path(folder).glob("*.json"):
            for k, v in json.loads(file.read_text(encoding="utf-8")).items():
                if not v.strip():
                    blank.add(k)
                elif v == k:
                    same.add(k)
    return blank, same


def export(folder, language="zh-TW", missing=False, blank=(), same=()):
    """Write the export files; returns {file name: number of texts}.

    With missing, only texts the current dictionary cannot translate are
    written, leaving out those in `blank` (left empty on purpose) and `same`
    (kept as the Japanese by the translator)."""
    i18n = str(ROOT / "i18n")
    names = text_dictionary.hero_names(i18n, language)
    pattern = text_dictionary.name_pattern(names)
    words = text_dictionary.load(i18n, language) if missing else None
    seen, written = set(), {}
    folder.mkdir(parents=True, exist_ok=True)
    for group, texts in fixed_groups(language) + api_groups():
        unique = []
        for text in texts:
            if words is not None and (text in blank or text in same
                                      or words.translate(text) is not None):
                continue
            shape, _ = text_dictionary.template(text, pattern)
            if shape in blank or shape in same:
                continue
            if shape not in seen:
                seen.add(shape)
                unique.append(shape)
        parts, current, size = [], [], 0
        for text in unique:
            if current and size + len(text) > PART_SIZE:
                parts.append(current)
                current, size = [], 0
            current.append(text)
            size += len(text)
        if current:
            parts.append(current)
        for number, part in enumerate(parts, 1):
            name = f"{group}.{number}.json" if len(parts) > 1 else f"{group}.json"
            entries = {text: (text if text == text_dictionary.CHARA else "") for text in part}
            (folder / name).write_text(json.dumps(entries, ensure_ascii=False, indent=1) + "\n",
                                       encoding="utf-8")
            written[name] = len(part)
    return written


def build(translated):
    """(valid {Japanese: translation}, problems) for one returned file."""
    entries, problems = {}, []
    for source, text in translated.items():
        if not isinstance(text, str):
            problems.append(f"{source!r}: not a string")
            continue
        if source == text_dictionary.CHARA:
            continue
        if "\r\n" in source and "\r\n" not in text:
            text = text.replace("\n", "\r\n")
        reason = check(source, text)
        if reason == "untranslated" and text == source and text_dictionary.CHARA in source:
            reason = None   # the hero names inside still get translated
        if reason == "untranslated":
            continue
        if reason:
            problems.append(f"{source[:30]!r}: {reason}")
            continue
        entries[source] = text
    return entries, problems


def import_files(files, language="zh-TW"):
    failed = False
    folder = ROOT / "i18n" / language / "dictionary"
    folder.mkdir(parents=True, exist_ok=True)
    for file in files:
        entries, problems = build(json.loads(file.read_text(encoding="utf-8")))
        for problem in problems:
            print(f"! {file.name}: {problem}", file=sys.stderr)
        failed |= bool(problems)
        output = folder / file.name
        existing = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {}
        existing.update(entries)
        output.write_text(json.dumps(existing, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{file.name}: {len(entries)} imported, {len(problems)} rejected")
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("export", "import"))
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--language", default="zh-TW")
    parser.add_argument("--missing", action="store_true",
                        help="export only texts the dictionary cannot translate yet")
    parser.add_argument("--blank", type=Path, action="append", default=[],
                        help="folder of returned files whose empty entries stay untranslated")
    args = parser.parse_args()
    if args.action == "export":
        written = export(args.paths[0], args.language, args.missing, *returned(args.blank))
        print(f"{len(written)} files, {sum(written.values())} texts -> {args.paths[0]}")
    else:
        sys.exit(0 if import_files(args.paths, args.language) else 1)


if __name__ == "__main__":
    main()
