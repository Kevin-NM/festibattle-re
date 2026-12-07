"""Shared LAN lobby for the local Festibattle RE services."""

import json
import random
import secrets
import socket
import struct
import sys
import time
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from queue import SimpleQueue
from threading import Lock, RLock, Thread
from uuid import uuid4

import msgpack

from room_battle_settings import BattleSettings, ROOM_TIMES, STANDARD

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from prizm_server import FrameReader, PrizmSession, RPC_STATUS_OK, log


CREATE = "/api/custom-match/create"
LOOKUP = "/api/custom-match/input-code"
INFO = "/api/custom-match/info"
RECONNECT = "/api/custom-match/reconnect-prizm-room"
NPCS = "/api/custom-match/npcs"
BATTLE_SETTINGS = "/api/custom-match/battle-settings"
TICKET_TTL = 90
ROOM_CAPACITY = 12
WRITER_DRAIN_SECONDS = 5
TEAM_CAPACITY = ROOM_CAPACITY // 2
SPECTATOR_TEAM = 100
TEAM_LIMITS = {0: TEAM_CAPACITY, 1: TEAM_CAPACITY, SPECTATOR_TEAM: 4}
NPC_PLAYER_ID_BASE = 2_000_000_000
JOIN_CREATED = 4001
JOIN_BY_CODE = 4002
JOIN_AFTER_BATTLE = 4006
PLAYER_JOINED = 4007
LEAVE = 4011
PLAYER_LEFT = 4012
RULE_CHANGED = 4036
CHANGE_TEAMS = 4037
TEAMS_CHANGED = 4038
CHANGE_READY = 4041
READY_CHANGED = 4042


@dataclass(frozen=True)
class Account:
    player_id: int
    profile: dict

    @property
    def user(self):
        return self.profile["user"]


def room_entry(player_id, user_id, team, ready):
    return {1: {1: player_id, 2: user_id}, 2: team, 3: ready, 4: False}


def send_member_notification(peers, command, entry, name=None):
    data = {1: entry}
    if name is not None:
        data[2] = name
    body = msgpack.packb(data)
    for peer in peers:
        try:
            peer.send_notification(401, command, body)
        except OSError:
            continue


@dataclass(frozen=True)
class RoomNpc:
    player_id: int
    user_id: str
    name: str
    team: int
    chara: dict

    def entry(self):
        return room_entry(self.player_id, self.user_id, self.team, True)

    def profile(self):
        return {
            "user": {
                "userId": self.user_id, "name": self.name, "comment": "", "level": 1,
                "playerCharaId": self.chara["charaId"], "subEmblemIds": [],
                "relationshipStatus": {"friend": 0, "follow": 0, "block": 0},
                "onlineStatus": {"isOnline": True},
            },
            "chara": self.chara,
            "isLeader": False,
        }


@dataclass
class Room:
    host: int
    rule: int
    id: str = field(default_factory=lambda: str(uuid4()))
    expires: float = field(default_factory=lambda: time.monotonic() + TICKET_TTL)
    members: dict = field(default_factory=dict)
    tickets: dict = field(default_factory=dict)
    battle_accounts: dict = field(default_factory=dict)
    battle_teams: dict = field(default_factory=dict)
    npcs: list[RoomNpc] = field(default_factory=list)
    next_npc_id: int = 0
    settings: BattleSettings = field(default_factory=BattleSettings)
    settings_revision: int = 0

    def team_sizes(self, *, rejoining=None):
        sizes = [0, 0]
        teams = self.battle_teams | {pid: peer.team for pid, peer in self.members.items()}
        for player_id, team in teams.items():
            if player_id != rejoining and team != SPECTATOR_TEAM:
                sizes[team] += 1
        for npc in self.npcs:
            if npc.team != SPECTATOR_TEAM:
                sizes[npc.team] += 1
        return sizes

    def entries(self):
        return [peer._entry() for peer in self.members.values()] + [npc.entry() for npc in self.npcs]

    def change_teams(self, request, participant_limit=ROOM_CAPACITY):
        """Apply the native editor's lists of moved players as one update."""
        teams = {pid: peer.team for pid, peer in self.members.items()}
        teams.update((npc.player_id, npc.team) for npc in self.npcs)
        moves = {}
        for team, key in ((0, 1), (1, 2), (SPECTATOR_TEAM, 3)):
            players = request.get(key, [])
            if not isinstance(players, list) or len(players) > TEAM_LIMITS[team]:
                return 8, False
            for player in players:
                if type(player) is not int or player not in teams or player in moves:
                    return 8, False
                moves[player] = team
        teams.update(moves)
        assigned = list(teams.values())
        if (len(assigned) - assigned.count(SPECTATOR_TEAM) > participant_limit
                or any(assigned.count(team) > limit for team, limit in TEAM_LIMITS.items())):
            return 8, False
        changed = False
        for pid, peer in self.members.items():
            team = teams[pid]
            if peer.team != team:
                peer.team = team
                peer.is_battle_ready = False
                if pid in self.battle_teams:
                    self.battle_teams[pid] = team
                changed = True
        for index, npc in enumerate(self.npcs):
            if teams[npc.player_id] != npc.team:
                self.npcs[index] = replace(npc, team=teams[npc.player_id])
                changed = True
        return 0, changed


