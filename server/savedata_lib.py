"""Galgame-style save-slot storage shared by the DGS mock and the save editor.

The private revival keeps the archived account identity (userId, token, master
data references) intact, but lets the player branch the account into multiple
local "savedata" slots.  Each slot is a set of response overrides that the mock
server applies on top of the captured API responses, so the client sees a
different profile (name, jewels, level, ...) without any client-side patch.

State lives in server/slots.json:

    {
      "active": "noah",
      "slots": [
        {"id": "noah", "label": "Noah（原本）", "created": "...",
         "overrides": {"name": "Noah", "freeJewel": 516, ...}},
        ...
      ]
    }
"""
from contextvars import ContextVar
from copy import deepcopy
import os
import time
from uuid import uuid4

import account_presets
import state_store

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "slots.json")

# Shared with gacha_lib and the other process (see state_store).
_LOCK = state_store.LOCK
REQUEST_SLOT = ContextVar("request_slot", default=None)
PROFILE_IMAGE_PREFIX = "ugc/local-profile/"

DEFAULT_SLOT = {
    "id": "noah",
    "label": "Noah（原本）",
    "created": "2026-11-08T00:00:00",
    "overrides": {
        "name": "Noah",
        "freeJewel": 516,
        "paidJewel": 0,
        "level": 8,
    },
}


def _empty_state():
    return {"active": DEFAULT_SLOT["id"], "slots": [dict(DEFAULT_SLOT)]}


def _valid_state(st):
    return isinstance(st, dict) and isinstance(st.get("slots"), list) and bool(st["slots"])


def load_state():
    with _LOCK:
        if not os.path.isfile(STATE_PATH):
            st = _empty_state()
            _write(st)
            return st
        # A damaged file is kept and restored from its backup, never reset.
        return state_store.read_json(STATE_PATH, _empty_state, _valid_state)


def _write(st):
    state_store.write_json(STATE_PATH, st, indent=2)


def save_state(st):
    with _LOCK:
        _write(st)


def get_active_slot(st=None):
    if st is None:
        st = load_state()
    active = next((slot for slot in st["slots"] if slot.get("id") == st.get("active")),
                  st["slots"][0])
    selected = REQUEST_SLOT.get()
    if selected is None:
        return active
    if selected["id"] != active["id"]:
        for slot in st["slots"]:
            if all(slot.get(key) == selected.get(key) for key in ("id", "created", "socialId")):
                return slot
    raise LookupError("The LAN device's save is unavailable")


def episodes_unlocked(slot):
    value = slot.get("unlockEpisodes")
    if isinstance(value, bool):
        return value
    return slot.get("preset") in account_presets.FILL


def set_episode_unlock(slot_id, enabled):
    with _LOCK:
        state = load_state()
        for slot in state["slots"]:
            if slot.get("id") == slot_id:
                slot["unlockEpisodes"] = enabled
                save_state(state)
                return True
        return False


def set_rank_points(slot_id, pdata, *, chara_id=None, current=None, best=None, legend=False):
    import rank_lib

    with _LOCK:
        state = load_state()
        slot = next((s for s in state["slots"] if s.get("id") == slot_id), None)
        if slot is None:
            raise LookupError(slot_id)
        heroes, overall, _ = rank_lib.snapshot(slot, pdata)
        if chara_id is None:
            point = rank_lib.full_legend_points(len(heroes))
            edits = {str(cid): {"current": point, "best": point, "legend": True} for cid in heroes}
        else:
            previous_best = heroes[chara_id][1]["point"]
            if overall["point"] - previous_best + best > rank_lib.MAX_POINT:
                raise ValueError("總合 RP 超出遊戲可儲存的範圍")
            edits = {str(chara_id): {"current": current, "best": best, "legend": legend}}
        slot.setdefault("rankPoints", {}).update(edits)
        if get_active_slot(state)["id"] == slot_id:
            state["dirty"] = True
        save_state(state)
        return slot, bool(state.get("dirty"))


def select_slot(slot_id):
    with _LOCK:
        st = load_state()
        if not any(s.get("id") == slot_id for s in st["slots"]):
            return None
        st["active"] = slot_id
        save_state(st)
        return slot_id


def create_slot(label=None, clone_from=None, *, preset=None, player_name=None):
    with _LOCK:
        return _create_slot(label, clone_from, preset, player_name)


def _create_slot(label, clone_from, preset, player_name):
    st = load_state()
    base = next((s for s in st["slots"] if s.get("id") == clone_from), None)
    if base is None:
        base = st["slots"][0]
    n = len(st["slots"]) + 1
    while True:
        sid = "slot%d" % n
        if not any(s.get("id") == sid for s in st["slots"]):
            break
        n += 1
    slot = {
        "id": sid,
        "socialId": str(uuid4()),
        "label": label or ("セーブ %d" % n),
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "overrides": dict(base.get("overrides", {})),
    }
    if preset:
        slot["id"] = f"preset-{uuid4().hex}"
        slot["preset"] = preset
        slot["overrides"] = {"name": player_name}
    st["slots"].append(slot)
    save_state(st)
    return slot


def delete_slot(slot_id):
    with _LOCK:
        st = load_state()
        if slot_id == DEFAULT_SLOT["id"]:
            return False
        before = len(st["slots"])
        st["slots"] = [s for s in st["slots"] if s.get("id") != slot_id]
        if len(st["slots"]) == before:
            return False
        if st.get("active") == slot_id:
            st["active"] = st["slots"][0]["id"]
        save_state(st)
        return True


