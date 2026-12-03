"""Who is told what, through the real API (ADR-0008, "Who is told"). The database queues only
for a row changed in the current transaction and a failure is swallowed by design, so only these
tests show that the services write those times with ``now()`` in that transaction."""

import logging

import pytest
from sqlalchemy import text

from app.push import notices as push_notices
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import add, lump
from tests.fund_helpers import set_custodian
from tests.groups_helpers import User, Users
from tests.ledger_helpers import new_id, standard
from tests.push_helpers import ORIGIN, FakePush, clear_outbox, notices, subscribe_all
from tests.test_fund_db import _leave


@pytest.fixture
async def world(db_env: DbEnv, make_api) -> World:
    """Carol holds the fund; every user is subscribed."""
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=FakePush())
    world = await make_world(Users(api))
    await set_custodian(world, "carol")
    await subscribe_all(world)
    return world


def _url(world: World, suffix: str) -> str:
    return f"/v1/groups/{world.group['id']}/transfers{suffix}"


def _body(world: World, kind: str, sender: str | None, receiver: str | None, amount: int) -> dict:
    body = {"id": new_id(), "kind": kind, "amount": amount}
    if sender is not None:
        body["from_person_id"] = world.pid[sender]
    if receiver is not None:
        body["to_person_id"] = world.pid[receiver]
    return body


async def _create(user: User, world: World, body: dict, status: str) -> str:
    r = await user.post(_url(world, ""), body)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == status
    return body["id"]


async def _decide(user: User, world: World, transfer: str, action: str) -> None:
    r = await user.post(_url(world, f"/{transfer}/{action}"))
    assert r.status_code == 200, r.text


async def _take(db_env: DbEnv, world: World) -> list[tuple[str, str, str]]:
    rows = await notices(db_env, world)
    await clear_outbox(db_env)
    return rows


async def test_a_finalized_event_tells_those_charged_or_paying(db_env: DbEnv, world: World) -> None:
    std = await standard(world)
    event = std.event["id"]
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    # Not Alice, who finalized; not Dan, who has no line; Bob once, though he bears a child.
    assert await _take(db_env, world) == [
        ("bob", "event_finalized", event),
        ("carol", "event_finalized", event),
    ]


async def test_another_manager_finalizes(db_env: DbEnv, world: World) -> None:
    # Dan is an admin and attends, so he sees the event; Alice, who organizes it, is told.
    event = await world.event(world.alice, ("alice", "bob", "dan"))
    await add(world.alice, world, event, lump(world, {"alice": 300}))
    assert (await world.dan.post(world.url(event, "/finalize"))).status_code == 200
    assert [name for name, _, _ in await _take(db_env, world)] == ["alice", "bob"]


async def test_a_reopen_and_a_cancel_of_an_event_send_nothing(db_env: DbEnv, world: World) -> None:
    std = await standard(world)
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    await clear_outbox(db_env)
    assert (await world.alice.post(world.url(std.event, "/reopen"))).status_code == 200
    empty = await world.event(world.alice)
    assert (await world.alice.post(world.url(empty, "/cancel"))).status_code == 200
    assert await notices(db_env, world) == []


async def test_a_deposit_of_a_member(db_env: DbEnv, world: World) -> None:
    for action, kind in (("confirm", "transfer_confirmed"), ("reject", "transfer_rejected")):
        body = _body(world, "deposit", "bob", None, 100)
        transfer = await _create(world.bob, world, body, "pending")
        assert await _take(db_env, world) == [("carol", "transfer_pending", transfer)]
        await _decide(world.carol, world, transfer, action)
        assert await _take(db_env, world) == [("bob", kind, transfer)]
        # A repeated decision changes nothing and tells nobody.
        await _decide(world.carol, world, transfer, action)
        assert await _take(db_env, world) == []


