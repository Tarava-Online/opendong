"""Mentions, reactions, pins, read state, members, the conversation list and rate limits
(ADR-0010)."""

from tests.chat_helpers import Chat, clean_chat, new_id, open_chat, world  # noqa: F401
from tests.events_helpers import World
from tests.groups_helpers import error

PERSIAN = "حتماً \U0001f389 @علی می‌آیی؟"


async def test_mentions_are_stored_and_returned(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "@Carol hi", mentions=[chat.mention(world.carol, 0, 6)])
    assert m["mentions"] == [{"user_id": world.carol.id, "offset": 0, "length": 6}]
    # The Persian example of the ADR: code points, not UTF-16 units.
    p = await chat.say(world.alice, PERSIAN, mentions=[chat.mention(world.carol, 8, 4)])
    assert p["body"] == PERSIAN and p["mentions"][0]["offset"] == 8
    # The ranges are mapped to the stored body: trimmed white space and CRLF.
    t = await chat.say(world.alice, " @Carol hi ", mentions=[chat.mention(world.carol, 1, 6)])
    assert t["body"] == "@Carol hi" and t["mentions"][0]["offset"] == 0
    n = await chat.say(world.alice, "a\r\n@Carol", mentions=[chat.mention(world.carol, 3, 6)])
    assert n["body"] == "a\n@Carol" and n["mentions"][0]["offset"] == 2
    two = await chat.say(
        world.alice,
        "@Carol and @Alice",
        mentions=[chat.mention(world.carol, 0, 6), chat.mention(world.alice, 11, 6)],
    )
    assert [x["offset"] for x in two["mentions"]] == [0, 11]


async def test_mention_refusals(world: World) -> None:
    chat = await open_chat(world)
    carol = world.carol

    async def refused(body: str, mentions: list) -> None:
        r = await chat.send(world.alice, body, mentions=mentions)
        assert error(r) == (400, "invalid_mention"), (body, mentions)

    await refused("@Carol", [chat.mention(world.bob, 0, 6)])  # cannot see the event
    await refused("@Carol", [{"user_id": new_id(), "offset": 0, "length": 6}])  # unknown
    await refused("hi Carol", [chat.mention(carol, 3, 5)])  # does not start with @
    await refused("@Carol @Carol", [chat.mention(carol, 7, 6), chat.mention(carol, 0, 6)])  # order
    await refused("@Carol", [chat.mention(carol, 0, 6), chat.mention(carol, 3, 3)])  # overlap
    await refused("@Carol", [chat.mention(carol, 0, 7)])  # past the end
    await refused("@é", [chat.mention(carol, 0, 2)])  # boundary inside a composition
    await refused("@a\r\nb", [chat.mention(carol, 0, 3)])  # boundary inside a CRLF
    await refused("@Carol  ", [chat.mention(carol, 0, 8)])  # into trimmed white space
    # 21 ranges and a one character range are refused by the schema.
    many = [chat.mention(carol, 0, 6)] * 21
    r = await chat.send(world.alice, "@Carol", mentions=many)
    assert r.status_code == 422
    r = await chat.send(world.alice, "@", mentions=[chat.mention(carol, 0, 1)])
    assert r.status_code == 422
    assert (await chat.state(world.alice)).json()["last_seq"] == 0


