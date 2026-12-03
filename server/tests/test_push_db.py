"""The push tables and functions as the application role (migration 0016). The superuser only
prepares data and reads."""

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import make_engine, tenant_session, user_session
from app.events.service import _FINALIZE
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, tenant
from tests.fund_helpers import CREATE, set_custodian
from tests.groups_helpers import Users
from tests.ledger_helpers import (
    POST,
    SNAPSHOT,
    Standard,
    charges,
    dues,
    new_id,
    posting,
    standard,
)
from tests.push_helpers import (
    ORIGIN,
    SUBSCRIPTION,
    FakePush,
    Subscriber,
    notices,
    session_of,
    subscribe,
    subscribe_all,
    subscriptions,
)
from tests.test_fund_db import _leave

_SUBSCRIBE = text("SELECT push_subscribe(:s, :e, 'k', 'a')")
_UNSUBSCRIBE = text("SELECT push_unsubscribe(:s)")
_STATUS = text("SELECT push_status(:s)")
_EVENT = text("SELECT push_enqueue_event_finalized(:i)")
_TRANSFER = text("SELECT push_enqueue_transfer(:i)")
_BIND = text("SELECT set_config('app.user_id', :u, true), set_config('app.group_id', :g, true)")
_CLAIM = text("SELECT id FROM push_claim(100, interval '30 days')")


@pytest.fixture
async def world(make_api) -> World:
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=FakePush())
    return await make_world(Users(api))


@pytest.mark.parametrize("table", ["push_subscriptions", "push_outbox"])
@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM {t}",
        "INSERT INTO {t} DEFAULT VALUES",
        "UPDATE {t} SET session_id = session_id",
        "DELETE FROM {t}",
        "TRUNCATE {t}",
    ],
)
async def test_the_app_role_has_no_access_to_the_tables(
    app_sessionmaker: Sm, table: str, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(statement.format(t=table)))


async def test_forced_rls_with_one_owner_policy(db_env: DbEnv) -> None:
    tables = ["push_outbox", "push_subscriptions"]
    assert await admin_query(
        db_env.admin_url,
        "SELECT relname, relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner), "
        "has_any_column_privilege('opendong_app', oid, 'SELECT, INSERT, UPDATE, REFERENCES'), "
        "has_table_privilege('opendong_app', oid, 'DELETE, TRUNCATE, TRIGGER') "
        "FROM pg_class WHERE relname = ANY(:t) AND relkind = 'r' ORDER BY relname",
        t=tables,
    ) == [(t, True, True, "opendong_owner", False, False) for t in tables]
    assert await admin_query(
        db_env.admin_url,
        "SELECT tablename, roles::text, cmd, qual, with_check FROM pg_policies "
        "WHERE tablename = ANY(:t) ORDER BY 1",
        t=tables,
    ) == [(t, "{opendong_owner}", "ALL", "true", "true") for t in tables]


