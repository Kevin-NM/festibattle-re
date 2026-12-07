import os, re

ROOT = 'data/dump/cs'
out = []
addr_re = re.compile(r'\[Address\(RVA = "0x([0-9A-Fa-f]+)"')
cls_re = re.compile(r'\b(?:class|struct|interface|enum)\s+([A-Za-z_<>0-9`.]+)')
name_re = re.compile(r'([A-Za-z_<>0-9`.\[\],]+)\s*\(')

for dp, _, fs in os.walk(ROOT):
    for fn in fs:
        if not fn.endswith('.cs'):
            continue
        path = os.path.join(dp, fn)
        rel = os.path.relpath(path, ROOT).replace(os.sep, '/')
        cur = '?'
        lines = open(path, encoding='utf-8', errors='replace').read().splitlines()
        for i, line in enumerate(lines):
            if re.search(r'\b(class|struct|interface|enum)\b', line) and not line.strip().startswith('//'):
                m = cls_re.search(line)
                if m:
                    cur = m.group(1)
            a = addr_re.search(line)
            if a:
                mend = '?'
                for j in range(i + 1, min(i + 5, len(lines))):
                    s = lines[j].strip()
                    if s.startswith('[') or not s or s.startswith('//'):
                        continue
                    mm = name_re.search(s)
                    if mm:
                        mend = mm.group(1).split()[-1]
                        break
                out.append((int(a.group(1), 16), cur + '.' + mend, rel))

out.sort()
with open('data/capture/api_index2.txt', 'w', encoding='utf-8') as f:
    for a, n, rel in out:
        f.write('%08x %s (%s)\n' % (a, n, rel))
print('entries', len(out))
