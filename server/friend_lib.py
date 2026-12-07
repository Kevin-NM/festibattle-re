"""Friend, favorite and block state for accounts on this installation."""

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import savedata_lib as sd


FRIEND_CAPACITY = 150
FOLLOW_CAPACITY = 300
PAGE_SIZE = 30
NO_RELATIONSHIP = {"friend": 0, "follow": 0, "block": 0}

LIST_ROUTES = {"/api/friend/list", "/api/friend-request/list", "/api/follow/list", "/api/block/list"}
SEARCH_ROUTE = "/api/user/search"
WRITE_ROUTES = {
    "/api/friend-request/send", "/api/friend-request/accept", "/api/friend-request/cancel",
    "/api/friend-request/deny", "/api/friend/unfriend", "/api/follow/follow",
    "/api/follow/unfollow", "/api/block/block", "/api/block/unblock",
}


def public_id(slot):
    # Existing saves predate separate social IDs. Use the creation time as
    # well as the slot key because the dashboard can reuse a deleted key.
    return slot.get("socialId") or str(uuid5(
        NAMESPACE_URL, f"festibattle-re:local-save:{slot['id']}:{slot.get('created', '')}"
    ))


class LocalFriends:
    """A relationship snapshot used under the bootstrap save locks."""

    def __init__(self, saves):
        self.path = Path(sd.STATE_PATH).with_name("relationships.json")
        self.slots = {public_id(slot): slot for slot in saves["slots"]}
        self.active = public_id(sd.get_active_slot(saves))
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = {}
        self.links = {
            kind: {(owner, peer) for owner, peer in saved.get(kind, [])
                   if owner in self.slots and peer in self.slots and owner != peer}
            for kind in ("requests", "friends", "follows", "blocks")
        }
        self.last_access = {peer: stamp for peer, stamp in saved.get("lastAccess", {}).items()
                            if peer in self.slots}

    def _save(self):
        data = {kind: sorted(pairs) for kind, pairs in self.links.items()}
        data["lastAccess"] = self.last_access
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        temp.replace(self.path)

    def record_login(self, peer):
        if peer in self.slots:
            self.last_access[peer] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            self._save()

    def online_status(self, peer):
        stamp = self.last_access.get(peer)
        if not stamp:
            try:
                created = datetime.fromisoformat(self.slots[peer].get("created", ""))
            except (TypeError, ValueError):
                created = datetime(1970, 1, 1, tzinfo=timezone.utc)
            stamp = created.astimezone(timezone.utc).isoformat(timespec="milliseconds")
        return {"isOnline": False, "lastAccessAt": stamp}

    def status(self, peer, owner=None):
        owner = self.active if owner is None else owner
        out = (owner, peer)
        inc = (peer, owner)
        friend = int(out in self.links["requests"]) + 2 * int(inc in self.links["requests"])
        if tuple(sorted(out)) in self.links["friends"]:
            friend = 3
        return {"friend": friend,
                "follow": int(out in self.links["follows"]) + 2 * int(inc in self.links["follows"]),
                "block": int(out in self.links["blocks"]) + 2 * int(inc in self.links["blocks"])}

    def counts(self, owner):
        statuses = [self.status(peer, owner) for peer in self.slots if peer != owner]
        return {"followingCount": sum(bool(row["follow"] & 1) for row in statuses),
                "followerCount": sum(bool(row["follow"] & 2) for row in statuses),
                "friendCount": sum(row["friend"] == 3 for row in statuses),
                "friendCapacity": FRIEND_CAPACITY}

    def search(self, request, summary):
        prefix = request.get("namePrefix", "")
        if not isinstance(prefix, str):
            raise ValueError("expected a search string")
        prefix = prefix.strip().casefold()
        results = []
        if prefix:
            for peer, slot in self.slots.items():
                if peer == self.active or self.status(peer)["block"] & 2:
                    continue
                row = summary(slot, peer)
                if peer == prefix or row["name"].casefold().startswith(prefix):
                    results.append(row)
        return {"list": results}

    def listing(self, path, request, summary):
        page = max(1, int(request.get("page", 1)))
        capacity = FRIEND_CAPACITY
        if path == "/api/friend/list":
            field, wanted = "friend", 3
        elif path == "/api/friend-request/list":
            field, wanted = "friend", {0: 1, 1: 2}[int(request.get("direction", 0))]
        elif path == "/api/follow/list":
            field, wanted = "follow", {1: 1, 2: 2, 3: 3}[int(request.get("direction", 1))]
            capacity = FOLLOW_CAPACITY if wanted == 1 else None
        else:
            field, wanted = "block", 1
        statuses = {peer: self.status(peer) for peer in self.slots if peer != self.active}
        peers = [peer for peer, status in statuses.items()
                 if (status[field] == wanted if field == "friend" else status[field] & wanted == wanted)]
        start = (page - 1) * PAGE_SIZE
        result = {
            "list": [summary(self.slots[peer], peer) for peer in peers[start:start + PAGE_SIZE]],
            "pagination": {"total": len(peers), "perPage": PAGE_SIZE, "currentPage": page,
                           "lastPage": max(1, (len(peers) + PAGE_SIZE - 1) // PAGE_SIZE)},
            "relationshipNotification": {
                "hasNewFollowers": False, "hasNewFriends": False,
                "hasNewFriendRequests": any(row["friend"] == 2 for row in statuses.values()),
            },
        }
        if path != "/api/block/list":
            result["capacity"] = capacity
        return result

    def change(self, path, request):
        peer = request.get("relUserId")
        if not isinstance(peer, str) or peer == self.active or peer not in self.slots:
            raise LookupError("unknown local account")

        out, inc = (self.active, peer), (peer, self.active)
        pair = tuple(sorted(out))
        requests = self.links["requests"]
        friends = self.links["friends"]
        follows = self.links["follows"]
        blocks = self.links["blocks"]
        status = self.status(peer)
        if path in ("/api/friend-request/send", "/api/friend-request/accept", "/api/follow/follow"):
            if status["block"]:
                raise ValueError("relationship is blocked")

        if path == "/api/friend-request/send":
            if status["friend"] == 0:
                if sum(owner == self.active for owner, _ in requests) >= FRIEND_CAPACITY:
                    raise ValueError("friend request capacity reached")
                requests.add(out)
        elif path == "/api/friend-request/accept":
            if inc in requests:
                if any(self.counts(owner)["friendCount"] >= FRIEND_CAPACITY for owner in out):
                    raise ValueError("friend capacity reached")
                requests.discard(inc)
                friends.add(pair)
        elif path == "/api/friend-request/cancel":
            requests.discard(out)
        elif path == "/api/friend-request/deny":
            requests.discard(inc)
        elif path == "/api/friend/unfriend":
            friends.discard(pair)
        elif path == "/api/follow/follow":
            if out not in follows and self.counts(self.active)["followingCount"] >= FOLLOW_CAPACITY:
                raise ValueError("favorite capacity reached")
            follows.add(out)
        elif path == "/api/follow/unfollow":
            follows.discard(out)
        elif path == "/api/block/block":
            blocks.add(out)
            friends.discard(pair)
            requests.difference_update((out, inc))
            follows.difference_update((out, inc))
        elif path == "/api/block/unblock":
            blocks.discard(out)

        self._save()
        if path in ("/api/friend-request/cancel", "/api/friend-request/deny"):
            return {}
        return {"relationshipStatus": self.status(peer)}
