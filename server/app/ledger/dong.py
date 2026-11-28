"""The dong of one event (ADR-0007): what the engine is fed, the posting at finalize and the
view of ``GET .../dong``. Runs in the open transaction of a caller who sees the event; all SQL
is constant text with bound parameters.

For a finalized event the money comes from the ledger: ``paid``, ``charged`` and
``guest_held`` are those of the posted lines and the dues are the stored rows, so the view says
what the journal says even after a later change of the engine. Only the shares of the single
participants are computed again, from the snapshot.
"""

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ledger.engine import Attendance, DongInput, DongResult, Guest, Payment, compute

# What each payer paid over the live expenses. The payers come from app_expense_list_extras(),
# which judges visibility once, not once per payer row (ADR-0006).
_PAYMENTS = text(
    "SELECT CAST(t.payer ->> 'person_id' AS uuid) AS person_id, "
    "CAST(sum(CAST(t.payer ->> 'amount' AS bigint)) AS bigint) AS amount "
    "FROM expenses x "
    "JOIN app_expense_list_extras(CAST(:e AS uuid)) l ON l.expense_id = x.id "
    "CROSS JOIN LATERAL jsonb_array_elements(l.payers) AS t(payer) "
    "WHERE x.group_id = :g AND x.event_id = :e AND x.deleted_at IS NULL "
    "GROUP BY 1"
)
_POST = text(
    "SELECT ledger_post_event(:e, CAST(CAST(:charges AS text) AS jsonb), "
    "CAST(CAST(:dues AS text) AS jsonb))"
)
# Only the member lines of the standing event entry, for whoever sees the event.
_POSTED = text("SELECT person_id, component, amount FROM app_event_posted_lines(:e)")
_DUES = text(
    "SELECT id, guest_id, creditor_person_id, amount, received_at FROM event_guest_dues "
    "WHERE group_id = :g AND event_id = :e ORDER BY guest_id, amount DESC, creditor_person_id"
)
_DUE = text(
    "SELECT id, guest_id, creditor_person_id, amount, received_at FROM event_guest_dues "
    "WHERE group_id = :g AND event_id = :e AND id = :d"
)

Rows = Sequence[Mapping[str, Any]]
_COMPONENTS = ("paid", "charged", "guest_held")


def engine_result(attendees: Rows, guests: Rows, payments: Sequence[Payment]) -> DongResult:
    """``attendees`` carry the effective (after finalize: the snapshot) weight and bearer."""
    return compute(
        DongInput(
            attendances=[
                Attendance(a["person_id"], a["weight_permille"], a["bearer_person_id"])
                for a in attendees
            ],
            guests=[
                Guest(g["id"], g["weight_permille"], g["mode"], g["sponsor_person_id"])
                for g in guests
            ],
            payments=payments,
        )
    )


async def _live_payments(s: AsyncSession, keys: dict[str, uuid.UUID]) -> list[Payment]:
    rows = (await s.execute(_PAYMENTS, keys)).all()
    return [Payment(row.person_id, row.amount) for row in rows]


async def post_event(
    s: AsyncSession, keys: dict[str, uuid.UUID], attendees: Rows, guests: Rows
) -> None:
    """The posting of a finalize, in its transaction. The database takes the paid amounts
    from the expenses itself and checks everything it is given."""
    result = engine_result(attendees, guests, await _live_payments(s, keys))
    charges = [
        {"person_id": str(p.person_id), "amount": p.charged} for p in result.persons if p.charged
    ]
    dues = [
        {
            "guest_id": str(d.guest_id),
            "creditor_person_id": str(d.creditor_person_id),
            "amount": d.amount,
        }
        for d in result.guest_dues
    ]
    await s.execute(
        _POST, {"e": keys["e"], "charges": json.dumps(charges), "dues": json.dumps(dues)}
    )


def _due_view(row: Mapping[str, Any], me: uuid.UUID) -> dict[str, Any]:
    return {**row, "can_mark": row["creditor_person_id"] == me}


async def one_due(
    s: AsyncSession, keys: dict[str, uuid.UUID], due_id: uuid.UUID, me: uuid.UUID
) -> dict[str, Any] | None:
    row = (await s.execute(_DUE, {**keys, "d": due_id})).mappings().first()
    return None if row is None else _due_view(row, me)


def _participants(attendees: Rows, guests: Rows, result: DongResult) -> list[dict[str, Any]]:
    shares = {a.person_id: a.share for a in result.attendance_shares}
    guest_shares = {g.guest_id: g.share for g in result.guest_shares}
    return [
        {
            "kind": "attendee",
            "id": a["person_id"],
            "weight_permille": a["weight_permille"],
            "bearer_person_id": a["bearer_person_id"],
            "guest_mode": None,
            "share": shares[a["person_id"]],
        }
        for a in attendees
    ] + [
        {
            "kind": "guest",
            "id": g["id"],
            "weight_permille": g["weight_permille"],
            "bearer_person_id": g["sponsor_person_id"],
            "guest_mode": g["mode"],
            "share": guest_shares[g["id"]],
        }
        for g in guests
    ]


def _bearer(person_id: uuid.UUID, paid: int, charged: int, guest_held: int) -> dict[str, Any]:
    return {
        "person_id": person_id,
        "paid": paid,
        "charged": charged,
        "guest_held": guest_held,
        "net": paid - charged,
    }


async def preview(
    s: AsyncSession, keys: dict[str, uuid.UUID], attendees: Rows, guests: Rows
) -> dict[str, Any]:
    """A ``scheduled`` event, from the live values. A due has no id yet."""
    result = engine_result(attendees, guests, await _live_payments(s, keys))
    return {
        "preview": True,
        "total": result.total,
        "participants": _participants(attendees, guests, result),
        "bearers": [_bearer(p.person_id, p.paid, p.charged, p.guest_held) for p in result.persons],
        "guest_dues": [
            {
                "id": None,
                "guest_id": d.guest_id,
                "creditor_person_id": d.creditor_person_id,
                "amount": d.amount,
                "received_at": None,
                "can_mark": False,
            }
            for d in result.guest_dues
        ],
    }


async def posted(
    s: AsyncSession,
    keys: dict[str, uuid.UUID],
    attendees: Rows,
    guests: Rows,
    me: uuid.UUID,
) -> dict[str, Any]:
    """A ``finalized`` event: the ledger and the stored dues, and shares from the snapshot."""
    ledger: dict[uuid.UUID, dict[str, int]] = {}
    for row in (await s.execute(_POSTED, {"e": keys["e"]})).all():
        amounts = ledger.setdefault(row.person_id, dict.fromkeys(_COMPONENTS, 0))
        amounts[row.component] += row.amount
    paid = [Payment(person, a["paid"]) for person, a in ledger.items() if a["paid"]]
    result = engine_result(attendees, guests, paid)
    # A bearer whose share is 0 has no line and is listed with zeros, as in the preview.
    people = sorted(ledger.keys() | {p.person_id for p in result.persons}, key=str)
    nothing = dict.fromkeys(_COMPONENTS, 0)
    dues = (await s.execute(_DUES, keys)).mappings().all()
    return {
        "preview": False,
        "total": sum(p.amount for p in paid),
        "participants": _participants(attendees, guests, result),
        "bearers": [_bearer(p, **ledger.get(p, nothing)) for p in people],
        "guest_dues": [_due_view(row, me) for row in dues],
    }
