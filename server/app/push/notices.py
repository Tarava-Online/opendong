"""Queue notices in the transaction of the change (ADR-0008, "Delivery").

The database decides who is told and whether there is anything to tell. A notice never fails
the change: the call runs in a savepoint and its failure is only logged.
"""

import logging
import uuid

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("opendong.push")

_EVENT_FINALIZED = text("SELECT push_enqueue_event_finalized(:id)")
_TRANSFER = text("SELECT push_enqueue_transfer(:id)")
_CHAT_MESSAGE = text("SELECT push_enqueue_chat_message(:id)")
_EVENT_FILE = text("SELECT push_enqueue_event_file(:id)")
_BEARER_REQUEST = text("SELECT push_enqueue_bearer_request(:id)")
_BEARER_ENDED = text("SELECT push_enqueue_bearer_ended(:id)")
_BEARER_ADDED = text("SELECT push_enqueue_bearer_added(:id)")


class PushNotices:
    """``enabled`` false (no allowed origin): nothing is queued."""

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled

    async def event_finalized(self, s: AsyncSession, event_id: uuid.UUID) -> None:
        await self._queue(s, _EVENT_FINALIZED, event_id)

    async def transfer(self, s: AsyncSession, transfer_id: uuid.UUID) -> None:
        """For a transfer that was just created, confirmed or rejected."""
        await self._queue(s, _TRANSFER, transfer_id)

    async def chat_message(self, s: AsyncSession, message_id: uuid.UUID) -> None:
        """For a message that was just stored."""
        await self._queue(s, _CHAT_MESSAGE, message_id)

    async def event_file(self, s: AsyncSession, file_id: uuid.UUID) -> None:
        """For a shared file that was just stored."""
        await self._queue(s, _EVENT_FILE, file_id)

    async def bearer_request(self, s: AsyncSession, request_id: uuid.UUID) -> None:
        """For a bearer request that was just made or accepted."""
        await self._queue(s, _BEARER_REQUEST, request_id)

    async def bearer_ended(self, s: AsyncSession, person_id: uuid.UUID) -> None:
        """For a person after a change that may have ended a household of theirs."""
        await self._queue(s, _BEARER_ENDED, person_id)

    async def bearer_added(self, s: AsyncSession, dependent_id: uuid.UUID) -> None:
        """For a dependent that was just created or handed over."""
        await self._queue(s, _BEARER_ADDED, dependent_id)

    async def _queue(self, s: AsyncSession, query: TextClause, object_id: uuid.UUID) -> None:
        if not self.enabled:
            return
        try:
            async with s.begin_nested():
                await s.execute(query, {"id": object_id})
        except Exception as exc:  # noqa: BLE001 - the change must go on
            # Class name only: the message can hold ids.
            logger.warning("could not queue a push notice (%s)", type(exc).__name__)
