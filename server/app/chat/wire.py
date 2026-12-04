"""Names and shapes shared by the publisher and the gateway (contract/chat-ws.md).

The envelope that travels through Redis holds message text and every audience member's read
position, so it is trusted input of the gateway only. ``change_frame`` and ``read_frame`` are the
one place where an envelope becomes something a client may see: they build the frame of ONE
recipient and never copy the envelope through.
"""

import json
import uuid
from typing import Any

# Limits of section 10 of the contract.
MAX_CLIENT_FRAME_BYTES = 4096
MAX_SERVER_FRAME_BYTES = 65536
MAX_SUBSCRIPTIONS = 20
MAX_SOCKETS_PER_USER = 5
MAX_UNAUTHENTICATED = 100
MAX_QUEUED_BYTES = 1024 * 1024
FRAME_LIMIT = (40, 10.0)  # frames per window of seconds
AUTH_TIMEOUT_SECONDS = 5.0
IDLE_TIMEOUT_SECONDS = 60.0
PING_SECONDS = 25
TICKET_TTL_SECONDS = 30
TICKET_PREFIX = "odw1_"
TICKET_LIMIT = ("chat-ws-ticket", 10, 60)  # bucket, per window, window seconds
TYPING_TTL_SECONDS = 5
TYPING_REPEAT_DROP_MS = 2000

# Close codes of section 9.
CLOSE_NORMAL = 1000
CLOSE_TOO_BIG = 1009
CLOSE_RESTART = 1012
CLOSE_BUSY = 1013
CLOSE_BAD_FRAME = 4400
CLOSE_UNAUTHENTICATED = 4401
CLOSE_ACCESS_LOST = 4403
CLOSE_REPLACED = 4409
CLOSE_TOO_MANY_FRAMES = 4429

CONV_PREFIX = "od:chat:conv:"
USER_PREFIX = "od:chat:user:"

ConvKey = tuple[str, str, str]  # group_id, kind, subject_id (canonical strings)


def conv_key(group_id: uuid.UUID, kind: str, subject_id: uuid.UUID) -> ConvKey:
    return (str(group_id), kind, str(subject_id))


def conv_channel(key: ConvKey) -> str:
    return f"{CONV_PREFIX}{key[0]}:{key[1]}:{key[2]}"


def user_channel(user_id: uuid.UUID | str) -> str:
    return f"{USER_PREFIX}{user_id}"


def typing_key(key: ConvKey, user_id: uuid.UUID | str) -> str:
    return f"od:chat:typing:{key[0]}:{key[1]}:{key[2]}:{user_id}"


def encode(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)


def conv_fields(key: ConvKey) -> dict[str, str]:
    return {"group_id": key[0], "kind": key[1], "subject_id": key[2]}


# ---------------------------------------------------------------- envelopes (publisher side)
def change_envelope(
    rev: int | None,
    item: dict[str, Any],
    audience: list[uuid.UUID],
    hidden_for: list[uuid.UUID],
    private_to: uuid.UUID | None,
) -> dict[str, Any]:
    return {
        "v": 1,
        "type": "change",
        "rev": rev,
        "item": item,
        "audience": [str(u) for u in audience],
        "hidden_for": [str(u) for u in hidden_for],
        "private_to": None if private_to is None else str(private_to),
    }


def read_envelope(
    audience: list[uuid.UUID], reads: dict[str, int], top_reads: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "v": 1,
        "type": "read",
        "audience": [str(u) for u in audience],
        "reads": reads,
        "top_reads": [{"user_id": str(t["user_id"]), "pos": int(t["pos"])} for t in top_reads],
    }


def typing_envelope(user_id: uuid.UUID | str) -> dict[str, Any]:
    return {"v": 1, "type": "typing", "user_id": str(user_id)}


# ---------------------------------------------------------------- frames (gateway side)
def _item_for(user_id: str, envelope: dict[str, Any]) -> dict[str, Any] | None:
    """The change item of one recipient: the full state, or ``None`` when the rev only advances
    the counter for them (their own hide of another message, someone else's private change)."""
    item = envelope["item"]
    rev = envelope["rev"]
    hidden_for = envelope.get("hidden_for") or []
    kind = item.get("type")
    if kind == "message":
        if user_id in hidden_for:
            return None
        return {"type": "message", "rev": rev, "message": item["message"]}
    if kind == "hidden":
        if user_id != envelope.get("private_to"):
            return None
        return {"type": "hidden", "rev": rev, "message_id": item["message_id"], "seq": item["seq"]}
    if kind == "pin":
        pin = None if user_id in hidden_for else item["pin"]
        return {"type": "pin", "rev": rev, "pin": pin}
    return None


def change_frame(user_id: str, key: ConvKey, envelope: dict[str, Any]) -> str | None:
    """The ``change`` frame of one recipient, or ``None`` when the user is not in the audience.
    A frame over the server limit is sent with ``change: null``: the rev still advances and the
    client catches the item up over HTTP."""
    if user_id not in envelope["audience"]:
        return None
    rev = envelope["rev"]
    frame = {"t": "change", **conv_fields(key), "rev": rev, "change": _item_for(user_id, envelope)}
    text = encode(frame)
    if len(text.encode()) > MAX_SERVER_FRAME_BYTES:
        text = encode({**frame, "change": None})
    return text


def read_frame(user_id: str, key: ConvKey, envelope: dict[str, Any]) -> str | None:
    """The ``read`` frame of one recipient: their own position and the highest position of anyone
    else. Nothing else of the envelope leaves the process."""
    if user_id not in envelope["audience"]:
        return None
    mine = int(envelope["reads"].get(user_id, 0))
    others = next((int(t["pos"]) for t in envelope["top_reads"] if t["user_id"] != user_id), 0)
    return encode({"t": "read", **conv_fields(key), "my_read_seq": mine, "others_read_seq": others})


def typing_frame(key: ConvKey, user_id: str) -> str:
    return encode(
        {"t": "typing", **conv_fields(key), "user_id": user_id, "ttl": TYPING_TTL_SECONDS}
    )