class Lobby:
    def __init__(self, rule):
        self.rule = rule
        self.rooms = {}
        self.guest_ids = {}
        self.lock = RLock()
        self.npc_rules = {}
        self.npc_characters = ()
        self.npcs_locked = lambda room: False
        self.settings_catalog = {}
        self.default_seconds = 300

    def account(self, profile, guest, main_player_id):
        if not guest:
            return Account(main_player_id, profile)
        with self.lock:
            user_id = profile["user"]["userId"]
            player_id = self.guest_ids.setdefault(user_id, main_player_id + 1 + len(self.guest_ids))
            return Account(player_id, profile)

    def _ticket(self, room, account, tcp_address, udp_address):
        token = secrets.token_urlsafe(32)
        room.tickets[account.player_id] = (token, time.monotonic() + TICKET_TTL, account)
        return {"roomId": room.id, "tcpToken": token, "udpToken": token,
                "tcpAddress": tcp_address, "udpAddress": udp_address}

    def begin_battle(self, room):
        """Reserve the real participants while their Prizm sockets leave for DGS."""
        with self.lock:
            room.battle_accounts = {pid: peer.account for pid, peer in room.members.items()}
            room.battle_teams = {pid: peer.team for pid, peer in room.members.items()}
            room.expires = time.monotonic() + 900

    def _characters_to_add(self, room, count):
        current = len(room.npcs)
        objective_characters = self.npc_rules.get(room.rule)
        if count <= current or objective_characters is None:
            return self.npc_characters[current:count]

        occupied = {npc.chara["charaId"] for npc in room.npcs}
        objective, support = [], []
        for chara in self.npc_characters:
            chara_id = chara["charaId"]
            if chara_id not in occupied:
                pool = objective if chara_id in objective_characters else support
                pool.append(chara)
        random.shuffle(objective)
        random.shuffle(support)
        return (objective + support)[:count - current]

    def participant_limit(self, rule_id):
        return self.settings_catalog.get(rule_id, {}).get("playerLimit", ROOM_CAPACITY)

    def npc_capacity(self, room, rule_id=None):
        rule_id = room.rule if rule_id is None else rule_id
        if rule_id not in self.npc_rules:
            return 0
        active = sum(room.team_sizes())
        if rule_id != room.rule:
            active -= sum(npc.team != SPECTATOR_TEAM for npc in room.npcs)
            return min(len(self.npc_characters), max(0, self.participant_limit(rule_id) - active))
        vacant_team_slots = self.participant_limit(rule_id) - active
        return min(len(self.npc_characters), len(room.npcs) + vacant_team_slots)

    def set_npc_count(self, room, count):
        """Change the roster with the lobby lock held, then notify all real clients."""
        if count == len(room.npcs):
            return
        sizes = room.team_sizes()
        joined = []
        for index, chara in enumerate(self._characters_to_add(room, count), start=len(room.npcs)):
            team = int(sizes[1] < sizes[0])
            npc_id = room.next_npc_id
            room.next_npc_id += 1
            npc = RoomNpc(NPC_PLAYER_ID_BASE + npc_id, f"re-npc-{room.id}-{npc_id}",
                          f"NPC {index + 1}", team, chara)
            joined.append(npc)
            sizes[team] += 1
        left = room.npcs[count:]
        room.npcs[count:] = []
        room.npcs.extend(joined)
        room.settings_revision += 1
        for npc in reversed(left):
            send_member_notification(room.members.values(), PLAYER_LEFT, npc.entry(), npc.name)
        for npc in joined:
            send_member_notification(room.members.values(), PLAYER_JOINED, npc.entry(), npc.name)

    def change_rule(self, room, rule_id):
        """Use the same room update for the native rule picker and settings screen."""
        if rule_id != room.rule:
            self.set_npc_count(room, 0)
            room.rule = rule_id
            room.settings = replace(room.settings, stage_preset=STANDARD)
            room.settings_revision += 1

    def notify_rule(self, room):
        wire = msgpack.packb({1: room.rule})
        for peer in tuple(room.members.values()):
            try:
                peer.send_notification(401, RULE_CHANGED, wire)
            except OSError:
                continue

    def battle_settings(self, room, account, body):
        if room is None or room.rule not in self.settings_catalog or account.player_id not in room.members:
            return 404, {}
        host = account.player_id == room.host
        editable = host and not self.npcs_locked(room)
        if body:
            if not host:
                return 403, {}
            revision = body.get("revision")
            if (not editable or body.get("roomId") != room.id or type(revision) is not int
                    or revision != room.settings_revision):
                return 409, {}
            rule_id = body.get("ruleId")
            seconds = body.get("seconds")
            preset = body.get("stagePreset")
            count = body.get("npcCount")
            if (type(rule_id) is not int or rule_id not in self.settings_catalog
                    or type(seconds) is not int or seconds not in ROOM_TIMES
                    or preset not in self.settings_catalog[rule_id]["presets"]):
                return 400, {}
            changed_rule = rule_id != room.rule
            capacity = self.npc_capacity(room, rule_id)
            if "npcCount" in body and (rule_id not in self.npc_rules
                                      or type(count) is not int or not 0 <= count <= capacity):
                return 400, {}
            self.change_rule(room, rule_id)
            settings = BattleSettings(seconds, preset)
            if settings != room.settings:
                room.settings = settings
                room.settings_revision += 1
            if count is not None:
                self.set_npc_count(room, count)
            if changed_rule:
                self.notify_rule(room)
        return 200, {
            "roomId": room.id, "revision": room.settings_revision, "editable": editable,
            "ruleId": room.rule, "defaultRuleId": self.rule,
            "rules": [dict(rule, npcMax=self.npc_capacity(room, rule_id) if rule_id in self.npc_rules else -1)
                      for rule_id, rule in self.settings_catalog.items()],
            "seconds": room.settings.seconds, "defaultSeconds": self.default_seconds, "times": ROOM_TIMES,
            "stagePreset": room.settings.stage_preset,
            "npcRuleId": room.rule if room.rule in self.npc_rules else None,
            "npcCount": len(room.npcs), "npcMax": self.npc_capacity(room),
        }

    def request(self, path, account, body, tcp_address, udp_address):
        with self.lock:
            for code, room in list(self.rooms.items()):
                if not room.members and room.expires <= time.monotonic():
                    del self.rooms[code]
            mine = next(((code, room) for code, room in self.rooms.items()
                         if account.player_id == room.host or account.player_id in room.members
                         or account.player_id in room.battle_accounts), None)
            if path == BATTLE_SETTINGS:
                return self.battle_settings(mine[1] if mine else None, account, body)
            if path == NPCS:
                if not mine:
                    return 404, {}
                room = mine[1]
                active = account.player_id in room.members and room.rule in self.npc_rules
                if not active:
                    return 404, {}
                host = account.player_id == room.host
                editable = host and not self.npcs_locked(room)
                max_count = self.npc_capacity(room)
                if body:
                    if not host:
                        return 403, {}
                    if body.get("roomId") != room.id or not editable:
                        return 409, {}
                    count = body.get("count")
                    if type(count) is not int or not 0 <= count <= max_count:
                        return 400, {}
                    self.set_npc_count(room, count)
                    max_count = self.npc_capacity(room)
                return 200, {"roomId": room.id, "count": len(room.npcs),
                             "maxCount": max_count, "editable": editable}
            if path == RECONNECT:
                if not mine or account.player_id not in mine[1].battle_accounts:
                    return 404, {}
                room = mine[1]
                failed = body.get("connectionFailedRoomId")
                if failed and failed != room.id:
                    return 404, {}
                return 200, {"prizmRoom": self._ticket(room, account, tcp_address, udp_address),
                             "retryInterval": 1, "maxRetryCount": 3}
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
                return 200, {"prizmRoom": self._ticket(room, account, tcp_address, udp_address),
                             "retryInterval": 1, "maxRetryCount": 3}
            if path == INFO:
                if not mine:
                    return 200, {}
                code, room = mine
                players = [dict(peer.account.profile, isLeader=pid == room.host)
                           for pid, peer in room.members.items()]
                players.extend(npc.profile() for npc in room.npcs)
                host = room.members.get(room.host)
                host_name = host.account.user["name"] if host else account.user["name"]
                return 200, {"customMatch": {"customMatchId": room.id, "customMatchCode": code,
                                             "customMatchName": f"{host_name}のルーム",
                                             "minPlayerCount": 2, "players": players}}
            code = body.get("code")
            if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdecimal():
                return 400, {}
            room = self.rooms.get(code)
            if not room or room.host not in room.members:
                return 200, {}
            if mine or room.battle_accounts or sum(room.team_sizes()) >= ROOM_CAPACITY:
                return 409, {}
            return 200, {"prizmRoom": self._ticket(room, account, tcp_address, udp_address)}

    def consume(self, token):
        with self.lock:
            now = time.monotonic()
            for code, room in self.rooms.items():
                if not room.members and room.expires <= now:
                    continue
                for player_id, (issued, deadline, account) in room.tickets.items():
                    if deadline > now and secrets.compare_digest(issued, token):
                        del room.tickets[player_id]
                        return code, room, account
        return None


