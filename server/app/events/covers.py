"""The optional cover image of an event (ADR-0005, migration 0017). All SQL is constant text
with bound parameters.

The upload follows the receipts of expenses (app/expenses/service.py): everything that can
refuse it is checked before the body is read, no lock is held while the image is decoded, and
it is checked again in the write. Row-level security shows a cover to whoever sees the event.
It lets the organizer or an admin among them add one while the event is not cancelled, and
remove it in every status. The event row itself is not written, so a finalized event takes a
cover too.

An object key is no secret from a client: it is the path of the presigned URL. No response has
it as a field of its own and it is never logged.
"""

import logging
import uuid
from typing import Any

from sqlalchemy import text

from app.auth.service import AuthService
from app.events.service import COVER_PREFIX, EventService
from app.expenses.service import RECEIPT_UPLOAD_PER_USER
from app.groups.service import Membership
from app.me.images import ImageDecoder, process_receipt
from app.storage.outbox import ObjectDeleteQueue, own_key
from app.storage.upload import stored_object

logger = logging.getLogger("opendong.events")

# The database queues the object of every row that goes.
_REMOVE = text(
    "DELETE FROM event_covers WHERE group_id = :g AND event_id = :e RETURNING object_key"
)
_ADD = text(
    "INSERT INTO event_covers (event_id, group_id, object_key, byte_size, width, height, "
    "uploaded_by_person_id) VALUES (:e, :g, :key, :size, :width, :height, :me)"
)


class EventCoverService:
    def __init__(
        self,
        auth: AuthService,
        events: EventService,
        deletes: ObjectDeleteQueue,
        decoder: ImageDecoder,
    ) -> None:
        self.auth = auth
        self.events = events
        self.store = auth.store
        self.deletes = deletes
        self.decoder = decoder

    async def check_upload(self, member: Membership, event_id: uuid.UUID) -> None:
        """Everything that can refuse an upload before its body is read."""
        # One counter with the receipts of expenses and transfers.
        await self.auth.limiter.hit(
            "receipt-upload:usr", str(member.user_id), *RECEIPT_UPLOAD_PER_USER
        )
        async with self.events.visible_event(member, event_id, write=False) as event:
            event.require_cover_editor()

    async def put(self, member: Membership, event_id: uuid.UUID, upload: bytes) -> dict[str, Any]:
        """Call ``check_upload`` first. Replaces an old cover and returns the event."""
        # The limits of a receipt: they are also the checks of migration 0017.
        image = await self.decoder.run(process_receipt, upload)
        object_key = f"{COVER_PREFIX}{uuid.uuid4()}.jpg"
        async with stored_object(self.store, self.deletes, object_key, image.data):
            async with self.events.visible_event(member, event_id) as event:
                event.require_cover_editor()
                old = (await event.s.execute(_REMOVE, event.keys)).scalar_one_or_none()
                await event.s.execute(
                    _ADD,
                    {
                        **event.keys,
                        "key": object_key,
                        "size": len(image.data),
                        "width": image.width,
                        "height": image.height,
                        "me": event.roster.me.id,
                    },
                )
                detail = await self.events.read_detail(event)
        logger.info("event cover set")
        await self._discard(old)
        return detail

    async def remove(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any]:
        """No rate limit ever refuses it. Returns the event, also when it had no cover."""
        async with self.events.visible_event(member, event_id) as event:
            event.require_manager()
            old = (await event.s.execute(_REMOVE, event.keys)).scalar_one_or_none()
            detail = await self.events.read_detail(event)
        if old is not None:
            logger.info("event cover removed")
        await self._discard(old)
        return detail

    async def _discard(self, key: str | None) -> None:
        """After the commit that queued it."""
        if key is not None and own_key(key, COVER_PREFIX) is not None:
            await self.deletes.discard(key)
