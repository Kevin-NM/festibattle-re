"""Offline battle data for the practice ground (練習場).

The solo modes do not talk to a dedicated game server: the client starts an
in-process authoritative world over IPC, so the only thing missing is the
HTTP response that seeds that world.

We serve the REAL captured /api/training/start response
(data/capture/raw/0280_api_training_start.res.bin, charaId=4) verbatim.  It is the
actual TrainingStartResponse the original server sent, so:

  * matchData.stageSetting.stage == {id:7, name:"練習場"}
  * matchData.rule.matchRuleType == 0 (Training), teamCount 2 / teamPlayerCount 1
  * players == [our account "Noah" (playerId 1, team 0),
                "練習ロボ" NPC (playerId 3, team 1)]

Earlier we synthesised this from /api/match/dgs-info (a 12-player ranked match
on the Colosseum stage), which made the client load the wrong world and hang on
the loading splash.  Nothing here is invented: the payload is a byte-for-byte
copy of the archived response.

A chara other than 4 has no captured training payload; we retarget the
playerChara block's charaId so the client still boots (logged).
"""
import os

import msgpack

import account_identity

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.normpath(os.path.join(HERE, "..", "data", "capture", "raw"))

OUR_USER_ID = account_identity.USER_ID

_TRAINING = None


def _load(name):
    with open(os.path.join(RAW, name), "rb") as f:
        return msgpack.unpackb(f.read(), raw=False, strict_map_key=False)


def training_start(chara_id, chara_type=1):
    """Payload for GET /api/training/start (TrainingStartResponse)."""
    global _TRAINING
    if _TRAINING is None:
        _TRAINING = _load("0280_api_training_start.res.bin")
    import copy
    d = copy.deepcopy(_TRAINING)

    players = d.get("players") or []
    me = next((p for p in players if p.get("userId") == OUR_USER_ID), None)
    captured_chara = ((me or {}).get("playerChara") or {}).get("charaId")
    if me is None:
        print("  [training] captured roster has no entry for our account",
              flush=True)
    elif chara_id != captured_chara:
        # No real payload for this hero: keep the whole record, only swap the
        # chara identity so the client instantiates the requested model.
        print(f"  [training] no captured training payload for chara {chara_id}; "
              f"retargeting the recorded chara {captured_chara} record",
              flush=True)
        me["playerChara"]["charaId"] = chara_id
        if chara_type and "charaType" in me["playerChara"]:
            me["playerChara"]["charaType"] = chara_type
    return d
