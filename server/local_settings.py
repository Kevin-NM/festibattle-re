"""Machine-specific settings shared by start.bat, the servers and client tools.

Each value is taken from, in order:

1. an environment variable (`DGS_*`; older names still work),
2. `server/settings.local.json` (git-ignored; copy settings.example.json),
3. the built-in default for the original MuMu setup.

Run `python server/local_settings.py` to print the values in use, or
`--batch` for the `NAME=value` lines start.bat reads.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LOCAL_PATH = os.path.join(HERE, "settings.local.json")

# Constants of the game itself, not of this machine.
GAME_PACKAGE = "jp.colopl.gvg"
GAME_ACTIVITY = f"{GAME_PACKAGE}/jp.colopl.app.activity.StartActivity"

# key: (environment variables, newest first; default)
_SPEC = {
    "adb": (("DGS_ADB", "FESTIB_ADB"),
            r"C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe"),
    "main_serial": (("DGS_SERIAL", "FESTIB_SERIAL"), "127.0.0.1:16416"),
    "guest_serial": (("DGS_GUEST_SERIAL",), "127.0.0.1:16384"),
    "guest_host": (("DGS_GUEST_HOST", "FESTIBATTLE_LAN_HOST"), "192.168.1.114"),
    "frida_python": (("DGS_FRIDA_PY",),
                     os.path.join(ROOT, "work", "scratch_frida", "venv16", "Scripts", "python.exe")),
    # HTTPS folder of the Guest asset packs for the one-APK Guest build
    # (GuestCacheAssets01.zip ...); empty: that build cannot start here.
    "guest_asset_base": (("DGS_GUEST_ASSET_BASE",), ""),
    # Read-only S3/R2 access key of that folder's bucket: the bucket stays
    # private and the server hands out expiring addresses (asset_url.py).
    "guest_asset_key_id": (("DGS_GUEST_ASSET_KEY_ID",), ""),
    "guest_asset_secret": (("DGS_GUEST_ASSET_SECRET",), ""),
    # Dashboard password; when set, every Dashboard request needs it (browser
    # login prompt, any user name) and the Dashboard may be opened from another
    # address, e.g. over Tailscale on a seedbox.  Empty: this PC only.
    "dashboard_password": (("DGS_DASHBOARD_PASSWORD",), ""),
}
SECRET_KEYS = {"guest_asset_secret", "dashboard_password"}


class SettingsError(ValueError):
    """settings.local.json cannot be used."""


def _file_values(path):
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except ValueError as error:
        raise SettingsError(f"{path}: {error}") from error
    if not isinstance(data, dict):
        raise SettingsError(f"{path}: expected a JSON object")
    unknown = sorted(set(data) - set(_SPEC))
    if unknown:
        raise SettingsError(f"{path}: unknown keys {', '.join(unknown)}")
    bad = sorted(key for key, value in data.items() if not isinstance(value, str) or not value)
    if bad:
        raise SettingsError(f"{path}: {', '.join(bad)}: must be a non-empty string")
    return data


def load(path=LOCAL_PATH, environ=os.environ):
    """Return {key: (value, source)} for every setting."""
    stored = _file_values(path)
    values = {}
    for key, (names, default) in _SPEC.items():
        name = next((name for name in names if environ.get(name)), None)
        if name:
            values[key] = (environ[name], name)
        elif key in stored:
            values[key] = (stored[key], os.path.basename(path))
        else:
            values[key] = (default, "default")
    return values


try:
    _VALUES = load()
except SettingsError as _error:
    if __name__ == "__main__":
        print(f"[X] {_error}", file=sys.stderr)
        sys.exit(1)
    raise
ADB = _VALUES["adb"][0]
MAIN_SERIAL = _VALUES["main_serial"][0]
GUEST_SERIAL = _VALUES["guest_serial"][0]
GUEST_HOST = _VALUES["guest_host"][0]
FRIDA_PYTHON = _VALUES["frida_python"][0]
GUEST_ASSET_BASE = _VALUES["guest_asset_base"][0]
GUEST_ASSET_KEY_ID = _VALUES["guest_asset_key_id"][0]
GUEST_ASSET_SECRET = _VALUES["guest_asset_secret"][0]
DASHBOARD_PASSWORD = _VALUES["dashboard_password"][0]


def main(argv):
    if "--batch" in argv:
        # start.bat runs `for /f` over these lines; values hold no line breaks.
        for key in ("adb", "main_serial", "guest_host"):
            print(f"{key.upper()}={_VALUES[key][0]}")
        print(f"GAME_PACKAGE={GAME_PACKAGE}")
        print(f"GAME_ACTIVITY={GAME_ACTIVITY}")
        return 0
    for key, (value, source) in _VALUES.items():
        if key in SECRET_KEYS and value:
            value = "(set)"
        print(f"{key:18} {value}   ({source})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
