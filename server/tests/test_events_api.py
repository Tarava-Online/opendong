"""Events through the API: fields, attendees, guests, lifecycle, release, limits, logs."""

import asyncio
import logging
import zoneinfo
from datetime import UTC, datetime, timedelta

import pytest

from app.events.lifecycle import phase_of, today
from tests.events_helpers import TODAY, FixedClock, World, day, make_world
from tests.groups_helpers import Users, error


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
async def world(make_api, clock: FixedClock) -> World:
    return await make_world(Users(await make_api(clock=clock)))


def by_person(event: dict) -> dict[str, dict]:
    return {a["person_id"]: a for a in event["attendees"]}


def test_the_timezone_works_without_a_system_database() -> None:
    """A slim image may have no /usr/share/zoneinfo: the tzdata dependency must be enough."""
    zoneinfo.reset_tzpath([])
    try:
        zone = zoneinfo.ZoneInfo.no_cache("Asia/Tehran")
        assert datetime(2026, 7, 1, tzinfo=zone).utcoffset() == timedelta(hours=3, minutes=30)
    finally:
        zoneinfo.reset_tzpath()


def test_today_is_the_date_in_tehran() -> None:
    assert today(lambda: datetime(2026, 3, 9, 20, 29, tzinfo=UTC)).isoformat() == "2026-03-09"
    assert today(lambda: datetime(2026, 3, 9, 20, 30, tzinfo=UTC)) == TODAY


def test_phase_of() -> None:
    d = TODAY
    assert phase_of("scheduled", d.replace(day=11), None, d) == "upcoming"
    assert phase_of("scheduled", d, None, d) == "active"
    assert phase_of("scheduled", d.replace(day=1), d, d) == "active"
    assert phase_of("scheduled", d.replace(day=9), None, d) == "past"
    assert phase_of("draft", d, None, d) == "draft"


# ---------------------------------------------------------------- create and edit
async def test_create_preselects_everyone(world: World) -> None:
    event = await world.event(world.alice, None, status="draft")
    people = await world.alice.people(world.group)
    assert set(by_person(event)) == set(people)
    assert event["attendee_count"] == len(people) == 5
    assert event["status"] == event["phase"] == "draft"
    assert event["organizer_person_id"] == world.pid["alice"]
    child = by_person(event)[world.pid["child"]]
    assert child["kind"] == "dependent" and child["display_name"] == "Kid"
    assert (child["weight_permille"], child["bearer_person_id"]) == (500, world.pid["bob"])
    assert child["weight_override_permille"] is None and child["frozen"] is False
    assert by_person(event)[world.pid["bob"]]["display_name"] == "Bob"
    assert event["capabilities"] == {
        "can_manage": True,
        "can_edit": True,
        "can_publish": True,
        "can_cancel": True,
        "can_finalize": False,
        "can_delete": True,
        "can_reopen": False,
        "can_edit_cover": True,
        "can_remove_cover": True,
    }


async def test_an_empty_list_is_used_as_given(world: World) -> None:
    event = await world.event(world.carol, (), status="draft")
    assert event["attendees"] == [] and event["organizer_person_id"] == world.pid["carol"]


