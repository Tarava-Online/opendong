"""The custodian guard, the release of a deleted account, the fund overview and the routes
that existed before the fund (ADR-0007). Wherever the point is the database, the writer is the
application role."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import make_engine
from app.errors import CHECK_VIOLATIONS
from tests.conftest import SERVER_DIR, DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, constraint, outcome, tenant, two_sessions, until_blocked
from tests.fund_helpers import (
    ACCEPT,
    CONFIRM,
    CREATE,
    OFFER,
    cash,
    create,
    custodian_of,
    deposit,
    fund_state,
    offered,
    refused,
    request,
    run,
    set_custodian,
    statuses,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import (
    balances,
    bind,
    broken,
    finalize_standard,
    standard,
    state,
)

HAS_CASH = "opendong_custodian_has_cash"
PENDING = "opendong_custodian_pending"
NO_DELETION = "opendong_release_without_deletion"
CHANGE = (
    "UPDATE groups SET custodian_person_id = CAST(:p AS uuid) WHERE id = app_current_group_id()"
)
RELEASE = "SELECT ledger_release_deleted_member()"
DELETE_ACCOUNT = "UPDATE users SET deleted_at = now() WHERE id = app_current_user_id()"
OVERVIEW = "SELECT cash, free_cash, deposits FROM app_fund_overview()"


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


def _to(world: World, name: str | None) -> dict:
    return {"p": None if name is None else world.pid[name]}


# ---------------------------------------------------------------- the custodian guard
@pytest.fixture(params=["cash", "pending"])
async def busy(request: pytest.FixtureRequest, world: World, app_sessionmaker: Sm) -> str:
    """The fund holds cash, or only waits for a confirmation; the constraint that says so."""
    if request.param == "cash":
        await deposit(world, app_sessionmaker, "bob", 100)
        return HAS_CASH
    await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    return PENDING


# What one transaction of the application does; each must leave the custodian as it was.
_BYPASSES = {
    "set another": ["to:dan"],
    "clear": ["to:None"],
    "clear, then set another": ["to:None", "to:dan"],
    "set another, then clear": ["to:dan", "to:None"],
    "change and change back": ["to:dan", "to:carol"],
    "clear and set the old one again": ["to:None", "to:carol"],
    "immediate before": ["SET CONSTRAINTS ALL IMMEDIATE", "to:dan"],
    "immediate after": ["to:dan", "SET CONSTRAINTS ALL IMMEDIATE"],
    "immediate, then deferred": [
        "SET CONSTRAINTS ALL IMMEDIATE",
        "SET CONSTRAINTS ALL DEFERRED",
        "to:dan",
    ],
    "named, then deferred again": [
        "to:dan",
        "SET CONSTRAINTS public.groups_custodian_guard DEFERRED",
    ],
    "deferred, change, immediate, deferred": [
        "SET CONSTRAINTS ALL DEFERRED",
        "to:None",
        "SET CONSTRAINTS ALL IMMEDIATE",
        "SET CONSTRAINTS ALL DEFERRED",
        "to:dan",
    ],
    "in a savepoint that is released": ["SAVEPOINT a", "to:dan", "RELEASE SAVEPOINT a"],
}


@pytest.mark.parametrize("case", _BYPASSES)
async def test_the_application_cannot_change_a_busy_custodian(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, busy: str, case: str
) -> None:
    before = await fund_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            for step in _BYPASSES[case]:
                if step.startswith("to:"):
                    name = step[3:]
                    await s.execute(text(CHANGE), _to(world, None if name == "None" else name))
                else:
                    await s.execute(text(step))
    assert constraint(excinfo) == busy, str(excinfo.value.orig)
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]
    assert await fund_state(db_env) == before


async def test_the_guard_judges_at_commit(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """Deferred: the update passes and the commit fails; what is cleared up by then counts."""
    await deposit(world, app_sessionmaker, "carol", 100)
    reached_commit = False
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(CHANGE), _to(world, "dan"))
            reached_commit = True
    assert reached_commit and constraint(excinfo) == HAS_CASH
    # The same change passes when nothing is left at commit.
    async with tenant(world, app_sessionmaker, "carol") as s:
        await s.execute(text(CHANGE), _to(world, "dan"))
        await s.execute(text(CHANGE), _to(world, "carol"))
        await s.execute(text(CREATE), request(world, "refund", "carol", 100))
    assert await cash(db_env, world.group["id"]) == 0


@pytest.mark.parametrize("name", ["dan", None])
async def test_an_idle_custodian_is_changed_directly(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, name: str | None
) -> None:
    await deposit(world, app_sessionmaker, "carol", 100)
    await create(world, app_sessionmaker, "carol", "refund", "carol", 100)
    await run(world, app_sessionmaker, "alice", CHANGE, _to(world, name))
    assert await custodian_of(db_env, world.group["id"]) == (world.pid[name] if name else None)


@asynccontextmanager
async def _superuser(db_env: DbEnv):
    """One transaction of the superuser, who may change its role inside it."""
    engine = make_engine(db_env.admin_url, pooled=False)
    try:
        async with AsyncSession(engine) as s, s.begin():
            yield s
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("writer", "committer", "passes"),
    [("opendong_owner", "opendong_app", True), ("opendong_app", "opendong_owner", False)],
)
async def test_the_when_clause_sees_the_role_of_the_update_not_of_the_commit(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    writer: str,
    committer: str,
    passes: bool,
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)

    async def change() -> None:
        async with _superuser(db_env) as s:
            await bind(s, world.alice, world.group["id"])
            await s.execute(text(f"SET LOCAL ROLE {writer}"))
            assert (await s.execute(text(CHANGE), _to(world, "dan"))).rowcount == 1
            await s.execute(text(f"SET LOCAL ROLE {committer}"))

    if passes:
        await change()
    else:
        with pytest.raises(DBAPIError) as excinfo:
            await change()
        assert constraint(excinfo) == HAS_CASH
    now = await custodian_of(db_env, world.group["id"])
    assert now == world.pid["dan" if passes else "carol"]


async def test_after_a_deleted_custodian_only_the_offer_names_the_next(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    assert (await world.carol.delete_account(confirm_balance=True)).status_code == 204
    assert await custodian_of(db_env, world.group["id"]) is None
    await refused(world, app_sessionmaker, "alice", CHANGE, _to(world, "dan"), HAS_CASH)
    await run(world, app_sessionmaker, "alice", OFFER, _to(world, "dan"))
    await run(world, app_sessionmaker, "dan", ACCEPT)
    assert await custodian_of(db_env, world.group["id"]) == world.pid["dan"]
    assert await cash(db_env, world.group["id"]) == 100


async def test_a_deletion_does_not_let_the_custodian_name_a_successor_in_two_steps(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The deleted custodian is cleared; setting another in the same transaction is judged
    by itself."""
    await deposit(world, app_sessionmaker, "bob", 100)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "carol") as s:
            await s.execute(text(CHANGE), _to(world, None))
            await s.execute(text(CHANGE), _to(world, "dan"))
            await s.execute(text(DELETE_ACCOUNT))
    assert constraint(excinfo) == HAS_CASH


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_the_custodian_guard_needs_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, isolation: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await bind(s, world.alice, world.group["id"])
            await s.execute(text(CHANGE), _to(world, "dan"))
    assert "needs the read committed isolation level" in str(excinfo.value.orig)
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]


