#!/usr/bin/env python3
"""Turn a reviewed hero wear (skin) translation draft (Markdown) into fixed-data JSON.

The draft lists every distinct Japanese text once, in tables:

    | 種類 | 日文 | 繁中 |
    |---|---|---|
    | 服裝 | 夢見る少年 | 夢想的少年 |
    | 說明 | 冒険家に憧れる少年の服<br>大きなポーチには旅のアイテムが | ... |

A translation applies to every field holding that Japanese text: wear names,
two-line names (multilineName), descriptions, and color names and descriptions
(type 102, table "charaSkins"). The wear gem items (type 109,
"charaSkinTokens") are named "<wear>ジェム" and get "<translated wear>" + GEM.
"<br>" is a line break; markup such as <color=...> must match the original.

The draft can also be JSON, {"<group>": {"<Japanese>": "<translation>"}} (the
groups only help the translator); empty translations are skipped.

    python i18n/import_skin_md.py work/zh_ref/skins_zh.md
    python i18n/import_skin_md.py work/zh_ref/handoff/wear.json
"""

import argparse
import json
from pathlib import Path
import re
import sys

import msgpack

ROOT = Path(__file__).resolve().parents[1]
FIXED_DATA = ROOT / "data/assets/api/fixed-data/load"
ROW = re.compile(r"^\| *([^|]*?) *\| *([^|]+?) *\| *([^|]*?) *\|$")
MARKUP = re.compile(r"</?[a-z]+(?:=[^>]*)?>")
GEM_SOURCE, GEM = "ジェム", "晶石"
SKIN_FIELDS = ("name", "multilineName", "description")
COLOR_FIELDS = ("name", "description")


def _cell(text):
    return text.replace("<br>", "\n")


def read_draft(markdown):
    """{Japanese: translation} from the draft's table rows, and any problems."""
    found, problems = {}, []
    for number, line in enumerate(markdown.splitlines(), 1):
        match = ROW.match(line.strip())
        if not match or set(match.group(2)) <= set("-: "):
            continue
        source, text = _cell(match.group(2)), _cell(match.group(3))
        if source == "日文" or not text:
            continue
        if source in found and found[source] != text:
            problems.append(f"line {number}: {source!r} is translated twice differently")
        found[source] = text
    return found, problems


def read_json_draft(text):
    """{Japanese: translation} from {"group": {"Japanese": "translation"}} JSON."""
    found, problems = {}, []
    for group, rows in json.loads(text).items():
        for source, translation in rows.items():
            if not isinstance(translation, str):
                problems.append(f"{group}/{source!r}: not a string")
            elif translation.strip():
                if source in found and found[source] != translation:
                    problems.append(f"{group}/{source!r} is translated twice differently")
                found[source] = translation
    return found, problems


def _entry(source, translations, problems, where):
    text = translations.get(source.replace("\r\n", "\n"))
    if text is None:
        return None
    if "\r\n" in source:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    if sorted(MARKUP.findall(source)) != sorted(MARKUP.findall(text)):
        problems.append(f"{where}: markup differs from the original")
        return None
    return {"source": source, "text": text}


def build(translations, skins, tokens):
    problems, skin_table, token_table = [], {}, {}
    for skin in skins:
        entries = {}
        fields = [(f, skin.get(f)) for f in SKIN_FIELDS]
        for color in skin.get("colors") or []:
            fields += [(f"colors.{color['id']}.{f}", color.get(f)) for f in COLOR_FIELDS]
        for path, source in fields:
            if isinstance(source, str) and source:
                entry = _entry(source, translations, problems, f"{skin['id']}/{path}")
                if entry:
                    entries[path] = entry
        if entries:
            skin_table[str(skin["id"])] = entries
    for token in tokens:
        name = token.get("name") or ""
        base = translations.get(name[:-len(GEM_SOURCE)]) if name.endswith(GEM_SOURCE) else None
        if base:
            token_table[str(token["charaSkinId"])] = {"name": {"source": name, "text": base + GEM}}
    return {"charaSkins": skin_table}, {"charaSkinTokens": token_table}, problems


def _load(data_type, table):
    with (FIXED_DATA / f"{data_type}.msgpack").open("rb") as f:
        return msgpack.unpackb(f.read(), raw=False, strict_map_key=False)["fixedDataList"][table]


def _merge(language, data_type, data):
    output = ROOT / "i18n" / language / "fixed-data" / f"{data_type}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {}
    for table, rows in data.items():
        existing.setdefault(table, {}).update(rows)
    output.write_text(json.dumps(existing, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("draft", type=Path)
    parser.add_argument("--language", default="zh-TW")
    args = parser.parse_args()
    reader = read_json_draft if args.draft.suffix == ".json" else read_draft
    translations, problems = reader(args.draft.read_text(encoding="utf-8"))
    skins, tokens, more = build(translations, _load(102, "charaSkins"), _load(109, "charaSkinTokens"))
    for problem in problems + more:
        print(f"! {problem}", file=sys.stderr)
    if problems or more:
        sys.exit(1)
    for data_type, data in ((102, skins), (109, tokens)):
        output = _merge(args.language, data_type, data)
        rows = next(iter(data.values()))
        fields = sum(len(entries) for entries in rows.values())
        print(f"{len(rows)} rows, {fields} fields -> {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
