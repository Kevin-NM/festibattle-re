# Build a hardlink mirror of assets/a in the game's EmbeddedVersionToName cache layout.
# Local:  assets/a/<rel>/<name>_<32hex>.ab
# Cache:  <rel>/<name>.ab.<32hex>
# Usage:  python -I client/build_seed_tree.py [src] [dst]
import os, re, sys, shutil

SRC = sys.argv[1] if len(sys.argv) > 1 else "data/assets/a"
DST = sys.argv[2] if len(sys.argv) > 2 else "data/cache_seed"

pat = re.compile(r"^(.*)_([0-9a-f]{32})\.ab$")
made = skipped = weird = 0
for root, _dirs, files in os.walk(SRC):
    rel_root = os.path.relpath(root, SRC)
    out_root = DST if rel_root == "." else os.path.join(DST, rel_root)
    for fn in files:
        m = pat.match(fn)
        if not m:
            if not fn.endswith(".abbm"):
                weird += 1
            continue
        dst = os.path.join(out_root, m.group(1) + ".ab." + m.group(2))
        os.makedirs(out_root, exist_ok=True)
        if os.path.exists(dst):
            skipped += 1
            continue
        src = os.path.join(root, fn)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        made += 1
print(f"linked={made} skipped={skipped} nonmatching={weird} dst={DST}")
