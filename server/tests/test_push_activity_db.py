"""The activity notices in the database (migration 0026): whom the two enqueue functions believe,
how activity is merged and which queued rows ``push_claim`` drops. Calls run as the application
role; the superuser only prepares data and reads."""

import uuid

import pytest
from sqlalchemy import text

from app.events import files as file_service
from tests.chat_helpers import Chat, clean_chat, open_chat  # noqa: F401
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, as_replica, tenant
from tests.groups_helpers import Users
from tests.push_helpers import ORIGIN, FakePush, clear_outbox, notices, subscribe_all
from tests.test_event_files import add_params, remove, share

_BIND = text("SELECT set_config('app.user_id', :u, true), set_config('app.group_id', :g, true)")
_MESSAGE = text("SELECT push_enqueue_chat_message(:i)")
_FILE = text("SELECT push_enqueue_event_file(:i)")
_SEND = text(
    "SELECT message_id FROM chat_send('event', :e, gen_random_uuid(), 'x', NULL, '[]'::jsonb)"
)
_CLAIM = text("SELECT kind FROM push_claim(100, interval '30 days')")


@pytest.fixture
async def world(make_api) -> World:
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=FakePush())
    world = await make_world(Users(api))
    await subscribe_all(world)
    return world


@pytest.fixture
async def chat(world: World) -> Chat:
    return await open_chat(world, ("alice", "bob", "carol"))


def _not_alice(world: World) -> tuple[tuple[str, str], ...]:
    """Settings under which a row of Alice must queue nothing."""
    group, other = world.group["id"], world.other["id"]
    return (
        (world.bob.id, group),  # somebody else, who sees the event
        (world.eve.id, group),  # no member
        (world.eve.id, other),  # a member, but of another group
        (world.alice.id, other),
        ("", group),
        (world.alice.id, ""),
        ("", ""),
    )


