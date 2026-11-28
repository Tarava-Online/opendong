"""Helpers of the expense tests: bodies, API calls and raw SQL as the application role.

Raw SQL runs in ``tenant_session`` over the app connection, so RLS, grants and triggers apply.
The superuser only prepares data and reads (it bypasses RLS and would prove nothing).
"""

import asyncio
import io
import uuid
from contextlib import asynccontextmanager

import httpx
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import make_engine, tenant_session
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import World
from tests.groups_helpers import User

Sm = async_sessionmaker[AsyncSession]
TABLES = ("expenses", "expense_payers", "expense_lines", "expense_revisions")


def base(world: World, event: dict, suffix: str = "") -> str:
    return world.url(event, f"/expenses{suffix}")


def url(world: World, event: dict, expense: dict, suffix: str = "") -> str:
    return base(world, event, f"/{expense['id']}{suffix}")


def paid(world: World, amounts: dict[str, int]) -> list[dict]:
    return [{"person_id": world.pid[name], "amount": a} for name, a in amounts.items()]


def lump(world: World, amounts: dict[str, int] | None = None, **fields: object) -> dict:
    amounts = amounts or {"alice": 1000}
    return {
        "id": str(uuid.uuid4()),
        "title": "Dinner",
        "category": "food",
        "kind": "lump",
        "amount": sum(amounts.values()),
        "payers": paid(world, amounts),
    } | fields


def line(name: str = "Bread", amount: int = 100, **fields: object) -> dict:
    return {"name": name, "amount": amount} | fields


def itemised(
    world: World,
    lines: list[dict] | None = None,
    payer: str = "alice",
    **fields: object,
) -> dict:
    lines = lines or [line("Bread", 100), line("Rice", 300)]
    adjustment = fields.get("adjustment", 0)
    total = sum(entry["amount"] for entry in lines) + int(adjustment)  # type: ignore[call-overload]
    return {
        "id": str(uuid.uuid4()),
        "title": "Market",
        "category": "groceries",
        "kind": "itemised",
        "lines": lines,
        "payers": paid(world, {payer: total}),
    } | fields


async def add(user: User, world: World, event: dict, body: dict | None = None) -> dict:
    r = await user.post(base(world, event), body or lump(world))
    assert r.status_code == 201, r.text
    return r.json()


def changed(expense: dict, **fields: object) -> dict:
    """The update body that keeps ``expense`` as it is, with ``fields`` replaced."""
    body = {
        "version": expense["version"],
        "title": expense["title"],
        "category": expense["category"],
        "kind": expense["kind"],
        "payers": [{"person_id": p["person_id"], "amount": p["amount"]} for p in expense["payers"]],
    }
    if expense["kind"] == "lump":
        body["amount"] = expense["amount"]
    else:
        body["lines"] = [dict(entry) for entry in expense["lines"]]
        body["adjustment"] = expense["adjustment"]
    body |= fields
    return {k: v for k, v in body.items() if v is not None}


async def put(user: User, world: World, event: dict, expense: dict, body: dict):
    return await user.call("PUT", url(world, event, expense), body)


async def remove(user: User, world: World, event: dict, expense: dict, version: int | None = None):
    version = expense["version"] if version is None else version
    return await user.delete(url(world, event, expense, f"?version={version}"))


async def stored(db_env: DbEnv) -> list:
    """Every expense row of every table, receipts last, as the superuser sees it."""
    return [
        await admin_query(db_env.admin_url, f"SELECT t::text FROM {t} t ORDER BY 1")  # noqa: S608
        for t in (*TABLES, "expense_receipts")
    ]