async def test_a_deposit_recorded_by_the_custodian_and_a_refund(
    db_env: DbEnv, world: World
) -> None:
    deposit = _body(world, "deposit", "bob", None, 1000)
    transfer = await _create(world.carol, world, deposit, "confirmed")
    assert await _take(db_env, world) == [("bob", "transfer_confirmed", transfer)]
    refund = await _create(world.carol, world, _body(world, "refund", None, "bob", 10), "pending")
    assert await _take(db_env, world) == [("bob", "transfer_pending", refund)]
    await _decide(world.bob, world, refund, "confirm")
    assert await _take(db_env, world) == [("carol", "transfer_confirmed", refund)]
    refund = await _create(world.carol, world, _body(world, "refund", None, "bob", 10), "pending")
    await clear_outbox(db_env)
    await _decide(world.bob, world, refund, "reject")
    assert await _take(db_env, world) == [("carol", "transfer_rejected", refund)]


async def test_a_payment_between_members(db_env: DbEnv, world: World) -> None:
    payment = _body(world, "payment", "bob", "alice", 50)
    transfer = await _create(world.bob, world, payment, "pending")
    assert await _take(db_env, world) == [("alice", "transfer_pending", transfer)]
    await _decide(world.alice, world, transfer, "confirm")
    assert await _take(db_env, world) == [("bob", "transfer_confirmed", transfer)]
    # The receiver records it: confirmed at once, and the sender is told.
    payment = _body(world, "payment", "bob", "alice", 60)
    transfer = await _create(world.alice, world, payment, "confirmed")
    assert await _take(db_env, world) == [("bob", "transfer_confirmed", transfer)]


async def test_a_replay_and_a_cancel_send_nothing(db_env: DbEnv, world: World) -> None:
    body = _body(world, "payment", "bob", "alice", 50)
    transfer = await _create(world.bob, world, body, "pending")
    await clear_outbox(db_env)
    replay = await world.bob.post(_url(world, ""), body)
    assert replay.status_code == 200, replay.text
    assert await notices(db_env, world) == []
    await _decide(world.bob, world, transfer, "cancel")
    assert await notices(db_env, world) == []


async def test_who_left_or_was_deleted_is_not_told(db_env: DbEnv, world: World) -> None:
    for name, how in (("bob", "left"), ("dan", "deleted")):
        await _leave(db_env, world, name, how)
        # Gone, so the deposit stands at once; the member is no recipient.
        body = _body(world, "deposit", name, None, 5)
        await _create(world.carol, world, body, "confirmed")
        assert await notices(db_env, world) == []


async def test_a_user_without_a_subscription_gets_no_row(db_env: DbEnv, world: World) -> None:
    assert (await world.alice.delete("/v1/me/push/subscription")).status_code == 204
    await _create(world.bob, world, _body(world, "payment", "bob", "alice", 50), "pending")
    assert await notices(db_env, world) == []


async def _status_of(db_env: DbEnv, table: str, ident: str) -> str:
    query = {
        "events": "SELECT status FROM events WHERE id = :i",
        "ledger_transfers": "SELECT status FROM ledger_transfers WHERE id = :i",
    }[table]
    ((status,),) = await admin_query(db_env.admin_url, query, i=ident)
    return status


async def test_a_failing_notice_never_fails_the_change(
    db_env: DbEnv,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = text("SELECT 1 / 0 WHERE CAST(:id AS uuid) IS NOT NULL")
    monkeypatch.setattr(push_notices, "_EVENT_FINALIZED", broken)
    monkeypatch.setattr(push_notices, "_TRANSFER", broken)
    caplog.set_level(logging.WARNING, logger="opendong.push")
    std = await standard(world)
    r = await world.alice.post(world.url(std.event, "/finalize"))
    assert r.status_code == 200, r.text
    assert await _status_of(db_env, "events", std.event["id"]) == "finalized"
    body = _body(world, "payment", "bob", "alice", 50)
    transfer = await _create(world.bob, world, body, "pending")
    await _decide(world.alice, world, transfer, "confirm")
    assert await _status_of(db_env, "ledger_transfers", transfer) == "confirmed"
    assert await notices(db_env, world) == []
    messages = [r.getMessage() for r in caplog.records if r.name == "opendong.push"]
    assert len(messages) == 3
    for message in messages:
        assert message.startswith("could not queue a push notice (")
        assert transfer not in message and std.event["id"] not in message
