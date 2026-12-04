"""Publishing of committed changes (ADR-0010, "Realtime"; contract/chat-ws.md, section 7).

The service calls ``publish`` after the transaction of a change has committed, with the
``(rev, type, message_id)`` rows that the database function returned and the user who made the
change (``actor``: ``chat_publish_view`` is read as that user, and a ``hidden`` item is private to
them). ``NullPublisher`` publishes nothing; ``RedisChatPublisher`` (``redis_publisher.py``) feeds
the gateway.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ConversationRef:
    group_id: uuid.UUID
    kind: str
    subject_id: uuid.UUID


@dataclass(frozen=True)
class Change:
    """One change of a conversation. ``type`` is message, hidden, pin or read. ``rev`` is the rev
    the change took (``None`` for read, which takes none); ``message_id`` names the message it is
    about, if any."""

    rev: int | None
    type: str
    message_id: uuid.UUID | None


class ChatPublisher(Protocol):
    async def publish(
        self, ref: ConversationRef, changes: Sequence[Change], actor: uuid.UUID
    ) -> None: ...

    async def sessions_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        """A logout, revocation, password change or account deletion ended these sessions."""
        ...


class NullPublisher:
    async def publish(
        self, ref: ConversationRef, changes: Sequence[Change], actor: uuid.UUID
    ) -> None:
        return None

    async def sessions_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        return None
