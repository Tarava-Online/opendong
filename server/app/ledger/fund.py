"""The shared fund: transfers (also payments between members) and the custodian offer
(ADR-0007, migrations 0011 and 0012). All SQL is constant text with bound parameters.

Every write is one call of a definer function, in a transaction bound to the caller (read
committed, the engine's default). Who may do what and whether the fund allows it is judged by
the database alone; app/errors.py maps its refusals. Reads use row-level security only, so the
application role sees the transfers the caller may read and no others. Nothing here logs
amounts or notes.
"""

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthService, clean_display_name
from app.db import tenant_session
from app.errors import ApiError
from app.groups.membership import not_found, read_roster
from app.groups.service import Membership
from app.ledger.schemas import TransferCreateIn
from app.ledger.service import CALLER_CONFIRMS, decode_cursor, encode_cursor
from app.push.notices import PushNotices

# (limit, window in seconds). One counter for transfers and debts.
LEDGER_CREATE_PER_USER = (100, 3600)
MAX_NOTE = 120  # the database has the same limit (migration 0011)

# One statement, so one snapshot. app_fund_overview() has a row for the current custodian only.
_FUND = text(
    "SELECT g.custodian_person_id, "
    "(SELECT COALESCE(-sum(l.amount), 0) FROM ledger_lines l WHERE l.group_id = g.id "
    "AND l.person_id = :me AND l.account = 'deposit') AS my_deposit, "
    "(SELECT f.offered_person_id FROM fund_custodian_offers f WHERE f.group_id = g.id) "
    "AS offered_person_id, o.cash, o.free_cash, o.deposits, "
    "a.found AS has_account, a.payment_card, a.iban "
    "FROM groups g LEFT JOIN app_fund_overview() o ON true "
    # The custodian's own account is for every member; no row for an inactive custodian.
    "LEFT JOIN LATERAL (SELECT true AS found, p.payment_card, p.iban "
    "FROM app_payee_account(g.custodian_person_id) p) a ON true WHERE g.id = :g"
)
# can_confirm and can_cancel say what the decision functions of the database would allow. One
# statement, so the custodian is that of the row's snapshot.
_SELECT = (
    "SELECT t.id, t.kind, t.from_person_id, t.to_person_id, t.custodian_person_id, t.amount, "  # noqa: S608  # nosec B608
    "t.note, t.status, t.created_by_person_id, t.created_at, t.decided_at, "
    f"{CALLER_CONFIRMS} AS can_confirm, "
    "t.status = 'pending' AND t.created_by_person_id = :me AS can_cancel, "
    # The receipt: what ledger_add_transfer_receipt and its removal would allow (0015).
    # Row-level security joins it for a side only: to others the transfer has none.
    "r.id AS receipt_id, "
    "r.id IS NULL AND t.status IN ('pending', 'confirmed') AND COALESCE("
    ":me IN (t.from_person_id, t.to_person_id, t.custodian_person_id), false) "
    "AS can_add_receipt, "
    "COALESCE(t.status = 'pending' AND r.uploaded_by_person_id = :me, false) "
    "AS can_remove_receipt "
    "FROM ledger_transfers t JOIN groups g ON g.id = t.group_id "
    "LEFT JOIN transfer_receipts r ON r.group_id = t.group_id AND r.transfer_id = t.id "
    "WHERE t.group_id = :g "
)
# Constants only: no caller input reaches the text.
_TRANSFER = text(_SELECT + "AND t.id = :id")  # nosemgrep: avoid-sqlalchemy-text
_LIST = text(  # nosemgrep: avoid-sqlalchemy-text
    _SELECT + "AND (CAST(:status AS text) IS NULL OR t.status = CAST(:status AS text)) "
    "AND (CAST(:after_at AS timestamptz) IS NULL "
    "OR t.created_at < CAST(:after_at AS timestamptz) "
    "OR (t.created_at = CAST(:after_at AS timestamptz) AND t.id > CAST(:after_id AS uuid))) "
    "ORDER BY t.created_at DESC, t.id LIMIT :n"
)
_CREATE = text(
    "SELECT ledger_create_transfer(:id, :kind, :from_, :to_, :amount, :note, :hash) AS created"
)
_DECIDE = {
    "confirm": text("SELECT ledger_confirm_transfer(:id)"),
    "reject": text("SELECT ledger_reject_transfer(:id)"),
    "cancel": text("SELECT ledger_cancel_transfer(:id)"),
}
_OFFER = text("SELECT ledger_offer_custodian(:person)")
_WITHDRAW = text("SELECT ledger_withdraw_custodian_offer()")
_ACCEPT = text("SELECT ledger_accept_custodian_offer()")

Keys = dict[str, uuid.UUID]


