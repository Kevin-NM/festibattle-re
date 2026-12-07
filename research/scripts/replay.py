"""mitmproxy addon: REPLAY captured responses as a fake private server.

Runs in reverse mode but DOES NOT forward upstream: for each /api/<ep> it sets
flow.response from the captured decoded-msgpack body (data/capture/raw/*.res.bin),
short-circuiting the (dead) real server. Proves the client can reach home off
our captured data alone.

Run: mitmdump --mode reverse:https://api.gvg.colopl.jp --listen-host 0.0.0.0 \
        --listen-port 443 --set keep_host_header=true -s research/scripts/replay.py

Note: cap.py saved flow.response.content (ALREADY gzip-decoded) to .res.bin,
so we serve identity msgpack (no content-encoding header) and let mitmproxy
re-compress per the client's Accept-Encoding.
"""
import glob
import json
import os
import time

import msgpack
from mitmproxy import http

RAW = os.path.join(os.path.dirname(__file__), "..", "..", "data", "capture", "raw")
HERE = os.path.dirname(__file__)

INDEX = {}   # path -> {"bin":path, "hdrs":{}, "status":int, "sz":int, "n":seq}
MISS = {}    # path -> count
HITLOG = os.path.join(os.path.dirname(__file__), "..", "..", "data", "capture", "replay.log")


def _log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line)
    try:
        with open(HITLOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Lab: offline custom-match patching (A-half of the COM-slot idea).
# training/start carries players[0]=you (playerType 1) and players[1]=COM
# (playerType 2, userId "npc-3"). playerChara+battleParam share one schema with
# match/info players, so we transplant a real character's block into either
# slot to field arbitrary fighters offline.
# ---------------------------------------------------------------------------
LAB_CFG = {}
CHARA_LIB = {}
# gameplay-critical blocks only; name/icon kept as the slot's own to avoid
# broken UGC icon fetches and to keep the COM visibly a COM.
TRANSPLANT = ("playerChara", "battleParam")


def load_lab():
    global LAB_CFG, CHARA_LIB
    try:
        with open(os.path.join(HERE, "lab_config.json"), encoding="utf-8") as f:
            LAB_CFG = json.load(f)
    except Exception as e:
        LAB_CFG = {}
        _log(f"lab_config load failed: {e}")
    try:
        with open(os.path.join(HERE, "chara_lib.json"), encoding="utf-8") as f:
            CHARA_LIB = json.load(f)
    except Exception as e:
        CHARA_LIB = {}
        _log(f"chara_lib load failed: {e}")
    _log(f"=== lab loaded: {len(CHARA_LIB)} chars, cfg={LAB_CFG.get('training_start')} ===")


def _transplant(slot, cid):
    lib = CHARA_LIB.get(str(cid))
    if not lib:
        return False
    for k in TRANSPLANT:
        if k in lib:
            slot[k] = json.loads(json.dumps(lib[k]))  # deep copy
    # keep the chara's owner id consistent with the slot (e.g. npc-3)
    if "playerChara" in slot and "userId" in slot:
        slot["playerChara"]["userId"] = slot["userId"]
    return True


def patch_dgs_info(body):
    """Route C: rewrite gameServer.host/port so the client's battle UDP aims at
    OUR endpoint (local host) instead of the dead Agones GCloud pod. Leaves
    matchFixedData (seed, monsters, rule, …) untouched so the deterministic
    battle setup still matches. msgpack nil (first unallocated poll) passes through.
    """
    cfg = LAB_CFG.get("dgs_info") or {}
    if not cfg.get("enabled"):
        return body
    host, port = cfg.get("host"), cfg.get("port")
    if not host or not port:
        return body
    try:
        d = msgpack.unpackb(body, raw=False, strict_map_key=False)
    except Exception as e:
        _log(f"DGS decode failed, serving original: {e}")
        return body
    if not isinstance(d, dict):
        return body  # nil ack (unallocated poll) — nothing to rewrite
    gs = d.get("gameServer")
    if not isinstance(gs, dict):
        return body
    old = (gs.get("host"), gs.get("port"))
    gs["host"] = host
    gs["port"] = int(port)
    out = msgpack.packb(d, use_bin_type=True)
    _log(f"PATCH dgs-info gameServer {old} -> ({host},{port})  {len(body)}->{len(out)}b")
    return out


def patch_training_start(body):
    cfg = LAB_CFG.get("training_start") or {}
    com = cfg.get("com_charaId")
    plr = cfg.get("player_charaId")
    if com is None and plr is None:
        return body
    try:
        d = msgpack.unpackb(body, raw=False, strict_map_key=False)
    except Exception as e:
        _log(f"PATCH decode failed, serving original: {e}")
        return body
    players = d.get("players") or []
    changed = []
    for pl in players:
        if pl.get("playerType") == 2 and com is not None:
            if _transplant(pl, com):
                changed.append(("COM", com))
        elif pl.get("playerType") == 1 and plr is not None:
            if _transplant(pl, plr):
                changed.append(("YOU", plr))
    out = msgpack.packb(d, use_bin_type=True)
    _log(f"PATCH training/start {changed}  {len(body)}->{len(out)}b")
    return out


def build_index():
    INDEX.clear()
    for jf in sorted(glob.glob(os.path.join(RAW, "*.json"))):
        try:
            d = json.load(open(jf, encoding="utf-8"))
        except Exception:
            continue
        path = d["path"].split("?")[0]
        rb = jf[:-5] + ".res.bin"
        if not os.path.exists(rb):
            continue
        sz = os.path.getsize(rb)
        cur = INDEX.get(path)
        # prefer the richest (largest) successful sample
        if cur is None or (sz > cur["sz"]):
            INDEX[path] = {"bin": rb, "hdrs": d.get("res_headers", {}),
                           "status": d.get("status", 200), "sz": sz}
    _log(f"=== replay index loaded: {len(INDEX)} endpoints ===")


build_index()
load_lab()


def request(flow: http.HTTPFlow):
    path = flow.request.path.split("?")[0]
    ent = INDEX.get(path)
    if ent is None:
        MISS[path] = MISS.get(path, 0) + 1
        _log(f"MISS {flow.request.method} {path}  (x{MISS[path]})")
        # return empty-ish 200 so the client doesn't hard-fail on an unknown call
        flow.response = http.Response.make(
            200, b"\xc0", {"content-type": "application/msgpack"})  # msgpack nil
        return
    body = open(ent["bin"], "rb").read()
    if path == "/api/training/start":
        body = patch_training_start(body)
    elif path == "/api/match/dgs-info":
        body = patch_dgs_info(body)
    hdrs = {"content-type": "application/msgpack"}
    # preserve the Bearer token handed back by user/login (client reads it from header)
    for k, v in ent["hdrs"].items():
        if k.lower() == "authorization":
            hdrs["authorization"] = v
    flow.response = http.Response.make(ent["status"], body, hdrs)
    _log(f"HIT  {path}  ({ent['sz']}b)")