async def test_fields_and_updates(world: World) -> None:
    event = await world.event(
        world.alice,
        status="draft",
        name="  سفر می‌رویم  ",
        end_date=day(2),
        start_time="18:30",
        location_label=" Park ",
        latitude=35.1234567,
        longitude=51,
    )
    assert event["name"] == "سفر می‌رویم" and event["location_label"] == "Park"
    assert (event["start_time"], event["end_date"]) == ("18:30", day(2))
    assert (event["latitude"], event["longitude"]) == (35.123457, 51.0)
    r = await world.alice.patch(world.url(event), {"name": "New"})
    assert r.status_code == 200, r.text
    kept = r.json()
    for key in ("start_time", "end_date", "location_label", "latitude", "longitude"):
        assert kept[key] == event[key]
    r = await world.alice.patch(
        world.url(event),
        {
            "end_date": None,
            "start_time": None,
            "location_label": None,
            "latitude": None,
            "longitude": None,
        },
    )
    assert r.status_code == 200, r.text
    cleared = r.json()
    assert [cleared[k] for k in ("end_date", "start_time", "latitude")] == [None, None, None]


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"name": "   "}, "invalid_event_name"),
        ({"name": "a\N{RIGHT-TO-LEFT OVERRIDE}b"}, "invalid_event_name"),
        ({"name": "x" * 65}, "invalid_event_name"),
        ({"start_date": "1999-12-31"}, "invalid_dates"),
        ({"start_date": "2101-01-01"}, "invalid_dates"),
        ({"end_date": day(-1)}, "invalid_dates"),
        ({"end_date": day(91)}, "invalid_dates"),
        ({"location_label": "x" * 121}, "invalid_location"),
        ({"location_label": "a\nb"}, "invalid_location"),
        ({"latitude": 1.0}, "invalid_location"),
        ({"longitude": 1.0}, "invalid_location"),
    ],
)
async def test_invalid_input(world: World, fields: dict, code: str) -> None:
    body = {"name": "n", "start_date": day()} | fields
    assert error(await world.alice.post(world.base, body)) == (400, code)
    event = await world.event(world.alice)
    assert error(await world.alice.patch(world.url(event), fields)) == (400, code)


@pytest.mark.parametrize(
    "fields",
    [
        {"start_date": "2026-03-10T00:00:00"},
        {"start_date": 20260310},
        {"start_time": "24:00"},
        {"latitude": 91, "longitude": 0},
        {"latitude": "1", "longitude": "2"},
        {"attendees": None},
        {"status": "scheduled"},
    ],
)
async def test_schema_failures_are_422(world: World, fields: dict) -> None:
    body = {"name": "n", "start_date": day()} | fields
    assert (await world.alice.post(world.base, body)).status_code == 422


async def test_ninety_days_are_allowed(world: World) -> None:
    await world.event(world.alice, end_date=day(90))


# ---------------------------------------------------------------- attendees
async def test_replace_and_patch_attendees(world: World) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    r = await world.alice.call(
        "PUT",
        world.url(event, "/attendees"),
        {
            "attendees": [
                {
                    "person_id": world.pid["child"],
                    "weight_permille": 250,
                    "bearer_person_id": world.pid["carol"],
                },
                {"person_id": world.pid["alice"]},
            ]
        },
    )
    assert r.status_code == 200, r.text
    got = by_person(r.json())
    assert set(got) == {world.pid["child"], world.pid["alice"]}
    child = got[world.pid["child"]]
    assert (child["weight_permille"], child["bearer_person_id"]) == (250, world.pid["carol"])
    assert child["weight_override_permille"] == 250
    # Carol bears the child in this event only, and sees it without attending.
    assert (await world.carol.get(world.url(event))).status_code == 200
    url = world.url(event, f"/attendees/{world.pid['child']}")
    r = await world.alice.patch(url, {"weight_permille": None})
    assert r.status_code == 200, r.text
    assert (r.json()["weight_permille"], r.json()["bearer_person_id"]) == (500, world.pid["carol"])
    r = await world.alice.patch(url, {"bearer_person_id": None})
    assert r.json()["bearer_person_id"] == world.pid["bob"]


async def test_attendee_rules(world: World) -> None:
    event = await world.event(world.alice)
    url = world.url(event, "/attendees")
    twice = {"attendees": world.attendees("alice", "alice")}
    assert error(await world.alice.call("PUT", url, twice)) == (400, "invalid_person")
    # A dependent bears nothing; neither does a member who is borne by someone else.
    r = await world.carol.person(
        world.group, world.pid["carol"], bearer_person_id=world.pid["alice"]
    )
    assert r.status_code == 200, r.text
    for bearer in ("child", "carol"):
        body = {
            "attendees": [{"person_id": world.pid["alice"], "bearer_person_id": world.pid[bearer]}]
        }
        assert error(await world.alice.call("PUT", url, body)) == (400, "invalid_bearer")


