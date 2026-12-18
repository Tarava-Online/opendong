"""Consent before someone pays another person's share, through the API (ADR-0017): who may
answer, what a pending request reveals, the ways around it, the ways it ends and the money."""

import logging
from datetime import timedelta

import pytest

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import add, lump
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.ledger_helpers import balances, broken

NOT_FOUND = (404, "not_found")
REFUSED = (403, "bearer_not_allowed")
CLOSED = (409, "request_closed")


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def ask(world: World, user: User, who: str, to: str) -> str:
    """``user`` asks that ``to`` pays for ``who``; returns the id of the pending request."""
    r = await user.person(world.group, world.pid[who], bearer_person_id=world.pid[to])
    assert r.status_code == 200, r.text
    return r.json()["bearer_request"]["id"]


async def accepted(world: World, user: User, who: str, to: User, to_name: str) -> str:
    request = await ask(world, user, who, to_name)
    r = await to.accept(world.group, request)
    assert r.status_code == 204, r.text
    return request


async def bearer(world: World, who: str) -> str:
    person = (await world.alice.people(world.group))[world.pid[who]]
    return person["bearer_person_id"]


async def status(db_env: DbEnv, request: str) -> str:
    ((value,),) = await admin_query(
        db_env.admin_url,
        f"SELECT status FROM bearer_consents WHERE id = '{request}'",  # noqa: S608  # nosec B608
    )
    return value


async def override(db_env: DbEnv, event: dict, person_id: str) -> str | None:
    ((value,),) = await admin_query(
        db_env.admin_url,
        "SELECT bearer_override_person_id::text FROM event_attendees "  # noqa: S608  # nosec B608
        f"WHERE event_id = '{event['id']}' AND person_id = '{person_id}'",
    )
    return value


# ---------------------------------------------------------------- asking
async def test_asking_keeps_the_old_bearer_and_creates_a_request(world: World) -> None:
    r = await world.dan.person(
        world.group, world.pid["dan"], bearer_person_id=world.pid["carol"], weight_permille=700
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["bearer_person_id"], body["weight_permille"]) == (world.pid["dan"], 700)
    assert set(body["bearer_request"]) == {"id", "kind", "to_person_id", "expires_at"}
    assert body["bearer_request"]["kind"] == "bearer"
    assert body["bearer_request"]["to_person_id"] == world.pid["carol"]
    assert await bearer(world, "child") == world.pid["bob"]


async def test_the_same_request_again_is_the_same_request(world: World) -> None:
    first = await ask(world, world.bob, "bob", "carol")
    assert await ask(world, world.bob, "bob", "carol") == first


async def test_a_request_for_what_already_holds_changes_nothing(
    db_env: DbEnv, world: World
) -> None:
    r = await world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
    assert r.status_code == 200 and r.json()["bearer_request"] is None
    r = await world.bob.person(world.group, world.pid["child"], guardian_person_id=world.pid["bob"])
    assert r.status_code == 200 and r.json()["bearer_request"] is None
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM bearer_consents") == [(0,)]


async def test_only_the_asker_sees_the_pending_request_on_the_person(world: World) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    mine = (await world.bob.people(world.group))[world.pid["bob"]]
    assert mine["bearer_request"]["id"] == request
    for user in (world.alice, world.carol, world.dan):
        seen = (await user.people(world.group))[world.pid["bob"]]
        assert seen.get("bearer_request") is None


async def test_the_lists_of_both_sides(world: World) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    outgoing = (await world.bob.requests(world.group))["outgoing"]
    assert [(r["id"], r["kind"], r["to_person_id"]) for r in outgoing] == [
        (request, "bearer", world.pid["carol"])
    ]
    assert (await world.bob.requests(world.group))["incoming"] == []
    theirs = await world.carol.requests(world.group)
    assert theirs["outgoing"] == []
    (incoming,) = theirs["incoming"]
    assert (incoming["id"], incoming["person_id"]) == (request, world.pid["bob"])
    assert world.pid["child"] in str(incoming)
    for word in ("event", "amount"):
        assert word not in " ".join(incoming)
    for user in (world.alice, world.dan):
        assert await user.requests(world.group) == {"incoming": [], "outgoing": []}


async def test_the_requests_of_another_group_are_not_found(world: World) -> None:
    r = await world.eve.get(f"/v1/groups/{world.group['id']}/bearer-requests")
    assert error(r) == NOT_FOUND


