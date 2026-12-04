"""Messages, replay, history, changes, edit, delete and hide (ADR-0010), through the API as the
non-owner application role."""

import asyncio

from tests.chat_helpers import Chat, clean_chat, new_id, open_chat, world  # noqa: F401
from tests.events_helpers import World
from tests.groups_helpers import error


async def test_send_and_read_back(world: World) -> None:
    chat = await open_chat(world)
    r = await chat.send(world.alice, "  hello\r\nworld  ")
    assert r.status_code == 201
    m = r.json()
    assert (m["seq"], m["rev"], m["body"]) == (1, 1, "hello\nworld")
    assert m["sender"] == {"user_id": world.alice.id, "name": "Alice", "deleted": False}
    assert m["mentions"] == [] and m["reactions"] == [] and m["reply_to"] is None
    assert m["attachment"] is None and m["edited_at"] is None and m["deleted_at"] is None
    assert m["created_at"].endswith("Z")
    page = (await chat.page(world.carol)).json()
    assert [x["id"] for x in page["messages"]] == [m["id"]]
    assert page["has_more"] is False and page["rev"] == 1
    state = (await chat.state(world.carol)).json()
    assert (state["rev"], state["last_seq"], state["unread"], state["reaction_set"]) == (1, 1, 1, 1)
    assert state["can_post"] is True and state["can_moderate"] is False
    assert state["read_only_reason"] is None and state["pin"] is None


async def test_empty_conversation_before_the_first_message(world: World) -> None:
    chat = await open_chat(world)
    state = (await chat.state(world.alice)).json()
    assert (state["rev"], state["last_seq"], state["my_read_seq"], state["unread"]) == (0, 0, 0, 0)
    assert (await chat.page(world.alice)).json() == {"messages": [], "has_more": False, "rev": 0}
    changes = (await chat.changes(world.alice, 0)).json()
    assert changes["changes"] == [] and changes["rev"] == 0 and changes["next_rev"] == 0
    assert (await chat.read(world.alice, 5)).json() == {
        "my_read_seq": 0,
        "others_read_seq": 0,
        "unread": 0,
    }
    assert await world.alice.api.sql("SELECT count(*) FROM chat_conversations") == [(0,)]
    ghost = {"id": new_id()}
    assert error(await chat.delete(world.alice, ghost)) == (404, "not_found")
    assert (await world.alice.get(f"/v1/groups/{chat.group_id}/chats")).json() == []


async def test_body_rules(world: World) -> None:
    chat = await open_chat(world)
    bad = [
        "",
        "   ",
        "‌‍ ‌",
        "a\x00b",
        "tab\there",
        "bell\x07",
        "a b",
        "a‮b",
        "a‎b",
        "a﻿b",
        "؜",
        "x" * 4001,
    ]
    for body in bad:
        r = await chat.send(world.alice, body)
        assert error(r) == (400, "invalid_message"), repr(body[:10])
    # Persian with ZWNJ and an emoji: allowed, and NFC-normalized (e + combining acute).
    r = await chat.send(world.alice, "می‌آیی \U0001f389 é")
    assert r.status_code == 201
    assert r.json()["body"] == "می‌آیی \U0001f389 é"
    assert (await chat.send(world.alice, "x" * 4000)).status_code == 201
    # The error body never echoes the text.
    r = await chat.send(world.alice, "secret\x00text")
    assert "secret" not in r.text


async def test_idempotent_send(world: World) -> None:
    chat = await open_chat(world)
    cid = new_id()
    first = await chat.send(world.alice, "one", client_msg_id=cid)
    assert first.status_code == 201
    again = await chat.send(world.alice, "one", client_msg_id=cid)
    assert again.status_code == 200 and again.json() == first.json()
    assert error(await chat.send(world.alice, "two", client_msg_id=cid)) == (
        409,
        "client_msg_id_conflict",
    )
    assert (await chat.state(world.alice)).json()["last_seq"] == 1
    # Another sender may use the same client id.
    assert (await chat.send(world.carol, "one", client_msg_id=cid)).status_code == 201
    # After an edit nothing can be compared: 200 with the current state, whatever was sent.
    m = first.json()
    assert (await chat.edit(world.alice, m, "edited")).status_code == 200
    replay = await chat.send(world.alice, "anything", client_msg_id=cid)
    assert replay.status_code == 200 and replay.json()["body"] == "edited"
    # After a delete: the tombstone.
    await chat.delete(world.alice, m)
    replay = await chat.send(world.alice, "anything", client_msg_id=cid)
    assert replay.status_code == 200 and replay.json()["body"] is None
    assert replay.json()["deleted_by"] == "self"


