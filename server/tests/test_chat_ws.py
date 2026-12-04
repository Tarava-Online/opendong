"""The chat gateway (contract/chat-ws.md): tickets, the socket protocol, frames per recipient,
typing, revocation, the access re-check and the limits. The sockets run in the test's own loop
(``chat_ws_helpers.WsClient``) against the real app, Redis (fakeredis) and test database."""

import asyncio
import json
import uuid

import pytest

from app.chat import wire
from app.chat.publisher import Change, ConversationRef, NullPublisher
from tests.chat_helpers import Chat, clean_chat, ids_in, new_id, open_chat, world  # noqa: F401
from tests.chat_ws_helpers import TICKET_RE, Closed, Sockets, WsClient, ref, sub
from tests.conftest import PASSWORD
from tests.events_helpers import World
from tests.groups_helpers import error


@pytest.fixture
async def sockets(world: World):  # noqa: F811
    opened = Sockets(world.alice.api)
    yield opened
    await opened.close_all()


def gateway(world: World):
    return world.alice.api.app.state.chat_gateway


async def pair(world: World, sockets: Sockets, chat: Chat) -> tuple[WsClient, WsClient]:
    """Alice and Carol connected and subscribed to ``chat``."""
    a, c = await sockets.connect(world.alice), await sockets.connect(world.carol)
    for ws in (a, c):
        assert (await sub(ws, chat))["t"] == "ack"
    return a, c


# ---------------------------------------------------------------- tickets
async def test_a_ticket_is_stored_hashed_for_30_seconds_and_works_once(
    world: World, sockets: Sockets
) -> None:
    api = world.alice.api
    r = await world.carol.post("/v1/chat/ws-ticket")
    assert r.status_code == 201
    body = r.json()
    assert TICKET_RE.match(body["ticket"]) and body["expires_in"] == 30
    keys = [k async for k in api.redis.scan_iter("od:chat:ticket:*")]
    assert len(keys) == 1 and body["ticket"] not in keys[0]
    assert 0 < await api.redis.ttl(keys[0]) <= 30
    stored = await api.redis.get(keys[0])
    assert stored.startswith(world.carol.id)  # bound to the user, then the session
    first = await sockets.raw()
    await first.send({"t": "auth", "ticket": body["ticket"]})
    assert (await first.recv()) == {"t": "ready", "ping_seconds": 25}
    assert await api.redis.get(keys[0]) is None  # consumed
    again = await sockets.raw()
    await again.send({"t": "auth", "ticket": body["ticket"]})
    await again.expect_close(4401)


async def test_an_expired_or_unknown_ticket_closes_with_4401(
    world: World, sockets: Sockets
) -> None:
    api = world.alice.api
    ticket = await sockets.ticket(world.carol)
    async for key in api.redis.scan_iter("od:chat:ticket:*"):
        await api.redis.delete(key)  # what the 30 seconds do
    expired = await sockets.raw()
    await expired.send({"t": "auth", "ticket": ticket})
    await expired.expect_close(4401)
    unknown = await sockets.raw()
    await unknown.send({"t": "auth", "ticket": "odw1_" + "A" * 43})
    await unknown.expect_close(4401)
    malformed = await sockets.raw()
    await malformed.send({"t": "auth", "ticket": "not-a-ticket"})
    await malformed.expect_close(4401)


async def test_ticket_requests_need_a_token_and_are_limited_to_10_a_minute(
    world: World,
) -> None:
    api = world.alice.api
    assert (await api.client.post("/v1/chat/ws-ticket")).status_code == 401
    for _ in range(10):
        assert (await world.carol.post("/v1/chat/ws-ticket")).status_code == 201
    r = await world.carol.post("/v1/chat/ws-ticket")
    assert error(r) == (429, "rate_limited") and "retry-after" in r.headers
    # Another user is not affected.
    assert (await world.alice.post("/v1/chat/ws-ticket")).status_code == 201


