"""The database layer of the paid modules (ADR-0011, DONG-104) as the non-owner application
role: no table access, the privileges and search path of every function, ``entitlement_active``
for purchases and grants, the intent and purchase functions, the isolation of two accounts, the
owner's own path and the erasure of an account's billing rows.

Every call of the application role goes through a session that connects as ``opendong_app``
(the superuser would bypass RLS and prove nothing)."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import make_engine, user_session
from tests.conftest import DbEnv, admin_query, wipe
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import Users

Sm = async_sessionmaker[AsyncSession]
TABLES = ("billing_intents", "billing_purchases", "billing_purchase_tokens", "entitlement_grants")
APP_FUNCTIONS = {
    "entitlement_active": "uuid, text",
    "billing_intent_create": "uuid, text, bytea",
    "billing_intent_consume": "uuid, text, bytea",
    "billing_purchase_bind": "uuid, text, text, text, text, timestamptz, timestamptz",
    "billing_purchase_list": "uuid",
    "billing_purchase_due": "uuid",
    "billing_purchase_refresh": "uuid, uuid, timestamptz, text, timestamptz, timestamptz",
    # Migration 0020: the switch (the application reads it, only the owner writes it).
    "billing_enforced": "",
}
NOT_FOR_APP = {
    "billing_assert_caller": "uuid, boolean",
    "billing_user_deleted": "",
    # The owner's refund sweep, its rules function and the due helper (migration 0019).
    "billing_purchase_is_due": "text, text, timestamptz, timestamptz, timestamptz",
    "billing_refresh_apply": "uuid, uuid, timestamptz, text, timestamptz, timestamptz",
    "billing_sweep_due": "integer",
    "billing_sweep_refresh": "uuid, uuid, timestamptz, text, timestamptz, timestamptz",
}
# The functions that return a purchase token: the application one (own account) and the sweep one.
RETURNS_TOKEN = {"billing_purchase_due", "billing_sweep_due"}
UPDATE_COLUMN = {
    "billing_intents": "used_at",
    "billing_purchases": "checked_at",
    "billing_purchase_tokens": "token",
    "entitlement_grants": "revoked_at",
}
CONFLICT = "OD409"

BIND = "SELECT * FROM billing_purchase_bind(:u, :sku, :kind, :token, :linked, :until, :bought)"
LIST = "SELECT * FROM billing_purchase_list(:u)"
DUE = "SELECT * FROM billing_purchase_due(:u)"
REFRESH = "SELECT * FROM billing_purchase_refresh(:u, :id, :until, :state, :checked)"
ACTIVE = "SELECT entitlement_active(:u, :kind)"


def now() -> datetime:
    return datetime.now(UTC)


def later(**delta: float) -> datetime:
    return now() + timedelta(**delta)


@pytest.fixture(autouse=True)
async def clean_billing(db_env: DbEnv):
    """Billing rows never stay behind: the downgrade of 0019 refuses while a purchase exists."""
    yield
    await wipe(
        db_env.admin_url,
        "TRUNCATE event_chat_unlocks, billing_intents, billing_purchase_tokens, "
        "billing_purchases, entitlement_grants CASCADE",
    )


@pytest.fixture
async def users(make_api) -> Users:
    return Users(await make_api(clock=FixedClock()))


@pytest.fixture
async def world(users: Users) -> World:
    return await make_world(users)


def uid(value: object) -> uuid.UUID:
    return uuid.UUID(getattr(value, "id", value))


async def call(sm: Sm, user: object, sql: str, **params: object) -> list:
    """Run ``sql`` as the application role with ``user`` as the session user."""
    async with user_session(uid(user), sessionmaker=sm) as s:
        return list((await s.execute(text(sql), params)).fetchall())


async def refused(sm: Sm, user: object, sql: str, **params: object) -> DBAPIError:
    with pytest.raises(DBAPIError) as excinfo:
        await call(sm, user, sql, **params)
    return excinfo.value


def sqlstate(error: DBAPIError) -> str:
    return error.orig.sqlstate  # type: ignore[union-attr]


async def bind(
    sm: Sm,
    user: object,
    token: str,
    *,
    sku: str = "chat_unlock",
    kind: str = "chat",
    linked: str | None = None,
    until: datetime | None = None,
    bought: datetime | None = None,
    as_user: object = None,
) -> list:
    """``as_user`` is the session user when it differs from the user argument."""
    return await call(
        sm,
        as_user or user,
        BIND,
        u=uid(user),
        sku=sku,
        kind=kind,
        token=token,
        linked=linked,
        until=until,
        bought=bought,
    )


async def media(sm: Sm, user: object, token: str, until: datetime, **kw: object) -> list:
    return await bind(sm, user, token, sku="media_30d", kind="media", until=until, **kw)


async def seed(
    db_env: DbEnv,
    user: object,
    token: str,
    *,
    kind: str = "chat",
    state: str = "active",
    until: datetime | None = None,
    checked: datetime | None = None,
    linked: str | None = None,
    bought: datetime | None = None,
) -> uuid.UUID:
    ((row_id,),) = await admin_query(
        db_env.admin_url,
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token, linked_token, "
        "valid_until, state, checked_at, purchased_at) VALUES (:u, :sku, :kind, :token, :linked, "
        ":until, :state, COALESCE(:checked, now()), COALESCE(:bought, now())) RETURNING id",
        u=uid(user),
        sku="chat_unlock" if kind == "chat" else "media_30d",
        kind=kind,
        token=token,
        linked=linked,
        until=until,
        state=state,
        checked=checked,
        bought=bought,
    )
    return row_id


async def grant(
    db_env: DbEnv,
    *,
    user: object = None,
    group: str | None = None,
    kind: str = "chat",
    until: datetime | None = None,
    revoked: bool = False,
) -> uuid.UUID:
    ((row_id,),) = await admin_query(
        db_env.admin_url,
        "INSERT INTO entitlement_grants (kind, user_id, group_id, reason, granted_by, "
        "valid_until, revoked_at) VALUES (:kind, :u, :g, 'team', 'cli', :until, "
        "CASE WHEN :revoked THEN now() END) RETURNING id",
        kind=kind,
        u=uid(user) if user else None,
        g=uuid.UUID(group) if group else None,
        until=until,
        revoked=revoked,
    )
    return row_id


async def active(sm: Sm, asker: object, subject: object, kind: str = "chat") -> bool:
    ((value,),) = await call(sm, asker, ACTIVE, u=uid(subject) if subject else None, kind=kind)
    return value


async def age_all(db_env: DbEnv, interval: str = "2 hours") -> None:
    """A bind counts as a check, and a subscription is due at most once an hour."""
    await admin_query(
        db_env.admin_url,
        f"UPDATE billing_purchases SET checked_at = now() - interval '{interval}'",  # noqa: S608  # nosec B608
    )


async def count(db_env: DbEnv, table: str, where: str = "true") -> int:
    ((n,),) = await admin_query(db_env.admin_url, f"SELECT count(*) FROM {table} WHERE {where}")  # noqa: S608  # nosec B608
    return n


# ---------------------------------------------------------------- no direct access
async def test_direct_access_to_every_billing_table_is_refused(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    await seed(db_env, world.alice, "tok-a")
    for table, column in UPDATE_COLUMN.items():
        for sql in (
            f"SELECT * FROM {table}",  # noqa: S608  # nosec B608
            f"INSERT INTO {table} DEFAULT VALUES",  # noqa: S608  # nosec B608
            f"UPDATE {table} SET {column} = {column}",  # noqa: S608  # nosec B608
            f"DELETE FROM {table}",  # noqa: S608  # nosec B608
            f"TRUNCATE {table}",
        ):
            error = await refused(app_sessionmaker, world.alice, sql)
            assert "permission denied" in str(error), sql
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES"):
            ((has,),) = await admin_query(
                db_env.admin_url,
                f"SELECT has_table_privilege('opendong_app', '{table}', '{privilege}')",  # noqa: S608  # nosec B608
            )
            assert has is False, (table, privilege)
        for privilege in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
            ((has,),) = await admin_query(
                db_env.admin_url,
                f"SELECT has_any_column_privilege('opendong_app', '{table}', '{privilege}')",  # noqa: S608  # nosec B608
            )
            assert has is False, (table, privilege)
    # Also with no session user at all: the role, not the setting, is the barrier.
    async with app_sessionmaker() as s, s.begin():
        with pytest.raises(DBAPIError) as excinfo:
            await s.execute(text("SELECT * FROM billing_purchases"))
        assert "permission denied" in str(excinfo.value)


async def test_tables_force_rls_with_the_owner_policy_only(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner), "
        "(SELECT array_agg(p.policyname || ':' || p.roles::text || ':' || p.cmd) "
        "FROM pg_policies p WHERE p.tablename = c.relname), c.relacl IS NULL, "
        "has_table_privilege('opendong_owner', c.oid, 'SELECT') "
        "FROM pg_class c WHERE c.relname = ANY(:names) AND c.relkind = 'r' ORDER BY c.relname",
        names=list(TABLES),
    )
    assert [r[0] for r in rows] == sorted(TABLES)
    for name, enabled, forced, owner, policies, no_acl, owner_reads in rows:
        assert enabled and forced and owner == "opendong_owner", name
        assert policies == [f"{name}_owner:{{opendong_owner}}:ALL"], name
        # No ACL beyond the owner's default, so nothing is granted to anybody else.
        assert no_acl, name
        # Table level, not only column level: what the definer functions read.
        assert owner_reads, name


async def test_function_privileges_and_search_path(db_env: DbEnv) -> None:
    signatures = APP_FUNCTIONS | NOT_FOR_APP
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0), pg_get_function_result(p.oid) "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND (p.proname LIKE 'billing\\_%' "
        "OR p.proname = 'entitlement_active') ORDER BY p.proname",
    )
    assert {r[0] for r in rows} == set(signatures)
    for name, definer, config, owner, app_may, public_may, result in rows:
        assert definer and owner == "opendong_owner", name
        # pg_temp is the last entry, also of the helpers and the trigger function.
        assert config == ["search_path=pg_catalog, public, pg_temp"], name
        assert not public_may, name
        assert app_may is (name in APP_FUNCTIONS), name
        # The plain token leaves the database through these two functions and nothing else; the
        # application can call only the first, which answers for its own account.
        assert ("token" in result) is (name in RETURNS_TOKEN), (name, result)
    for name, args in signatures.items():
        ((found,),) = await admin_query(
            db_env.admin_url, f"SELECT to_regprocedure('public.{name}({args})') IS NOT NULL"
        )
        assert found is True, name


# ---------------------------------------------------------------- entitlement_active
async def test_a_purchase_gives_the_entitlement_while_it_lasts(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    assert await active(sm, a, a, "chat") is False
    await seed(db_env, a, "chat-ok")
    assert await active(sm, a, a, "chat") is True
    # The kind matters, an unknown kind is false.
    assert await active(sm, a, a, "media") is False
    assert await active(sm, a, a, "other") is False
    assert await active(sm, a, None, "chat") is False
    await seed(db_env, a, "media-ok", kind="media", until=later(days=3))
    assert await active(sm, a, a, "media") is True


@pytest.mark.parametrize(
    ("kind", "state", "until", "expected"),
    [
        ("chat", "active", None, True),
        ("chat", "refunded", None, False),
        ("chat", "expired", None, False),
        ("media", "active", later(days=1), True),
        ("media", "active", later(seconds=-5), False),
        ("media", "expired", later(days=1), False),
        ("media", "refunded", later(days=1), False),
    ],
)
async def test_purchase_states(
    world: World, app_sessionmaker: Sm, db_env: DbEnv, kind, state, until, expected
) -> None:
    await seed(db_env, world.alice, "tok", kind=kind, state=state, until=until)
    assert await active(app_sessionmaker, world.alice, world.alice, kind) is expected


async def test_grants_direct_group_future_member_revoked_and_expired(
    world: World, users: Users, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, group = app_sessionmaker, world.group["id"]
    # A direct grant covers its user only.
    direct = await grant(db_env, user=world.bob)
    assert await active(sm, world.alice, world.bob) is True
    assert await active(sm, world.bob, world.carol) is False
    assert await active(sm, world.bob, world.bob, "media") is False
    await admin_query(db_env.admin_url, "UPDATE entitlement_grants SET revoked_at = now()")
    assert await active(sm, world.bob, world.bob) is False
    await admin_query(db_env.admin_url, "DELETE FROM entitlement_grants WHERE id = :i", i=direct)
    # A group grant covers every active member now.
    await grant(db_env, group=group)
    for member in (world.alice, world.bob, world.carol, world.dan):
        assert await active(sm, member, member) is True
    # The other group, and nobody at all, are not covered.
    assert await active(sm, world.eve, world.eve) is False
    assert await active(sm, world.alice, world.eve) is False
    assert await active(sm, world.bob, world.bob, "media") is False
    # A member who joins later is covered at once.
    newcomer = await users.new("Newcomer")
    assert await active(sm, newcomer, newcomer) is False
    await newcomer.join(world.alice, world.group)
    assert await active(sm, newcomer, newcomer) is True
    # A member who left is not covered any more.
    assert (await newcomer.leave(world.group)).status_code in (200, 204)
    assert await active(sm, newcomer, newcomer) is False
    assert await active(sm, world.alice, world.alice) is True


async def test_revoked_and_expired_grants(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, group = app_sessionmaker, world.group["id"]
    await grant(db_env, group=group, revoked=True)
    await grant(db_env, user=world.bob, until=later(seconds=-5))
    await grant(db_env, user=world.carol, until=later(days=1), revoked=True)
    for member in (world.alice, world.bob, world.carol):
        assert await active(sm, member, member) is False
    await grant(db_env, user=world.bob, until=later(days=1))
    assert await active(sm, world.bob, world.bob) is True
    await grant(db_env, group=group, kind="media", until=later(seconds=-5))
    assert await active(sm, world.alice, world.alice, "media") is False
    await grant(db_env, group=group, kind="media")
    assert await active(sm, world.alice, world.alice, "media") is True


async def test_an_empty_session_user_changes_nothing_and_gives_nothing(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    await seed(db_env, world.alice, "tok")
    for setting in ("", None):
        async with app_sessionmaker() as s, s.begin():
            if setting is not None:
                await s.execute(text("SELECT set_config('app.user_id', :v, true)"), {"v": setting})
            # entitlement_active takes its subject from the argument, never from the session.
            ((value,),) = await s.execute(text(ACTIVE), {"u": uid(world.alice), "kind": "chat"})
            assert value is True
            ((value,),) = await s.execute(text(ACTIVE), {"u": None, "kind": "chat"})
            assert value is False
    # Every other function refuses an empty or missing session user, whoever it is asked about.
    for setting in ("", None):
        for sql, params in (
            (LIST, {"u": uid(world.alice)}),
            (DUE, {"u": uid(world.alice)}),
            (LIST, {"u": None}),
            (
                BIND,
                {
                    "u": uid(world.alice),
                    "sku": "chat_unlock",
                    "kind": "chat",
                    "token": "tok",
                    "linked": None,
                    "until": None,
                    "bought": None,
                },
            ),
            (
                "SELECT billing_intent_create(:u, 'chat_unlock', decode(repeat('ab', 32), 'hex'))",
                {"u": uid(world.alice)},
            ),
            (
                "SELECT billing_intent_consume(:u, 'chat_unlock', decode(repeat('ab', 32), 'hex'))",
                {"u": uid(world.alice)},
            ),
        ):
            async with app_sessionmaker() as s:
                with pytest.raises(DBAPIError) as excinfo:
                    async with s.begin():
                        if setting is not None:
                            await s.execute(
                                text("SELECT set_config('app.user_id', :v, true)"), {"v": setting}
                            )
                        await s.execute(text(sql), params)
                assert sqlstate(excinfo.value) == "42501", (setting, sql)


# ---------------------------------------------------------------- two accounts
async def test_a_member_sees_the_organizer_entitlement_and_nothing_else(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a, b = app_sessionmaker, world.alice, world.bob
    assert await active(sm, b, a) is False
    row_id = (await bind(sm, a, "tok-of-alice"))[0].id
    # Bob's session asks about Alice and gets the answer.
    assert await active(sm, b, a) is True
    # Bob cannot list, check, refresh or bind what is Alice's.
    for sql, params in (
        (LIST, {"u": uid(a)}),
        (DUE, {"u": uid(a)}),
        (
            REFRESH,
            {"u": uid(a), "id": row_id, "until": None, "state": "refunded", "checked": None},
        ),
    ):
        assert sqlstate(await refused(sm, b, sql, **params)) == "42501", sql
    # Bob's own view is empty, Alice's refresh through Bob's id finds nothing.
    assert await call(sm, b, LIST, u=uid(b)) == []
    assert await call(sm, b, DUE, u=uid(b)) == []
    assert (
        await call(
            sm,
            b,
            REFRESH,
            u=uid(b),
            id=row_id,
            until=None,
            state="refunded",
            checked=None,
        )
        == []
    )
    # Alice's token for Bob fails with the conflict code, and leaves no row of Bob.
    error = await refused(
        sm,
        b,
        BIND,
        u=uid(b),
        sku="chat_unlock",
        kind="chat",
        token="tok-of-alice",
        linked=None,
        until=None,
        bought=None,
    )
    assert sqlstate(error) == CONFLICT
    assert "billing_token_conflict" in str(error)
    assert "tok-of-alice" not in str(error.orig)
    assert await count(db_env, "billing_purchases", f"user_id = '{uid(b)}'") == 0
    # A purchase of Bob's own does not change Alice's row either.
    await bind(sm, b, "tok-of-bob")
    rows = await call(sm, a, LIST, u=uid(a))
    assert [r.id for r in rows] == [row_id] and rows[0].state == "active"
    # Alice cannot act in Bob's name either.
    assert sqlstate(await refused(sm, a, LIST, u=uid(b))) == "42501"
    # An intent of Alice does not work for Bob, with Bob's id (false) or Alice's (refused).
    digest = "ab" * 32
    create = "SELECT * FROM billing_intent_create(:u, 'chat_unlock', decode(:h, 'hex'))"
    consume = "SELECT billing_intent_consume(:u, 'chat_unlock', decode(:h, 'hex'))"
    await call(sm, a, create, u=uid(a), h=digest)
    assert await call(sm, b, consume, u=uid(b), h=digest) == [(False,)]
    assert sqlstate(await refused(sm, b, consume, u=uid(a), h=digest)) == "42501"
    assert await call(sm, a, consume, u=uid(a), h=digest) == [(True,)]


async def test_the_owner_path_without_a_session_user(world: World, db_env: DbEnv) -> None:
    """The server CLI runs as the owner with nothing set: it reads the three tables, inserts
    grants and revokes them, through the policy for the owner."""
    await seed(db_env, world.alice, "tok-owner")
    engine = make_engine(db_env.owner_url, pooled=False)
    try:
        async with engine.begin() as conn:
            assert (await conn.execute(text("SELECT current_user"))).scalar_one() == (
                "opendong_owner"
            )
            for table in TABLES:
                assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() >= 0  # noqa: S608  # nosec B608
            assert (
                await conn.execute(text("SELECT count(*) FROM billing_purchases"))
            ).scalar_one() == 1
            gid = (
                await conn.execute(
                    text(
                        "INSERT INTO entitlement_grants (kind, group_id, reason, granted_by) "
                        "VALUES ('media', :g, 'gift', 'cli') RETURNING id"
                    ),
                    {"g": uuid.UUID(world.group["id"])},
                )
            ).scalar_one()
            assert (
                await conn.execute(text(ACTIVE), {"u": uid(world.bob), "kind": "media"})
            ).scalar_one() is True
            revoked = await conn.execute(
                text("UPDATE entitlement_grants SET revoked_at = now() WHERE id = :i"), {"i": gid}
            )
            assert revoked.rowcount == 1
            assert (
                await conn.execute(text(ACTIVE), {"u": uid(world.bob), "kind": "media"})
            ).scalar_one() is False
            await conn.execute(
                text(
                    "INSERT INTO entitlement_grants (kind, user_id, reason, granted_by) "
                    "VALUES ('chat', :u, 'team', 'cli')"
                ),
                {"u": uid(world.carol)},
            )
    finally:
        await engine.dispose()


async def test_grant_shape_is_checked(world: World, db_env: DbEnv) -> None:
    ok = "INSERT INTO entitlement_grants (kind, user_id, group_id, reason, granted_by) VALUES "
    uid_, gid = uid(world.alice), uuid.UUID(world.group["id"])
    for values in (
        "('chat', NULL, NULL, 'r', 'cli')",
        f"('chat', '{uid_}', '{gid}', 'r', 'cli')",
        f"('chat', '{uid_}', NULL, '', 'cli')",
        f"('chat', '{uid_}', NULL, 'r', ' ')",
        f"('files', '{uid_}', NULL, 'r', 'cli')",
    ):
        with pytest.raises(DBAPIError):
            await admin_query(db_env.admin_url, ok + values)
    await admin_query(db_env.admin_url, ok + f"('chat', '{uid_}', NULL, 'r', 'cli')")


# ---------------------------------------------------------------- intents
DIGEST = "cd" * 32
INTENT = "SELECT * FROM billing_intent_create(:u, :sku, decode(:h, 'hex'))"
CONSUME = "SELECT billing_intent_consume(:u, :sku, decode(:h, 'hex'))"


async def test_an_intent_is_created_for_fifteen_minutes_and_stores_the_hash(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    ((intent_id, expires),) = await call(sm, a, INTENT, u=uid(a), sku="chat_unlock", h=DIGEST)
    ((user_id, sku, stored, lifetime, used),) = await admin_query(
        db_env.admin_url,
        "SELECT user_id, sku, encode(payload_hash, 'hex'), expires_at - created_at, used_at "
        "FROM billing_intents WHERE id = :i",
        i=intent_id,
    )
    assert (user_id, sku, stored, used) == (uid(a), "chat_unlock", DIGEST, None)
    assert lifetime == timedelta(minutes=15)
    assert expires - now() < timedelta(minutes=15, seconds=5)
    # The hash is all that is stored: no column holds a payload.
    columns = await admin_query(
        db_env.admin_url,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'billing_intents' AND column_name LIKE '%payload%'",
    )
    assert columns == [("payload_hash",)]
    # A hash of another length and a hash used twice are refused.
    bad = await refused(sm, a, INTENT, u=uid(a), sku="chat_unlock", h="ab" * 16)
    assert sqlstate(bad) == "23514"
    again = await refused(sm, a, INTENT, u=uid(a), sku="media_30d", h=DIGEST)
    assert sqlstate(again) == "23505"


async def test_consume_answers_for_the_issuing_user_and_sku_whatever_the_state(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a, b = app_sessionmaker, world.alice, world.bob
    await call(sm, a, INTENT, u=uid(a), sku="chat_unlock", h=DIGEST)
    assert await call(sm, a, CONSUME, u=uid(a), sku="chat_unlock", h=DIGEST) == [(True,)]
    ((used,),) = await admin_query(db_env.admin_url, "SELECT used_at FROM billing_intents")
    assert used is not None
    # Single use is not enforced: a restore re-sends the payload. The first time stays.
    assert await call(sm, a, CONSUME, u=uid(a), sku="chat_unlock", h=DIGEST) == [(True,)]
    ((used_again,),) = await admin_query(db_env.admin_url, "SELECT used_at FROM billing_intents")
    assert used_again == used
    # Expired: still true.
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_intents SET created_at = now() - interval '2 days', "
        "expires_at = now() - interval '1 day'",
    )
    assert await call(sm, a, CONSUME, u=uid(a), sku="chat_unlock", h=DIGEST) == [(True,)]
    # Another sku, an unknown payload, another account: false.
    assert await call(sm, a, CONSUME, u=uid(a), sku="media_30d", h=DIGEST) == [(False,)]
    assert await call(sm, a, CONSUME, u=uid(a), sku="chat_unlock", h="ee" * 32) == [(False,)]
    assert await call(sm, b, CONSUME, u=uid(b), sku="chat_unlock", h=DIGEST) == [(False,)]
    assert sqlstate(await refused(sm, b, CONSUME, u=uid(a), sku="chat_unlock", h=DIGEST)) == "42501"


# ---------------------------------------------------------------- purchases
async def test_bind_creates_a_row_and_never_returns_the_token(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    bought = later(days=-2)
    (row,) = await bind(sm, a, "tok-1", bought=bought)
    assert list(row._mapping) == [
        "id",
        "sku",
        "kind",
        "valid_until",
        "state",
        "purchased_at",
        "checked_at",
    ]
    assert (row.sku, row.kind, row.valid_until, row.state) == (
        "chat_unlock",
        "chat",
        None,
        "active",
    )
    assert abs(row.purchased_at - bought) < timedelta(seconds=1)
    (listed,) = await call(sm, a, LIST, u=uid(a))
    assert listed == row
    assert "token" not in "".join(listed._mapping)
    ((token, user_id),) = await admin_query(
        db_env.admin_url, "SELECT purchase_token, user_id FROM billing_purchases"
    )
    assert (token, user_id) == ("tok-1", uid(a))


async def test_bind_is_idempotent_and_only_extends(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    (first,) = await bind(sm, a, "tok-1")
    (second,) = await bind(sm, a, "tok-1")
    assert second.id == first.id and second.state == "active"
    assert second.checked_at >= first.checked_at
    assert await count(db_env, "billing_purchases") == 1
    end = later(days=30)
    (m1,) = await media(sm, a, "sub-1", end)
    (m2,) = await media(sm, a, "sub-1", end + timedelta(days=30))
    assert m2.id == m1.id and m2.valid_until > m1.valid_until
    # A smaller period does not shorten it.
    (m3,) = await media(sm, a, "sub-1", end)
    assert m3.valid_until == m2.valid_until
    assert await count(db_env, "billing_purchases") == 2
    # A chat purchase stays without an end whatever the caller sends.
    (c,) = await bind(sm, a, "tok-1", until=later(days=9))
    assert c.valid_until is None


async def test_a_renewal_or_restored_token_updates_the_same_row(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    end = later(days=30)
    (first,) = await media(sm, a, "sub-T0", end)
    # The token of a renewal links to the first token: same row, longer period.
    (renewed,) = await media(sm, a, "sub-T1", end + timedelta(days=30), linked="sub-T0")
    assert renewed.id == first.id
    assert renewed.valid_until == end + timedelta(days=30)
    # A third token of the same family too.
    (again,) = await media(sm, a, "sub-T2", end + timedelta(days=60), linked="sub-T0")
    assert again.id == first.id
    ((n, token),) = await admin_query(
        db_env.admin_url, "SELECT count(*), max(purchase_token) FROM billing_purchases"
    )
    assert (n, token) == (1, "sub-T0")
    # A restore on a new device: the renewal token arrives first, its family is new.
    (restored,) = await media(sm, a, "fam-T3", end, linked="fam-T0")
    (next_one,) = await media(sm, a, "fam-T4", end + timedelta(days=30), linked="fam-T0")
    assert next_one.id == restored.id and next_one.valid_until == end + timedelta(days=30)
    assert await count(db_env, "billing_purchases") == 2
    # The expired row with a longer period is active again; a refund stays a refund.
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET state = 'expired', valid_until = now() - interval '1 day' "
        "WHERE purchase_token = 'sub-T0'",
    )
    (revived,) = await media(sm, a, "sub-T9", later(days=30), linked="sub-T0")
    assert revived.id == first.id and revived.state == "active"
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET state = 'refunded' WHERE id = :i",
        i=first.id,
    )
    (stays,) = await media(sm, a, "sub-T0", later(days=90))
    assert stays.state == "refunded"


async def test_a_token_or_linked_token_of_another_account_is_a_conflict(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a, b = app_sessionmaker, world.alice, world.bob
    end = later(days=30)
    (mine,) = await media(sm, a, "a-T1", end, linked="a-T0")
    before = await admin_query(db_env.admin_url, "SELECT * FROM billing_purchases ORDER BY id")
    attempts = (
        {"token": "a-T1"},  # its token
        {"token": "a-T1", "linked": "a-T0"},
        {"token": "b-fresh", "linked": "a-T0"},  # its linked token as the linked token
        {"token": "b-fresh", "linked": "a-T1"},  # its token as the linked token
        {"token": "a-T0"},  # its linked token as the token
    )
    for attempt in attempts:
        token = attempt["token"]
        error = await refused(
            sm,
            b,
            BIND,
            u=uid(b),
            sku="media_30d",
            kind="media",
            token=token,
            linked=attempt.get("linked"),
            until=end,
            bought=None,
        )
        assert sqlstate(error) == CONFLICT, attempt
        assert "billing_token_conflict" in str(error)
        for secret in ("a-T1", "a-T0"):
            assert secret not in str(error.orig), attempt
    assert (
        await admin_query(db_env.admin_url, "SELECT * FROM billing_purchases ORDER BY id") == before
    )
    assert await call(sm, b, LIST, u=uid(b)) == []
    assert (await call(sm, a, LIST, u=uid(a)))[0].id == mine.id
    # The same attempt of the owner is fine.
    (own,) = await media(sm, a, "a-T1", end, linked="a-T0")
    assert own.id == mine.id


async def test_concurrent_binds_of_one_token_leave_one_owner(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    import asyncio

    sm = app_sessionmaker
    results = await asyncio.gather(
        *(bind(sm, user, "tok-race") for user in (world.alice, world.bob, world.carol)),
        return_exceptions=True,
    )
    winners = [r for r in results if not isinstance(r, BaseException)]
    losers = [r for r in results if isinstance(r, DBAPIError)]
    assert len(winners) == 1 and len(losers) == 2, results
    assert {sqlstate(e) for e in losers} == {CONFLICT}
    assert await count(db_env, "billing_purchases") == 1


async def test_bind_rejects_an_invalid_purchase(world: World, app_sessionmaker: Sm) -> None:
    sm, a = app_sessionmaker, world.alice
    for kwargs in (
        {"token": ""},
        {"token": "t", "kind": "files"},
        {"token": "t", "kind": "media", "until": None},
        {"token": "secret-" + "x" * 2050},
        {"token": "secret-ok", "linked": "secret-" + "y" * 2050},
        {"token": "secret-ok", "sku": "s" * 65},
        {"token": "secret-ok", "sku": ""},
    ):
        kwargs = {"sku": "media_30d", "kind": "chat"} | kwargs
        with pytest.raises(DBAPIError) as excinfo:
            await bind(sm, a, **kwargs)
        assert sqlstate(excinfo.value) == "22023", kwargs
        # Nothing of the call, no token, in the message or the detail.
        assert "secret-" not in str(excinfo.value.orig), kwargs
    # A linked token equal to the token is no link.
    (row,) = await bind(sm, a, "same-token", linked="same-token")
    assert row.state == "active"


async def test_table_shape_is_checked(world: World, db_env: DbEnv) -> None:
    insert = (
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token, linked_token, "
        "valid_until) VALUES (:u, 'x', :kind, :token, :linked, :until)"
    )
    base = {"u": uid(world.alice), "kind": "chat", "token": "t", "linked": None, "until": None}
    for change in (
        {"until": later(days=1)},  # chat has no end
        {"kind": "media"},  # a subscription has one
        {"kind": "media", "until": later(days=1), "linked": "t"},  # linked to itself
        {"kind": "files"},
        {"token": ""},
    ):
        with pytest.raises(DBAPIError):
            await admin_query(db_env.admin_url, insert, **(base | change))
    await admin_query(db_env.admin_url, insert, **base)
    with pytest.raises(DBAPIError):  # unique token
        await admin_query(db_env.admin_url, insert, **base)


async def test_list_is_the_callers_own_in_order(world: World, app_sessionmaker: Sm) -> None:
    sm, a = app_sessionmaker, world.alice
    assert await call(sm, a, LIST, u=uid(a)) == []
    (one,) = await bind(sm, a, "t-1")
    (two,) = await media(sm, a, "t-2", later(days=5))
    assert [r.id for r in await call(sm, a, LIST, u=uid(a))] == [one.id, two.id]


def due_table() -> dict[str, tuple[bool, dict]]:
    """name -> (is it due, seed arguments), for both the app's ``billing_purchase_due`` and the
    owner's ``billing_sweep_due``: they share one rule (``billing_purchase_is_due``).

    A subscription is due when it ends within a day or has ended less than seven days ago, or
    when it was not checked for seven days; always only when the last check is over an hour old.
    A one-time purchase is due after 24 hours for its first 30 days, then after 30 days."""
    two_hours = later(hours=-2)
    return {
        "sub-far-fresh": (False, {"until": later(days=3), "checked": two_hours}),
        "sub-far-6d": (False, {"until": later(days=3), "checked": later(days=-6)}),
        "sub-far-8d": (True, {"until": later(days=3), "checked": later(days=-8)}),
        "sub-far-8d-just-checked": (
            False,
            {"until": later(days=3), "checked": later(minutes=-30)},
        ),
        "sub-far-30d-away": (False, {"until": later(days=30), "checked": later(days=-6)}),
        "sub-far-30d-away-8d": (True, {"until": later(days=30), "checked": later(days=-8)}),
        "sub-soon": (True, {"until": later(hours=12), "checked": two_hours}),
        "sub-soon-just-checked": (False, {"until": later(hours=12), "checked": later(minutes=-10)}),
        "sub-over": (
            True,
            {"until": later(days=-1), "linked": "sub-first", "checked": two_hours},
        ),
        "sub-expired": (
            True,
            {"until": later(days=-6), "state": "expired", "checked": two_hours},
        ),
        # Dead for more than seven days: not asked about again, active row or expired row, however
        # old the last check is.
        "sub-dead": (
            False,
            {"until": later(days=-9), "state": "expired", "checked": later(days=-30)},
        ),
        "sub-dead-active": (False, {"until": later(days=-8), "checked": later(days=-30)}),
        "sub-refunded": (
            False,
            {"until": later(days=-1), "state": "refunded", "checked": later(days=-30)},
        ),
        "sub-far-refunded": (
            False,
            {"until": later(days=3), "state": "refunded", "checked": later(days=-30)},
        ),
        "chat-old": (True, {"kind": "chat", "checked": later(hours=-25)}),
        "chat-23h": (False, {"kind": "chat", "checked": later(hours=-23)}),
        "chat-new": (False, {"kind": "chat", "checked": later(hours=-1)}),
        "chat-refunded": (False, {"kind": "chat", "state": "refunded", "checked": later(days=-9)}),
        "chat-expired": (False, {"kind": "chat", "state": "expired", "checked": later(days=-9)}),
        # The 30 day horizon: daily while the purchase is younger than 30 days, then monthly.
        "chat-d29-25h": (
            True,
            {"kind": "chat", "bought": later(days=-29), "checked": later(hours=-25)},
        ),
        "chat-d29-23h": (
            False,
            {"kind": "chat", "bought": later(days=-29), "checked": later(hours=-23)},
        ),
        "chat-d31-25h": (
            False,
            {"kind": "chat", "bought": later(days=-31), "checked": later(hours=-25)},
        ),
        "chat-d31-29d": (
            False,
            {"kind": "chat", "bought": later(days=-31), "checked": later(days=-29)},
        ),
        "chat-d31-31d": (
            True,
            {"kind": "chat", "bought": later(days=-31), "checked": later(days=-31)},
        ),
        "chat-d400-31d": (
            True,
            {"kind": "chat", "bought": later(days=-400), "checked": later(days=-31)},
        ),
        "chat-d400-refunded": (
            False,
            {
                "kind": "chat",
                "bought": later(days=-400),
                "state": "refunded",
                "checked": later(days=-90),
            },
        ),
    }


async def test_due_lists_what_has_to_be_asked_again(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    table = due_table()
    rows = {}
    for name, (_, args) in table.items():
        rows[name] = await seed(db_env, a, name, **({"kind": "media"} | args))
    due = await call(sm, a, DUE, u=uid(a))
    wanted = {rows[name] for name, (is_due, _) in table.items() if is_due}
    assert {r.id for r in due} == wanted, sorted(
        name for name, row in rows.items() if (row in {r.id for r in due}) != (row in wanted)
    )
    by_id = {r.id: r for r in due}
    over = by_id[rows["sub-over"]]
    # The token is the first one of the subscription: the linked token of a row made from a
    # renewal token.
    assert (over.sku, over.kind, over.token, over.linked_token) == (
        "media_30d",
        "media",
        "sub-first",
        "sub-first",
    )
    assert by_id[rows["chat-old"]].token == "chat-old"
    # Nobody else's rows.
    assert await call(sm, world.bob, DUE, u=uid(world.bob)) == []


async def test_due_puts_the_longest_unchecked_row_first(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    # Created in the order r1, r2, r3 but checked in the order r3, r1, r2: the oldest check is
    # first, and a row that was just touched moves to the back whatever its age.
    r1 = await seed(db_env, a, "r1", kind="media", until=later(hours=5), checked=later(hours=-5))
    r2 = await seed(db_env, a, "r2", kind="media", until=later(hours=5), checked=later(hours=-3))
    r3 = await seed(db_env, a, "r3", kind="media", until=later(hours=5), checked=later(hours=-9))
    assert [r.id for r in await call(sm, a, DUE, u=uid(a))] == [r3, r1, r2]
    # Same check time: the creation order decides.
    await admin_query(
        db_env.admin_url, "UPDATE billing_purchases SET checked_at = now() - interval '2 hours'"
    )
    assert [r.id for r in await call(sm, a, DUE, u=uid(a))] == [r1, r2, r3]
    # A touch (no new end, no new state) only moves the check time; the row leaves the list.
    (touched,) = await call(sm, a, REFRESH, u=uid(a), id=r1, until=None, state=None, checked=None)
    assert touched.state == "active" and touched.valid_until is not None
    assert [r.id for r in await call(sm, a, DUE, u=uid(a))] == [r2, r3]


async def test_creating_an_intent_removes_the_own_unused_ones_expired_over_a_day_ago(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a, b = app_sessionmaker, world.alice, world.bob

    def sha(tag: str) -> str:
        return hashlib.sha256(tag.encode()).hexdigest()

    async def plant(user: object, tag: str, *, expired_days: float, used: bool) -> None:
        await admin_query(
            db_env.admin_url,
            "INSERT INTO billing_intents (user_id, sku, payload_hash, created_at, expires_at, "
            "used_at) VALUES (:u, 'chat_unlock', decode(:h, 'hex'), "
            "now() - make_interval(secs => :s) - interval '15 minutes', "
            "now() - make_interval(secs => :s), CASE WHEN :used THEN now() END)",
            u=uid(user),
            h=sha(tag),
            s=expired_days * 86400,
            used=used,
        )

    await plant(a, "a-old-unused", expired_days=1.5, used=False)
    await plant(a, "a-old-used", expired_days=1.5, used=True)
    await plant(a, "a-recent-unused", expired_days=0.5, used=False)
    await plant(b, "b-old-unused", expired_days=3, used=False)
    await call(sm, a, INTENT, u=uid(a), sku="chat_unlock", h=DIGEST)
    hashes = "SELECT encode(payload_hash, 'hex') FROM billing_intents WHERE user_id = :u"
    left = {h for (h,) in await admin_query(db_env.admin_url, hashes, u=uid(a))}
    # Only the old unused one of this account is gone: a used one stays (a restore needs it),
    # so does a recent one, and nothing of another account is touched.
    assert left == {sha("a-old-used"), sha("a-recent-unused"), DIGEST}
    assert {h for (h,) in await admin_query(db_env.admin_url, hashes, u=uid(b))} == {
        sha("b-old-unused")
    }


async def test_refresh_updates_one_own_row(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    sub = await seed(db_env, a, "sub", kind="media", until=later(hours=1), checked=later(days=-2))
    chat = await seed(db_env, a, "chat", checked=later(days=-2))
    end = later(days=30)
    (row,) = await call(
        sm, a, REFRESH, u=uid(a), id=sub, until=end, state="active", checked=later(hours=-1)
    )
    assert row.id == sub and row.valid_until == end and row.state == "active"
    assert abs(row.checked_at - later(hours=-1)) < timedelta(seconds=2)
    # NULL leaves a value; the time of the check never lies in the future.
    (row,) = await call(
        sm, a, REFRESH, u=uid(a), id=sub, until=None, state=None, checked=later(days=9)
    )
    assert row.valid_until == end and row.state == "active"
    assert row.checked_at <= now() + timedelta(seconds=2)
    # A chat purchase has no end.
    (row,) = await call(
        sm, a, REFRESH, u=uid(a), id=chat, until=later(days=5), state=None, checked=None
    )
    assert row.valid_until is None
    (row,) = await call(
        sm, a, REFRESH, u=uid(a), id=chat, until=None, state="refunded", checked=None
    )
    assert row.state == "refunded"
    assert await active(sm, a, a, "chat") is False
    # A refund is final.
    (row,) = await call(sm, a, REFRESH, u=uid(a), id=chat, until=None, state="active", checked=None)
    assert row.state == "refunded"
    # An unknown state is refused before the table (whose error would show the row and its
    # token); an unknown or foreign row finds nothing.
    error = await refused(sm, a, REFRESH, u=uid(a), id=sub, until=None, state="gone", checked=None)
    assert sqlstate(error) == "22023" and "Failing row" not in str(error.orig)
    unknown = uuid.uuid4()
    assert (
        await call(sm, a, REFRESH, u=uid(a), id=unknown, until=None, state=None, checked=None) == []
    )


SEEN_REFRESH = "SELECT * FROM billing_purchase_refresh(:u, :id, :until, :state, NULL, :seen)"
SEEN_SWEEP_REFRESH = "SELECT * FROM billing_sweep_refresh(:u, :id, :until, :state, NULL, :seen)"


async def test_a_refresh_answer_that_is_stale_is_skipped(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    """The caller passes the ``checked_at`` it read (``due`` returns it). A bind or refresh that
    happened while Bazaar was asked changes it, and the answer must not shorten the renewed row."""
    sm, a = app_sessionmaker, world.alice
    old_end = later(hours=6)
    row = await seed(db_env, a, "stale", kind="media", until=old_end, checked=later(days=-2))
    (due,) = await call(sm, a, DUE, u=uid(a))  # (id, sku, kind, token, linked_token, checked_at)
    assert due.id == row and due.token == "stale"
    seen = due.checked_at
    assert abs(seen - later(days=-2)) < timedelta(seconds=2)
    # The same row is renewed meanwhile (a bind of the same token moves checked_at).
    renewed_end = later(days=30)
    (bound,) = await media(sm, a, "stale", renewed_end)
    assert bound.checked_at > seen
    # The answer of the old read says "ends soon": skipped, the row keeps the renewed end.
    skipped = await call(
        sm, a, SEEN_REFRESH, u=uid(a), id=row, until=old_end, state="active", seen=seen
    )
    assert skipped == []
    ((end, checked),) = await admin_query(
        db_env.admin_url, "SELECT valid_until, checked_at FROM billing_purchases WHERE id = :i",
        i=row,
    )  # fmt: skip
    assert abs(end - renewed_end) < timedelta(seconds=1) and checked == bound.checked_at
    # An answer that carries the checked_at of the row as it is now is written.
    (done,) = await call(
        sm, a, SEEN_REFRESH, u=uid(a), id=row, until=old_end, state="active",
        seen=bound.checked_at,
    )  # fmt: skip
    assert abs(done.valid_until - old_end) < timedelta(seconds=1)
    # No seen value, no guard.
    (again,) = await call(
        sm, a, SEEN_REFRESH, u=uid(a), id=row, until=renewed_end, state="active", seen=None
    )
    assert abs(again.valid_until - renewed_end) < timedelta(seconds=1)


async def test_a_stale_refund_is_still_written_and_the_sweep_has_the_same_guard(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    a = world.alice
    chat = await seed(db_env, a, "stale-chat", checked=later(days=-2))
    sub = await seed(
        db_env, a, "stale-sub", kind="media", until=later(hours=6), checked=later(days=-3)
    )
    # (id, user_id, sku, kind, token, purchase_age, checked_at)
    due = {r[0]: r for r in await as_owner(db_env, "SELECT * FROM billing_sweep_due(10)")}
    assert {chat, sub} <= set(due)
    seen_chat, seen_sub = due[chat][6], due[sub][6]
    assert abs(seen_sub - later(days=-3)) < timedelta(seconds=2)
    # Another check happens in between.
    for row in (chat, sub):
        await admin_query(
            db_env.admin_url, "UPDATE billing_purchases SET checked_at = now() WHERE id = :i", i=row
        )  # fmt: skip
    # The sweep skips a stale answer for the subscription ...
    stale = await as_owner(
        db_env, SEEN_SWEEP_REFRESH, u=uid(a), id=sub, until=later(hours=1), state="active",
        seen=seen_sub,
    )  # fmt: skip
    assert stale == []
    # ... but a refund is final and true whenever it was read.
    (refunded,) = await as_owner(
        db_env, SEEN_SWEEP_REFRESH, u=uid(a), id=chat, until=None, state="refunded",
        seen=seen_chat,
    )  # fmt: skip
    assert refunded[4] == "refunded"


async def token_rows(db_env: DbEnv) -> dict[str, uuid.UUID]:
    sql = "SELECT token, purchase_id FROM billing_purchase_tokens"
    return dict(await admin_query(db_env.admin_url, sql))


async def test_every_token_of_a_family_is_remembered_and_belongs_to_one_account(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a, b = app_sessionmaker, world.alice, world.bob
    end = later(hours=12)
    (first,) = await media(sm, a, "fam-T0", end)
    (renewed,) = await media(sm, a, "fam-T1", end + timedelta(days=30), linked="fam-T0")
    assert renewed.id == first.id
    assert await token_rows(db_env) == {"fam-T0": first.id, "fam-T1": first.id}
    before = await admin_query(db_env.admin_url, "SELECT * FROM billing_purchases ORDER BY id")
    # B cannot take the renewal token, alone or as the link of a newer token.
    for token, linked in (("fam-T1", None), ("fam-T2", "fam-T1"), ("fam-T2", "fam-T0")):
        error = await refused(
            sm,
            b,
            BIND,
            u=uid(b),
            sku="media_30d",
            kind="media",
            token=token,
            linked=linked,
            until=end,
            bought=None,
        )
        assert sqlstate(error) == CONFLICT, (token, linked)
        assert "fam-T" not in str(error.orig)
    assert await token_rows(db_env) == {"fam-T0": first.id, "fam-T1": first.id}
    after = await admin_query(db_env.admin_url, "SELECT * FROM billing_purchases ORDER BY id")
    assert after == before
    assert await call(sm, b, LIST, u=uid(b)) == []
    # A binds the next token linked to the renewal token: the same row.
    (third,) = await media(sm, a, "fam-T2", end + timedelta(days=60), linked="fam-T1")
    assert third.id == first.id
    assert await token_rows(db_env) == dict.fromkeys(("fam-T0", "fam-T1", "fam-T2"), first.id)
    # A renewal token alone, with no link, is still the same row and no new one.
    (alone,) = await media(sm, a, "fam-T1", end)
    assert alone.id == first.id and alone.valid_until == third.valid_until
    assert await count(db_env, "billing_purchases") == 1
    # The first token is what Bazaar is asked about, whatever the renewal tokens are.
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET valid_until = now() + interval '6 hours', "
        "checked_at = now() - interval '2 hours'",
    )
    (due,) = await call(sm, a, DUE, u=uid(a))
    assert (due.id, due.token) == (first.id, "fam-T0")
    # Another account's session reads none of it.
    error = await refused(sm, b, "SELECT * FROM billing_purchase_tokens")
    assert "permission denied" in str(error)


async def test_a_refunded_family_gives_a_new_token_a_row_of_its_own(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    end = later(days=30)
    (old,) = await media(sm, a, "ref-T0", end)
    await admin_query(
        db_env.admin_url, "UPDATE billing_purchases SET state = 'refunded' WHERE id = :i", i=old.id
    )
    # The refunded row is final: its own tokens keep finding it.
    (stays,) = await media(sm, a, "ref-T0", end + timedelta(days=30))
    assert stays.id == old.id and stays.state == "refunded"
    # A token that is new, linked to the refunded family, starts a new row.
    (fresh,) = await media(sm, a, "ref-T5", end, linked="ref-T0")
    assert fresh.id != old.id and fresh.state == "active"
    assert await count(db_env, "billing_purchases") == 2
    assert await token_rows(db_env) == {"ref-T0": old.id, "ref-T5": fresh.id}
    assert await active(sm, a, a, "media") is True
    # The next token of the new row finds the new row, not the refunded one.
    (next_one,) = await media(sm, a, "ref-T6", end + timedelta(days=30), linked="ref-T5")
    assert next_one.id == fresh.id
    (also,) = await media(sm, a, "ref-T7", end + timedelta(days=60), linked="ref-T0")
    assert also.id == fresh.id
    assert await count(db_env, "billing_purchases") == 2
    ((state,),) = await admin_query(
        db_env.admin_url, "SELECT state FROM billing_purchases WHERE id = :i", i=old.id
    )
    assert state == "refunded"


async def test_a_bind_in_flight_holds_the_account_against_its_deletion(
    users: Users, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    import asyncio

    leaver = await users.new("Leaver")
    delete = (
        "UPDATE users SET deleted_at = now(), phone_e164 = NULL, password_hash = NULL, "
        "display_name = NULL WHERE id = :i"
    )
    task: asyncio.Task | None = None
    try:
        async with user_session(uid(leaver), sessionmaker=app_sessionmaker) as s:
            await s.execute(
                text(BIND),
                {
                    "u": uid(leaver),
                    "sku": "media_30d",
                    "kind": "media",
                    "token": "tok-race",
                    "linked": "tok-race-first",
                    "until": later(days=30),
                    "bought": None,
                },
            )
            # The deletion, on a second connection, waits for the transaction of the bind.
            task = asyncio.create_task(admin_query(db_env.admin_url, delete, i=uid(leaver)))
            await asyncio.sleep(1.0)
            assert not task.done()
        # The bind committed; the deletion goes through and its trigger removes the purchase.
        await asyncio.wait_for(task, timeout=15)
    finally:
        if task is not None:
            await asyncio.wait_for(task, timeout=15)
    where = f"user_id = '{uid(leaver)}'"
    assert await count(db_env, "billing_purchases", where) == 0
    assert await count(db_env, "billing_purchase_tokens", where) == 0
    assert await count(db_env, "users", f"id = '{uid(leaver)}' AND deleted_at IS NOT NULL") == 1


# ---------------------------------------------------------------- deleted accounts
async def test_deleting_an_account_erases_its_billing_rows_and_frees_the_token(
    world: World, users: Users, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm = app_sessionmaker
    leaver = await users.new("Leaver")
    keeper = world.bob
    await bind(sm, leaver, "tok-leaver")
    await media(sm, leaver, "sub-leaver", later(days=20), linked="sub-first")
    await call(sm, leaver, INTENT, u=uid(leaver), sku="chat_unlock", h=DIGEST)
    await grant(db_env, user=leaver)
    await bind(sm, keeper, "tok-keeper")
    await call(sm, keeper, INTENT, u=uid(keeper), sku="chat_unlock", h="ee" * 32)
    await grant(db_env, user=keeper)
    group_grant = await grant(db_env, group=world.group["id"], kind="media")
    where = f"user_id = '{uid(leaver)}'"
    assert [await count(db_env, t, where) for t in TABLES] == [1, 2, 3, 1]
    # Before: the token is taken.
    assert sqlstate(await refused_bind(sm, keeper, "tok-leaver")) == CONFLICT

    r = await leaver.delete_account()
    assert r.status_code in (200, 204), r.text

    assert [await count(db_env, t, where) for t in TABLES] == [0, 0, 0, 0]
    # Other accounts and the group grant are untouched.
    keeper_where = f"user_id = '{uid(keeper)}'"
    assert [await count(db_env, t, keeper_where) for t in TABLES] == [1, 1, 1, 1]
    assert await count(db_env, "entitlement_grants", f"id = '{group_grant}'") == 1
    # The same Bazaar tokens bind to a new account, the linked one too.
    again = await users.new("Again")
    (row,) = await bind(sm, again, "tok-leaver")
    assert row.state == "active"
    await media(sm, again, "sub-new", later(days=20), linked="sub-first")
    # A deleted account is no entitlement holder, whatever rows are put back under it.
    await seed(db_env, leaver, "tok-after", kind="chat")
    assert await active(sm, keeper, leaver) is False
    await grant(db_env, user=leaver, kind="media")
    assert await active(sm, keeper, leaver, "media") is False


async def refused_bind(sm: Sm, user: object, token: str) -> DBAPIError:
    with pytest.raises(DBAPIError) as excinfo:
        await bind(sm, user, token)
    return excinfo.value


async def test_a_deleted_account_cannot_call_the_functions(
    users: Users, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm = app_sessionmaker
    gone = await users.new("Gone")
    await admin_query(
        db_env.admin_url,
        "UPDATE users SET deleted_at = now(), phone_e164 = NULL, password_hash = NULL, "
        "display_name = NULL WHERE id = :i",
        i=uid(gone),
    )
    assert sqlstate(await refused(sm, gone, LIST, u=uid(gone))) == "42501"
    assert sqlstate(await refused_bind(sm, gone, "tok-late")) == "42501"
    assert await count(db_env, "billing_purchases") == 0


# ---------------------------------------------------------------- round 3 fixes
async def test_due_returns_the_first_token_of_a_restored_subscription(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a = app_sessionmaker, world.alice
    end = later(hours=12)
    # A restore on a new account: the row is made from the renewal token R1 and links to the
    # first token P0, the only one Bazaar answers for.
    (restored,) = await media(sm, a, "R1", end, linked="P0")
    (normal,) = await media(sm, a, "N1", end)
    await age_all(db_env)
    by_id = {r.id: r for r in await call(sm, a, DUE, u=uid(a))}
    assert set(by_id) == {restored.id, normal.id}
    assert (by_id[restored.id].token, by_id[restored.id].linked_token) == ("P0", "P0")
    assert (by_id[normal.id].token, by_id[normal.id].linked_token) == ("N1", None)


async def test_a_linked_token_of_a_row_without_token_rows_is_a_conflict(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    sm, a, b = app_sessionmaker, world.alice, world.bob
    # A row made straight as the owner (the server CLI): no row in billing_purchase_tokens.
    await seed(db_env, a, "cli-T1", kind="media", until=later(days=30), linked="cli-T0")
    assert await count(db_env, "billing_purchase_tokens") == 0
    for token, linked in (("b-fresh", "cli-T0"), ("cli-T0", None), ("cli-T0", "b-fresh")):
        error = await refused(
            sm,
            b,
            BIND,
            u=uid(b),
            sku="media_30d",
            kind="media",
            token=token,
            linked=linked,
            until=later(days=30),
            bought=None,
        )
        assert sqlstate(error) == CONFLICT, (token, linked)
        assert "cli-T" not in str(error.orig)
    assert await call(sm, b, LIST, u=uid(b)) == []
    assert await count(db_env, "billing_purchases") == 1


async def test_list_and_due_work_read_only_and_take_no_lock_on_the_account(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    import asyncio

    sm, a = app_sessionmaker, world.alice
    (mine,) = await media(sm, a, "ro-T0", later(hours=12))
    await age_all(db_env)
    async with user_session(uid(a), sessionmaker=sm) as s:
        await s.execute(text("SET TRANSACTION READ ONLY"))
        listed = (await s.execute(text(LIST), {"u": uid(a)})).fetchall()
        due = (await s.execute(text(DUE), {"u": uid(a)})).fetchall()
        assert [r.id for r in listed] == [mine.id]
        assert [r.id for r in due] == [mine.id]
        # The account row is not locked: a profile edit goes through while this one is open.
        await asyncio.wait_for(
            admin_query(
                db_env.admin_url,
                "UPDATE users SET display_name = display_name WHERE id = :i",
                i=uid(a),
            ),
            timeout=10,
        )


# ---------------------------------------------------------------- the owner's refund sweep
SWEEP_DUE = "SELECT * FROM billing_sweep_due(:limit)"
SWEEP_REFRESH = "SELECT * FROM billing_sweep_refresh(:u, :id, :until, :state, :checked)"


async def as_owner(db_env: DbEnv, sql: str, **params: object) -> list[tuple]:
    """Run ``sql`` as ``opendong_owner`` (the role of the sweep command), with no session user."""
    return await admin_query(db_env.owner_url, sql, **params)


async def test_the_sweep_functions_are_for_the_owner_alone(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    """Postgres grants EXECUTE on a new function to PUBLIC: every one is revoked from it and from
    the application role. The sweep functions return the tokens of every account."""
    sm, a = app_sessionmaker, world.alice
    row = await seed(db_env, a, "sw-1", kind="media", until=later(hours=5), checked=later(days=-2))
    calls = {
        "billing_sweep_due": ("SELECT * FROM billing_sweep_due(10)", {}),
        "billing_sweep_refresh": (
            "SELECT * FROM billing_sweep_refresh(:u, :id, NULL, NULL, NULL)",
            {"u": uid(a), "id": row},
        ),
        "billing_refresh_apply": (
            "SELECT * FROM billing_refresh_apply(:u, :id, NULL, NULL, NULL)",
            {"u": uid(a), "id": row},
        ),
        "billing_purchase_is_due": (
            "SELECT billing_purchase_is_due('media', 'active', now(), now(), now())",
            {},
        ),
    }
    for name, (sql, params) in calls.items():
        error = await refused(sm, a, sql, **params)
        assert sqlstate(error) == "42501", name
        assert "permission denied for function" in str(error), name
        # No session user either: the role is the barrier, not the setting.
        async with sm() as s, s.begin():
            with pytest.raises(DBAPIError) as excinfo:
                await s.execute(text(sql), params)
            assert "permission denied for function" in str(excinfo.value), name
        ((app_may, owner_may, public_may),) = await admin_query(
            db_env.admin_url,
            "SELECT has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
            "has_function_privilege('opendong_owner', p.oid, 'EXECUTE'), "
            "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) x "
            "WHERE x.grantee = 0) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = :name",
            name=name,
        )
        assert (app_may, owner_may, public_may) == (False, True, False), name
    # The row was not touched by any refused call.
    ((state, checked),) = await admin_query(
        db_env.admin_url, "SELECT state, checked_at FROM billing_purchases WHERE id = :i", i=row
    )
    assert state == "active"
    assert checked < later(days=-1)


async def test_the_owner_can_call_the_sweep_functions(world: World, db_env: DbEnv) -> None:
    row = await seed(
        db_env, world.alice, "sw-2", kind="media", until=later(hours=5), checked=later(days=-2)
    )
    (due,) = await as_owner(db_env, SWEEP_DUE, limit=10)
    assert due[0] == row
    (touched,) = await as_owner(
        db_env, SWEEP_REFRESH, u=uid(world.alice), id=row, until=None, state=None, checked=None
    )
    assert touched[0] == row


async def test_sweep_due_follows_the_same_rule_as_the_app_due_over_all_accounts(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    """One table of cases for both: the app's refresh and the owner's sweep always agree."""
    sm, a, b = app_sessionmaker, world.alice, world.bob
    table = due_table()
    rows, owner_of = {}, {}
    for number, (name, (_, args)) in enumerate(table.items()):
        user = a if number % 2 == 0 else b  # the sweep reads every account
        rows[name] = await seed(db_env, user, name, **({"kind": "media"} | args))
        owner_of[rows[name]] = user
    wanted = {rows[name] for name, (is_due, _) in table.items() if is_due}
    swept = await as_owner(db_env, SWEEP_DUE, limit=1000)
    assert {r[0] for r in swept} == wanted, sorted(
        name for name, row in rows.items() if (row in {r[0] for r in swept}) != (row in wanted)
    )
    app_side = set()
    for user in (a, b):
        app_side |= {r.id for r in await call(sm, user, DUE, u=uid(user))}
    assert app_side == wanted
    by_id = {r[0]: r for r in swept}
    for row, user in owner_of.items():
        if row in by_id:
            assert by_id[row][1] == uid(user)  # the account the row belongs to
    # The first token of a subscription (the linked token of a row made from a renewal).
    assert by_id[rows["sub-over"]][4] == "sub-first"
    assert by_id[rows["chat-old"]][4] == "chat-old"
    # The purchase age is the one the one-time rule uses.
    assert by_id[rows["chat-d31-31d"]][5] > timedelta(days=30)
    assert by_id[rows["chat-d29-25h"]][5] < timedelta(days=30)


async def test_sweep_due_is_bounded_ordered_and_checks_its_input(
    world: World, db_env: DbEnv
) -> None:
    a, b = world.alice, world.bob
    r1 = await seed(db_env, a, "o1", kind="media", until=later(hours=5), checked=later(hours=-5))
    r2 = await seed(db_env, b, "o2", kind="media", until=later(hours=5), checked=later(hours=-3))
    r3 = await seed(db_env, a, "o3", checked=later(days=-9))  # one-time, oldest check
    assert [r[0] for r in await as_owner(db_env, SWEEP_DUE, limit=100)] == [r3, r1, r2]
    assert [r[0] for r in await as_owner(db_env, SWEEP_DUE, limit=2)] == [r3, r1]
    assert [r[0] for r in await as_owner(db_env, SWEEP_DUE, limit=1)] == [r3]
    for bad in (0, -1, None):
        with pytest.raises(DBAPIError) as excinfo:
            await as_owner(db_env, SWEEP_DUE, limit=bad)
        assert sqlstate(excinfo.value) == "22023"


async def test_one_rules_function_serves_the_app_and_the_sweep(
    world: World, app_sessionmaker: Sm, db_env: DbEnv
) -> None:
    """``billing_purchase_refresh`` (app) and ``billing_sweep_refresh`` (owner) both end in
    ``billing_refresh_apply``: the same inputs give the same rows. Each case is (kind, state
    before, end before, end answered, state answered, state after, end after)."""
    sm, a = app_sessionmaker, world.alice
    soon, far, past = later(hours=6), later(days=30), later(days=-1)
    cases = {
        # a subscription ends exactly when Bazaar says: later, and also sooner
        "extends": ("media", "active", soon, far, "active", "active", far),
        "shortens": ("media", "active", far, soon, "active", "active", soon),
        # ``active`` only while the end is in the future: the state stays as it was
        "ended-active": ("media", "active", soon, past, "active", "active", past),
        "ended-expired": ("media", "expired", soon, past, "active", "expired", past),
        # an expired row whose renewed end is in the future is active again
        "renewed": ("media", "expired", past, far, "active", "active", far),
        # nothing sent: the end and the state stay, the check time moves
        "touch-media": ("media", "active", soon, None, None, "active", soon),
        # a refund is final, in both directions
        "refunded": ("chat", "active", None, None, "refunded", "refunded", None),
        "refund-stays": ("chat", "refunded", None, None, "active", "refunded", None),
        "chat-active": ("chat", "active", None, None, "active", "active", None),
        "chat-no-end": ("chat", "active", None, far, None, "active", None),
    }

    def close(x: datetime | None, y: datetime | None) -> bool:
        return x is y or (x is not None and y is not None and abs(x - y) < timedelta(seconds=1))

    for name, (kind, before, end, new_end, new_state, state, expect_end) in cases.items():
        got = {}
        for how in ("app", "sweep"):
            row = await seed(
                db_env, a, f"{name}-{how}", kind=kind, state=before, until=end,
                checked=later(days=-2),
            )  # fmt: skip
            args = {"u": uid(a), "id": row, "until": new_end, "state": new_state, "checked": None}
            if how == "app":
                (result,) = await call(sm, a, REFRESH, **args)
            else:
                (result,) = await as_owner(db_env, SWEEP_REFRESH, **args)
            # (id, sku, kind, valid_until, state, purchased_at, checked_at) in both
            got[how] = tuple(result)[3:5] + (tuple(result)[6],)
        for how, (end_after, state_after, checked_after) in got.items():
            assert state_after == state, (name, how)
            assert close(end_after, expect_end), (name, how)
            # The time of the check is now, never in the future.
            assert abs(checked_after - now()) < timedelta(seconds=10), (name, how)


async def test_the_sweep_refresh_checks_its_input_and_the_owner_of_the_row(
    world: World, db_env: DbEnv
) -> None:
    a, b = world.alice, world.bob
    row = await seed(db_env, a, "chk", kind="media", until=later(hours=5), checked=later(days=-2))
    with pytest.raises(DBAPIError) as excinfo:
        await as_owner(
            db_env, SWEEP_REFRESH, u=uid(a), id=row, until=None, state="gone", checked=None
        )
    assert sqlstate(excinfo.value) == "22023"
    assert "chk" not in str(excinfo.value)
    # The account must be the row's account; an unknown row finds nothing.
    for user, row_id in ((b, row), (a, uuid.uuid4())):
        found = await as_owner(
            db_env, SWEEP_REFRESH, u=uid(user), id=row_id, until=later(days=9), state="active",
            checked=None,
        )  # fmt: skip
        assert found == []
    ((end, checked),) = await admin_query(
        db_env.admin_url,
        "SELECT valid_until, checked_at FROM billing_purchases WHERE id = :i",
        i=row,
    )
    assert end < later(hours=6)  # nothing moved
    assert checked < later(days=-1)