async def test_edit_changes_mentions_and_keeps_old_ones_without_access(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    m = await chat.say(world.alice, "@Carol hi", mentions=[chat.mention(world.carol, 0, 6)])
    r = await chat.edit(world.alice, m, "@Dan hi", [chat.mention(world.dan, 0, 4)])
    assert r.status_code == 200 and r.json()["mentions"][0]["user_id"] == world.dan.id
    r = await chat.edit(world.alice, m, "@Carol hi", [chat.mention(world.carol, 0, 6)])
    assert r.status_code == 200
    # Carol loses access to the event. The mention she already has may stay, a new one may not.
    await world.alice.api.sql(
        "DELETE FROM event_attendees WHERE event_id = :e AND person_id = :p",
        e=chat.event["id"],
        p=world.pid["carol"],
    )
    kept = await chat.edit(world.alice, m, "@Carol hi!", [chat.mention(world.carol, 0, 6)])
    assert kept.status_code == 200 and kept.json()["body"] == "@Carol hi!"
    fresh = await chat.say(world.alice, "plain")
    r = await chat.edit(world.alice, fresh, "@Carol", [chat.mention(world.carol, 0, 6)])
    assert error(r) == (400, "invalid_mention")


async def test_reactions(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "react to me")
    assert (await chat.react(world.carol, m, "fire")).status_code == 200
    r = await chat.react(world.carol, m, "heart")
    assert r.status_code == 200
    await chat.react(world.alice, m, "heart")
    got = (await chat.page(world.alice)).json()["messages"][0]
    # In the order of the reaction set, not of the time.
    assert [x["reaction"] for x in got["reactions"]] == ["heart", "fire"]
    heart = got["reactions"][0]
    assert heart["count"] == 2 and set(heart["user_ids"]) == {world.alice.id, world.carol.id}
    # Present: 200 and no new rev. Absent removal: 200 and no new rev.
    rev = (await chat.state(world.alice)).json()["rev"]
    assert (await chat.react(world.carol, m, "heart")).status_code == 200
    assert (await chat.react(world.carol, m, "pray", on=False)).status_code == 200
    assert (await chat.state(world.alice)).json()["rev"] == rev
    # At most three keys per user and message.
    assert (await chat.react(world.carol, m, "clap")).status_code == 200
    assert error(await chat.react(world.carol, m, "joy")) == (409, "limit_reached")
    assert (await chat.react(world.carol, m, "clap", on=False)).status_code == 200
    assert (await chat.react(world.carol, m, "joy")).status_code == 200
    # An unknown key is 400 (an input rule, before the message is looked up); an unknown message
    # with a good key is 404.
    assert error(await chat.react(world.carol, m, "poop")) == (400, "invalid_reaction")
    assert error(await chat.react(world.carol, {"id": new_id()}, "fire")) == (404, "not_found")
    assert (await chat.react(world.carol, m, "heart", on=False)).status_code == 200
    # Every key of the set works, one message each.
    keys = "thumbs_up thumbs_down heart joy wow sad angry party pray clap fire check".split()
    other = await chat.say(world.alice, "all of them")
    for key in keys:
        await chat.react(world.alice, other, key, on=True)
        await chat.react(world.alice, other, key, on=False)
    # A tombstone refuses both directions.
    await chat.delete(world.alice, m)
    assert error(await chat.react(world.carol, m, "fire")) == (409, "message_deleted")
    assert error(await chat.react(world.carol, m, "fire", on=False)) == (409, "message_deleted")
    assert await world.alice.api.sql("SELECT count(*) FROM chat_reactions") == [(0,)]


async def test_pin(world: World) -> None:
    chat = await open_chat(world)
    one = await chat.say(world.alice, "one")
    two = await chat.say(world.alice, "two")
    # Only a moderator: the organizer or a group admin who sees the event.
    assert error(await chat.pin(world.carol, one)) == (403, "not_admin")
    assert error(await chat.pin(world.carol, None)) == (403, "not_admin")
    r = await chat.pin(world.alice, one)
    assert r.status_code == 200
    pin = r.json()["pin"]
    assert pin["message"]["id"] == one["id"] and pin["pinned_by_user_id"] == world.alice.id
    assert pin["pinned_at"].endswith("Z")
    assert error(await chat.pin(world.alice, one)) == (409, "already_pinned")
    # Pinning another message replaces the pin; the pin is one change.
    state = (await chat.pin(world.alice, two)).json()
    assert state["pin"]["message"]["id"] == two["id"] and state["rev"] == 4
    items = (await chat.changes(world.carol, 2)).json()["changes"]
    assert [(c["type"], c["rev"]) for c in items] == [("pin", 4)]
    assert items[0]["pin"]["message"]["id"] == two["id"]
    # Unpinning twice: the second changes nothing.
    assert (await chat.pin(world.alice, None)).json()["pin"] is None
    rev = (await chat.state(world.alice)).json()["rev"]
    assert (await chat.pin(world.alice, None)).json()["rev"] == rev
    items = (await chat.changes(world.carol, 4)).json()["changes"]
    assert [(c["type"], c["pin"]) for c in items] == [("pin", None)]
    # A tombstone cannot be pinned; an unknown message is 404.
    await chat.delete(world.alice, one)
    assert error(await chat.pin(world.alice, one)) == (409, "message_deleted")
    assert error(await chat.pin(world.alice, {"id": new_id()})) == (404, "not_found")


async def test_a_hidden_pin_shows_as_no_pin(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "pinned")
    await chat.pin(world.alice, m)
    await chat.hide(world.carol, m)
    assert (await chat.state(world.carol)).json()["pin"] is None
    assert (await chat.state(world.alice)).json()["pin"]["message"]["id"] == m["id"]
    items = (await chat.changes(world.carol, 0)).json()["changes"]
    assert [c["type"] for c in items] == ["pin", "hidden"] and items[0]["pin"] is None


async def test_read_state_and_ticks(world: World) -> None:
    chat = await open_chat(world)
    for i in range(3):
        await chat.say(world.alice, f"a{i}")
    await chat.say(world.carol, "c0")  # seq 4
    assert (await chat.state(world.carol)).json()["unread"] == 3
    assert (await chat.state(world.alice)).json()["unread"] == 1
    r = await chat.read(world.carol, 2)
    assert r.json() == {"my_read_seq": 2, "others_read_seq": 0, "unread": 1}
    assert (await chat.state(world.alice)).json()["others_read_seq"] == 2
    # It only grows, and is capped at the last seq.
    assert (await chat.read(world.carol, 1)).json()["my_read_seq"] == 2
    assert (await chat.read(world.carol, 99)).json() == {
        "my_read_seq": 4,
        "others_read_seq": 0,
        "unread": 0,
    }
    changes = (await chat.changes(world.alice, 0)).json()
    assert (changes["my_read_seq"], changes["others_read_seq"]) == (0, 4)
    # Sending does not move it; reading takes no rev.
    rev = (await chat.state(world.alice)).json()["rev"]
    assert (await chat.read(world.alice, 4)).json()["others_read_seq"] == 4
    assert (await chat.state(world.alice)).json()["rev"] == rev
    # Deleted and hidden messages are not unread.
    a = await chat.say(world.alice, "a3")
    b = await chat.say(world.alice, "a4")
    c = await chat.say(world.alice, "a5")
    await chat.delete(world.alice, a)
    await chat.hide(world.carol, b)
    assert (await chat.state(world.carol)).json()["unread"] == 1
    assert c["seq"] == 7
    refused = await world.carol.call("PUT", chat.url("/read"), {"last_read_seq": -1})
    assert refused.status_code == 422


async def test_members_are_the_readers_ordered_by_id(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol", "child"))
    members = (await chat.members(world.carol)).json()
    ids = [m["user_id"] for m in members]
    assert ids == sorted(ids)
    # Alice (organizer), Carol (attends) and Bob (the bearer of the child) read; Dan does not.
    assert set(ids) == {world.alice.id, world.carol.id, world.bob.id}
    assert all(m["can_post"] is True for m in members)
    assert {m["name"] for m in members} == {"Alice", "Carol", "Bob"}


async def test_the_conversation_list(world: World) -> None:
    first = await open_chat(world)
    second = await open_chat(world, ("alice", "child"))
    hidden_for_bob = await open_chat(world, ("alice", "carol"))
    await first.say(world.alice, "old")
    await hidden_for_bob.say(world.alice, "not for bob")
    last = await second.say(world.alice, "newest")
    listing = (await world.carol.get(f"/v1/groups/{first.group_id}/chats")).json()
    # Carol attends the first and the third, not the second; newest message first.
    assert [c["subject_id"] for c in listing] == [
        hidden_for_bob.event["id"],
        first.event["id"],
    ]
    assert listing[0]["unread"] == 1 and listing[0]["last_message"]["body"] == "not for bob"
    assert listing[0]["kind"] == "event" and listing[0]["last_seq"] == 1 and listing[0]["rev"] == 1
    bob = (await world.bob.get(f"/v1/groups/{first.group_id}/chats")).json()
    assert [c["subject_id"] for c in bob] == [second.event["id"]]
    assert bob[0]["last_message"]["id"] == last["id"]
    # Hiding the newest message shows the one before it, or none.
    await second.hide(world.bob, last)
    bob = (await world.bob.get(f"/v1/groups/{first.group_id}/chats")).json()
    assert bob[0]["last_message"] is None and bob[0]["unread"] == 0
    # Another group sees nothing of it; its own list is empty.
    assert (await world.eve.get(f"/v1/groups/{first.group_id}/chats")).status_code == 404
    assert (await world.eve.get(f"/v1/groups/{world.other['id']}/chats")).json() == []


async def test_rate_limits(world: World) -> None:
    chat = await open_chat(world)
    # Send: 30 per minute per user and conversation, replays and refusals count.
    for _ in range(30):
        assert (await chat.send(world.alice, "x")).status_code == 201
    r = await chat.send(world.alice, "x")
    assert error(r) == (429, "rate_limited") and int(r.headers["Retry-After"]) >= 1
    assert (await chat.send(world.carol, "x")).status_code == 201  # another user, own bucket
    other = await open_chat(world)
    assert (await other.send(world.alice, "x")).status_code == 201  # another conversation
    # The shared bucket of the other writes: 60 per minute. A repeated hide changes nothing but
    # still counts.
    m = await chat.say(world.carol, "target")
    for _ in range(60):
        assert (await chat.hide(world.carol, m)).status_code == 204
    assert error(await chat.hide(world.carol, m)) == (429, "rate_limited")
    # Reads of the state, messages and changes share 240 per minute.
    for _ in range(240):
        assert (await chat.state(world.alice)).status_code == 200
    assert error(await chat.page(world.alice)) == (429, "rate_limited")
    # Marking read: 120 per minute.
    for _ in range(120):
        assert (await chat.read(world.alice, 1)).status_code == 200
    assert error(await chat.read(world.alice, 1)) == (429, "rate_limited")
    # The list: 60 per minute per user.
    url = f"/v1/groups/{chat.group_id}/chats"
    for _ in range(60):
        assert (await world.alice.get(url)).status_code == 200
    assert error(await world.alice.get(url)) == (429, "rate_limited")


async def test_the_limit_counts_after_visibility(world: World) -> None:
    chat = await open_chat(world)
    # Bob cannot see the event: every call is the same 404, never a 429.
    for _ in range(35):
        assert error(await chat.send(world.bob, "x")) == (404, "not_found")