# ---------------------------------------------------------------- the caller's session
async def test_the_subscription_functions_act_for_the_own_live_session(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await subscribe(world.bob)
    before = await subscriptions(db_env)
    session = await session_of(db_env, world.bob)
    params = {"s": session, "e": f"{ORIGIN}/taken"}

    def as_user(ident: str):
        return user_session(uuid.UUID(ident), sessionmaker=app_sessionmaker)

    async with as_user(world.eve.id) as s:
        assert (await s.execute(_SUBSCRIBE, params)).scalar_one() is False
        assert (await s.execute(_STATUS, params)).scalar_one() is False
        await s.execute(_UNSUBSCRIBE, params)
    # No user set at all.
    async with app_sessionmaker() as s, s.begin():
        assert (await s.execute(_SUBSCRIBE, params)).scalar_one() is False
        assert (await s.execute(_STATUS, params)).scalar_one() is False
        await s.execute(_UNSUBSCRIBE, params)
    # An empty setting.
    async with app_sessionmaker() as s, s.begin():
        await s.execute(_BIND, {"u": "", "g": ""})
        assert (await s.execute(_SUBSCRIBE, params)).scalar_one() is False
        assert (await s.execute(_STATUS, params)).scalar_one() is False
    assert await subscriptions(db_env) == before
    async with as_user(world.bob.id) as s:
        assert (await s.execute(_STATUS, params)).scalar_one() is True
    await admin_query(
        db_env.admin_url, "UPDATE sessions SET revoked_at = now() WHERE id = :s", s=session
    )
    async with as_user(world.bob.id) as s:
        assert (await s.execute(_SUBSCRIBE, params)).scalar_one() is False
    assert await subscriptions(db_env) == []


# ---------------------------------------------------------------- enqueue
async def _finalize(world: World, std: Standard, s) -> None:
    """What the service does, in the open transaction."""
    event = std.event["id"]
    await s.execute(text(SNAPSHOT), {"e": event})
    await s.execute(_FINALIZE, {"g": world.group["id"], "e": event})
    await s.execute(text(POST), posting(event, charges(world), dues(world, std)))


async def test_the_event_enqueue_judges_the_caller(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await subscribe_all(world)
    std = await standard(world)
    event = {"i": std.event["id"]}
    async with tenant(world, app_sessionmaker, "alice") as s:
        await _finalize(world, std, s)
        for user, group in (
            (world.eve.id, world.group["id"]),  # not a member
            (world.eve.id, world.other["id"]),  # a member, but of another group
            ("", world.group["id"]),
            (world.alice.id, ""),
            ("", ""),
        ):
            await s.execute(_BIND, {"u": user, "g": group})
            await s.execute(_EVENT, event)
        await s.execute(_BIND, {"u": world.alice.id, "g": world.group["id"]})
    assert await notices(db_env, world) == []
    # The change is over: calling later queues nothing.
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(_EVENT, event)
    assert await notices(db_env, world) == []


async def test_the_event_enqueue_in_the_transaction_of_the_change(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await subscribe_all(world)
    std = await standard(world)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await _finalize(world, std, s)
        await s.execute(_EVENT, {"i": std.event["id"]})
        await s.execute(_EVENT, {"i": std.event["id"]})  # not queued twice
    assert [name for name, _, _ in await notices(db_env, world)] == ["bob", "carol"]


async def test_the_transfer_enqueue_judges_caller_and_change(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await subscribe_all(world)
    await set_custodian(world, "carol")
    params = {
        "id": new_id(),
        "kind": "deposit",
        "from_": world.pid["bob"],
        "to_": None,
        "amount": 5,
        "note": None,
        "hash": bytes(32),
    }
    transfer = {"i": params["id"]}
    bob = (world.bob.id, world.group["id"])
    async with tenant(world, app_sessionmaker, "bob") as s:
        await s.execute(text(CREATE), params)
        for user, group in (
            (world.alice.id, world.group["id"]),  # an admin who is no party
            (world.dan.id, world.group["id"]),
            (world.eve.id, world.group["id"]),
            (world.eve.id, world.other["id"]),
            ("", world.group["id"]),
            (world.bob.id, ""),
            ("", ""),
        ):
            await s.execute(_BIND, {"u": user, "g": group})
            await s.execute(_TRANSFER, transfer)
        await s.execute(_BIND, {"u": bob[0], "g": bob[1]})
    assert await notices(db_env, world) == []
    async with tenant(world, app_sessionmaker, "bob") as s:
        await s.execute(_TRANSFER, transfer)  # an old change
    assert await notices(db_env, world) == []


# ---------------------------------------------------------------- the ten minutes
async def _refinalize(world: World, std: Standard) -> None:
    for action in ("reopen", "finalize"):
        r = await world.alice.post(world.url(std.event, f"/{action}"))
        assert r.status_code == 200, r.text


async def _rows(db_env: DbEnv) -> list[tuple]:
    return await admin_query(
        db_env.admin_url,
        "SELECT id, sent_at IS NOT NULL, attempts FROM push_outbox ORDER BY id",
    )


async def test_an_identical_notice_is_held_back_for_ten_minutes(
    db_env: DbEnv, world: World
) -> None:
    await subscribe_all(world)
    std = await standard(world)
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    queued = await _rows(db_env)
    assert len(queued) == 2
    await _refinalize(world, std)
    assert await _rows(db_env) == queued  # queued already

    async def sent(minutes: int) -> None:
        await admin_query(
            db_env.admin_url,
            "UPDATE push_outbox SET attempts = 3, "
            "sent_at = now() - CAST(:m AS integer) * interval '1 minute'",
            m=minutes,
        )

    await sent(9)
    await _refinalize(world, std)
    assert await _rows(db_env) == [(i, True, 3) for i, _, _ in queued]
    await sent(11)
    await _refinalize(world, std)
    assert await _rows(db_env) == [(i, False, 0) for i, _, _ in queued]


# ---------------------------------------------------------------- push_claim
async def _claim(app_sessionmaker: Sm) -> int:
    async with app_sessionmaker() as s, s.begin():
        return len((await s.execute(_CLAIM)).all())


async def _finalized(db_env: DbEnv, world: World) -> Standard:
    await subscribe_all(world)
    std = await standard(world)
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    return std


async def _names(db_env: DbEnv, world: World) -> list[str]:
    return [name for name, _, _ in await notices(db_env, world)]


async def test_a_claim_counts_the_attempt_and_waits(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _finalized(db_env, world)
    assert await _claim(app_sessionmaker) == 2
    assert await _claim(app_sessionmaker) == 0
    assert await admin_query(
        db_env.admin_url,
        "SELECT DISTINCT attempts, next_attempt_at > now() + interval '30 seconds' "
        "FROM push_outbox",
    ) == [(1, True)]


@pytest.mark.parametrize("how", ["left", "deleted"])
async def test_a_claim_drops_who_is_no_member_any_more(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    await _finalized(db_env, world)
    await _leave(db_env, world, "carol", how)
    assert await _claim(app_sessionmaker) == 1
    assert await _names(db_env, world) == ["bob"]
    # The subscription of a deleted account goes too; that of a member who left stays.
    remaining = world.carol.id in {user for user, _ in await subscriptions(db_env)}
    assert remaining is (how == "left")


async def test_a_claim_drops_idle_and_revoked_subscriptions(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _finalized(db_env, world)
    await admin_query(
        db_env.admin_url,
        "UPDATE sessions SET last_seen_at = now() - interval '31 days' WHERE user_id = :u",
        u=world.carol.id,
    )
    assert await _claim(app_sessionmaker) == 1
    users = {user for user, _ in await subscriptions(db_env)}
    assert world.carol.id not in users and world.bob.id in users


async def test_a_claim_drops_notices_of_an_event_that_is_open_again(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    std = await _finalized(db_env, world)
    assert (await world.alice.post(world.url(std.event, "/reopen"))).status_code == 200
    assert await _claim(app_sessionmaker) == 0
    assert await notices(db_env, world) == []


async def test_a_claim_drops_a_pending_notice_of_a_decided_transfer(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await subscribe_all(world)
    transfers = f"/v1/groups/{world.group['id']}/transfers"
    body = {
        "id": new_id(),
        "kind": "payment",
        "from_person_id": world.pid["bob"],
        "to_person_id": world.pid["alice"],
        "amount": 5,
    }
    assert (await world.bob.post(transfers, body)).status_code == 201
    assert (await world.bob.post(f"{transfers}/{body['id']}/cancel")).status_code == 200
    assert await _claim(app_sessionmaker) == 0
    assert await notices(db_env, world) == []


async def test_a_claim_removes_old_rows_and_gives_up(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _finalized(db_env, world)
    await admin_query(db_env.admin_url, "UPDATE push_outbox SET attempts = 5")
    assert await _claim(app_sessionmaker) == 0
    assert [(sent, n) for _, sent, n in await _rows(db_env)] == [(True, 5)] * 2
    await admin_query(
        db_env.admin_url, "UPDATE push_outbox SET sent_at = now() - interval '23 hours'"
    )
    await _claim(app_sessionmaker)
    assert len(await _rows(db_env)) == 2
    await admin_query(
        db_env.admin_url, "UPDATE push_outbox SET sent_at = now() - interval '25 hours'"
    )
    await _claim(app_sessionmaker)
    assert await _rows(db_env) == []


async def test_a_claim_removes_a_notice_that_waited_a_day(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _finalized(db_env, world)
    await admin_query(
        db_env.admin_url, "UPDATE push_outbox SET created_at = now() - interval '25 hours'"
    )
    assert await _claim(app_sessionmaker) == 0
    assert await _rows(db_env) == []


async def test_the_functions_without_a_caller_check_need_no_setting(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _finalized(db_env, world)
    ((first,),) = await admin_query(
        db_env.admin_url,
        "SELECT id FROM push_outbox WHERE session_id = :s",
        s=await session_of(db_env, world.bob),
    )
    session = await session_of(db_env, world.carol)
    ((endpoint,),) = await admin_query(
        db_env.admin_url, "SELECT endpoint FROM push_subscriptions WHERE session_id = :s", s=session
    )
    gone = text("SELECT push_gone(:s, :e)")
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT push_done(:i)"), {"i": first})
        await s.execute(gone, {"s": session, "e": f"{ORIGIN}/another"})
    assert world.carol.id in {user for user, _ in await subscriptions(db_env)}
    async with app_sessionmaker() as s, s.begin():
        await s.execute(gone, {"s": session, "e": endpoint})
    assert world.carol.id not in {user for user, _ in await subscriptions(db_env)}
    assert await _rows(db_env) == [(first, True, 0)]


async def test_a_group_setting_alone_gives_no_access(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """An unknown user with a real group queues nothing and raises nothing."""
    await subscribe_all(world)
    std = await standard(world)
    group = uuid.UUID(world.group["id"])
    async with tenant_session(uuid.uuid4(), group, sessionmaker=app_sessionmaker) as s:
        await s.execute(_EVENT, {"i": std.event["id"]})
        await s.execute(_TRANSFER, {"i": new_id()})
    assert await notices(db_env, world) == []


@pytest.mark.parametrize(
    ("signature", "app_may_run"),
    [
        ("push_subscribe(uuid, text, text, text)", True),
        ("push_unsubscribe(uuid)", True),
        ("push_status(uuid)", True),
        ("push_enqueue_event_finalized(uuid)", True),
        ("push_enqueue_transfer(uuid)", True),
        ("push_claim(integer, interval)", True),
        ("push_done(uuid)", True),
        ("push_gone(uuid, text)", True),
        ("push_session_revoked()", False),
    ],
)
async def test_the_functions_of_0016(db_env: DbEnv, signature: str, app_may_run: bool) -> None:
    config = ["search_path=pg_catalog, public, pg_temp"]
    if signature.startswith("push_enqueue_"):
        config.append("lock_timeout=2s")
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.oid = to_regprocedure(:s)",
        s=signature,
    ) == [("opendong_owner", True, config, app_may_run, False)]


# ---------------------------------------------------------------- a locked subscription
async def test_an_enqueue_skips_a_locked_subscription(db_env: DbEnv, world: World) -> None:
    await subscribe_all(world)
    std = await standard(world)
    engine = make_engine(db_env.admin_url, pooled=False)
    try:
        async with engine.connect() as other, other.begin():
            await other.execute(
                text("SELECT 1 FROM push_subscriptions WHERE user_id = :u FOR UPDATE"),
                {"u": world.bob.id},
            )
            # Without SKIP LOCKED the call would time out after 2 s and queue nothing at all,
            # which the rows below show. This bound only catches a hang.
            async with asyncio.timeout(10):
                r = await world.alice.post(world.url(std.event, "/finalize"))
            assert r.status_code == 200, r.text
            assert await _names(db_env, world) == ["carol"]
    finally:
        await engine.dispose()


# ---------------------------------------------------------------- the cap per user
async def _sessions_of_bob(world: World, count: int) -> list[dict]:
    """The headers of ``count`` live sessions: the one he has and new devices."""
    api = world.bob.api
    headers = [api.bearer(world.bob.tokens)]
    for _ in range(count - 1):
        r = await api.login(phone=world.bob.phone, device=api.device(str(uuid.uuid4())))
        assert r.status_code == 200, r.text
        headers.append(api.bearer(r.json()["tokens"]))
    return headers


async def _put(world: World, headers: dict, phone: Subscriber) -> None:
    r = await world.bob.api.client.put(SUBSCRIPTION, json=phone.body(), headers=headers)
    assert r.status_code == 204, r.text


async def _endpoints_of(db_env: DbEnv, user_id: str) -> set[str]:
    return {endpoint for user, endpoint in await subscriptions(db_env) if user == user_id}


async def test_a_user_keeps_the_ten_newest_subscriptions(db_env: DbEnv, world: World) -> None:
    carol = await subscribe(world.carol)
    phones = [Subscriber() for _ in range(12)]
    headers = await _sessions_of_bob(world, len(phones))
    for session, phone in zip(headers, phones, strict=True):
        await _put(world, session, phone)
    kept = {phone.endpoint for phone in phones[2:]}
    assert await _endpoints_of(db_env, world.bob.id) == kept
    # The oldest of those kept subscribes again: nothing else goes.
    await _put(world, headers[2], phones[2])
    assert await _endpoints_of(db_env, world.bob.id) == kept
    # A removed device comes back: now the oldest of the others goes.
    await _put(world, headers[0], phones[0])
    assert await _endpoints_of(db_env, world.bob.id) == (
        kept - {phones[3].endpoint} | {phones[0].endpoint}
    )
    assert await _endpoints_of(db_env, world.carol.id) == {carol.endpoint}


async def test_the_cap_holds_for_subscribes_at_once(db_env: DbEnv, world: World) -> None:
    headers = await _sessions_of_bob(world, 12)
    await asyncio.gather(*(_put(world, session, Subscriber()) for session in headers))
    assert len(await _endpoints_of(db_env, world.bob.id)) == 10
