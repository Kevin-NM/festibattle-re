"""mitmproxy addon: log Festibattle API flows, decoding MessagePack bodies to JSON.

Run via: mitmdump --mode reverse:https://api.gvg.colopl.jp --listen-host 0.0.0.0 --listen-port 443 -s cap.py -w flows.mitm
Writes one line per request to data/capture/capture.log and raw bodies under data/capture/raw/.
"""
import json
import os
import time

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "data", "capture")
RAW = os.path.join(OUT, "raw")
os.makedirs(RAW, exist_ok=True)
LOG = os.path.join(OUT, "capture.log")

try:
    import msgpack
except Exception:
    msgpack = None


def _decode(body: bytes):
    if not body:
        return None
    if msgpack is not None:
        try:
            return msgpack.unpackb(body, raw=False, strict_map_key=False)
        except Exception:
            pass
    return {"_undecoded_hex_prefix": body[:32].hex(), "_len": len(body)}


def _safe(obj):
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)[:4000]
    except Exception:
        return str(obj)[:2000]


def _hdrs(msg):
    # keep auth/signature-relevant headers
    keep = {}
    for k, v in msg.headers.items():
        lk = k.lower()
        if lk in ("content-type", "content-encoding", "user-agent") or lk.startswith("x-") or \
           lk in ("authorization", "signature", "token", "cookie", "set-cookie", "accept"):
            keep[k] = v
    return keep


_n = 0


def response(flow):
    global _n
    _n += 1
    path = flow.request.path
    # .content auto-decodes Content-Encoding (gzip); raw_content is the wire bytes
    req_body = flow.request.content or b""
    res_body = flow.response.content or b""
    req = _decode(req_body) if "msgpack" in flow.request.headers.get("content-type", "") else (flow.request.get_text(strict=False) or None)
    res = _decode(res_body) if "msgpack" in flow.response.headers.get("content-type", "") else (flow.response.get_text(strict=False) or None)
    tag = f"{_n:04d}_" + path.strip("/").replace("/", "_").split("?")[0]
    rec = {
        "n": _n, "time": time.strftime("%H:%M:%S"),
        "method": flow.request.method, "path": path, "status": flow.response.status_code,
        "req_headers": _hdrs(flow.request), "res_headers": _hdrs(flow.response),
        "req": req, "res": res,
    }
    with open(os.path.join(RAW, tag + ".json"), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, default=str, indent=1)
    with open(os.path.join(RAW, tag + ".req.bin"), "wb") as f:
        f.write(req_body)
    with open(os.path.join(RAW, tag + ".res.bin"), "wb") as f:
        f.write(res_body)
    line = (f"[{rec['time']}] {rec['method']} {path} -> {rec['status']} "
            f"({len(req_body)}b/{len(res_body)}b)\n"
            f"    REQ: {_safe(req)}\n    RES: {_safe(res)}\n")
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line)
    print(line.rstrip())