async def test_a_ticket_answers_503_when_redis_is_down(world: World) -> None:
    api = world.alice.api
    api.server.connected = False
    try:
        r = await world.carol.post("/v1/chat/ws-ticket")
    finally:
        api.server.connected = True
    assert r.status_code == 503


# ---------------------------------------------------------------- the first frame
async def test_no_auth_frame_within_5_seconds_closes_with_4401(
    world: World, sockets: Sockets
) -> None:
    gateway(world).auth_timeout = 0.2
    ws = await sockets.raw()
    await ws.expect_close(4401)


@pytest.mark.parametrize(
    ("frame", "code"),
    [
        ("not json", 4400),
        (b"\x00\x01", 4400),
        ("[1, 2]", 4400),
        ('{"t": "nope"}', 4400),
        ('{"t": "auth"}', 4400),  # a missing field
        ('{"t": "sub", "id": "1"}', 4401),  # a known frame, but not the first
        ('{"t": "pong"}', 4401),
        ('{"t": []}', 4400),
        ('{"t": {}}', 4400),
        ("[" * 2048 + "]" * 2048, 4400),  # exactly 4096 bytes, nested past the parser's depth
    ],
)
async def test_a_bad_first_frame_closes_with_its_code(
    world: World, sockets: Sockets, frame: str | bytes, code: int
) -> None:
    ws = await sockets.raw()
    await ws.send(frame)
    await ws.expect_close(code)


async def test_unauthenticated_sockets_are_limited_per_process(
    world: World, sockets: Sockets
) -> None:
    gateway(world).max_unauthenticated = 2
    waiting = [await sockets.raw(), await sockets.raw()]
    refused = await sockets.raw()  # accepted, then closed: not an HTTP 403
    await refused.expect_close(1013)
    # An authenticating socket frees its place.
    await waiting[0].send({"t": "auth", "ticket": await sockets.ticket(world.carol)})
    assert (await waiting[0].recv())["t"] == "ready"
    await waiting[1].send({"t": "auth", "ticket": await sockets.ticket(world.alice)})
    assert (await waiting[1].recv())["t"] == "ready"