@pytest.mark.parametrize("round_", range(3))
@pytest.mark.parametrize("first", ["the deposit", "the change"])
async def test_a_custodian_change_against_a_new_deposit(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, first: str, round_: int
) -> None:
    new = request(world, "deposit", "bob", 7)
    writes = {
        "the deposit": ("bob", CREATE, new),
        "the change": ("alice", CHANGE, _to(world, "dan")),
    }
    (second,) = set(writes) - {first}
    one_, two_ = writes[first], writes[second]
    async with two_sessions(world, app_sessionmaker, one_[0], two_[0]) as (one, two):
        await one.execute(text(one_[1]), one_[2])

        async def write() -> None:
            await two.execute(text(two_[1]), two_[2])
            await two.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        await one.commit()
        got = await waiting
    holder = await custodian_of(db_env, world.group["id"])
    ((recorded,),) = await admin_query(
        db_env.admin_url, "SELECT custodian_person_id::text FROM ledger_transfers"
    )
    if first == "the deposit":
        assert (got, holder, recorded) == (PENDING, world.pid["carol"], world.pid["carol"])
    else:
        assert (got, holder, recorded) == (None, world.pid["dan"], world.pid["dan"])


# ---------------------------------------------------------------- the release
@pytest.fixture
async def waiting(world: World, app_sessionmaker: Sm) -> dict[str, str]:
    """Carol holds the fund. Bob has a pending deposit and a pending refund that holds 300 of
    the 500 he deposited, he owes from the standard event, and he is offered the fund."""
    await deposit(world, app_sessionmaker, "bob", 500)
    refund = await create(world, app_sessionmaker, "carol", "refund", "bob", 300)
    std = await standard(world)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_standard(s, world, std)  # 200 of Bob's 1500 are covered
    mine = await create(world, app_sessionmaker, "bob", "deposit", "bob", 50)
    other = await create(world, app_sessionmaker, "alice", "deposit", "alice", 9)
    return {"refund": refund, "deposit": mine, "other": other}


