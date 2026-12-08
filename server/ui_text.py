"""Translated UI text bundles and the asset manifest that points to them.

The game reads its UI strings from small asset bundles under lang_ja/texts/
(one MonoBehaviour per bundle: a table name and key/value string pairs). The
language is fixed in the client, so another language cannot get its own
lang_<code> folder. Instead a client set to another language is given its own
asset manifest (through AssetHash in the provision answer) in which those
bundles have new versions with the translated values. Unity caches bundles by
name and version, so both languages stay cached side by side.

Translations live in i18n/<language>/lang/<bundle path>.json, for example
i18n/zh-TW/lang/texts/ui/outgame.json:

    {"Party": {"source": "パーティ", "text": "隊伍"}, ...}

A value is replaced only while the bundle still holds the recorded Japanese
source. The original assets are never changed: built bundles and the manifest
go to data/i18n_assets/<language>/a/..., which the CDN handler serves for
files the original assets do not have.
"""

import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
import threading
import urllib.parse
import zlib

import asset_text
import game_language

ROOT = game_language.ROOT
ASSETS_DIR = os.path.join(ROOT, "data", "assets")
BUILD_DIR = os.path.join(ROOT, "data", "i18n_assets")
LANG_PREFIX = "lang_ja/"
ERROR_TABLE = "ErrorMessage"
ERROR_STAMP = 8
UNITY_VERSION = "2022.3.57f1"

ABBM_HEADER = struct.Struct("<4sIHH6I")
ABBM_RECORD = struct.Struct("<II16sIQII")
RECORD_VERSION = 8   # offset of the 16-byte version inside a record
MONO_HEADER = 28     # m_GameObject, m_Enabled, m_Script

# One tutorial bundle has a space in its name ("..._weargemfragment _dialog.ab").
CACHE_PATH = re.compile(r"(?:__manifests/manifest\.abbm|(?:lang_ja|scenario/data|tutorial/dialogdata"
                        r"|tutorial/commentatordialogdata|result|ui/battleevent)"
                        r"/[a-z0-9_/]+(?: [a-z0-9_/]+)*\.ab)\.[0-9a-f]{32}")

_CACHE = {}
_MD5 = {}
_LOCK = threading.Lock()


class UiTextError(ValueError):
    """A malformed manifest, bundle or translation file."""


# ------------------------------------------------------------------ tables

def _string(raw, at):
    length = struct.unpack_from("<i", raw, at)[0]
    if length < 0 or at + 4 + length > len(raw):
        raise UiTextError("bad string in text table")
    return raw[at + 4:at + 4 + length].decode("utf-8"), at + 4 + (length + 3) // 4 * 4


def _pack_string(text):
    data = text.encode("utf-8")
    return struct.pack("<i", len(data)) + data + b"\0" * (-len(data) % 4)


def read_table(raw):
    """(header, name, [(key, value), ...]) of a text table MonoBehaviour.

    Most tables are pairs of strings. The ErrorMessage table instead has an
    8-byte stamp after its name and (int code, string) entries; its keys are
    the codes as strings, and the stamp is kept at the end of the header.
    """
    name, at = _string(raw, MONO_HEADER)
    header = raw[:MONO_HEADER]
    if name == ERROR_TABLE:
        header += raw[at:at + ERROR_STAMP]
        at += ERROR_STAMP
    count = struct.unpack_from("<i", raw, at)[0]
    at += 4
    pairs = []
    for _ in range(count):
        if name == ERROR_TABLE:
            key = str(struct.unpack_from("<i", raw, at)[0])
            at += 4
        else:
            key, at = _string(raw, at)
        value, at = _string(raw, at)
        pairs.append((key, value))
    if at != len(raw):
        raise UiTextError(f"unexpected data after text table {name!r}")
    return header, name, pairs


