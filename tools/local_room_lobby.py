"""Isolated LAN lobby for the local Festibattle RE services."""

import json
import secrets
import socket
import struct
import sys
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from threading import Lock, RLock
from uuid import uuid4

import msgpack

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dgs"))
from prizm_server import FrameReader, PrizmSession, RPC_STATUS_OK


CREATE = "/api/custom-match/create"
LOOKUP = "/api/custom-match/input-code"
INFO = "/api/custom-match/info"
TICKET_TTL = 90
ROOM_CAPACITY = 12
JOIN_CREATED = 4001
JOIN_BY_CODE = 4002
PLAYER_JOINED = 4007
LEAVE = 4011
PLAYER_LEFT = 4012


@dataclass(frozen=True)
class Account:
    player_id: int
    profile: dict

    @property
    def user(self):
        return self.profile["user"]


@dataclass
class Room:
    host: int
    rule: int
    id: str = field(default_factory=lambda: str(uuid4()))
    expires: float = field(default_factory=lambda: time.monotonic() + TICKET_TTL)
    members: dict = field(default_factory=dict)
    tickets: dict = field(default_factory=dict)


class Lobby:
    def __init__(self, accounts, rule, tcp_address, udp_address):
        # Credentials and profiles are provisioned by the local host. One
        # account has one identity across HTTPS and the room socket.
        self.accounts = dict(accounts)
        if (len({account.player_id for account in accounts.values()}) != len(accounts)
                or len({account.user["userId"] for account in accounts.values()}) != len(accounts)):
            raise ValueError("Every lobby account needs its own player and user ID")
        self.rule = rule
        self.tcp_address = tcp_address
        self.udp_address = udp_address
        self.rooms = {}
        self.lock = RLock()

    def _ticket(self, room, account):
        token = secrets.token_urlsafe(32)
        room.tickets[account.player_id] = (token, time.monotonic() + TICKET_TTL)
        return {"roomId": room.id, "tcpToken": token, "udpToken": "",
                "tcpAddress": self.tcp_address, "udpAddress": self.udp_address}

    def request(self, path, account, body):
        with self.lock:
            for code, room in list(self.rooms.items()):
                if not room.members and room.expires <= time.monotonic():
                    del self.rooms[code]
            mine = next(((code, room) for code, room in self.rooms.items()
                         if account.player_id == room.host or account.player_id in room.members), None)
            if path == CREATE:
                if mine and mine[1].host != account.player_id:
                    return 409, {}
                if mine:
                    _, room = mine
                else:
                    code = f"{secrets.randbelow(1_000_000):06d}"
                    while code in self.rooms:
                        code = f"{secrets.randbelow(1_000_000):06d}"
                    room = self.rooms[code] = Room(account.player_id, self.rule)
                return 200, {"prizmRoom": self._ticket(room, account),
                             "retryInterval": 1, "maxRetryCount": 3}
            if path == INFO:
                if not mine:
                    return 200, {}
                code, room = mine
                players = [dict(peer.account.profile, isLeader=pid == room.host)
                           for pid, peer in room.members.items()]
                return 200, {"customMatch": {"customMatchId": room.id, "customMatchCode": code,
                                             "customMatchName": room.members[room.host].account.user["name"]
                                             if room.members else account.user["name"],
                                             "minPlayerCount": 2, "players": players}}
            code = body.get("code")
            if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdecimal():
                return 400, {}
            room = self.rooms.get(code)
            if not room or room.host not in room.members:
                return 200, {}
            if mine or len(room.members) >= ROOM_CAPACITY:
                return 409, {}
            return 200, {"prizmRoom": self._ticket(room, account)}

    def consume(self, token):
        with self.lock:
            now = time.monotonic()
            for code, room in self.rooms.items():
                if not room.members and room.expires <= now:
                    continue
                for account in self.accounts.values():
                    issued, deadline = room.tickets.get(account.player_id, ("", 0))
                    if deadline > now and secrets.compare_digest(issued, token):
                        del room.tickets[account.player_id]
                        return code, room, account
        return None


