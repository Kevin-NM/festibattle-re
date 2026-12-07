from ipaddress import IPv4Network
import socket
import socketserver
import struct
from threading import Thread
import unittest
from unittest.mock import Mock

from lan_dns import HEADER, TCPHandler, TCPServer, UDPHandler, UDPServer, Upstream, answer, read_tcp_packet, tcp_frame


ADDRESS = socket.inet_aton("192.168.1.114")


def query(name, qtype=1):
    labels = [part.encode("ascii") for part in name.split(".")]
    wire_name = b"".join(bytes([len(part)]) + part for part in labels) + b"\0"
    return HEADER.pack(42, 0x0100, 1, 0, 0, 0) + wire_name + struct.pack("!HH", qtype, 1)


class LanDnsTest(unittest.TestCase):
    def test_a_record(self):
        request = query("ASSET.gvg.Colopl.jp")
        response = answer(request, ADDRESS)
        self.assertEqual(HEADER.unpack_from(response), (42, 0x8500, 1, 1, 0, 0))
        self.assertEqual(response[HEADER.size:len(request)], request[HEADER.size:])
        self.assertEqual(response[-4:], ADDRESS)

    def test_aaaa_has_no_record(self):
        response = answer(query("image.gvg.colopl.jp", qtype=28), ADDRESS)
        self.assertEqual(HEADER.unpack_from(response), (42, 0x8500, 1, 0, 0, 0))

    def test_unrelated_names_are_refused(self):
        for name in ("gvg.colopl.jp", "notgvg.colopl.jp", "api.gvg.colopl.jp.example", "example.com"):
            with self.subTest(name=name):
                flags = HEADER.unpack_from(answer(query(name), ADDRESS))[1]
                self.assertEqual(flags & 0x0F, 5)

    def test_malformed_question(self):
        self.assertIsNone(answer(b"\0", ADDRESS))
        packet = HEADER.pack(42, 0x0100, 1, 0, 0, 0) + b"\xc0\x0c\x00\x01\x00\x01"
        response = answer(packet, ADDRESS)
        self.assertEqual(HEADER.unpack_from(response), (42, 0x8101, 0, 0, 0, 0))

    def test_only_non_game_queries_are_forwarded(self):
        forward = Mock(return_value=None)
        game = answer(query("api.gvg.colopl.jp"), ADDRESS, forward)
        apex = answer(query("gvg.colopl.jp"), ADDRESS, forward)
        self.assertEqual(game[-4:], ADDRESS)
        self.assertEqual(HEADER.unpack_from(apex)[1] & 0x0F, 5)
        forward.assert_not_called()

        ordinary = query("example.com")
        failed = answer(ordinary, ADDRESS, forward)
        forward.assert_called_once_with(ordinary, ((b"example", b"com"), 1, 1))
        self.assertEqual(HEADER.unpack_from(failed), (42, 0x8182, 1, 0, 0, 0))

    def test_udp_and_tcp_forward_only_from_configured_subnet(self):
        def upstream_response(packet):
            return packet[:2] + struct.pack("!H", 0x8183) + packet[4:]  # NXDOMAIN

        transports = (
            (socket.SOCK_DGRAM, socketserver.UDPServer, UDPServer, UDPHandler),
            (socket.SOCK_STREAM, socketserver.TCPServer, TCPServer, TCPHandler),
        )
        for transport, upstream_server, server_type, handler in transports:
            with self.subTest(transport=transport):
                observed = []

                class FakeUpstream(socketserver.BaseRequestHandler):
                    def handle(self):
                        if transport == socket.SOCK_DGRAM:
                            packet, sock = self.request
                            sock.sendto(upstream_response(packet), self.client_address)
                        else:
                            with self.request.makefile("rb") as stream:
                                packet = read_tcp_packet(stream)
                            self.request.sendall(tcp_frame(upstream_response(packet)))
                        observed.append(packet[2:])

                with upstream_server(("127.0.0.1", 0), FakeUpstream) as resolver:
                    with server_type(("127.0.0.1", 0), handler) as server:
                        server.address_data = ADDRESS
                        server.upstream = Upstream(resolver.server_address, IPv4Network("127.0.0.1/32"))
                        upstream_thread = Thread(target=resolver.serve_forever, args=(0.01,))
                        server_thread = Thread(target=server.serve_forever, args=(0.01,))
                        upstream_thread.start()
                        server_thread.start()
                        try:
                            ordinary = query("example.com")
                            self.assertEqual(self.exchange(server, transport, ordinary), upstream_response(ordinary))
                            server.upstream.clients = IPv4Network("192.168.1.0/24")
                            refused = self.exchange(server, transport, ordinary)
                            self.assertEqual(HEADER.unpack_from(refused)[1] & 0x0F, 5)
                            game = self.exchange(server, transport, query("api.gvg.colopl.jp"))
                            self.assertEqual(game[-4:], ADDRESS)
                        finally:
                            server.shutdown()
                            resolver.shutdown()
                            server_thread.join()
                            upstream_thread.join()
                        self.assertEqual(observed, [ordinary[2:]])

    @staticmethod
    def exchange(server, transport, packet):
        with socket.socket(socket.AF_INET, transport) as sock:
            sock.settimeout(3)
            sock.connect(server.server_address)
            if transport == socket.SOCK_DGRAM:
                sock.send(packet)
                return sock.recv(65535)
            sock.sendall(tcp_frame(packet))
            with sock.makefile("rb") as stream:
                return read_tcp_packet(stream)


if __name__ == "__main__":
    unittest.main()
