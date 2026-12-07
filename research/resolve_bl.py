import re, sys, bisect

d = {}
for line in open('data/capture/api_index2.txt', encoding='utf-8', errors='replace'):
    p = line.split(None, 2)
    if len(p) < 2:
        continue
    try:
        a = int(p[0], 16)
    except ValueError:
        continue
    d.setdefault(a, ' '.join(p[1:]).strip())
keys = sorted(d)


def lookup(va):
    rva = va - 0x4000
    i = bisect.bisect_right(keys, rva)
    for j in range(max(0, i - 3), min(len(keys), i + 1)):
        diff = rva - keys[j]
        if 0 <= diff < 0x1000:
            if diff == 0:
                return d[keys[j]]
            return '%s +0x%x' % (d[keys[j]], diff)
    return None


pat = re.compile(r'^\s*([0-9a-f]+):.*\bbl\s+0x([0-9a-f]+)')
last = None
for line in open(sys.argv[1], encoding='utf-8', errors='replace'):
    m = pat.match(line)
    if m:
        src = int(m.group(1), 16)
        tgt = int(m.group(2), 16)
        name = lookup(tgt)
        if name != last:
            print('%x -> %x  %s' % (src, tgt, name if name else ''))
            last = name