def write_table(header, name, pairs):
    if name == ERROR_TABLE:
        body = b"".join(struct.pack("<i", int(key)) + _pack_string(value) for key, value in pairs)
        return (header[:MONO_HEADER] + _pack_string(name) + header[MONO_HEADER:]
                + struct.pack("<i", len(pairs)) + body)
    body = b"".join(_pack_string(key) + _pack_string(value) for key, value in pairs)
    return header + _pack_string(name) + struct.pack("<i", len(pairs)) + body


def translate_pairs(pairs, translations):
    """Pairs with translated values, plus keys whose Japanese source changed."""
    result, stale = [], []
    for key, value in pairs:
        entry = translations.get(key)
        if entry is not None and entry.get("source") == value:
            result.append((key, entry["text"]))
        else:
            if entry is not None:
                stale.append(key)
            result.append((key, value))
    return result, stale


# ----------------------------------------------------------------- bundles

def _unity():
    import warnings
    import UnityPy
    UnityPy.config.FALLBACK_UNITY_VERSION = UNITY_VERSION
    warnings.filterwarnings("ignore", module="UnityPy")
    return UnityPy


def translate_bundle(data, translations):
    """(bundle bytes, CRC of its serialized file, stale keys)."""
    unity = _unity()
    bundle = unity.load(data)
    (table,) = (obj for obj in bundle.objects if obj.type.name == "MonoBehaviour")
    header, name, pairs = read_table(table.get_raw_data())
    pairs, stale = translate_pairs(pairs, translations)
    changed = write_table(header, name, pairs)
    table.set_raw_data(changed)
    result = bundle.file.save(packer="lz4")
    loaded = unity.load(result)
    (verified,) = (obj.get_raw_data() for obj in loaded.objects if obj.type.name == "MonoBehaviour")
    if verified != changed:
        raise UiTextError(f"text bundle {name!r} did not round-trip")
    (serialized,) = loaded.file.files.values()
    return result, zlib.crc32(serialized.reader.bytes), stale


# ---------------------------------------------------------------- manifest

def manifest_records(data):
    """[(record offset, logical bundle path, version bytes)] of an ABBM file."""
    magic, version, header_size, record_size, records_at, count, names_at, names_size, *_ = (
        ABBM_HEADER.unpack_from(data))
    if (magic != b"ABBM" or version != 1 or header_size != ABBM_HEADER.size
            or record_size != ABBM_RECORD.size or names_at + names_size > len(data)):
        raise UiTextError("unsupported asset manifest")
    names = data[names_at:names_at + names_size]
    records = []
    for index in range(count):
        offset = records_at + index * record_size
        name_at, name_size, bundle_version, *_ = ABBM_RECORD.unpack_from(data, offset)
        records.append((offset, names[name_at:name_at + name_size].decode("utf-8"), bundle_version))
    return records


def bundle_file(path, version):
    stem, _ = os.path.splitext(path)
    return f"{stem}_{version.hex()}.ab"


def _translation_files(language):
    """{logical bundle path: translation file}: lang/ tables and assets/ maps."""
    found = {}
    for folder_name, prefix in (("lang", LANG_PREFIX), ("assets", "")):
        base = os.path.join(game_language.I18N_DIR, language, folder_name)
        for folder, _, files in os.walk(base):
            for file in files:
                if file.endswith(".json"):
                    full = os.path.join(folder, file)
                    relative = os.path.relpath(full, base).replace(os.sep, "/")
                    found[prefix + relative[:-len(".json")] + ".ab"] = full
    return found


def _load_translations(path, bundle=LANG_PREFIX):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if asset_text.handles(bundle):
        if not isinstance(data, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in data.items()):
            raise UiTextError(f"asset translation must be {{Japanese: translation}}: {path}")
        return data
    if not isinstance(data, dict) or not all(
            isinstance(entry, dict) and isinstance(entry.get("source"), str)
            and isinstance(entry.get("text"), str) for entry in data.values()):
        raise UiTextError(f"malformed UI translation file: {path}")
    return data


