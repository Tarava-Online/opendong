"""Account deletion and the export (ADR-0010, "Account deletion"): messages stay with the name the
account had, its id appears on the wire only in ``sender_deleted``, and its reads and hides go in
the same transaction."""

import asyncio
import uuid

import pytest
from sqlalchemy.exc import DBAPIError

from tests.chat_helpers import Chat, clean_chat, ids_in, new_id, open_chat, world  # noqa: F401
from tests.conftest import _admin_run, admin_query
from tests.events_helpers import World
from tests.groups_helpers import User, Users, error


async def _former(world: World, user: User) -> list[tuple]:
    return await admin_query(
        world.alice.api.db_env.admin_url,
        "SELECT name, rev FROM chat_former_senders WHERE user_id = :u ORDER BY rev",
        u=user.id,
    )


async def _newcomer(world: World, name: str) -> User:
    """A fifth member of group A with a person id of its own."""
    users = Users(world.alice.api)
    users.count = 200 + len(world.pid)
    user = await users.new(name)
    world.pid[name.lower()] = (await user.join(world.alice, world.group))["my_person_id"]
    return user


async def test_a_deleted_account_keeps_its_messages_with_its_name(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    c1 = await chat.say(world.carol, "from carol")
    a1 = await chat.say(world.alice, "@Carol hello", mentions=[chat.mention(world.carol, 0, 6)])
    await chat.react(world.carol, a1, "heart")
    await chat.react(world.alice, a1, "heart")
    await chat.read(world.carol, 2)
    await chat.hide(world.carol, a1)
    head = (await chat.state(world.alice)).json()["rev"]
    r = await world.carol.delete_account(confirm_balance=True)
    assert r.status_code == 204, r.text

    page = (await chat.page(world.alice)).json()["messages"]
    by_id = {m["id"]: m for m in page}
    assert by_id[c1["id"]]["sender"] == {"user_id": None, "name": "Carol", "deleted": True}
    assert by_id[c1["id"]]["body"] == "from carol"
    assert by_id[a1["id"]]["mentions"] == [{"user_id": None, "offset": 0, "length": 6}]
    (heart,) = by_id[a1["id"]]["reactions"]
    assert heart["count"] == 2 and heart["user_ids"] == [world.alice.id]
    assert (await chat.state(world.alice)).json()["others_read_seq"] == 0  # her reads went

    # The id is on the wire only in sender_deleted, which carries the name for a sender.
    changes = (await chat.changes(world.alice, head)).json()
    (item,) = changes["changes"]
    assert item["type"] == "sender_deleted" and item["rev"] == head + 1
    assert item["user_id"] == world.carol.id and item["name"] == "Carol"
    documents = [
        page,
        (await chat.state(world.alice)).json(),
        (await chat.members(world.alice)).json(),
    ]
    documents.append((await chat.changes(world.alice, 0)).json()["changes"][:-1])
    for document in documents:
        assert world.carol.id not in ids_in(document)

    # Nobody can reply to her, react to her message or mention her account.
    assert error(await chat.send(world.alice, "re", reply_to_id=c1["id"])) == (
        409,
        "sender_deleted",
    )
    assert error(await chat.react(world.alice, c1, "joy")) == (409, "sender_deleted")
    r = await chat.send(world.alice, "@Carol", mentions=[chat.mention(world.carol, 0, 6)])
    assert error(r) == (409, "sender_deleted")
    r = await chat.edit(world.alice, a1, "@Carol again", [chat.mention(world.carol, 0, 6)])
    assert r.status_code == 200  # a mention the message already has may stay
    # Moderators can still delete her message; removing a reaction stays allowed.
    assert (await chat.delete(world.alice, c1)).status_code == 200
    assert (await chat.react(world.alice, a1, "heart", on=False)).status_code == 200
    # The database: one former-sender row, with the name, in the one conversation.
    assert await _former(world, world.carol) == [("Carol", head + 1)]
    assert await admin_query(
        world.alice.api.db_env.admin_url,
        "SELECT count(*) FROM chat_reads WHERE user_id = :u",
        u=world.carol.id,
    ) == [(0,)]
    assert await admin_query(
        world.alice.api.db_env.admin_url,
        "SELECT count(*) FROM chat_hidden WHERE user_id = :u",
        u=world.carol.id,
    ) == [(0,)]


async def test_an_account_that_only_reacted_leaves_a_row_without_a_name(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    m = await chat.say(world.alice, "hello")
    await chat.react(world.carol, m, "fire")
    head = (await chat.state(world.alice)).json()["rev"]
    assert (await world.carol.delete_account(confirm_balance=True)).status_code == 204
    item = (await chat.changes(world.alice, head)).json()["changes"][-1]
    assert item["type"] == "sender_deleted" and item["name"] is None
    assert item["user_id"] == world.carol.id
    assert await _former(world, world.carol) == [(None, head + 1)]
    (reaction,) = (await chat.page(world.alice)).json()["messages"][0]["reactions"]
    assert reaction["count"] == 1 and reaction["user_ids"] == []


async def test_a_reader_who_sent_nothing_loses_reads_and_hides(world: World) -> None:
    newcomer = await _newcomer(world, "Newbie")
    chat = await open_chat(world, ("alice", "newbie"))
    m = await chat.say(world.alice, "one")
    await chat.say(world.alice, "two")
    await chat.read(newcomer, 2)
    await chat.hide(newcomer, m)
    assert (await newcomer.delete_account(confirm_balance=True)).status_code == 204
    url = world.alice.api.db_env.admin_url
    rows = await admin_query(
        url,
        "SELECT (SELECT count(*) FROM chat_reads WHERE user_id = :u), "
        "(SELECT count(*) FROM chat_hidden WHERE user_id = :u), "
        "(SELECT count(*) FROM chat_former_senders WHERE user_id = :u)",
        u=newcomer.id,
    )
    assert rows == [(0, 0, 0)]
    # Mentioning an account that never sent anything here is invalid_mention, not sender_deleted.
    r = await chat.send(world.alice, "@Newbie", mentions=[chat.mention(newcomer, 0, 7)])
    assert error(r) == (400, "invalid_mention")


async def test_a_pin_of_a_deleted_account_has_no_id(world: World) -> None:
    chat = await open_chat(world, ("alice", "dan"))
    m = await chat.say(world.alice, "pinned by dan")
    await chat.pin(world.dan, m)
    head = (await chat.state(world.alice)).json()["rev"]
    assert (await world.dan.delete_account(confirm_balance=True)).status_code == 204
    pin = (await chat.state(world.alice)).json()["pin"]
    assert pin["message"]["id"] == m["id"] and pin["pinned_by_user_id"] is None
    item = (await chat.changes(world.alice, head)).json()["changes"][-1]
    assert item["type"] == "sender_deleted" and item["user_id"] == world.dan.id
    assert item["name"] is None
    assert await admin_query(
        world.alice.api.db_env.admin_url,
        "SELECT pinned_by_user_id FROM chat_conversations",
    ) == [(None,)]


async def test_deletion_racing_writes_leaves_nothing_without_its_row(world: World) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    seed = await chat.say(world.alice, "seed")
    results = await asyncio.gather(
        world.carol.delete_account(confirm_balance=True),
        chat.send(world.carol, "racing one"),
        chat.send(world.carol, "racing two"),
        chat.read(world.carol, 1),
        chat.react(world.carol, seed, "heart"),
        chat.send(world.alice, "@Carol", mentions=[chat.mention(world.carol, 0, 6)]),
        chat.send(world.dan, "@Carol", mentions=[chat.mention(world.carol, 0, 6)]),
        return_exceptions=True,
    )
    assert not any(isinstance(r, Exception) for r in results)
    url = world.alice.api.db_env.admin_url
    me = world.carol.id
    problems = {
        "messages without a named row": "SELECT count(*) FROM chat_messages m "
        "WHERE m.sender_user_id = :u AND NOT EXISTS (SELECT 1 FROM chat_former_senders f "
        "WHERE f.conversation_id = m.conversation_id AND f.user_id = :u AND f.name = 'Carol')",
        "reactions without a row": "SELECT count(*) FROM chat_reactions x "
        "JOIN chat_messages m ON m.id = x.message_id WHERE x.user_id = :u "
        "AND NOT EXISTS (SELECT 1 FROM chat_former_senders f "
        "WHERE f.conversation_id = m.conversation_id AND f.user_id = :u)",
        "mentions without a row": "SELECT count(*) FROM chat_mentions x "
        "JOIN chat_messages m ON m.id = x.message_id WHERE x.user_id = :u "
        "AND NOT EXISTS (SELECT 1 FROM chat_former_senders f "
        "WHERE f.conversation_id = m.conversation_id AND f.user_id = :u)",
        "read positions": "SELECT count(*) FROM chat_reads WHERE user_id = :u",
        "hides": "SELECT count(*) FROM chat_hidden WHERE user_id = :u",
    }
    for label, sql in problems.items():
        assert await admin_query(url, sql, u=me) == [(0,)], label
    # The counter has no gap and no collision, whatever the order was.
    revs = await admin_query(
        url,
        "SELECT rev FROM (SELECT rev FROM chat_messages UNION ALL SELECT rev FROM "
        "chat_former_senders) t ORDER BY rev",
    )
    assert [r[0] for r in revs][-1] <= (await chat.state(world.alice)).json()["rev"]
    assert len({r[0] for r in revs}) == len(revs)


async def test_the_name_is_taken_from_the_deletion_statement(world: World) -> None:
    chat = await open_chat(world)
    await chat.say(world.carol, "mine")
    url = world.alice.api.db_env.admin_url
    # What ProfileService does: erase the personal columns and set deleted_at in one UPDATE.
    await admin_query(
        url,
        "UPDATE users SET phone_e164 = NULL, password_hash = NULL, display_name = NULL, "
        "email = NULL, email_verified_at = NULL, pending_email = NULL, avatar_key = NULL, "
        "payment_card = NULL, iban = NULL, deleted_at = now(), updated_at = now() "
        "WHERE id = :u",
        u=world.carol.id,
    )
    assert await _former(world, world.carol) == [("Carol", 2)]  # her message took rev 1


async def test_a_name_cleared_in_an_earlier_statement_makes_the_deletion_fail(
    world: World,
) -> None:
    chat = await open_chat(world)
    await chat.say(world.carol, "mine")
    url = world.alice.api.db_env.admin_url
    # A later change that cleared the name first would leave a sender without a name. The trigger
    # (or the check of the users table) refuses it, and nothing is deleted.
    me = uuid.UUID(world.carol.id)  # a UUID cannot carry SQL
    with pytest.raises(DBAPIError):
        await _admin_run(
            url,
            [
                f"UPDATE users SET display_name = NULL WHERE id = '{me}'",  # noqa: S608
                f"UPDATE users SET deleted_at = now() WHERE id = '{me}'",  # noqa: S608
            ],
        )
    assert await admin_query(
        url, "SELECT deleted_at IS NULL FROM users WHERE id = :u", u=world.carol.id
    ) == [(True,)]
    assert await _former(world, world.carol) == []


async def test_the_export_holds_the_callers_own_messages(world: World) -> None:
    chat = await open_chat(world)
    kept = await chat.say(world.carol, "keep this")
    gone = await chat.say(world.carol, "delete this")
    await chat.say(world.alice, "not hers")
    await chat.edit(world.carol, kept, "kept and edited")
    await chat.delete(world.carol, gone)
    r = await world.carol.get("/v1/me/export")
    assert r.status_code == 200
    rows = r.json()["chat_messages"]
    assert [x["body"] for x in rows] == ["kept and edited", None]
    first = rows[0]
    assert set(first) == {
        "group_id",
        "kind",
        "subject_id",
        "body",
        "created_at",
        "edited_at",
        "deleted_at",
    }
    assert first["group_id"] == world.group["id"] and first["kind"] == "event"
    assert first["subject_id"] == chat.event["id"] and first["edited_at"] is not None
    assert rows[1]["deleted_at"] is not None
    assert "not hers" not in r.text and "delete this" not in r.text
    # Alice has her own only; and a user without any gets an empty list.
    mine = (await world.alice.get("/v1/me/export")).json()["chat_messages"]
    assert [x["body"] for x in mine] == ["not hers"]
    assert (await world.eve.get("/v1/me/export")).json()["chat_messages"] == []


async def test_the_export_includes_groups_the_user_has_left(world: World) -> None:
    chat = await open_chat(world)
    await chat.say(world.carol, "from a group I leave")
    assert (await world.carol.leave(world.group)).status_code == 204
    assert error(await chat.state(world.carol)) == (404, "not_found")  # no access any more
    rows = (await world.carol.get("/v1/me/export")).json()["chat_messages"]
    assert [x["body"] for x in rows] == ["from a group I leave"]
    # Someone who lost access cannot delete their old message either: 404, ask a moderator.
    page = (await chat.page(world.alice)).json()["messages"]
    assert error(await chat.delete(world.carol, page[0])) == (404, "not_found")
    assert (await chat.delete(world.alice, page[0])).status_code == 200


async def test_a_new_conversation_is_not_created_by_a_refused_write(world: World) -> None:
    chat = await open_chat(world, ("alice",), status="draft")
    for _ in range(3):
        assert error(await chat.send(world.alice, "x")) == (403, "chat_read_only")
    ghost = Chat(world, {"id": new_id()})
    assert error(await ghost.send(world.alice, "x")) == (404, "not_found")
    assert await world.alice.api.sql("SELECT count(*) FROM chat_conversations") == [(0,)]
