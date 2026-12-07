"""Who is playing: loginId -> save, session tokens and transfer codes.

The game stores the loginId it gets from /api/user/register or from a
transfer (タイトル > ≡ > データ連携 > 引継ぎコードで連携) and sends it to
/api/user/login; every later API call carries the session token from the
login response.  The server picks the save from those, not from the
client's IP address or the port it connected to.

The archived account's loginId always means "the save selected in the
Dashboard" (MAIN), so switching saves on the PC keeps working.  Every other
save has its own random loginId.  Saves made before this module answered to a
loginId derived from their public ID; those are still accepted ("legacy")
until the save is transferred with a code, which issues a random one.

State lives in server/accounts.json (git-ignored), under the shared state lock.
"""

import hmac
import secrets
import time
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import account_identity
import account_presets
import friend_lib
import savedata_lib as sd
import state_store



def path():
    """accounts.json next to the save file (follows tests and --state copies)."""
    return Path(sd.STATE_PATH).with_name("accounts.json")

MAIN = "@main"
# Transfer codes are a 12-digit number (the client sends a long) and a
# password without look-alike characters, as on the real title screen.
CODE_DIGITS = 12
PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
PASSWORD_LENGTH = 8


class AccountError(Exception):
    """A login, transfer or registration the server refuses; `status` is HTTP."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _valid(state):
    return (isinstance(state, dict) and isinstance(state.get("accounts"), dict)
            and isinstance(state.get("codes"), dict))


def _load():
    """Read the account table, creating it (with its secret) on first use."""
    with state_store.LOCK:
        state = state_store.read_json(str(path()), lambda: None, _valid)
        if state is None or not state.get("secret"):
            state = state or {"accounts": {}, "codes": {}}
            state["secret"] = secrets.token_hex(32)
            _save(state)
        return state


def secret():
    """Server-side signing key (created with the account table)."""
    return _load()["secret"]


def _save(state):
    state_store.write_json(str(path()), state)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _slots():
    return sd.load_state()["slots"]


def _slot(slot_id, slots=None):
    return next((s for s in (slots or _slots()) if s.get("id") == slot_id), None)


def legacy_login_id(slot):
    """The loginId older servers handed out for a LAN save (guessable)."""
    return str(uuid5(NAMESPACE_URL, f"festibattle-re:login:{friend_lib.public_id(slot)}"))


def main_login_ids():
    """loginIds that mean the archived (Main) account."""
    ids = {account_identity.LOGIN_ID}
    try:
        import msgpack
        import bootstrap_server  # late import: bootstrap imports this module
        path = Path(bootstrap_server.RAW_DIR) / "0003_api_user_login.req.bin"
        captured = msgpack.unpackb(path.read_bytes(), raw=False, strict_map_key=False)
        if isinstance(captured, dict) and isinstance(captured.get("loginId"), str):
            ids.add(captured["loginId"])
    except (OSError, ValueError, ImportError):
        pass
    return ids


def main_tokens():
    """Bearer tokens that mean the archived (Main) account."""
    tokens = {account_identity.TOKEN}
    captured = _captured_login_token()
    if captured:
        tokens.add(captured)
    return tokens


def _captured_login_token():
    import bootstrap_server  # late import: bootstrap imports this module
    header = bootstrap_server.CAPTURE_INDEX.get("/api/user/login", {}).get("headers", {})
    value = header.get("authorization") or header.get("Authorization") or ""
    return value.partition(" ")[2] or None


def session_token(slot, state=None):
    """The session token for a save (stable until its epoch is bumped)."""
    state = state or _load()
    epoch = state["accounts"].get(_key_for_slot(state, slot["id"]) or "", {}).get("epoch", 0)
    key = f"festibattle-re:session:{state['secret']}:{friend_lib.public_id(slot)}:{epoch}"
    return str(uuid5(NAMESPACE_URL, key))


def _key_for_slot(state, slot_id):
    return next((login_id for login_id, entry in state["accounts"].items()
                 if entry.get("slot") == slot_id), None)


# --- login ------------------------------------------------------------------

def binding_for_login(login_id, device=""):
    """MAIN or the save dict a loginId belongs to; raise AccountError if none."""
    if not isinstance(login_id, str) or not login_id:
        raise AccountError(400, "loginId missing")
    if any(hmac.compare_digest(login_id, known) for known in main_login_ids()):
        return MAIN
    with state_store.LOCK:
        state = _load()
        slots = _slots()
        entry = state["accounts"].get(login_id)
        if entry is not None:
            slot = _slot(entry.get("slot"), slots)
            if slot is None:
                raise AccountError(404, "the save for this loginId was deleted")
            entry["lastLogin"] = _now()
            if device:
                entry["device"] = device[:200]
            _save(state)
            return slot
        for slot in slots:
            if slot.get("id") == sd.DEFAULT_SLOT["id"] or slot.get("legacyLoginRevoked"):
                continue
            if hmac.compare_digest(login_id, legacy_login_id(slot)):
                state["accounts"][login_id] = {"slot": slot["id"], "legacy": True,
                                               "created": _now(), "lastLogin": _now(),
                                               "device": device[:200]}
                _save(state)
                return slot
    raise AccountError(404, "unknown loginId")


def binding_for_token(token):
    """MAIN, a save dict, or None for a missing or unknown bearer token."""
    if not token:
        return None
    if any(hmac.compare_digest(token, t) for t in main_tokens() if t):
        return MAIN
    state = _load()
    slots = _slots()
    for entry in state["accounts"].values():
        slot = _slot(entry.get("slot"), slots)
        if slot is not None and hmac.compare_digest(token, session_token(slot, state)):
            return slot
    return None


# --- registration -----------------------------------------------------------

def register(device=""):
    """Create a brand-new save and its random loginId (title screen > start)."""
    slot = sd.create_slot(account_presets.LABELS[account_presets.FRESH],
                          preset=account_presets.FRESH,
                          player_name=account_presets.PLAYER_NAMES[account_presets.FRESH])
    login_id = str(uuid4())
    with state_store.LOCK:
        state = _load()
        state["accounts"][login_id] = {"slot": slot["id"], "created": _now(),
                                       "device": device[:200]}
        _save(state)
    return slot, login_id


# --- transfer codes (引き継ぎコード) ----------------------------------------

def issue_code(slot_id):
    """Create or replace the transfer code of a save (MAIN for the archive)."""
    if slot_id != MAIN and _slot(slot_id) is None:
        raise AccountError(404, "no such save")
    number = secrets.randbelow(9 * 10 ** (CODE_DIGITS - 1)) + 10 ** (CODE_DIGITS - 1)
    password = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH))
    with state_store.LOCK:
        state = _load()
        state["codes"][slot_id] = {"number": number, "password": password, "created": _now()}
        _save(state)
    return {"number": number, "password": password}


def codes():
    return {slot_id: dict(code) for slot_id, code in _load()["codes"].items()}


def revoke_code(slot_id):
    with state_store.LOCK:
        state = _load()
        if state["codes"].pop(slot_id, None) is not None:
            _save(state)


def redeem_code(number, password):
    """Exchange a transfer code for a loginId.

    The code is single-use.  A save moves to the new device: its earlier
    loginIds (and its legacy one) stop working and its session token changes,
    like a transfer on the real service.
    """
    try:
        number = int(number)
    except (TypeError, ValueError):
        raise AccountError(400, "transfer number must be digits") from None
    if not isinstance(password, str):
        raise AccountError(400, "transfer password missing")
    with state_store.LOCK:
        state = _load()
        match = next((slot_id for slot_id, code in state["codes"].items()
                      if code.get("number") == number
                      and hmac.compare_digest(str(code.get("password", "")), password.strip())),
                     None)
        if match is None:
            raise AccountError(404, "wrong transfer number or password")
        del state["codes"][match]
        if match == MAIN:
            _save(state)
            return account_identity.LOGIN_ID
        previous = [k for k, e in state["accounts"].items() if e.get("slot") == match]
        epoch = max([state["accounts"][k].get("epoch", 0) for k in previous] or [0]) + 1
        for key in previous:
            del state["accounts"][key]
        login_id = str(uuid4())
        state["accounts"][login_id] = {"slot": match, "created": _now(), "epoch": epoch,
                                       "transferred": True}
        _save(state)
    _revoke_legacy(match)
    return login_id


def _revoke_legacy(slot_id):
    with sd._LOCK:
        saves = sd.load_state()
        slot = _slot(slot_id, saves["slots"])
        if slot is not None and not slot.get("legacyLoginRevoked"):
            slot["legacyLoginRevoked"] = True
            sd.save_state(saves)


def summary():
    """Per save (MAIN for the archive): transfer code and linked devices."""
    state = _load()
    out = {}
    for slot_id, code in state["codes"].items():
        out.setdefault(slot_id, {})["code"] = {"number": code["number"],
                                               "password": code["password"]}
    for entry in state["accounts"].values():
        info = out.setdefault(entry.get("slot"), {})
        info["devices"] = info.get("devices", 0) + 1
        info["legacy"] = bool(info.get("legacy") or entry.get("legacy"))
        last = entry.get("lastLogin") or entry.get("created") or ""
        info["lastLogin"] = max(info.get("lastLogin", ""), last)
        if entry.get("device"):
            info["device"] = entry["device"]
    return out
