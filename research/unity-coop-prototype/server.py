"""Local authority for the two-player co-op scene."""

import argparse
import json
import math
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


TICK_RATE = 20
TICK_SECONDS = 1 / TICK_RATE
MATCH_TICKS = 60 * TICK_RATE
HOLD_TICKS = 2 * TICK_RATE
INPUT_LIFETIME = 0.35
ROOM_LIFETIME = 120
HALF_WIDTH = 5
STEP_DISTANCE = 4 * TICK_SECONDS
PAD_Z = 2
PAD_RADIUS = 0.75
TOKEN_PATTERN = re.compile(r"Bearer ([0-9a-f]{32})")
ROOM_ROUTE = re.compile(r"/v1/rooms/([0-9]{6})/(join|state|leave)")


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass
class Player:
    slot: int
    x: float
    z: float = -2
    sequence: int = 0
    dx: int = 0
    dz: int = 0
    input_until: float = 0

    @property
    def pad_x(self):
        return -2 if self.slot == 0 else 2

    def advance(self, now):
        if now >= self.input_until:
            return
        scale = STEP_DISTANCE / max(1, math.hypot(self.dx, self.dz))
        self.x = min(HALF_WIDTH, max(-HALF_WIDTH, self.x + self.dx * scale))
        self.z = min(HALF_WIDTH, max(-HALF_WIDTH, self.z + self.dz * scale))

    def snapshot(self):
        return {"slot": self.slot, "x": self.x, "z": self.z,
                "padX": self.pad_x, "padZ": PAD_Z}


@dataclass
class Room:
    code: str
    last_seen: float
    players: dict[str, Player] = field(default_factory=dict)
    phase: str = "waiting"
    remaining: int = MATCH_TICKS
    held: int = 0

    def advance(self, now):
        if self.phase != "playing":
            return
        for player in self.players.values():
            player.advance(now)
        on_pads = all(math.hypot(p.x - p.pad_x, p.z - PAD_Z) <= PAD_RADIUS
                      for p in self.players.values())
        self.held = self.held + 1 if on_pads else 0
        self.remaining -= 1
        if self.held == HOLD_TICKS:
            self.phase = "complete"
        elif self.remaining == 0:
            self.phase = "time_up"

    def snapshot(self, token):
        return {"code": self.code, "slot": self.players[token].slot,
                "phase": self.phase, "secondsLeft": math.ceil(self.remaining / TICK_RATE),
                "holdProgress": self.held / HOLD_TICKS, "halfWidth": HALF_WIDTH,
                "padRadius": PAD_RADIUS, "players": [p.snapshot() for p in self.players.values()]}


class Matches:
    def __init__(self):
        self.rooms = {}
        self.membership = {}
        self.lock = threading.Lock()

    def remove(self, room):
        del self.rooms[room.code]
        for token in room.players:
            del self.membership[token]

    def advance(self, now):
        with self.lock:
            for room in list(self.rooms.values()):
                if now - room.last_seen >= ROOM_LIFETIME:
                    self.remove(room)
                else:
                    room.advance(now)

    def request(self, action, code, token, body):
        with self.lock:
            now = time.monotonic()
            existing = self.membership.get(token)
            if action == "create":
                if existing is not None:
                    return existing.snapshot(token)
                if len(self.rooms) >= 64:
                    raise RequestError(503, "The server has reached its room limit.")
                code = f"{secrets.randbelow(1_000_000):06d}"
                while code in self.rooms:
                    code = f"{secrets.randbelow(1_000_000):06d}"
                room = Room(code, now, {token: Player(0, -2)})
                self.rooms[code] = self.membership[token] = room
                return room.snapshot(token)

            room = self.rooms.get(code)
            if room is None:
                if action == "leave":
                    return {}
                raise RequestError(404, "This room has closed or the code is incorrect.")
            if action == "join" and token not in room.players:
                if existing is not None:
                    raise RequestError(409, "Leave your current room before joining another.")
                if len(room.players) == 2:
                    raise RequestError(409, "This room is full.")
                room.players[token] = Player(1, 2)
                self.membership[token] = room
                room.phase = "playing"
            if token not in room.players:
                raise RequestError(403, "Join this room before sending input.")
            if action == "leave":
                self.remove(room)
                return {}
            if action == "state":
                sequence, dx, dz = (body.get(key) for key in ("sequence", "dx", "dz"))
                if (any(type(value) is not int for value in (sequence, dx, dz))
                        or not 1 <= sequence <= 2_147_483_647
                        or abs(dx) > 1 or abs(dz) > 1):
                    raise RequestError(400, "Expected a sequence and directions from -1 to 1.")
                player = room.players[token]
                if room.phase == "playing" and sequence > player.sequence:
                    player.sequence, player.dx, player.dz = sequence, dx, dz
                    player.input_until = now + INPUT_LIFETIME
            room.last_seen = now
            return room.snapshot(token)


class MatchHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def reply(self, status, value):
        data = json.dumps(value, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code="-", size="-"):
        pass  # State polling is frequent and the room codes are private to the group.

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"service": "lan-coop"})
        else:
            self.reply(404, {"error": "Unknown endpoint."})

    def do_POST(self):
        try:
            if self.path == "/v1/rooms":
                code, action = None, "create"
            elif route := ROOM_ROUTE.fullmatch(self.path):
                code, action = route.groups()
            else:
                raise RequestError(404, "Unknown endpoint.")
            auth = TOKEN_PATTERN.fullmatch(self.headers.get("Authorization", ""))
            if auth is None:
                raise RequestError(401, "A room token is required.")
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 1024:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
            except (ValueError, UnicodeError) as error:
                raise RequestError(400, "Expected a small JSON object.") from error
            result = self.server.matches.request(action, code, auth[1], body)
        except RequestError as error:
            self.reply(error.status, {"error": str(error)})
        else:
            self.reply(200, result)


class MatchServer(ThreadingHTTPServer):
    def __init__(self, address):
        super().__init__(address, MatchHandler)
        self.matches = Matches()


def simulate(matches, stop):
    deadline = time.monotonic() + TICK_SECONDS
    while not stop.wait(max(0, deadline - time.monotonic())):
        now = time.monotonic()
        matches.advance(now)
        deadline = max(deadline + TICK_SECONDS, now)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=17891)
    args = parser.parse_args()
    with MatchServer((args.bind, args.port)) as server:
        stop = threading.Event()
        tick = threading.Thread(target=simulate, args=(server.matches, stop), daemon=True)
        tick.start()
        print(f"LAN co-op listening on http://{args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            tick.join()


if __name__ == "__main__":
    main()