async def test_an_admin_cannot_remove_the_own_access(world: World) -> None:
    event = await world.event(world.alice, ("alice", "dan"))
    url = world.url(event, "/attendees")
    r = await world.dan.call("PUT", url, {"attendees": world.attendees("alice")})
    assert error(r) == (409, "would_lose_access")
    assert len((await world.dan.get(world.url(event))).json()["attendees"]) == 2


async def test_access_through_a_dependent_can_move_but_not_vanish(world: World) -> None:
    kid = (await world.dan.dependent(world.group, "Dan kid"))["id"]
    second = (await world.dan.dependent(world.group, "Dan kid 2"))["id"]
    r = await world.alice.post(
        world.base,
        {"name": "n", "start_date": day(), "attendees": [{"person_id": kid}]},
    )
    event = r.json()
    assert (await world.alice.post(world.url(event, "/publish"))).status_code == 200
    r = await world.dan.patch(
        world.url(event, f"/attendees/{kid}"), {"bearer_person_id": world.pid["alice"]}
    )
    assert error(r) == (409, "would_lose_access")
    body = {
        "attendees": [
            {"person_id": kid, "bearer_person_id": world.pid["alice"]},
            {"person_id": second},
        ]
    }
    r = await world.dan.call("PUT", world.url(event, "/attendees"), body)
    assert r.status_code == 200, r.text
    assert set(by_person(r.json())) == {kid, second}


async def test_access_as_the_bearer_of_a_member_counts(world: World) -> None:
    event = await world.event(world.alice, ("alice", "carol", "dan"))
    url = world.url(event, "/attendees")
    borne = {"person_id": world.pid["carol"], "bearer_person_id": world.pid["dan"]}
    # Dan stops attending but still pays for Carol.
    r = await world.dan.call("PUT", url, {"attendees": [*world.attendees("alice"), borne]})
    assert r.status_code == 200, r.text
    assert (await world.dan.get(world.url(event))).status_code == 200
    # Neither clearing that override nor removing Carol may take the last access away.
    r = await world.dan.patch(f"{url}/{world.pid['carol']}", {"bearer_person_id": None})
    assert error(r) == (409, "would_lose_access")
    r = await world.dan.call("PUT", url, {"attendees": world.attendees("alice")})
    assert error(r) == (409, "would_lose_access")
    # Access moves from that attendance to Dan's own in one request.
    r = await world.dan.call("PUT", url, {"attendees": world.attendees("alice", "carol", "dan")})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- guests
async def test_guests(world: World) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    url = world.url(event, "/guests")
    guest = await world.guest(
        world.alice, event, mode="sponsor", sponsor_person_id=world.pid["carol"]
    )
    assert guest["sponsor_person_id"] == world.pid["carol"]
    r = await world.alice.call(
        "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
    )
    assert error(r) == (409, "invalid_sponsor")
    one = f"{url}/{guest['id']}"
    r = await world.alice.patch(one, {"display_name": "Sara", "weight_permille": 300})
    assert r.json() == guest | {"display_name": "Sara", "weight_permille": 300}
    assert error(await world.alice.patch(one, {"sponsor_person_id": None})) == (
        400,
        "invalid_sponsor",
    )
    r = await world.alice.patch(one, {"mode": "shared"})
    assert (r.json()["mode"], r.json()["sponsor_person_id"]) == ("shared", None)
    assert error(await world.alice.patch(one, {"mode": "sponsor"})) == (400, "invalid_sponsor")
    assert (await world.alice.delete(one)).status_code == 204
    assert (await world.alice.get(world.url(event))).json()["guest_count"] == 0


@pytest.mark.parametrize(
    ("mode", "sponsor"),
    [("sponsor", None), ("sponsor", "bob"), ("sponsor", "child"), ("self", "alice")],
)
async def test_invalid_sponsor(world: World, mode: str, sponsor: str | None) -> None:
    event = await world.event(world.alice, ("alice", "child"))
    body = {"display_name": "G", "weight_permille": 1, "mode": mode}
    if sponsor:
        body["sponsor_person_id"] = world.pid[sponsor]
    r = await world.alice.post(world.url(event, "/guests"), body)
    assert error(r) == (400, "invalid_sponsor")


