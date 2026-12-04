"""Who may read and who may write (ADR-0010, "Conversations and access"): the 404 of visibility,
read-only events, a bearer who does not attend, and unauthenticated calls."""

import httpx

from tests.chat_helpers import Chat, clean_chat, new_id, open_chat, world  # noqa: F401
from tests.events_helpers import World
from tests.groups_helpers import UNKNOWN, User, error

NOT_FOUND = (404, "not_found")


async def _every_route(chat: Chat, user: User, message: dict) -> list[httpx.Response]:
    """One call of every operation of the contract that names a conversation."""
    return [
        await chat.state(user),
        await chat.page(user),
        await chat.changes(user, 0),
        await chat.members(user),
        await chat.send(user, "hello"),
        await chat.edit(user, message, "edited"),
        await chat.delete(user, message),
        await chat.hide(user, message),
        await chat.react(user, message, "heart"),
        await chat.react(user, message, "heart", on=False),
        await chat.pin(user, message),
        await chat.pin(user, None),
        await chat.read(user, 1),
        await chat.page(user, "?before_seq=5"),
    ]


async def test_a_member_who_cannot_see_the_event_gets_404_everywhere(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    message = await chat.say(world.alice, "private")
    assert (await chat.state(world.alice)).status_code == 200
    # Bob is a member and Dan an admin of the group, but neither sees the event.
    for user in (world.bob, world.dan):
        for r in await _every_route(chat, user, message):
            assert error(r) == NOT_FOUND, r.request.url
            assert r.json() == {"error": "not_found"}
    # The same body as an unknown event, an unknown kind and an unknown group.
    ghost = Chat(world, {"id": new_id()})
    assert (await ghost.state(world.alice)).json() == {"error": "not_found"}
    bad_kind = f"/v1/groups/{chat.group_id}/chats/topic/{chat.event['id']}"
    assert (await world.alice.get(bad_kind)).json() == {"error": "not_found"}
    nowhere = f"/v1/groups/{UNKNOWN}/chats/event/{chat.event['id']}"
    assert (await world.alice.get(nowhere)).json() == {"error": "not_found"}
    # Nothing leaked into the log of changes: Bob's attempts changed nothing.
    assert (await chat.state(world.alice)).json()["rev"] == 1


async def test_a_user_of_another_group_gets_404_with_either_group_id(world: World) -> None:
    chat = await open_chat(world)
    message = await chat.say(world.alice, "private")
    for group_id in (world.group["id"], world.other["id"]):
        probe = f"/v1/groups/{group_id}/chats/event/{chat.event['id']}"
        assert error(await world.eve.get(probe)) == NOT_FOUND
        assert error(await world.eve.get(probe + "/messages")) == NOT_FOUND
        assert error(await world.eve.get(probe + "/changes?after=0")) == NOT_FOUND
        body = {"client_msg_id": new_id(), "body": "hi"}
        assert error(await world.eve.post(probe + "/messages", body)) == NOT_FOUND
        assert error(await world.eve.delete(probe + f"/messages/{message['id']}")) == NOT_FOUND
    # Her own group has no such conversation either.
    own = f"/v1/groups/{world.other['id']}/chats"
    assert (await world.eve.get(own)).json() == []


async def test_a_draft_is_read_only(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol"), status="draft")
    state = (await chat.state(world.alice)).json()
    assert (state["can_post"], state["can_moderate"], state["read_only_reason"]) == (
        False,
        True,
        "draft",
    )
    assert error(await chat.send(world.alice, "too early")) == (403, "chat_read_only")
    # An attendee does not see a draft at all.
    assert error(await chat.state(world.carol)) == NOT_FOUND
    assert error(await chat.send(world.carol, "x")) == NOT_FOUND
    assert await world.alice.api.sql("SELECT count(*) FROM chat_conversations") == [(0,)]


async def test_a_cancelled_event_is_read_only_but_deletes_hides_and_reads(world: World) -> None:
    chat = await open_chat(world)
    mine = await chat.say(world.alice, "mine")
    theirs = await chat.say(world.carol, "theirs")
    spare = await chat.say(world.alice, "spare")
    await chat.pin(world.alice, mine)
    assert (await world.alice.post(world.url(chat.event, "/cancel"))).status_code == 200
    state = (await chat.state(world.carol)).json()
    assert (state["can_post"], state["read_only_reason"]) == (False, "cancelled")
    assert state["pin"]["message"]["id"] == mine["id"]  # it stays readable
    refused = [
        await chat.send(world.carol, "late"),
        await chat.edit(world.carol, theirs, "late"),
        await chat.react(world.carol, theirs, "heart"),
        await chat.react(world.carol, theirs, "heart", on=False),
        await chat.pin(world.alice, theirs),
        await chat.pin(world.alice, None),
    ]
    assert [error(r) for r in refused] == [(403, "chat_read_only")] * 6
    # Deleting for everyone, for me, and marking read stay possible.
    assert (await chat.delete(world.carol, theirs)).status_code == 200
    assert (await chat.hide(world.carol, spare)).status_code == 204
    assert (await chat.read(world.carol, 3)).status_code == 200
    assert (await chat.delete(world.alice, mine)).status_code == 200  # the pin goes with it
    assert (await chat.state(world.carol)).json()["pin"] is None


async def test_a_finalized_event_stays_writable(world: World) -> None:
    chat = await open_chat(world, ("alice",), status="finalized")
    state = (await chat.state(world.alice)).json()
    assert state["can_post"] is True and state["read_only_reason"] is None
    assert (await chat.send(world.alice, "after the event")).status_code == 201


async def test_a_bearer_who_does_not_attend_has_full_access(world: World) -> None:
    # Bob pays for his child, who attends; he does not attend himself.
    chat = await open_chat(world, ("alice", "child"))
    state = (await chat.state(world.bob)).json()
    assert state["can_post"] is True and state["can_moderate"] is False
    m = await chat.say(world.bob, "I am only paying")
    assert (await chat.edit(world.bob, m, "I am paying")).status_code == 200
    assert (await chat.react(world.bob, m, "heart")).status_code == 200
    other = await chat.say(world.alice, "welcome")
    assert (await chat.react(world.bob, other, "clap")).status_code == 200
    assert (await chat.read(world.bob, 2)).status_code == 200
    members = {x["user_id"]: x for x in (await chat.members(world.alice)).json()}
    assert members[world.bob.id]["can_post"] is True
    # And he reads the earlier history.
    assert len((await chat.page(world.bob)).json()["messages"]) == 2
    # Dan, an admin without a stake in the event, still does not see it.
    assert error(await chat.state(world.dan)) == NOT_FOUND


async def test_a_group_admin_who_attends_moderates(world: World) -> None:
    chat = await open_chat(world, ("alice", "dan", "carol"))
    assert (await chat.state(world.dan)).json()["can_moderate"] is True
    assert (await chat.state(world.alice)).json()["can_moderate"] is True
    assert (await chat.state(world.carol)).json()["can_moderate"] is False
    m = await chat.say(world.carol, "pin this")
    assert (await chat.pin(world.dan, m)).status_code == 200


async def test_unauthenticated_calls_are_401(world: World) -> None:
    chat = await open_chat(world)
    message = await chat.say(world.alice, "x")
    client = world.alice.api.client
    base = chat.base
    calls = [
        ("GET", f"/v1/groups/{chat.group_id}/chats", None),
        ("GET", base, None),
        ("GET", base + "/messages", None),
        ("POST", base + "/messages", {"client_msg_id": new_id(), "body": "x"}),
        ("PATCH", base + f"/messages/{message['id']}", {"body": "x", "mentions": []}),
        ("DELETE", base + f"/messages/{message['id']}", None),
        ("PUT", base + f"/messages/{message['id']}/hidden", None),
        ("PUT", base + f"/messages/{message['id']}/reactions/heart", None),
        ("DELETE", base + f"/messages/{message['id']}/reactions/heart", None),
        ("PUT", base + "/pin", {"message_id": message["id"]}),
        ("DELETE", base + "/pin", None),
        ("PUT", base + "/read", {"last_read_seq": 1}),
        ("GET", base + "/changes?after=0", None),
        ("GET", base + "/members", None),
    ]
    for method, path, body in calls:
        kwargs = {} if body is None else {"json": body}
        r = await client.request(method, path, **kwargs)
        assert error(r) == (401, "unauthenticated"), (method, path)
    bad = await client.get(base, headers={"Authorization": "Bearer nonsense"})
    assert bad.status_code == 401
