"""The caller's own side of the group ledger and of the settlement plan (ADR-0007). All SQL is
constant text with bound parameters.

Row-level security shows a caller their own journal lines only; the queries say so too. The
plan is the exception: see ``visible_transfers``. Nothing here logs amounts, names or cards.
"""

import base64
import binascii
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import text

from app.auth.service import AuthService
from app.db import tenant_session
from app.errors import ApiError
from app.groups.membership import not_found, read_roster
from app.groups.service import Membership
from app.ledger.settlement import Transfer, plan

# Whether the caller may confirm or reject the transfer ``t`` of the group ``g`` now: what the
# decision functions of the database allow. The recorded custodian decides a deposit only while
# they hold the fund; every other kind, the receiver.
CALLER_CONFIRMS = (
    "t.status = 'pending' AND COALESCE(CASE t.kind "
    "WHEN 'deposit' THEN t.custodian_person_id = :me AND g.custodian_person_id = :me "
    "ELSE t.to_person_id = :me END, false)"
)
# One statement, so one snapshot. Constants only: no caller input reaches the text.
_BALANCE = text(  # nosemgrep: avoid-sqlalchemy-text
    "SELECT COALESCE(-sum(amount) FILTER (WHERE account = 'member'), 0) AS balance, "  # noqa: S608  # nosec B608
    "COALESCE(-sum(amount) FILTER (WHERE account = 'deposit'), 0) AS deposit, "
    "(SELECT count(*) FROM ledger_transfers t JOIN groups g ON g.id = t.group_id "
    f"WHERE t.group_id = :g AND {CALLER_CONFIRMS}) "
    "+ (SELECT count(*) FROM ledger_debts d WHERE d.group_id = :g "
    "AND d.status = 'pending' AND d.debtor_person_id = :me) AS waiting_for_me "
    "FROM ledger_lines WHERE group_id = :g AND person_id = :me"
)
# The amount is the change of the caller's balance or deposit: the journal line negated. The
# events policy returns the event only while the caller may see it; the lateral lookup applies
# it to the events of this page alone. The two sides of a payment, deposit, refund, payout or
# personal debt come from its own row, under the policies of those tables: a caller who may not
# read that row gets none. Other kinds have no counterpart.
_ENTRIES = text(
    "WITH page AS MATERIALIZED ("
    "SELECT l.id, t.kind, l.account, l.component, -l.amount AS amount, t.group_id, "
    "t.event_id, t.transfer_id, t.debt_id, t.created_at "
    "FROM ledger_lines l "
    "JOIN ledger_entries t ON t.group_id = l.group_id AND t.id = l.entry_id "
    "WHERE l.group_id = :g AND l.person_id = :me "
    "AND (CAST(:after_at AS timestamptz) IS NULL "
    "OR t.created_at < CAST(:after_at AS timestamptz) "
    "OR (t.created_at = CAST(:after_at AS timestamptz) AND l.id > CAST(:after_id AS uuid))) "
    "ORDER BY t.created_at DESC, l.id LIMIT :n) "
    "SELECT page.*, ev.id AS seen_event_id, ev.name AS event_name, "
    "party.found AS has_parties, party.from_person_id, party.to_person_id FROM page "
    "LEFT JOIN LATERAL (SELECT e.id, e.name FROM events e "
    "WHERE e.group_id = page.group_id AND e.id = page.event_id) ev ON true "
    "LEFT JOIN LATERAL ("
    "SELECT true AS found, x.from_person_id, x.to_person_id FROM ledger_transfers x "
    "WHERE x.group_id = page.group_id AND x.id = page.transfer_id "
    "AND page.kind IN ('payment', 'deposit', 'refund', 'payout') "
    "UNION ALL SELECT true, d.debtor_person_id, d.creditor_person_id FROM ledger_debts d "
    "WHERE d.group_id = page.group_id AND d.id = page.debt_id AND page.kind = 'debt'"
    ") party ON true "
    "ORDER BY page.created_at DESC, page.id"
)


# One statement, so one snapshot for the inputs of the plan, the custodian and the caller's
# confirmed balance. app_settlement_inputs() has a row for an active member only.
_SETTLEMENT = text(
    "SELECT g.custodian_person_id, s.free_cash, s.balances, "
    "(SELECT COALESCE(-sum(l.amount), 0) FROM ledger_lines l WHERE l.group_id = g.id "
    "AND l.person_id = :me AND l.account = 'member') AS balance, "
    "(SELECT COALESCE(-sum(l.amount), 0) FROM ledger_lines l WHERE l.group_id = g.id "
    "AND l.person_id = :me AND l.account = 'deposit') AS deposit "
    "FROM groups g CROSS JOIN app_settlement_inputs() s WHERE g.id = :g"
)
# No row: the database does not give this caller that account now.
_PAYEE = text("SELECT payment_card, iban FROM app_payee_account(:p)")


