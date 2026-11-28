"""Personal debts between two members (ADR-0007, migration 0012). All SQL is constant text with
bound parameters.

Every write is one call of a definer function, in a transaction bound to the caller (read
committed, the engine's default). Who may do what is judged by the database alone; app/errors.py
maps its refusals. Reads use row-level security only, so the application role sees the debts of
the caller and no others. Nothing here logs amounts or notes.
"""

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthService
from app.db import tenant_session
from app.groups.membership import not_found, read_roster
from app.groups.service import Membership
from app.ledger.fund import LEDGER_CREATE_PER_USER, clean_note
from app.ledger.schemas import DebtCreateIn
from app.ledger.service import decode_cursor, encode_cursor

# can_accept and can_cancel say what the decision functions of 0012 would allow.
_SELECT = (
    "SELECT d.id, d.debtor_person_id, d.creditor_person_id, d.amount, d.note, d.status, "
    "d.created_by_person_id, d.created_at, d.decided_at, "
    "d.status = 'pending' AND d.debtor_person_id = :me AS can_accept, "
    "d.status = 'pending' AND d.creditor_person_id = :me AS can_cancel "
    "FROM ledger_debts d WHERE d.group_id = :g "
)
# Constants only: no caller input reaches the text.
_DEBT = text(_SELECT + "AND d.id = :id")  # nosemgrep: avoid-sqlalchemy-text
_LIST = text(  # nosemgrep: avoid-sqlalchemy-text
    _SELECT + "AND (CAST(:status AS text) IS NULL OR d.status = CAST(:status AS text)) "
    "AND (CAST(:after_at AS timestamptz) IS NULL "
    "OR d.created_at < CAST(:after_at AS timestamptz) "
    "OR (d.created_at = CAST(:after_at AS timestamptz) AND d.id > CAST(:after_id AS uuid))) "
    "ORDER BY d.created_at DESC, d.id LIMIT :n"
)
_CREATE = text(
    "SELECT ledger_create_debt(:id, :debtor, :creditor, :amount, :note, :hash) AS created"
)
_DECIDE = {
    "accept": text("SELECT ledger_accept_debt(:id)"),
    "reject": text("SELECT ledger_reject_debt(:id)"),
    "cancel": text("SELECT ledger_cancel_debt(:id)"),
}

Keys = dict[str, uuid.UUID]


def debt_hash(body: DebtCreateIn, note: str | None) -> bytes:
    """SHA-256 of the canonical JSON of a create: the sides, the amount and the cleaned note."""
    document = {
        "debtor_person_id": str(body.debtor_person_id),
        "creditor_person_id": str(body.creditor_person_id),
        "amount": body.amount,
        "note": note,
    }
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).digest()


class DebtService:
    def __init__(self, auth: AuthService) -> None:
        self.auth = auth

    @asynccontextmanager
    async def _me(self, member: Membership) -> AsyncIterator[tuple[AsyncSession, Keys]]:
        """The transaction of a confirmed member and the caller's person id."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            yield s, {"g": member.group_id, "me": roster.me.id}

    async def _debt(self, s: AsyncSession, keys: Keys, debt_id: uuid.UUID) -> dict[str, Any]:
        row = (await s.execute(_DEBT, {**keys, "id": debt_id})).mappings().first()
        if row is None:
            raise not_found()
        return dict(row)

    async def debts(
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

    async def create_debt(
        self, member: Membership, body: DebtCreateIn
    ) -> tuple[dict[str, Any], bool]:
        """Returns the debt and whether it was created (``False``: an exact replay)."""
        # The counter of the transfers: one limit for both.
        await self.auth.limiter.hit(
            "ledger-create:usr", str(member.user_id), *LEDGER_CREATE_PER_USER
        )
        note = clean_note(body.note)
        params = {
            "id": body.id,
            "debtor": body.debtor_person_id,
            "creditor": body.creditor_person_id,
            "amount": body.amount,
            "note": note,
            "hash": debt_hash(body, note),
        }
        async with self._me(member) as (s, keys):
            created = (await s.execute(_CREATE, params)).scalar_one()
            return await self._debt(s, keys, body.id), created

    async def decide(self, member: Membership, debt_id: uuid.UUID, action: str) -> dict[str, Any]:
        """``action``: accept, reject or cancel."""
        async with self._me(member) as (s, keys):
            await s.execute(_DECIDE[action], {"id": debt_id})
            return await self._debt(s, keys, debt_id)
