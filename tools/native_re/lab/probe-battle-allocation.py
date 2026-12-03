"""Observe the two-player Prizm to DGS handoff on disposable LAN endpoints."""

from copy import deepcopy
import hmac
from pathlib import Path
import socket
import sys
from threading import Thread
from time import monotonic
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import lan_room_server as app
from local_room_lobby import INFO, RPC_STATUS_OK, RoomSession


DGS_INFO = "/api/match/dgs-info"
MATCH_INFO = "/api/match/info"
BATTLE_FINISH = "/api/match/battle-finish"
START_SEQUENCE = 4051
SEQUENCE_STARTED = 4052
START_MATCHING = 4053
MATCHING_STARTED = 4055
DGS_PORT = 17910
PROBE_WINDOW = 180

original_rpc = RoomSession.on_custom_match_rpc
original_http = app.RoomAPI._handle_request
sequences = {}
assignments = {}
battle_host = None


def match_info_payload(entry):
    return entry[2]


def match_finish_payload(entry, request, user_id):
    raise ValueError("Native match result is unavailable")


def match_fixed_data(room):
    return app.custom_battle._data_for_rule(room.rule, app.custom_battle.load_config())


def prepare_allocation(room, room_code, allocation, roster):
    pass


def match_roster(room, peers):
    presets = app.custom_battle.fighter_presets()
    players = []
    for peer in sorted(peers, key=lambda member: member.team):
        account = peer.account
        chara = account.profile.get("chara") or {}
        preset = presets.get(str(chara.get("charaId")))
        if not preset or not preset.get("battleParam"):
            raise ValueError("The room hero has no complete battle preset")
        user = account.user
        player_chara = deepcopy(preset["playerChara"])
        player_chara["userId"] = user["userId"]
        for source, target in (("skinId", "equipSkinId"), ("skinColorId", "equipSkinColorId"),
                               ("accessories", "equipAccessoryInfo")):
            if chara.get(source) is not None:
                player_chara[target] = deepcopy(chara[source])
        players.append({
            "userId": user["userId"], "name": user["name"], "team": peer.team,
            "customMatchId": room.id, "playerId": len(players) + 1, "playerType": 1,
            "isBroadcasting": False, "playerChara": player_chara,
            "battleParam": deepcopy(preset["battleParam"]),
            "chatTexts": deepcopy(preset.get("chatTexts")),
        })
    if len({player["userId"] for player in players}) != 2:
        raise ValueError("Both players must use different saves")
    return {"players": players, "teamNameA": "Team A", "teamNameB": "Team B"}


def on_rpc(self, t, op, cmd, request_id, body):
    if cmd not in (START_SEQUENCE, START_MATCHING):
        return original_rpc(self, t, op, cmd, request_id, body)
    request = app.msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {}
    room = self.room
    role = "leader" if self.account.player_id == room.host else "member"
    with self.lobby.lock:
        now = monotonic()
        for room_id, (deadline, _, _) in tuple(sequences.items()):
            if deadline <= now:
                del sequences[room_id]
        for player, (deadline, _, _) in tuple(assignments.items()):
            if deadline <= now:
                del assignments[player]

        def reply(error):
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, app.msgpack.packb({1: error}))
            print(f"[battle probe] Prizm {cmd} {role} error={error}", flush=True)

        peers = tuple(room.members.values())
        if self not in peers:
            return reply(7)
        if cmd == START_SEQUENCE:
            if role != "leader":
                return reply(6)
            sizes = room.team_sizes()
            # The current client warmup supports at most one open battle seat.
            if (len(peers) != 2 or any(peer.team not in (0, 1) for peer in peers)
                    or not all(sizes) or max(sizes) - min(sizes) > 1):
                return reply(8)
            if any(peer is not self and not peer.is_battle_ready for peer in peers):
                return reply(9)
            if not isinstance(request, dict) or request.get(1) != room.rule:
                return reply(10)
            if room.id in sequences:
                return reply(0)
            sequences[room.id] = (now + PROBE_WINDOW, peers, None)
            reply(0)
            for peer in peers:
                peer.send_notification(401, SEQUENCE_STARTED, app.msgpack.packb({1: room.rule}))
            print("[battle probe] Prizm 4052 sent to both participants", flush=True)
            return

        sequence = sequences.get(room.id)
        if request != {} or not sequence or sequence[1] != peers:
            return reply(1)
        deadline, _, allocation = sequence
        if allocation is not None:
            return reply(0)
        try:
            roster = match_roster(room, peers)
            allocation = {
                "gameServer": {"name": "lan-allocation-probe", "battleMatchId": str(uuid4()),
                               "host": battle_host, "port": DGS_PORT},
                "matchFixedData": match_fixed_data(room),
            }
            prepare_allocation(room, self.code, allocation, roster)
        except (OSError, ValueError) as error:
            print(f"[battle probe] Allocation failed: {error}", flush=True)
            sequences.pop(room.id, None)
            return reply(1)
        for peer in peers:
            assignments[peer.account.user["userId"]] = (deadline, allocation, roster)
        self.lobby.begin_battle(room)
        sequences[room.id] = (deadline, peers, allocation)
        # The notification can make the other player close its Prizm connection.
        for peer in peers:
            if peer is not self:
                peer.send_notification(401, MATCHING_STARTED, app.msgpack.packb({}))
        reply(0)
        print("[battle probe] Prizm 4055 sent to the other participant", flush=True)