async def test_replay_comes_before_the_posting_right(world: World) -> None:
    chat = await open_chat(world)
    cid = new_id()
    assert (await chat.send(world.alice, "kept", client_msg_id=cid)).status_code == 201
    assert (await world.alice.post(world.url(chat.event, "/cancel"))).status_code == 200
    # A new message is refused, the retry of the stored one still learns it was stored.
    assert error(await chat.send(world.alice, "new")) == (403, "chat_read_only")
    assert (await chat.send(world.alice, "kept", client_msg_id=cid)).status_code == 200
    assert error(await chat.send(world.alice, "other", client_msg_id=cid)) == (
        409,
        "client_msg_id_conflict",
    )


async def test_reply_rules(world: World) -> None:
    chat = await open_chat(world)
    original = await chat.say(world.alice, "what is missing?")
    r = await chat.send(world.carol, "bread", reply_to_id=original["id"])
    assert r.status_code == 201
    reply = r.json()
    assert reply["reply_to"] == {
        "message_id": original["id"],
        "seq": 1,
        "state": "visible",
        "sender": {"user_id": world.alice.id, "name": "Alice", "deleted": False},
        "excerpt": "what is missing?",
    }
    long_text = "y" * 200
    long = await chat.say(world.alice, long_text)
    quoted = await chat.say(world.carol, "re", reply_to_id=long["id"])
    assert quoted["reply_to"]["excerpt"] == "y" * 120
    # An unknown id, and one of another conversation, are 404.
    assert error(await chat.send(world.carol, "x", reply_to_id=new_id())) == (404, "not_found")
    other = await open_chat(world, ("alice", "carol"))
    foreign = await other.say(world.alice, "elsewhere")
    assert error(await chat.send(world.carol, "x", reply_to_id=foreign["id"])) == (
        404,
        "not_found",
    )
    # A hidden target is 404 for the one who hid it; a deleted one is 409.
    await chat.hide(world.carol, original)
    assert error(await chat.send(world.carol, "x", reply_to_id=original["id"])) == (
        404,
        "not_found",
    )
    await chat.delete(world.alice, long)
    assert error(await chat.send(world.carol, "x", reply_to_id=long["id"])) == (
        409,
        "message_deleted",
    )
    # The preview follows the target: deleted for others, hidden for the one who hid it.
    page = (await chat.page(world.alice)).json()["messages"]
    by_id = {m["id"]: m for m in page}
    assert by_id[reply["id"]]["reply_to"]["state"] == "visible"
    assert by_id[quoted["id"]]["reply_to"]["state"] == "deleted"
    assert by_id[quoted["id"]]["reply_to"]["excerpt"] is None
    page = (await chat.page(world.carol)).json()["messages"]
    hidden = next(m for m in page if m["id"] == reply["id"])
    assert hidden["reply_to"] == {
        "message_id": original["id"],
        "seq": 1,
        "state": "hidden",
        "sender": None,
        "excerpt": None,
    }


async def test_history_is_ascending_and_pages_backwards(world: World) -> None:
    chat = await open_chat(world)
    sent = [await chat.say(world.alice, f"m{i}") for i in range(1, 6)]
    page = (await chat.page(world.carol, "?limit=2")).json()
    assert [m["seq"] for m in page["messages"]] == [4, 5] and page["has_more"] is True
    page = (await chat.page(world.carol, "?limit=2&before_seq=4")).json()
    assert [m["seq"] for m in page["messages"]] == [2, 3] and page["has_more"] is True
    page = (await chat.page(world.carol, "?limit=2&before_seq=2")).json()
    assert [m["seq"] for m in page["messages"]] == [1] and page["has_more"] is False
    assert page["rev"] == 5
    await chat.delete(world.alice, sent[2])  # a tombstone stays in history
    page = (await chat.page(world.carol)).json()
    assert [m["seq"] for m in page["messages"]] == [1, 2, 3, 4, 5]
    assert page["messages"][2]["body"] is None
    for query in ("?limit=0", "?limit=101", "?before_seq=0"):
        assert (await chat.page(world.carol, query)).status_code == 422


