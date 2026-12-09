"""Game text language for each client, and the translated fixed-data tables.

Japanese is the original. The fixed-data files on disk are never changed: a
client set to another language gets a copy of a table with the translated
fields swapped in, built in memory. The check-version answer then carries the
copy's hash and size and its own data version, so the client downloads the
translated tables again (and the originals again when it switches back).

Translations live in i18n/<language>/fixed-data/<dataType>.json:

    {"charas": {"1": {"name": {"source": "<Japanese>", "text": "<translation>"},
                      "profile.description": {...}}}}

The top-level key is the table inside fixedDataList, then the row id (a row
without "id" is keyed by its first "...Id" field, e.g. charaSkinId), then a
dotted path to the field. A path part inside a list picks the element by its
id, so "colors.10101.name" is the name of the color with id 10101. A field is replaced only while it still holds the
recorded Japanese source, so a changed original is reported instead of
silently getting an old translation.

After those fields, every remaining string that matches the whole-text
dictionary (text_dictionary.py, i18n/<language>/dictionary/) is translated
too; the same dictionary translates the server's own msgpack responses.

The Main emulator (this PC's loopback) uses the language chosen on the
Dashboard. A LAN device uses the language its Guest RE launcher registered
for its address, otherwise Japanese.
"""

import contextvars
import hashlib
import json
import os
import threading

import msgpack

import state_store
import fixed_overrides
import text_dictionary

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ORIGINAL = "ja"
LANGUAGES = (ORIGINAL, "zh-TW")
STATE_PATH = os.path.join(HERE, "game_language.json")
I18N_DIR = os.path.join(ROOT, "i18n")
FIXED_DATA_DIR = os.path.join(ROOT, "data", "assets", "api", "fixed-data", "load")
MAIN = "main"

# Language of the request being answered; set by the HTTPS handler.
REQUEST_LANGUAGE = contextvars.ContextVar("game_language", default=ORIGINAL)

_CACHE = {}
_CACHE_LOCK = threading.Lock()


class LanguageError(ValueError):
    """An unknown language or a malformed translation file."""


def _empty_state():
    return {MAIN: ORIGINAL, "peers": {}}


def _valid_state(data):
    return (isinstance(data, dict) and data.get(MAIN) in LANGUAGES
            and isinstance(data.get("peers"), dict)
            and all(value in LANGUAGES for value in data["peers"].values()))


def load_state():
    return state_store.read_json(STATE_PATH, _empty_state, _valid_state)


def _check(language):
    if language not in LANGUAGES:
        raise LanguageError(f"unknown language: {language!r}")
    return language


def main_language():
    return load_state()[MAIN]


def set_main_language(language):
    _check(language)
    with state_store.LOCK:
        state = load_state()
        state[MAIN] = language
        state_store.write_json(STATE_PATH, state)


def set_peer_language(address, language):
    """Remember the language a LAN device asked for (keyed by its address)."""
    _check(language)
    with state_store.LOCK:
        state = load_state()
        if language == ORIGINAL:
            state["peers"].pop(address, None)
        else:
            state["peers"][address] = language
        state_store.write_json(STATE_PATH, state)


def language_for(local, address):
    """Language for a request: Main on loopback, otherwise by LAN address."""
    state = load_state()
    if local:
        return state[MAIN]
    return state["peers"].get(address, ORIGINAL)


def _translation_path(language, data_type):
    return os.path.join(I18N_DIR, language, "fixed-data", f"{data_type}.json")


def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except FileNotFoundError:
        return None


def _row_key(row):
    if "id" in row:
        return row["id"]
    for key, value in row.items():
        if key.endswith("Id") and isinstance(value, (int, str)):
            return value
    return None


def _rows_by_id(rows):
    found = {}
    for row in rows:
        if isinstance(row, dict):
            key = _row_key(row)
            if key is not None:
                found[str(key)] = row
    return found


def _child(holder, part):
    if isinstance(holder, dict):
        return holder.get(part)
    if isinstance(holder, list):
        return _rows_by_id(holder).get(part)
    return None


def _set_field(row, path, source, text):
    """Replace one dotted field if it still holds `source`; return why not."""
    parts = path.split(".")
    holder = row
    for part in parts[:-1]:
        holder = _child(holder, part)
        if holder is None:
            return "missing"
    if not isinstance(holder, dict) or parts[-1] not in holder:
        return "missing"
    if holder[parts[-1]] != source:
        return "changed"
    holder[parts[-1]] = text
    return None