async def _offer_row(db_env: DbEnv, world: World, name: str) -> None:
    """With something pending no offer can be made; the superuser stands in for the order."""
    await admin_query(
        db_env.admin_url,
        "INSERT INTO fund_custodian_offers (group_id, offered_person_id) VALUES (:g, :p)",
        g=world.group["id"],
        p=world.pid[name],
    )


async def _released(db_env: DbEnv) -> int:
    ((count,),) = await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM group_people WHERE ledger_released_at IS NOT NULL",
    )
    return count


@pytest.mark.parametrize("who", ["bob", "carol"])
async def test_a_release_with_the_deletion_cancels_what_waits_for_the_member(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict, who: str
) -> None:
    await _offer_row(db_env, world, "bob")
    async with tenant(world, app_sessionmaker, who) as s:
        await s.execute(text(RELEASE))
        await s.execute(text(DELETE_ACCOUNT))
    got = await statuses(db_env)
    cancelled = {name for name, i in waiting.items() if got[i] == "cancelled"}
    # Bob: his own two. Carol holds the fund: all three.
    assert cancelled == ({"refund", "deposit"} if who == "bob" else set(waiting))
    assert await offered(db_env) == ([] if who == "bob" else [world.pid["bob"]])
    # The cancelled refund freed Bob's deposit, and the cover step took it.
    assert await balances(db_env, world, "deposit") == {}
    assert (await balances(db_env, world))["bob"] == -1000
    assert await _released(db_env) == 1
    assert await broken(db_env) == []


async def test_a_release_touches_only_the_caller_of_the_bound_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict
) -> None:
    """Dan is no side of anything: nothing of others is cancelled."""
    async with tenant(world, app_sessionmaker, "dan") as s:
        await s.execute(text(RELEASE))
        await s.execute(text(DELETE_ACCOUNT))
    got = await statuses(db_env)
    assert [got[i] for i in waiting.values()] == ["pending"] * 3
    assert await admin_query(
        db_env.admin_url,
        "SELECT id::text FROM group_people WHERE ledger_released_at IS NOT NULL",
    ) == [(world.pid["dan"],)]


@pytest.mark.parametrize(
    ("user", "group"),
    [(None, None), ("bob", None), (None, "group"), ("eve", "group"), ("bob", "other")],
)
async def test_a_release_needs_an_active_member_of_the_bound_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict, user, group
) -> None:
    before = await fund_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await bind(
                s,
                getattr(world, user) if user else None,
                getattr(world, group)["id"] if group else None,
            )
            await s.execute(text(RELEASE))
    assert constraint(excinfo) == "opendong_ledger_not_found"
    assert await fund_state(db_env) == before


