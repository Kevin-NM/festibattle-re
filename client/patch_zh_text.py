#!/usr/bin/env python3
"""Translate the text built into the game's screens in split_UnityDataAssetPack.

Labels typed into the UI prefabs (the options screen, close buttons, the
bottom menu ...) are not in the lang_ja text tables: they live in the
MonoBehaviours of the serialized files under assets/bin/Data/ of the
install-time asset pack.  The player build has no type trees, so the tool
works on the raw object data: a string field is a 4-byte length, the UTF-8
bytes and padding to 4 bytes.  Only strings that equal a reviewed Japanese
original are swapped, the object's m_Name (offset 28) never; the rest of the
object is copied byte for byte.

    python client/patch_zh_text.py export <split> <folder> [--missing]
    python client/patch_zh_text.py import <file.json> ...
    python client/patch_zh_text.py patch <split> <output split> [--language zh-TW]

export writes builtin_NN.json files of {"<Japanese>": ""} (about
--batch-size characters each); import checks returned files (placeholders,
markup, the string must exist) and merges them into
i18n/<language>/apk/builtin.json; patch writes a split with those
translations.  Patch the split that already has the Chinese font
(client/patch_zh_font.py).  The split is installed per device, so the
translated split shows Chinese whatever language the game text is set to:
Main's dashboard installs the split of the chosen language.
"""

import argparse
import io
import json
from pathlib import Path
import re
import struct
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client"))
sys.path.insert(0, str(ROOT / "i18n"))
import patch_zh_font  # noqa: E402
from import_ui_json import check  # noqa: E402

DATA = patch_zh_font.DATA
TEXT = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
# Control characters mean the "length" was some other field: not a string.
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Two kana or CJK characters in a row: files without them have no text.
CANDIDATE = re.compile(rb"(?:[\xe3-\xe9][\x80-\xbf]{2}){2}")
NAME_OFFSET = 28  # m_GameObject (12), m_Enabled (4), m_Script (12), then m_Name
MAX_LENGTH = 8192
BATCH_SIZE = 40000
MONO_BEHAVIOUR = 114


def strings(raw):
    """[(offset, end, text)] of the Japanese string fields of raw MonoBehaviour data.

    end includes the padding after the string.
    """
    found = []
    at = 0
    while at + 4 <= len(raw):
        length = struct.unpack_from("<I", raw, at)[0]
        if at != NAME_OFFSET and 0 < length <= min(MAX_LENGTH, len(raw) - at - 4):
            try:
                text = raw[at + 4:at + 4 + length].decode("utf-8")
            except UnicodeDecodeError:
                text = None
            if text and TEXT.search(text) and not CONTROL.search(text):
                end = at + 4 + length
                end += -end % 4
                found.append((at, end, text))
                at = end
                continue
        at += 4
    return found


def replace(raw, mapping):
    """(new raw data, strings replaced)."""
    out = bytearray()
    copied = count = 0
    for at, end, text in strings(raw):
        new = mapping.get(text)
        if not new:
            continue
        out += raw[copied:at]
        data = new.encode("utf-8")
        out += struct.pack("<I", len(data)) + data
        out += b"\0" * (-len(out) % 4)
        copied = end
        count += 1
    out += raw[copied:]
    return bytes(out), count


def _objects(serialized):
    env = patch_zh_font._unity().load(serialized)
    (assets,) = env.files.values()
    return assets, [obj for obj in env.objects if obj.type.value == MONO_BEHAVIOUR]


def entries(archive):
    """Names of the serialized files that may hold text, in archive order."""
    return [name for name in archive.namelist()
            if name.startswith(DATA) and "/" not in name[len(DATA):]
            and not name.endswith((".resource", ".resS"))]


def texts(archive):
    """Japanese strings of the split's MonoBehaviours, in order, without repeats."""
    found = {}
    for name in entries(archive):
        data = archive.read(name)
        if not CANDIDATE.search(data):
            continue
        for obj in _objects(data)[1]:
            for _, _, text in strings(obj.get_raw_data()):
                found.setdefault(text, None)
    return list(found)