async def test_changes_return_the_current_state_once(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "v1")  # rev 1
    await chat.edit(world.alice, m, "v2")  # rev 2
    await chat.react(world.carol, m, "heart")  # rev 3
    other = await chat.say(world.carol, "second")  # rev 4
    body = (await chat.changes(world.carol, 0)).json()
    assert [(c["type"], c["rev"]) for c in body["changes"]] == [("message", 3), ("message", 4)]
    assert body["changes"][0]["message"]["body"] == "v2"
    assert body["changes"][0]["message"]["reactions"][0]["reaction"] == "heart"
    assert (body["rev"], body["next_rev"], body["has_more"]) == (4, 4, False)
    # Paged: next_rev is the rev of the last item while has_more.
    first = (await chat.changes(world.carol, 0, "&limit=1")).json()
    assert first["has_more"] is True and first["next_rev"] == 3 and first["rev"] == 4
    second = (await chat.changes(world.carol, first["next_rev"], "&limit=1")).json()
    assert second["has_more"] is False and second["next_rev"] == 4
    assert second["changes"][0]["message"]["id"] == other["id"]
    # An after above the head: no changes, next_rev is the head.
    ahead = (await chat.changes(world.carol, 99)).json()
    assert ahead["changes"] == [] and ahead["rev"] == 4 and ahead["next_rev"] == 4
    assert ahead["my_read_seq"] == 0 and ahead["others_read_seq"] == 0
    assert (await chat.changes(world.carol, -1)).status_code == 422
    assert (await world.carol.get(chat.url("/changes"))).status_code == 422  # after is required


async def test_changes_after_an_offline_delete_return_the_tombstone(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "private words")
    head = (await chat.state(world.carol)).json()["rev"]
    await chat.delete(world.alice, m)
    body = (await chat.changes(world.carol, head)).json()
    (item,) = body["changes"]
    assert item["type"] == "message" and item["rev"] == 2
    tomb = item["message"]
    assert tomb["id"] == m["id"] and tomb["seq"] == 1 and tomb["rev"] == 2
    assert tomb["body"] is None and tomb["mentions"] == [] and tomb["reactions"] == []
    assert tomb["deleted_by"] == "self" and tomb["deleted_at"] is not None
    assert "private words" not in (await chat.changes(world.carol, 0)).text


async def test_edit(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "first")
    r = await chat.edit(world.alice, m, "second")
    assert r.status_code == 200
    e = r.json()
    assert e["body"] == "second" and e["rev"] == 2 and e["seq"] == 1 and e["edited_at"] is not None
    bodies = await world.alice.api.sql("SELECT body FROM chat_messages")
    assert bodies == [("second",)]  # the old text is not kept
    # No change: 200 and no new rev.
    same = await chat.edit(world.alice, m, "second")
    assert same.status_code == 200 and same.json()["rev"] == 2
    assert (await chat.state(world.alice)).json()["rev"] == 2
    # Only the sender, also not a moderator.
    assert error(await chat.edit(world.carol, m, "mine")) == (403, "not_message_editor")
    assert error(await chat.edit(world.alice, {"id": new_id()}, "x")) == (404, "not_found")
    assert error(await chat.edit(world.alice, m, " ")) == (400, "invalid_message")
    # The window is 48 hours by the database clock.
    old = await chat.say(world.alice, "old")
    await world.alice.api.sql(
        "UPDATE chat_messages SET created_at = now() - interval '49 hours' WHERE id = :i",
        i=old["id"],
    )
    assert error(await chat.edit(world.alice, old, "late")) == (409, "edit_window_closed")
    recent = await chat.say(world.alice, "recent")
    await world.alice.api.sql(
        "UPDATE chat_messages SET created_at = now() - interval '47 hours' WHERE id = :i",
        i=recent["id"],
    )
    assert (await chat.edit(world.alice, recent, "still fine")).status_code == 200
    # A deleted message cannot be edited.
    await chat.delete(world.alice, m)
    assert error(await chat.edit(world.alice, m, "again")) == (409, "message_deleted")