# What one transaction does besides the release; none of them deletes the account in it.
_NO_DELETION = {
    "nothing else": [],
    "another time of deletion": [
        "UPDATE users SET deleted_at = now() - interval '1 second' WHERE id = app_current_user_id()"
    ],
    "a deletion in a savepoint that is rolled back": [
        "SAVEPOINT a",
        DELETE_ACCOUNT,
        "ROLLBACK TO SAVEPOINT a",
    ],
    "deferred again": ["SET CONSTRAINTS ALL DEFERRED"],
}


@pytest.mark.parametrize("case", _NO_DELETION)
async def test_a_release_without_the_deletion_leaves_nothing_cancelled(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict, case: str
) -> None:
    await _offer_row(db_env, world, "bob")
    before = await fund_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "bob") as s:
            await s.execute(text(RELEASE))
            for statement in _NO_DELETION[case]:
                await s.execute(text(statement))
    assert constraint(excinfo) == NO_DELETION, str(excinfo.value.orig)
    assert await fund_state(db_env) == before
    assert await _released(db_env) == 0


@pytest.mark.parametrize("when", ["before", "after"])
async def test_a_release_cannot_be_checked_before_the_deletion(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict, when: str
) -> None:
    before = await fund_state(db_env)
    steps = [RELEASE, "SET CONSTRAINTS ALL IMMEDIATE", DELETE_ACCOUNT]
    if when == "before":
        steps[:2] = reversed(steps[:2])
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "bob") as s:
            for statement in steps:
                await s.execute(text(statement))
    assert constraint(excinfo) == NO_DELETION
    assert await fund_state(db_env) == before


@pytest.mark.parametrize("end", ["the transaction", "a savepoint"])
async def test_a_release_that_is_rolled_back_cancels_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict, end: str
) -> None:
    before = await fund_state(db_env)
    async with two_sessions(world, app_sessionmaker, "bob", "bob") as (s, _):
        if end == "a savepoint":
            await s.execute(text("SAVEPOINT a"))
        await s.execute(text(RELEASE))
        if end == "a savepoint":
            await s.execute(text("ROLLBACK TO SAVEPOINT a"))
            await s.commit()
        else:
            await s.rollback()
    assert await fund_state(db_env) == before
    assert await _released(db_env) == 0


async def test_an_earlier_deletion_does_not_carry_a_release(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict
) -> None:
    await admin_query(
        db_env.admin_url, "UPDATE users SET deleted_at = now() WHERE id = :u", u=world.bob.id
    )
    before = await fund_state(db_env)
    await refused(world, app_sessionmaker, "bob", RELEASE, None, NO_DELETION)
    assert await fund_state(db_env) == before


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_a_release_needs_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict, isolation: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await bind(s, world.bob, world.group["id"])
            await s.execute(text(RELEASE))
    assert "needs the read committed isolation level" in str(excinfo.value.orig)


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_the_release_guard_needs_read_committed(
    db_env: DbEnv, world: World, isolation: str
) -> None:
    """The owner writes the column here, so that the guard alone is what refuses."""
    with pytest.raises(DBAPIError) as excinfo:
        async with _superuser(db_env) as s:
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await s.execute(
                text("UPDATE group_people SET ledger_released_at = now() WHERE id = :p"),
                {"p": world.pid["bob"]},
            )
    assert "needs the read committed isolation level" in str(excinfo.value.orig)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE group_people SET ledger_released_at = now()",
        "UPDATE group_people SET ledger_released_at = NULL",
        "INSERT INTO group_people (group_id, kind, display_name, weight_permille, "
        "bearer_person_id, guardian_person_id, ledger_released_at) "
        "SELECT group_id, 'dependent', 'x', 1, id, id, now() FROM group_people "
        "WHERE user_id = app_current_user_id()",
    ],
)
async def test_the_app_cannot_write_the_release_column(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, app_sessionmaker, "alice", statement)
    assert "permission denied" in str(excinfo.value.orig)
    assert await _released(db_env) == 0