# ---------------------------------------------------------------- enqueue
async def test_the_message_enqueue_judges_the_caller(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    async with tenant(world, app_sessionmaker, "alice") as s:
        message = (await s.execute(_SEND, {"e": chat.event["id"]})).scalar_one()
        for user, group in _not_alice(world):
            await s.execute(_BIND, {"u": user, "g": group})
            await s.execute(_MESSAGE, {"i": message})
        await s.execute(_BIND, {"u": world.alice.id, "g": world.group["id"]})
        await s.execute(_MESSAGE, {"i": uuid.uuid4()})
    assert await notices(db_env, world) == []
    # The change is over: calling later queues nothing.
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(_MESSAGE, {"i": message})
    async with app_sessionmaker() as s, s.begin():  # no settings at all
        await s.execute(_MESSAGE, {"i": message})
    assert await notices(db_env, world) == []


async def test_the_message_enqueue_in_the_transaction_of_the_send(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    async with tenant(world, app_sessionmaker, "alice") as s:
        message = (await s.execute(_SEND, {"e": chat.event["id"]})).scalar_one()
        await s.execute(_MESSAGE, {"i": message})
        await s.execute(_MESSAGE, {"i": message})  # not queued twice
    event = chat.event["id"]
    assert await notices(db_env, world) == [
        ("bob", "chat_message", event),
        ("carol", "chat_message", event),
    ]


async def test_a_message_deleted_in_its_own_transaction_queues_nothing(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    async with tenant(world, app_sessionmaker, "alice") as s:
        event = chat.event["id"]
        message = (await s.execute(_SEND, {"e": event})).scalar_one()
        await s.execute(
            text("SELECT * FROM chat_delete('event', :e, :m)"), {"e": event, "m": message}
        )
        await s.execute(_MESSAGE, {"i": message})
    assert await notices(db_env, world) == []


async def test_the_file_enqueue_judges_the_caller(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    params = add_params(chat.event)
    file = {"i": params["id"]}
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(file_service._ADD, params)
        for user, group in _not_alice(world):
            await s.execute(_BIND, {"u": user, "g": group})
            await s.execute(_FILE, file)
        await s.execute(_BIND, {"u": world.alice.id, "g": world.group["id"]})
        await s.execute(_FILE, {"i": uuid.uuid4()})
    assert await notices(db_env, world) == []
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(_FILE, file)
    async with app_sessionmaker() as s, s.begin():
        await s.execute(_FILE, file)
    assert await notices(db_env, world) == []


async def test_the_file_enqueue_in_the_transaction_of_the_upload(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    params = add_params(chat.event)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(file_service._ADD, params)
        await s.execute(_FILE, {"i": params["id"]})
        await s.execute(_FILE, {"i": params["id"]})
    event = chat.event["id"]
    assert await notices(db_env, world) == [
        ("bob", "event_files", event),
        ("carol", "event_files", event),
    ]


async def test_ids_of_another_group_queue_nothing(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    """A row of this very transaction, named under the settings of another group."""
    params = add_params(chat.event)
    async with tenant(world, app_sessionmaker, "alice") as s:
        message = (await s.execute(_SEND, {"e": chat.event["id"]})).scalar_one()
        await s.execute(file_service._ADD, params)
        await s.execute(_BIND, {"u": world.eve.id, "g": world.other["id"]})
        await s.execute(_MESSAGE, {"i": message})
        await s.execute(_FILE, {"i": params["id"]})
    assert await notices(db_env, world) == []


# ---------------------------------------------------------------- merge timing
async def _rows(db_env: DbEnv) -> list[tuple]:
    return await admin_query(
        db_env.admin_url,
        "SELECT id, created_at, sent_at, attempts, next_attempt_at FROM push_outbox ORDER BY id",
    )


async def _sent(db_env: DbEnv, seconds: int) -> None:
    await admin_query(
        db_env.admin_url,
        "UPDATE push_outbox SET attempts = 3, "
        "sent_at = now() - CAST(:s AS integer) * interval '1 second'",
        s=seconds,
    )


@pytest.mark.parametrize(
    ("kind", "delay", "gap", "recent", "old"),
    [("chat_message", 5, 60, 20, 90), ("event_files", 30, 600, 120, 700)],
)
async def test_activity_is_merged(
    db_env: DbEnv, world: World, kind: str, delay: int, gap: int, recent: int, old: int
) -> None:
    chat = await open_chat(world, ("alice", "bob"))

    async def act() -> None:
        if kind == "chat_message":
            await chat.say(world.alice)
        else:
            await share(world.alice, world, chat.event)

    await act()
    ((ident, created, sent, attempts, due),) = await _rows(db_env)
    assert (sent, attempts) == (None, 0)
    assert (due - created).total_seconds() == delay
    # A row that is still queued is left alone.
    await act()
    assert await _rows(db_env) == [(ident, created, None, 0, due)]
    # Sent a moment ago: the new activity waits for the gap and is not lost.
    await _sent(db_env, recent)
    ((_, _, sent_at, _, _),) = await _rows(db_env)
    await act()
    ((same, again, sent, attempts, due),) = await _rows(db_env)
    assert (same, sent, attempts) == (ident, None, 0)
    assert again > created
    assert (due - sent_at).total_seconds() == gap
    # More of it changes nothing.
    await act()
    assert await _rows(db_env) == [(ident, again, None, 0, due)]
    # Sent longer ago than the gap: only the delay.
    await _sent(db_env, old)
    await act()
    ((same, last, sent, attempts, due),) = await _rows(db_env)
    assert (same, sent, attempts) == (ident, None, 0)
    assert (due - last).total_seconds() == delay


# ---------------------------------------------------------------- push_claim
async def _claim(db_env: DbEnv, app_sessionmaker: Sm, *, due: bool = True) -> list[str]:
    """The kinds that a claim returns, with every queued row made due first."""
    if due:
        await admin_query(
            db_env.admin_url,
            "UPDATE push_outbox SET next_attempt_at = now() - interval '1 second'",
        )
    async with app_sessionmaker() as s, s.begin():
        return sorted((await s.execute(_CLAIM)).scalars().all())


async def _names(db_env: DbEnv, world: World) -> list[str]:
    return [name for name, _, _ in await notices(db_env, world)]


async def test_a_claim_waits_for_the_delay_and_then_takes_unread(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    await chat.say(world.alice)
    assert await _claim(db_env, app_sessionmaker, due=False) == []
    assert await _names(db_env, world) == ["bob", "carol"]
    assert await _claim(db_env, app_sessionmaker) == ["chat_message"] * 2


async def test_a_claim_drops_the_notice_of_who_has_read(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    await chat.say(world.alice)
    await chat.say(world.alice, "two")
    assert (await chat.read(world.bob, 2)).status_code == 200
    assert (await chat.read(world.carol, 1)).status_code == 200
    # Also before it is due.
    assert await _claim(db_env, app_sessionmaker, due=False) == []
    assert await _names(db_env, world) == ["carol"]
    assert await _claim(db_env, app_sessionmaker) == ["chat_message"]


async def test_an_own_message_is_not_unread(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    await chat.say(world.alice)
    assert (await chat.read(world.bob, 1)).status_code == 200
    await chat.say(world.bob, "mine")
    await clear_outbox(db_env)
    await admin_query(
        db_env.admin_url,
        "INSERT INTO push_outbox (session_id, kind, group_id, object_id) "
        "SELECT session_id, 'chat_message', :g, :e FROM push_subscriptions "
        "WHERE user_id IN (:bob, :carol)",
        g=world.group["id"],
        e=chat.event["id"],
        bob=world.bob.id,
        carol=world.carol.id,
    )
    assert await _claim(db_env, app_sessionmaker) == ["chat_message"]
    assert await _names(db_env, world) == ["carol"]


async def test_a_claim_drops_the_notice_of_a_deleted_message(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    message = await chat.say(world.alice)
    assert (await chat.delete(world.alice, message)).status_code == 200
    assert await _claim(db_env, app_sessionmaker) == []
    assert await notices(db_env, world) == []


async def test_a_claim_keeps_the_notice_while_another_message_is_unread(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    message = await chat.say(world.alice)
    await chat.say(world.alice, "stays")
    assert (await chat.delete(world.alice, message)).status_code == 200
    assert await _claim(db_env, app_sessionmaker) == ["chat_message"] * 2


async def test_a_claim_drops_the_notice_of_who_hid_the_message(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    message = await chat.say(world.alice)
    assert (await chat.hide(world.bob, message)).status_code == 204
    assert await _claim(db_env, app_sessionmaker) == ["chat_message"]
    assert await _names(db_env, world) == ["carol"]


async def test_a_claim_drops_the_notice_of_a_removed_file(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    file = await share(world.alice, world, chat.event)
    assert (await remove(world.alice, world, chat.event, file["id"])).status_code == 204
    assert await _claim(db_env, app_sessionmaker) == []
    assert await notices(db_env, world) == []


async def test_a_claim_keeps_the_notice_while_another_file_is_there(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    file = await share(world.alice, world, chat.event)
    await share(world.alice, world, chat.event)
    assert (await remove(world.alice, world, chat.event, file["id"])).status_code == 204
    assert await _claim(db_env, app_sessionmaker) == ["event_files"] * 2


async def test_an_older_file_does_not_keep_the_notice(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    await share(world.alice, world, chat.event)
    await admin_query(
        db_env.admin_url, "UPDATE push_outbox SET created_at = now() + interval '1 minute'"
    )
    assert await _claim(db_env, app_sessionmaker) == []
    assert await notices(db_env, world) == []


async def test_an_own_file_does_not_keep_the_notice(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm
) -> None:
    file = await share(world.alice, world, chat.event)
    await share(world.bob, world, chat.event)
    assert (await remove(world.alice, world, chat.event, file["id"])).status_code == 204
    # Only Bob's file is left: news for Alice and Carol, none for Bob.
    assert await _claim(db_env, app_sessionmaker) == ["event_files"] * 2
    assert await _names(db_env, world) == ["alice", "carol"]


@pytest.mark.parametrize("kind", ["chat_message", "event_files"])
async def test_a_claim_drops_who_cannot_see_the_event_any_more(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm, kind: str
) -> None:
    if kind == "chat_message":
        await chat.say(world.alice)
    else:
        await share(world.alice, world, chat.event)
    await as_replica(
        db_env,
        (
            "DELETE FROM event_attendees WHERE event_id = :e AND person_id = :p",
            {"e": chat.event["id"], "p": world.pid["bob"]},
        ),
    )
    assert await _claim(db_env, app_sessionmaker) == [kind]
    assert await _names(db_env, world) == ["carol"]


@pytest.mark.parametrize("kind", ["chat_message", "event_files"])
async def test_a_claim_drops_the_notices_of_an_event_that_is_gone(
    db_env: DbEnv, world: World, chat: Chat, app_sessionmaker: Sm, kind: str
) -> None:
    if kind == "chat_message":
        await chat.say(world.alice)
    else:
        await share(world.alice, world, chat.event)
    # Without the cascade: only the event row goes, so only its absence can drop the rows.
    await as_replica(db_env, ("DELETE FROM events WHERE id = :e", {"e": chat.event["id"]}))
    assert await _claim(db_env, app_sessionmaker) == []
    assert await notices(db_env, world) == []


async def test_the_visibility_helper_puts_the_group_setting_back(
    db_env: DbEnv, world: World, chat: Chat
) -> None:
    ((visible, hidden, group),) = await admin_query(
        db_env.admin_url,
        "WITH set AS MATERIALIZED (SELECT set_config('app.group_id', CAST(:o AS text), true)), "
        "a AS MATERIALIZED (SELECT push_event_visible(:g, :e, :bob) AS v FROM set), "
        "b AS MATERIALIZED (SELECT push_event_visible(CAST(:o AS uuid), :e, :bob) AS v FROM a) "
        "SELECT a.v, b.v, current_setting('app.group_id') FROM a, b",
        g=world.group["id"],
        o=world.other["id"],
        e=chat.event["id"],
        bob=world.bob.id,
    )
    assert (visible, hidden, group) == (True, False, world.other["id"])


# ---------------------------------------------------------------- privileges
@pytest.mark.parametrize(
    ("signature", "app_may_run", "extra"),
    [
        ("push_enqueue_chat_message(uuid)", True, ["lock_timeout=2s"]),
        ("push_enqueue_event_file(uuid)", True, ["lock_timeout=2s"]),
        ("push_event_visible(uuid, uuid, uuid)", False, []),
        ("push_claim(integer, interval)", True, []),
    ],
)
async def test_the_functions_of_0026(
    db_env: DbEnv, signature: str, app_may_run: bool, extra: list[str]
) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.oid = to_regprocedure(:s)",
        s=signature,
    ) == [
        (
            "opendong_owner",
            True,
            ["search_path=pg_catalog, public, pg_temp", *extra],
            app_may_run,
            False,
        )
    ]
