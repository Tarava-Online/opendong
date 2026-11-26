"""RLS, triggers and SECURITY DEFINER functions of 0005_events, as the non-owner app role."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import tenant_session, user_session
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import Users

Sm = async_sessionmaker[AsyncSession]
TABLES = ("events", "event_attendees", "event_guests")
FUNCTIONS = ["app_can_see_event", "events_release_left_people"]
NOTHING = dict.fromkeys(TABLES, 0)
UPDATES = (
    "UPDATE events SET name = 'x'",
    "UPDATE event_attendees SET weight_override_permille = 1",
    "UPDATE event_guests SET weight_permille = 1",
    "DELETE FROM event_guests",
    "DELETE FROM event_attendees",
    "DELETE FROM events",
)


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def _user_id(world: World, name: str) -> uuid.UUID:
    return uuid.UUID(getattr(world, name).id)


async def _tenant(world: World, sm: Sm, name: str, group: dict | None = None):
    group_id = uuid.UUID((group or world.group)["id"])
    return tenant_session(await _user_id(world, name), group_id, sessionmaker=sm)


async def _counts(s: AsyncSession) -> dict[str, int]:
    return {
        t: (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one()  # noqa: S608
        for t in TABLES
    }


async def _snapshot(db_env: DbEnv) -> list:
    return [
        await admin_query(db_env.admin_url, f"SELECT t::text FROM {t} t ORDER BY id")  # noqa: S608
        for t in TABLES
    ]


def _inserts(world: World, event: dict) -> list[tuple[str, dict]]:
    params = {"e": event["id"], "g": world.group["id"], "p": world.pid["alice"]}
    return [
        (
            "INSERT INTO events (group_id, name, start_date, organizer_person_id) "
            "VALUES (:g, 'x', DATE '2026-01-01', :p)",
            {"g": params["g"], "p": params["p"]},
        ),
        (
            "INSERT INTO event_attendees (event_id, group_id, person_id) VALUES (:e, :g, :p)",
            params | {"p": world.pid["bob"]},
        ),
        (
            "INSERT INTO event_guests (event_id, group_id, display_name, weight_permille, mode) "
            "VALUES (:e, :g, 'x', 1, 'self')",
            {"e": params["e"], "g": params["g"]},
        ),
    ]


async def _scheduled(world: World) -> dict:
    event = await world.event(world.alice, ("alice", "carol"))
    await world.guest(world.alice, event)
    return event


async def test_who_sees_the_rows(world: World, app_sessionmaker: Sm) -> None:
    event = await _scheduled(world)
    for name in ("alice", "carol"):
        async with await _tenant(world, app_sessionmaker, name) as s:
            assert await _counts(s) == {"events": 1, "event_attendees": 2, "event_guests": 1}
    for name, group in (
        ("bob", world.group),
        ("dan", world.group),
        ("eve", world.group),
        ("eve", world.other),
        ("alice", world.other),
    ):
        async with await _tenant(world, app_sessionmaker, name, group) as s:
            assert await _counts(s) == NOTHING, name
            seen = await s.execute(text("SELECT app_can_see_event(:e)"), {"e": event["id"]})
            assert seen.scalar_one() is False


async def test_empty_and_missing_group_setting_match_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    event = await _scheduled(world)
    before = await _snapshot(db_env)
    alice = await _user_id(world, "alice")
    for settings in ({}, {"app.group_id": ""}):
        async with user_session(alice, sessionmaker=app_sessionmaker) as s:
            for key, value in settings.items():
                await s.execute(text("SELECT set_config(:k, :v, true)"), {"k": key, "v": value})
            assert await _counts(s) == NOTHING
            for statement in UPDATES:
                assert (await s.execute(text(statement))).rowcount == 0, statement
        for statement, params in _inserts(world, event):
            with pytest.raises(DBAPIError, match="row-level security|read-only|organizer"):
                async with user_session(alice, sessionmaker=app_sessionmaker) as s:
                    await s.execute(text(statement), params)
    assert await _snapshot(db_env) == before


async def test_another_group_changes_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    event = await _scheduled(world)
    before = await _snapshot(db_env)
    for group in (world.group, world.other):
        async with await _tenant(world, app_sessionmaker, "eve", group) as s:
            for statement in UPDATES:
                assert (await s.execute(text(statement))).rowcount == 0, statement
        for statement, params in _inserts(world, event):
            with pytest.raises(DBAPIError, match="row-level security|read-only|organizer"):
                async with await _tenant(world, app_sessionmaker, "eve", group) as s:
                    await s.execute(text(statement), params)
    assert await _snapshot(db_env) == before


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE events SET name = 'x'",
        "UPDATE events SET status = 'scheduled'",
        "UPDATE events SET status = 'settled', name = 'x'",
        "UPDATE event_attendees SET weight_permille_snapshot = 1",
        "DELETE FROM event_attendees",
        "UPDATE event_guests SET weight_permille = 1",
        "DELETE FROM event_guests",
        "INSERT INTO event_guests (event_id, group_id, display_name, weight_permille, mode) "
        "SELECT id, group_id, 'x', 1, 'self' FROM events",
    ],
)
async def test_the_database_refuses_to_rewrite_a_finalized_event(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str
) -> None:
    event = await world.event(world.alice, ("alice",), status="draft")
    await world.guest(world.alice, event)
    for step in ("publish", "finalize"):
        assert (await world.alice.post(world.url(event, f"/{step}"))).status_code == 200
    before = await _snapshot(db_env)
    with pytest.raises(DBAPIError, match="read-only"):
        async with await _tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(statement))
    assert await _snapshot(db_env) == before


@pytest.mark.parametrize(
    ("status", "target"),
    [("draft", "finalized"), ("draft", "settled"), ("scheduled", "draft")],
)
async def test_the_database_enforces_the_transitions(
    world: World, app_sessionmaker: Sm, status: str, target: str
) -> None:
    await world.event(world.alice, status=status)
    with pytest.raises(DBAPIError, match="invalid event transition"):
        async with await _tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text("UPDATE events SET status = :s"), {"s": target})


@pytest.mark.parametrize("snapshots", ["none", "one of two"])
async def test_the_database_refuses_to_finalize_without_snapshots(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, snapshots: str
) -> None:
    await world.event(world.alice, ("alice", "carol"))
    before = await _snapshot(db_env)
    with pytest.raises(DBAPIError, match="needs its snapshot"):
        async with await _tenant(world, app_sessionmaker, "alice") as s:
            if snapshots == "one of two":
                updated = await s.execute(
                    text(
                        "UPDATE event_attendees SET weight_permille_snapshot = 1000, "
                        "bearer_person_id_snapshot = person_id WHERE person_id = :p"
                    ),
                    {"p": world.pid["alice"]},
                )
                assert updated.rowcount == 1
            await s.execute(text("UPDATE events SET status = 'finalized'"))
    assert await _snapshot(db_env) == before


@pytest.mark.parametrize(
    ("status", "statement"),
    [
        ("draft", "UPDATE events SET published_at = now()"),
        ("draft", "UPDATE events SET status = 'cancelled', published_at = now()"),
        ("scheduled", "UPDATE events SET published_at = NULL"),
        ("scheduled", "UPDATE events SET status = 'cancelled', published_at = NULL"),
    ],
)
async def test_only_publishing_sets_published_at(
    world: World, app_sessionmaker: Sm, status: str, statement: str
) -> None:
    await world.event(world.alice, status=status)
    with pytest.raises(DBAPIError, match="only publishing"):
        async with await _tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(statement))


async def test_publishing_by_hand_needs_the_timestamp(world: World, app_sessionmaker: Sm) -> None:
    await world.event(world.alice, status="draft")
    with pytest.raises(DBAPIError, match="events_published"):
        async with await _tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text("UPDATE events SET status = 'scheduled'"))


async def test_a_cancelled_draft_stays_with_its_organizer(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("alice", "carol", "child"), status="draft")
    r = await world.alice.post(world.url(event, "/cancel"))
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["published_at"]) == ("cancelled", None)
    assert (await world.alice.get(world.url(event))).status_code == 200
    # An attendee, the bearer of an attending dependent and an admin.
    for name in ("carol", "bob", "dan"):
        user = getattr(world, name)
        assert (await user.get(world.url(event))).status_code == 404, name
        assert (await user.get(world.base)).json() == [], name
        async with await _tenant(world, app_sessionmaker, name) as s:
            assert await _counts(s) == NOTHING, name


async def test_a_cancelled_published_event_stays_visible(world: World) -> None:
    event = await world.event(world.alice, ("alice", "carol", "child"), status="cancelled")
    for name in ("carol", "bob"):
        r = await getattr(world, name).get(world.url(event))
        assert r.status_code == 200, name


async def test_only_drafts_are_deleted(world: World, app_sessionmaker: Sm) -> None:
    await world.event(world.alice)
    async with await _tenant(world, app_sessionmaker, "alice") as s:
        assert (await s.execute(text("DELETE FROM events"))).rowcount == 0


async def test_the_organizer_must_be_an_active_member(world: World, app_sessionmaker: Sm) -> None:
    await world.event(world.alice)
    with pytest.raises(DBAPIError, match="organizer"):
        async with await _tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(
                text("UPDATE events SET organizer_person_id = :p"), {"p": world.pid["child"]}
            )


async def test_release_touches_only_people_who_left(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _scheduled(world)
    before = await _snapshot(db_env)
    for name in ("alice", "bob", "eve"):
        async with await _tenant(world, app_sessionmaker, name) as s:
            await s.execute(text("SELECT events_release_left_people()"))
    assert await _snapshot(db_env) == before
    # An outsider cannot trigger it for a group, even when someone there has left.
    await admin_query(
        db_env.admin_url,
        "UPDATE group_people SET left_at = now() WHERE id = :p",
        p=world.pid["carol"],
    )
    async with await _tenant(world, app_sessionmaker, "eve") as s:
        await s.execute(text("SELECT events_release_left_people()"))
    assert await _snapshot(db_env) == before


async def test_tables_force_rls(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT relname, relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner), "
        "has_table_privilege('opendong_app', oid, 'TRUNCATE'), "
        "(SELECT count(*) FROM pg_policies p WHERE p.tablename = c.relname) "
        "FROM pg_class c WHERE relname = ANY(:t) AND relkind = 'r' ORDER BY relname",
        t=list(TABLES),
    )
    assert [r[0] for r in rows] == sorted(TABLES)
    for _, enabled, forced, owner, can_truncate, policies in rows:
        assert enabled and forced and owner == "opendong_owner"
        assert not can_truncate and policies == 5


async def test_security_definer_functions(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "ARRAY(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE "
        "pg_get_userbyid(a.grantee)::text END FROM aclexplode(p.proacl) a ORDER BY 1), "
        "COALESCE(p.proargnames[1:p.pronargs], '{}') "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND p.proname = ANY(:names) ORDER BY p.proname",
        names=FUNCTIONS,
    )
    assert [r[0] for r in rows] == FUNCTIONS
    for name, secdef, config, owner, grantees, arguments in rows:
        assert secdef, name
        assert config == ["search_path=pg_catalog, public"], name
        assert owner == "opendong_owner", name
        assert grantees == ["opendong_app", "opendong_owner"], name
        assert arguments == (["p_event_id"] if name == "app_can_see_event" else []), name