def build_manifest(manifest, assets_dir, translations, write):
    """Manifest bytes with translated text bundles; write(path, data) stores bundles.

    translations maps a logical bundle path to its translations: a
    {key: {"source", "text"}} table for lang_ja/texts/..., a {Japanese:
    translation} map for story and tutorial bundles (see asset_text).
    Returns (manifest bytes, stale keys).
    """
    patched = bytearray(manifest)
    stale = {}
    pending = dict(translations)
    for offset, path, version in manifest_records(manifest):
        if path not in pending:
            continue
        if not (path.startswith(LANG_PREFIX) or asset_text.handles(path)):
            continue
        table = pending.pop(path)
        with open(os.path.join(assets_dir, "a", bundle_file(path, version)), "rb") as f:
            data = f.read()
        if path.startswith(LANG_PREFIX):
            bundle, crc, keys = translate_bundle(data, table)
        else:
            bundle, crc, _ = asset_text.translate(data, path, table)
            keys = []
        if keys:
            stale[path] = keys
        new_version = hashlib.md5(bundle).digest()
        write(bundle_file(path, new_version), bundle)
        struct.pack_into("<16sIQ", patched, offset + RECORD_VERSION, new_version, crc, len(bundle))
    if pending:
        raise UiTextError(f"translations for bundles not in the manifest: {sorted(pending)}")
    return bytes(patched), stale


def _write_file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.isfile(path):
        with open(path, "rb") as f:
            if f.read() == data:
                return
    temporary = path + ".tmp"
    with open(temporary, "wb") as f:
        f.write(data)
    os.replace(temporary, path)


def asset_hash(language, base_hash):
    """AssetHash for a client in this language (base_hash when nothing is translated)."""
    if language == game_language.ORIGINAL:
        return base_hash
    files = _translation_files(language)
    if not files:
        return base_hash
    manifest_path = os.path.join(ASSETS_DIR, "a", "__manifests", f"manifest_{base_hash}.abbm")
    stamp = (base_hash, os.path.getmtime(manifest_path),
             tuple(sorted((path, os.path.getmtime(full)) for path, full in files.items())))
    with _LOCK:
        cached = _CACHE.get(language)
        if cached and cached[0] == stamp:
            return cached[1]
        with open(manifest_path, "rb") as f:
            manifest = f.read()
        out = os.path.join(BUILD_DIR, language, "a")
        translations = {path: _load_translations(full, path) for path, full in files.items()}
        built = []

        def write(name, data):
            _write_file(os.path.join(out, name), data)
            built.append(name)

        patched, stale = build_manifest(manifest, ASSETS_DIR, translations, write)
        for path, keys in stale.items():
            print(f"  [ui-text] {language} {path}: Japanese changed, kept original for {keys}",
                  flush=True)
        result = hashlib.md5(patched).hexdigest()
        _write_file(os.path.join(out, "__manifests", f"manifest_{result}.abbm"), patched)
        _CACHE[language] = (stamp, result, built)
        return result


def _md5(path):
    stamp = (path, os.path.getmtime(path), os.path.getsize(path))
    with _LOCK:
        if stamp in _MD5:
            return _MD5[stamp]
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    with _LOCK:
        _MD5[stamp] = digest.hexdigest()
    return _MD5[stamp]


def cache_name(name):
    """Unity cache path of a CDN file: a/x/y_<version>.ab -> x/y.ab.<version>."""
    stem, extension = os.path.splitext(name)
    stem, _, version = stem.rpartition("_")
    if extension == ".abbm":
        return f"{os.path.dirname(stem)}/manifest.abbm.{version}".lstrip("/")
    return f"{stem}{extension}.{version}"


