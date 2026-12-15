"""Assign the private room to the waiting native DGS fixture."""

from base64 import b64encode
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPSConnection
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import ssl
import sys
from time import monotonic, sleep, time
from uuid import uuid4
from types import SimpleNamespace

import msgpack

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "server"))
import local_settings  # noqa: E402

context = ssl.create_default_context(cafile=str(ROOT / "server/certs/apica.crt"))
context.check_hostname = False


def room(port):
    with closing(HTTPSConnection(local_settings.GUEST_HOST, port, context=context, timeout=5)) as connection:
        connection.request("POST", "/api/user/login", b"\x80")
        response = connection.getresponse()
        auth = response.getheader("Authorization")
        response.read()
        connection.request("GET", "/api/custom-match/info", headers={"Authorization": auth})
        response = connection.getresponse()
        assert response.status == 200
        return msgpack.unpackb(response.read(), raw=False)["customMatch"]


def prepare(room_code, rule_id, match_id, fixed, roster, *, spectator_count=0, prepare_only=False):
    session_file = HERE / "live-re-run/session.json"
    session = json.loads(session_file.read_text())
    content = HERE / "live-re-run/dgs/content"
    humans = [player for player in roster["players"] if player["playerType"] == 1]
    dummies = [player for player in roster["players"] if player["playerType"] == 2]
    if not 0 <= spectator_count <= 2 or len(humans) + spectator_count != 2 or not roster["players"]:
        raise ValueError("Unexpected participant and spectator counts")
    package = session.get("server_package")
    if spectator_count and package not in ("re.fest.dgs11", "re.fest.dgs12"):
        raise ValueError("Rounds with spectators require the isolated spectator DGS")
    if package == "re.fest.dgs11" and not humans and len(dummies) % 2:
        raise ValueError("Odd NPC-only rosters require re.fest.dgs12")
    rule = fixed["matchData"]["rule"]
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    ticket_id, backfill_id = str(uuid4()), str(uuid4())
    annotations = json.loads((content / "alloc-annotations.json").read_text())
    # The native DGS starts admitting bots after this many human players arrive.
    # Native custom-match initialization requires a ticket even when its player list is empty.
    annotations.update(roomId=match_id, roomCode=room_code, ruleId=str(rule_id),
                       ticketIds=json.dumps([ticket_id]),
                       botMatchPlayerCount=str(len(humans) if dummies else 0),
                       spectatorCount=str(spectator_count))
    (content / "alloc-annotations.json").write_text(json.dumps(annotations), encoding="ascii")
    (content / "fixture-roster.json").write_text(json.dumps({"humans": len(humans), "npcs": len(dummies)}),
                                                encoding="ascii")
    for name, key, value in (
        ("alloc-room", "roomCode", room_code),
        ("alloc-rule", "matchRuleId", rule_id),
        ("alloc-match", "battleMatchId", match_id),
    ):
        (content / f"{name}.msgpack").write_bytes(msgpack.packb(key) + msgpack.packb(value))
    (content / "match-provision.msgpack").write_bytes(msgpack.packb({
        "matchFixedData": fixed, "ruleSwitchSec": None,
    }))

    def extension(value):
        return {"ExtensionJson": {"@type": "type.googleapis.com/google.protobuf.BytesValue",
                                  "value": b64encode(json.dumps(value).encode()).decode("ascii")}}

    ticket_extension = {
        "RuleId": rule_id, "MatchRuleType": rule["matchRuleType"],
        "MaxTeamCount": rule["teamCount"], "MaxTeamPlayerCount": rule["teamPlayerCount"],
        "RoomCode": room_code, "CreatedAt": now,
        "Players": [{"UserId": p["userId"], "CharaId": p["playerChara"]["charaId"]} for p in humans],
    }
    ticket = {
        "id": ticket_id, "create_time": now,
        "assignment": {"connection": "127.0.0.1:7979", "extensions": extension({"BackfillId": backfill_id})},
        "extensions": extension(ticket_extension),
    }
    backfill_extension = {"TicketExtensions": [ticket_extension], "OpenSlots": 0,
                          "ExpireTimestamp": int(time()) + 1800,
                          "TotalPlayerCountTimestamp": {"TotalPlayerCount": len(humans), "Timestamp": int(time())}}
    backfill = {"id": backfill_id, "generation": "1", "extensions": extension(backfill_extension)}
    open_match = content / "open-match"
    (open_match / f"{ticket_id}.json").write_text(json.dumps(ticket), encoding="ascii")
    (open_match / "backfill.txt").write_text(backfill_id, encoding="ascii")
    (open_match / "ack.json").write_text(json.dumps({"backfill": backfill, "tickets": []}), encoding="ascii")
    (open_match / "create.json").write_text(json.dumps(backfill), encoding="ascii")

    for index, player in enumerate(humans):
        (content / f"alloc-player-{index}.msgpack").write_bytes(
            msgpack.packb("userId") + msgpack.packb(player["userId"]))
        waiting_player = {key: value for key, value in player.items() if key != "team"}
        (content / f"joined-{index}.msgpack").write_bytes(
            msgpack.packb({"player": waiting_player, "ticketId": ticket_id}))
    (content / "dummy-players.msgpack").write_bytes(
        msgpack.packb({"players": [{key: value for key, value in player.items() if key != "team"}
                                  for player in dummies]}))
    (content / "finish-matching.msgpack").write_bytes(
        msgpack.packb(dict(roster, liveUserIds=[], liveVoteBattleEventNo=None, nicePlaySettings=[])))

    spec = spec_from_file_location("fixture", HERE / "test-dgs-guest-loopback.py")
    fixture = module_from_spec(spec)
    spec.loader.exec_module(fixture)
    fixture.DEVICE = "127.0.0.1:16384"
    remote = session["remote"]
    if package in ("re.fest.dgs10", "re.fest.dgs11", "re.fest.dgs12"):
        # Write the requested participant count before Agones releases the round.
        # ASCII B through L encode roster size. The next byte flags NPC-only
        # rounds on dgs12. The older dgs11 used S in place of the size.
        count_code = chr(ord("A") - 1 + len(roster["players"]))
        if not humans:
            count_code = count_code + "S" if package == "re.fest.dgs12" else "S"
        fixture.shell(f"run-as {package} sh -c "
                      f"'umask 077; printf %s {count_code} > files/room-size.new && "
                      "mv files/room-size.new files/room-size'")
    files = ("alloc-annotations.json", "fixture-roster.json", "alloc-match.msgpack", "alloc-room.msgpack", "alloc-rule.msgpack",
             "match-provision.msgpack", f"open-match/{ticket_id}.json", "open-match/backfill.txt",
             "open-match/ack.json", "open-match/create.json", "dummy-players.msgpack", "finish-matching.msgpack")
    files += tuple(f"{prefix}-{index}.msgpack" for index in range(len(humans))
                   for prefix in ("alloc-player", "joined"))
    for filename in files:
        fixture.adb("push", str(content / filename), f"{remote}/content/{filename}")
    if prepare_only:
        print("Real room and player responses prepared", flush=True)
        return
    fixture.shell(f"rm -f {remote}/content/allocation-hold")
    deadline = monotonic() + 60
    while monotonic() < deadline:
        if fixture.shell(f"test -f {remote}/content/match-ready.txt && echo ready || true") == "ready":
            session.update(match_id=match_id, room_code=room_code, ready=True)
            session_file.write_text(json.dumps(session), encoding="ascii")
            print(f"Native DGS ready: humans={len(humans)} NPCs={len(dummies)} spectators={spectator_count}", flush=True)
            return
        sleep(1)
    raise ValueError("Native match readiness timed out")


def main():
    host, guest = room(4446), room(4447)
    if host != guest or not host or len(host["players"]) != 2:
        raise SystemExit("Both clients must be in the same two-player room")
    spec = spec_from_file_location("roster_probe", HERE / "probe-battle-allocation.py")
    probe = module_from_spec(spec)
    spec.loader.exec_module(probe)
    rule_id = probe.app.custom_battle.CANNON_ESCORT_RULE_ID
    fixed = probe.match_fixed_data(SimpleNamespace(rule=rule_id))
    rule = fixed["matchData"]["rule"]
    rule.update(teamPlayerCount=1, gameTime=int(os.environ.get("FESTI_LIVE_GAME_SECONDS", "300")))
    players = sorted(host["players"], key=lambda player: not player["isLeader"])
    peers = [SimpleNamespace(team=index, account=SimpleNamespace(user=player["user"],
                        profile={"chara": player["chara"]})) for index, player in enumerate(players)]
    roster = probe.match_roster(SimpleNamespace(id=host["customMatchId"]), peers)
    prepare(host["customMatchCode"], rule_id, str(uuid4()), fixed, roster,
            prepare_only=sys.argv[1:] == ["--prepare-only"])


if __name__ == "__main__":
    main()
