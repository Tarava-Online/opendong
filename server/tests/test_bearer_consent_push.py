"""Who is told of a bearer request and of what follows from it, through the real API
(ADR-0008, ADR-0017). A failure to queue is swallowed by design, so only these tests show that
the services queue in the transaction of the change."""

import pytest
from sqlalchemy import text

from app.push import notices as push_notices
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import User, Users
from tests.push_helpers import ORIGIN, FakePush, clear_outbox, notices, subscribe_all


@pytest.fixture
async def world(db_env: DbEnv, make_api) -> World:
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=FakePush())
    world = await make_world(Users(api))
    await subscribe_all(world)
    await clear_outbox(db_env)
    return world


async def _take(db_env: DbEnv, world: World) -> list[tuple[str, str, str]]:
    rows = await notices(db_env, world)
    await clear_outbox(db_env)
    return rows


async def _ask(world: World, user: User, who: str, to: str) -> str:
    r = await user.person(world.group, world.pid[who], bearer_person_id=world.pid[to])
    assert r.status_code == 200, r.text
    return r.json()["bearer_request"]["id"]


async def _household(db_env: DbEnv, world: World) -> str:
    """Carol pays for Bob and Bob's child; the outbox is empty afterwards."""
    request = await _ask(world, world.bob, "bob", "carol")
    assert (await world.carol.accept(world.group, request)).status_code == 204
    await clear_outbox(db_env)
    return request


async def test_a_request_tells_only_the_person_asked(db_env: DbEnv, world: World) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    assert await _take(db_env, world) == [("carol", "bearer_request", request)]
    assert await _ask(world, world.bob, "bob", "carol") == request
    assert await _take(db_env, world) == []


async def test_an_accept_tells_the_asker(db_env: DbEnv, world: World) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    await clear_outbox(db_env)
    assert (await world.carol.accept(world.group, request)).status_code == 204
    assert await _take(db_env, world) == [("bob", "bearer_accepted", request)]


@pytest.mark.parametrize("answer", ["decline", "cancel"])
async def test_a_decline_and_a_cancel_tell_nobody(db_env: DbEnv, world: World, answer: str) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    await clear_outbox(db_env)
    actor = world.bob if answer == "cancel" else world.carol
    assert (await getattr(actor, answer)(world.group, request)).status_code == 204
    assert await _take(db_env, world) == []


async def test_an_accepted_handover_tells_the_asker(db_env: DbEnv, world: World) -> None:
    r = await world.bob.person(
        world.group, world.pid["child"], guardian_person_id=world.pid["carol"]
    )
    request = r.json()["bearer_request"]["id"]
    assert await _take(db_env, world) == [("carol", "bearer_request", request)]
    assert (await world.carol.accept(world.group, request)).status_code == 204
    assert await _take(db_env, world) == [("bob", "bearer_accepted", request)]


@pytest.mark.parametrize(
    ("way", "told"),
    [
        ("member", ["carol"]),
        ("payer", ["bob"]),
        ("admin", ["bob", "carol"]),
        ("leaving", ["bob"]),
        ("removal", ["bob"]),
        ("account", ["bob"]),
    ],
)
async def test_an_end_tells_the_other_side(
    db_env: DbEnv, world: World, way: str, told: list[str]
) -> None:
    request = await _household(db_env, world)
    bob = world.pid["bob"]
    if way == "member":
        r = await world.bob.person(world.group, bob, bearer_person_id=bob)
    elif way == "payer":
        r = await world.carol.person(world.group, bob, bearer_person_id=bob)
    elif way == "admin":
        r = await world.alice.person(world.group, bob, bearer_person_id=bob)
    elif way == "leaving":
        r = await world.carol.leave(world.group)
    elif way == "removal":
        r = await world.alice.remove(world.group, world.pid["carol"])
    else:
        r = await world.carol.delete_account()
    assert r.status_code in (200, 204), r.text
    rows = [row for row in await _take(db_env, world) if row[1].startswith("bearer")]
    # Someone who has left or was removed is not a member any more and is told nothing.
    assert rows == [(name, "bearer_ended", request) for name in told]


