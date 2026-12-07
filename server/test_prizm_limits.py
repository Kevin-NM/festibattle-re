"""Prizm frames and connections stay bounded (no local data needed)."""

import socket
import ssl
import struct
import threading
import time
import unittest
from unittest.mock import patch

import prizm_server


class FakeSocket:
    def __init__(self, data):
        self.data = data
        self.reads = 0

    def recv(self, size):
        self.reads += 1
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


class FrameLimitTest(unittest.TestCase):
    def test_oversized_or_negative_length_is_refused_before_buffering(self):
        for length in (prizm_server.MAX_PAYLOAD + 1, -1, 2**31 - 1):
            with self.subTest(length=length):
                sock = FakeSocket(bytes([1, 7]) + struct.pack("<i", length))
                with self.assertRaises(ValueError):
                    prizm_server.FrameReader(sock).read_frame()
                self.assertEqual(sock.reads, 1)  # never waited for the claimed payload

    def test_normal_frame_is_read(self):
        frame = prizm_server.build_frame(1, 7, b"hello")
        self.assertEqual(prizm_server.FrameReader(FakeSocket(frame)).read_frame()[4], b"hello")


class HandshakeTimeoutTest(unittest.TestCase):
    def test_silent_client_releases_the_thread(self):
        # No certificate is needed: the server times out waiting for ClientHello.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server, client = socket.socketpair()
        self.addCleanup(client.close)
        with patch.object(prizm_server, "tls_context", return_value=context), \
                patch.object(prizm_server, "HANDSHAKE_TIMEOUT", 0.2), \
                patch.object(prizm_server, "log"):
            worker = threading.Thread(target=prizm_server.tls_handle, args=(server, ("peer", 1)))
            started = time.monotonic()
            worker.start()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertLess(time.monotonic() - started, 3)


if __name__ == "__main__":
    unittest.main()
