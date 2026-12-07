"""Profile history for each local save, backed by completed custom battles."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

import msgpack

import friend_lib
import savedata_lib as sd


ROUTE = "/api/user/match-history"
CUSTOM = 3
HISTORY_LIMIT = 50
WIN, LOSE, DRAW, PERFECT_WIN = 1, 2, 3, 4
TEAM_SCORE_FIELDS = {
    2: ("territorySuppressionResult", "progressCountA", "progressCountB"),
    3: ("battleRoyaleResult", "restPlayerCountA", "restPlayerCountB"),
    4: ("tankEscortResult", "progressCountA", "progressCountB"),
}


@dataclass
class LocalMatch:
    start_key: tuple
    match_id: str
    owner: str
    rule: int
    stage: dict
    user_id: str
    player_id: int
    team: int
    skin: int
    slot_id: str | None = None
    chara_id: int | None = None

    @classmethod
    def start(cls, pending, slot, match, human):
        return cls((pending["sessionId"], pending["expiresAt"]), str(uuid4()),
                   friend_lib.public_id(slot), match["rule"]["matchRuleType"],
                   match["stageSetting"]["stage"], human["userId"], human["playerId"],
                   human["team"], human["playerChara"]["equipSkinId"],
                   slot["id"], human["playerChara"]["charaId"])


def _database_path():
    return Path(sd.STATE_PATH).with_name("match_history.sqlite3")


@contextmanager
def _connect():
    with closing(sqlite3.connect(_database_path())) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY, local_match TEXT UNIQUE NOT NULL,
            match_id TEXT UNIQUE NOT NULL, owner TEXT NOT NULL,
            won INTEGER NOT NULL, summary TEXT NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS match_owner ON matches(owner, id)")
        yield db


def _team_scores(rule, match):
    if rule == 1:
        result = match["runeHuntResult"]
        return result["teamInfoA"]["runeCount"], result["teamInfoB"]["runeCount"]
    if rule == 5:
        if not isinstance(match["soloBattleRoyaleResult"]["killLogs"], list):
            raise ValueError("Invalid Last Hero result")
        return 0, 0
    field, a, b = TEAM_SCORE_FIELDS[rule]
    return match[field][a], match[field][b]


def record(local, settlement):
    result = settlement["result"]
    match = result["matchResult"]
    kind, winner = match["resultType"], match["winTeam"]
    if kind not in (WIN, LOSE, DRAW, PERFECT_WIN) or match["finishCause"] in (0, 1, 12):
        return
    player = next((p for p in result["playerResults"] if p.get("userId") == local.user_id
                   and p.get("playerId") == local.player_id and p.get("team") == local.team), None)
    if player is None:
        return
    score_a, score_b = _team_scores(local.rule, match)
    if winner == -1 or kind == DRAW:
        outcome = DRAW
    elif winner != local.team:
        outcome = LOSE
    else:
        outcome = PERFECT_WIN if kind == PERFECT_WIN else WIN
    disconnected = any(p.get("userId") == local.user_id
                       for p in (result.get("disconnectedPlayers") or []))
    summary = {
        "matchId": settlement.get("battleMatchId") or local.match_id,
        "matchModeType": CUSTOM,
        "matchRuleType": local.rule,
        "matchResult": outcome,
        "myTeamScore": score_a if local.team == 0 else score_b,
        "opponentTeamScore": score_b if local.team == 0 else score_a,
        "stage": local.stage,
        "playerRanking": player["aliveTimeRanking" if local.rule == 5 else "totalScoreRanking"],
        "mvpType": int(result.get("matchMvpPlayerId") == local.player_id),
        "playerScore": player["totalScore"],
        "playerCharaSkinId": local.skin,
        "isDisconnected": disconnected,
    }
    with _connect() as db:
        db.execute("""INSERT INTO matches (local_match, match_id, owner, won, summary)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                   (local.match_id, summary["matchId"], local.owner,
                    outcome in (WIN, PERFECT_WIN), json.dumps(summary, ensure_ascii=False)))
        existing = db.execute("SELECT summary FROM matches WHERE local_match = ? AND match_id = ?",
                              (local.match_id, summary["matchId"])).fetchone()
        return json.loads(existing[0]) if existing else None


def read(slot, mode, archive_path):
    response = {"matchHistories": [], "phaseWinCount": 0, "totalWinCount": 0,
                "phaseConsecutiveWinCount": 0}
    if slot["id"] == sd.DEFAULT_SLOT["id"] and archive_path:
        response.update(msgpack.unpackb(Path(archive_path).read_bytes(), raw=False,
                                        strict_map_key=False))
    archived = [row for row in response["matchHistories"]
                if mode is None or row["matchModeType"] == mode]
    local = []
    if _database_path().is_file():
        owner = friend_lib.public_id(slot)
        with _connect() as db:
            db.execute("BEGIN")
            wins = db.execute("SELECT COALESCE(SUM(won), 0) FROM matches WHERE owner = ?",
                              (owner,)).fetchone()[0]
            response["totalWinCount"] += wins
            if mode is None or mode == CUSTOM:
                recent = db.execute("""SELECT summary FROM matches WHERE owner = ?
                    ORDER BY id DESC LIMIT ?""", (owner, HISTORY_LIMIT))
                local = [json.loads(row[0]) for row in recent]
    response["matchHistories"] = (local + archived)[:HISTORY_LIMIT]
    return response
