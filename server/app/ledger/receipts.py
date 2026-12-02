"""The optional receipt photo of a transfer (ADR-0007, migration 0015). All SQL is constant text
with bound parameters.

The upload follows the receipts of expenses (app/expenses/service.py): everything that can
refuse it is checked before the body is read, no lock is held while the image is decoded, and
the database judges again in the write. The write door is two definer functions; reads use
row-level security, which shows a receipt to the sides of its transfer (``from``, ``to`` and the
recorded custodian) and to nobody else, also not to others who may read the transfer.

An object key is no secret from a client: it is the path of the presigned URL. No response has
it as a field of its own and it is never logged.
"""

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthService
from app.db import tenant_session
from app.errors import ApiError
from app.expenses.service import RECEIPT_UPLOAD_PER_USER, RECEIPT_URL_TTL_SECONDS
from app.groups.membership import not_found, read_roster
from app.groups.service import Membership, limit_reached
from app.ledger.fund import FundService
from app.me.images import ImageDecoder, process_receipt
from app.storage.outbox import ObjectDeleteQueue, own_key
from app.storage.upload import stored_object

logger = logging.getLogger("opendong.ledger")

PREFIX = "transfer-receipts/"  # the form of the key is a CHECK of migration 0015
_OPEN_STATUSES = ("pending", "confirmed")

_RECEIPT = text(
    "SELECT id, object_key, width, height, byte_size, uploaded_by_person_id, created_at "
    "FROM transfer_receipts WHERE group_id = :g AND transfer_id = :t"
)
_TARGET = text(
    "SELECT t.from_person_id, t.to_person_id, t.custodian_person_id, t.status, "
    "r.id AS receipt_id FROM ledger_transfers t "
    "LEFT JOIN transfer_receipts r ON r.group_id = t.group_id AND r.transfer_id = t.id "
    "WHERE t.group_id = :g AND t.id = :t"
)
_ADD = text("SELECT ledger_add_transfer_receipt(:r, :t, :key, :size, :width, :height)")
_REMOVE = text("SELECT ledger_remove_transfer_receipt(:t, :r)")

Keys = dict[str, uuid.UUID]


class TransferReceiptService:
    def __init__(
        self,
        auth: AuthService,
        fund: FundService,
        deletes: ObjectDeleteQueue,
        decoder: ImageDecoder,
    ) -> None:
        self.auth = auth
        self.fund = fund
        self.store = auth.store
        self.deletes = deletes
        self.decoder = decoder

    @asynccontextmanager
    async def _me(self, member: Membership) -> AsyncIterator[tuple[AsyncSession, Keys]]:
        """The transaction of a confirmed member and the caller's person id."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            yield s, {"g": member.group_id, "me": roster.me.id}

    async def receipt(self, member: Membership, transfer_id: uuid.UUID) -> dict[str, Any]:
        """With a fresh URL. 404 for a transfer without one and for a caller who is no side of
        it alike."""
        async with self._me(member) as (s, keys):
            result = await s.execute(_RECEIPT, {"g": keys["g"], "t": transfer_id})
            row = result.mappings().first()
        if row is None:
            raise not_found()
        receipt = dict(row)
        key = receipt.pop("object_key")
        receipt["url"] = self.store.presigned_get_url(key, RECEIPT_URL_TTL_SECONDS)
        return receipt

    async def _target(self, s: AsyncSession, keys: Keys, transfer_id: uuid.UUID) -> None:
        """The transfer may take a receipt of the caller, or the first reason why not."""
        result = await s.execute(_TARGET, {"g": keys["g"], "t": transfer_id})
        row = result.first()
        if row is None:
            raise not_found()
        if keys["me"] not in (row.from_person_id, row.to_person_id, row.custodian_person_id):
            raise ApiError(403, "not_transfer_side")
        if row.status not in _OPEN_STATUSES:
            raise ApiError(409, "not_editable")
        if row.receipt_id is not None:
            raise limit_reached()

    async def check_upload(self, member: Membership, transfer_id: uuid.UUID) -> None:
        """Everything that can refuse an upload before its body is read."""
        # One counter with the receipts of expenses.
        await self.auth.limiter.hit(
            "receipt-upload:usr", str(member.user_id), *RECEIPT_UPLOAD_PER_USER
        )
        async with self._me(member) as (s, keys):
            await self._target(s, keys, transfer_id)

    async def add(
        self, member: Membership, transfer_id: uuid.UUID, upload: bytes
    ) -> dict[str, Any]:
        """Call ``check_upload`` first. Returns the transfer."""
        image = await self.decoder.run(process_receipt, upload)
        object_key = f"{PREFIX}{uuid.uuid4()}.jpg"
        async with stored_object(self.store, self.deletes, object_key, image.data):
            async with self._me(member) as (s, keys):
                await self._target(s, keys, transfer_id)
                await s.execute(
                    _ADD,
                    {
                        "r": uuid.uuid4(),
                        "t": transfer_id,
                        "key": object_key,
                        "size": len(image.data),
                        "width": image.width,
                        "height": image.height,
                    },
                )
                transfer = await self.fund.read_transfer(s, keys, transfer_id)
        logger.info("transfer receipt added")
        return transfer

    async def remove(
        self, member: Membership, transfer_id: uuid.UUID, receipt_id: uuid.UUID
    ) -> dict[str, Any]:
        """No rate limit ever refuses it. Returns the transfer."""
        async with self._me(member) as (s, keys):
            result = await s.execute(_REMOVE, {"t": transfer_id, "r": receipt_id})
            object_key = result.scalar_one()
            transfer = await self.fund.read_transfer(s, keys, transfer_id)
        logger.info("transfer receipt removed")
        # After the commit that queued it.
        if own_key(object_key, PREFIX) is not None:
            await self.deletes.discard(object_key)
        return transfer
