"""DTLS handshake observer: a logging UDP relay between the game client and an
openssl s_server, so we can SEE the handshake at the packet level (openssl's own
stdout is block-buffered and hides it).

    client --(:17909)--> [relay] --(:27909)--> openssl s_server
                           logs every datagram, both directions, flushed

Each datagram's DTLS record header is parsed to content-type / handshake-type so
the trace reads e.g.:
    C->S Handshake/ClientHello
    S->C Handshake/HelloVerifyRequest
    C->S Handshake/ClientHello           (now with cookie)
    S->C Handshake/ServerHello | Handshake/Certificate ...
    C->S Alert(level=2,desc=48)          <- client REJECTED the cert (unknown_ca)
  or
    C->S Handshake/ClientKeyExchange     <- client ACCEPTED the cert, proceeding

Alert desc 42=bad_certificate 43=unsupported_cert 45=cert_expired 46=cert_unknown
48=unknown_ca 49=access_denied 51=decrypt_error 40=handshake_failure.
A ClientKeyExchange (or Finished / ChangeCipherSpec) from the client = cert accepted.

Run:  python -I research/scripts/dtls_relay.py            # listen 17909 -> upstream 127.0.0.1:27909
"""
import socket
import select
import sys
import time

LISTEN = ("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 17909)
UP = ("127.0.0.1", int(sys.argv[2]) if len(sys.argv) > 2 else 27909)

CT = {20: "ChangeCipherSpec", 21: "Alert", 22: "Handshake", 23: "AppData"}
HS = {0: "HelloRequest", 1: "ClientHello", 2: "ServerHello", 3: "HelloVerifyRequest",
      4: "NewSessionTicket", 11: "Certificate", 12: "ServerKeyExchange",
      13: "CertificateRequest", 14: "ServerHelloDone", 15: "CertificateVerify",
      16: "ClientKeyExchange", 20: "Finished"}
ALERT = {40: "handshake_failure", 42: "bad_certificate", 43: "unsupported_certificate",
         44: "certificate_revoked", 45: "certificate_expired", 46: "certificate_unknown",
         47: "illegal_parameter", 48: "unknown_ca", 49: "access_denied",
         50: "decode_error", 51: "decrypt_error", 70: "protocol_version",
         80: "internal_error", 90: "user_canceled"}


def records(d):
    """split a UDP datagram into DTLS records; yield (content_type, hs_type_or_None, body)."""
    out, i = [], 0
    while i + 13 <= len(d):
        ct = d[i]
        rlen = int.from_bytes(d[i+11:i+13], "big")
        body = d[i+13:i+13+rlen]
        hs = body[0] if (ct == 22 and body) else None
        out.append((ct, hs, body))
        i += 13 + rlen
    return out


def label(ct, hs, body):
    s = CT.get(ct, str(ct))
    if ct == 22 and hs is not None:
        s += "/" + HS.get(hs, str(hs))
    if ct == 21 and len(body) >= 2:
        s += f"(level={body[0]},{ALERT.get(body[1], body[1])})"
    return s


def dlabel(d):
    return " | ".join(label(ct, hs, body) for ct, hs, body in records(d)) or f"raw[{len(d)}]"


def main():
    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cli.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    cli.bind(LISTEN)
    up = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    up.connect(UP)
    print(f"[relay] client :{LISTEN[1]}  <->  s_server {UP[0]}:{UP[1]}  — waiting…", flush=True)
    client_addr = None
    while True:
        r, _, _ = select.select([cli, up], [], [], 60)
        now = time.strftime("%H:%M:%S")
        for s in r:
            if s is cli:
                data, addr = cli.recvfrom(65535)
                client_addr = addr
                print(f"[{now}] C->S  {dlabel(data)}   ({len(data)}b from {addr[0]}:{addr[1]})", flush=True)
                up.send(data)
            else:
                data = up.recv(65535)
                print(f"[{now}] S->C  {dlabel(data)}   ({len(data)}b)", flush=True)
                if client_addr:
                    cli.sendto(data, client_addr)


if __name__ == "__main__":
    main()
