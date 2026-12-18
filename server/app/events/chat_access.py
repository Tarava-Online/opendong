"""The ``event`` kind of the chat module (ADR-0010): the service half of the adapter.

It asks ``chat_access()``, which is the one place that answers the three questions from
``event_visible_to()`` (the visibility of ADR-0005): ``can_read`` is that visibility; ``can_post``
adds a scheduled, finalized or settled event, and, when the server enforces entitlements
(ADR-0011), an unlocked conversation and an own chat entitlement of the sender (the one copy of
that rule is ``chat_gate_reason()`` in SQL, migration 0020); ``can_moderate`` adds being the
organizer or a group admin. The database functions of the module ask the same function, so there
is no second copy. ``before_post`` stores the unlock of the conversation and ``after_post``
queues the push notices of a new message (ADR-0008).
"""

import uuid
from typing import Any

from sqlalchemy import text

from app.push.notices import PushNotices

_READ = text("SELECT can_read FROM chat_access('event', :s)")
_POST = text("SELECT can_post FROM chat_access('event', :s)")
_MODERATE = text("SELECT can_moderate FROM chat_access('event', :s)")
# Stores the unlock of the conversation (migration 0020; ADR-0011, "Chat rules"). chat_access is
# read only and answers the same without it; this makes the unlock survive the organizer.
_UNLOCK = text("SELECT chat_unlock_event(:s)")


class EventChatAccess:
    kind = "event"

    def __init__(self, notices: PushNotices | None = None) -> None:
        self.notices = notices or PushNotices()

    async def can_read(self, session: Any, subject_id: uuid.UUID) -> bool:
        return bool((await session.execute(_READ, {"s": subject_id})).scalar_one())

    async def can_post(self, session: Any, subject_id: uuid.UUID) -> bool:
        return bool((await session.execute(_POST, {"s": subject_id})).scalar_one())

    async def can_moderate(self, session: Any, subject_id: uuid.UUID) -> bool:
        return bool((await session.execute(_MODERATE, {"s": subject_id})).scalar_one())

    async def before_post(self, session: Any, subject_id: uuid.UUID) -> None:
        """The answer (is it unlocked) is not used: ``chat_send`` asks ``chat_access`` again."""
        await session.execute(_UNLOCK, {"s": subject_id})

    async def after_post(self, session: Any, subject_id: uuid.UUID, message_id: uuid.UUID) -> None:
        await self.notices.chat_message(session, message_id)
