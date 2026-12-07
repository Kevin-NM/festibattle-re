"""Exercise the room API and Prizm exchange over sockets or through two MuMu guests."""

import argparse
from base64 import b64encode
from contextlib import ExitStack, contextmanager
from http.client import HTTPResponse
from http.server import ThreadingHTTPServer
from io import BufferedReader, RawIOBase
import json
import secrets
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import struct
import subprocess
from threading import Thread
from unittest.mock import patch

import msgpack

from local_room_lobby import Account, CHANGE_TEAMS, CREATE, INFO, JOIN_BY_CODE, JOIN_CREATED, LEAVE
from local_room_lobby import Lobby, LOOKUP, PLAYER_JOINED, PLAYER_LEFT, RoomSession, http_handler
from local_room_lobby import SPECTATOR_TEAM, TEAMS_CHANGED
from prizm_server import FrameReader, build_frame


class AndroidOutput(RawIOBase):
    """Undo the CR inserted by MuMu's shell path, including across reads."""

    def __init__(self, pipe):
        self.pipe = pipe
        self.tail = b""
        self.ready = b""

    def readable(self):
        return True

    def readinto(self, buffer):
        while not self.ready:
            wire = self.pipe.read1(max(2, len(buffer)))
            if not wire:
                self.ready, self.tail = self.tail, b""
                break
            combined = self.tail + wire
            self.tail = b"\r" if combined.endswith(b"\r") else b""
            if self.tail:
                combined = combined[:-1]
            self.ready = combined.replace(b"\r\n", b"\n")
        data, self.ready = self.ready[:len(buffer)], self.ready[len(buffer):]
        buffer[:len(data)] = data
        return len(data)


