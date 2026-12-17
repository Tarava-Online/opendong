"""The IDOR cases (a) to (f) of ADR-0005, through the API, on every event route."""

from pathlib import Path

import pytest
import yaml

from tests.events_helpers import FixedClock, World, day, make_world
from tests.groups_helpers import UNKNOWN, User, Users, error

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"
NOT_FOUND = (404, "not_found")

# operationId -> (method, path below the event, a body that passes the schema).
ROUTES: dict[str, tuple[str, str, object]] = {
    "eventGet": ("GET", "", None),
    "eventUpdate": ("PATCH", "", {"name": "Taken"}),
    "eventDelete": ("DELETE", "", None),
    "eventPublish": ("POST", "/publish", None),
    "eventCancel": ("POST", "/cancel", None),
    "eventFinalize": ("POST", "/finalize", None),
    "eventOrganizerTransfer": ("PUT", "/organizer", {"organizer_person_id": "{person}"}),
    "eventAttendeesReplace": ("PUT", "/attendees", {"attendees": []}),
    "eventAttendeeUpdate": ("PATCH", "/attendees/{person}", {"weight_permille": 1}),
    "eventGuestCreate": (
        "POST",
        "/guests",
        {"display_name": "X", "weight_permille": 1, "mode": "self"},
    ),
    "eventGuestUpdate": ("PATCH", "/guests/{guest}", {"weight_permille": 1}),
    "eventGuestDelete": ("DELETE", "/guests/{guest}", None),
    # No file: everyone refused here is refused before the body is read.
    "eventCoverSet": ("PUT", "/cover", None),
    "eventCoverDelete": ("DELETE", "/cover", None),
}


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def call(
    user: User, operation: str, group: str, event: str, person: str, guest: str
) -> object:
    method, suffix, body = ROUTES[operation]
    if isinstance(body, dict):
        body = {k: person if v == "{person}" else v for k, v in body.items()}
    path = f"/v1/groups/{group}/events/{event}" + suffix.format(person=person, guest=guest)
    return await user.call(method, path, body)


async def snapshot(world: World) -> list:
    return [
        await world.alice.api.sql(f"SELECT t::text FROM {table} t ORDER BY id")  # noqa: S608
        for table in ("events", "event_attendees", "event_guests")
    ]


async def listed(user: User, world: World) -> list[str]:
    r = await user.get(world.base)
    assert r.status_code == 200, r.text
    return [e["id"] for e in r.json()]


