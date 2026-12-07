"""Minimal DTLS 1.2 server, just enough to learn whether the game client VERIFIES
the server certificate. openssl s_server's DTLS is broken on this Windows host, so
we hand-roll only the plaintext part of the handshake:

  client --ClientHello(no cookie)-->            <recv>
         <--HelloVerifyRequest(cookie)--        <send>
  client --ClientHello(cookie)-->               <recv>
         <--ServerHello(0x002f) | Certificate | ServerHelloDone--   <send>
  client --???-->                               <-- THE ANSWER

We pick cipher TLS_RSA_WITH_AES_128_CBC_SHA (0x002f, offered by the client) so no
ServerKeyExchange is needed. The client reacts to our Certificate BEFORE any crypto
we'd have to compute:
  * Alert(bad_certificate/unknown_ca/certificate_unknown/...) => client VERIFIES the cert
  * ClientKeyExchange / ChangeCipherSpec                      => client ACCEPTS the cert (no verify, or trusts it)
We never finish the handshake; we only need that one reaction.

Run:  python -I research/scripts/dtls_responder.py <cert.der> [port]
"""
import socket
import struct
import sys
import os

CERT = sys.argv[1] if len(sys.argv) > 1 else "cert.der"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 17909
CERT_DER = open(CERT, "rb").read()

CT = {20: "ChangeCipherSpec", 21: "Alert", 22: "Handshake", 23: "AppData"}
HS = {0: "HelloRequest", 1: "ClientHello", 2: "ServerHello", 3: "HelloVerifyRequest",
      11: "Certificate", 12: "ServerKeyExchange", 13: "CertificateRequest",
      14: "ServerHelloDone", 15: "CertificateVerify", 16: "ClientKeyExchange", 20: "Finished"}
ALERT = {40: "handshake_failure", 42: "bad_certificate", 43: "unsupported_certificate",
         44: "certificate_revoked", 45: "certificate_expired", 46: "certificate_unknown",
         47: "illegal_parameter", 48: "unknown_ca", 49: "access_denied", 50: "decode_error",
         51: "decrypt_error", 70: "protocol_version", 80: "internal_error"}

VER = b"\xfe\xfd"  # DTLS 1.2
_rseq = 0


def record(ct, payload):
    global _rseq
    hdr = bytes([ct]) + VER + b"\x00\x00" + _rseq.to_bytes(6, "big") + struct.pack(">H", len(payload))
    _rseq += 1
    return hdr + payload


def hs_msg(mtype, msg_seq, body):
    # unfragmented DTLS handshake message
    ln = struct.pack(">I", len(body))[1:]  # 3 bytes
    return bytes([mtype]) + ln + struct.pack(">H", msg_seq) + b"\x00\x00\x00" + ln + body


def parse_client_hello_cookie(body):
    """return cookie bytes from a ClientHello handshake-message body (after the 12-byte
    handshake header). body starts at client_version."""
    p = 2 + 32  # client_version + random
    sid_len = body[p]; p += 1 + sid_len
    ck_len = body[p]; p += 1
    return body[p:p+ck_len]


def split_records(d):
    out, i = [], 0
    while i + 13 <= len(d):
        ct = d[i]; rlen = struct.unpack(">H", d[i+11:i+13])[0]
        out.append((ct, d[i+13:i+13+rlen])); i += 13 + rlen
    return out


def classify(d):
    msgs = []
    verdict = None
    for ct, body in split_records(d):
        if ct == 22 and body:
            name = HS.get(body[0], str(body[0])); msgs.append(name)
            if body[0] in (16, 20):  # ClientKeyExchange / Finished
                verdict = ("ACCEPT", name)
        elif ct == 20:
            msgs.append("ChangeCipherSpec")
            if verdict is None:
                verdict = ("ACCEPT", "ChangeCipherSpec")
        elif ct == 21 and len(body) >= 2:
            a = f"Alert(level={body[0]},{ALERT.get(body[1], body[1])})"; msgs.append(a)
            if verdict is None:
                verdict = ("ALERT", a)
        else:
            msgs.append(CT.get(ct, str(ct)))
    return msgs, verdict


def build_server_flight():
    global _rseq
    # ServerHello (msg_seq 1)
    sh = VER + os.urandom(32) + b"\x00" + b"\x00\x2f" + b"\x00"
    sh += struct.pack(">H", 5) + b"\xff\x01\x00\x01\x00"  # ext: renegotiation_info (empty)
    r1 = record(22, hs_msg(2, 1, sh))
    # Certificate (msg_seq 2)
    cert_entry = struct.pack(">I", len(CERT_DER))[1:] + CERT_DER
    cert_body = struct.pack(">I", len(cert_entry))[1:] + cert_entry
    r2 = record(22, hs_msg(11, 2, cert_body))
    # ServerHelloDone (msg_seq 3)
    r3 = record(22, hs_msg(14, 3, b""))
    return r1 + r2 + r3


def main():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", PORT))
    s.settimeout(int(sys.argv[3]) if len(sys.argv) > 3 else 600)
    print(f"[responder] DTLS :{PORT}  cert={os.path.basename(CERT)} ({len(CERT_DER)}B) — tap a match…", flush=True)
    sent_flight = False
    while True:
        try:
            d, addr = s.recvfrom(65535)
        except socket.timeout:
            print("[responder] timeout, exiting", flush=True); break
        recs = split_records(d)
        kinds = [HS.get(b[0], CT.get(ct, ct)) if ct == 22 and b else CT.get(ct, ct) for ct, b in recs]
        print(f"[<- {addr[0]}:{addr[1]}] {kinds}  ({len(d)}b)", flush=True)
        # find a ClientHello
        ch = next(((ct, b) for ct, b in recs if ct == 22 and b and b[0] == 1), None)
        if ch:
            body = ch[1][12:]  # skip handshake header -> ClientHello body
            cookie = parse_client_hello_cookie(body)
            if not cookie:
                # send HelloVerifyRequest with a cookie
                hvr = VER + bytes([16]) + os.urandom(16)
                s.sendto(record(22, hs_msg(3, 0, hvr)), addr)
                print("[-> ] HelloVerifyRequest (cookie set)", flush=True)
            else:
                flight = build_server_flight()
                s.sendto(flight, addr)
                sent_flight = True
                print("[-> ] ServerHello + Certificate + ServerHelloDone (sent)", flush=True)
            continue
        # not a ClientHello -> this is the client's reaction to our flight
        if sent_flight:
            msgs, verdict = classify(d)
            print(f"[reaction] {msgs}", flush=True)
            if verdict:
                kind, detail = verdict
                if kind == "ACCEPT":
                    print(f"\n>>> VERDICT: client ACCEPTED the cert ({detail}) => NO verification / cert trusted", flush=True)
                else:
                    print(f"\n>>> VERDICT: client REJECTED the cert ({detail}) => client VERIFIES the cert", flush=True)
                break
    s.close()


if __name__ == "__main__":
    main()
