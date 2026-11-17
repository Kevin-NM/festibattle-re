"""Generate an API spec (ENDPOINTS.md) from captured msgpack flows.

Infers a compact type-skeleton from the richest real sample of each endpoint.
Usage: python -I gen_spec.py <capture_raw_dir> <out_md>
"""
import json
import glob
import os
import sys

MAXDEPTH = 7
STR_CLIP = 48


def tv(x):
    """Type+example for a scalar leaf."""
    if x is None:
        return "null"
    if isinstance(x, bool):
        return f"bool({str(x).lower()})"
    if isinstance(x, int):
        return f"int({x})"
    if isinstance(x, float):
        return f"float({x})"
    if isinstance(x, (bytes, bytearray)):
        return f"bin(len={len(x)})"
    if isinstance(x, str):
        if len(x) > STR_CLIP:
            return f"str(len={len(x)})"
        return f'str("{x}")'
    return type(x).__name__


def schema(obj, depth=0):
    if depth >= MAXDEPTH:
        return "..."
    if isinstance(obj, dict):
        return {str(k): schema(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        if not obj:
            return []
        # homogeneous assumption: schema of first elem + count note
        el = schema(obj[0], depth + 1)
        if len(obj) > 1:
            return [el, f"...x{len(obj)}"]
        return [el]
    return tv(obj)


def richest(samples):
    """Pick sample with the largest serialized size (most fields)."""
    best = None
    best_sz = -1
    for s in samples:
        sz = len(json.dumps(s, ensure_ascii=False, default=str)) if s is not None else 0
        if sz > best_sz:
            best_sz, best = sz, s
    return best


def main():
    raw = sys.argv[1]
    out = sys.argv[2]
    flows = {}
    meta = {}
    for f in sorted(glob.glob(os.path.join(raw, "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        p = d["path"].split("?")[0]
        e = flows.setdefault(p, {"req": [], "res": [], "method": d["method"], "n": 0,
                                  "auth": False, "ott": False, "nott": False})
        e["n"] += 1
        e["req"].append(d.get("req"))
        e["res"].append(d.get("res"))
        if any(k.lower() == "authorization" for k in d.get("req_headers", {})):
            e["auth"] = True
        rtxt = json.dumps(d.get("req"), ensure_ascii=False, default=str)
        stxt = json.dumps(d.get("res"), ensure_ascii=False, default=str)
        if "oneTimeToken" in rtxt:
            e["ott"] = True
        if "nextOneTimeToken" in stxt:
            e["nott"] = True

    ctrl = {}
    for p in flows:
        c = p.replace("/api/", "").split("/")[0]
        ctrl.setdefault(c, []).append(p)

    L = []
    L.append("# フェスバ API 端點結構參考（自真實流量推導）")
    L.append("")
    L.append(f"{len(flows)} 端點。每個取**最豐富的真實樣本**推導型別骨架（例值縮短、長字串/JWT 以 `str(len=N)` 表示、陣列以首元素+數量表示）。")
    L.append("標記：🔐=需 Bearer、🎫=req 帶 oneTimeToken、↩=res 回 nextOneTimeToken。")
    L.append("")
    L.append("> 注意：骨架來自單一帳號單次樣本，選填欄位可能未出現；型別以 Cpp2IL `dump/cs/` 的 Request/Response 類別為準校對。")
    L.append("")
    for c in sorted(ctrl):
        L.append(f"## {c}")
        L.append("")
        for p in sorted(ctrl[c]):
            e = flows[p]
            sp = p.replace("/api/", "")
            flags = []
            if e["auth"]:
                flags.append("🔐")
            if e["ott"]:
                flags.append("🎫")
            if e["nott"]:
                flags.append("↩")
            L.append(f"### `{e['method']} {sp}` {''.join(flags)}  _(x{e['n']})_")
            rq = richest(e["req"])
            rs = richest(e["res"])
            L.append("")
            L.append("**REQ**")
            L.append("```json")
            L.append(json.dumps(schema(rq), ensure_ascii=False, indent=1, default=str) if rq not in (None, {}, []) else "(empty / {})")
            L.append("```")
            L.append("**RES**")
            L.append("```json")
            L.append(json.dumps(schema(rs), ensure_ascii=False, indent=1, default=str) if rs not in (None, {}, []) else "(empty / [])")
            L.append("```")
            L.append("")
    open(out, "w", encoding="utf-8").write("\n".join(L))
    print("wrote", out, len(L), "lines,", len(flows), "endpoints")


if __name__ == "__main__":
    main()