# ---------------------------------------------------------------- who may answer
@pytest.mark.parametrize("answer", ["accept", "decline"])
@pytest.mark.parametrize("who", ["bob", "alice", "dan", "eve"])
async def test_only_the_person_asked_answers(
    db_env: DbEnv, world: World, answer: str, who: str
) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    r = await getattr(getattr(world, who), answer)(world.group, request)
    assert error(r) == NOT_FOUND
    assert await status(db_env, request) == "pending"
    assert await bearer(world, "bob") == world.pid["bob"]


@pytest.mark.parametrize("answer", ["accept", "decline", "cancel"])
async def test_an_unknown_request_is_not_found(world: World, answer: str) -> None:
    assert error(await getattr(world.carol, answer)(world.group, UNKNOWN)) == NOT_FOUND


@pytest.mark.parametrize("answer", ["accept", "decline", "cancel"])
async def test_a_request_under_another_group_is_not_found(
    db_env: DbEnv, world: World, answer: str
) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    r = await getattr(world.eve, answer)(world.other, request)
    assert error(r) == NOT_FOUND
    assert await status(db_env, request) == "pending"


@pytest.mark.parametrize("answer", ["accept", "decline"])
async def test_a_former_member_does_not_answer(db_env: DbEnv, world: World, answer: str) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    assert (await world.carol.leave(world.group)).status_code == 204
    assert error(await getattr(world.carol, answer)(world.group, request)) == NOT_FOUND
    assert await status(db_env, request) != "accepted"
    assert await bearer(world, "bob") == world.pid["bob"]


@pytest.mark.parametrize("who", ["carol", "alice", "dan", "eve"])
async def test_only_the_asker_cancels(db_env: DbEnv, world: World, who: str) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    assert error(await getattr(world, who).cancel(world.group, request)) == NOT_FOUND
    assert await status(db_env, request) == "pending"


@pytest.mark.parametrize("first", ["accept", "decline", "cancel"])
async def test_a_request_is_answered_once(world: World, first: str) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    actor = world.bob if first == "cancel" else world.carol
    assert (await getattr(actor, first)(world.group, request)).status_code == 204
    assert error(await world.carol.accept(world.group, request)) == CLOSED
    assert error(await world.carol.decline(world.group, request)) == CLOSED
    assert error(await world.bob.cancel(world.group, request)) == CLOSED


@pytest.mark.parametrize("answer", ["accept", "decline", "cancel"])
async def test_an_expired_request_is_closed(db_env: DbEnv, world: World, answer: str) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    await admin_query(
        db_env.admin_url,
        "UPDATE bearer_consents SET created_at = now() - interval '15 days', "
        "expires_at = now() - interval '1 day'",
    )
    assert await world.carol.requests(world.group) == {"incoming": [], "outgoing": []}
    seen = (await world.bob.people(world.group))[world.pid["bob"]]
    assert seen.get("bearer_request") is None
    actor = world.bob if answer == "cancel" else world.carol
    assert error(await getattr(actor, answer)(world.group, request)) == CLOSED
    assert await bearer(world, "bob") == world.pid["bob"]


async def test_a_request_lasts_fourteen_days(db_env: DbEnv, world: World) -> None:
    await ask(world, world.bob, "bob", "carol")
    ((life,),) = await admin_query(
        db_env.admin_url, "SELECT expires_at - created_at FROM bearer_consents"
    )
    assert life == timedelta(days=14)


async def test_after_a_decline_the_same_pair_waits_seven_days(db_env: DbEnv, world: World) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    assert (await world.carol.decline(world.group, request)).status_code == 204
    r = await world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["carol"])
    assert error(r) == (409, "request_declined")
    # Another person can be asked at once.
    await ask(world, world.bob, "bob", "dan")
    await admin_query(
        db_env.admin_url,
        "UPDATE bearer_consents SET created_at = now() - interval '9 days', "
        "decided_at = now() - interval '8 days' WHERE status = 'declined'",
    )
    assert await ask(world, world.bob, "bob", "carol") != request


async def test_ten_requests_a_day(world: World) -> None:
    for _ in range(10):
        request = await ask(world, world.bob, "bob", "carol")
        assert (await world.bob.cancel(world.group, request)).status_code == 204
    r = await world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["carol"])
    assert error(r) == (429, "rate_limited")


