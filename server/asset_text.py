"""Japanese text inside story and tutorial asset bundles.

Two kinds of bundle carry text outside the lang_ja/ tables:

- scenario/data/<id>.ab: one TextAsset holding a story script. The script
  starts with a string table (01 00, 0A, uint16 count, then count strings of
  0C, uint16 byte length, UTF-8) followed by the commands, which refer to the
  strings by index. Replacing table strings therefore keeps the commands valid.
- tutorial/dialogdata/*.ab and tutorial/commentatordialogdata/*.ab: one
  MonoBehaviour (title, pages of messages, commentator name) read through its
  type tree.
- result/*.ab and ui/battleevent/*.ab: screen prefabs whose labels are
  typed into TextMesh Pro components; only their m_text fields change.

Translations are plain {Japanese: translation} maps per bundle in
i18n/<language>/assets/<bundle path without .ab>.json. A string is replaced
only when it equals a key exactly; empty translations are skipped.
"""

import re
import struct
import zlib

SCENARIO_PREFIX = "scenario/data/"
DIALOG_PREFIXES = ("tutorial/dialogdata/", "tutorial/commentatordialogdata/")
PREFAB_PREFIXES = ("result/", "ui/battleevent/")
PREFIXES = (SCENARIO_PREFIX,) + DIALOG_PREFIXES + PREFAB_PREFIXES

JAPANESE = re.compile(r"[ぁ-ゖァ-ヺ一-鿿]")


class AssetTextError(ValueError):
    """A bundle or translation this module cannot handle."""


def handles(path):
    return path.startswith(PREFIXES)


# ---------------------------------------------------------------- scenario

def read_scenario(script):
    """([strings], rest) of a story script's bytes."""
    if script[:3] != b"\x01\x00\x0a" or len(script) < 5:
        raise AssetTextError("not a story script")
    (count,) = struct.unpack_from("<H", script, 3)
    at = 5
    strings = []
    for _ in range(count):
        if script[at:at + 1] != b"\x0c" or at + 3 > len(script):
            raise AssetTextError(f"bad string at byte {at} of a story script")
        (length,) = struct.unpack_from("<H", script, at + 1)
        end = at + 3 + length
        if end > len(script):
            raise AssetTextError("story string runs past the end")
        strings.append(script[at + 3:end].decode("utf-8"))
        at = end
    return strings, script[at:]


def write_scenario(strings, rest):
    parts = [b"\x01\x00\x0a", struct.pack("<H", len(strings))]
    for text in strings:
        data = text.encode("utf-8")
        if len(data) > 0xFFFF:
            raise AssetTextError("story string too long")
        parts += [b"\x0c", struct.pack("<H", len(data)), data]
    return b"".join(parts) + rest


# ---------------------------------------------------------------- dialogs

def _strings(tree, visit):
    """Call visit(text) on each string of a type tree; keep what it returns."""
    if isinstance(tree, dict):
        for key, value in tree.items():
            if key in ("m_Name", "m_AssetPath"):
                continue
            tree[key] = _strings(value, visit)
        return tree
    if isinstance(tree, list):
        return [_strings(value, visit) for value in tree]
    if isinstance(tree, str):
        return visit(tree)
    return tree


# ----------------------------------------------------------------- bundles

def _unity():
    import ui_text
    return ui_text._unity()


def _text_object(bundle, path):
    kind = "TextAsset" if path.startswith(SCENARIO_PREFIX) else "MonoBehaviour"
    found = [obj for obj in bundle.objects if obj.type.name == kind]
    if len(found) != 1:
        raise AssetTextError(f"{path}: expected one {kind}, found {len(found)}")
    return found[0]


def _script_bytes(text_asset):
    script = text_asset.m_Script
    return script.encode("utf-8", "surrogateescape") if isinstance(script, str) else script


def _labels(bundle):
    """[(object, type tree)] of the text components of a prefab bundle."""
    found = []
    for obj in bundle.objects:
        if obj.type.name == "MonoBehaviour":
            tree = obj.read_typetree()
            if isinstance(tree.get("m_text"), str):
                found.append((obj, tree))
    return found


def texts(data, path):
    """Japanese strings of a bundle, in order, without repeats."""
    if path.startswith(PREFAB_PREFIXES):
        found = [tree["m_text"] for _, tree in _labels(_unity().load(data))]
        return [text for text in dict.fromkeys(found) if JAPANESE.search(text)]
    obj = _text_object(_unity().load(data), path)
    found = []
    if path.startswith(SCENARIO_PREFIX):
        found = read_scenario(_script_bytes(obj.read()))[0]
    else:
        _strings(obj.read_typetree(), lambda text: found.append(text) or text)
    return [text for text in dict.fromkeys(found) if JAPANESE.search(text)]


def translate(data, path, mapping):
    """(bundle bytes, CRC of its serialized file, strings replaced)."""
    unity = _unity()
    bundle = unity.load(data)
    count = 0

    def swap(text):
        nonlocal count
        new = mapping.get(text)
        if new:
            count += 1
            return new
        return text

    if path.startswith(PREFAB_PREFIXES):
        expected = {}
        for obj, tree in _labels(bundle):
            new = swap(tree["m_text"])
            if new != tree["m_text"]:
                tree["m_text"] = new
                obj.save_typetree(tree)
            expected[obj.path_id] = tree
    elif path.startswith(SCENARIO_PREFIX):
        asset = _text_object(bundle, path).read()
        strings, rest = read_scenario(_script_bytes(asset))
        expected = write_scenario([swap(text) for text in strings], rest)
        asset.m_Script = expected.decode("utf-8", "surrogateescape")
        asset.save()
    else:
        obj = _text_object(bundle, path)
        expected = _strings(obj.read_typetree(), swap)
        obj.save_typetree(expected)
    result = bundle.file.save(packer="lz4")
    loaded = unity.load(result)
    if path.startswith(PREFAB_PREFIXES):
        actual = {obj.path_id: tree for obj, tree in _labels(loaded)}
    elif path.startswith(SCENARIO_PREFIX):
        actual = _script_bytes(_text_object(loaded, path).read())
    else:
        actual = _text_object(loaded, path).read_typetree()
    if actual != expected:
        raise AssetTextError(f"{path}: translated bundle did not round-trip")
    return result, bundle_crc(loaded), count


def bundle_crc(bundle):
    """Manifest CRC of a loaded bundle.

    It covers every file of the bundle in order: the serialized file and, for
    dialogs with images, its .resS resource file.
    """
    crc = 0
    for part in bundle.file.files.values():
        crc = zlib.crc32(part.reader.bytes if hasattr(part, "reader") else bytes(part.bytes), crc)
    return crc