def clean_note(raw: str | None) -> str | None:
    """Cleaned like a display name."""
    if raw is None:
        return None
    try:
        return clean_display_name(raw, max_length=MAX_NOTE)
    except ApiError:
        raise ApiError(400, "invalid_field") from None


def transfer_hash(body: TransferCreateIn, note: str | None) -> bytes:
    """SHA-256 of the canonical JSON of a create: the sides as sent and the cleaned note."""
    document = {
        "kind": body.kind,
        "from_person_id": None if body.from_person_id is None else str(body.from_person_id),
        "to_person_id": None if body.to_person_id is None else str(body.to_person_id),
        "amount": body.amount,
        "note": note,
    }
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).digest()


class FundService:
    def __init__(self, auth: AuthService, notices: PushNotices | None = None) -> None:
        self.auth = auth
        self.notices = notices or PushNotices()

    @asynccontextmanager
    async def _me(self, member: Membership) -> AsyncIterator[tuple[AsyncSession, Keys]]:
        """The transaction of a confirmed member and the caller's person id."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            yield s, {"g": member.group_id, "me": roster.me.id}

    async def _view(self, s: AsyncSession, keys: Keys) -> dict[str, Any]:
        row = (await s.execute(_FUND, keys)).mappings().first()
        if row is None:
            raise not_found()
        overview = None
        if row["cash"] is not None:
            overview = {k: row[k] for k in ("cash", "free_cash", "deposits")}
        return {
            "custodian_person_id": row["custodian_person_id"],
            "custodian_account": {k: row[k] for k in ("payment_card", "iban")}
            if row["has_account"]
            else None,
            "my_deposit": int(row["my_deposit"]),
            "offered_person_id": row["offered_person_id"],
            "overview": overview,
        }

    async def read_transfer(
        self, s: AsyncSession, keys: Keys, transfer_id: uuid.UUID
    ) -> dict[str, Any]:
        """The transfer as the caller may read it now, in their transaction."""
        row = (await s.execute(_TRANSFER, {**keys, "id": transfer_id})).mappings().first()
        if row is None:
            raise not_found()
        return dict(row)

    # ------------------------------------------------------------------ the fund
    async def fund(self, member: Membership) -> dict[str, Any]:
        async with self._me(member) as (s, keys):
            return await self._view(s, keys)

    async def offer(self, member: Membership, person_id: uuid.UUID) -> dict[str, Any]:
        async with self._me(member) as (s, keys):
            await s.execute(_OFFER, {"person": person_id})
            return await self._view(s, keys)

    async def withdraw_offer(self, member: Membership) -> None:
        async with self._me(member) as (s, _):
            await s.execute(_WITHDRAW)

    async def accept_offer(self, member: Membership) -> dict[str, Any]:
        async with self._me(member) as (s, keys):
            await s.execute(_ACCEPT)
            return await self._view(s, keys)

    # ------------------------------------------------------------------ transfers
    async def transfers(
        self, member: Membership, status: str | None, limit: int, cursor: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        async with self._me(member) as (s, keys):
            after_at, after_id = (None, None) if cursor is None else decode_cursor(cursor)
            params = {
                **keys,
                "status": status,
                "after_at": after_at,
                "after_id": after_id,
                "n": limit + 1,
            }
            rows = (await s.execute(_LIST, params)).mappings().all()
        page = [dict(row) for row in rows[:limit]]
        more = len(rows) > limit
        next_cursor = encode_cursor(page[-1]["created_at"], page[-1]["id"]) if more else None
        return page, next_cursor

    async def create_transfer(
        self, member: Membership, body: TransferCreateIn
    ) -> tuple[dict[str, Any], bool]:
        """Returns the transfer and whether it was created (``False``: an exact replay)."""
        await self.auth.limiter.hit(
            "ledger-create:usr", str(member.user_id), *LEDGER_CREATE_PER_USER
        )
        note = clean_note(body.note)
        params = {
            "id": body.id,
            "kind": body.kind,
            "from_": body.from_person_id,
            "to_": body.to_person_id,
            "amount": body.amount,
            "note": note,
            "hash": transfer_hash(body, note),
        }
        async with self._me(member) as (s, keys):
            created = (await s.execute(_CREATE, params)).scalar_one()
            if created:
                await self.notices.transfer(s, body.id)
            return await self.read_transfer(s, keys, body.id), created

    async def decide(
        self, member: Membership, transfer_id: uuid.UUID, action: str
    ) -> dict[str, Any]:
        """``action``: confirm, reject or cancel."""
        async with self._me(member) as (s, keys):
            await s.execute(_DECIDE[action], {"id": transfer_id})
            if action != "cancel":  # a repeated decision queues nothing: the database says
                await self.notices.transfer(s, transfer_id)
            return await self.read_transfer(s, keys, transfer_id)