def on_http(self, method, advertised_host):
    path = self.path.split("?", 1)[0].rstrip("/")
    if path not in (DGS_INFO, MATCH_INFO, BATTLE_FINISH):
        return original_http(self, method, advertised_host)
    # Reuse the lobby's authentication and save mapping in this isolated service.
    _, headers = app.bootstrap.response_for("/api/user/login", advertised_host)
    auth = self.headers.get("Authorization", "")
    if not auth.isascii() or not hmac.compare_digest(headers["Authorization"], auth):
        self.close_connection = True
        return self._write_msgpack(method, 401, {})
    try:
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= 1024 or method not in ("GET", "POST"):
            raise ValueError("Invalid request size or method")
        request = app.msgpack.unpackb(self.rfile.read(length), raw=False) if length else {}
        if not isinstance(request, dict):
            raise ValueError("Expected MessagePack object")
    except (ValueError, app.msgpack.UnpackException):
        self.close_connection = True
        return self._write_msgpack(method, 400, {})
    wire, _ = app.bootstrap.response_for(INFO, advertised_host)
    profile, = app.msgpack.unpackb(wire, raw=False)["customMatch"]["players"]
    guest = app.sd.REQUEST_SLOT.get() is not None
    label = ("Main" if self.server.room_label == "Test Main HTTPS"
             else "Guest" if guest else "Main")
    with self.server.room_lobby.lock:
        entry = assignments.get(profile["user"]["userId"])
        if entry and entry[0] <= monotonic():
            entry = None
    allocation = entry[1] if entry else None
    print(f"[battle probe] {label} {method} {path} allocation={allocation is not None}", flush=True)
    if path in (MATCH_INFO, BATTLE_FINISH):
        if method != "POST":
            return self._write_msgpack(method, 405, {})
        match_id = request.get("battleMatchId")
        if not isinstance(match_id, str) or not match_id:
            return self._write_msgpack(method, 400, {})
        if not entry or match_id != allocation["gameServer"]["battleMatchId"]:
            return self._write_msgpack(method, 404, {})
        if path == BATTLE_FINISH:
            try:
                data = match_finish_payload(entry, request, profile["user"]["userId"])
            except ValueError as error:
                print(f"[live result] rejected {error}", flush=True)
                return self._write_msgpack(method, 409, {})
            return self._write_msgpack(method, 200, data)
        return self._write_msgpack(method, 200, match_info_payload(entry))
    return self._write_msgpack(method, 200, allocation)


def observe_udp(sock):
    clients = set()
    while True:
        wire, endpoint = sock.recvfrom(65535)
        client_hello = len(wire) >= 14 and wire[0] == 22 and wire[13] == 1
        if client_hello:
            clients.add(endpoint)
        print(f"[battle probe] UDP bytes={len(wire)} dtls_client_hello={client_hello} "
              f"distinct_clients={len(clients)}", flush=True)


def log_bootstrap(*values, **kwargs):
    if values and isinstance(values[0], str) and values[0].startswith(("    ", "  body")):
        return
    print(*values, **kwargs)


def main():
    global battle_host
    required = {"--main-https": "4446", "--guest-https": "4447", "--main-prizm": "17889",
                "--guest-prizm": "17890", "--guest-artwork-port": "4481"}
    if len(sys.argv) != 1:
        raise SystemExit("This probe only runs on its isolated ports and snapshot.")
    battle_host = "192.168.1.114"
    snapshot = Path(__file__).with_name("battle-allocation-state")
    sys.argv.extend(["--guest-host", battle_host, "--state", str(snapshot),
                     "--guest-prizm-cert", "dgs/certs/prizm_lan.crt"])
    for name, port in required.items():
        sys.argv.extend((name, port))
    RoomSession.on_custom_match_rpc = on_rpc
    app.RoomAPI._handle_request = on_http
    app.bootstrap.print = log_bootstrap
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((battle_host, DGS_PORT))
        Thread(target=observe_udp, args=(sock,), daemon=True).start()
        return app.main()


if __name__ == "__main__":
    raise SystemExit(main())