def jpeg(size: tuple[int, int] = (40, 30), color: tuple[int, int, int] = (10, 120, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


async def upload(
    user: User,
    world: World,
    event: dict,
    expense: dict | str,
    data: bytes | None = None,
    line_id: str | None = None,
) -> httpx.Response:
    expense_id = expense if isinstance(expense, str) else expense["id"]
    suffix = "" if line_id is None else f"?line_id={line_id}"
    return await user.api.client.post(
        base(world, event, f"/{expense_id}/receipts{suffix}"),
        files={"file": ("photo.jpg", jpeg() if data is None else data, "image/jpeg")},
        headers=user.api.bearer(user.tokens),
    )


async def attach(
    user: User, world: World, event: dict, expense: dict, line_id: str | None = None
) -> dict:
    """The expense after a receipt was added through the API."""
    r = await upload(user, world, event, expense, line_id=line_id)
    assert r.status_code == 201, r.text
    return r.json()


async def drop_receipt(
    user: User, world: World, event: dict, expense: dict, receipt_id: str
) -> httpx.Response:
    return await user.delete(url(world, event, expense, f"/receipts/{receipt_id}"))


async def object_keys(db_env: DbEnv) -> list[str]:
    rows = await admin_query(db_env.admin_url, "SELECT object_key FROM expense_receipts ORDER BY 1")
    return [key for (key,) in rows]


async def queued(db_env: DbEnv) -> list[str]:
    rows = await admin_query(db_env.admin_url, "SELECT key FROM pending_object_deletes ORDER BY 1")
    return [key for (key,) in rows]


INSERT_RECEIPT = (
    "INSERT INTO expense_receipts (id, group_id, event_id, expense_id, line_id, object_key, "
    "byte_size, width, height, uploaded_by_person_id) "
    "VALUES (:r, :g, :e, :x, :line, :key, :size, :width, :height, :me)"
)
DELETE_RECEIPT = "DELETE FROM expense_receipts WHERE event_id = :e AND expense_id = :x AND id = :r"
# The next version with another action and the content as it is.
NEXT_VERSION = (
    "UPDATE expenses SET version = version + 1, change_action = :a WHERE event_id = :e AND id = :x"
)


def receipt_values(world: World, uploader: str = "alice", **fields: object) -> dict:
    return {
        "r": str(uuid.uuid4()),
        "line": None,
        "key": f"receipts/{uuid.uuid4()}.jpg",
        "size": 10,
        "width": 1,
        "height": 1,
        "me": world.pid[uploader],
    } | fields


async def as_replica(db_env: DbEnv, *statements: tuple[str, dict]) -> None:
    """Superuser writes with every trigger and foreign key off: to set up states that the
    rules forbid or that would take too long through the API."""
    engine = make_engine(db_env.admin_url, pooled=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            for statement, params in statements:
                await conn.execute(text(statement), params)
    finally:
        await engine.dispose()


async def violations(db_env: DbEnv) -> list[tuple]:
    """Rows that break the money rules of a live expense (ADR-0006). Must always be empty."""
    return await admin_query(
        db_env.admin_url,
        "SELECT x.id, 'sum' FROM expenses x WHERE x.deleted_at IS NULL AND x.amount IS DISTINCT "
        "FROM (SELECT sum(p.amount) FROM expense_payers p WHERE p.expense_id = x.id "
        "AND p.event_id = x.event_id) "
        "UNION ALL SELECT x.id, 'lines' FROM expenses x WHERE x.deleted_at IS NULL "
        "AND x.kind = 'itemised' AND x.amount - x.adjustment IS DISTINCT FROM "
        "(SELECT sum(l.amount) FROM expense_lines l WHERE l.expense_id = x.id "
        "AND l.event_id = x.event_id) "
        "UNION ALL SELECT x.id, 'payer' FROM expenses x "
        "JOIN events e ON e.id = x.event_id "
        "JOIN expense_payers p ON p.event_id = x.event_id AND p.expense_id = x.id "
        "JOIN group_people g ON g.id = p.person_id "
        "WHERE x.deleted_at IS NULL AND e.status IN ('draft', 'scheduled') "
        "AND (g.left_at IS NOT NULL OR g.kind <> 'member' OR NOT EXISTS ("
        "SELECT 1 FROM event_attendees a WHERE a.event_id = x.event_id "
        "AND a.person_id = p.person_id)) "
        "UNION ALL SELECT x.id, 'cancelled' FROM expenses x JOIN events e ON e.id = x.event_id "
        "WHERE x.deleted_at IS NULL AND e.status = 'cancelled' "
        "UNION ALL SELECT x.id, 'revision' FROM expenses x WHERE x.version <> "
        "(SELECT count(*) FROM expense_revisions r WHERE r.event_id = x.event_id "
        "AND r.expense_id = x.id)",
    )


def tenant(world: World, sm: Sm, name: str, group: dict | None = None):
    group_id = uuid.UUID((group or world.group)["id"])
    return tenant_session(uuid.UUID(getattr(world, name).id), group_id, sessionmaker=sm)


def constraint(excinfo) -> str | None:
    return excinfo.value.orig.__cause__.constraint_name


INSERT_EXPENSE = (
    "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, adjustment, "
    "created_by_person_id, create_hash, version, change_action) VALUES (:x, :g, :e, 'raw', "
    "'other', :kind, :amount, :adjustment, :creator, sha256('raw'), 1, 'created')"
)
INSERT_PAYER = (
    "INSERT INTO expense_payers (group_id, event_id, expense_id, person_id, amount) "
    "VALUES (:g, :e, :x, :p, :amount)"
)
INSERT_LINE = (
    "INSERT INTO expense_lines (id, group_id, event_id, expense_id, position, name, amount) "
    "VALUES (gen_random_uuid(), :g, :e, :x, :position, 'raw', :amount)"
)
# The next version of the parent, with nothing else changed.
TOUCH = (
    "UPDATE expenses SET version = version + 1, change_action = 'updated' "
    "WHERE event_id = :e AND id = :x"
)
SOFT_DELETE = (
    "UPDATE expenses SET version = version + 1, change_action = 'deleted', deleted_at = now() "
    "WHERE event_id = :e AND id = :x"
)


def keys(world: World, event: dict, expense: dict | str) -> dict:
    expense_id = expense if isinstance(expense, str) else expense["id"]
    return {"g": world.group["id"], "e": event["id"], "x": expense_id}


async def run(s: AsyncSession, statement: str, params: dict) -> int:
    return (await s.execute(text(statement), params)).rowcount


async def raw_create(
    s: AsyncSession,
    world: World,
    event: dict,
    *,
    creator: str = "alice",
    payers: dict[str, int] | None = None,
    kind: str = "lump",
    amount: int = 1000,
    adjustment: int = 0,
    lines: tuple[int, ...] = (),
    expense_id: str | None = None,
) -> dict:
    """Parent, payers and lines in the open transaction; nothing is checked until commit."""
    expense_id = expense_id or str(uuid.uuid4())
    k = keys(world, event, expense_id)
    await run(
        s,
        INSERT_EXPENSE,
        k
        | {
            "kind": kind,
            "amount": amount,
            "adjustment": adjustment,
            "creator": world.pid[creator],
        },
    )
    for name, share in ({"alice": amount} if payers is None else payers).items():
        await run(s, INSERT_PAYER, k | {"p": world.pid[name], "amount": share})
    for position, value in enumerate(lines, 1):
        await run(s, INSERT_LINE, k | {"position": position, "amount": value})
    return {"id": expense_id, "version": 1}


async def until_blocked(db_env: DbEnv, task: asyncio.Task) -> None:
    """Wait until a backend of the application waits for a lock; ``task`` must not be done."""
    for _ in range(200):
        assert not task.done(), "expected to wait for a lock"
        ((waiting,),) = await admin_query(
            db_env.admin_url,
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE usename = 'opendong_app' AND wait_event_type = 'Lock'",
        )
        if waiting:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("nothing waited for a lock")


@asynccontextmanager
async def two_sessions(world: World, sm: Sm, first: str, second: str):
    """Two open transactions of the app role, committed by the test itself."""
    sessions = []
    try:
        for name in (first, second):
            session = sm()
            sessions.append(session)
            await session.execute(
                text(
                    "SELECT set_config('app.user_id', :u, true), "
                    "set_config('app.group_id', :g, true)"
                ),
                {"u": getattr(world, name).id, "g": world.group["id"]},
            )
        yield sessions
    finally:
        for session in sessions:
            await session.close()


async def outcome(awaitable) -> str | None:
    """``None`` on success, else the constraint name of the database error (or its text)."""
    try:
        await awaitable
    except DBAPIError as exc:
        return exc.orig.__cause__.constraint_name or str(exc.orig)
    return None
