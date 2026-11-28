"""Helpers of the ledger tests: one standard event, raw posting as the application role and
what the journal holds (read as the superuser).

The standard event: Alice (organizer and payer of 4000), Bob, Carol and Bob's child (weight
500, borne by Bob), and one ``self`` guest of weight 500. Alice is charged 1000, Bob 1500,
Carol 1000, and the guest's 500 is a due held by Alice.
"""

import json
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import make_engine
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import World
from tests.expenses_helpers import add, lump
from tests.groups_helpers import User

TABLES = ("ledger_entries", "ledger_lines", "event_guest_dues")
CHARGES = {"alice": 1000, "bob": 1500, "carol": 1000}
# Balance = -sum(member lines): Alice paid 4000, is charged 1000 and holds the guest's 500.
BALANCES = {"alice": 2500, "bob": -1500, "carol": -1000}

SNAPSHOT = (
    "UPDATE event_attendees a SET "
    "weight_permille_snapshot = COALESCE(a.weight_override_permille, p.weight_permille), "
    "bearer_person_id_snapshot = COALESCE(a.bearer_override_person_id, p.bearer_person_id) "
    "FROM group_people p WHERE p.group_id = a.group_id AND p.id = a.person_id "
    "AND a.event_id = :e"
)
FINALIZE = "UPDATE events SET status = 'finalized', updated_at = now() WHERE id = :e"
POST = (
    "SELECT ledger_post_event(:e, CAST(CAST(:charges AS text) AS jsonb), "
    "CAST(CAST(:dues AS text) AS jsonb))"
)
REOPEN = "SELECT ledger_reopen_event(:e)"
MARK = "SELECT ledger_mark_guest_due(:e, :due, :received)"


@dataclass
class Standard:
    event: dict
    guest: dict
    expense: dict


async def standard(world: World, **fields: object) -> Standard:
    """The standard event, still ``scheduled``."""
    event = await world.event(world.alice, ("alice", "bob", "carol", "child"), **fields)
    guest = await world.guest(world.alice, event, weight_permille=500)
    expense = await add(world.alice, world, event, lump(world, {"alice": 4000}))
    return Standard(event, guest, expense)


def charges(world: World, amounts: dict[str, int] | None = None) -> list[dict]:
    amounts = CHARGES if amounts is None else amounts
    return [{"person_id": world.pid[name], "amount": a} for name, a in amounts.items()]


def dues(world: World, std: Standard, amounts: dict[str, int] | None = None) -> list[dict]:
    amounts = {"alice": 500} if amounts is None else amounts
    return [
        {"guest_id": std.guest["id"], "creditor_person_id": world.pid[name], "amount": a}
        for name, a in amounts.items()
    ]


def posting(event_id: str, charged: object, owed: object) -> dict:
    return {"e": event_id, "charges": json.dumps(charged), "dues": json.dumps(owed)}


async def finalize_in(s: AsyncSession, event_id: str, charged: object, owed: object) -> None:
    """What the service does, in the open transaction: snapshot, status, posting."""
    await s.execute(text(SNAPSHOT), {"e": event_id})
    await s.execute(text(FINALIZE), {"e": event_id})
    await s.execute(text(POST), posting(event_id, charged, owed))


async def finalize_standard(s: AsyncSession, world: World, std: Standard) -> None:
    await finalize_in(s, std.event["id"], charges(world), dues(world, std))


async def balances(db_env: DbEnv, world: World, account: str = "member") -> dict[str, int]:
    """``-sum(lines)`` per person of the world, zeros left out."""
    rows = await admin_query(
        db_env.admin_url,
        "SELECT person_id, -sum(amount) FROM ledger_lines WHERE account = :a GROUP BY 1",
        a=account,
    )
    names = {pid: name for name, pid in world.pid.items()}
    return {names[str(person)]: int(total) for person, total in rows if total}


async def entries(db_env: DbEnv, event_id: str) -> list[str]:
    """The kinds of the entries of an event, sorted."""
    rows = await admin_query(
        db_env.admin_url, "SELECT kind FROM ledger_entries WHERE event_id = :e", e=event_id
    )
    return sorted(kind for (kind,) in rows)


async def journal(db_env: DbEnv) -> list:
    """Every row of the three tables, to show that nothing changed."""
    return [
        await admin_query(db_env.admin_url, f"SELECT t::text FROM {t} t ORDER BY 1")  # noqa: S608
        for t in TABLES
    ]


async def state(db_env: DbEnv, event_id: str) -> tuple:
    """(status, finalized_at is set, attendances with a snapshot)."""
    ((row),) = await admin_query(
        db_env.admin_url,
        "SELECT e.status, e.finalized_at IS NOT NULL, "
        "(SELECT count(*) FROM event_attendees a WHERE a.event_id = e.id "
        "AND a.weight_permille_snapshot IS NOT NULL) FROM events e WHERE e.id = :e",
        e=event_id,
    )
    return row


async def due_ids(db_env: DbEnv, event_id: str) -> list[str]:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT id FROM event_guest_dues WHERE event_id = :e ORDER BY id",
        e=event_id,
    )
    return [str(due) for (due,) in rows]


async def broken(db_env: DbEnv) -> list[tuple]:
    """Rows that break the rules of the ledger. Must always be empty."""
    return await admin_query(
        db_env.admin_url,
        "SELECT t.id, 'unbalanced' FROM ledger_entries t WHERE (SELECT count(*) <> 0 "
        "AND sum(l.amount) = 0 FROM ledger_lines l WHERE l.entry_id = t.id) IS NOT TRUE "
        "UNION ALL SELECT e.id, 'unposted' FROM events e WHERE e.status = 'finalized' "
        "AND EXISTS (SELECT 1 FROM expenses x WHERE x.event_id = e.id "
        "AND x.deleted_at IS NULL) AND (SELECT count(*) FROM ledger_entries t "
        "WHERE t.event_id = e.id AND t.kind = 'event' AND NOT EXISTS ("
        "SELECT 1 FROM ledger_entries r WHERE r.reverses_entry_id = t.id)) <> 1 "
        "UNION ALL SELECT t.event_id, 'standing' FROM ledger_entries t "
        "JOIN events e ON e.id = t.event_id WHERE t.kind = 'event' AND e.status <> 'finalized' "
        "AND NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reverses_entry_id = t.id) "
        "UNION ALL SELECT d.id, 'due' FROM event_guest_dues d JOIN events e "
        "ON e.id = d.event_id WHERE e.status <> 'finalized'",
    )


@asynccontextmanager
async def owner_session(db_env: DbEnv):
    """One transaction of the schema owner, committed when the block ends cleanly."""
    engine = make_engine(db_env.owner_url, pooled=False)
    try:
        async with AsyncSession(engine) as s, s.begin():
            yield s
    finally:
        await engine.dispose()


async def bind(s: AsyncSession, user: User | str | None, group_id: str | None) -> None:
    """Set the tenant settings of an open transaction; ``None`` leaves one unset."""
    user_id = user.id if isinstance(user, User) else user
    for name, value in (("app.user_id", user_id), ("app.group_id", group_id)):
        if value is not None:
            await s.execute(text("SELECT set_config(:n, :v, true)"), {"n": name, "v": value})


def new_id() -> str:
    return str(uuid.uuid4())