async def test_guest_name_and_limit(world: World) -> None:
    event = await world.event(world.alice)
    url = world.url(event, "/guests")
    body = {"display_name": " ", "weight_permille": 1, "mode": "self"}
    assert error(await world.alice.post(url, body)) == (400, "invalid_display_name")
    await world.alice.api.sql(
        "INSERT INTO event_guests (event_id, group_id, display_name, weight_permille, mode) "
        "SELECT CAST(:e AS uuid), CAST(:g AS uuid), 'g', 1, 'self' FROM generate_series(1, 50)",
        e=event["id"],
        g=world.group["id"],
    )
    r = await world.alice.post(url, body | {"display_name": "x"})
    assert error(r) == (409, "limit_reached")


# ---------------------------------------------------------------- lifecycle
@pytest.mark.parametrize(
    ("status", "step", "expected"),
    [
        ("draft", "publish", "scheduled"),
        ("draft", "cancel", "cancelled"),
        ("draft", "finalize", None),
        ("draft", "delete", "deleted"),
        ("scheduled", "publish", None),
        ("scheduled", "cancel", "cancelled"),
        ("scheduled", "finalize", "finalized"),
        ("scheduled", "delete", None),
        *[
            (status, step, None)
            for status in ("cancelled", "finalized", "settled")
            for step in ("publish", "cancel", "finalize", "delete")
        ],
    ],
)
async def test_transitions(world: World, status: str, step: str, expected: str | None) -> None:
    if status == "settled":  # only E5 sets it
        event = await world.event(world.alice, status="finalized")
        # The guard of 0007 refuses it for every writer; only the superuser can switch it off.
        await world.alice.api.sql("ALTER TABLE events DISABLE TRIGGER events_guard")
        try:
            await world.alice.api.sql(
                "UPDATE events SET status = 'settled', settled_at = now() WHERE id = :e",
                e=event["id"],
            )
        finally:
            await world.alice.api.sql("ALTER TABLE events ENABLE TRIGGER events_guard")
    else:
        event = await world.event(world.alice, status=status)
    if step == "delete":
        r = await world.alice.delete(world.url(event))
    else:
        r = await world.alice.post(world.url(event, f"/{step}"))
    if expected is None:
        assert error(r) == (409, "invalid_transition")
        assert (await world.alice.get(world.url(event))).json()["status"] == status
    elif expected == "deleted":
        assert r.status_code == 204, r.text
        assert error(await world.alice.get(world.url(event))) == (404, "not_found")
    else:
        assert r.status_code == 200, r.text
        assert r.json()["status"] == expected
        stamp = {"scheduled": "published_at"}.get(expected, f"{expected}_at")
        assert r.json()[stamp] is not None


@pytest.mark.parametrize("status", ["cancelled", "finalized"])
async def test_a_closed_event_is_read_only(world: World, status: str) -> None:
    event = await world.event(world.alice, ("alice", "carol"), status="draft")
    guest = await world.guest(world.alice, event)
    steps = ("publish", "cancel" if status == "cancelled" else "finalize")
    for step in steps:
        assert (await world.alice.post(world.url(event, f"/{step}"))).status_code == 200
    for method, suffix, body in (
        ("PATCH", "", {"name": "x"}),
        ("PUT", "/organizer", {"organizer_person_id": world.pid["carol"]}),
        ("PUT", "/attendees", {"attendees": []}),
        ("PATCH", f"/attendees/{world.pid['alice']}", {"weight_permille": 1}),
        ("POST", "/guests", {"display_name": "x", "weight_permille": 1, "mode": "self"}),
        ("PATCH", f"/guests/{guest['id']}", {"weight_permille": 1}),
        ("DELETE", f"/guests/{guest['id']}", None),
    ):
        r = await world.alice.call(method, world.url(event, suffix), body)
        assert error(r) == (409, "not_editable"), (method, suffix)
    caps = (await world.alice.get(world.url(event))).json()["capabilities"]
    finalized = {"can_reopen", "can_edit_cover"}
    always = {"can_manage", "can_remove_cover"}
    allowed = always | (finalized if status == "finalized" else set())
    assert caps == {k: k in allowed for k in caps}


