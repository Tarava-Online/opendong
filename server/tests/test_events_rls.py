"""RLS, triggers and definer functions of the event migrations, as the non-owner app role."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import tenant_session, user_session
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, day, make_world
from tests.groups_helpers import Users

Sm = async_sessionmaker[AsyncSession]
TABLES = ("events", "event_attendees", "event_guests")
FUNCTIONS = [
    "app_can_see_event",
    "app_current_person_id",
    "app_event_counts",
    "events_release_left_people",
]
ARGUMENTS = {"app_can_see_event": ["p_event_id"], "app_event_counts": ["p_event_ids"]}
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


async def _sees(world: World, sm: Sm, name: str, event: dict) -> bool:
    """Through the API and through RLS, which must agree."""
    user = getattr(world, name)
    r = await user.get(world.url(event))
    assert r.status_code in (200, 404), r.text
    seen = r.status_code == 200
    listed = await user.get(world.base)
    assert listed.status_code == 200, listed.text
    assert (event["id"] in [e["id"] for e in listed.json()]) is seen, name
    async with await _tenant(world, sm, name) as s:
        counts = await _counts(s)
        function = await s.execute(text("SELECT app_can_see_event(:e)"), {"e": event["id"]})
        assert function.scalar_one() is seen, name
    assert all(counts.values()) if seen else counts == NOTHING, name
    return seen


async def _pays_carol(world: World, name: str) -> None:
    """Carol asks for her live bearer and that member accepts."""
    await world.carol.ask(
        world.group, world.pid["carol"], getattr(world, name), bearer_person_id=world.pid[name]
    )


async def _borne_event(world: World, how: str, status: str) -> dict:
    """Alice's event with Carol attending and borne by Bob, who does not attend."""
    if how == "live":
        await _pays_carol(world, "bob")
    attendee = {"person_id": world.pid["carol"]}
    r = await world.alice.post(
        world.base, {"name": "n", "start_date": day(), "attendees": [attendee]}
    )
    assert r.status_code == 201, r.text
    event = r.json()
    if how == "override":
        await world.stored_override(event, "carol", "bob")
    await world.guest(world.alice, event)
    steps = {"draft": (), "scheduled": ("publish",), "finalized": ("publish", "finalize")}
    for step in steps[status]:
        r = await world.alice.post(world.url(event, f"/{step}"))
        assert r.status_code == 200, r.text
    return event


@pytest.mark.parametrize("status", ["scheduled", "finalized"])
@pytest.mark.parametrize("how", ["override", "live"])
async def test_the_bearer_of_an_attending_member_sees_the_event(
    world: World, app_sessionmaker: Sm, how: str, status: str
) -> None:
    event = await _borne_event(world, how, status)
    assert await _sees(world, app_sessionmaker, "bob", event)
    # A member and an admin who neither attend nor bear anyone attending.
    assert not await _sees(world, app_sessionmaker, "dan", event)
    for group in (world.group, world.other):
        async with await _tenant(world, app_sessionmaker, "eve", group) as s:
            assert await _counts(s) == NOTHING
    r = await world.eve.get(world.url(event))
    assert r.status_code == 404, r.text


@pytest.mark.parametrize("how", ["override", "live"])
async def test_a_draft_is_invisible_to_the_bearer(
    world: World, app_sessionmaker: Sm, how: str
) -> None:
    event = await _borne_event(world, how, "draft")
    assert not await _sees(world, app_sessionmaker, "bob", event)


async def test_an_override_replaces_the_live_bearer(world: World, app_sessionmaker: Sm) -> None:
    await _pays_carol(world, "bob")
    event = await world.event(world.alice, ("carol",))
    await world.guest(world.alice, event)
    assert await _sees(world, app_sessionmaker, "bob", event)
    await world.stored_override(event, "carol", "dan")
    assert await _sees(world, app_sessionmaker, "dan", event)
    assert not await _sees(world, app_sessionmaker, "bob", event)


@pytest.mark.parametrize("how", ["override", "live"])
async def test_the_snapshot_bearer_keeps_a_finalized_event(
    world: World, app_sessionmaker: Sm, how: str
) -> None:
    event = await _borne_event(world, how, "finalized")
    url = world.url(event, f"/attendees/{world.pid['carol']}")
    r = await world.alice.patch(url, {"bearer_person_id": world.pid["dan"]})
    assert r.status_code == 409, r.text
    await _pays_carol(world, "dan")
    assert await _sees(world, app_sessionmaker, "bob", event)
    assert not await _sees(world, app_sessionmaker, "dan", event)


async def test_an_admin_cannot_become_the_payer_to_read_an_event(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("carol",))
    await world.guest(world.alice, event)
    r = await world.dan.person(world.group, world.pid["carol"], bearer_person_id=world.pid["dan"])
    assert (r.status_code, r.json()["error"]) == (403, "bearer_not_allowed")
    assert not await _sees(world, app_sessionmaker, "dan", event)