class AndroidSocket:
    def __init__(self, adb, serial, port, crlf):
        # Some Windows ADB builds treat a raw 0x1a on stdin as EOF.
        relay = ('while IFS= read -r packet; do printf "%s" "$packet" | toybox base64 -d; done'
                 f' | toybox nc -w 4 -W 12 10.0.2.2 {port}')
        self.process = subprocess.Popen(
            [adb, "-s", serial, "shell", "-T", "-e", "none", relay],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self.stream = BufferedReader(AndroidOutput(self.process.stdout)) if crlf else self.process.stdout

    def recv(self, size):
        return self.stream.read1(size)

    def sendall(self, data):
        self.process.stdin.write(b64encode(data) + b"\n")
        self.process.stdin.flush()

    def makefile(self, mode):
        return self.stream

    def finish_input(self):
        self.process.stdin.close()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
        self.process.wait(timeout=5)
        self.process.stdin.close()
        self.stream.close()
        self.process.stdout.close()


@contextmanager
def serving(server):
    with server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join(timeout=5)


def api(open_socket, port, path, token, body=None, method="POST"):
    packed = msgpack.packb({} if body is None else body)
    headers = (f"{method} {path} HTTP/1.0\r\nHost: localhost\r\n"
               f"Authorization: Bearer {token}\r\nContent-Length: {len(packed)}\r\n\r\n")
    sock = open_socket(port)
    try:
        sock.sendall(headers.encode("ascii") + packed)
        response = HTTPResponse(sock)
        try:
            response.begin()
            wire = response.read()
            if not wire:
                raise AssertionError(f"Missing HTTP body for {path}: {response.status}; "
                                     f"length={response.getheader('Content-Length')!r}")
            return response.status, msgpack.unpackb(wire, raw=False)
        finally:
            response.close()
    finally:
        sock.close()


class Player:
    def __init__(self, sock, ticket):
        self.sock = sock
        self.reader = FrameReader(sock)
        token = ticket.encode("ascii")
        self.sock.sendall(build_frame(1, 2, struct.pack("<BBHH", 1, 0, 0, len(token)) + token + bytes(8)))

    def hello(self):
        t, op, _, _, payload = self.reader.read_frame()
        assert (t, op, payload[0]) == (1, 3, 0)
        length = struct.unpack_from("<H", payload, 1)[0]
        return json.loads(payload[3:3 + length])["player_id"]

    def command(self, command, body):
        envelope = struct.pack("<HH", command, 1) + msgpack.packb(body)
        self.sock.sendall(build_frame(3, 7, struct.pack("<hi", 401, len(envelope)) + envelope))
        wire = self.reader.read_frame()[-1]
        assert struct.unpack_from("<hiHHH", wire) == (401, len(wire) - 6, command, 1, 1)
        return msgpack.unpackb(wire[12:], raw=False, strict_map_key=False)

    def notification(self, command):
        wire = self.reader.read_frame()[-1]
        assert struct.unpack_from("<hiH", wire) == (401, len(wire) - 6, command)
        return msgpack.unpackb(wire[8:], raw=False, strict_map_key=False)

    def expect_closed(self):
        if isinstance(self.sock, AndroidSocket):
            self.sock.finish_input()
        try:
            self.reader.read_frame()
        except EOFError:
            return
        raise AssertionError("The room socket is still open")


def exercise(host_socket, guest_socket):
    host_key, guest_key, peer_key = (secrets.token_urlsafe(32) for _ in range(3))
    accounts = {
        key: Account(pid, {"user": {"name": name, "userId": user_id}, "chara": None})
        for key, pid, name, user_id in ((host_key, 1000001, "Main", "host-test"),
                                       (guest_key, 1000002, "Guest", "guest-test"),
                                       (peer_key, 1000003, "Peer", "peer-test"))
    }

    class SocketHandler(BaseRequestHandler):
        def handle(self):
            self.request.settimeout(12)
            RoomSession(self.request, self.client_address, lobby).run()

    class SocketServer(ThreadingTCPServer):
        daemon_threads = True

    with ExitStack() as stack:
        prizm = stack.enter_context(serving(SocketServer(("127.0.0.1", 0), SocketHandler)))
        address = f"10.0.2.2:{prizm}"
        lobby = Lobby(14101101)
        handler = http_handler(lobby, accounts, address, "")
        http = stack.enter_context(serving(ThreadingHTTPServer(("127.0.0.1", 0), handler)))

        def open_player(open_socket, ticket):
            sock = open_socket(prizm)
            stack.callback(sock.close)
            return Player(sock, ticket)

        assert api(host_socket, http, CREATE, "unregistered") == (401, {})
        assert api(guest_socket, http, LOOKUP, guest_key, {"code": "００００４２"}) == (400, {})
        assert api(guest_socket, http, LOOKUP, guest_key, {"code": "999999"}) == (200, {})
        with patch("local_room_lobby.secrets.randbelow", return_value=42):
            status, create = api(host_socket, http, CREATE, host_key)
        assert status == 200
        room = create["prizmRoom"]
        host = open_player(host_socket, room["tcpToken"])
        assert host.hello() == 1000001
        assert host.command(JOIN_CREATED, {1: "Wrong name"})[1][0][1][2] == "host-test"
        _, info = api(host_socket, http, INFO, host_key, method="GET")
        code = info["customMatch"]["customMatchCode"]
        assert code == "000042"
        status, lookup = api(guest_socket, http, LOOKUP, guest_key, {"code": code})
        assert status == 200 and lookup["prizmRoom"]["roomId"] == room["roomId"]
        guest_ticket = lookup["prizmRoom"]["tcpToken"]
        guest = open_player(guest_socket, guest_ticket)
        assert guest.hello() == 1000002
        assert guest.command(JOIN_CREATED, {1: "Fake leader"})[3] == 6
        assert guest.command(JOIN_BY_CODE, {1: "Guest", 2: "000043"})[3] == 1
        joined = guest.command(JOIN_BY_CODE, {1: "Guest", 2: code})
        assert joined[3] == 0 and joined[2] == {1: True, 2: 14101101}
        assert [(p[1][1], p[2]) for p in joined[1]] == [(1000001, 0), (1000002, 1)]
        assert host.notification(PLAYER_JOINED)[1][1][1] == 1000002
        assert guest.command(JOIN_BY_CODE, {1: "Guest", 2: code}) == joined
        open_player(guest_socket, guest_ticket).expect_closed()

        _, host_info = api(host_socket, http, INFO, host_key, method="GET")
        _, guest_info = api(guest_socket, http, INFO, guest_key, method="GET")
        assert host_info == guest_info
        assert [row["isLeader"] for row in host_info["customMatch"]["players"]] == [True, False]

        live_room = lobby.rooms[code]
        lobby.npc_characters = ({"charaId": 3},)
        with lobby.lock:
            lobby.set_npc_count(live_room, 1)
        npc = live_room.npcs[0]
        assert host.notification(PLAYER_JOINED) == guest.notification(PLAYER_JOINED)
        swap = {1: [1000002], 2: [npc.player_id], 3: []}
        assert guest.command(CHANGE_TEAMS, swap) == {1: 6}
        assert host.command(CHANGE_TEAMS, {1: [npc.player_id], 2: [npc.player_id]}) == {1: 8}
        assert host.command(CHANGE_TEAMS, {3: [999999]}) == {1: 8}
        assert host.command(CHANGE_TEAMS, swap) == {1: 0}
        changed = host.notification(TEAMS_CHANGED)
        assert guest.notification(TEAMS_CHANGED) == changed
        assert [(p[1][1], p[2]) for p in changed[1]] == [(1000001, 0), (1000002, 0), (npc.player_id, 1)]
        assert live_room.npcs[0].user_id == npc.user_id and live_room.npcs[0].chara == npc.chara
        assert host.command(CHANGE_TEAMS, {3: [npc.player_id]}) == {1: 0}
        changed = host.notification(TEAMS_CHANGED)
        assert guest.notification(TEAMS_CHANGED) == changed
        assert changed[1][-1][2] == SPECTATOR_TEAM and live_room.team_sizes() == [2, 0]
        assert host.command(CHANGE_TEAMS, {2: [1000002]}) == {1: 0}
        assert host.notification(TEAMS_CHANGED) == guest.notification(TEAMS_CHANGED)
        with lobby.lock:
            lobby.set_npc_count(live_room, 0)
        assert host.notification(PLAYER_LEFT) == guest.notification(PLAYER_LEFT)

        assert host.command(4051, {1: 14101101}) == {1: 1}
        assert guest.command(LEAVE, {}) == {1: 0}
        assert host.notification(PLAYER_LEFT)[1][1][1] == 1000002
        assert api(guest_socket, http, INFO, guest_key, method="GET") == (200, {})

        _, lookup = api(guest_socket, http, LOOKUP, peer_key, {"code": code})
        peer = open_player(guest_socket, lookup["prizmRoom"]["tcpToken"])
        assert peer.hello() == 1000003
        assert len(peer.command(JOIN_BY_CODE, {2: code})[1]) == 2
        assert host.notification(PLAYER_JOINED)[1][1][1] == 1000003
        assert host.command(LEAVE, {}) == {1: 0}
        peer.expect_closed()
        assert api(guest_socket, http, LOOKUP, guest_key, {"code": code}) == (200, {})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb")
    parser.add_argument("--devices", nargs=2, metavar=("MAIN", "GUEST"))
    args = parser.parse_args()
    if args.devices and not args.adb:
        parser.error("--devices requires --adb")
    if args.devices:
        def android_connect(serial):
            probe = subprocess.run([args.adb, "-s", serial, "shell", "-T", "printf '\\n'"],
                                   check=True, capture_output=True, timeout=5).stdout
            if probe not in (b"\n", b"\r\n"):
                raise ValueError("Unexpected ADB shell line ending")
            return lambda port: AndroidSocket(args.adb, serial, port, probe == b"\r\n")

        exercise(*map(android_connect, args.devices))
        print("Two MuMu instances: same room and distinct player roster verified")
    else:
        def connect(port):
            return socket.create_connection(("127.0.0.1", port), timeout=5)

        exercise(connect, connect)
        print("Loopback room lifecycle, account isolation and roster verified")