async def test_finalize_checks(world: World, clock: FixedClock) -> None:
    later = await world.event(world.alice, start_date=day(1))
    assert later["phase"] == "upcoming" and later["capabilities"]["can_finalize"] is False
    r = await world.alice.post(world.url(later, "/finalize"))
    assert error(r) == (409, "event_not_started")
    clock.now = datetime(2026, 3, 10, 21, 0, tzinfo=UTC)  # already the 11th in Tehran
    assert (await world.alice.post(world.url(later, "/finalize"))).status_code == 200
    empty = await world.event(world.alice, ())
    r = await world.alice.post(world.url(empty, "/finalize"))
    assert error(r) == (409, "no_attendees")


@pytest.mark.parametrize("code", ["invalid_bearer", "invalid_sponsor"])
async def test_finalize_rechecks_bearers_and_sponsors(world: World, code: str) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    if code == "invalid_bearer":
        r = await world.alice.patch(
            world.url(event, f"/attendees/{world.pid['alice']}"),
            {"bearer_person_id": world.pid["carol"]},
        )
        assert r.status_code == 200, r.text
    else:
        await world.guest(world.alice, event, mode="sponsor", sponsor_person_id=world.pid["carol"])
    r = await world.carol.person(world.group, world.pid["carol"], bearer_person_id=world.pid["bob"])
    assert r.status_code == 200, r.text
    assert error(await world.alice.post(world.url(event, "/finalize"))) == (409, code)
    after = (await world.alice.get(world.url(event))).json()
    assert after["status"] == "scheduled"
    assert not any(a["frozen"] for a in after["attendees"])


async def test_permissions_of_attendees_and_admins(world: World) -> None:
    event = await world.event(world.alice, ("alice", "carol", "dan"))
    r = await world.carol.patch(world.url(event), {"name": "x"})
    assert error(r) == (403, "not_admin")
    assert (await world.dan.patch(world.url(event), {"name": "x"})).status_code == 200
    assert (await world.dan.post(world.url(event, "/cancel"))).status_code == 200
    # The role is judged before the status.
    r = await world.carol.post(world.url(event, "/cancel"))
    assert error(r) == (403, "not_admin")


async def test_organizer_transfer_rules(world: World) -> None:
    event = await world.event(world.alice, ("carol", "child"))
    url = world.url(event, "/organizer")
    for person in ("child", "bob"):
        r = await world.alice.call("PUT", url, {"organizer_person_id": world.pid[person]})
        assert error(r) == (400, "invalid_organizer")
    # Naming the current organizer changes nothing, also when they do not attend.
    r = await world.alice.call("PUT", url, {"organizer_person_id": world.pid["alice"]})
    assert r.status_code == 204, r.text


@pytest.mark.parametrize("round_", range(5))
async def test_finalize_against_a_parallel_replace(world: World, round_: int) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    replaced, finalized = await asyncio.gather(
        world.alice.call(
            "PUT",
            world.url(event, "/attendees"),
            {"attendees": world.attendees("alice", "dan", "child")},
        ),
        world.alice.post(world.url(event, "/finalize")),
    )
    assert finalized.status_code == 200, finalized.text
    if replaced.status_code == 200:
        expected = {"alice", "dan", "child"}
    else:
        assert error(replaced) == (409, "not_editable")
        expected = {"alice", "carol"}
    after = (await world.alice.get(world.url(event))).json()
    assert set(by_person(after)) == {world.pid[n] for n in expected}
    assert all(a["frozen"] for a in after["attendees"])
    assert after["attendees"] == finalized.json()["attendees"]


