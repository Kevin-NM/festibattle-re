"""Isolated two-client lobby with a framed UDP tunnel to the native Android DGS."""

from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from itertools import cycle, islice
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from threading import Lock, Thread
from time import monotonic

HERE = Path(__file__).resolve().parent
ADB = "C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe"


def load(name, filename):
    spec = spec_from_file_location(name, HERE / filename)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    lobby = load("live_lobby", "launch-lan-client-lobby.py")
    original_log = lobby.bootstrap_log

    def sanitized_log(*values, **options):
        if values and isinstance(values[0], str) and "res-header Authorization" in values[0]:
            return
        return original_log(*values, **options)

    lobby.bootstrap_log = sanitized_log
    battle = lobby.app.custom_battle
    base_rule = battle.CANNON_ESCORT_RULE_ID
    available_rules = frozenset(battle.available_room_rules())
    lobby.DEFAULT_ROOM_RULE = base_rule
    probe = load("live_probe", "probe-battle-allocation.py")
    allocator = load("live_allocator", "allocate-live-re-dgs.py")
    from local_room_lobby import RPC_STATUS_OK, SPECTATOR_TEAM, TEAM_LIMITS
    from room_battle_settings import ROOM_TIMES, apply_settings, stage_presets
    presets = battle.fighter_presets()
    config = battle.load_config()
    default_seconds = int(os.environ.get("FESTI_LIVE_GAME_SECONDS", "300"))
    if default_seconds not in ROOM_TIMES[1:]:
        raise ValueError("Unsupported default round duration")
    lobby.DEFAULT_SECONDS = default_seconds
    maps = battle.custom_maps
    archived = battle._capture(maps.CATALOGUE_CAPTURE)["customMatchRuleSummaries"]
    for entry in (*archived, *maps.extra_summaries(archived)):
        rule_id = entry["matchRuleId"]
        if rule_id not in available_rules:
            continue
        match = battle._data_for_rule(rule_id, config)["matchData"]
        rule = match["rule"]
        lobby.SETTINGS_CATALOG[rule_id] = {
            "id": rule_id, "modeId": entry["matchRuleType"],
            "mode": entry["name"], "stage": entry["stage"]["name"],
            "presets": stage_presets(match), "playerLimit": rule["teamCount"] * rule["teamPlayerCount"],
        }
    objective_ai = {2: frozenset(battle.ANTENNA_AI_BY_CHARA), 4: frozenset(battle.CANNON_ESCORT_AI_BY_CHARA)}
    lobby.NPC_RULES = {rule_id: objective_ai.get(entry["modeId"], ()) if config["randomCpuCharacters"] else None
                       for rule_id, entry in lobby.SETTINGS_CATALOG.items()}
    chara_ids = config["cpuCharaIds"]
    if config["randomCpuCharacters"]:
        chara_ids = sorted(map(int, presets))
    else:
        # The fixed list comes from the solo room. Reuse it in order if more seats open up.
        chara_ids = islice(cycle(chara_ids), sum(TEAM_LIMITS.values()))
    lobby.NPC_CHARACTERS = tuple(
        lobby.app.profile_lib._chara_summary({"charaId": chara_id, "userChara": presets[str(chara_id)]["playerChara"]})
        for chara_id in chara_ids
    )
    lobby.NPCS_LOCKED = lambda room: room.id in probe.sequences
    from native_match_protocol import match_info_for_state, spectator_result, validate_native_result
    probe.battle_host = lobby.HOST
    probe.PROBE_WINDOW = 900
    session_file = HERE / "live-re-run/session.json"
    completed_match = None
    cached_result = None
    result_lock = Lock()
    return_match = None
    returned_players = set()
    def match_fixed_data(room):
        fixed = battle._data_for_rule(room.rule, battle.load_config())
        match = fixed["matchData"]
        if match["rule"]["teamCount"] == 2:
            match["rule"]["teamPlayerCount"] = max(room.team_sizes())
        apply_settings(match, room.settings, default_seconds)
        return fixed

    probe.match_fixed_data = match_fixed_data
    human_roster = probe.match_roster

    def match_roster(room, peers):
        roster = human_roster(room, peers)
        config = battle.load_config()
        for npc in room.npcs:
            if npc.team == SPECTATOR_TEAM:
                continue
            chara_id = npc.chara["charaId"]
            player = deepcopy(presets[str(chara_id)])
            player.pop("userIconPath", None)
            player_id = len(roster["players"]) + 1
            player.update(userId=npc.user_id, name=npc.name, team=npc.team,
                          customMatchId=room.id, playerId=player_id, playerType=2, isBroadcasting=False,
                          playerAi={"charaAiId": battle.cpu_ai_id(chara_id, room.rule, config),
                                    "assistAiId": config["assistAiId"]})
            player["playerChara"]["userId"] = npc.user_id
            roster["players"].append(player)
        if lobby.SETTINGS_CATALOG[room.rule]["modeId"] == 5:
            for team, player in enumerate(roster["players"]):
                player["team"] = team
        return roster

    probe.match_roster = match_roster

    def session_id():
        return json.loads(session_file.read_text())["match_id"]

    def current_match_info(entry):
        session = json.loads(session_file.read_text())
        result = subprocess.run([ADB, "-s", "127.0.0.1:16384", "shell",
                    f"cat {session['remote']}/content/match-state.json"],
                    capture_output=True, text=True, timeout=5)
        state = json.loads(result.stdout) if result.returncode == 0 else {}
        payload = match_info_for_state(entry.roster, state, entry.allocation["gameServer"]["battleMatchId"],
                                       session.get("room_code"))
        phase = "final" if state.get("finished") else "matching"
        print(f"[live roster] phase={phase} count={len(payload['players'])}", flush=True)
        return payload

    probe.match_info_payload = current_match_info

    def current_match_result(entry, request, user_id):
        nonlocal cached_result, completed_match
        match_id = entry.allocation["gameServer"]["battleMatchId"]
        with result_lock:
            if cached_result is None or cached_result[0] != match_id:
                session = json.loads(session_file.read_text())
                result = subprocess.run([ADB, "-s", "127.0.0.1:16384", "exec-out", "cat",
                            f"{session['remote']}/content/match-result.msgpack"], capture_output=True, timeout=5)
                try:
                    native = lobby.app.msgpack.unpackb(result.stdout, raw=False, strict_map_key=False)
                except (ValueError, lobby.app.msgpack.UnpackException) as error:
                    raise ValueError("Native result has not been received") from error
                validate_native_result(native, entry.roster, match_id)
                cached_result = (match_id, result.stdout, native)
            if entry.spectator:
                data = spectator_result(cached_result[2])
            else:
                lobby.app.bootstrap.remember_dgs_finish(cached_result[1])
                wire = lobby.app.bootstrap.client_battle_finish_body(match_id, user_id=user_id)
                data = lobby.app.msgpack.unpackb(wire, raw=False, strict_map_key=False)
            completed_match = match_id
        print(f"[live result] native settlement match={match_id} spectator={entry.spectator}", flush=True)
        return data

    probe.match_finish_payload = current_match_result
    # Allow only this lab's authenticated result route through the existing save contexts.
    def with_result_route(original):
        def handle(self, method):
            if self.path.split("?", 1)[0].rstrip("/") != probe.BATTLE_FINISH:
                return original(self, method)
            if self.client_address[0] != lobby.HOST or method != "POST":
                return self.send_error(403, "Test result route unavailable")
            saves = lobby.app.sd.load_state()
            is_main = self.server.room_label == "Test Main HTTPS"
            slot = (lobby.main_test_slot(self.headers, saves) if is_main else
                    lobby.app.device_registry.bound_slot(lobby.GUEST_SERIAL, saves["slots"]))
            if slot is None:
                return self.send_error(403, "Test save is unavailable")
            slot_context = lobby.app.sd.REQUEST_SLOT.set(slot)
            main_context = lobby.MAIN_TEST_REQUEST.set(is_main)
            try:
                return self._handle_request(method, lobby.HOST)
            finally:
                lobby.MAIN_TEST_REQUEST.reset(main_context)
                lobby.app.sd.REQUEST_SLOT.reset(slot_context)
        return handle

    original_guest_handle = lobby.app.GuestAPI._handle
    original_main_handle = lobby.TestMainAPI._handle
    lobby.app.GuestAPI._handle = with_result_route(original_guest_handle)
    lobby.TestMainAPI._handle = with_result_route(original_main_handle)
    if "--resume" in sys.argv[1:]:
        sys.argv.remove("--resume")
        content = HERE / "live-re-run/dgs/content"
        fixed = lobby.app.msgpack.unpackb((content / "match-provision.msgpack").read_bytes(), raw=False)["matchFixedData"]
        roster = lobby.app.msgpack.unpackb((content / "finish-matching.msgpack").read_bytes(), raw=False)
        roster = {key: roster[key] for key in ("players", "teamNameA", "teamNameB")}
        allocation = {"gameServer": {"name": "lan-live-native", "battleMatchId": session_id(),
                      "host": lobby.HOST, "port": probe.DGS_PORT}, "matchFixedData": fixed}
        for player in roster["players"]:
            if player["playerType"] == 1:
                probe.assignments[player["userId"]] = probe.Assignment(monotonic() + 900, allocation, roster)
    needs_restart = bool(probe.assignments)
    restart_future = None
    restart_lock = Lock()
    peers = {}
    endpoints = {}
    peer_lock = Lock()

    def restart_native():
        session = json.loads(session_file.read_text())
        subprocess.run([ADB, "-s", "127.0.0.1:16384", "shell",
                        "touch", session["remote"] + "/content/allocation-hold"],
                       check=True, timeout=5)
        subprocess.run([sys.executable, str(HERE / "restart-live-re-dgs.py")],
                       check=True, timeout=30)

    def schedule_restart():
        nonlocal restart_future
        with restart_lock:
            if restart_future is None:
                restart_future = restart_pool.submit(restart_native)
            return restart_future

    def prepare_allocation(room, room_code, allocation, roster, spectators):
        nonlocal needs_restart, restart_future
        try:
            if needs_restart:
                future = schedule_restart()
                try:
                    future.result()
                finally:
                    with restart_lock:
                        restart_future = None
                with peer_lock:
                    peers.clear()
                    endpoints.clear()
            needs_restart = True
            print("[live allocation] preparing native match at client handoff", flush=True)
            player_count = len(roster["players"])
            if player_count % 2:
                # The local allocation name tells both clients how many slots
                # are occupied in this match, including its one empty seat.
                allocation["gameServer"]["name"] = f"festi-re-{chr(64 + player_count)}"
            allocator.prepare(room_code, room.rule, allocation["gameServer"]["battleMatchId"],
                              allocation["matchFixedData"], roster, spectator_count=len(spectators))
        except subprocess.SubprocessError as error:
            raise ValueError("Native allocation commands failed") from error

    probe.prepare_allocation = prepare_allocation

    def live_rpc(self, t, op, cmd, request_id, body):
        nonlocal return_match
        if cmd not in (4035, 4043):
            return probe.on_rpc(self, t, op, cmd, request_id, body)
        request = lobby.app.msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {}
        with self.lobby.lock:
            room = self.room
            value = request.get(1) if isinstance(request, dict) else None
            error = 1
            if room.members.get(self.account.player_id) is not self:
                error = 7
            elif cmd == 4035:
                if self.account.player_id != room.host:
                    error = 6
                elif (type(value) is int and value in available_rules
                      and (value == room.rule or room.id not in probe.sequences)):
                    self.lobby.change_rule(room, value)
                    error = 0
            elif type(value) is int and self.account.player_id in room.battle_accounts:
                entry = probe.assignments.get(self.account.user["userId"])
                settled = entry is not None and entry.allocation["gameServer"]["battleMatchId"] == completed_match
                if value == 0 and settled and entry.spectator:
                    # The spectator results screen sends a positive vote when it opens.
                    error = 0
                elif value == 1:
                    # The negative vote confirms that this player has left the results.
                    error = 0
                if value == 1 and settled:
                    probe.sequences.pop(room.id, None)
                    if return_match != completed_match:
                        return_match = completed_match
                        returned_players.clear()
                    if room.battle_accounts.keys() - returned_players:
                        returned_players.add(self.account.player_id)
                        if room.battle_accounts.keys() <= returned_players:
                            schedule_restart()
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, lobby.app.msgpack.packb({1: error}))
            if cmd == 4035 and error == 0:
                self.lobby.notify_rule(room)
            print(f"[live lobby] Prizm {cmd} error={error} value={value if type(value) is int else None}",
                  flush=True)

    lobby.RoomSession.on_custom_match_rpc = live_rpc
    lobby.app.RoomAPI._handle_request = probe.on_http
    with ExitStack() as stack:
        restart_pool = stack.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="native-restart"))
        udp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        udp.bind((lobby.HOST, probe.DGS_PORT))
        tunnel = stack.enter_context(socket.create_connection(("127.0.0.1", 17912), timeout=5))
        tunnel.settimeout(None)

        def receive_exact(length):
            data = bytearray()
            while len(data) < length:
                chunk = tunnel.recv(length - len(data))
                if not chunk:
                    raise ConnectionError("Native UDP bridge closed")
                data.extend(chunk)
            return data

        def replies():
            counts = {}
            try:
                while True:
                    peer, length = struct.unpack("!II", receive_exact(8))
                    if not 0 < length <= 65507:
                        raise ValueError("Unexpected bridge response")
                    data = receive_exact(length)
                    with peer_lock:
                        endpoint = endpoints.get(peer)
                        if endpoint is None:
                            continue
                        udp.sendto(data, endpoint)
                    counts[peer] = counts.get(peer, 0) + 1
                    if counts[peer] <= 8:
                        print(f"[live UDP] native -> client {peer} bytes={length} type={data[0]}", flush=True)
            except (OSError, ValueError) as error:
                print(f"[live UDP] replies stopped {type(error).__name__}", flush=True)

        def requests():
            counts = {}
            while True:
                data, endpoint = udp.recvfrom(65535)
                with peer_lock:
                    if endpoint not in peers:
                        if len(peers) >= 8:
                            continue
                        peer = len(peers) + 1
                        peers[endpoint] = peer
                        endpoints[peer] = endpoint
                    peer = peers[endpoint]
                    tunnel.sendall(struct.pack("!II", peer, len(data)) + data)
                counts[peer] = counts.get(peer, 0) + 1
                if counts[peer] <= 8:
                    print(f"[live UDP] client {peer} -> native bytes={len(data)} type={data[0]}", flush=True)

        Thread(target=replies, daemon=True).start()
        Thread(target=requests, daemon=True).start()
        print("Native UDP tunnel connected", flush=True)
        return lobby.main()


if __name__ == "__main__":
    raise SystemExit(main())
