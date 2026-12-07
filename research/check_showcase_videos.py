"""Report archived banners whose showcase recommends lack a video asset."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

import gacha_archive as ga
import gacha_lib as gl

have = gl._video_ids()

missing = 0
total = 0
by_banner = {}
for meta in ga.load():
    feat = gl._archive_featured(meta)
    for t, i in feat:
        total += 1
        if i not in have.get(t, ()):
            missing += 1
            by_banner.setdefault(meta["id"], []).append((t, i))

print("featured entries: %d, without video: %d" % (total, missing))
for gid in sorted(by_banner):
    meta = next(m for m in ga.load() if m["id"] == gid)
    print("  %d %s %s -> %s" % (gid, meta["name"], meta.get("kind"),
                                by_banner[gid]))

print("\nmiku filter banners:")
import gacha_filter as gf
miku = gf.filter_entries(
    [{"id": m["id"], "name": m["name"]} for m in ga.load()])
ids = [g["id"] for g in miku]
print("  ids:", ids)
for gid in ids:
    meta = next(m for m in ga.load() if m["id"] == gid)
    print("  %d %s -> %s" % (gid, meta["name"], gl._archive_featured(meta)))
