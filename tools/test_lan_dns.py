import socket
import struct
import unittest

from lan_dns import HEADER, answer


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


if __name__ == "__main__":
    unittest.main()
