#!/usr/bin/env python3
"""Resolve Festibattle subdomains to one LAN IPv4 address on UDP and TCP."""

import argparse
from ipaddress import IPv4Address
import socketserver
import struct
from threading import Thread


HEADER = struct.Struct("!6H")
ZONE = (b"gvg", b"colopl", b"jp")
A_RECORD = struct.pack("!HHHIH", 0xC00C, 1, 1, 30, 4)


def read_question(packet):
    end = HEADER.size
    labels = []
    while end < len(packet) and end < HEADER.size + 255:
        size = packet[end]
        end += 1
        if size == 0 and end + 4 <= len(packet):
            return tuple(labels), end + 4, *struct.unpack_from("!HH", packet, end)
        if not 0 < size <= 63 or end + size >= len(packet):
            break
        labels.append(packet[end:end + size].lower())
        end += size
    raise ValueError("invalid DNS question")


def answer(packet, address):
    if len(packet) < HEADER.size:
        return None
    ident, flags, questions, *_ = HEADER.unpack_from(packet)
    if flags & 0x8000:
        return None
    reply_flags = 0x8000 | (flags & 0x7900)
    if flags & 0x7800:
        return HEADER.pack(ident, reply_flags | 4, 0, 0, 0, 0)  # NOTIMP
    try:
        if questions != 1:
            raise ValueError("expected one question")
        labels, end, qtype, qclass = read_question(packet)
    except ValueError:
        return HEADER.pack(ident, reply_flags | 1, 0, 0, 0, 0)  # FORMERR
    question = packet[HEADER.size:end]
    if len(labels) <= len(ZONE) or labels[-len(ZONE):] != ZONE or qclass != 1:
        return HEADER.pack(ident, reply_flags | 5, 1, 0, 0, 0) + question  # REFUSED
    record = A_RECORD + address if qtype == 1 else b""
    return HEADER.pack(ident, reply_flags | 0x0400, 1, bool(record), 0, 0) + question + record


class UDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        packet, sock = self.request
        reply = answer(packet, self.server.address_data)
        if reply:
            sock.sendto(reply, self.client_address)


class TCPHandler(socketserver.StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            while len(size := self.rfile.read(2)) == 2:
                length, = struct.unpack("!H", size)
                packet = self.rfile.read(length)
                if len(packet) != length:
                    return
                reply = answer(packet, self.server.address_data)
                if reply:
                    self.wfile.write(struct.pack("!H", len(reply)) + reply)
        except (TimeoutError, ConnectionError):
            return


class TCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True, type=IPv4Address, help="IPv4 to return in A records")
    parser.add_argument("--bind", type=IPv4Address, help="listener IPv4 (defaults to --address)")
    parser.add_argument("--port", type=int, default=53)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be in 1..65535")
    bind = (str(args.bind or args.address), args.port)
    with socketserver.UDPServer(bind, UDPHandler) as udp, TCPServer(bind, TCPHandler) as tcp:
        udp.address_data = tcp.address_data = args.address.packed
        Thread(target=tcp.serve_forever, daemon=True).start()
        print(f"DNS {bind[0]}:{bind[1]} (UDP/TCP), *.gvg.colopl.jp -> {args.address}", flush=True)
        try:
            udp.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            tcp.shutdown()


if __name__ == "__main__":
    main()