def http_handler(lobby, accounts, tcp_address, udp_address):
    class RoomHttpHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?", 1)[0] not in (INFO, RECONNECT):
                self.send_error(404)
                return
            self.do_POST()

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if path not in (CREATE, LOOKUP, INFO, RECONNECT):
                self.send_error(404)
                return
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            account = accounts.get(token) if scheme.lower() == "bearer" else None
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
            self._reply(*lobby.request(path, account, body, tcp_address, udp_address))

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
        self.outgoing = SimpleQueue()
        self.writer = None

    def send(self, t, op, payload, ack=None):
        """Send now before the handshake; afterwards queue for this session's writer.

        Lobby code sends while holding `lobby.lock`.  Queueing keeps one slow
        or stalled client (30 s socket timeout) from holding that lock and
        stalling every other player and the room HTTP API, while the single
        writer still delivers each client's frames in order.
        """
        if self.writer is None:
            with self.send_lock:
                super().send(t, op, payload, ack)
        else:
            self.outgoing.put((t, op, payload, ack))

    def start_writer(self):
        self.writer = Thread(target=self._write_loop, name=f"prizm-writer-{self.session_id[:8]}",
                             daemon=True)
        self.writer.start()

    def _write_loop(self):
        while (frame := self.outgoing.get()) is not None:
            try:
                with self.send_lock:
                    PrizmSession.send(self, *frame)
            except OSError:
                try:
                    self.sock.shutdown(socket.SHUT_RDWR)  # ends the reader as well
                except OSError:
                    pass
                return

    def stop_writer(self, timeout=WRITER_DRAIN_SECONDS):
        """Let queued frames (e.g. the LEAVE reply) go out before the socket closes."""
        if self.writer is not None:
            self.outgoing.put(None)
            self.writer.join(timeout)

    def _hello(self, payload):
        if len(payload) < 6:
            return False
        length = struct.unpack_from("<H", payload, 4)[0]
        # The native client may append its timestamp after the ticket.
        if len(payload) - 6 - length not in (0, 8):
            return False
        ticket = payload[6:6 + length]
        if not ticket.isascii():
            return False
        admitted = self.lobby.consume(ticket.decode("ascii"))
        if admitted is None:
            return False
        self.code, self.room, self.account = admitted
        token = json.dumps({"session_id": self.session_id, "player_id": self.account.player_id,
                            "encryption": False, "mac_key": "", "aes_key": "", "iv": "",
                            "fallback": 0, "last_received": -1}).encode()
        self.send(1, 3, b"\0" + struct.pack("<H", len(token)) + token + b"\0\0")
        return True

    def on_fallback_request(self, t, payload):
        token = json.dumps({"session_id": self.session_id, "player_id": self.account.player_id}).encode()
        self.send(t, 9, b"\0" + struct.pack("<H", len(token)) + token + b"\0\0")

    def _entry(self):
        return room_entry(self.account.player_id, self.account.user["userId"], self.team, self.is_battle_ready)

    def _notify(self, peers, command):
        name = self.account.user["name"] if command in (PLAYER_JOINED, PLAYER_LEFT) else None
        send_member_notification(peers, command, self._entry(), name)

    def _join(self, cmd, request):
        room, player = self.room, self.account.player_id
        peers = tuple(room.members.values())
        if self.lobby.rooms.get(self.code) is not room or (not peers and room.expires <= time.monotonic()):
            return {3: 5}, ()
        if cmd == JOIN_CREATED and room.host != player:
            return {3: 6}, ()
        if cmd == JOIN_AFTER_BATTLE and player not in room.battle_accounts:
            return {3: 7}, ()
        if cmd == JOIN_BY_CODE and (request.get(2) != self.code or room.host not in room.members):
            return {3: 1}, ()
        if room.members.get(player) is self:
            peers = ()
        elif player in room.members or any(player in r.members for r in self.lobby.rooms.values()):
            return {3: 12}, ()
        else:
            sizes = room.team_sizes(rejoining=player if cmd == JOIN_AFTER_BATTLE else None)
            self.team = (room.battle_teams[player] if cmd == JOIN_AFTER_BATTLE
                         else int(sizes[1] < sizes[0]))
            if self.team != SPECTATOR_TEAM and (sizes[self.team] >= TEAM_CAPACITY
                    or sum(sizes) >= self.lobby.participant_limit(room.rule)):
                return {3: 14}, ()
            room.members[player] = self
        return {1: room.entries(),
                2: {1: True, 2: room.rule}, 3: 0, 4: True}, peers

    def _leave(self, explicit=False):
        if self.account is None:
            return
        with self.lobby.lock:
            room, player = self.room, self.account.player_id
            if room.members.get(player) is not self:
                return
            del room.members[player]
            if room.battle_accounts and not explicit:
                return
            room.battle_accounts.pop(player, None)
            room.battle_teams.pop(player, None)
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
            notification = None
            teams_changed = False
            if cmd in (JOIN_CREATED, JOIN_BY_CODE, JOIN_AFTER_BATTLE):
                response, peers = self._join(cmd, request)
                notification = PLAYER_JOINED
                log(f"Lobby RPC {cmd} error={response[3]} members={len(self.room.members)}")
            elif cmd == LEAVE:
                self._leave(explicit=True)
                response = {1: 0}
            elif cmd == CHANGE_TEAMS:
                room = self.room
                if room.members.get(self.account.player_id) is not self:
                    error = 7
                elif self.account.player_id != room.host:
                    error = 6
                elif self.lobby.npcs_locked(room) or room.battle_teams.keys() - room.members.keys():
                    error = 12
                else:
                    error, teams_changed = room.change_teams(request, self.lobby.participant_limit(room.rule))
                response = {1: error}
                log(f"Lobby RPC {cmd} error={error} changed={teams_changed}")
            elif cmd == CHANGE_READY:
                ready = request.get(1, False)
                if self.room.members.get(self.account.player_id) is not self:
                    response = {1: 7}
                elif not isinstance(ready, bool):
                    response = {1: 1}
                else:
                    response = {1: 0}
                    if ready != self.is_battle_ready:
                        self.is_battle_ready = ready
                        peers = tuple(self.room.members.values())
                        notification = READY_CHANGED
                        log(f"Lobby RPC {cmd} error=0 ready={ready} members={len(peers)}")
            else:
                # The lobby has no battle allocation or gameplay simulation.
                response = {1: 1}
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, msgpack.packb(response))
            if teams_changed:
                wire = msgpack.packb({1: self.room.entries()})
                for peer in self.room.members.values():
                    try:
                        peer.send_notification(401, TEAMS_CHANGED, wire)
                    except OSError:
                        continue
            elif peers:
                self._notify(peers, notification)

    def run(self):
        reader = FrameReader(self.sock)
        try:
            t, op, _, _, payload = reader.read_frame()
            if (t, op) != (1, 2) or not self._hello(payload):
                return
            self.start_writer()
            while True:
                t, op, seq, ack, payload = reader.read_frame()
                if seq is not None:
                    self.last_client_seq = seq
                if op == 1:
                    self.on_ping(t, payload, seq, ack)
                elif op == 8:
                    self.on_fallback_request(t, payload)
                elif op in (7, 10):
                    self.on_user_message(t, op, payload)
                elif op == 11:
                    return
        except (EOFError, OSError, ValueError):
            pass
        finally:
            self._leave()
            self.stop_writer()
            self.sock.close()
