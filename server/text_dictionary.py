"""Whole-text translation dictionary for game data and server responses.

i18n/<language>/dictionary/*.json each hold {"<Japanese>": "<translation>"}
(the files only group the entries for translators; empty translations are
ignored). A string is translated only when it matches an entry exactly, so
player names and other free text are left alone.

Many texts differ only in the hero they mention ("ルシファーで…", "アーサーで…").
Their entry uses the placeholder {chara} instead: when a string has no exact
entry, every hero name in it is replaced with {chara} and that template is
looked up (first skipping names joined to other katakana, then not); the translated hero names (from the reviewed hero data,
i18n/<language>/fixed-data/101.json) are then put back in order.
"""

import json
import os
import re
import threading

CHARA = "{chara}"
HERO_TABLE = "charas"
KATAKANA = "ァ-ヺー"   # katakana letters and the long-vowel mark ー

_CACHE = {}
_LOCK = threading.Lock()


class DictionaryError(ValueError):
    """A malformed dictionary file."""


def hero_names(i18n_dir, language):
    """{Japanese hero name: translated name} from the reviewed hero data."""
    path = os.path.join(i18n_dir, language, "fixed-data", "101.json")
    try:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f).get(HERO_TABLE, {})
    except FileNotFoundError:
        return {}
    names = {}
    for fields in rows.values():
        entry = fields.get("name") if isinstance(fields, dict) else None
        if isinstance(entry, dict) and entry.get("source") and entry.get("text"):
            names[entry["source"]] = entry["text"]
    return names


def name_pattern(names, strict=True):
    """Regex matching any of these names, longest first (None for no names).

    A strict pattern skips a name joined to more katakana, which is usually
    part of another word (エル in ジュエル, ネコ in ネコムート, ジン in エンジン);
    new entries are written with it. The loose pattern also takes those
    names (ルシファーウェアメダル), for entries a translator already confirmed.
    """
    if not names:
        return None
    alternatives = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    if not strict:
        return re.compile(alternatives)
    return re.compile(f"(?<![{KATAKANA}])(?:{alternatives})(?![{KATAKANA}])")


def template(text, pattern):
    """(text with every hero name replaced by {chara}, the names in order)."""
    if pattern is None:
        return text, []
    found = pattern.findall(text)
    return (pattern.sub(CHARA, text), found) if found else (text, [])


class Dictionary:
    def __init__(self, entries, names):
        self.entries = entries
        self.names = names
        self.patterns = (name_pattern(names), name_pattern(names, strict=False))

    def __bool__(self):
        return bool(self.entries)

    def translate(self, text):
        """The translation of one string, or None."""
        found = self.entries.get(text)
        if found is not None:
            return found
        for pattern in self.patterns:
            shape, heroes = template(text, pattern)
            found = self.entries.get(shape) if heroes else None
            parts = found.split(CHARA) if found is not None else []
            if len(parts) == len(heroes) + 1:
                result = parts[0]
                for hero, rest in zip(heroes, parts[1:]):
                    result += self.names.get(hero, hero) + rest
                return result
        return None

    def apply(self, data):
        """Translate every string inside msgpack-like data in place; return the count."""
        count = 0
        if isinstance(data, dict):
            for key, value in data.items():
                if isinstance(value, str):
                    text = self.translate(value)
                    if text is not None:
                        data[key] = text
                        count += 1
                else:
                    count += self.apply(value)
        elif isinstance(data, list):
            for index, value in enumerate(data):
                if isinstance(value, str):
                    text = self.translate(value)
                    if text is not None:
                        data[index] = text
                        count += 1
                else:
                    count += self.apply(value)
        return count


def _files(i18n_dir, language):
    folder = os.path.join(i18n_dir, language, "dictionary")
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except FileNotFoundError:
        return []
    return [os.path.join(folder, n) for n in names]


def stamp(i18n_dir, language):
    """Changes whenever a dictionary file or the hero names change."""
    paths = _files(i18n_dir, language) + [os.path.join(i18n_dir, language, "fixed-data", "101.json")]
    result = []
    for path in paths:
        try:
            result.append((path, os.stat(path).st_mtime_ns))
        except FileNotFoundError:
            pass
    return tuple(result)


def load(i18n_dir, language):
    """The Dictionary for a language (cached until its files change)."""
    key = (i18n_dir, language)
    current = stamp(i18n_dir, language)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and cached[0] == current:
            return cached[1]
    entries = {}
    for path in _files(i18n_dir, language):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise DictionaryError(f"dictionary must be {{Japanese: translation}}: {path}")
        entries.update((k, v) for k, v in data.items() if v.strip() and (v != k or CHARA in k))
    result = Dictionary(entries, hero_names(i18n_dir, language))
    with _LOCK:
        _CACHE[key] = (current, result)
    return result
