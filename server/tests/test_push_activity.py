"""Who is told of a new chat message and of a new shared file, through the real API (ADR-0008,
"Who is told"). A failure to queue is swallowed by design, so only these tests show that the
services queue in the transaction of the change."""

import logging

import pytest
from sqlalchemy import text

from app.push import notices as push_notices
from tests.chat_helpers import Chat, clean_chat, new_id, open_chat  # noqa: F401
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import Users
from tests.push_helpers import ORIGIN, FakePush, clear_outbox, notices, subscribe_all
from tests.test_event_files import remove, share, upload


@pytest.fixture
async def world(db_env: DbEnv, make_api) -> World:
    """Every user is subscribed, Eve of the other group too."""
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=FakePush())
    world = await make_world(Users(api))
    await subscribe_all(world)
    return world


async def _take(db_env: DbEnv, world: World) -> list[tuple[str, str, str]]:
    rows = await notices(db_env, world)
    await clear_outbox(db_env)
    return rows


def _told(kind: str, event: dict, *names: str) -> list[tuple[str, str, str]]:
    return [(name, kind, event["id"]) for name in names]


async def test_a_message_tells_who_sees_the_event(db_env: DbEnv, world: World) -> None:
    # Bob is a member and Dan an admin, but neither sees the event; Eve is of another group.
    chat = await open_chat(world, ("alice", "carol"))
    await chat.say(world.alice)
    assert await _take(db_env, world) == _told("chat_message", chat.event, "carol")
    await chat.say(world.carol)
    assert await _take(db_env, world) == _told("chat_message", chat.event, "alice")


async def test_a_message_of_a_member_tells_the_others(db_env: DbEnv, world: World) -> None:
    chat = await open_chat(world, ("alice", "bob", "carol"))
    await chat.say(world.bob)
    assert await _take(db_env, world) == _told("chat_message", chat.event, "alice", "carol")


async def test_a_message_of_another_group_stays_there(db_env: DbEnv, world: World) -> None:
    url = f"/v1/groups/{world.other['id']}/events"
    r = await world.eve.post(
        url,
        {"name": "Own", "start_date": "2026-03-10", "attendees": [{"person_id": world.pid["eve"]}]},
    )
    assert r.status_code == 201, r.text
    event = r.json()
    assert (await world.eve.post(f"{url}/{event['id']}/publish")).status_code == 200
    body = {"client_msg_id": new_id(), "body": "alone"}
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/chats/event/{event['id']}/messages", body
    )
    assert r.status_code == 201, r.text
    assert await notices(db_env, world) == []


async def test_edit_delete_reaction_hide_and_read_send_nothing(db_env: DbEnv, world: World) -> None:
    chat = await open_chat(world)
    message = await chat.say(world.alice)
    second = await chat.say(world.alice, "two")
    await clear_outbox(db_env)
    assert (await chat.edit(world.alice, message, "edited")).status_code == 200
    assert (await chat.react(world.carol, message, "heart")).status_code == 200
    assert (await chat.react(world.carol, message, "heart", on=False)).status_code == 200
    assert (await chat.pin(world.alice, message)).status_code == 200
    assert (await chat.hide(world.carol, second)).status_code == 204
    assert (await chat.read(world.carol, 2)).status_code == 200
    assert (await chat.delete(world.alice, message)).status_code == 200
    assert await notices(db_env, world) == []


async def test_a_replayed_send_sends_nothing(db_env: DbEnv, world: World) -> None:
    chat = await open_chat(world)
    client_msg_id = new_id()
    assert (await chat.send(world.alice, "once", client_msg_id)).status_code == 201
    await clear_outbox(db_env)
    assert (await chat.send(world.alice, "once", client_msg_id)).status_code == 200
    assert await notices(db_env, world) == []


async def test_a_refused_send_sends_nothing(db_env: DbEnv, world: World) -> None:
    chat = await open_chat(world, ("alice", "carol"), status="cancelled")
    assert (await chat.send(world.alice)).status_code == 403
    assert await notices(db_env, world) == []


async def test_a_file_tells_who_sees_the_event(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await share(world.bob, world, event)
    assert await _take(db_env, world) == _told("event_files", event, "alice")
    await share(world.alice, world, event)
    assert await _take(db_env, world) == _told("event_files", event, "bob")


async def test_a_replayed_upload_a_refused_one_and_a_removal_send_nothing(
    db_env: DbEnv, world: World
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    upload_id = new_id()
    file = await share(world.bob, world, event, upload_id=upload_id)
    await clear_outbox(db_env)
    assert (await upload(world.bob, world, event, upload_id=upload_id)).status_code == 200
    assert (await upload(world.carol, world, event)).status_code == 404
    assert (await remove(world.bob, world, event, file["id"])).status_code == 204
    assert await notices(db_env, world) == []


async def test_a_user_without_a_subscription_gets_no_row(db_env: DbEnv, world: World) -> None:
    assert (await world.carol.delete("/v1/me/push/subscription")).status_code == 204
    chat = await open_chat(world)
    await chat.say(world.alice)
    await share(world.alice, world, chat.event)
    assert await notices(db_env, world) == []


async def test_a_failing_notice_never_fails_a_send_or_an_upload(
    db_env: DbEnv,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = text("SELECT 1 / 0 WHERE CAST(:id AS uuid) IS NOT NULL")
    monkeypatch.setattr(push_notices, "_CHAT_MESSAGE", broken)
    monkeypatch.setattr(push_notices, "_EVENT_FILE", broken)
    caplog.set_level(logging.WARNING, logger="opendong.push")
    chat: Chat = await open_chat(world)
    message = await chat.say(world.alice, "still stored")
    file = await share(world.alice, world, chat.event)
    assert await admin_query(
        db_env.admin_url, "SELECT count(*) FROM chat_messages WHERE id = :i", i=message["id"]
    ) == [(1,)]
    assert await admin_query(
        db_env.admin_url, "SELECT count(*) FROM event_files WHERE id = :i", i=file["id"]
    ) == [(1,)]
    assert await notices(db_env, world) == []
    messages = [r.getMessage() for r in caplog.records if r.name == "opendong.push"]
    assert len(messages) == 2
    for line in messages:
        assert line.startswith("could not queue a push notice (")
        assert message["id"] not in line and file["id"] not in line
