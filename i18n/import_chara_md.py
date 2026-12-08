#!/usr/bin/env python3
"""Turn a reviewed character translation draft (Markdown) into fixed-data JSON.

The draft has one section per character:

    ## 1　赤髪のヒーロー → 紅髮冒險家
    - **preName**：反逆のスカイワンダラー → 反叛的天空流浪者
    **description**
    ```text            (the last block before staffComment is the translation)
    ```
    **staffComment**
    ```text
    ```

The Japanese source of every field is read from the local fixed data (type
101, table "charas") and stored next to the translation, which is how the
server notices a changed original. Markup such as <color=...> must appear the
same number of times in both texts.

    python i18n/import_chara_md.py work/zh_ref/charas_shironeko_zh.md
"""

import argparse
import json
from pathlib import Path
import re
import sys

import msgpack

ROOT = Path(__file__).resolve().parents[1]
FIXED_DATA = ROOT / "data/assets/api/fixed-data/load/101.msgpack"
HEADING = re.compile(r"^## (\d+)　(.+?) → (.+?)(?: ❓)?$")
PRE_NAME = re.compile(r"^- \*\*preName\*\*：(.+?) → (.+?)(?: ❓)?$")
BLOCK = re.compile(r"```text\n(.*?)\n```", re.S)
MARKUP = re.compile(r"</?[a-z]+(?:=[^>]*)?>")


def sections(text):
    parts = re.split(r"^(?=## \d+　)", text, flags=re.M)
    return [part for part in parts if HEADING.match(part.splitlines()[0])]


def parse_section(part):
    lines = part.splitlines()
    chara_id, source_name, name = HEADING.match(lines[0]).groups()
    fields = {"name": (source_name, name.strip())}
    for line in lines:
        match = PRE_NAME.match(line)
        if match:
            fields["preName"] = (match.group(1), match.group(2).strip())
    description, _, staff = part.partition("**staffComment**")
    blocks = BLOCK.findall(description)
    if blocks:
        fields["profile.description"] = (None, blocks[-1])
    blocks = BLOCK.findall(staff)
    if blocks:
        fields["profile.staffComment"] = (None, blocks[0])
    return chara_id, fields


def field(row, path):
    for part in path.split("."):
        row = row[part]
    return row


def build(markdown, charas):
    rows = {str(row["id"]): row for row in charas}
    table, problems = {}, []
    for part in sections(markdown):
        chara_id, fields = parse_section(part)
        row = rows.get(chara_id)
        if row is None:
            problems.append(f"{chara_id}: no such character")
            continue
        entries = {}
        for path, (stated_source, text) in fields.items():
            source = field(row, path)
            if stated_source is not None and stated_source != source:
                problems.append(f"{chara_id}/{path}: draft says {stated_source!r}, data has {source!r}")
                continue
            if "\r\n" in source:
                text = text.replace("\r\n", "\n").replace("\n", "\r\n")
            if sorted(MARKUP.findall(source)) != sorted(MARKUP.findall(text)):
                problems.append(f"{chara_id}/{path}: markup differs from the original")
                continue
            entries[path] = {"source": source, "text": text}
        table[chara_id] = entries
    return {"charas": table}, problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("draft", type=Path)
    parser.add_argument("--language", default="zh-TW")
    args = parser.parse_args()
    with FIXED_DATA.open("rb") as f:
        charas = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)["fixedDataList"]["charas"]
    data, problems = build(args.draft.read_text(encoding="utf-8"), charas)
    for problem in problems:
        print(f"! {problem}", file=sys.stderr)
    if problems:
        sys.exit(1)
    output = ROOT / "i18n" / args.language / "fixed-data" / "101.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {}
    existing.setdefault("charas", {}).update(data["charas"])
    output.write_text(json.dumps(existing, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    fields = sum(len(entries) for entries in data["charas"].values())
    print(f"{len(data['charas'])} characters, {fields} fields -> {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