def visible_transfers(
    transfers: list[Transfer], me: uuid.UUID, custodian: uuid.UUID | None
) -> list[Transfer]:
    """The transfers of the plan the caller may see: those they pay or receive and, for the
    current custodian, all that the fund pays.

    The database gives the balances of the whole group to the service, so this filter is the
    one place where privacy does not rest on the database (ADR-0007, "Who sees what").
    """
    return [
        t
        for t in transfers
        if t.from_person_id == me
        or t.to_person_id == me
        or (t.from_person_id is None and me == custodian)
    ]


def encode_cursor(at: datetime, line_id: uuid.UUID) -> str:
    """Only the sort keys of the last line sent: a made-up cursor moves the position and
    widens nothing, because every page is filtered again."""
    raw = f"{at.isoformat()}|{line_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        at, _, line_id = raw.decode("ascii").partition("|")
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None or not 2000 <= moment.year <= 9000:
            raise ValueError("not a time of the journal")
        return moment, uuid.UUID(line_id)
    except (ValueError, binascii.Error):  # UnicodeError is a ValueError
        raise ApiError(400, "invalid_cursor") from None


class LedgerService:
    def __init__(self, auth: AuthService) -> None:
        self.auth = auth

    @asynccontextmanager
    async def _me(self, member: Membership):
        """The transaction of a confirmed member and the caller's person id."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            yield s, {"g": member.group_id, "me": roster.me.id}

    async def my_balance(self, member: Membership) -> dict[str, int]:
        async with self._me(member) as (s, keys):
            row = (await s.execute(_BALANCE, keys)).one()
        return {
            "balance": int(row.balance),
            "deposit": int(row.deposit),
            "waiting_for_me": row.waiting_for_me,
        }

    async def my_settlement(self, member: Membership) -> dict[str, Any]:
        """The caller's part of the settlement plan. Nothing of the rest leaves this method."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            me = roster.me.id
            row = (await s.execute(_SETTLEMENT, {"g": member.group_id, "me": me})).first()
            if row is None:
                raise not_found()
            balances = {uuid.UUID(b["person_id"]): b["balance"] for b in row.balances}
            active = {p.id for p in roster.members()}
            # A custodian who is no longer an active member counts as no custodian.
            custodian = row.custodian_person_id if row.custodian_person_id in active else None
            suggested = plan(balances, row.free_cash, inactive=balances.keys() - active)
            # A label only, never an input of the plan: members name their bearer alone, so a
            # pairing that depended on it would let them pick whose balance and card they see.
            bearers = {p.id: p.bearer_person_id for p in roster.members()}
            transfers = []
            for t in visible_transfers(suggested, me, custodian):
                payer = custodian if t.from_person_id is None else t.from_person_id
                account = None
                # A card goes to who pays it: the caller, also as the custodian for the fund.
                if payer == me:
                    found = (await s.execute(_PAYEE, {"p": t.to_person_id})).mappings().first()
                    account = None if found is None else dict(found)
                transfers.append(
                    {
                        "from": {
                            "kind": "fund" if t.from_person_id is None else "member",
                            "person_id": payer,
                        },
                        "to": {"kind": "member", "person_id": t.to_person_id},
                        "amount": t.amount,
                        "household": t.from_person_id in bearers
                        and bearers[t.from_person_id] == bearers.get(t.to_person_id),
                        "payee_account": account,
                    }
                )
        return {"balance": int(row.balance), "deposit": int(row.deposit), "transfers": transfers}

    async def my_entries(
        self, member: Membership, limit: int, cursor: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        async with self._me(member) as (s, keys):
            after_at, after_id = (None, None) if cursor is None else decode_cursor(cursor)
            params = {**keys, "after_at": after_at, "after_id": after_id, "n": limit + 1}
            rows = (await s.execute(_ENTRIES, params)).mappings().all()
        page = [
            {
                **row,
                "event": None
                if row["seen_event_id"] is None
                else {"id": row["seen_event_id"], "name": row["event_name"]},
                "parties": None
                if not row["has_parties"]
                else {
                    "from_person_id": row["from_person_id"],
                    "to_person_id": row["to_person_id"],
                },
            }
            for row in rows[:limit]
        ]
        more = len(rows) > limit
        next_cursor = encode_cursor(page[-1]["created_at"], page[-1]["id"]) if more else None
        return page, next_cursor
