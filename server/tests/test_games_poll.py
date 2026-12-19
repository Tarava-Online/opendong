"""The long poll of the game rooms (ADR-0016, decision 3): when a request answers at once, when it
waits, what wakes it, and that it holds no database transaction while it waits. The hub is also
tested on its own, with its limits and with a Redis that is down."""

import asyncio
import time
import uuid

import fakeredis
import httpx
import pytest

from app.games.poll import CHANNEL_PREFIX, RoomHub
from tests.conftest import AuthApi, DbEnv, set_enforcement, wipe
from tests.games_helpers import World, act, get_room, join, make_world, open_room, playing_pair
from tests.groups_helpers import User, error

OPEN_TRANSACTIONS = (
    "SELECT count(*) FROM pg_stat_activity WHERE usename = 'opendong_app' "
    "AND xact_start IS NOT NULL AND pid <> pg_backend_pid()"
)


@pytest.fixture(autouse=True)
async def clean_games(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
    await wipe(db_env.admin_url, "TRUNCATE game_rooms CASCADE")


@pytest.fixture
async def w(api: AuthApi) -> World:
    return await make_world(api)


async def poll(
    w: World, user: User, room: dict, after: int, wait: int
) -> tuple[httpx.Response, float]:
    started = time.monotonic()
    r = await get_room(w, user, room, f"?after_rev={after}&wait={wait}")
    return r, time.monotonic() - started


def start_poll(w: World, user: User, room: dict, after: int, wait: int) -> asyncio.Task:
    return asyncio.create_task(poll(w, user, room, after, wait))


class BrokenRedis:
    """A Redis that cannot be reached."""

    def pubsub(self) -> None:
        raise ConnectionError("down")

    async def publish(self, *args: object) -> None:
        raise ConnectionError("down")


# ---------------------------------------------------------------- answering at once
async def test_a_poll_with_another_revision_answers_at_once(w: World) -> None:
    room = await playing_pair(w)
    r, took = await poll(w, w.bob, room, room["rev"] - 1, 10)
    assert r.status_code == 200 and r.json()["rev"] == room["rev"] and took < 1.0
    # Without after_rev there is nothing to wait for, whatever `wait` says.
    started = time.monotonic()
    assert (await get_room(w, w.bob, room, "?wait=10")).status_code == 200
    assert time.monotonic() - started < 1.0


async def test_the_same_revision_without_waiting_is_204(w: World) -> None:
    room = await playing_pair(w)
    r, took = await poll(w, w.bob, room, room["rev"], 0)
    assert r.status_code == 204 and r.content == b"" and took < 1.0


async def test_the_same_revision_is_204_after_the_wait(w: World) -> None:
    room = await playing_pair(w)
    r, took = await poll(w, w.bob, room, room["rev"], 1)
    assert r.status_code == 204 and 0.9 <= took < 3.0
    assert (await get_room(w, w.bob, room)).json()["rev"] == room["rev"]


@pytest.mark.parametrize("query", ["?after_rev=-1", "?after_rev=x", "?wait=21", "?wait=-1"])
async def test_the_query_is_checked(w: World, query: str) -> None:
    room = await playing_pair(w)
    assert (await get_room(w, w.bob, room, query)).status_code == 422


# ---------------------------------------------------------------- waking up
async def test_a_change_wakes_the_poll_within_a_second(w: World) -> None:
    room = await playing_pair(w)
    task = start_poll(w, w.bob, room, room["rev"], 10)
    await asyncio.sleep(0.3)
    assert not task.done()
    changed = time.monotonic()
    assert (await act(w, w.alice, room, w.a)).status_code == 200
    r, _ = await asyncio.wait_for(task, 1.0)
    assert time.monotonic() - changed < 1.0
    assert r.status_code == 200 and r.json()["rev"] == room["rev"] + 1
    assert r.json()["view"]["n"] == 1


async def test_every_change_wakes_the_poll(w: World) -> None:
    room = await open_room(w, w.alice)
    rev = room["rev"]
    for step in ("join", "patch", "leave"):
        task = start_poll(w, w.alice, room, rev, 10)
        await asyncio.sleep(0.2)
        if step == "join":
            await join(w, w.bob, room)
        elif step == "patch":
            r = await w.alice.patch(f"{w.base()}/rooms/{room['id']}/players/{w.b}", {"team": 1})
            assert r.status_code == 200
        else:
            await w.bob.post(f"{w.base()}/rooms/{room['id']}/leave")
        r, took = await asyncio.wait_for(task, 2.0)
        assert r.status_code == 200 and r.json()["rev"] == rev + 1 and took < 2.0, step
        rev += 1


async def test_a_change_of_another_room_does_not_wake_the_poll(w: World) -> None:
    room = await playing_pair(w)
    other, _ = await w.member("eve")
    task = start_poll(w, w.bob, room, room["rev"], 1)
    await asyncio.sleep(0.2)
    await open_room(w, other)
    r, took = await asyncio.wait_for(task, 3.0)
    assert r.status_code == 204 and took >= 0.9


async def test_a_message_from_another_process_wakes_the_poll(w: World) -> None:
    room = await playing_pair(w)
    task = start_poll(w, w.bob, room, room["rev"], 10)
    await asyncio.sleep(0.3)
    # What another process of the server does after its commit.
    await w.api.redis.publish(CHANNEL_PREFIX + room["id"], str(room["rev"] + 1))
    await asyncio.sleep(0.5)
    # The poll read the room again, found the same revision and went on waiting.
    assert not task.done()
    await act(w, w.alice, room, w.a)
    r, _ = await asyncio.wait_for(task, 1.0)
    assert r.json()["rev"] == room["rev"] + 1


async def test_the_deadline_of_the_room_ends_the_wait(w: World) -> None:
    room = await playing_pair(w, deadline_ms=700)
    r, took = await poll(w, w.bob, room, room["rev"], 15)
    # The poll did not run its 15 seconds: it ended at the deadline with the new state.
    assert r.status_code == 200 and 0.5 <= took < 4.0
    seen = r.json()
    assert (seen["view"]["phase"], seen["deadline"]) == ("timeout", None)
    assert seen["rev"] == room["rev"] + 1
    assert (await get_room(w, w.alice, room)).json()["rev"] == seen["rev"]


async def test_a_phone_that_lost_access_is_told_at_the_next_wake_up(w: World) -> None:
    room = await playing_pair(w)
    task = start_poll(w, w.bob, room, room["rev"], 10)
    await asyncio.sleep(0.3)
    assert (await w.alice.remove(w.group, w.b)).status_code == 204
    await act(w, w.alice, room, w.a)
    r, took = await asyncio.wait_for(task, 2.0)
    assert error(r) == (404, "not_found") and took < 2.0


# ---------------------------------------------------------------- no transaction while waiting
async def test_no_database_transaction_is_open_while_a_poll_waits(w: World) -> None:
    room = await playing_pair(w)
    tasks = [start_poll(w, user, room, room["rev"], 2) for user in (w.alice, w.bob)]
    await asyncio.sleep(0.6)
    assert not any(t.done() for t in tasks)
    assert (await w.api.sql(OPEN_TRANSACTIONS))[0][0] == 0
    idle = await w.api.sql(
        "SELECT count(*) FROM pg_stat_activity WHERE usename = 'opendong_app' "
        "AND state LIKE 'idle in transaction%'"
    )
    assert idle[0][0] == 0
    assert [r.status_code for r, _ in await asyncio.gather(*tasks)] == [204, 204]


# ---------------------------------------------------------------- limits
async def test_a_user_has_two_waiting_requests_and_the_older_one_is_answered(w: World) -> None:
    room = await playing_pair(w)
    first = start_poll(w, w.bob, room, room["rev"], 2)
    await asyncio.sleep(0.2)
    second = start_poll(w, w.bob, room, room["rev"], 2)
    await asyncio.sleep(0.2)
    third = start_poll(w, w.bob, room, room["rev"], 2)
    r, took = await asyncio.wait_for(first, 1.0)
    assert r.status_code == 204 and took < 1.0
    assert not second.done() and not third.done()
    # Another user is not affected.
    other = start_poll(w, w.alice, room, room["rev"], 1)
    results = await asyncio.gather(second, third, other)
    assert [r.status_code for r, _ in results] == [204, 204, 204]
    assert all(took >= 0.8 for _, took in results)


async def test_a_poll_over_the_limit_of_the_process_reads_again_until_the_wait_is_over(
    w: World,
) -> None:
    svc = w.api.app.state.games
    old, svc.hub = svc.hub, RoomHub(w.api.redis, total=1)
    await svc.hub.start()
    try:
        room = await playing_pair(w)
        first = start_poll(w, w.alice, room, room["rev"], 8)
        await asyncio.sleep(0.4)
        # No place to wait: not answered at once, and nothing is held while it sleeps.
        second = start_poll(w, w.bob, room, room["rev"], 3)
        await asyncio.sleep(1.0)
        assert not first.done() and not second.done()
        assert (await w.api.sql(OPEN_TRANSACTIONS))[0][0] == 0
        r, took = await asyncio.wait_for(second, 5.0)
        assert r.status_code == 204 and 2.9 <= took < 5.0
        # A change is found by the next read.
        second = start_poll(w, w.bob, room, room["rev"], 8)
        await asyncio.sleep(0.5)
        assert (await act(w, w.alice, room, w.a)).status_code == 200
        r, took = await asyncio.wait_for(second, 5.0)
        assert r.status_code == 200 and r.json()["rev"] == room["rev"] + 1 and took < 4.5
        assert (await first)[0].status_code == 200
    finally:
        await svc.hub.stop()
        svc.hub = old


async def test_a_poll_without_a_waiter_ends_when_the_process_ends(w: World) -> None:
    svc = w.api.app.state.games
    old, svc.hub = svc.hub, RoomHub(w.api.redis, total=0)
    await svc.hub.start()
    try:
        room = await playing_pair(w)
        task = start_poll(w, w.bob, room, room["rev"], 15)
        await asyncio.sleep(0.6)
        assert not task.done()
        await svc.hub.stop()
        r, took = await asyncio.wait_for(task, 1.5)
        assert r.status_code == 204 and took < 2.0
    finally:
        await svc.hub.stop()
        svc.hub = old


async def test_a_redis_that_is_down_answers_204_and_never_500(w: World) -> None:
    svc = w.api.app.state.games
    room = await playing_pair(w)
    old, svc.hub = svc.hub, RoomHub(BrokenRedis())  # type: ignore[arg-type]
    began = time.monotonic()
    await svc.hub.start()
    try:
        assert not svc.hub.live and time.monotonic() - began < 3.0
        r, took = await poll(w, w.bob, room, room["rev"], 3)
        assert r.status_code == 204 and 2.9 <= took < 5.0
        # A poll for a revision that is already old is still answered with the room.
        r, _ = await poll(w, w.bob, room, room["rev"] - 1, 10)
        assert r.status_code == 200
        # A change still works: the publishing failure is swallowed.
        assert (await act(w, w.alice, room, w.a)).status_code == 200
        assert (await get_room(w, w.bob, room)).json()["view"]["n"] == 1
    finally:
        await svc.hub.stop()
        svc.hub = old


async def test_ending_the_hub_answers_the_waiting_requests(w: World) -> None:
    room = await playing_pair(w)
    task = start_poll(w, w.bob, room, room["rev"], 15)
    await asyncio.sleep(0.4)
    await w.api.app.state.games.hub.stop()
    r, took = await asyncio.wait_for(task, 2.0)
    assert r.status_code == 204 and took < 2.0
    # A request that comes later is not kept waiting either.
    r, took = await poll(w, w.bob, room, room["rev"], 10)
    assert r.status_code == 204 and took < 1.0


# ---------------------------------------------------------------- the hub on its own
async def test_the_hub_displaces_the_oldest_waiter_of_a_user() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    hub = RoomHub(redis)
    await hub.start()
    try:
        user, room = uuid.uuid4(), uuid.uuid4()
        first, second = hub.register(room, user), hub.register(room, user)
        assert first and second and not first.displaced
        third = hub.register(room, user)
        assert third and first.displaced and first.event.is_set()
        assert not second.displaced and not third.displaced
        # Another user and another room count separately.
        assert hub.register(room, uuid.uuid4()) and hub.register(uuid.uuid4(), user) is not None
        for waiter in (first, second, third):
            hub.unregister(waiter)
            hub.unregister(waiter)  # twice is fine
    finally:
        await hub.stop()
        await redis.aclose()


async def test_the_hub_has_room_for_a_number_of_waiters_only() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    hub = RoomHub(redis, per_user=5, total=3)
    await hub.start()
    try:
        room = uuid.uuid4()
        waiters = [hub.register(room, uuid.uuid4()) for _ in range(3)]
        assert all(waiters) and hub.register(room, uuid.uuid4()) is None
        hub.unregister(waiters[0])
        assert hub.register(room, uuid.uuid4()) is not None
    finally:
        await hub.stop()
        await redis.aclose()


async def test_the_hub_wakes_a_waiter_on_a_message_for_its_room() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    hub = RoomHub(redis)
    await hub.start()
    try:
        assert hub.live
        room, other = uuid.uuid4(), uuid.uuid4()
        mine, theirs = hub.register(room, uuid.uuid4()), hub.register(other, uuid.uuid4())
        await redis.publish(CHANNEL_PREFIX + str(room), "7")
        await redis.publish(CHANNEL_PREFIX + "not-a-uuid", "7")  # ignored
        await asyncio.wait_for(mine.event.wait(), 1.0)
        assert not theirs.event.is_set()
        # publish() wakes the local waiters too, and a failure of Redis does not reach the caller.
        await hub.publish(other, 8)
        assert theirs.event.is_set()
    finally:
        await hub.stop()
        await redis.aclose()
    assert not hub.live


async def test_the_hub_swallows_a_failure_to_publish() -> None:
    hub = RoomHub(BrokenRedis())  # type: ignore[arg-type]
    await hub.start()
    try:
        assert not hub.live and hub.register(uuid.uuid4(), uuid.uuid4()) is None
        await hub.publish(uuid.uuid4(), 1)  # no exception
    finally:
        await hub.stop()
