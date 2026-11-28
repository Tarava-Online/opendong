"""Two writes of the fund in two raw sessions of the application role: one holds its
transaction open, the other has to wait for the group lock and then judge what was committed.
Repeated."""

import asyncio

import pytest
from sqlalchemy import text

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, outcome, tenant, two_sessions, until_blocked
from tests.fund_helpers import (
    ACCEPT,
    CANCEL,
    CONFIRM,
    CREATE,
    OFFER,
    REJECT,
    cash,
    create,
    custodian_of,
    deposit,
    request,
    run,
    set_custodian,
    statuses,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import REOPEN, balances, broken, finalize_standard, standard, state

ROUNDS = range(3)


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


async def _race(db_env: DbEnv, world: World, sm: Sm, first: tuple, second: tuple) -> str | None:
    """``first`` and ``second`` are (caller, statement, parameters). The second has to wait;
    its outcome after the first commits."""
    async with two_sessions(world, sm, first[0], second[0]) as (one, two):
        await one.execute(text(first[1]), first[2])

        async def write() -> None:
            await two.execute(text(second[1]), second[2])
            await two.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        await one.commit()
        return await waiting


async def _entry_kinds(db_env: DbEnv) -> list[str]:
    rows = await admin_query(db_env.admin_url, "SELECT kind FROM ledger_entries ORDER BY 1")
    return [kind for (kind,) in rows]


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (("carol", CONFIRM), None),  # a repeat
        (("carol", REJECT), "opendong_transfer_not_pending"),
        (("bob", CANCEL), "opendong_transfer_not_pending"),
    ],
)
async def test_two_decisions_of_one_transfer(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    second: tuple[str, str],
    expected: str | None,
    round_: int,
) -> None:
    keys = {"id": await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)}
    got = await _race(db_env, world, app_sessionmaker, ("carol", CONFIRM, keys), (*second, keys))
    assert got == expected
    assert await _entry_kinds(db_env) == ["deposit"]
    assert await cash(db_env, world.group["id"]) == 100


@pytest.fixture
async def funded(world: World, app_sessionmaker: Sm) -> str:
    """Bob's deposit covered his debt at the finalize: free cash 1500, all owed to Alice."""
    std = await standard(world)
    await deposit(world, app_sessionmaker, "bob", 1500)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_standard(s, world, std)
    return std.event["id"]


@pytest.mark.parametrize("round_", ROUNDS)
async def test_two_payouts_against_the_same_free_cash(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, funded: str, round_: int
) -> None:
    first = request(world, "payout", "alice", 1000)
    second = request(world, "payout", "alice", 501)
    got = await _race(
        db_env, world, app_sessionmaker, ("carol", CREATE, first), ("carol", CREATE, second)
    )
    assert got == "opendong_fund_insufficient"
    assert set(await statuses(db_env)) >= {first["id"]}
    assert second["id"] not in await statuses(db_env)


@pytest.mark.parametrize("round_", ROUNDS)
async def test_the_reopen_before_a_payout(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, funded: str, round_: int
) -> None:
    payout = request(world, "payout", "alice", 1500)
    got = await _race(
        db_env, world, app_sessionmaker,
        ("alice", REOPEN, {"e": funded}), ("carol", CREATE, payout),
    )  # fmt: skip
    assert got == "opendong_fund_insufficient"
    assert (await state(db_env, funded))[0] == "scheduled"
    assert await balances(db_env, world, "deposit") == {"bob": 1500}
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_a_payout_before_the_reopen(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, funded: str, round_: int
) -> None:
    payout = request(world, "payout", "alice", 1500)
    got = await _race(
        db_env, world, app_sessionmaker,
        ("carol", CREATE, payout), ("alice", REOPEN, {"e": funded}),
    )  # fmt: skip
    assert got == "opendong_fund_insufficient"
    assert (await state(db_env, funded))[0] == "finalized"
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_a_confirmation_before_the_accept(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, round_: int
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["dan"]})
    pending = {"id": await create(world, app_sessionmaker, "bob", "deposit", "bob", 5)}
    got = await _race(
        db_env, world, app_sessionmaker, ("carol", CONFIRM, pending), ("dan", ACCEPT, {})
    )
    assert got is None
    assert await custodian_of(db_env, world.group["id"]) == world.pid["dan"]
    assert await cash(db_env, world.group["id"]) == 105


@pytest.mark.parametrize("round_", ROUNDS)
async def test_the_accept_before_a_confirmation_by_the_old_custodian(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, round_: int
) -> None:
    """Nothing is pending at an accept, so the late write is a repeat of a decision."""
    old = {"id": await deposit(world, app_sessionmaker, "bob", 100)}
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["dan"]})
    got = await _race(db_env, world, app_sessionmaker, ("dan", ACCEPT, {}), ("carol", CONFIRM, old))
    assert got is None
    assert await _entry_kinds(db_env) == ["deposit"]


@pytest.mark.parametrize("round_", ROUNDS)
async def test_the_accept_before_a_new_deposit(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, round_: int
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["dan"]})
    new = request(world, "deposit", "bob", 7)
    got = await _race(db_env, world, app_sessionmaker, ("dan", ACCEPT, {}), ("bob", CREATE, new))
    assert got is None
    # It was recorded for who holds the fund after the lock.
    assert await admin_query(
        db_env.admin_url,
        "SELECT custodian_person_id::text, status FROM ledger_transfers WHERE id = :i",
        i=new["id"],
    ) == [(world.pid["dan"], "pending")]


@pytest.mark.parametrize("round_", ROUNDS)
async def test_a_new_deposit_before_the_accept(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, round_: int
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["dan"]})
    new = request(world, "deposit", "bob", 7)
    got = await _race(db_env, world, app_sessionmaker, ("bob", CREATE, new), ("dan", ACCEPT, {}))
    assert got == "opendong_offer_pending"
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]
