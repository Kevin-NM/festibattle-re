#!/usr/bin/env python3
"""Import translated UI text tables ({"key": "translation"} JSON files).

Each file is named after its bundle path with dots, e.g.
texts.ui.outgame.json for lang_ja/texts/ui/outgame. The Japanese source of
every key is read from the original bundle under data/assets/a/lang_ja and
stored next to the translation in i18n/<language>/lang/<path>.json, which is
what server/ui_text.py builds the translated bundles from.

An entry is skipped (and reported) when its key is unknown, when it changes
the placeholders ({0}, {1:#,0}, {loc:2}, ...) or the markup (<color=...>,
<sprite=...>, ...; <ruby> furigana may be dropped), or when it is empty or
still the Japanese text. The other entries are imported.

i18n/<language>/claude_draft.json lists the keys Claude translated itself.
When a returned file has such a key but its entry is not imported (empty,
still Japanese, or rejected), the translator did not agree with Claude and
Claude's translation is removed; when it is imported, it is no longer Claude's.

    python i18n/import_ui_json.py work/zh_ref/handoff/ui/*.json
"""

import argparse
from collections import Counter
import glob
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
import ui_text  # noqa: E402

BUNDLES = ROOT / "data/assets/a/lang_ja"
PLACEHOLDER = re.compile(r"\{[^{}]*\}")
MARKUP = re.compile(r"</?([a-z\-]+)(?:=[^>]*)?>")
DROPPABLE = {"ruby"}


def table_path(file):
    """texts.ui.outgame.json -> texts/ui/outgame"""
    return Path(file).name[:-len(".json")].replace(".", "/")


def original_pairs(path):
    (bundle,) = glob.glob(str(BUNDLES / f"{path}_" ) + "[0-9a-f]" * 32 + ".ab")
    unity = ui_text._unity()
    (table,) = (o for o in unity.load(bundle).objects if o.type.name == "MonoBehaviour")
    _, _, pairs = ui_text.read_table(table.get_raw_data())
    return dict(pairs)


def _markup(text):
    return Counter(m.group(0) for m in MARKUP.finditer(text) if m.group(1) not in DROPPABLE)


def check(source, text):
    """Why a translation cannot be used, or None."""
    if not text.strip() or text == source:
        return "untranslated"
    if Counter(PLACEHOLDER.findall(source)) != Counter(PLACEHOLDER.findall(text)):
        return "placeholders differ from the original"
    if _markup(source) != _markup(text):
        return "markup differs from the original"
    return None


def build(translated, originals):
    entries, problems = {}, []
    for key, text in translated.items():
        source = originals.get(key)
        if source is None:
            problems.append(f"{key}: no such key")
            continue
        if not isinstance(text, str):
            problems.append(f"{key}: not a string")
            continue
        if "\r\n" in source and "\r\n" not in text:
            text = text.replace("\n", "\r\n")
        reason = check(source, text)
        if reason == "untranslated":
            continue
        if reason:
            problems.append(f"{key}: {reason}")
            continue
        entries[key] = {"source": source, "text": text}
    return entries, problems


def drop_claude_drafts(mine, translated, entries, existing):
    """Remove Claude's translations the returned file did not confirm.

    Returns the removed keys and the Claude keys the file did not cover."""
    removed = [key for key in mine if key in translated and key not in entries]
    for key in removed:
        existing.pop(key, None)
    return removed, [key for key in mine if key not in translated]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--language", default="zh-TW")
    args = parser.parse_args()
    failed = False
    record_path = ROOT / "i18n" / args.language / "claude_draft.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {}
    for file in args.files:
        path = table_path(file)
        translated = json.loads(file.read_text(encoding="utf-8"))
        entries, problems = build(translated, original_pairs(path))
        for problem in problems:
            print(f"! {path}/{problem}", file=sys.stderr)
        failed |= bool(problems)
        output = ROOT / "i18n" / args.language / "lang" / f"{path}.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        existing = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {}
        mine = record.get("lang", {}).get(path)
        if mine:
            removed, record["lang"][path] = drop_claude_drafts(mine, translated, entries, existing)
            if removed:
                print(f"{path}: Claude's translation removed: {', '.join(removed)}")
        existing.update(entries)
        output.write_text(json.dumps(existing, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{path}: {len(entries)} imported, {len(problems)} rejected -> {output.relative_to(ROOT)}")
    if record:
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