async def test_the_grants_on_group_people_changed_by_that_column_only(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT a.attname, "
        "has_column_privilege('opendong_app', 'public.group_people', a.attname, 'SELECT'), "
        "has_column_privilege('opendong_app', 'public.group_people', a.attname, 'INSERT'), "
        "has_column_privilege('opendong_app', 'public.group_people', a.attname, 'UPDATE') "
        "FROM pg_attribute a WHERE a.attrelid = 'public.group_people'::regclass "
        "AND a.attnum > 0 AND NOT a.attisdropped",
    )
    assert len(rows) == 12
    for name, *privileges in rows:
        inserts = name != "ledger_released_at"
        updates = name in {
            "display_name",
            "role",
            "weight_permille",
            "bearer_person_id",
            "guardian_person_id",
            "left_at",
        }
        assert privileges == [True, inserts, updates], name
    assert await admin_query(
        db_env.admin_url,
        "SELECT has_table_privilege('opendong_app', 'public.group_people', p) "
        "FROM unnest(ARRAY['INSERT', 'UPDATE', 'DELETE']) AS p",
    ) == [(False,), (False,), (False,)]


async def test_a_faked_deletion_cannot_be_taken_back(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The guards trust a deletion, so the application cannot undo one."""
    async with tenant(world, app_sessionmaker, "carol") as s:
        await s.execute(text(DELETE_ACCOUNT))
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "carol") as s:
            await s.execute(
                text("UPDATE users SET deleted_at = NULL WHERE id = app_current_user_id()")
            )
    assert "stays deleted" in str(excinfo.value.orig)


async def test_an_earlier_deletion_opens_no_exception(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    async with tenant(world, app_sessionmaker, "carol") as s:
        await s.execute(text(DELETE_ACCOUNT))
    await refused(world, app_sessionmaker, "alice", CHANGE, _to(world, None), HAS_CASH)
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]


async def test_a_new_custodian_is_an_active_member(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    assert (await world.dan.delete_account()).status_code == 204
    await refused(
        world, app_sessionmaker, "alice", CHANGE, _to(world, "dan"), "opendong_transfer_party"
    )
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]


# ---------------------------------------------------------------- the overview
@pytest.mark.parametrize(
    ("who", "sees"),
    [("carol", True), ("alice", False), ("bob", False), ("dan", False)],
)
async def test_only_the_current_custodian_reads_the_overview(
    world: World, app_sessionmaker: Sm, who: str, sees: bool
) -> None:
    await deposit(world, app_sessionmaker, "bob", 500)
    await deposit(world, app_sessionmaker, "alice", 20)
    async with tenant(world, app_sessionmaker, who) as s:
        rows = [tuple(r) for r in await s.execute(text(OVERVIEW))]
    expected = sorted(
        [
            {"person_id": world.pid["bob"], "deposit": 500},
            {"person_id": world.pid["alice"], "deposit": 20},
        ],
        key=lambda d: d["person_id"],
    )
    assert rows == ([(520, 0, expected)] if sees else [])


async def test_a_former_custodian_and_another_group_read_no_overview(
    world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 500)
    await run(world, app_sessionmaker, "alice", OFFER, _to(world, "dan"))
    await run(world, app_sessionmaker, "dan", ACCEPT)
    async with tenant(world, app_sessionmaker, "carol") as s:
        assert (await s.execute(text(OVERVIEW))).all() == []
    # Eve holds the fund of group B: she reads that one, and nothing with A in the settings.
    r = await world.eve.patch(
        f"/v1/groups/{world.other['id']}", {"custodian_person_id": world.pid["eve"]}
    )
    assert r.status_code == 200, r.text
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        assert [tuple(r) for r in await s.execute(text(OVERVIEW))] == [(0, 0, [])]
    for who, group in (("eve", world.group), ("dan", world.other)):
        async with tenant(world, app_sessionmaker, who, group) as s:
            assert (await s.execute(text(OVERVIEW))).all() == []


# ---------------------------------------------------------------- the routes of before
def _error(response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]


async def _group(db_env: DbEnv, world: World) -> tuple:
    return (
        await custodian_of(db_env, world.group["id"]),
        await admin_query(db_env.admin_url, "SELECT id, left_at FROM group_people ORDER BY id"),
    )


@pytest.mark.parametrize("name", ["dan", None])
async def test_the_group_route_cannot_change_a_busy_custodian(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, busy: str, name: str | None
) -> None:
    before = await _group(db_env, world)
    r = await world.alice.patch(
        f"/v1/groups/{world.group['id']}", {"custodian_person_id": _to(world, name)["p"]}
    )
    expected = "custodian_has_cash" if busy == HAS_CASH else "pending_fund_transfers"
    assert _error(r) == (409, expected)
    assert await _group(db_env, world) == before
    # The name alone, or the same custodian, is still accepted.
    r = await world.alice.patch(
        f"/v1/groups/{world.group['id']}",
        {"name": "New", "custodian_person_id": world.pid["carol"]},
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("how", ["leaves", "is removed"])
async def test_a_custodian_with_cash_neither_leaves_nor_is_removed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    before = await _group(db_env, world)
    if how == "leaves":
        r = await world.carol.leave(world.group)
    else:
        r = await world.alice.remove(world.group, world.pid["carol"])
    assert _error(r) == (409, "custodian_has_cash")
    assert await _group(db_env, world) == before


async def test_a_custodian_with_cash_deletes_the_account(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    mine = await create(world, app_sessionmaker, "bob", "deposit", "bob", 5)
    r = await world.carol.delete_account(confirm_balance=True)
    assert r.status_code == 204, r.text
    assert await custodian_of(db_env, world.group["id"]) is None
    assert (await statuses(db_env))[mine] == "cancelled"
    assert await cash(db_env, world.group["id"]) == 100
    await refused(
        world, app_sessionmaker, "bob", CREATE, request(world, "deposit", "bob", 1),
        "opendong_no_custodian",
    )  # fmt: skip


async def test_a_member_with_pending_transfers_deletes_the_account(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, waiting: dict
) -> None:
    await _offer_row(db_env, world, "bob")
    r = await world.bob.delete_account(confirm_balance=True)
    assert r.status_code == 204, r.text
    got = await statuses(db_env)
    assert (got[waiting["refund"]], got[waiting["deposit"]], got[waiting["other"]]) == (
        "cancelled",
        "cancelled",
        "pending",
    )
    assert await offered(db_env) == []
    assert (await balances(db_env, world))["bob"] == -1000
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]
    assert await _released(db_env) == 1
    await run(world, app_sessionmaker, "carol", CONFIRM, {"id": waiting["other"]})
    assert await broken(db_env) == []


async def test_the_routes_finalize_with_cover_and_reopen_against_the_fund(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    std = await standard(world)
    await deposit(world, app_sessionmaker, "bob", 1500)
    r = await world.alice.post(world.url(std.event, "/finalize"))
    assert r.status_code == 200, r.text
    assert "bob" not in await balances(db_env, world)
    await create(world, app_sessionmaker, "carol", "payout", "alice", 1500)
    before = await fund_state(db_env)
    r = await world.alice.post(world.url(std.event, "/reopen"))
    assert _error(r) == (409, "fund_insufficient")
    assert await fund_state(db_env) == before
    assert (await state(db_env, std.event["id"]))[0] == "finalized"


def test_every_refusal_of_0011_has_its_answer_or_is_a_defect() -> None:
    source = (SERVER_DIR / "migrations" / "versions" / "0011_fund.py").read_text()
    raised = {part.split('"')[0] for part in source.split('"opendong_')[1:]}
    # Only a defect of the server could cause these.
    defects = {"transfer_final", "release_without_deletion"}
    # Also the names in the two functions of 0010 whose text 0011 repeats.
    assert {f"opendong_{name}" for name in raised - defects} <= set(CHECK_VIOLATIONS)
    assert not {f"opendong_{name}" for name in defects} & set(CHECK_VIOLATIONS)
