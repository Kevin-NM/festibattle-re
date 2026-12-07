"""msgpack helper for Festibattle private-server work.

decode: .res.bin (already gzip-decoded msgpack) -> pretty JSON on stdout
        research/scripts/mp.py decode <path.res.bin> [--out file.json]
tree:   structural outline (keys + value types/sizes), depth-limited
        research/scripts/mp.py tree <path.res.bin> [--depth N]
encode: JSON file -> msgpack .bin
        research/scripts/mp.py encode <in.json> <out.bin>

Run with: python -I research/scripts/mp.py ...
"""
import sys
import json
import msgpack


def _load(path):
    with open(path, "rb") as f:
        raw = f.read()
    return msgpack.unpackb(raw, raw=False, strict_map_key=False)


def _default(o):
    try:
        return list(o)
    except Exception:
        return str(o)


def cmd_decode(args):
    path = args[0]
    obj = _load(path)
    out = None
    if "--out" in args:
        out = args[args.index("--out") + 1]
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=_default)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"[decode] {path} -> {out} ({len(text)} chars)")
    else:
        print(text)


def _outline(o, depth, maxd, prefix=""):
    pad = "  " * depth
    if depth > maxd:
        print(f"{pad}...")
        return
    if isinstance(o, dict):
        for k, v in o.items():
            _line(pad, k, v)
            if isinstance(v, (dict, list)):
                _outline(v, depth + 1, maxd)
    elif isinstance(o, list):
        n = len(o)
        print(f"{pad}[list len={n}]")
        if n:
            _outline(o[0], depth + 1, maxd)


def _line(pad, k, v):
    if isinstance(v, dict):
        print(f"{pad}{k}: {{{len(v)} keys}}")
    elif isinstance(v, list):
        t = type(v[0]).__name__ if v else "?"
        print(f"{pad}{k}: [list len={len(v)} of {t}]")
    else:
        s = repr(v)
        if len(s) > 60:
            s = s[:60] + "..."
        print(f"{pad}{k}: {type(v).__name__} = {s}")


def cmd_tree(args):
    path = args[0]
    maxd = 3
    if "--depth" in args:
        maxd = int(args[args.index("--depth") + 1])
    obj = _load(path)
    _outline(obj, 0, maxd)


def cmd_encode(args):
    with open(args[0], "r", encoding="utf-8") as f:
        obj = json.load(f)
    packed = msgpack.packb(obj, use_bin_type=True)
    with open(args[1], "wb") as f:
        f.write(packed)
    print(f"[encode] {args[0]} -> {args[1]} ({len(packed)} bytes)")


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]
    rest = argv[2:]
    {"decode": cmd_decode, "tree": cmd_tree, "encode": cmd_encode}[cmd](rest)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