# ---------------------------------------------------------------- subscribe
async def test_sub_answers_with_the_head_and_a_message_over_rest_arrives_as_a_frame(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await sockets.connect(world.alice), await sockets.connect(world.carol)
    ack = await sub(c, chat, "s1")
    assert ack == {
        "t": "ack",
        "id": "s1",
        "op": "sub",
        **ref(chat),
        "rev": 0,
        "my_read_seq": 0,
        "others_read_seq": 0,
        "can_post": True,
        "can_moderate": False,
        "read_only_reason": None,
    }
    assert (await sub(a, chat))["can_moderate"] is True
    client_id = new_id()
    r = await world.alice.post(chat.url("/messages"), {"client_msg_id": client_id, "body": "hi"})
    assert r.status_code == 201
    sent = r.json()
    for ws in (a, c):  # the author's sockets get it too, in the same request cycle
        frame = await ws.recv_t("change", 2)
        assert (frame["group_id"], frame["kind"], frame["subject_id"]) == tuple(ref(chat).values())
        assert frame["rev"] == 1 and frame["change"]["type"] == "message"
        assert frame["change"]["rev"] == 1
        assert frame["change"]["message"] == sent
        assert frame["change"]["message"]["client_msg_id"] == client_id


async def test_sub_without_access_is_not_found_and_registers_nothing(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    bob = await sockets.connect(world.bob)  # a member of the group who cannot see the event
    eve = await sockets.connect(world.eve)  # another group
    for ws in (bob, eve):
        assert await sub(ws, chat, "7") == {"t": "error", "id": "7", "code": "not_found"}
    ghost = {
        "t": "sub",
        "id": "8",
        "group_id": chat.group_id,
        "kind": "event",
        "subject_id": new_id(),
    }
    other_kind = ghost | {"id": "9", "kind": "topic", "subject_id": chat.event["id"]}
    carol = await sockets.connect(world.carol)
    for frame in (ghost, other_kind):
        await carol.send(frame)
        assert (await carol.recv())["code"] == "not_found"
    await world.alice.post(chat.url("/messages"), {"client_msg_id": new_id(), "body": "x"})
    await bob.expect_silence()
    await eve.expect_silence(0.1)


async def test_subscribing_twice_acks_again_and_unsub_stops_the_frames(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    c = await sockets.connect(world.carol)
    assert (await sub(c, chat, "1"))["t"] == "ack"
    assert (await sub(c, chat, "2"))["id"] == "2"
    await c.send({"t": "unsub", "id": "3", **ref(chat)})
    assert await c.recv() == {"t": "ack", "id": "3", "op": "unsub"}
    await chat.say(world.alice, "unheard")
    await c.expect_silence()


async def test_at_most_20_subscriptions_per_socket(
    world: World, sockets: Sockets, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wire, "MAX_SUBSCRIPTIONS", 1)
    first = await open_chat(world)
    second = await open_chat(world)
    c = await sockets.connect(world.carol)
    assert (await sub(c, first))["t"] == "ack"
    assert await sub(c, second, "2") == {"t": "error", "id": "2", "code": "limit_reached"}
    assert (await sub(c, first, "3"))["t"] == "ack"  # again is not another subscription


# ---------------------------------------------------------------- who gets which frame
async def test_a_user_who_hid_a_message_never_receives_its_text(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    message = await chat.say(world.alice, "first text")
    for ws in (a, c):
        assert (await ws.recv_t("change"))["change"]["message"]["body"] == "first text"
    assert (await chat.hide(world.carol, message)).status_code == 204
    hidden = await c.recv_t("change")
    assert hidden["rev"] == 2
    assert hidden["change"] == {
        "type": "hidden",
        "rev": 2,
        "message_id": message["id"],
        "seq": 1,
    }
    private = await a.recv_t("change")  # someone else's hide only advances the counter
    assert private["rev"] == 2 and private["change"] is None
    mark = len(c.seen)
    secret = "edited text that Carol must not see"
    assert (await chat.edit(world.alice, message, secret)).status_code == 200
    assert (await chat.react(world.alice, message, "heart")).status_code == 200
    assert (await chat.pin(world.alice, message)).status_code == 200
    for rev in (3, 4):  # the edit and the reaction: a message item, null for the one who hid it
        frame = await c.recv_t("change")
        assert (frame["rev"], frame["change"]) == (rev, None)
    pin = await c.recv_t("change")
    assert pin["rev"] == 5 and pin["change"] == {"type": "pin", "rev": 5, "pin": None}
    assert secret not in json.dumps(c.seen[mark:]) and "first text" not in json.dumps(c.seen[mark:])
    # Alice still gets everything in full.
    edit = await a.recv_t("change")
    assert edit["change"]["message"]["body"] == secret


async def test_read_frames_carry_only_the_two_allowed_numbers(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    for text in ("one", "two"):
        await chat.say(world.alice, text)
        await a.recv_t("change")
        await c.recv_t("change")
    assert (await chat.read(world.carol, 2)).status_code == 200
    mine = await c.recv_t("read")
    theirs = await a.recv_t("read")
    keys = {"t", "group_id", "kind", "subject_id", "my_read_seq", "others_read_seq"}
    assert set(mine) == keys and set(theirs) == keys
    assert (mine["my_read_seq"], mine["others_read_seq"]) == (2, 0)
    assert (theirs["my_read_seq"], theirs["others_read_seq"]) == (0, 2)
    users = {world.alice.id, world.carol.id}
    assert not users & ids_in(mine) and not users & ids_in(theirs)
    # A read that does not grow publishes nothing.
    assert (await chat.read(world.carol, 1)).status_code == 200
    await a.expect_silence()


async def test_frames_of_a_conversation_reach_only_its_subscribers(
    world: World, sockets: Sockets
) -> None:
    first = await open_chat(world)
    second = await open_chat(world)
    a, c = await sockets.connect(world.alice), await sockets.connect(world.carol)
    await sub(a, first)
    await sub(c, second)
    await first.say(world.alice, "for the first")
    assert (await a.recv_t("change"))["group_id"] == first.group_id
    await c.expect_silence()


# ---------------------------------------------------------------- typing
async def test_typing_reaches_the_others_once_per_3_seconds_and_never_the_typist(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    await a.send({"t": "typing", **ref(chat)})
    frame = await c.recv_t("typing")
    assert frame == {"t": "typing", **ref(chat), "user_id": world.alice.id, "ttl": 5}
    await a.expect_silence()  # not echoed to the typing user's own sockets
    key = wire.typing_key((chat.group_id, "event", chat.event["id"]), world.alice.id)
    assert 0 < await world.alice.api.redis.ttl(key) <= 5
    await a.send({"t": "typing", **ref(chat)})  # more than 2 s remain: dropped silently
    await c.expect_silence()
    await world.alice.api.redis.pexpire(key, 1500)  # 2 s or less remain: sent again
    await a.send({"t": "typing", **ref(chat)})
    assert (await c.recv_t("typing"))["user_id"] == world.alice.id


async def test_typing_needs_a_subscription_and_the_right_to_post(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    c = await sockets.connect(world.carol)
    await c.send({"t": "typing", **ref(chat)})
    assert await c.recv() == {"t": "error", "id": None, "code": "not_found"}
    assert (await world.alice.post(world.url(chat.event, "/cancel"))).status_code == 200
    ack = await sub(c, chat)
    assert ack["can_post"] is False and ack["read_only_reason"] == "cancelled"
    await c.send({"t": "typing", **ref(chat)})
    assert await c.recv() == {"t": "error", "id": None, "code": "chat_read_only"}
    assert await world.alice.api.redis.keys("od:chat:typing:*") == []  # never set


# ---------------------------------------------------------------- publishing order
async def test_frames_keep_the_order_they_were_published_in_and_each_carries_its_rev(
    world: World, sockets: Sockets
) -> None:
    """Two commits can publish out of order. The gateway does not reorder: the client does,
    with the revs."""
    chat = await open_chat(world)
    service = world.alice.api.app.state.chat
    real = service.publisher
    service.publisher = NullPublisher()
    first = await chat.say(world.alice, "one")
    second = await chat.say(world.alice, "two")
    service.publisher = real
    c = await sockets.connect(world.carol)
    await sub(c, chat)
    group, subject = uuid.UUID(chat.group_id), uuid.UUID(chat.event["id"])
    where = ConversationRef(group, "event", subject)
    alice = uuid.UUID(world.alice.id)
    await real.publish(where, [Change(second["rev"], "message", uuid.UUID(second["id"]))], alice)
    await real.publish(where, [Change(first["rev"], "message", uuid.UUID(first["id"]))], alice)
    got = [await c.recv_t("change") for _ in range(2)]
    assert [f["rev"] for f in got] == [2, 1]
    assert [f["change"]["message"]["body"] for f in got] == ["two", "one"]
    assert all(f["change"]["rev"] == f["rev"] for f in got)


# ---------------------------------------------------------------- revocation
async def second_session(world: World) -> dict:
    api = world.alice.api
    r = await api.login(phone=world.carol.phone)
    assert r.status_code == 200, r.text
    return r.json()["tokens"]


async def carol_closed(ws: WsClient, code: int = 4401) -> None:
    """Closed at once, with nothing sent before the close."""
    with pytest.raises(Closed) as closed:
        await ws.recv(2)
    assert closed.value.code == code


async def test_logout_closes_the_sockets_of_that_session_at_once(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    assert (await world.carol.post("/v1/auth/logout")).status_code == 204
    await carol_closed(c)
    await world.alice.post(chat.url("/messages"), {"client_msg_id": new_id(), "body": "x"})
    assert (await a.recv_t("change"))["rev"] == 1  # Alice's socket is untouched


async def test_revoking_the_other_sessions_closes_their_sockets(
    world: World, sockets: Sockets
) -> None:
    api = world.alice.api
    chat = await open_chat(world)
    first = await sockets.connect(world.carol)
    await sub(first, chat)
    tokens = await second_session(world)
    r = await api.client.post("/v1/me/sessions/revoke-others", headers=api.bearer(tokens))
    assert r.status_code == 204
    await carol_closed(first)


async def test_revoking_one_session_closes_it(world: World, sockets: Sockets) -> None:
    api = world.alice.api
    c = await sockets.connect(world.carol)
    tokens = await second_session(world)
    listed = (await api.client.get("/v1/me/sessions", headers=api.bearer(tokens))).json()
    other = next(s for s in listed if not s["current"])
    r = await api.client.delete(f"/v1/me/sessions/{other['id']}", headers=api.bearer(tokens))
    assert r.status_code == 204
    await carol_closed(c)


async def test_a_password_change_closes_the_other_sessions(world: World, sockets: Sockets) -> None:
    api = world.alice.api
    c = await sockets.connect(world.carol)
    tokens = await second_session(world)
    body = {"current_password": PASSWORD, "new_password": "another horse battery 9"}
    r = await api.client.post("/v1/me/password", json=body, headers=api.bearer(tokens))
    assert r.status_code == 204
    await carol_closed(c)


async def test_deleting_the_account_closes_the_sockets_and_sends_no_change_frame(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    assert (await world.carol.delete_account(confirm_balance=True)).status_code == 204
    await carol_closed(c)
    assert not [f for f in a.seen if f["t"] == "change"]
    await a.expect_silence()  # no sender_deleted frame either


async def test_a_revocation_that_was_not_published_is_caught_by_the_recheck(
    world: World, sockets: Sockets
) -> None:
    gateway(world).ping_seconds = 0.3
    c = await sockets.connect(world.carol)
    world.alice.api.app.state.auth.revocations = None  # as if Redis had failed
    assert (await world.carol.post("/v1/auth/logout")).status_code == 204
    assert await c.close_code_of(3) == 4401  # pings may have come before the logout


async def test_a_replayed_send_and_a_refused_write_publish_nothing(
    world: World, sockets: Sockets
) -> None:
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    client_id = new_id()
    first = await chat.send(world.alice, "once", client_msg_id=client_id)
    assert first.status_code == 201
    for ws in (a, c):
        assert (await ws.recv_t("change"))["rev"] == 1
    replay = await chat.send(world.alice, "once", client_msg_id=client_id)
    assert replay.status_code == 200
    refused = await chat.edit(world.carol, first.json(), "not mine")
    assert refused.status_code >= 400
    for ws in (a, c):
        await ws.expect_silence()


async def test_a_failed_revocation_publish_does_not_fail_the_request(world: World) -> None:
    api = world.alice.api
    api.server.connected = False
    try:
        r = await world.carol.post("/v1/auth/logout")
    finally:
        api.server.connected = True
    assert r.status_code == 204


# ---------------------------------------------------------------- access while connected
async def test_the_ping_lists_every_subscription_after_the_access_check(
    world: World, sockets: Sockets
) -> None:
    gateway(world).ping_seconds = 0.2
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    await chat.say(world.alice, "x")
    ping = await c.recv_t("ping")
    while ping["conversations"][0]["rev"] != 1:  # a ping may have been sent before the message
        ping = await c.recv_t("ping")
    assert ping["conversations"] == [
        {
            **ref(chat),
            "rev": 1,
            "my_read_seq": 0,
            "others_read_seq": 0,
            "can_post": True,
            "can_moderate": False,
            "read_only_reason": None,
        }
    ]
    await c.send({"t": "pong"})


async def test_losing_a_conversation_closes_with_4403(world: World, sockets: Sockets) -> None:
    gateway(world).ping_seconds = 0.2
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    assert (await world.carol.leave(world.group)).status_code < 300
    assert await c.close_code_of(3) == 4403
    # On reconnect the lost conversation answers not_found, and Alice keeps hers.
    again = await sockets.connect(world.carol)
    assert (await sub(again, chat, "5")) == {"t": "error", "id": "5", "code": "not_found"}
    assert (await sub(a, chat, "6"))["t"] == "ack"


# ---------------------------------------------------------------- limits and close codes
async def test_frame_rules_after_auth(world: World, sockets: Sockets) -> None:
    conv = {"group_id": new_id(), "kind": "event", "subject_id": new_id()}
    cases: list[tuple[bytes | dict | str, int]] = [
        (b"\x01", 4400),
        ("{broken", 4400),
        ({"t": "mystery"}, 4400),
        ({"t": "auth", "ticket": "x"}, 4400),  # a second auth
        ({"t": "sub", "id": "1", "group_id": "nope", "kind": "event", "subject_id": "x"}, 4400),
        ({"t": "sub", "id": "", **conv}, 4400),
        ({"t": "sub", "id": "x" * 37, **conv}, 4400),
        ({"t": "sub", **conv}, 4400),  # no id
        ({"t": "sub", "id": "1", "group_id": conv["group_id"], "kind": "event"}, 4400),
        ({"t": "typing", "group_id": conv["group_id"]}, 4400),
        ({"t": "pong", "pad": "x" * 5000}, 1009),
        ({"t": []}, 4400),
        ({"t": {}}, 4400),
        ("[" * 2048 + "]" * 2048, 4400),
    ]
    for frame, code in cases:
        # One ticket each, and the limit is 10 a minute.
        await world.alice.api.redis.delete(f"od:rl:chat-ws-ticket:{world.carol.id}")
        ws = await sockets.connect(world.carol)
        await ws.send(frame)
        assert await ws.close_code_of() == code, frame


async def test_more_than_40_frames_in_10_seconds_closes_with_4429(
    world: World, sockets: Sockets
) -> None:
    ws = await sockets.connect(world.carol)
    for _ in range(wire.FRAME_LIMIT[0] + 1):
        await ws.send({"t": "pong"})
    assert await ws.close_code_of() == 4429


async def test_a_socket_that_sends_nothing_for_the_idle_time_is_closed(
    world: World, sockets: Sockets
) -> None:
    gateway(world).idle_timeout = 0.3
    ws = await sockets.connect(world.carol)
    assert await ws.close_code_of() == 1000


async def test_a_sixth_socket_of_a_user_closes_the_oldest_with_4409(
    world: World, sockets: Sockets
) -> None:
    gateway(world).max_sockets_per_user = 2
    oldest = await sockets.connect(world.carol)
    middle = await sockets.connect(world.carol)
    newest = await sockets.connect(world.carol)
    assert await oldest.close_code_of() == 4409
    await middle.expect_silence(0.2)
    await newest.expect_silence(0.2)
    others = await sockets.connect(world.alice)  # another user is not counted
    await others.expect_silence(0.2)


async def test_a_slow_client_is_closed_with_1013(
    world: World, sockets: Sockets, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await open_chat(world)
    c = await sockets.connect(world.carol)
    monkeypatch.setattr(wire, "MAX_QUEUED_BYTES", 100)  # the ack alone is larger
    await c.send({"t": "sub", "id": "1", **ref(chat)})
    assert await c.close_code_of() == 1013


async def test_losing_the_redis_subscription_closes_the_sockets_with_1012(
    world: World, sockets: Sockets
) -> None:
    api = world.alice.api
    gateway(world).reconnect_delay = 0.1
    chat = await open_chat(world)
    a, c = await pair(world, sockets, chat)
    api.server.connected = False
    try:
        assert await c.close_code_of(5) == 1012
        assert await a.close_code_of(5) == 1012
    finally:
        api.server.connected = True
    await asyncio.sleep(0.3)
    fresh = await sockets.connect(world.carol)  # a new PubSub serves the next subscriber
    assert (await sub(fresh, chat))["t"] == "ack"
    await chat.say(world.alice, "after")
    assert (await fresh.recv_t("change"))["rev"] == 1