def apply_translations(data, translations):
    """Swap translated fields into an unpacked fixed-data response in place.

    Returns a list of "table/id/field: reason" strings for entries that were
    skipped because the row or field is gone or the Japanese text changed.
    """
    tables = data.get("fixedDataList") if isinstance(data, dict) else None
    if not isinstance(tables, dict):
        raise LanguageError("fixed data has no fixedDataList")
    if not isinstance(translations, dict):
        raise LanguageError("translation file must be a JSON object")
    skipped = []
    for table, entries in translations.items():
        rows = tables.get(table)
        if not isinstance(rows, list) or not isinstance(entries, dict):
            skipped.append(f"{table}: no such table")
            continue
        by_id = _rows_by_id(rows)
        for row_id, fields in entries.items():
            row = by_id.get(str(row_id))
            if row is None:
                skipped.append(f"{table}/{row_id}: no such row")
                continue
            for path, entry in fields.items():
                if not (isinstance(entry, dict) and isinstance(entry.get("source"), str)
                        and isinstance(entry.get("text"), str)):
                    raise LanguageError(f"{table}/{row_id}/{path}: needs source and text")
                reason = _set_field(row, path, entry["source"], entry["text"])
                if reason:
                    skipped.append(f"{table}/{row_id}/{path}: {reason}")
    return skipped


def dictionary(language):
    return text_dictionary.load(I18N_DIR, language)


def localized_fixed_data(data_type, language):
    """Bytes of a fixed-data table as served: translated for `language` and
    with the local changes of fixed_overrides; None to serve the original file
    unchanged."""
    translated = language != ORIGINAL
    translation = _translation_path(language, data_type) if translated else None
    original = os.path.join(FIXED_DATA_DIR, f"{data_type}.msgpack")
    key = (str(data_type), language)
    stamp = (_mtime(translation) if translation else None, _mtime(original),
             text_dictionary.stamp(I18N_DIR, language) if translated else None,
             fixed_overrides.VERSION)
    if stamp[1] is None:
        return None
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] == stamp:
            return cached[1]
    words = dictionary(language) if translated else None
    body = None
    if stamp[0] is not None or words or fixed_overrides.applies_to(data_type):
        with open(original, "rb") as f:
            data = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
        changed = False
        if stamp[0] is not None:
            with open(translation, encoding="utf-8") as f:
                translations = json.load(f)
            for line in apply_translations(data, translations):
                print(f"  ! {language} fixed-data {data_type} kept original: {line}", flush=True)
            changed = True
        if words:
            changed |= words.apply(data) > 0
        changed |= fixed_overrides.apply(data_type, data)
        if changed:
            body = msgpack.packb(data, use_bin_type=True)
    with _CACHE_LOCK:
        _CACHE[key] = (stamp, body)
    return body


def localize_response(body, language):
    """A msgpack API response with its dictionary texts translated."""
    if language == ORIGINAL or not body:
        return body
    words = dictionary(language)
    if not words:
        return body
    try:
        data = msgpack.unpackb(body, raw=False, strict_map_key=False)
    except (ValueError, msgpack.UnpackException):
        return body
    if not isinstance(data, (dict, list)) or not words.apply(data):
        return body
    return msgpack.packb(data, use_bin_type=True)


def localize_check_version(body, language):
    """Point a check-version answer at the tables served for `language`
    (translated, or changed by fixed_overrides)."""
    data = msgpack.unpackb(body, raw=False, strict_map_key=False)
    summaries = data.get("dataSummaries") if isinstance(data, dict) else None
    if not isinstance(summaries, list) or not isinstance(data.get("dataVersion"), int):
        return body
    digest = hashlib.sha256(language.encode())
    changed = False
    for summary in summaries:
        translated = localized_fixed_data(summary.get("type"), language)
        if translated is None:
            continue
        summary["hash"] = hashlib.sha256(translated).hexdigest()
        summary["size"] = len(translated)
        digest.update(f"{summary['type']}:{summary['hash']};".encode())
        changed = True
    if not changed:
        return body
    # A different version per language and per translation content makes the
    # client drop its saved tables; it stays near the original timestamp.
    data["dataVersion"] += 1 + int(digest.hexdigest()[:8], 16) % 86400
    return msgpack.packb(data, use_bin_type=True)
