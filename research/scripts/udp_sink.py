"""Route C smoke-test observer: a bare UDP sink.

Binds a UDP port on the Windows host and logs every datagram the game client
sends to it (source addr, length, first bytes hex). We do NOT reply — this only
proves that patching match/dgs-info's gameServer.host/port actually redirects the
client's BATTLE transport (NetCode UDP) to our endpoint. Packets arriving here =
the dgs-info redirect lands; the client is now trying to connect to us instead of
the dead Agones pod.

A real DGS (Route A host-mode, later) would answer these; for the smoke test we
just want to SEE them.

Run from project root:
    python -I research/scripts/udp_sink.py            # default 0.0.0.0:17909
    python -I research/scripts/udp_sink.py 0.0.0.0 17909
"""
import socket
import sys
import time

HOST = sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 17909


def main():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT))
    print(f"[udp_sink] listening UDP {HOST}:{PORT} — waiting for client battle packets… (Ctrl+C to stop)")
    n = 0
    seen = {}
    while True:
        try:
            data, addr = s.recvfrom(65535)
        except KeyboardInterrupt:
            break
        n += 1
        seen[addr] = seen.get(addr, 0) + 1
        head = data[:32].hex(" ")
        ts = time.strftime("%H:%M:%S")
        if n <= 40 or n % 20 == 0:
            print(f"[{ts}] #{n:<5} from {addr[0]}:{addr[1]:<6} len={len(data):<5} {head}")
        if n == 1:
            print(f"  >>> FIRST PACKET — dgs-info redirect WORKS; client battle UDP reached us from {addr[0]}:{addr[1]}")
    print(f"\n[udp_sink] total={n} packets from sources={dict(seen)}")


if __name__ == "__main__":
    main()