async def test_a_member_who_names_a_payer_shows_them_the_published_events(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("carol",))
    draft = await world.event(world.alice, ("carol",), status="draft")
    await world.guest(world.alice, event)
    assert (await world.bob.get(world.url(event))).status_code == 404
    await _pays_carol(world, "bob")
    assert (await world.bob.get(world.url(event))).status_code == 200
    assert (await world.bob.get(world.url(draft))).status_code == 404
    assert [e["id"] for e in (await world.bob.get(world.base)).json()] == [event["id"]]
    # The admin resets it to the own share, and the access ends.
    await world.alice.person(world.group, world.pid["carol"], bearer_person_id=world.pid["carol"])
    assert not await _sees(world, app_sessionmaker, "bob", event)


@pytest.mark.parametrize("by_removal", [False, True])
@pytest.mark.parametrize("status", ["scheduled", "finalized", "cancelled"])
@pytest.mark.parametrize("how", ["override", "live"])
async def test_a_bearer_who_leaves_loses_the_event(
    world: World, app_sessionmaker: Sm, how: str, status: str, by_removal: bool
) -> None:
    event = await _borne_event(world, how, "scheduled" if status == "cancelled" else status)
    if status == "cancelled":
        assert (await world.alice.post(world.url(event, "/cancel"))).status_code == 200
    assert await _sees(world, app_sessionmaker, "bob", event)
    if by_removal:
        r = await world.alice.remove(world.group, world.pid["bob"])
    else:
        r = await world.bob.leave(world.group)
    assert r.status_code == 204, r.text
    assert (await world.bob.get(world.url(event))).status_code == 404
    async with await _tenant(world, app_sessionmaker, "bob") as s:
        assert await _counts(s) == NOTHING
    # A new membership is a new person: joining again gives nothing back.
    await world.bob.join(world.alice, world.group)
    assert not await _sees(world, app_sessionmaker, "bob", event)
    assert await _sees(world, app_sessionmaker, "carol", event)


async def test_the_events_of_a_dependent_follow_the_household_payer(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("child",))
    await world.guest(world.alice, event)
    assert await _sees(world, app_sessionmaker, "bob", event)
    for payer, seeing, blind in (("carol", "carol", "bob"), ("bob", "bob", "carol")):
        bob, change = world.pid["bob"], {"bearer_person_id": world.pid[payer]}
        if payer == "bob":
            r = await world.bob.person(world.group, bob, **change)
            assert r.status_code == 200, r.text
        else:
            await world.bob.ask(world.group, bob, world.carol, **change)
        assert await _sees(world, app_sessionmaker, seeing, event)
        assert not await _sees(world, app_sessionmaker, blind, event)


async def test_an_admin_cannot_become_the_guardian_to_read_an_event(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("child",))
    await world.guest(world.alice, event)
    r = await world.dan.person(world.group, world.pid["child"], guardian_person_id=world.pid["dan"])
    assert (r.status_code, r.json()["error"]) == (403, "guardian_not_allowed")
    assert not await _sees(world, app_sessionmaker, "dan", event)
    assert await _sees(world, app_sessionmaker, "bob", event)


async def test_an_admin_cannot_hand_a_dependent_to_their_own_household(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("child",))
    await world.guest(world.alice, event)
    await _pays_carol(world, "dan")
    r = await world.dan.person(
        world.group, world.pid["child"], guardian_person_id=world.pid["carol"]
    )
    assert (r.status_code, r.json()["error"]) == (403, "guardian_not_allowed")
    assert not await _sees(world, app_sessionmaker, "dan", event)
    assert await _sees(world, app_sessionmaker, "bob", event)


@pytest.mark.parametrize("how", ["reset", "leave", "removal"])
async def test_the_payer_of_a_household_loses_and_the_guardian_regains_the_event(
    world: World, app_sessionmaker: Sm, how: str
) -> None:
    event = await world.event(world.alice, ("child",))
    await world.guest(world.alice, event)
    bob = world.pid["bob"]
    await world.bob.ask(world.group, bob, world.carol, bearer_person_id=world.pid["carol"])
    assert await _sees(world, app_sessionmaker, "carol", event)
    assert not await _sees(world, app_sessionmaker, "bob", event)
    if how == "reset":
        r = await world.alice.person(world.group, bob, bearer_person_id=bob)
        assert r.status_code == 200, r.text
        assert not await _sees(world, app_sessionmaker, "carol", event)
    else:
        if how == "leave":
            r = await world.carol.leave(world.group)
        else:
            r = await world.alice.remove(world.group, world.pid["carol"])
        assert r.status_code == 204, r.text
        assert (await world.carol.get(world.url(event))).status_code == 404
    assert await _sees(world, app_sessionmaker, "bob", event)


async def test_a_cancelled_event_follows_the_live_bearer_accepted(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await _borne_event(world, "live", "scheduled")
    assert (await world.alice.post(world.url(event, "/cancel"))).status_code == 200
    assert await _sees(world, app_sessionmaker, "bob", event)
    await _pays_carol(world, "dan")
    assert not await _sees(world, app_sessionmaker, "bob", event)
    assert await _sees(world, app_sessionmaker, "dan", event)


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
        assert config == ["search_path=pg_catalog, public, pg_temp"], name
        assert owner == "opendong_owner", name
        assert grantees == ["opendong_app", "opendong_owner"], name
        assert arguments == ARGUMENTS.get(name, []), name
