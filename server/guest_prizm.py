"""Private Prizm room identity and tickets for a Dashboard Guest save."""

import base64
import hmac
import json
import time
from uuid import NAMESPACE_URL, uuid4, uuid5


def _encode(value):
    raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _signature(sender, key):
    digest = hmac.digest(key.encode("utf-8"), sender.encode("ascii"), "sha256")
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def room_identity(user_id, key):
    scope = hmac.digest(key.encode("utf-8"), user_id.encode("utf-8"), "sha256")
    name = scope.hex()
    code = f"{int.from_bytes(scope[:8], 'big') % 1_000_000:06d}"
    return str(uuid5(NAMESPACE_URL, "guest-prizm-room:" + name)), code


def issue(user_id, key):
    room_id, _ = room_identity(user_id, key)
    now = int(time.time())
    props = {
        "userId": user_id,
        "customMatchId": room_id,
        "matchRuleId": None,
        "isLeader": True,
        "userIdTeamMap": [],
        "roomOptions": None,
    }
    payload = {"room": room_id, "sid": uuid4().hex,
               "iat": now, "exp": now + 120, "props": _encode(props)}
    sender = f"{_encode({'typ': 'JWT', 'alg': 'HS256'})}.{_encode(payload)}"
    return room_id, f"{sender}.{_signature(sender, key)}"


def accepts(token, key):
    try:
        sender, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature, _signature(sender, key)):
            return False
        payload = sender.split(".", 1)[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return data["iat"] <= time.time() < data["exp"]
    except (ValueError, TypeError, KeyError, IndexError):
        return False