def test_the_route_table_covers_every_event_operation() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    operations = {
        op["operationId"]
        for item in spec["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and "events" in op.get("tags", [])
    }
    assert operations == set(ROUTES) | {"eventsList", "eventCreate"}


@pytest.mark.parametrize("operation", ROUTES)
@pytest.mark.parametrize("intruder", ["bob", "dan"])
async def test_a_non_attending_member_and_admin_get_404(
    world: World, intruder: str, operation: str
) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    guest = await world.guest(world.alice, event)
    before = await snapshot(world)
    user = getattr(world, intruder)
    r = await call(user, operation, world.group["id"], event["id"], world.pid["carol"], guest["id"])
    assert error(r) == NOT_FOUND
    # Exactly the answer for an id that does not exist.
    unknown = await call(
        user, operation, world.group["id"], UNKNOWN, world.pid["carol"], guest["id"]
    )
    assert (unknown.status_code, unknown.content) == (r.status_code, r.content)
    assert event["id"] not in await listed(user, world)
    assert await snapshot(world) == before


@pytest.mark.parametrize("operation", ROUTES)
async def test_b_a_user_of_another_group_gets_404(world: World, operation: str) -> None:
    event = await world.event(world.alice, ("alice",))
    guest = await world.guest(world.alice, event)
    before = await snapshot(world)
    for group in (world.group["id"], world.other["id"]):
        r = await call(world.eve, operation, group, event["id"], world.pid["alice"], guest["id"])
        assert error(r) == NOT_FOUND
    assert await snapshot(world) == before


async def test_b_list_and_create_of_another_group(world: World) -> None:
    await world.event(world.alice)
    body = {"name": "x", "start_date": day()}
    assert error(await world.eve.get(world.base)) == NOT_FOUND
    assert error(await world.eve.post(world.base, body)) == NOT_FOUND
    # Membership is judged before the body.
    assert error(await world.eve.post(world.base, {})) == NOT_FOUND
    own = await world.eve.get(f"/v1/groups/{world.other['id']}/events")
    assert own.json() == []


@pytest.mark.parametrize("operation", ROUTES)
async def test_c_the_bearer_of_an_attending_dependent_sees_the_event(
    world: World, operation: str
) -> None:
    event = await world.event(world.alice, ("alice", "child"))
    guest = await world.guest(world.alice, event)
    before = await snapshot(world)
    ids = (world.group["id"], event["id"], world.pid["child"], guest["id"])
    r = await call(world.bob, operation, *ids)
    if operation == "eventGet":
        assert r.status_code == 200, r.text
        assert r.json()["capabilities"]["can_manage"] is False
        assert r.json()["i_am_attending"] is False
        assert event["id"] in await listed(world.bob, world)
    else:
        assert error(r) == (403, "not_admin")
    # Bears nobody.
    assert error(await call(world.carol, operation, *ids)) == NOT_FOUND
    assert await snapshot(world) == before


@pytest.mark.parametrize("operation", ROUTES)
async def test_c_the_bearer_of_an_attending_member_reads_but_does_not_manage(
    world: World, operation: str
) -> None:
    await world.carol.ask(
        world.group, world.pid["carol"], world.bob, bearer_person_id=world.pid["bob"]
    )
    event = await world.event(world.alice, ("alice",))
    r = await world.alice.call(
        "PUT",
        world.url(event, "/attendees"),
        {"attendees": [{"person_id": world.pid["carol"], "bearer_person_id": world.pid["bob"]}]},
    )
    assert r.status_code == 200, r.text
    guest = await world.guest(world.alice, event)
    before = await snapshot(world)
    ids = (world.group["id"], event["id"], world.pid["carol"], guest["id"])
    r = await call(world.bob, operation, *ids)
    if operation == "eventGet":
        assert r.status_code == 200, r.text
        assert r.json()["capabilities"]["can_manage"] is False
        assert r.json()["i_am_attending"] is False
        assert await listed(world.bob, world) == [event["id"]]
    else:
        assert error(r) == (403, "not_admin")
    # An admin who neither attends nor bears anyone, and another group's member.
    for intruder in (world.dan, world.eve):
        assert error(await call(intruder, operation, *ids)) == NOT_FOUND
    assert await snapshot(world) == before


@pytest.mark.parametrize("operation", ROUTES)
async def test_d_a_draft_is_the_organizers_only(world: World, operation: str) -> None:
    event = await world.event(world.alice, ("alice", "carol", "dan", "child"), status="draft")
    guest = await world.guest(world.alice, event)
    before = await snapshot(world)
    for user in (world.carol, world.dan, world.bob):
        r = await call(
            user, operation, world.group["id"], event["id"], world.pid["carol"], guest["id"]
        )
        assert error(r) == NOT_FOUND
        assert await listed(user, world) == []
    assert await snapshot(world) == before
    assert (await world.alice.post(world.url(event, "/publish"))).status_code == 200
    for user in (world.carol, world.dan, world.bob):
        assert (await user.get(world.url(event))).status_code == 200
        assert await listed(user, world) == [event["id"]]


@pytest.mark.parametrize("operation", ROUTES)
async def test_e_the_old_organizer_loses_the_event(world: World, operation: str) -> None:
    event = await world.event(world.alice, ("carol",))
    guest = await world.guest(world.alice, event)
    r = await world.alice.call(
        "PUT", world.url(event, "/organizer"), {"organizer_person_id": world.pid["carol"]}
    )
    assert (r.status_code, r.content) == (204, b"")
    before = await snapshot(world)
    r = await call(
        world.alice, operation, world.group["id"], event["id"], world.pid["carol"], guest["id"]
    )
    assert error(r) == NOT_FOUND
    assert event["id"] not in await listed(world.alice, world)
    assert await snapshot(world) == before
    assert (await world.carol.get(world.url(event))).json()["capabilities"]["can_manage"] is True


async def test_f_a_finalized_event_ignores_later_group_changes(world: World) -> None:
    event = await world.event(world.alice, ("alice", "carol", "child"), status="finalized")
    # The child gets a new guardian and with it a new bearer; Carol then hands the household to
    # Alice.
    pid = world.pid
    await world.alice.ask(world.group, pid["child"], world.carol, guardian_person_id=pid["carol"])
    for name, weight in (("child", 100), ("carol", 200)):
        r = await world.alice.person(world.group, pid[name], weight_permille=weight)
        assert r.status_code == 200, r.text
    await world.carol.ask(world.group, pid["carol"], world.alice, bearer_person_id=pid["alice"])
    after = (await world.alice.get(world.url(event))).json()
    assert after["attendees"] == event["attendees"]
    assert all(a["frozen"] for a in after["attendees"])
    # The snapshot also decides who sees it: Bob was the bearer when it was frozen.
    assert (await world.bob.get(world.url(event))).status_code == 200


@pytest.mark.parametrize(
    "operation", ["eventAttendeeUpdate", "eventGuestUpdate", "eventGuestDelete"]
)
async def test_ids_of_another_event_or_group_are_404(world: World, operation: str) -> None:
    event = await world.event(world.alice, ("alice",))
    second = await world.event(world.alice, ("alice", "carol"))
    foreign_guest = await world.guest(world.alice, second)
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events", {"name": "B", "start_date": day()}
    )
    assert r.status_code == 201, r.text
    other_event = r.json()
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events/{other_event['id']}/guests",
        {"display_name": "G", "weight_permille": 1, "mode": "self"},
    )
    other_guest = r.json()
    before = await snapshot(world)
    # (person, guest): of another event of the group, of another group, unknown.
    for person, guest in (
        (world.pid["carol"], foreign_guest["id"]),
        (world.pid["eve"], other_guest["id"]),
        (world.pid["unknown"], UNKNOWN),
    ):
        r = await call(world.alice, operation, world.group["id"], event["id"], person, guest)
        assert error(r) == NOT_FOUND
    # Another group's event under this group's URL.
    r = await call(
        world.alice,
        operation,
        world.group["id"],
        other_event["id"],
        world.pid["eve"],
        other_guest["id"],
    )
    assert error(r) == NOT_FOUND
    assert await snapshot(world) == before


async def test_foreign_people_cannot_be_referenced(world: World) -> None:
    event = await world.event(world.alice)
    for person in (world.pid["eve"], world.pid["unknown"]):
        r = await world.alice.call(
            "PUT", world.url(event, "/attendees"), {"attendees": [{"person_id": person}]}
        )
        assert error(r) == (400, "invalid_person")
        r = await world.alice.patch(
            world.url(event, f"/attendees/{world.pid['alice']}"), {"bearer_person_id": person}
        )
        assert error(r) == (400, "invalid_bearer")
        r = await world.alice.call(
            "PUT", world.url(event, "/organizer"), {"organizer_person_id": person}
        )
        assert error(r) == (400, "invalid_organizer")
        r = await world.alice.post(
            world.url(event, "/guests"),
            {
                "display_name": "G",
                "weight_permille": 1,
                "mode": "sponsor",
                "sponsor_person_id": person,
            },
        )
        assert error(r) == (400, "invalid_sponsor")
