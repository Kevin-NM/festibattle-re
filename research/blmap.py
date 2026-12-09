#!/usr/bin/env python3
"""Map bl targets in a disassembly listing to il2cpp method names."""
import bisect
import re
import sys

import os

INDEX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "capture", "api_index2.txt")

names = {}
with open(INDEX, encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.split(None, 1)
        if len(p) < 2:
            continue
        try:
            a = int(p[0], 16)
        except ValueError:
            continue
        names.setdefault(a, p[1].strip())
keys = sorted(names)


def lookup(va, span=0x1000):
    i = bisect.bisect_right(keys, va)
    for j in range(max(0, i - 4), min(len(keys), i + 1)):
        diff = va - keys[j]
        if 0 <= diff < span:
            return names[keys[j]] + ("" if diff == 0 else " +0x%x" % diff)
    return None


pat = re.compile(r"^\s*([0-9a-f]+):\s*bl\s+#0x([0-9a-f]+)")
prev = None
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    m = pat.match(line)
    if not m:
        continue
    src = int(m.group(1), 16)
    tgt = int(m.group(2), 16)
    name = lookup(tgt)
    if name == prev:
        continue
    prev = name
    print("%08x -> %08x  %s" % (src, tgt, name or "<unknown>"))
