"""Generate FLOWS.md: real captured session timeline, collapsing polling noise.

Usage: python -I gen_flows.py <capture_raw_dir> <out_md>
"""
import json
import glob
import os
import sys

NOISE = {"user/notifications", "home/notifications", "home/resume", "chara-mission/top"}


def main():
    raw, out = sys.argv[1], sys.argv[2]
    rows = []
    for f in sorted(glob.glob(os.path.join(raw, "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        rq = os.path.getsize(f[:-5] + ".req.bin")
        rs = os.path.getsize(f[:-5] + ".res.bin")
        n = int(os.path.basename(f)[:4])
        p = d["path"].split("?")[0].replace("/api/", "")
        rows.append((n, d["method"], p, rq, rs))
    L = ["# 真實 session 時序（擷取原序）", "",
         "輪詢噪音（user/notifications、home/notifications、home/resume、chara-mission/top）已摺疊成 `· 輪詢 ×N`。",
         "格式：序號 `METHOD controller/action` (req/res bytes)。", ""]
    i = 0
    while i < len(rows):
        p = rows[i][2]
        if p in NOISE:
            j = i
            while j < len(rows) and rows[j][2] in NOISE:
                j += 1
            L.append(f"- `· 輪詢 ×{j - i}`")
            i = j
            continue
        n, m, p, rq, rs = rows[i]
        L.append(f"- {n:04d} `{m} {p}` ({rq}b/{rs}b)")
        i += 1
    open(out, "w", encoding="utf-8").write("\n".join(L))
    print("wrote", out, len(L), "lines")


if __name__ == "__main__":
    main()