async def test_an_admin_does_not_ask_for_a_member(db_env: DbEnv, world: World) -> None:
    r = await world.alice.person(world.group, world.pid["bob"], bearer_person_id=world.pid["carol"])
    assert r.status_code == 403, r.text
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM bearer_consents") == [(0,)]


# ---------------------------------------------------------------- what a request gives
async def test_a_pending_request_gives_the_payer_no_event(world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await ask(world, world.bob, "bob", "carol")
    assert error(await world.carol.get(world.url(event))) == NOT_FOUND
    assert event["id"] not in (await world.carol.get(world.base)).text


@pytest.mark.parametrize("suffix", ["chat", "files"])
async def test_a_pending_request_gives_no_chat_and_no_files(world: World, suffix: str) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    url = {
        "chat": f"/v1/groups/{world.group['id']}/chats/event/{event['id']}/messages",
        "files": world.url(event, "/files"),
    }[suffix]
    assert (await world.bob.get(url)).status_code == 200
    await ask(world, world.bob, "bob", "carol")
    assert error(await world.carol.get(url)) == NOT_FOUND


async def test_after_a_withdrawal_open_events_go_and_finalized_ones_stay(world: World) -> None:
    await accepted(world, world.bob, "bob", world.carol, "carol")
    done = await world.event(world.alice, ("alice", "bob"), status="finalized")
    open_event = await world.event(world.alice, ("alice", "bob"))
    assert (await world.carol.get(world.url(open_event))).status_code == 200
    r = await world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
    assert r.status_code == 200, r.text
    assert error(await world.carol.get(world.url(open_event))) == NOT_FOUND
    assert (await world.carol.get(world.url(done))).status_code == 200


async def test_the_accept_brings_the_dependents(world: World) -> None:
    await accepted(world, world.bob, "bob", world.carol, "carol")
    assert await bearer(world, "bob") == world.pid["carol"]
    assert await bearer(world, "child") == world.pid["carol"]


# ---------------------------------------------------------------- ways around it
@pytest.mark.parametrize("who", ["bob", "child"])
async def test_an_override_does_not_name_a_third_person(
    db_env: DbEnv, world: World, who: str
) -> None:
    event = await world.event(world.alice, ("alice", "bob", "child"))
    url = world.url(event, f"/attendees/{world.pid[who]}")
    r = await world.alice.patch(url, {"bearer_person_id": world.pid["carol"]})
    assert error(r) == REFUSED
    assert await override(db_env, event, world.pid[who]) is None


async def test_a_pending_request_does_not_allow_an_override(world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await ask(world, world.bob, "bob", "carol")
    url = world.url(event, f"/attendees/{world.pid['bob']}")
    r = await world.alice.patch(url, {"bearer_person_id": world.pid["carol"]})
    assert error(r) == REFUSED


async def test_the_allowed_overrides(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob", "child"))

    async def allowed(who: str, to: str) -> None:
        url = world.url(event, f"/attendees/{world.pid[who]}")
        r = await world.alice.patch(url, {"bearer_person_id": world.pid[to]})
        assert r.status_code == 200, (who, to, r.text)
        assert await override(db_env, event, world.pid[who]) == world.pid[to]

    # The attendee themself, the dependent's guardian and the caller.
    await allowed("bob", "bob")
    await allowed("child", "bob")
    await allowed("child", "alice")
    # And the live payer of a member and of that member's dependent.
    await accepted(world, world.bob, "bob", world.carol, "carol")
    await allowed("bob", "carol")
    await allowed("child", "carol")


async def test_the_attendee_list_does_not_name_a_third_person(world: World) -> None:
    body = [
        {"person_id": world.pid["alice"]},
        {"person_id": world.pid["bob"], "bearer_person_id": world.pid["carol"]},
    ]
    r = await world.alice.post(
        world.base, {"name": "Trip", "start_date": "2026-03-10", "attendees": body}
    )
    assert error(r) == REFUSED
    event = await world.event(world.alice, ("alice", "bob"))
    r = await world.alice.call("PUT", world.url(event, "/attendees"), {"attendees": body})
    assert error(r) == REFUSED


async def test_an_unchanged_old_override_saves(db_env: DbEnv, world: World) -> None:
    """An older client sends the whole list back, with an override that was stored while it
    was still allowed."""
    event = await world.event(world.alice, ("alice", "bob", "dan"))
    url = world.url(event, f"/attendees/{world.pid['bob']}")
    r = await world.alice.patch(url, {"bearer_person_id": world.pid["alice"]})
    assert r.status_code == 200, r.text
    body = [
        {"person_id": world.pid["alice"]},
        {"person_id": world.pid["bob"], "bearer_person_id": world.pid["alice"]},
        {"person_id": world.pid["dan"]},
    ]
    # Dan did not set it and is not it: for Dan the value is only allowed because it is stored.
    r = await world.dan.call("PUT", world.url(event, "/attendees"), {"attendees": body})
    assert r.status_code == 200, r.text
    assert await override(db_env, event, world.pid["bob"]) == world.pid["alice"]


async def test_a_handover_of_a_dependent_waits_for_the_new_guardian(world: World) -> None:
    r = await world.bob.person(
        world.group, world.pid["child"], guardian_person_id=world.pid["carol"]
    )
    assert r.status_code == 200, r.text
    assert r.json()["guardian_person_id"] == world.pid["bob"]
    assert r.json()["bearer_request"]["kind"] == "guardian"
    assert await bearer(world, "child") == world.pid["bob"]
    assert (
        await world.carol.accept(world.group, r.json()["bearer_request"]["id"])
    ).status_code == 204
    child = (await world.alice.people(world.group))[world.pid["child"]]
    assert (child["guardian_person_id"], child["bearer_person_id"]) == (world.pid["carol"],) * 2


async def test_a_dependent_an_admin_creates_for_another_waits_under_the_admin(
    world: World,
) -> None:
    made = await world.alice.dependent(world.group, guardian_person_id=world.pid["carol"])
    assert (made["guardian_person_id"], made["bearer_person_id"]) == (world.pid["alice"],) * 2
    request = made["bearer_request"]
    assert (request["kind"], request["to_person_id"]) == ("guardian", world.pid["carol"])
    assert (await world.carol.decline(world.group, request["id"])).status_code == 204
    kept = (await world.alice.people(world.group))[made["id"]]
    assert kept["guardian_person_id"] == world.pid["alice"]


async def test_the_payer_stops_paying(db_env: DbEnv, world: World) -> None:
    request = await accepted(world, world.bob, "bob", world.carol, "carol")
    r = await world.carol.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
    assert r.status_code == 200, r.text
    assert await bearer(world, "bob") == world.pid["bob"]
    assert await bearer(world, "child") == world.pid["bob"]
    assert await status(db_env, request) == "ended"


@pytest.mark.parametrize(
    "changes",
    [{"weight_permille": 100}, {"weight_permille": 900}, {"role": "admin"}],
)
async def test_the_payer_changes_nothing_else(world: World, changes: dict) -> None:
    await accepted(world, world.bob, "bob", world.carol, "carol")
    r = await world.carol.person(
        world.group, world.pid["bob"], bearer_person_id=world.pid["bob"], **changes
    )
    assert r.status_code == 403, r.text
    assert await bearer(world, "bob") == world.pid["carol"]


async def test_someone_who_does_not_pay_does_not_end_it(world: World) -> None:
    await accepted(world, world.bob, "bob", world.dan, "dan")
    r = await world.carol.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
    assert r.status_code == 403, r.text
    r = await world.eve.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
    assert error(r) == NOT_FOUND
    assert await bearer(world, "bob") == world.pid["dan"]


# ---------------------------------------------------------------- the ways it ends
@pytest.mark.parametrize("way", ["member", "admin", "payer", "leaving", "removal", "account"])
async def test_every_end_clears_the_overrides_that_name_the_former_payer(
    db_env: DbEnv, world: World, way: str
) -> None:
    request = await accepted(world, world.bob, "bob", world.carol, "carol")
    event = await world.event(world.alice, ("alice", "bob", "child"))
    hidden = await world.event(world.dan, ("dan", "bob"), status="draft")
    for owner, ev, who in (
        (world.alice, event, "bob"),
        (world.alice, event, "child"),
        (world.dan, hidden, "bob"),
    ):
        r = await owner.patch(owner_url(world, ev, who), {"bearer_person_id": world.pid["carol"]})
        assert r.status_code == 200, r.text
    assert error(await world.bob.get(world.url(hidden))) == NOT_FOUND
    back = {"bearer_person_id": world.pid["bob"]}
    if way == "member":
        r = await world.bob.person(world.group, world.pid["bob"], **back)
    elif way == "admin":
        r = await world.alice.person(world.group, world.pid["bob"], **back)
    elif way == "payer":
        r = await world.carol.person(world.group, world.pid["bob"], **back)
    elif way == "leaving":
        r = await world.carol.leave(world.group)
    elif way == "removal":
        r = await world.alice.remove(world.group, world.pid["carol"])
    else:
        r = await world.carol.delete_account()
    assert r.status_code in (200, 204), r.text
    assert await status(db_env, request) == "ended"
    assert await bearer(world, "bob") == world.pid["bob"]
    assert await bearer(world, "child") == world.pid["bob"]
    assert await override(db_env, event, world.pid["bob"]) is None
    assert await override(db_env, event, world.pid["child"]) is None
    assert await override(db_env, hidden, world.pid["bob"]) is None


def owner_url(world: World, event: dict, who: str) -> str:
    return world.url(event, f"/attendees/{world.pid[who]}")


async def test_a_request_to_someone_who_leaves_is_closed(db_env: DbEnv, world: World) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    assert (await world.carol.leave(world.group)).status_code == 204
    assert await status(db_env, request) != "pending"
    assert (await world.bob.requests(world.group))["outgoing"] == []


async def test_a_request_to_someone_who_gets_a_payer_is_closed(db_env: DbEnv, world: World) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    other = await ask(world, world.carol, "carol", "dan")
    assert (await world.dan.accept(world.group, other)).status_code == 204
    assert await status(db_env, request) != "pending"
    assert error(await world.carol.accept(world.group, request)) == CLOSED


# ---------------------------------------------------------------- the money
async def _spent(world: World) -> dict:
    event = await world.event(world.alice, ("alice", "bob"))
    await add(world.alice, world, event, lump(world, {"alice": 2000}))
    return event


async def _finalize(world: World, event: dict) -> None:
    r = await world.alice.post(world.url(event, "/finalize"))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    ("steps", "charged"),
    [(("ask",), "bob"), (("ask", "accept"), "carol"), (("ask", "accept", "withdraw"), "bob")],
    ids=["pending", "accepted", "withdrawn"],
)
async def test_who_a_finalize_charges(
    db_env: DbEnv, world: World, steps: tuple[str, ...], charged: str
) -> None:
    event = await _spent(world)
    request = await ask(world, world.bob, "bob", "carol")
    if "accept" in steps:
        assert (await world.carol.accept(world.group, request)).status_code == 204
    if "withdraw" in steps:
        r = await world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
        assert r.status_code == 200, r.text
    await _finalize(world, event)
    after = {name: value for name, value in (await balances(db_env, world)).items() if value}
    assert after == {"alice": 1000, charged: -1000}
    assert sum(after.values()) == 0
    assert await broken(db_env) == []
    r = await world.alice.post(world.url(event, "/reopen"))
    assert r.status_code == 200, r.text
    assert await balances(db_env, world) == {}
    assert await broken(db_env) == []


# ---------------------------------------------------------------- export and logs
async def test_the_export_lists_the_own_requests(world: World) -> None:
    request = await ask(world, world.bob, "bob", "carol")
    for user in (world.bob, world.carol):
        r = await user.get("/v1/me/export")
        assert r.status_code == 200, r.text
        rows = r.json()["bearer_requests"]
        assert [row["id"] for row in rows] == [request]
        assert not any(name in str(rows) for name in ("Alice", "Bob", "Carol", "Kid"))
    r = await world.dan.get("/v1/me/export")
    assert r.json()["bearer_requests"] == []


async def test_the_logs_hold_no_names(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="app")
    request = await ask(world, world.bob, "bob", "carol")
    assert (await world.carol.accept(world.group, request)).status_code == 204
    r = await world.bob.person(world.group, world.pid["bob"], bearer_person_id=world.pid["bob"])
    assert r.status_code == 200, r.text
    logged = "\n".join(record.getMessage() + str(record.__dict__) for record in caplog.records)
    for name in ("Alice", "Bob", "Carol", "Kid"):
        assert name not in logged