async def test_delete_for_everyone(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    mine = await chat.say(world.carol, "carol says")
    theirs = await chat.say(world.alice, "alice says")
    await chat.react(world.alice, mine, "fire")
    # Anyone else is refused; a moderator (organizer or group admin who sees the event) is not.
    assert error(await chat.delete(world.carol, theirs)) == (403, "not_admin")
    assert error(await chat.delete(world.alice, {"id": new_id()})) == (404, "not_found")
    r = await chat.delete(world.alice, mine)
    assert r.status_code == 200
    tomb = r.json()
    assert (tomb["body"], tomb["deleted_by"], tomb["reactions"], tomb["mentions"]) == (
        None,
        "moderator",
        [],
        [],
    )
    # Repeating answers 200 with the tombstone and takes no new rev.
    rev = (await chat.state(world.alice)).json()["rev"]
    again = await chat.delete(world.carol, mine)  # the sender may repeat it too
    assert again.status_code == 200 and again.json() == tomb
    assert (await chat.state(world.alice)).json()["rev"] == rev
    # The sender deletes at any time, an admin who attends moderates.
    r = await chat.delete(world.dan, theirs)
    assert r.status_code == 200 and r.json()["deleted_by"] == "moderator"
    # Nothing of the text is left in any table.
    bodies = await world.alice.api.sql("SELECT body FROM chat_messages")
    assert bodies == [(None,), (None,)]
    assert await world.alice.api.sql("SELECT count(*) FROM chat_reactions") == [(0,)]
    assert await world.alice.api.sql("SELECT count(*) FROM chat_mentions") == [(0,)]


async def test_delete_of_the_pinned_message_takes_two_revs(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "pin me")  # rev 1
    assert (await chat.pin(world.alice, m)).status_code == 200  # rev 2
    assert (await chat.state(world.carol)).json()["pin"]["message"]["id"] == m["id"]
    r = await chat.delete(world.alice, m)  # revs 3 and 4
    assert r.status_code == 200
    state = (await chat.state(world.carol)).json()
    assert state["rev"] == 4 and state["pin"] is None
    items = (await chat.changes(world.carol, 2)).json()["changes"]
    assert [(c["type"], c["rev"]) for c in items] == [("message", 3), ("pin", 4)]
    assert items[1]["pin"] is None


async def test_delete_for_me(world: World) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "for both")  # rev 1
    quote = await chat.say(world.alice, "quote", reply_to_id=m["id"])  # rev 2
    r = await chat.hide(world.carol, m)  # rev 3
    assert r.status_code == 204 and r.content == b""
    # Gone for Carol on every read, still there for Alice.
    assert [x["id"] for x in (await chat.page(world.carol)).json()["messages"]] == [quote["id"]]
    assert len((await chat.page(world.alice)).json()["messages"]) == 2
    assert (await chat.state(world.carol)).json()["unread"] == 1
    assert (await chat.state(world.alice)).json()["unread"] == 0
    changes = (await chat.changes(world.carol, 0)).json()["changes"]
    assert [(c["type"], c["rev"]) for c in changes] == [("message", 2), ("hidden", 3)]
    assert changes[1] == {"type": "hidden", "rev": 3, "message_id": m["id"], "seq": 1}
    assert changes[0]["message"]["reply_to"]["state"] == "hidden"
    # Alice never sees Carol's hide, only that the counter moved.
    alice = (await chat.changes(world.alice, 1)).json()
    assert [c["rev"] for c in alice["changes"]] == [2] and alice["rev"] == 3
    # Hiding twice, or a tombstone, changes nothing (no rev); edit, react, pin answer 404 for it.
    assert (await chat.hide(world.carol, m)).status_code == 204
    assert (await chat.state(world.carol)).json()["rev"] == 3
    assert error(await chat.react(world.carol, m, "joy")) == (404, "not_found")
    assert error(await chat.pin(world.alice, m | {"id": new_id()})) == (404, "not_found")
    assert error(await chat.edit(world.carol, m, "x")) == (404, "not_found")
    assert error(await chat.hide(world.carol, {"id": new_id()})) == (404, "not_found")
    gone = await chat.say(world.alice, "tomb")
    await chat.delete(world.alice, gone)
    rev = (await chat.state(world.carol)).json()["rev"]
    assert (await chat.hide(world.carol, gone)).status_code == 204
    assert (await chat.state(world.carol)).json()["rev"] == rev
    # Deleting for everyone still works for the one who hid it, and the message stays hidden.
    assert (await chat.delete(world.alice, m)).status_code == 200
    ids = [x["id"] for x in (await chat.page(world.carol)).json()["messages"]]
    assert m["id"] not in ids
    after = (await chat.changes(world.carol, 3)).json()["changes"]
    assert all(c.get("message", {}).get("id") != m["id"] for c in after)


async def test_concurrent_sends_leave_no_gap(world: World) -> None:
    chat = await open_chat(world)
    results = await asyncio.gather(
        *(chat.send(user, f"m{i}") for i, user in enumerate([world.alice, world.carol] * 6))
    )
    assert [r.status_code for r in results] == [201] * 12
    seqs = [r[0] for r in await world.alice.api.sql("SELECT seq FROM chat_messages ORDER BY seq")]
    revs = [r[0] for r in await world.alice.api.sql("SELECT rev FROM chat_messages ORDER BY rev")]
    assert seqs == list(range(1, 13)) and revs == list(range(1, 13))
    assert await world.alice.api.sql("SELECT rev, last_seq FROM chat_conversations") == [(12, 12)]


async def test_a_message_is_found_only_in_its_own_conversation(world: World) -> None:
    one = await open_chat(world)
    two = await open_chat(world)
    m = await one.say(world.alice, "here")
    for call in (
        two.edit(world.alice, m, "x"),
        two.delete(world.alice, m),
        two.hide(world.alice, m),
        two.react(world.alice, m, "heart"),
        two.react(world.alice, m, "heart", on=False),
        two.pin(world.alice, m),
    ):
        assert error(await call) == (404, "not_found")
    assert error(await two.send(world.alice, "x", reply_to_id=m["id"])) == (404, "not_found")
    assert (await two.page(world.alice)).json()["messages"] == []
