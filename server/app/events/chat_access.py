"""The ``event`` kind of the chat module (ADR-0010): the service half of the adapter.

It asks ``chat_access()``, which is the one place that answers the three questions from
``event_visible_to()`` (the visibility of ADR-0005): ``can_read`` is that visibility; ``can_post``
adds a scheduled, finalized or settled event; ``can_moderate`` adds being the organizer or a group
admin. The database functions of the module ask the same function, so there is no second copy.
"""

import uuid
from typing import Any

from sqlalchemy import text

_READ = text("SELECT can_read FROM chat_access('event', :s)")
_POST = text("SELECT can_post FROM chat_access('event', :s)")
_MODERATE = text("SELECT can_moderate FROM chat_access('event', :s)")


class EventChatAccess:
    kind = "event"

    async def can_read(self, session: Any, subject_id: uuid.UUID) -> bool:
        return bool((await session.execute(_READ, {"s": subject_id})).scalar_one())

    async def can_post(self, session: Any, subject_id: uuid.UUID) -> bool:
        return bool((await session.execute(_POST, {"s": subject_id})).scalar_one())

    async def can_moderate(self, session: Any, subject_id: uuid.UUID) -> bool:
        return bool((await session.execute(_MODERATE, {"s": subject_id})).scalar_one())
