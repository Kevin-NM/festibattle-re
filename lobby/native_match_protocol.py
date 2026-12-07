"""Native RE roster stages shared by the isolated Android multiplayer service."""

from copy import deepcopy


def match_info_for_state(roster, state, match_id, room_code):
    """Publish participants as the DGS admits them, with teams after finalization."""
    if state.get("match_id") != match_id or state.get("room_code") != room_code:
        raise ValueError("Native roster state does not belong to the assigned room")
    if type(state.get("finished")) is not bool:
        raise ValueError("Invalid native matching-completion flag")
    players = roster["players"]
    humans = [player for player in players if player.get("playerType", 1) == 1]
    dummies = [player for player in players if player.get("playerType") == 2]
    dummies_joined = state.get("dummies_joined", False)
    if type(dummies_joined) is not bool:
        raise ValueError("Invalid native NPC admission flag")
    joined = state.get("joined", [])
    if (not isinstance(joined, list) or any(type(index) is not int for index in joined)
            or len(set(joined)) != len(joined) or any(index not in range(len(humans)) for index in joined)):
        raise ValueError("Invalid native joined-player indices")
    if state["finished"]:
        if (len(joined) != len(humans) or (dummies and not dummies_joined)
                or any(player.get("team") is None for player in players)):
            raise ValueError("Cannot finalize a roster before all participants join")
        return deepcopy(roster)
    admitted = [player for index, player in enumerate(humans) if index in joined]
    if dummies_joined:
        admitted.extend(dummies)
    return {"players": [{key: deepcopy(value) for key, value in player.items() if key != "team"}
                        for player in admitted]}


def validate_native_result(native, roster, match_id):
    """Reject stale outcomes and settlements that describe different users."""
    if not isinstance(native, dict) or native.get("battleMatchId") != match_id:
        raise ValueError("Native result belongs to another match")
    result = native.get("result")
    if not isinstance(result, dict):
        raise ValueError("Native result is incomplete")
    players = result.get("playerResults", [])
    expected = {(player["playerId"], player["userId"], player.get("team")) for player in roster["players"]}
    if (not isinstance(players, list) or any(not isinstance(player, dict) for player in players)
            or len(players) != len(expected)
            or {(player.get("playerId"), player.get("userId"), player.get("team")) for player in players} != expected):
        raise ValueError("Native result players do not match this room")


def spectator_result(native):
    """Serialize the shared native outcome in the spectator response shape."""
    result = native["result"]
    match = result.get("matchResult")
    overall = result.get("overallResult")
    if not isinstance(match, dict) or not isinstance(overall, dict):
        raise ValueError("Native spectator result is incomplete")
    players = sorted(result["playerResults"], key=lambda player: (player["totalScoreRanking"], player["playerId"]))
    battle = {
        "matchResult": match,
        "overallResult": overall,
        "playerRanking": [{"playerId": player["playerId"], "team": player["team"],
                           "rank": player["totalScoreRanking"], "score": player["totalScore"]}
                          for player in players],
        "playerResultSummaries": [player["resultSummary"] for player in players],
    }
    mvp = result.get("matchMvpPlayerId")
    if any(player["playerId"] == mvp for player in players):
        battle["mvpPlayerInfo"] = {"playerId": mvp, "mvpType": 1}
    return {
        "battleResult": battle,
        "battleMembers": [{"userId": player["userId"], "status": {"friend": 0, "follow": 0, "block": 0},
                           "topicLiveSubscriptionStatus": {"isSubscribing": False}} for player in players],
        "winTeamMemberSummaries": [{"userId": player["userId"], "mainEmblemId": None, "subEmblemIds": []}
                                   for player in players if player["team"] == match.get("winTeam")],
    }
