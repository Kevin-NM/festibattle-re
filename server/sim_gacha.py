"""Offline statistical check of the gacha simulator (no game needed).

Usage: python -I server/sim_gacha.py [pulls_per_banner]
Verifies pool validity (no collab leakage, own-group-only collab pools,
uniform exclusivity, release cutoff) and Monte-Carlo rarity / per-item
rates against the official disclosure (3.2/10/30/56.8, pickup 0.4%).
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gacha_lib as gl

PULLS = int(sys.argv[1]) if len(sys.argv) > 1 else 200000


def banner(gid):
    for g in gl.gacha_top().get("gachaList") or []:
        if gl._to_int(g.get("id")) == gid:
            return g
    for g in gl._archive_entries():
        if gl._to_int(g.get("id")) == gid:
            return g
    return None


def theme_of(rw):
    t, i = rw["referenceType"], str(rw["referenceId"])
    if t == gl.RT_CHARA_SKIN:
        obj = gl._index(gl.skins()).get(i)
    elif t == gl.RT_CHARA_ACCESSORY:
        obj = gl._index(gl.accessories()).get(i)
    elif t == gl.RT_BADGE:
        obj = gl._index(gl.badges()).get(i)
    elif t == gl.RT_EXTRA_SKILL:
        obj = gl._index(gl.extra_skills()).get(i)
    else:
        obj = None
    return gl._item_theme(obj) if obj else None


def check(gid, expect_groups, watch=()):
    g = banner(gid)
    pools = gl.build_pools(g, {})
    print("=" * 72)
    print(gid, g.get("name"))
    sizes = {r: len(p) for r, p in pools.items()}
    print("pool sizes:", sizes)
    leaks = []
    for r, pool in pools.items():
        for rw in pool.values():
            th = theme_of(rw)
            if th is not None and th not in expect_groups:
                leaks.append((r, rw["referenceType"], rw["referenceId"], th))
    print("collab leakage:", leaks if leaks else "NONE")
    if expect_groups:
        wrong = [rw["referenceId"] for rw in pools[5].values()
                 if theme_of(rw) not in expect_groups]
        print("5star off-group:", wrong if wrong else "NONE")
    w5 = sum(rw.get("weight", 1) for rw in pools[5].values()) or 1
    for wid in watch:
        rw = pools[5].get((gl.RT_CHARA_SKIN, wid))
        if rw:
            print("watch %d: per-item %.3f%%" % (wid, rw.get("weight", 0)))
        else:
            print("watch %d: not in 5star pool" % wid)
    meta = gl._archive_meta().get(gid)
    kind = (meta or {}).get("kind") or gl.GACHA_KIND.get(gid, "chara")
    weights = gl.rarity_weights(pools, kind)
    print("rarity weights:", [(r, round(w, 2)) for r, w in weights])
    c = Counter()
    items = Counter()
    for _ in range(PULLS):
        r = gl._roll_rarity(2, weights)
        rw = gl._pick(pools, r)
        c[r] += 1
        items[(rw["referenceType"], rw["referenceId"])] += 1
    print("rarity %%:", {r: round(100 * c[r] / PULLS, 2)
                        for r in (5, 4, 3, 2)})
    for wid in watch:
        n = items[(gl.RT_CHARA_SKIN, wid)]
        print("watch %d rolled: %.3f%% (%d hits)" % (
            wid, 100 * n / PULLS, n))
    themed = sum(n for k, n in items.items()
                 if theme_of({"referenceType": k[0], "referenceId": k[1]})
                 not in (None,) and
                 theme_of({"referenceType": k[0], "referenceId": k[1]})
                 not in expect_groups)
    print("off-theme rolls:", themed)


check(99001, set(), watch=(2204, 204, 104))     # all-star: original only
check(14011, set(), watch=(404,))             # original event revival
check(12036, set(), watch=(204,))             # hero selection (allstar)
check(99012, {"monst"}, watch=(2204, 2104))   # monst selection
check(12015, {"toaru"}, watch=(4202,))        # toaru collab
check(40001, set(), watch=(403,))             # uniform gacha