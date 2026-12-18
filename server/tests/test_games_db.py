"""The database side of the game rooms (migration 0028): row level security for two tenants as the
application role, ``games_allowed()`` for every way to hold the right, the insert policy, and the
shape of the table and of the function."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import make_engine, tenant_session
from tests.conftest import AuthApi, DbEnv, admin_query, set_enforcement, wipe
from tests.games_helpers import World, make_world, open_room
from tests.groups_helpers import User
from tests.test_media_gating import buy_media, give

Sm = async_sessionmaker[AsyncSession]
INSERT = (
    "INSERT INTO game_rooms (group_id, game, level, host_person_id) "
    "VALUES (:g, 'fake', 'family', :h)"
)
SEE = "SELECT count(*) FROM game_rooms"
SETTINGS = text("SELECT set_config('app.user_id', :u, true), set_config('app.group_id', :g, true)")


@pytest.fixture(autouse=True)
async def clean_games(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
    await wipe(
        db_env.admin_url,
        "TRUNCATE game_rooms, billing_purchase_tokens, billing_purchases, entitlement_grants "
        "CASCADE",
    )


@pytest.fixture
async def w(api: AuthApi) -> World:
    return await make_world(api)


def uid(value: User | str | dict) -> uuid.UUID:
    if isinstance(value, dict):
        value = value["id"]
    return uuid.UUID(value if isinstance(value, str) else value.id)


def session(sm: Sm, user: User, group: dict):  # noqa: ANN201 - context manager
    return tenant_session(uid(user), uid(group), sessionmaker=sm)


async def refused(sm: Sm, user: User, group: dict, sql: str, **params: object) -> str | None:
    """The SQLSTATE of a statement that the database refuses, None when it runs."""
    try:
        async with session(sm, user, group) as s:
            await s.execute(text(sql), params)
    except DBAPIError as exc:
        return getattr(exc.orig, "sqlstate", None)
    return None


# ---------------------------------------------------------------- two tenants
async def test_a_tenant_sees_and_writes_no_row_of_another(w: World, app_sessionmaker: Sm) -> None:
    room = await open_room(w, w.alice)
    before = await w.api.sql("SELECT rev, status, state::text FROM game_rooms")
    # Dave is a member of group B: his session sees nothing of group A, and cannot write.
    async with session(app_sessionmaker, w.dave, w.other) as s:
        assert (await s.execute(text(SEE))).scalar_one() == 0
        assert (await s.execute(text("UPDATE game_rooms SET rev = rev + 1"))).rowcount == 0
        assert (await s.execute(text("DELETE FROM game_rooms"))).rowcount == 0
    # He cannot put a row into group A under his own session of group B, nor use the group of A.
    for group in (w.other, w.group):
        state = await refused(app_sessionmaker, w.dave, group, INSERT, g=uid(w.group), h=uid(w.a))
        assert state == "42501", group["id"]
    async with session(app_sessionmaker, w.dave, w.group) as s:  # the group of A, not a member
        assert (await s.execute(text(SEE))).scalar_one() == 0
        assert (await s.execute(text("DELETE FROM game_rooms"))).rowcount == 0
    assert await w.api.sql("SELECT rev, status, state::text FROM game_rooms") == before
    # A member of group A sees and may change the row.
    async with session(app_sessionmaker, w.bob, w.group) as s:
        assert (await s.execute(text("SELECT id FROM game_rooms"))).scalars().all() == [
            uid(room["id"])
        ]
        assert (await s.execute(text("UPDATE game_rooms SET rev = rev + 1"))).rowcount == 1


async def test_an_empty_or_missing_setting_sees_nothing(w: World, app_sessionmaker: Sm) -> None:
    await open_room(w, w.alice)
    user, group = str(uid(w.alice)), str(uid(w.group))
    cases = [
        ("", ""),  # nothing set, as an empty string
        (user, ""),  # no group
        ("", group),  # no user
        (str(uuid.uuid4()), group),  # a user that is nobody
    ]
    for u, g in cases:
        async with app_sessionmaker() as s, s.begin():
            await s.execute(SETTINGS, {"u": u, "g": g})
            assert (await s.execute(text(SEE))).scalar_one() == 0, (u, g)
            assert (await s.execute(text("DELETE FROM game_rooms"))).rowcount == 0, (u, g)
    # Nothing set at all.
    async with app_sessionmaker() as s, s.begin():
        assert (await s.execute(text(SEE))).scalar_one() == 0
    for u, g in cases:
        try:
            async with app_sessionmaker() as s, s.begin():
                await s.execute(SETTINGS, {"u": u, "g": g})
                await s.execute(text(INSERT), {"g": uid(w.group), "h": uid(w.a)})
        except DBAPIError as exc:
            assert exc.orig.sqlstate == "42501", (u, g)
        else:
            raise AssertionError(f"inserted with {(u, g)}")
    assert (await w.api.sql(SEE))[0][0] == 1


async def test_a_member_who_left_the_group_sees_nothing_at_once(
    w: World, app_sessionmaker: Sm
) -> None:
    await open_room(w, w.alice)
    async with session(app_sessionmaker, w.bob, w.group) as s:
        assert (await s.execute(text(SEE))).scalar_one() == 1
    assert (await w.alice.remove(w.group, w.b)).status_code == 204
    async with session(app_sessionmaker, w.bob, w.group) as s:
        assert (await s.execute(text(SEE))).scalar_one() == 0
        assert (await s.execute(text("UPDATE game_rooms SET rev = rev + 1"))).rowcount == 0


# ---------------------------------------------------------------- games_allowed()
async def allowed(sm: Sm, user: User, group: dict) -> bool:
    async with session(sm, user, group) as s:
        return bool((await s.execute(text("SELECT games_allowed()"))).scalar_one())


async def forget(db_env: DbEnv) -> None:
    await wipe(
        db_env.admin_url,
        "TRUNCATE billing_purchase_tokens, billing_purchases, entitlement_grants CASCADE",
    )


async def test_games_allowed_for_every_way_to_hold_the_right(
    w: World, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    day = timedelta(days=1)
    now = datetime.now(UTC)

    async def state() -> list[bool]:
        """alice and bob in group A, dave in group B."""
        return [
            await allowed(sm, w.alice, w.group),
            await allowed(sm, w.bob, w.group),
            await allowed(sm, w.dave, w.other),
        ]

    # Enforcement off: everybody may.
    assert await state() == [True, True, True]
    await set_enforcement(db_env.admin_url, True)
    # On, and nobody holds the right.
    assert await state() == [False, False, False]
    # An own purchase counts for the buyer only.
    await buy_media(db_env, w.alice, kind="chat")
    assert await state() == [True, False, False]
    await forget(db_env)
    # A purchase of the media module is not the chat right.
    await buy_media(db_env, w.alice, kind="media")
    assert await state() == [False, False, False]
    await forget(db_env)
    # A grant of the group counts for its members, and only there.
    await give(db_env, group=w.group["id"], kind="chat")
    assert await state() == [True, True, False]
    assert await allowed(sm, w.alice, w.group)
    await forget(db_env)
    # A grant of one account.
    await give(db_env, user=w.bob, kind="chat")
    assert await state() == [False, True, False]
    await forget(db_env)
    # A running gift (a limited grant of the group), an expired one, a revoked one.
    await give(db_env, group=w.group["id"], kind="chat", until=now + 10 * day)
    assert await state() == [True, True, False]
    await forget(db_env)
    await give(db_env, group=w.group["id"], kind="chat", until=now - day)
    assert await state() == [False, False, False]
    await forget(db_env)
    await give(db_env, group=w.group["id"], kind="chat", until=now + 10 * day)
    await admin_query(db_env.admin_url, "UPDATE entitlement_grants SET revoked_at = now()")
    assert await state() == [False, False, False]
    await forget(db_env)
    # A grant of the media module does not open games.
    await give(db_env, group=w.group["id"], kind="media")
    assert await state() == [False, False, False]
    # Back to off: the switch decides first.
    await set_enforcement(db_env.admin_url, False)
    assert await state() == [True, True, True]


async def test_games_allowed_needs_a_session_of_a_user(w: World, app_sessionmaker: Sm) -> None:
    await set_enforcement(w.api.db_env.admin_url, True)
    async with app_sessionmaker() as s, s.begin():
        assert (await s.execute(text("SELECT games_allowed()"))).scalar_one() is False


async def test_the_insert_policy_needs_games_allowed(
    w: World, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    params = {"g": uid(w.group), "h": uid(w.a)}
    await set_enforcement(db_env.admin_url, True)
    # The right is missing: the database refuses the row, whatever the service does.
    assert await refused(sm, w.alice, w.group, INSERT, **params) == "42501"
    assert (await w.api.sql(SEE))[0][0] == 0
    await give(db_env, group=w.group["id"], kind="chat")
    assert await refused(sm, w.alice, w.group, INSERT, **params) is None
    # Changing and deleting a room is not gated.
    await forget(db_env)
    async with session(sm, w.alice, w.group) as s:
        assert (await s.execute(text("UPDATE game_rooms SET rev = rev + 1"))).rowcount == 1
        assert (await s.execute(text("DELETE FROM game_rooms"))).rowcount == 1


# ---------------------------------------------------------------- the shape of the table
async def test_the_table_and_the_function(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner), "
        "has_table_privilege('opendong_app', oid, 'SELECT'), "
        "has_table_privilege('opendong_app', oid, 'INSERT'), "
        "has_table_privilege('opendong_app', oid, 'UPDATE'), "
        "has_table_privilege('opendong_app', oid, 'DELETE'), "
        "has_table_privilege('opendong_app', oid, 'TRUNCATE') "
        "FROM pg_class WHERE relname = 'game_rooms' AND relkind = 'r'",
    )
    # UPDATE is granted per column (the next test), not on the table.
    assert rows == [(True, True, "opendong_owner", True, True, False, True, False)]
    updatable = await admin_query(
        db_env.admin_url,
        "SELECT attname::text FROM pg_attribute WHERE attrelid = 'game_rooms'::regclass "
        "AND attnum > 0 AND NOT attisdropped "
        "AND has_column_privilege('opendong_app', attrelid, attnum, 'UPDATE') ORDER BY 1",
    )
    assert [r[0] for r in updatable] == [
        "host_person_id",
        "options",
        "players",
        "recent_actions",
        "rev",
        "state",
        "status",
        "updated_at",
    ]
    policies = await admin_query(
        db_env.admin_url,
        "SELECT policyname, cmd, roles::text FROM pg_policies WHERE tablename = 'game_rooms' "
        "ORDER BY 1",
    )
    assert policies == [
        ("game_rooms_delete", "DELETE", "{opendong_app}"),
        ("game_rooms_insert", "INSERT", "{opendong_app}"),
        ("game_rooms_owner", "ALL", "{opendong_owner}"),
        ("game_rooms_select", "SELECT", "{opendong_app}"),
        ("game_rooms_update", "UPDATE", "{opendong_app}"),
    ]
    insert = await admin_query(
        db_env.admin_url,
        "SELECT with_check FROM pg_policies WHERE policyname = 'game_rooms_insert'",
    )
    assert "games_allowed()" in insert[0][0] and "app_current_group_id()" in insert[0][0]
    # The group of a room is the group of the session; the empty setting is NULL there.
    assert await admin_query(
        db_env.admin_url,
        "SELECT p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "ARRAY(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE "
        "pg_get_userbyid(a.grantee)::text END FROM aclexplode(p.proacl) a ORDER BY 1), "
        "pg_get_function_arguments(p.oid) FROM pg_proc p WHERE p.proname = 'games_allowed'",
    ) == [
        (
            True,
            ["search_path=pg_catalog, public, pg_temp"],
            "opendong_owner",
            ["opendong_app", "opendong_owner"],
            "",
        )
    ]
    # The rooms go with their group; a person is only a host inside the group.
    cascade = await admin_query(
        db_env.admin_url,
        "SELECT confdeltype::text FROM pg_constraint WHERE conrelid = 'game_rooms'::regclass "
        "AND confrelid = 'groups'::regclass",
    )
    assert cascade == [("c",)]


async def test_the_checks_of_the_table(w: World, db_env: DbEnv) -> None:
    sql = (
        "INSERT INTO game_rooms (group_id, game, level, status, host_person_id, players, "
        "state, recent_actions, rev) VALUES (:g, 'fake', :level, :status, :h, "
        "CAST(:players AS jsonb), CAST(:state AS jsonb), CAST(:recent AS jsonb), :rev)"
    )
    good = {
        "g": uid(w.group),
        "h": uid(w.a),
        "level": "friends",
        "status": "playing",
        "players": "[]",
        "state": "{}",
        "recent": "[]",
        "rev": 1,
    }
    await admin_query(db_env.admin_url, sql, **good)
    big = '{"x": "' + "a" * 200_000 + '"}'
    await admin_query(db_env.admin_url, sql, **(good | {"state": big}))  # under 256 KiB
    for level in ("family", "ruthless", "adult"):  # every level of the contract is stored
        await admin_query(db_env.admin_url, sql, **(good | {"level": level}))
    bad = [
        {"level": "other"},
        {"status": "paused"},
        {"players": "{}"},
        {"state": "[]"},
        {"state": '{"x": "' + "a" * 300_000 + '"}'},
        {"recent": "[" + ",".join(['"a"'] * 51) + "]"},
        {"rev": 0},
        {"h": uid(w.d)},  # a person of another group cannot host
    ]
    for change in bad:
        with pytest.raises(DBAPIError):
            await admin_query(db_env.admin_url, sql, **(good | change))
    assert (await admin_query(db_env.admin_url, SEE))[0][0] == 5


@pytest.mark.parametrize(
    "change", ["id = gen_random_uuid()", "game = 'x'", "level = 'friends'", "created_at = now()"]
)
async def test_the_application_cannot_change_a_fixed_column(
    w: World, app_sessionmaker: Sm, change: str
) -> None:
    await open_room(w, w.alice)
    sql = f"UPDATE game_rooms SET {change}"  # noqa: S608 - constants of this test
    assert await refused(app_sessionmaker, w.alice, w.group, sql) == "42501"


async def test_the_application_locks_a_room_with_column_grants(
    w: World, app_sessionmaker: Sm
) -> None:
    room = await open_room(w, w.alice)
    async with session(app_sessionmaker, w.alice, w.group) as s:
        locked = await s.execute(text("SELECT id FROM game_rooms FOR UPDATE"))
        assert locked.scalars().all() == [uid(room["id"])]


# ---------------------------------------------------------------- games_purge_expired()
_AGED = (
    "INSERT INTO game_rooms (group_id, game, level, host_person_id, updated_at) "
    "SELECT CAST(:g AS uuid), 'fake', 'family', CAST(:h AS uuid), "
    "now() - make_interval(hours => CAST(:hours AS integer)) "
    "FROM generate_series(1, CAST(:n AS integer))"
)
PURGE = text("SELECT games_purge_expired()")


async def purge(sm: Sm) -> int:
    """As the application role, with no user and no group: what the sweeper has."""
    async with sm() as s, s.begin():
        return (await s.execute(PURGE)).scalar_one()


async def test_the_purge_deletes_the_expired_rooms_of_all_groups(
    w: World, app_sessionmaker: Sm
) -> None:
    await w.api.sql(_AGED, g=uid(w.group), h=uid(w.a), hours=25, n=2)
    await w.api.sql(_AGED, g=uid(w.other), h=uid(w.d), hours=30, n=3)
    await w.api.sql(_AGED, g=uid(w.group), h=uid(w.a), hours=23, n=1)
    assert await purge(app_sessionmaker) == 5
    assert (await w.api.sql(SEE))[0][0] == 1
    assert await purge(app_sessionmaker) == 0


async def test_the_purge_takes_500_rows_at_most(w: World, app_sessionmaker: Sm) -> None:
    await w.api.sql(_AGED, g=uid(w.group), h=uid(w.a), hours=25, n=503)
    assert await purge(app_sessionmaker) == 500
    assert await purge(app_sessionmaker) == 3


async def test_the_purge_skips_a_row_that_is_locked(
    w: World, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    await w.api.sql(_AGED, g=uid(w.group), h=uid(w.a), hours=25, n=1)
    await w.api.sql(_AGED, g=uid(w.other), h=uid(w.d), hours=25, n=1)
    engine = make_engine(db_env.admin_url, pooled=False)
    try:
        async with engine.begin() as conn:
            hold = text("SELECT id FROM game_rooms WHERE group_id = :g FOR UPDATE")
            await conn.execute(hold, {"g": uid(w.group)})
            async with asyncio.timeout(5):  # it does not wait for the lock
                assert await purge(app_sessionmaker) == 1
    finally:
        await engine.dispose()
    assert await purge(app_sessionmaker) == 1


async def test_the_purge_function(db_env: DbEnv) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "ARRAY(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE "
        "pg_get_userbyid(a.grantee)::text END FROM aclexplode(p.proacl) a ORDER BY 1), "
        "pg_get_function_arguments(p.oid), pg_get_function_result(p.oid) "
        "FROM pg_proc p WHERE p.proname = 'games_purge_expired'",
    ) == [
        (
            True,
            ["search_path=pg_catalog, public, pg_temp"],
            "opendong_owner",
            ["opendong_app", "opendong_owner"],
            "",
            "integer",
        )
    ]


async def test_the_application_cannot_change_the_group_of_a_room(
    w: World, app_sessionmaker: Sm
) -> None:
    await open_room(w, w.alice)
    other = uid(w.other)
    state = await refused(
        app_sessionmaker, w.alice, w.group, "UPDATE game_rooms SET group_id = :g", g=other
    )
    assert state == "42501"
