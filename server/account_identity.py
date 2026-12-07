"""Archived account identity, kept out of version control.

The captured account's loginId, bearer token and userId live in
``server/account.local.json`` (git-ignored).  Environment variables
``DGS_LOGIN_ID`` / ``DGS_TOKEN`` / ``DGS_USER_ID`` override the file.
Without either, deterministic placeholders keep a fresh checkout runnable.
See ``account.example.json`` for the expected shape.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL_PATH = os.path.join(HERE, "account.local.json")

_PLACEHOLDER = {
    "loginId": "00000000-0000-4000-8000-000000000001",
    "token": "00000000-0000-4000-8000-000000000002",
    "userId": "00000000-0000-4000-8000-000000000003",
}
_ENV = {"loginId": "DGS_LOGIN_ID", "token": "DGS_TOKEN", "userId": "DGS_USER_ID"}


def _load():
    values = dict(_PLACEHOLDER)
    try:
        with open(LOCAL_PATH, encoding="utf-8") as f:
            stored = json.load(f)
        values.update({k: stored[k] for k in _PLACEHOLDER if stored.get(k)})
    except FileNotFoundError:
        pass
    for key, env in _ENV.items():
        if os.environ.get(env):
            values[key] = os.environ[env]
    return values


_VALUES = _load()
LOGIN_ID = _VALUES["loginId"]
TOKEN = _VALUES["token"]
USER_ID = _VALUES["userId"]