# ---------------------------------------------------------------- leaving
async def _rows(world: World, event: dict) -> tuple[list, list, list]:
    sql = world.alice.api.sql
    head = await sql(
        "SELECT status, organizer_person_id::text FROM events WHERE id = :e", e=event["id"]
    )
    attendees = await sql(
        "SELECT person_id::text, bearer_override_person_id::text FROM event_attendees "
        "WHERE event_id = :e ORDER BY 1",
        e=event["id"],
    )
    guests = await sql(
        "SELECT mode, sponsor_person_id::text FROM event_guests WHERE event_id = :e",
        e=event["id"],
    )
    return head, attendees, guests


@pytest.mark.parametrize("how", ["leave", "remove", "delete_account"])
async def test_leaving_releases_open_events_only(world: World, how: str) -> None:
    pid = world.pid
    handed = await world.event(world.bob, ("bob", "carol", "dan", "child"))
    r = await world.bob.patch(
        world.url(handed, f"/attendees/{pid['carol']}"), {"bearer_person_id": pid["bob"]}
    )
    assert r.status_code == 200, r.text
    await world.guest(world.bob, handed, mode="sponsor", sponsor_person_id=pid["bob"])
    draft = await world.event(world.bob, ("bob", "child"), status="draft")
    await world.guest(world.bob, draft)
    orphan = await world.event(world.bob, ("bob", "child"))
    done = await world.event(world.bob, ("bob", "carol", "child"), status="finalized")
    before = await _rows(world, done)

    if how == "leave":
        r = await world.bob.leave(world.group)
    elif how == "remove":
        r = await world.alice.remove(world.group, pid["bob"])
    else:
        r = await world.bob.delete_account()
    assert r.status_code == 204, r.text

    head, attendees, guests = await _rows(world, handed)
    assert head == [("scheduled", pid["carol"])]  # joined before Dan
    assert attendees == sorted([(pid["carol"], None), (pid["dan"], None)])
    assert guests == [("self", None)]
    assert await _rows(world, draft) == ([], [], [])
    assert await _rows(world, orphan) == ([("cancelled", pid["bob"])], [], [])
    assert await _rows(world, done) == before
    kept = (await world.carol.get(world.url(done))).json()
    names = {a["person_id"]: a["display_name"] for a in kept["attendees"]}
    assert names[pid["bob"]] is None and names[pid["child"]] == "Kid"
    assert await world.alice.api.sql(
        "SELECT open_events FROM groups WHERE id = :g", g=world.group["id"]
    ) == [(1,)]


async def test_removing_a_dependent_releases_its_attendance(world: World) -> None:
    event = await world.event(world.alice, ("alice", "child"))
    done = await world.event(world.alice, ("alice", "child"), status="finalized")
    assert (await world.bob.remove(world.group, world.pid["child"])).status_code == 204
    assert set(by_person((await world.alice.get(world.url(event))).json())) == {world.pid["alice"]}
    assert len((await world.alice.get(world.url(done))).json()["attendees"]) == 2
    # Bob saw both through the child only; the finalized one keeps it.
    assert error(await world.bob.get(world.url(event))) == (404, "not_found")
    assert (await world.bob.get(world.url(done))).status_code == 200


async def test_the_last_member_leaving_ends_the_events(world: World) -> None:
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events", {"name": "n", "start_date": day()}
    )
    assert r.status_code == 201, r.text
    assert (await world.eve.leave(world.other)).status_code == 204
    assert await world.alice.api.sql("SELECT count(*) FROM events") == [(0,)]


# ---------------------------------------------------------------- list
async def test_pages_hold_every_visible_event_once(world: World) -> None:
    visible = [
        await world.event(world.alice, start_date=day(offset)) for offset in (0, 0, 0, 1, -5, 7)
    ]
    for offset in (0, 3):
        await world.event(world.carol, ("carol",), status="draft", start_date=day(offset))
    expected = [
        e["id"]
        for e in sorted(visible, key=lambda e: (-int(e["start_date"].replace("-", "")), e["id"]))
    ]
    seen, cursor = [], None
    while True:
        query = "?limit=2" + (f"&cursor={cursor}" if cursor else "")
        r = await world.alice.get(world.base + query)
        assert r.status_code == 200, r.text
        assert 1 <= len(r.json()) <= 2
        seen += [e["id"] for e in r.json()]
        cursor = r.headers.get("next-cursor")
        if cursor is None:
            break
    assert seen == expected
    # Another user's cursor moves the position and shows nothing more.
    first = await world.alice.get(world.base + "?limit=1")
    r = await world.carol.get(f"{world.base}?cursor={first.headers['next-cursor']}")
    assert all(e["organizer_person_id"] == world.pid["carol"] for e in r.json())


