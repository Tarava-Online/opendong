"""Publishing of committed changes. The gateway of the realtime task plugs in here.

The service calls ``publish`` after the transaction of a change has committed, with the
``(rev, type, message_id)`` rows that the database function returned. This phase ships the
interface and a no-op implementation: no WebSocket and no Redis code.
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
    async def publish(self, ref: ConversationRef, changes: Sequence[Change]) -> None: ...

    async def sessions_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        """A logout, revocation, password change or account deletion ended these sessions."""
        ...


class NullPublisher:
    async def publish(self, ref: ConversationRef, changes: Sequence[Change]) -> None:
        return None

    async def sessions_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        return None