def http_handler(lobby):
    class RoomHttpHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != INFO:
                self.send_error(404)
                return
            self.do_POST()

        def do_POST(self):
            if self.path not in (CREATE, LOOKUP, INFO):
                self.send_error(404)
                return
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            account = lobby.accounts.get(token) if scheme.lower() == "bearer" else None
            if account is None:
                self._reply(401, {})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 1024:
                    raise ValueError("Invalid room request size")
                body = msgpack.unpackb(self.rfile.read(length), raw=False) if length else {}
                if not isinstance(body, dict):
                    raise ValueError("Expected a room request map")
            except (ValueError, msgpack.UnpackException):
                self._reply(400, {})
                return
            self._reply(*lobby.request(self.path, account, body))

        def _reply(self, status, data):
            wire = msgpack.packb(data, use_bin_type=True)
            self.send_response(status)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(wire)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(wire)

    return RoomHttpHandler


class RoomSession(PrizmSession):
    def __init__(self, sock, addr, lobby):
        super().__init__(sock, addr)
        self.lobby = lobby
        self.account = None
        self.team = None
        self.send_lock = Lock()

    def send(self, t, op, payload, ack=None):
        with self.send_lock:
            super().send(t, op, payload, ack)

    def _hello(self, payload):
        if len(payload) < 6 or len(payload) != 6 + struct.unpack_from("<H", payload, 4)[0]:
            return False
        if not payload[6:].isascii():
            return False
        admitted = self.lobby.consume(payload[6:].decode("ascii"))
        if admitted is None:
            return False
        self.code, self.room, self.account = admitted
        token = json.dumps({"session_id": self.session_id, "player_id": self.account.player_id,
                            "encryption": False, "mac_key": "", "aes_key": "", "iv": "",
                            "fallback": 0, "last_received": -1}).encode()
        self.send(1, 3, b"\0" + struct.pack("<H", len(token)) + token + b"\0\0")
        return True

    def _entry(self):
        return {1: {1: self.account.player_id, 2: self.account.user["userId"]},
                2: self.team, 3: self.is_battle_ready, 4: False}

    def _notify(self, peers, command):
        body = msgpack.packb({1: self._entry(), 2: self.account.user["name"]})
        for peer in peers:
            try:
                peer.send_notification(401, command, body)
            except OSError:
                continue

    def _join(self, cmd, request):
        room, player = self.room, self.account.player_id
        peers = tuple(room.members.values())
        if self.lobby.rooms.get(self.code) is not room or (not peers and room.expires <= time.monotonic()):
            return {3: 5}, ()
        if cmd == JOIN_CREATED and room.host != player:
            return {3: 6}, ()
        if cmd == JOIN_BY_CODE and (request.get(2) != self.code or room.host not in room.members):
            return {3: 1}, ()
        if room.members.get(player) is self:
            peers = ()
        elif player in room.members or any(player in r.members for r in self.lobby.rooms.values()):
            return {3: 12}, ()
        elif len(peers) >= ROOM_CAPACITY:
            return {3: 14}, ()
        else:
            self.team = int(sum(peer.team == 0 for peer in peers) > len(peers) // 2)
            room.members[player] = self
        return {1: [peer._entry() for peer in room.members.values()],
                2: {1: True, 2: room.rule}, 3: 0, 4: True}, peers

    def _leave(self):
        if self.account is None:
            return
        with self.lobby.lock:
            room, player = self.room, self.account.player_id
            if room.members.get(player) is not self:
                return
            del room.members[player]
            if room.host == player:
                del self.lobby.rooms[self.code]
                for peer in room.members.values():
                    try:
                        peer.sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        continue
                room.members.clear()
            else:
                self._notify(room.members.values(), PLAYER_LEFT)

    def on_custom_match_rpc(self, t, op, cmd, request_id, body):
        request = msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {}
        if not isinstance(request, dict):
            return
        with self.lobby.lock:
            peers = ()
            if cmd in (JOIN_CREATED, JOIN_BY_CODE):
                response, peers = self._join(cmd, request)
            elif cmd == LEAVE:
                self._leave()
                response = {1: 0}
            else:
                # The lobby has no battle allocation or gameplay simulation.
                response = {1: 1}
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, msgpack.packb(response))
            if peers:
                self._notify(peers, PLAYER_JOINED)

    def run(self):
        reader = FrameReader(self.sock)
        try:
            t, op, _, _, payload = reader.read_frame()
            if (t, op) != (1, 2) or not self._hello(payload):
                return
            while True:
                t, op, seq, ack, payload = reader.read_frame()
                if seq is not None:
                    self.last_client_seq = seq
                if op == 1:
                    self.on_ping(t, payload, seq, ack)
                elif op in (7, 10):
                    self.on_user_message(t, op, payload)
                elif op == 11:
                    return
        except (EOFError, OSError, ValueError):
            pass
        finally:
            self._leave()
            self.sock.close()
