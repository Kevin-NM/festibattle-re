"""Extract a character library from captured match/info responses.

Each real PvP match player carries a full {playerChara, battleParam} block.
We harvest one block per unique charaId into chara_lib.json, which the lab
patch then transplants into the training COM / player slot.

Run: python -I research/scripts/build_chara_lib.py
"""
import glob
import json
import os
import msgpack

RAW = os.path.join(os.path.dirname(__file__), "..", "..", "data", "capture", "raw")
OUT = os.path.join(os.path.dirname(__file__), "chara_lib.json")

# fields that define "who + how strong" a fighter is (identical schema in
# training players[] and match/info players[], verified by diff)
TRANSPLANT = ["playerChara", "battleParam", "name", "userIconPath", "chatTexts"]


def load(p):
    with open(p, "rb") as f:
        return msgpack.unpackb(f.read(), raw=False, strict_map_key=False)


def richness(block):
    # prefer the sample whose battleParam is most fully populated
    bp = block.get("battleParam") or {}
    return len(json.dumps(bp, default=str))


def main():
    lib = {}
    scanned = 0
    for p in sorted(glob.glob(os.path.join(RAW, "*match_info*.res.bin"))):
        try:
            d = load(p)
        except Exception:
            continue
        players = d.get("players")
        if not isinstance(players, list):
            continue
        scanned += 1
        for pl in players:
            pc = pl.get("playerChara") or {}
            cid = pc.get("charaId")
            if cid is None or "battleParam" not in pl:
                continue
            block = {k: pl[k] for k in TRANSPLANT if k in pl}
            cand = (richness(block), block, os.path.basename(p))
            if cid not in lib or cand[0] > lib[cid][0]:
                lib[cid] = cand
    out = {str(cid): v[1] for cid, v in sorted(lib.items())}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    print(f"scanned {scanned} match/info files")
    print(f"library: {len(out)} characters -> {OUT}")
    for cid, v in sorted(lib.items()):
        nm = v[1].get("name")
        lvl = v[1].get("playerChara", {}).get("level")
        print(f"  charaId {cid:>3}  lvl {lvl}  name {nm!r}  (from {v[2]})")


if __name__ == "__main__":
    main()