def update_slot(slot_id, label=None, overrides=None):
    with _LOCK:
        st = load_state()
        for s in st["slots"]:
            if s.get("id") != slot_id:
                continue
            if label is not None:
                s["label"] = label
            if overrides:
                ov = s.setdefault("overrides", {})
                for k, v in overrides.items():
                    if v is None or v == "":
                        ov.pop(k, None)
                    else:
                        ov[k] = v
            save_state(st)
            return s
        return None


def update_profile(slot_id, changes, *, name=None):
    with _LOCK:
        st = load_state()
        slot = next((row for row in st["slots"] if row["id"] == slot_id), None)
        if slot is None:
            raise ValueError("save slot no longer exists")
        if changes:
            slot.setdefault("profile", {}).update(changes)
        if name is not None:
            slot.setdefault("overrides", {})["name"] = name
        save_state(st)
        return slot


def set_jewels(slot_id, free=None, paid=None):
    """Set a slot's jewel balances outright (used by the local gacha server)."""
    with _LOCK:
        st = load_state()
        for s in st["slots"]:
            if s.get("id") != slot_id:
                continue
            ov = s.setdefault("overrides", {})
            if free is not None:
                ov["freeJewel"] = int(free)
            if paid is not None:
                ov["paidJewel"] = int(paid)
            save_state(st)
            return s
        return None


JEWEL_KEYS = ("freeJewel", "paidJewel")


def jewel_overrides(slot_id):
    """A slot's stored jewel overrides, to undo a later set_jewels call."""
    with _LOCK:
        for s in load_state()["slots"]:
            if s.get("id") == slot_id:
                ov = s.get("overrides") or {}
                return {k: ov[k] for k in JEWEL_KEYS if k in ov}
        return {}


def restore_jewels(slot_id, saved):
    """Put back the overrides returned by jewel_overrides (absent keys removed)."""
    with _LOCK:
        st = load_state()
        for s in st["slots"]:
            if s.get("id") != slot_id:
                continue
            ov = s.setdefault("overrides", {})
            for k in JEWEL_KEYS:
                if k in saved:
                    ov[k] = saved[k]
                else:
                    ov.pop(k, None)
            save_state(st)
            return


def add_jewels(slot_id, free=0, paid=0, purchase=None, balance=None):
    """Add jewels to a slot in one locked read-modify-write.

    `balance(slot)` supplies the visible (free, paid) balance for a slot whose
    overrides do not store one yet; it must raise instead of guessing, so a
    failed lookup can never reset the balance to just the added amount.
    """
    free, paid = int(free), int(paid)
    with _LOCK:
        st = load_state()
        for s in st["slots"]:
            if s.get("id") != slot_id:
                continue
            ov = s.setdefault("overrides", {})
            if ("freeJewel" not in ov or "paidJewel" not in ov) and balance is not None:
                shown_free, shown_paid = balance(s)
                ov.setdefault("freeJewel", shown_free)
                ov.setdefault("paidJewel", shown_paid)
            ov["freeJewel"] = int(ov.get("freeJewel", 0)) + free
            ov["paidJewel"] = int(ov.get("paidJewel", 0)) + paid
            if purchase:
                s.setdefault("purchases", []).append(purchase)
            save_state(st)
            return s
        return None


# ---------------------------------------------------------------------------
# Response patching (MessagePack, schema from capture/raw/0004_api_user_top)
# ---------------------------------------------------------------------------
def _deep_merge(dst, src):
    """Recursive dict merge; lists and scalars replace the destination value."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v


def profile_image_path(path):
    """Provide the cache version expected by the client's texture loader."""
    if isinstance(path, str) and path.startswith(PROFILE_IMAGE_PREFIX) and "?" not in path:
        return path + "?v=1"
    return path


def apply_user_top(data, slot):
    """Patch userPersistentData from a slot's overrides.  Returns data."""
    if not slot:
        return data
    ov = slot.get("overrides", {})
    p = data.get("userPersistentData") if isinstance(data, dict) else None
    if not isinstance(p, dict):
        return data
    # Advanced: arbitrary JSON merged into userPersistentData first.
    extra = ov.get("extra")
    if isinstance(extra, dict):
        _deep_merge(p, deepcopy(extra))
    user = p.get("user")
    profile = slot.get("profile", {})
    if isinstance(user, dict):
        for key in ("emblemId", "subEmblemIds", "iconPath", "imagePath"):
            if key in profile:
                if profile[key] is None:
                    user.pop(key, None)
                else:
                    value = profile[key]
                    user[key] = (profile_image_path(value) if key in ("iconPath", "imagePath")
                                 else deepcopy(value))
        if "name" in ov:
            user["name"] = str(ov["name"])
        if ov.get("playerCharaId"):
            user["playerCharaId"] = str(ov["playerCharaId"])
        if isinstance(user.get("level"), dict):
            for k in ("level", "exp"):
                if k in ov:
                    try:
                        user["level"][k] = int(ov[k])
                    except (TypeError, ValueError):
                        pass
    for key in ("captain", "chatTexts"):
        if key in profile:
            p[key] = deepcopy(profile[key])
    jewel = p.get("jewel")
    if isinstance(jewel, dict):
        if "freeJewel" in ov:
            try:
                jewel["free"] = int(ov["freeJewel"])
            except (TypeError, ValueError):
                pass
        if "paidJewel" in ov:
            try:
                jewel["paid"] = int(ov["paidJewel"])
            except (TypeError, ValueError):
                pass
    return data


def patch_user_top_bytes(raw, slot, msgpack):
    """Decode, apply slot overrides, re-encode.  Returns raw on any failure."""
    try:
        data = msgpack.unpackb(raw, raw=False, strict_map_key=False)
        data = apply_user_top(data, slot)
        return msgpack.packb(data, use_bin_type=True)
    except Exception:
        return raw
