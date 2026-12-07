#!/usr/bin/env python3
"""Resolve Festibattle subdomains on UDP and TCP, with optional upstream DNS."""

import argparse
from functools import partial
from ipaddress import IPv4Address, IPv4Network
from secrets import token_bytes
import socket
import socketserver
import struct
from threading import BoundedSemaphore, Thread


HEADER = struct.Struct("!6H")
ZONE = (b"gvg", b"colopl", b"jp")
A_RECORD = struct.pack("!HHHIH", 0xC00C, 1, 1, 30, 4)
UPSTREAM_TIMEOUT = 2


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


def answer(packet, address, forward=None):
    if len(packet) < HEADER.size:
        return None
    ident, flags, questions, *_ = HEADER.unpack_from(packet)
    if flags & 0x8000:
        return None
    reply_flags = 0x8000 | (flags & 0x7900)
    if forward:
        reply_flags |= 0x0080
    if flags & 0x7800:
        return HEADER.pack(ident, reply_flags | 4, 0, 0, 0, 0)  # NOTIMP
    try:
        if questions != 1:
            raise ValueError("expected one question")
        labels, end, qtype, qclass = read_question(packet)
    except ValueError:
        return HEADER.pack(ident, reply_flags | 1, 0, 0, 0, 0)  # FORMERR
    question = packet[HEADER.size:end]
    if labels[-len(ZONE):] != ZONE and forward:
        response = forward(packet, (labels, qtype, qclass))
        if response:
            return response
        return HEADER.pack(ident, reply_flags | 2, 1, 0, 0, 0) + question  # SERVFAIL
    if len(labels) <= len(ZONE) or labels[-len(ZONE):] != ZONE or qclass != 1:
        return HEADER.pack(ident, reply_flags | 5, 1, 0, 0, 0) + question  # REFUSED
    record = A_RECORD + address if qtype == 1 else b""
    return HEADER.pack(ident, reply_flags | 0x0400, 1, bool(record), 0, 0) + question + record


def read_tcp_packet(stream):
    size = stream.read(2)
    if len(size) != 2:
        return None
    length, = struct.unpack("!H", size)
    packet = stream.read(length)
    return packet if len(packet) == length else None


def tcp_frame(packet):
    return struct.pack("!H", len(packet)) + packet


class Upstream:
    def __init__(self, endpoint, clients):
        self.endpoint = endpoint
        self.clients = clients
        self.requests = BoundedSemaphore(32)

    def answer(self, packet, question, transport):
        if not self.requests.acquire(blocking=False):
            return None
        try:
            query = token_bytes(2) + packet[2:]
            with socket.socket(socket.AF_INET, transport) as sock:
                sock.settimeout(UPSTREAM_TIMEOUT)
                sock.connect(self.endpoint)
                if transport == socket.SOCK_STREAM:
                    sock.sendall(tcp_frame(query))
                    with sock.makefile("rb") as stream:
                        response = read_tcp_packet(stream)
                else:
                    sock.send(query)
                    response = sock.recv(65535)
            if not response or len(response) < HEADER.size or response[:2] != query[:2]:
                return None
            _, flags, questions, *_ = HEADER.unpack_from(response)
            if not flags & 0x8000 or questions != 1:
                return None
            labels, _, qtype, qclass = read_question(response)
            if (labels, qtype, qclass) == question:
                return packet[:2] + response[2:]
        except (OSError, ValueError):
            return None
        finally:
            self.requests.release()


def reply_to(handler, packet):
    upstream = handler.server.upstream
    forward = None
    if upstream and IPv4Address(handler.client_address[0]) in upstream.clients:
        forward = partial(upstream.answer, transport=handler.server.socket_type)
    return answer(packet, handler.server.address_data, forward)


class UDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        packet, sock = self.request
        reply = reply_to(self, packet)
        if reply:
            sock.sendto(reply, self.client_address)


class TCPHandler(socketserver.StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            while (packet := read_tcp_packet(self.rfile)) is not None:
                reply = reply_to(self, packet)
                if reply:
                    self.wfile.write(tcp_frame(reply))
        except (TimeoutError, ConnectionError):
            return


class TCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True


class UDPServer(socketserver.ThreadingUDPServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True, type=IPv4Address, help="IPv4 to return in A records")
    parser.add_argument("--bind", type=IPv4Address, help="listener IPv4 (defaults to --address)")
    parser.add_argument("--port", type=int, default=53)
    parser.add_argument("--upstream", type=IPv4Address, help="forward other names to this DNS server on port 53")
    parser.add_argument("--forward-from", type=IPv4Network, help="IPv4 subnet allowed to use the upstream")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be in 1..65535")
    if bool(args.upstream) != bool(args.forward_from):
        parser.error("--upstream and --forward-from must be specified together")
    bind_address = args.bind or args.address
    if args.port == 53 and args.upstream in (bind_address, args.address):
        parser.error("the upstream must use a different address from this DNS server")
    if args.forward_from and args.forward_from.prefixlen == 0:
        parser.error("--forward-from must restrict forwarding to a subnet")
    bind = (str(bind_address), args.port)
    upstream = Upstream((str(args.upstream), 53), args.forward_from) if args.upstream else None
    udp_server = UDPServer if upstream else socketserver.UDPServer
    with udp_server(bind, UDPHandler) as udp, TCPServer(bind, TCPHandler) as tcp:
        udp.address_data = tcp.address_data = args.address.packed
        udp.upstream = tcp.upstream = upstream
        Thread(target=tcp.serve_forever, daemon=True).start()
        print(f"DNS {bind[0]}:{bind[1]} (UDP/TCP), *.gvg.colopl.jp -> {args.address}", flush=True)
        if upstream:
            print(f"Forwarding other names from {upstream.clients} to {args.upstream}:53", flush=True)
        try:
            udp.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            tcp.shutdown()


if __name__ == "__main__":
    main()