def translate(archive, mapping, log=print):
    """{entry name: new serialized file} for the entries with translated strings."""
    keys = [text.encode("utf-8") for text in mapping]
    replacements = {}
    total = 0
    for name in entries(archive):
        data = archive.read(name)
        if not any(key in data for key in keys):
            continue
        assets, objects = _objects(data)
        count = 0
        for obj in objects:
            new, replaced = replace(obj.get_raw_data(), mapping)
            if replaced:
                obj.set_raw_data(new)
                count += replaced
        if count:
            replacements[name] = assets.save()
            total += count
    log(f"{total} strings in {len(replacements)} files")
    return replacements


def translation_file(language):
    return ROOT / "i18n" / language / "apk" / "builtin.json"


def load_translations(language):
    file = translation_file(language)
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}


def patch_split(source, language="zh-TW", log=print):
    data = Path(source).read_bytes()
    replacements = translate(zipfile.ZipFile(io.BytesIO(data)), load_translations(language), log)
    result = patch_zh_font.rebuild_zip(data, replacements)
    patch_zh_font.verify(result, data, replacements)
    return result


def export(split, folder, language="zh-TW", missing=False, batch_size=BATCH_SIZE):
    """Write the export files; returns {file name: (strings, characters)}."""
    done = load_translations(language) if missing else {}
    pending = [text for text in texts(zipfile.ZipFile(split)) if not done.get(text)]
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    batches, batch, size = {}, {}, 0

    def flush():
        name = f"builtin_{len(batches) + 1:02d}.json"
        (folder / name).write_text(json.dumps({text: "" for text in batch}, ensure_ascii=False, indent=1)
                                   + "\n", encoding="utf-8")
        batches[name] = (len(batch), size)

    for text in pending:
        if batch and size + len(text) > batch_size:
            flush()
            batch, size = {}, 0
        batch[text] = ""
        size += len(text)
    if batch:
        flush()
    return batches


def build(translated, originals):
    """(valid {Japanese: translation}, problems) for one returned file."""
    entries_, problems = {}, []
    for source, text in translated.items():
        if source not in originals:
            problems.append(f"{source[:30]!r}: not in the split")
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
        entries_[source] = text
    return entries_, problems


def import_files(files, split, language="zh-TW"):
    originals = set(texts(zipfile.ZipFile(split)))
    output = translation_file(language)
    existing = load_translations(language)
    failed = False
    for file in files:
        found, problems = build(json.loads(Path(file).read_text(encoding="utf-8")), originals)
        for problem in problems:
            print(f"! {Path(file).name}: {problem}", file=sys.stderr)
        failed |= bool(problems)
        existing.update(found)
        print(f"{Path(file).name}: {len(found)} imported, {len(problems)} rejected")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(existing, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    one = sub.add_parser("export")
    one.add_argument("split", type=Path)
    one.add_argument("folder", type=Path)
    one.add_argument("--missing", action="store_true")
    one.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    two = sub.add_parser("import")
    two.add_argument("files", nargs="+", type=Path)
    two.add_argument("--split", type=Path, default=ROOT / "data" / "apk" / "split_UnityDataAssetPack.apk")
    three = sub.add_parser("patch")
    three.add_argument("split", type=Path)
    three.add_argument("output", type=Path)
    for each in (one, two, three):
        each.add_argument("--language", default="zh-TW")
    args = parser.parse_args()
    if args.action == "export":
        for name, (count, chars) in export(args.split, args.folder, args.language,
                                           args.missing, args.batch_size).items():
            print(f"{name}: {count} strings, {chars} characters")
    elif args.action == "import":
        sys.exit(0 if import_files(args.files, args.split, args.language) else 1)
    else:
        result = patch_split(args.split, args.language)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(result)
        print(f"wrote {args.output} ({len(result):,} bytes)")


if __name__ == "__main__":
    main()
