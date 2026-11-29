"""A reopen against the writes that could break it, in two raw sessions of the app role: one
holds its transaction open, the other has to wait for a lock and then judge what was
committed. Both orders, repeated."""

import asyncio

import pytest
from sqlalchemy import text

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    Sm,
    changed,
    outcome,
    paid,
    put,
    tenant,
    two_sessions,
    until_blocked,
    violations,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import (
    MARK,
    REOPEN,
    Standard,
    broken,
    charges,
    due_ids,
    dues,
    entries,
    finalize_in,
    standard,
    state,
)

ROUNDS = range(3)


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def std(world: World, app_sessionmaker: Sm) -> Standard:
    """The standard event, finalized, with Bob as a second payer."""
    std = await standard(world)
    body = changed(std.expense, payers=paid(world, {"alice": 3000, "bob": 1000}))
    r = await put(world.alice, world, std.event, std.expense, body)
    assert r.status_code == 200, r.text
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, std.event["id"], charges(world), dues(world, std))
    return std


# name: (who writes, statement, error of the other when the reopen is first, error of the
# reopen when the other is first). Bob pays; Carol only takes part.
OTHERS = {
    "a payer leaves": (
        "bob",
        "UPDATE group_people SET left_at = now() WHERE id = :bob",
        "opendong_member_is_payer",
        "opendong_reopen_member_left",
    ),
    "a member leaves": (
        "carol",
        "UPDATE group_people SET left_at = now() WHERE id = :carol",
        None,
        "opendong_reopen_member_left",
    ),
    "a payer deletes the account": (
        "bob",
        "UPDATE users SET deleted_at = now() WHERE id = :bob_user",
        "opendong_member_is_payer",
        "opendong_reopen_member_left",
    ),
    "a member deletes the account": (
        "carol",
        "UPDATE users SET deleted_at = now() WHERE id = :carol_user",
        None,
        "opendong_reopen_member_left",
    ),
}


def _params(world: World) -> dict:
    return {
        "bob": world.pid["bob"],
        "carol": world.pid["carol"],
        "bob_user": world.bob.id,
        "carol_user": world.carol.id,
    }


def _used(statement: str, params: dict) -> dict:
    return {k: v for k, v in params.items() if f":{k}" in statement}


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("race", OTHERS)
async def test_the_reopen_first(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, race: str, round_: int
) -> None:
    who, statement, refused, _ = OTHERS[race]
    async with two_sessions(world, app_sessionmaker, "alice", who) as (reopener, other):
        await reopener.execute(text(REOPEN), {"e": std.event["id"]})

        async def write() -> None:
            await other.execute(text(statement), _used(statement, _params(world)))
            await other.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        await reopener.commit()
        assert await waiting == refused
    assert await state(db_env, std.event["id"]) == ("scheduled", False, 0)
    assert await violations(db_env) == []
    assert await broken(db_env) == []


# Since 0013 a leave with a balance is refused at its own commit, so these cannot come first.
LEAVES = ("a payer leaves", "a member leaves")


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("race", LEAVES)
async def test_a_leave_first_is_refused_and_the_reopen_goes_through(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, race: str, round_: int
) -> None:
    who, statement, _, _ = OTHERS[race]
    async with two_sessions(world, app_sessionmaker, "alice", who) as (reopener, other):
        # The group first, as every path of the service: the open-state guard locks it.
        await other.execute(
            text("SELECT id FROM groups WHERE id = :g FOR NO KEY UPDATE"), {"g": world.group["id"]}
        )
        await other.execute(text(statement), _used(statement, _params(world)))

        async def reopen() -> None:
            await reopener.execute(text(REOPEN), {"e": std.event["id"]})
            await reopener.commit()

        waiting = asyncio.create_task(outcome(reopen()))
        await until_blocked(db_env, waiting)
        assert await outcome(other.commit()) == "opendong_member_open_state"
        assert await waiting is None
    assert await state(db_env, std.event["id"]) == ("scheduled", False, 0)
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("race", [r for r in OTHERS if r not in LEAVES])
async def test_the_other_first(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, race: str, round_: int
) -> None:
    who, statement, _, refused = OTHERS[race]
    async with two_sessions(world, app_sessionmaker, "alice", who) as (reopener, other):
        await other.execute(text(statement), _used(statement, _params(world)))

        async def reopen() -> None:
            await reopener.execute(text(REOPEN), {"e": std.event["id"]})
            await reopener.commit()

        waiting = asyncio.create_task(outcome(reopen()))
        await until_blocked(db_env, waiting)
        await other.commit()
        assert await waiting == refused
    assert await state(db_env, std.event["id"]) == ("finalized", True, 4)
    assert await entries(db_env, std.event["id"]) == ["event"]
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_two_reopens(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, round_: int
) -> None:
    async with two_sessions(world, app_sessionmaker, "alice", "alice") as (first, second):
        await first.execute(text(REOPEN), {"e": std.event["id"]})

        async def reopen() -> None:
            await second.execute(text(REOPEN), {"e": std.event["id"]})
            await second.commit()

        waiting = asyncio.create_task(outcome(reopen()))
        await until_blocked(db_env, waiting)
        await first.commit()
        assert await waiting == "opendong_reopen_not_finalized"
    assert await entries(db_env, std.event["id"]) == ["event", "event_reversal"]
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_a_finalize_waits_for_a_reopen(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, round_: int
) -> None:
    async with two_sessions(world, app_sessionmaker, "alice", "alice") as (first, second):
        await first.execute(text(REOPEN), {"e": std.event["id"]})

        async def finalize() -> None:
            # As the service: the group row first, then the event.
            await second.execute(text("SELECT id FROM groups FOR NO KEY UPDATE"))
            await finalize_in(second, std.event["id"], charges(world), dues(world, std))
            await second.commit()

        waiting = asyncio.create_task(outcome(finalize()))
        await until_blocked(db_env, waiting)
        await first.commit()
        assert await waiting is None
    assert await entries(db_env, std.event["id"]) == ["event", "event", "event_reversal"]
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("first", ["mark", "reopen"])
async def test_a_mark_against_a_reopen(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    first: str,
    round_: int,
) -> None:
    (due,) = await due_ids(db_env, std.event["id"])
    statements = {
        "mark": (text(MARK), {"e": std.event["id"], "due": due, "received": True}),
        "reopen": (text(REOPEN), {"e": std.event["id"]}),
    }
    second = "reopen" if first == "mark" else "mark"
    expected = {"mark": "opendong_reopen_due_received", "reopen": "opendong_ledger_not_found"}
    async with two_sessions(world, app_sessionmaker, "alice", "alice") as (one, two):
        await one.execute(*statements[first])

        async def write() -> None:
            await two.execute(*statements[second])
            await two.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        await one.commit()
        assert await waiting == expected[first]
    assert await broken(db_env) == []
    assert await admin_query(
        db_env.admin_url, "SELECT count(*) FROM event_guest_dues WHERE received_at IS NOT NULL"
    ) == [(1 if first == "mark" else 0,)]
