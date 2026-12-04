"""The Redis half of publishing (contract/chat-ws.md, section 7).

After a commit the service hands over the changes. For each one this reads ``chat_publish_view``
in a new transaction of the author and publishes the envelope on the conversation channel; it
does not batch or delay. Two requests can publish out of order, which the ``rev`` in every frame
and the client's gap rules handle. The envelope holds message text: nothing here logs it or the
channel names, and a failure is reported by the caller without ids.
"""

import json
import uuid
from collections.abc import Sequence
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import text

from app.chat import wire
from app.chat.publisher import Change, ConversationRef
from app.chat.seams import ChatIdentity

_VIEW = text(
    "SELECT item, audience, hidden_for, private_to, reads, top_reads "
    "FROM chat_publish_view(:k, :s, :t, :m)"
)


def _json(value: Any) -> Any:
    if isinstance(value, str | bytes | bytearray):
        return json.loads(value)
    return value


class RedisChatPublisher:
    def __init__(self, redis: Redis, identity: ChatIdentity) -> None:
        self.redis = redis
        self.identity = identity

    async def publish(
        self, ref: ConversationRef, changes: Sequence[Change], actor: uuid.UUID
    ) -> None:
        key = wire.conv_key(ref.group_id, ref.kind, ref.subject_id)
        channel = wire.conv_channel(key)
        envelopes: list[dict[str, Any]] = []
        # One transaction of the author for all views: ``chat_publish_view`` asks for their access
        # and, for a ``hidden`` item, names them as the one it is private to.
        async with self.identity.tenant_session(actor, ref.group_id) as s:
            for change in changes:
                row = (
                    await s.execute(
                        _VIEW,
                        {
                            "k": ref.kind,
                            "s": ref.subject_id,
                            "t": change.type,
                            "m": change.message_id,
                        },
                    )
                ).first()
                if row is None:  # the author lost access, or the message is gone
                    continue
                if change.type == "read":
                    envelopes.append(
                        wire.read_envelope(
                            list(row.audience), _json(row.reads), _json(row.top_reads)
                        )
                    )
                else:
                    envelopes.append(
                        wire.change_envelope(
                            change.rev,
                            _json(row.item),
                            list(row.audience),
                            list(row.hidden_for),
                            row.private_to,
                        )
                    )
        for envelope in envelopes:
            await self.redis.publish(channel, wire.encode(envelope))

    async def sessions_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        if not session_ids:
            return
        message = {"revoked_session_ids": [str(s) for s in session_ids]}
        await self.redis.publish(wire.user_channel(user_id), wire.encode(message))