def cache_files(language, base_hash):
    """(asset hash, files) the game cache needs for this language.

    Each file is {"cache": path under the cache root, "url": path on this
    server, "size": bytes, "md5": hex}: the manifest, then the translated
    text bundles. The client deletes manifests it is not using, so the
    manifest of the current language is always listed, Japanese included.
    """
    current = asset_hash(language, base_hash)
    if current == base_hash:
        root, names = ASSETS_DIR, []
    else:
        root, names = os.path.join(BUILD_DIR, language), list(_CACHE[language][2])
    names.insert(0, f"__manifests/manifest_{current}.abbm")
    files = []
    for name in names:
        full = os.path.join(root, "a", name)
        files.append({"cache": cache_name(name), "url": "/assets/a/" + urllib.parse.quote(name),
                      "size": os.path.getsize(full), "md5": _md5(full), "local": full})
    return current, files


def sync_device(shell, push, cache_root, files):
    """Copy missing or different files into a rooted device's game cache.

    shell(command) runs a root shell command and returns its output;
    push(local, remote) copies a file to the device. Returns the cache paths
    that were copied.
    """
    for entry in files:
        if not CACHE_PATH.fullmatch(entry["cache"]):
            raise UiTextError(f"bad cache path: {entry['cache']}")
    owner = shell(f"stat -c %u:%g '{cache_root}'").strip()
    if not re.fullmatch(r"\d+:\d+", owner):
        raise UiTextError(f"game cache not found: {cache_root}")
    # Each adb call costs ~0.1 s and stories add hundreds of files, so the whole
    # sync is a fixed handful of calls: list checksums, push one folder, copy it
    # into the cache, list checksums again.
    current = _device_md5(shell, cache_root, files)
    changed = [entry for entry in files if current.get(entry["cache"]) != entry["md5"]]
    if not changed:
        return []
    with tempfile.TemporaryDirectory() as local:
        for entry in changed:
            target = os.path.join(local, *entry["cache"].split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(entry["local"], target)
        shell(f"rm -rf '{DEVICE_STAGING}'")
        push(local, DEVICE_STAGING)
    shell(f"cd '{DEVICE_STAGING}' && find . -type f | while read -r f; do "
          f"t='{cache_root}'/\"${{f#./}}\"; mkdir -p \"${{t%/*}}\" && cp \"$f\" \"$t.part\" "
          f"&& chown {owner} \"$t.part\" && chmod 660 \"$t.part\" && mv \"$t.part\" \"$t\"; "
          f"done; cd / && rm -rf '{DEVICE_STAGING}'")
    after = _device_md5(shell, cache_root, changed)
    failed = [entry["cache"] for entry in changed if after.get(entry["cache"]) != entry["md5"]]
    if failed:
        raise UiTextError(f"copy to the device failed: {failed[:5]} ({len(failed)} files)")
    return [entry["cache"] for entry in changed]


DEVICE_STAGING = "/data/local/tmp/festi-ui-text"


def _device_md5(shell, cache_root, files):
    """{cache path: md5} of the files in the folders of files, in one device command.

    A command naming every path is too long for `su -c`, so this lists folders.
    """
    folders = " ".join(sorted({f"'{os.path.dirname(entry['cache'])}'" for entry in files}))
    listing = shell(f"cd '{cache_root}' && find {folders} -maxdepth 1 -type f "
                    f"-exec md5sum {{}} + 2>/dev/null; true")
    current = {}
    for line in listing.splitlines():
        digest, _, path = line.partition("  ")
        current[path.strip()] = digest
    return current


def built_file(relative):
    """A built language file for a CDN path relative to the assets folder, or None."""
    relative = relative.replace("\\", "/")
    if not relative.startswith("a/"):
        return None
    for language in game_language.LANGUAGES:
        if language == game_language.ORIGINAL:
            continue
        base = os.path.join(BUILD_DIR, language)
        full = os.path.normpath(os.path.join(base, relative))
        if full.startswith(base + os.sep) and os.path.isfile(full):
            return full
    return None