async def test_another_payer_ends_the_first_household(db_env: DbEnv, world: World) -> None:
    first = await _household(db_env, world)
    second = await _ask(world, world.bob, "bob", "dan")
    await clear_outbox(db_env)
    assert (await world.dan.accept(world.group, second)).status_code == 204
    assert await _take(db_env, world) == sorted(
        [
            ("bob", "bearer_accepted", second),
            # Bob ended it by asking someone else, so only Carol is told.
            ("carol", "bearer_ended", first),
        ]
    )


async def test_a_new_dependent_tells_the_payer(db_env: DbEnv, world: World) -> None:
    await _household(db_env, world)
    kid = await world.bob.dependent(world.group, "Second")
    assert await _take(db_env, world) == [("carol", "bearer_added", kid["id"])]


async def test_a_dependent_without_another_payer_tells_nobody(db_env: DbEnv, world: World) -> None:
    await world.bob.dependent(world.group, "Second")
    assert await _take(db_env, world) == []


async def test_a_dependent_waiting_under_a_paid_admin_tells_the_admins_payer(
    db_env: DbEnv, world: World
) -> None:
    own = await _ask(world, world.alice, "alice", "dan")
    assert (await world.dan.accept(world.group, own)).status_code == 204
    await clear_outbox(db_env)
    kid = await world.alice.dependent(world.group, "Theirs", guardian_person_id=world.pid["bob"])
    assert (kid["guardian_person_id"], kid["bearer_person_id"]) == (
        world.pid["alice"],
        world.pid["dan"],
    )
    assert await _take(db_env, world) == sorted(
        [
            ("bob", "bearer_request", kid["bearer_request"]["id"]),
            ("dan", "bearer_added", kid["id"]),
        ]
    )


async def test_a_handover_into_a_paid_household_tells_the_payer(
    db_env: DbEnv, world: World
) -> None:
    kid = await world.alice.dependent(world.group, "Theirs")
    await _household(db_env, world)
    r = await world.alice.person(world.group, kid["id"], guardian_person_id=world.pid["bob"])
    request = r.json()["bearer_request"]["id"]
    await clear_outbox(db_env)
    assert (await world.bob.accept(world.group, request)).status_code == 204
    assert await _take(db_env, world) == sorted(
        [("alice", "bearer_accepted", request), ("carol", "bearer_added", kid["id"])]
    )


async def test_a_pending_request_gives_the_payer_no_other_notice(
    db_env: DbEnv, world: World
) -> None:
    await _ask(world, world.bob, "bob", "carol")
    await clear_outbox(db_env)
    await world.event(world.alice, ("alice", "bob"), status="finalized")
    assert "carol" not in {name for name, _, _ in await _take(db_env, world)}


@pytest.mark.parametrize(("close", "kept"), [(False, True), (True, False)])
async def test_an_unsent_request_is_dropped_once_it_is_closed(
    db_env: DbEnv, world: World, app_sessionmaker, close: bool, kept: bool
) -> None:
    request = await _ask(world, world.bob, "bob", "carol")
    if close:
        assert (await world.bob.cancel(world.group, request)).status_code == 204
    await admin_query(db_env.admin_url, "UPDATE push_outbox SET next_attempt_at = now()")
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT * FROM push_claim(50, interval '30 days')"))
    rows = await notices(db_env, world)
    assert (rows == [("carol", "bearer_request", request)]) is kept


async def test_a_failing_notice_never_fails_a_request_or_an_accept(
    db_env: DbEnv, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = text("SELECT 1 / 0 WHERE CAST(:id AS uuid) IS NOT NULL")
    for name in ("_BEARER_REQUEST", "_BEARER_ENDED", "_BEARER_ADDED"):
        monkeypatch.setattr(push_notices, name, broken)
    request = await _ask(world, world.bob, "bob", "carol")
    assert (await world.carol.accept(world.group, request)).status_code == 204
    assert await notices(db_env, world) == []
    person = (await world.alice.people(world.group))[world.pid["bob"]]
    assert person["bearer_person_id"] == world.pid["carol"]
