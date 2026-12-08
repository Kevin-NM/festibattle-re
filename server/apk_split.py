"""Install the asset-pack split of Main's game-text language.

Text typed into the game's screens lives in split_UnityDataAssetPack.apk, not
in the downloadable text tables (client/patch_zh_text.py).  A split is per
install, so the dashboard swaps it before a launch: the Japanese split (with
the Chinese font, which keeps Japanese as it was) or the one with the
translated screen text.  Both stay in a cache folder on the device, so
switching back and forth is a local copy; a marker file records which split
is installed, so an unchanged launch costs two short adb calls.
"""

import hashlib
import os
from pathlib import Path
import re
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
FONT_SPLIT = ROOT / "work" / "zh_font" / "split_UnityDataAssetPack.apk"
TEXT_DIR = ROOT / "work" / "zh_text"
SPLIT_NAME = "split_UnityDataAssetPack.apk"
DEVICE_CACHE = "/data/local/tmp/festi-split"
MARKER = DEVICE_CACHE + "/installed"
_LOCK = threading.Lock()
_MD5 = {}


class SplitError(RuntimeError):
    pass


def _translations(language):
    return ROOT / "i18n" / language / "apk" / "builtin.json"


def local_split(language, log=print):
    """The split file for a language, built when its translations changed; None if unknown."""
    if not FONT_SPLIT.is_file():
        return None
    translations = _translations(language)
    if not translations.is_file():
        return FONT_SPLIT
    output = TEXT_DIR / language / SPLIT_NAME
    newest = max(translations.stat().st_mtime, FONT_SPLIT.stat().st_mtime)
    with _LOCK:
        if not output.is_file() or output.stat().st_mtime < newest:
            sys.path.insert(0, str(ROOT / "client"))
            import patch_zh_text
            log(f"[split] building {language} screen text split")
            data = patch_zh_text.patch_split(FONT_SPLIT, language, log)
            output.parent.mkdir(parents=True, exist_ok=True)
            temporary = output.with_suffix(".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, output)
    return output


def _md5(path):
    stamp = (str(path), path.stat().st_mtime, path.stat().st_size)
    if stamp not in _MD5:
        digest = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        _MD5[stamp] = digest.hexdigest()
    return _MD5[stamp]


def installed_path(shell, package):
    """Path of the package's installed asset-pack split."""
    for line in shell(f"pm path {package}").splitlines():
        path = line.strip().removeprefix("package:")
        if path.endswith("/" + SPLIT_NAME):
            if not re.fullmatch(r"/data/app/[\w.~=/+-]+", path):
                raise SplitError(f"unexpected split path: {path}")
            return path
    raise SplitError(f"{package} has no {SPLIT_NAME}")


def sync(shell, push, package, local):
    """Install the local split on the device unless it already is; True if copied.

    shell(command) runs a root shell command; push(local, remote) copies a file.
    The game must be stopped.
    """
    md5 = _md5(Path(local))
    target = installed_path(shell, package)
    stat = f"stat -c '%s %Y' '{target}'"
    state = shell(f"{stat}; cat '{MARKER}' 2>/dev/null; true").splitlines()
    if len(state) >= 2 and state[1].strip() == f"{md5} {state[0].strip()}":
        return False
    cached = f"{DEVICE_CACHE}/{md5}.apk"
    if shell(f"md5sum '{cached}' 2>/dev/null; true").split(" ", 1)[0] != md5:
        keep = state[1].split(" ", 1)[0] if len(state) >= 2 else "-"
        # Keep the split that is installed now, so switching back is a local copy.
        shell(f"mkdir -p '{DEVICE_CACHE}' && cd '{DEVICE_CACHE}' && "
              f"for f in *.apk *.part; do [ \"$f\" = '{keep}.apk' ] || rm -f \"$f\"; done; true")
        push(str(local), cached + ".part")
        shell(f"mv '{cached}.part' '{cached}'")
        if shell(f"md5sum '{cached}'").split(" ", 1)[0] != md5:
            raise SplitError("copying the split to the device failed")
    shell(f"cp '{cached}' '{target}' && chown system:system '{target}' && chmod 644 '{target}' "
          f"&& echo \"{md5} $({stat})\" > '{MARKER}'")
    if shell(f"md5sum '{target}'").split(" ", 1)[0] != md5:
        raise SplitError("installing the split failed")
    return True
