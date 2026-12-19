"""An answer to a bearer request against what could change its meaning (ADR-0017), both
orders. A third transaction holds the group row, the two requests queue behind it in a known
order, and the second one has to judge what the first one committed."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
import pytest
from sqlalchemy import text

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, add, lump, tenant
from tests.groups_helpers import User, Users
from tests.ledger_helpers import balances, broken

ORDERS = [False, True]
Call = Callable[[], Awaitable[httpx.Response]]


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def _waiting(db_env: DbEnv, count: int, task: asyncio.Task) -> None:
    for _ in range(250):
        assert not task.done(), "expected to wait for a lock"
        ((waiting,),) = await admin_query(
            db_env.admin_url,
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE usename = 'opendong_app' AND wait_event_type = 'Lock'",
        )
        if waiting >= count:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"fewer than {count} backends waited for a lock")


async def _in_order(
    db_env: DbEnv, world: World, sm: Sm, first: Call, second: Call
) -> tuple[int, int]:
    tasks: list[asyncio.Task] = []
    try:
        async with tenant(world, sm, "alice") as s:
            await s.execute(
                text("SELECT id FROM groups WHERE id = :g FOR NO KEY UPDATE"),
                {"g": world.group["id"]},
            )
            for count, call in enumerate((first, second), 1):
                tasks.append(asyncio.create_task(call()))
                await _waiting(db_env, count, tasks[-1])
            await s.rollback()
        one, two = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
    return one.status_code, two.status_code


async def _ask(world: World, user: User, who: str, to: str) -> str:
    r = await user.person(world.group, world.pid[who], bearer_person_id=world.pid[to])
    assert r.status_code == 200, r.text
    return r.json()["bearer_request"]["id"]


async def _bearer(world: World, who: str) -> str:
    return (await world.alice.people(world.group))[world.pid[who]]["bearer_person_id"]


async def _spent(world: World) -> dict:
    event = await world.event(world.alice, ("alice", "bob"))
    await add(world.alice, world, event, lump(world, {"alice": 2000}))
    return event


async def _charged(db_env: DbEnv, world: World) -> dict[str, int]:
    after = {name: value for name, value in (await balances(db_env, world)).items() if value}
    assert sum(after.values()) == 0
    assert await broken(db_env) == []
    return after


@pytest.mark.parametrize("finalize_first", ORDERS)
async def test_accept_and_finalize(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, finalize_first: bool
) -> None:
    event = await _spent(world)
    request = await _ask(world, world.bob, "bob", "carol")
    calls: list[Call] = [
        lambda: world.carol.accept(world.group, request),
        lambda: world.alice.post(world.url(event, "/finalize")),
    ]
    if finalize_first:
        calls.reverse()
    results = await _in_order(db_env, world, app_sessionmaker, *calls)
    assert results == ((200, 204) if finalize_first else (204, 200))
    charged = "bob" if finalize_first else "carol"
    assert await _charged(db_env, world) == {"alice": 1000, charged: -1000}


@pytest.mark.parametrize("finalize_first", ORDERS)
async def test_withdraw_and_finalize(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, finalize_first: bool
) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    assert (await world.carol.accept(world.group, request)).status_code == 204
    event = await _spent(world)
    calls: list[Call] = [
        lambda: world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"]),
        lambda: world.alice.post(world.url(event, "/finalize")),
    ]
    if finalize_first:
        calls.reverse()
    assert await _in_order(db_env, world, app_sessionmaker, *calls) == (200, 200)
    charged = "carol" if finalize_first else "bob"
    assert await _charged(db_env, world) == {"alice": 1000, charged: -1000}


@pytest.mark.parametrize("cancel_first", ORDERS)
async def test_accept_and_cancel(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, cancel_first: bool
) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    calls: list[Call] = [
        lambda: world.carol.accept(world.group, request),
        lambda: world.bob.cancel(world.group, request),
    ]
    if cancel_first:
        calls.reverse()
    assert await _in_order(db_env, world, app_sessionmaker, *calls) == (204, 409)
    assert await _bearer(world, "bob") == world.pid["bob" if cancel_first else "carol"]


@pytest.mark.parametrize("other_first", ORDERS)
async def test_accept_while_the_payer_gets_a_payer(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, other_first: bool
) -> None:
    to_carol = await _ask(world, world.bob, "bob", "carol")
    to_dan = await _ask(world, world.carol, "carol", "dan")
    calls: list[Call] = [
        lambda: world.carol.accept(world.group, to_carol),
        lambda: world.dan.accept(world.group, to_dan),
    ]
    if other_first:
        calls.reverse()
    assert await _in_order(db_env, world, app_sessionmaker, *calls) == (204, 409)
    expected = ("bob", "dan") if other_first else ("carol", "carol")
    assert (await _bearer(world, "bob"), await _bearer(world, "carol")) == (
        world.pid[expected[0]],
        world.pid[expected[1]],
    )


@pytest.mark.parametrize("leave_first", ORDERS)
async def test_accept_and_leave(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, leave_first: bool
) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    calls: list[Call] = [
        lambda: world.carol.accept(world.group, request),
        lambda: world.carol.leave(world.group),
    ]
    if leave_first:
        calls.reverse()
    results = await _in_order(db_env, world, app_sessionmaker, *calls)
    assert results == ((204, 404) if leave_first else (204, 204))
    assert await _bearer(world, "bob") == world.pid["bob"]
    assert await _bearer(world, "child") == world.pid["bob"]
    assert await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM bearer_consents "
        "WHERE status IN ('pending', 'accepted') AND ended_at IS NULL",
    ) == [(0,)]


@pytest.mark.parametrize("dan_first", ORDERS)
async def test_two_requests_at_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, dan_first: bool
) -> None:
    def to(name: str) -> Call:
        return lambda: world.bob.person(
            world.group, world.pid["bob"], bearer_person_id=world.pid[name]
        )

    calls = [to("carol"), to("dan")]
    if dan_first:
        calls.reverse()
    assert await _in_order(db_env, world, app_sessionmaker, *calls) == (200, 200)
    outgoing = (await world.bob.requests(world.group))["outgoing"]
    assert [r["to_person_id"] for r in outgoing] == [world.pid["carol" if dan_first else "dan"]]
    assert await _bearer(world, "bob") == world.pid["bob"]
