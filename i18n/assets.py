#!/usr/bin/env python3
"""Export the Japanese of story and tutorial bundles for translation, and import it.

    python i18n/assets.py export <folder> [--missing] [--batch-size N]
    python i18n/assets.py import <file.json> ...

export writes one {"<Japanese>": ""} file per bundle (see server/asset_text.py
for the bundle kinds), named after the bundle path with dots:
scenario.data.10003000.json, tutorial.dialogdata.tutorial_hero_dialog.json.
Strings that are only a hero name come filled in with the reviewed name.
Files go into batch_01, batch_02, ... folders of about --batch-size
characters each, tutorials first, then the stories in id order. With
--missing, strings that already have a translation are left out.

import checks each returned file (placeholders, markup, the bundle and its
strings must exist) and merges the translations into
i18n/<language>/assets/<bundle path>.json, which the server builds into
translated bundles.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "i18n"))
import asset_text  # noqa: E402
import text_dictionary  # noqa: E402
import ui_text  # noqa: E402
from import_ui_json import check  # noqa: E402

ASSETS = ROOT / "data" / "assets"
BATCH_SIZE = 40000


def bundles():
    """[(logical path, bundle file)] of every story and tutorial bundle, tutorials first."""
    import gacha_lib
    manifest = (ASSETS / "a" / "__manifests" / f"manifest_{gacha_lib.MANIFEST_HASH}.abbm").read_bytes()
    found = []
    for _, path, version in ui_text.manifest_records(manifest):
        if not asset_text.handles(path):
            continue
        if not ui_text.CACHE_PATH.fullmatch(f"{path}.{version.hex()}"):
            print(f"  skipped (name the game cache cannot take): {path}", file=sys.stderr)
            continue
        found.append((path, ASSETS / "a" / ui_text.bundle_file(path, version)))
    return sorted(found, key=lambda item: (item[0].startswith(asset_text.SCENARIO_PREFIX), item[0]))


def file_name(path):
    return path[:-len(".ab")].replace("/", ".") + ".json"


def bundle_path(name):
    """The logical bundle path of an export file name, or None."""
    stem = name[:-len(".json")] if name.endswith(".json") else name
    for prefix in asset_text.PREFIXES:
        dotted = prefix.replace("/", ".")
        if stem.startswith(dotted) and "/" not in stem[len(dotted):]:
            return prefix + stem[len(dotted):] + ".ab"
    return None


def translation_file(language, path):
    return ROOT / "i18n" / language / "assets" / (path[:-len(".ab")] + ".json")


def _load(file):
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}


def export(folder, language="zh-TW", missing=False, batch_size=BATCH_SIZE):
    """Write the export files; returns {batch folder: (files, strings, characters)}."""
    names = text_dictionary.hero_names(str(ROOT / "i18n"), language)
    folder = Path(folder)
    batches, number, size = {}, 1, 0
    for path, file in bundles():
        done = _load(translation_file(language, path)) if missing else {}
        texts = [text for text in asset_text.texts(file.read_bytes(), path) if not done.get(text)]
        if not texts:
            continue
        characters = sum(map(len, texts))
        if size and size + characters > batch_size:
            number, size = number + 1, 0
        size += characters
        batch = f"batch_{number:02d}"
        (folder / batch).mkdir(parents=True, exist_ok=True)
        entries = {text: names.get(text, "") for text in texts}
        (folder / batch / file_name(path)).write_text(
            json.dumps(entries, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        files, strings, chars = batches.get(batch, (0, 0, 0))
        batches[batch] = (files + 1, strings + len(texts), chars + characters)
    return batches


def build(translated, originals):
    """(valid {Japanese: translation}, problems) for one returned file."""
    entries, problems = {}, []
    for source, text in translated.items():
        if source not in originals:
            problems.append(f"{source[:30]!r}: not in the bundle")
            continue
        if not isinstance(text, str):
            problems.append(f"{source[:30]!r}: not a string")
            continue
        if "\r\n" in source and "\r\n" not in text:
            text = text.replace("\n", "\r\n")
        reason = check(source, text)
        if reason == "untranslated":
            continue
        if reason:
            problems.append(f"{source[:30]!r}: {reason}")
            continue
        entries[source] = text
    return entries, problems


def import_files(files, language="zh-TW"):
    failed = False
    known = dict(bundles())
    for file in files:
        path = bundle_path(file.name)
        if path not in known:
            print(f"! {file.name}: no such story or tutorial bundle", file=sys.stderr)
            failed = True
            continue
        originals = set(asset_text.texts(known[path].read_bytes(), path))
        entries, problems = build(json.loads(file.read_text(encoding="utf-8")), originals)
        for problem in problems:
            print(f"! {file.name}: {problem}", file=sys.stderr)
        failed |= bool(problems)
        output = translation_file(language, path)
        output.parent.mkdir(parents=True, exist_ok=True)
        existing = _load(output)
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
                        help="leave out strings that already have a translation")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE,
                        help="characters per batch folder")
    args = parser.parse_args()
    if args.action == "export":
        batches = export(args.paths[0], args.language, args.missing, args.batch_size)
        for batch, (files, strings, chars) in batches.items():
            print(f"{batch}: {files} files, {strings} strings, {chars} characters")
    else:
        sys.exit(0 if import_files(args.paths, args.language) else 1)


if __name__ == "__main__":
    main()