async def test_list_filters_and_bad_parameters(world: World) -> None:
    await world.event(world.alice, status="draft")
    await world.event(world.alice, start_date=day(1))
    await world.event(world.alice)
    await world.event(world.alice, start_date=day(-1))
    await world.event(world.alice, status="cancelled")

    async def phases(query: str) -> list[str]:
        r = await world.alice.get(world.base + query)
        assert r.status_code == 200, r.text
        return sorted(e["phase"] for e in r.json())

    assert await phases("") == ["active", "cancelled", "draft", "past", "upcoming"]
    for phase in ("draft", "upcoming", "active", "past", "cancelled"):
        assert await phases(f"?phase={phase}") == [phase]
    assert await phases("?phase=past&phase=upcoming") == ["past", "upcoming"]
    assert await phases("?phase=finalized") == []
    for cursor in ("!!!", "abc", "MjAyNi0wMy0xMHx4"):
        r = await world.alice.get(f"{world.base}?cursor={cursor}")
        assert error(r) == (400, "invalid_cursor")
    for query in ("?limit=0", "?limit=101", "?phase=no", "?phase=past&phase=past", "?cursor="):
        assert (await world.alice.get(world.base + query)).status_code == 422, query


# ---------------------------------------------------------------- limits and logs
async def test_open_event_limit(world: World) -> None:
    count = "SELECT open_events FROM groups WHERE id = :g"
    sql = world.alice.api.sql
    draft = await world.event(world.alice, status="draft")
    await world.event(world.alice)
    await world.event(world.alice, status="cancelled")
    await world.event(world.alice, status="finalized")
    assert await sql(count, g=world.group["id"]) == [(2,)]
    assert (await world.alice.delete(world.url(draft))).status_code == 204
    assert await sql(count, g=world.group["id"]) == [(1,)]
    await sql("UPDATE groups SET open_events = 500 WHERE id = :g", g=world.group["id"])
    r = await world.alice.post(world.base, {"name": "n", "start_date": day()})
    assert error(r) == (409, "limit_reached")


async def test_create_rate_limit(world: World) -> None:
    body = {"name": "n", "start_date": day(), "attendees": []}
    for _ in range(30):
        assert (await world.alice.post(world.base, body)).status_code == 201
    r = await world.alice.post(world.base, body)
    assert error(r) == (429, "rate_limited") and int(r.headers["retry-after"]) > 0
    assert (await world.bob.post(world.base, body)).status_code == 201


async def test_create_fails_closed_without_redis(world: World) -> None:
    world.alice.api.server.connected = False
    r = await world.alice.post(world.base, {"name": "n", "start_date": day()})
    assert error(r) == (503, "unavailable")
    assert await world.alice.api.sql("SELECT count(*) FROM events") == [(0,)]


async def test_logs_hold_no_names_or_places(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    event = await world.event(
        world.alice,
        name="SecretParty",
        location_label="SecretPlace",
        latitude=35.654321,
        longitude=51.123456,
    )
    await world.guest(world.alice, event, display_name="SecretGuest")
    r = await world.alice.patch(
        world.url(event), {"name": "OtherSecret", "location_label": "OtherPlace"}
    )
    assert r.status_code == 200, r.text
    await world.alice.patch(world.url(event), {"name": "  ", "location_label": "BadSecret"})
    assert "event created" in caplog.text
    for secret in ("Secret", "OtherPlace", "35.654321", "51.123456", "Kid"):
        assert secret not in caplog.text
