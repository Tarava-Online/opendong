"""Simpler sign-up, clearer groups, better games, the server part (ADR-0016, amendment of
2026-12-19): the fields of a room summary, the name and the invitations of a room, the long poll of
the list, rooms that start by themselves, and the turn of the chance game. The real engines run
behind the routes."""

import asyncio
import time
import uuid

import pytest

from app.games.packs import PACKS
from app.games.poll import RoomHub
from app.games.registry import ENGINES
from tests.conftest import AuthApi, DbEnv, wipe
from tests.games_helpers import (
    World,
    act,
    confirm_adult,
    get_room,
    join,
    make_world,
    start,
    withdraw_adult,
)
from tests.groups_helpers import User, error

INVALID = (422, "invalid_action")
NOT_ALLOWED = (403, "not_allowed")


@pytest.fixture(autouse=True)
async def clean_games(db_env: DbEnv):
    yield
    await wipe(db_env.admin_url, "TRUNCATE game_rooms CASCADE")


@pytest.fixture
async def w(api: AuthApi) -> World:
    world = await make_world(api)
    api.app.state.games.engines = ENGINES
    api.app.state.games.items = PACKS.items
    return world


async def new_room(w: World, user: User, game: str = "chance", **body: object):
    payload = {"game": game, "level": "family", "options": {}} | body
    return await user.post(f"{w.base()}/rooms", payload)


async def listed(w: World, user: User, query: str = "", group: dict | None = None):
    return await user.get(f"{w.base(group)}/rooms{query}")


# ---------------------------------------------------------------- 1. the summary
async def test_the_summary_has_options_name_invited_and_the_name_of_the_host(w: World) -> None:
    r = await new_room(
        w, w.alice, "chance", options={"mode": "dice"}, name="  Evening  ", invite_person_ids=[w.b]
    )
    assert r.status_code == 201, r.text
    room = r.json()
    assert (room["name"], room["invited_person_ids"], room["options"]) == (
        "Evening",
        [w.b],
        {"mode": "dice"},
    )
    mine = (await listed(w, w.alice)).json()["rooms"][0]
    assert mine["options"] == {"mode": "dice"} and mine["name"] == "Evening"
    assert (mine["host_name"], mine["host_id"], mine["joined"], mine["invited"]) == (
        "alice",
        w.a,
        True,
        False,
    )
    # bob is invited and has no player in the room; carol is neither
    assert (await listed(w, w.bob)).json()["rooms"][0]["invited"] is True
    assert (await listed(w, w.carol)).json()["rooms"][0]["invited"] is False
    await join(w, w.bob, room)
    seen = (await listed(w, w.bob)).json()["rooms"][0]
    assert (seen["joined"], seen["invited"]) == (True, False)
    # The options of the room never carry what the room keeps besides them.
    assert "_room" not in seen["options"]
    assert "_room" not in (await get_room(w, w.bob, room)).json()["options"]
    rows = await w.api.sql("SELECT options::text FROM game_rooms")
    assert "Evening" in rows[0][0]  # kept in the existing options column: no migration


async def test_a_room_without_a_name_has_none_and_the_options_stay_as_before(w: World) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "chore"})).json()
    assert (
        room["name"] is None
        and room["invited_person_ids"] == []
        and room["options"] == {"mode": "chore"}
    )
    rows = await w.api.sql("SELECT options::text FROM game_rooms")
    assert "_room" not in rows[0][0]
    summary = (await listed(w, w.alice)).json()["rooms"][0]
    assert summary["name"] is None and summary["invited"] is False


# ---------------------------------------------------------------- 2. name and invitations
async def test_the_name_is_trimmed_and_checked_like_a_guest_name(w: World) -> None:
    assert (await new_room(w, w.alice, name="   ")).json()["name"] is None
    assert (await new_room(w, w.alice, name="x" * 40)).json()["name"] == "x" * 40
    for bad in ("x" * 41, "a\nb", "a\x00b"):
        assert error(await new_room(w, w.alice, name=bad)) == INVALID, repr(bad)
    assert (await new_room(w, w.alice, name=None)).json()["name"] is None


async def test_only_active_members_of_the_group_can_be_invited(w: World) -> None:
    # a guest of a room (lives only in that room), a dependent, an unknown id, a member of
    # another group
    room = (await new_room(w, w.alice, "truth_dare")).json()
    guest = (await w.alice.post(f"{w.base()}/rooms/{room['id']}/guests", {"name": "Guest"})).json()
    guest_id = next(p["id"] for p in guest["players"] if p["guest"])
    for bad in (guest_id, w.kid, str(uuid.uuid4()), w.d):
        r = await new_room(w, w.alice, invite_person_ids=[w.b, bad])
        assert error(r) == INVALID, bad
    assert (await new_room(w, w.alice, invite_person_ids=["x"])).status_code == 422
    too_many = [str(uuid.uuid4()) for _ in range(31)]
    assert (await new_room(w, w.alice, invite_person_ids=too_many)).status_code == 422
    # Nothing was opened by the refusals: the room of the guest is still the only one
    assert len((await listed(w, w.alice)).json()["rooms"]) == 1
    ok = await new_room(w, w.alice, invite_person_ids=[w.b, w.b, w.c])
    assert ok.status_code == 201 and ok.json()["invited_person_ids"] == [w.b, w.c]
    # the other group cannot invite the members of this one
    r = await w.dave.post(
        f"{w.base(w.other)}/rooms",
        {"game": "chance", "level": "family", "invite_person_ids": [w.a]},
    )
    assert error(r) == INVALID


# ---------------------------------------------------------------- 3. the long poll of the list
async def test_the_list_answers_204_on_the_same_token_and_the_new_list_on_another(
    w: World,
) -> None:
    await new_room(w, w.alice, "truth_dare")
    first = (await listed(w, w.bob)).json()
    token = first["token"]
    assert len(token) <= 64
    r = await listed(w, w.bob, f"?after_token={token}")
    assert r.status_code == 204 and r.content == b""
    started = time.monotonic()
    r = await listed(w, w.bob, f"?after_token={token}&wait=1")
    assert r.status_code == 204 and 0.9 <= time.monotonic() - started < 3.0
    other = await listed(w, w.bob, "?after_token=nope&wait=5")
    assert other.status_code == 200 and other.json()["token"] == token
    for query in ("?wait=21", "?wait=-1", "?after_token=" + "x" * 65):
        assert (await listed(w, w.bob, query)).status_code == 422, query


async def test_every_change_open_and_delete_wakes_the_list(w: World) -> None:
    room = (await new_room(w, w.alice, "truth_dare")).json()
    token = (await listed(w, w.bob)).json()["token"]

    async def waiting() -> asyncio.Task:
        task = asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=10"))
        await asyncio.sleep(0.3)
        assert not task.done()
        return task

    # a change of a room (a player joins)
    task = await waiting()
    began = time.monotonic()
    await join(w, w.carol, room)
    r = await asyncio.wait_for(task, 2.0)
    assert r.status_code == 200 and time.monotonic() - began < 2.0
    assert r.json()["rooms"][0]["player_count"] == 2 and r.json()["token"] != token
    token = r.json()["token"]
    # a room opens
    task = await waiting()
    opened = await new_room(w, w.alice, "pantomime")
    assert opened.status_code == 201
    r = await asyncio.wait_for(task, 2.0)
    assert r.status_code == 200 and r.json()["token"] != token
    token = r.json()["token"]
    # a room is deleted
    task = await waiting()
    assert (await w.alice.delete(f"{w.base()}/rooms/{opened.json()['id']}")).status_code == 204
    r = await asyncio.wait_for(task, 2.0)
    assert r.status_code == 200 and r.json()["token"] != token


async def test_a_change_of_another_group_does_not_wake_the_list(w: World) -> None:
    await new_room(w, w.alice, "truth_dare")
    token = (await listed(w, w.bob)).json()["token"]
    task = asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=1"))
    await asyncio.sleep(0.2)
    r = await w.dave.post(f"{w.base(w.other)}/rooms", {"game": "chance", "level": "family"})
    assert r.status_code == 201
    assert (await asyncio.wait_for(task, 3.0)).status_code == 204


async def test_a_list_poll_never_displaces_a_room_poll_and_is_displaced_only_by_its_own(
    w: World,
) -> None:
    room = (await new_room(w, w.alice, "truth_dare")).json()
    await join(w, w.bob, room)
    room = (await get_room(w, w.alice, room)).json()
    token = (await listed(w, w.bob)).json()["token"]

    def room_poll() -> asyncio.Task:
        query = f"?after_rev={room['rev']}&wait=10"
        return asyncio.create_task(get_room(w, w.bob, room, query))

    def list_poll() -> asyncio.Task:
        return asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=10"))

    polls = [room_poll(), room_poll(), list_poll()]  # two room polls (the limit) and a list poll
    await asyncio.sleep(0.4)
    assert not any(p.done() for p in polls)
    hub = w.api.app.state.games.hub
    assert len(hub._by_user[uuid.UUID(w.bob.id)]) == 2 and len(hub._lists) == 1
    # A second list poll of the same user and group answers the older one at once ...
    newer = list_poll()
    older = await asyncio.wait_for(polls[2], 1.0)
    assert older.status_code == 204
    # ... and a third room poll displaces the oldest room poll, not the list poll.
    third = room_poll()
    done, _ = await asyncio.wait(polls[:2], timeout=1.5, return_when=asyncio.FIRST_COMPLETED)
    assert len(done) == 1 and next(iter(done)).result().status_code == 204
    kept = next(p for p in polls[:2] if p not in done)
    await asyncio.sleep(0.2)
    assert not newer.done() and not kept.done() and not third.done()
    # One change wakes the list and the room polls.
    await join(w, w.carol, room)
    for task in (newer, kept, third):
        assert (await asyncio.wait_for(task, 2.0)).status_code == 200


async def test_without_a_subscriber_the_list_is_read_again_by_itself(w: World) -> None:
    svc = w.api.app.state.games
    await new_room(w, w.alice, "truth_dare")
    token = (await listed(w, w.bob)).json()["token"]
    old, svc.hub = svc.hub, RoomHub(w.api.redis, total=0)  # no place to wait
    await svc.hub.start()
    try:
        task = asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=8"))
        await asyncio.sleep(0.3)
        assert not task.done() and not svc.hub._lists
        await new_room(w, w.dave, "chance")  # another group: nothing changes
        opened = await new_room(w, w.carol, "pantomime")  # carol leaves nothing, opens a room
        assert opened.status_code == 201
        r = await asyncio.wait_for(task, 5.0)  # found by the read every NO_WAITER_POLL_SECONDS
        assert r.status_code == 200 and r.json()["token"] != token
    finally:
        await svc.hub.stop()
        svc.hub = old


# ---------------------------------------------------------------- 4. start by itself
async def test_a_chance_room_plays_at_once_after_opening(w: World) -> None:
    for mode in ("chore", "qahvechi", "dice", "wheel"):
        room = (await new_room(w, w.alice, "chance", options={"mode": mode})).json()
        assert room["status"] == "playing" and room["view"]["mode"] == mode, mode
        assert room["view"]["turn_id"] == w.a
        assert (await w.alice.delete(f"{w.base()}/rooms/{room['id']}")).status_code == 204


async def test_a_truth_dare_room_starts_when_the_second_player_joins(w: World) -> None:
    room = (await new_room(w, w.alice, "truth_dare")).json()
    assert room["status"] == "lobby" and room["view"] is None
    started = (await join(w, w.bob, room)).json()
    assert started["status"] == "playing" and started["view"] is not None
    assert started["rev"] == room["rev"] + 1
    # a third player joins the room that runs
    assert (await join(w, w.carol, started)).json()["status"] == "playing"


async def test_a_guest_is_the_second_player_that_starts_a_truth_dare_room(w: World) -> None:
    room = (await new_room(w, w.alice, "truth_dare")).json()
    r = await w.alice.post(f"{w.base()}/rooms/{room['id']}/guests", {"name": "Guest"})
    assert r.status_code == 200 and r.json()["status"] == "playing"


async def test_a_room_that_cannot_be_joined_late_does_not_start_by_itself(w: World) -> None:
    for game in ("pantomime", "esm_famil"):
        room = (await new_room(w, w.alice, game)).json()
        for user in (w.bob, w.carol):
            assert (await join(w, user, room)).json()["status"] == "lobby", game
        assert (await w.alice.delete(f"{w.base()}/rooms/{room['id']}")).status_code == 204


async def test_an_adult_room_with_an_unconfirmed_second_player_still_waits(w: World) -> None:
    svc = w.api.app.state.games
    svc.adult = lambda game: True
    svc.items = lambda game, level: PACKS.items(game, "friends")
    ENGINES["truth_dare"].levels = ("family", "friends", "ruthless", "adult")
    try:
        await confirm_adult(w.alice)
        room = (await new_room(w, w.alice, "truth_dare", level="adult")).json()
        assert room["status"] == "lobby"
        # bob has not confirmed: refused as before, and the room is still a lobby
        refused = await join(w, w.bob, room, expect=403)
        assert error(refused) == (403, "adult_confirmation_required")
        assert (await get_room(w, w.alice, room)).json()["status"] == "lobby"
        await confirm_adult(w.carol)
        assert (await join(w, w.carol, room)).json()["status"] == "playing"
    finally:
        ENGINES["truth_dare"].levels = ("family", "friends", "ruthless")
        svc.adult = lambda game: False


async def test_start_is_idempotent_for_a_room_that_plays_and_stays_the_hosts(w: World) -> None:
    room = (await new_room(w, w.alice, "truth_dare")).json()
    started = (await join(w, w.bob, room)).json()
    again = (await start(w, w.alice, room)).json()
    assert again["status"] == "playing" and again["rev"] == started["rev"]
    assert error(await start(w, w.bob, room, expect=403)) == NOT_ALLOWED
    chance = (await new_room(w, w.alice, "chance")).json()
    assert (await start(w, w.alice, chance)).json()["status"] == "playing"
    await act(w, w.alice, chance, w.a, "finish")
    assert error(await start(w, w.alice, chance, expect=409)) == (409, "wrong_phase")


async def test_the_settings_of_a_player_change_in_a_game_that_runs(w: World) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    await join(w, w.bob, room)
    path = f"{w.base()}/rooms/{room['id']}/players"
    r = await w.bob.patch(f"{path}/{w.b}", {"nokhodi": True})
    assert r.status_code == 200, r.text
    assert next(p for p in r.json()["players"] if p["id"] == w.b)["nokhodi"] is True
    shown = {x["player_id"] for x in r.json()["view"]["weights"]}
    assert shown == {w.a}  # a nokhodi player is not rolled for in dice
    r = await w.bob.patch(f"{path}/{w.b}", {"driver": True, "nokhodi": False})
    assert r.status_code == 200 and {x["player_id"] for x in r.json()["view"]["weights"]} == {
        w.a,
        w.b,
    }
    # the host does not change the settings of somebody else's player in a game that runs
    assert error(await w.alice.patch(f"{path}/{w.b}", {"nokhodi": True})) == (409, "wrong_phase")
    # and a team is a lobby thing
    assert error(await w.bob.patch(f"{path}/{w.b}", {"team": 1})) == (409, "wrong_phase")
    # games that start by hand keep the lobby rule: after the start nothing is patched
    pantomime = (await new_room(w, w.carol, "pantomime")).json()
    eve, _ = await w.member("eve")
    for user in (w.alice, w.bob, eve):
        await join(w, user, pantomime)
    started = (await start(w, w.carol, pantomime, expect=200)).json()
    assert started["status"] == "playing"
    path = f"{w.base()}/rooms/{pantomime['id']}/players/{w.c}"
    assert error(await w.carol.patch(path, {"nokhodi": True})) == (409, "wrong_phase")


# ---------------------------------------------------------------- 5. the turn of chance
@pytest.mark.parametrize("mode", ["chore", "qahvechi", "dice", "wheel"])
async def test_roll_and_next_are_for_the_turn_owner_or_the_host(w: World, mode: str) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": mode})).json()
    for user in (w.bob, w.carol):
        await join(w, user, room)
    phone = {w.a: w.alice, w.b: w.bob, w.c: w.carol}
    view = (await get_room(w, w.alice, room)).json()["view"]
    assert view["turn_id"] == w.a
    # bob and carol are neither the owner of the turn nor the host
    for user, pid in ((w.bob, w.b), (w.carol, w.c)):
        assert error(await act(w, user, room, pid, "roll")) == NOT_ALLOWED
    rolled = await act(w, w.alice, room, w.a, "roll")
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["view"]["phase"] == "shown" and rolled.json()["view"]["turn_id"] == w.a
    assert error(await act(w, w.bob, room, w.b, "next")) == NOT_ALLOWED
    moved = await act(w, w.alice, room, w.a, "next")
    assert moved.json()["view"]["turn_id"] == w.b
    # now it is bob's turn: alice is the host and may still roll for it, carol may not
    assert error(await act(w, w.carol, room, w.c, "roll")) == NOT_ALLOWED
    by_owner = await act(w, w.bob, room, w.b, "roll")
    assert by_owner.status_code == 200 and by_owner.json()["view"]["turn_id"] == w.b
    assert error(await act(w, w.carol, room, w.c, "next")) == NOT_ALLOWED
    assert (await act(w, w.alice, room, w.a, "next")).json()["view"]["turn_id"] == w.c  # host
    host_roll = await act(w, w.alice, room, w.a, "roll")  # the host rolls on carol's turn
    assert host_roll.status_code == 200 and host_roll.json()["view"]["turn_id"] == w.c
    assert phone  # all three phones took part


async def test_a_member_cannot_roll_in_a_running_room_while_another_has_the_turn(
    w: World,
) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    await join(w, w.bob, room)
    view = (await get_room(w, w.bob, room)).json()["view"]
    assert view["turn_id"] == w.a  # alice, the host, has the turn
    assert error(await act(w, w.bob, room, w.b, "roll")) == NOT_ALLOWED


async def test_dice_keeps_next_id_and_the_other_modes_have_none(w: World) -> None:
    dice = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    await join(w, w.bob, dice)
    view = (await get_room(w, w.alice, dice)).json()["view"]
    assert (view["next_id"], view["turn_id"]) == (w.a, w.a)
    wheel = (await new_room(w, w.carol, "chance", options={"mode": "wheel"})).json()
    assert "next_id" not in wheel["view"] and wheel["view"]["turn_id"] == w.c


# ---------------------------------------------------------------- IDOR
async def test_a_member_of_another_group_gets_404_for_everything_new(w: World) -> None:
    room = (await new_room(w, w.alice, "truth_dare", name="Mine", invite_person_ids=[w.b])).json()
    token = (await listed(w, w.alice)).json()["token"]
    base = w.base()
    calls = [
        w.dave.get(f"{base}/rooms"),
        w.dave.get(f"{base}/rooms?after_token={token}&wait=0"),
        w.dave.get(f"{base}/rooms?after_token={token}&wait=3"),
        w.dave.post(
            f"{base}/rooms",
            {"game": "chance", "level": "family", "name": "x", "invite_person_ids": [w.a]},
        ),
        w.dave.get(f"{base}/rooms/{room['id']}"),
        w.dave.post(f"{base}/rooms/{room['id']}/start", {}),
        w.dave.post(f"{base}/rooms/{room['id']}/join"),
        w.dave.patch(f"{base}/rooms/{room['id']}/players/{w.a}", {"nokhodi": True}),
    ]
    for call in await asyncio.gather(*calls):
        assert error(call) == (404, "not_found")
    # The room of group A is not in the list of group B, with a token of A or without
    mine = (await listed(w, w.dave, group=w.other)).json()
    assert mine["rooms"] == [] and mine["token"] != token
    assert (await listed(w, w.dave, f"?after_token={token}", group=w.other)).status_code == 200


# ---------------------------------------------------------------- review fixes
async def test_again_starts_a_game_that_is_joined_late_when_it_has_enough_players(
    w: World,
) -> None:
    chance = (await new_room(w, w.alice, "chance", options={"mode": "wheel"})).json()
    assert (await act(w, w.alice, chance, w.a, "finish")).json()["status"] == "finished"
    again = await w.alice.post(f"{w.base()}/rooms/{chance['id']}/again", {})
    assert again.status_code == 200 and again.json()["status"] == "playing"
    assert again.json()["view"]["phase"] == "ready"
    td = (await new_room(w, w.bob, "truth_dare")).json()
    assert (await join(w, w.carol, td)).json()["status"] == "playing"
    # The cards of a game take long to play out: the test ends the game in the table.
    await w.api.sql(
        "UPDATE game_rooms SET status = 'finished' WHERE id = CAST(:i AS uuid)", i=td["id"]
    )
    assert (await get_room(w, w.bob, td)).json()["status"] == "finished"
    again = await w.bob.post(f"{w.base()}/rooms/{td['id']}/again", {})
    assert again.status_code == 200 and again.json()["status"] == "playing"


async def test_the_effective_host_plays_a_child_turn_and_a_member_does_not(w: World) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    await join(w, w.bob, room)
    await join(w, w.carol, room)
    await join(w, w.alice, room, w.kid)  # a child, alice's dependent: the last player
    # The opener leaves with her own player; bob, who joined first, is the host now.
    left = await w.alice.post(f"{w.base()}/rooms/{room['id']}/leave", {"player_ids": [w.a]})
    assert left.status_code == 204
    seen = (await get_room(w, w.bob, room)).json()
    assert (seen["host_id"], seen["is_host"]) == (w.b, True)
    summary = (await listed(w, w.carol)).json()["rooms"][0]
    assert summary["host_id"] == w.b and summary["host_name"] == "bob"
    for user, pid in ((w.bob, w.b), (w.carol, w.c)):  # the turns of bob and carol
        assert (await act(w, user, room, pid, "roll")).status_code == 200
        assert (await act(w, user, room, pid, "next")).status_code == 200
    view = (await get_room(w, w.bob, room)).json()["view"]
    assert view["turn_id"] == w.kid  # a child: only the host's phone can play this turn
    assert error(await act(w, w.carol, room, w.c, "roll")) == NOT_ALLOWED
    rolled = await act(w, w.bob, room, w.b, "roll")
    assert rolled.status_code == 200 and rolled.json()["view"]["phase"] == "shown"
    assert error(await act(w, w.carol, room, w.c, "next")) == NOT_ALLOWED
    assert (await act(w, w.bob, room, w.b, "next")).status_code == 200


async def test_the_key_of_the_room_meta_is_not_an_option(w: World) -> None:
    for game in ("chance", "truth_dare"):
        r = await new_room(w, w.alice, game, options={"_room": {"name": "x", "invited": []}})
        assert error(r) == INVALID, game
    assert (await listed(w, w.alice)).json()["rooms"] == []


# ---------------------------------------------------------------- review fixes, round 2
async def test_a_game_action_does_not_wake_the_list_but_a_status_or_player_change_does(
    w: World,
) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    token = (await listed(w, w.bob)).json()["token"]
    hub = w.api.app.state.games.hub
    wakes: list[object] = []
    real_publish_group = hub.publish_group

    async def spy(group_id: object) -> None:
        wakes.append(group_id)
        await real_publish_group(group_id)

    hub.publish_group = spy
    task = asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=2"))
    await asyncio.sleep(0.3)
    assert (await act(w, w.alice, room, w.a, "roll")).status_code == 200
    assert (await act(w, w.alice, room, w.a, "next")).status_code == 200
    assert wakes == []  # an action never publishes the group channel
    assert (await asyncio.wait_for(task, 4.0)).status_code == 204  # the whole wait, no wake
    assert (await listed(w, w.bob, f"?after_token={token}")).status_code == 204
    # a player joins: woken, and the token is new
    task = asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=10"))
    await asyncio.sleep(0.3)
    await join(w, w.carol, room)
    r = await asyncio.wait_for(task, 2.0)
    assert len(wakes) == 1  # the join publishes once
    del hub.publish_group  # back to the class method
    assert r.status_code == 200 and r.json()["rooms"][0]["player_count"] == 2
    token = r.json()["token"]
    # the game finishes: woken
    task = asyncio.create_task(listed(w, w.bob, f"?after_token={token}&wait=10"))
    await asyncio.sleep(0.3)
    await act(w, w.alice, room, w.a, "finish")
    r = await asyncio.wait_for(task, 2.0)
    assert r.status_code == 200 and r.json()["rooms"] == []  # a finished room is not open


async def test_an_adult_room_goes_back_to_the_lobby_after_again_when_a_confirmation_ended(
    w: World,
) -> None:
    svc = w.api.app.state.games
    svc.adult = lambda game: True
    svc.items = lambda game, level: PACKS.items(game, "friends")
    ENGINES["truth_dare"].levels = ("family", "friends", "ruthless", "adult")
    try:
        for user in (w.alice, w.carol, w.bob):
            await confirm_adult(user)
        room = (await new_room(w, w.alice, "truth_dare", level="adult")).json()
        assert (await join(w, w.carol, room)).json()["status"] == "playing"
        await w.api.sql(
            "UPDATE game_rooms SET status = 'finished' WHERE id = CAST(:i AS uuid)", i=room["id"]
        )
        await withdraw_adult(w.carol)
        again = await w.alice.post(f"{w.base()}/rooms/{room['id']}/again", {})
        assert again.status_code == 200, again.text
        assert again.json()["status"] == "lobby"
        # a confirmed member joins this lobby: not refused because of carol, the room waits
        joined = await join(w, w.bob, room)
        assert joined.json()["status"] == "lobby"
        # `start` of the host stays strict
        refused = await start(w, w.alice, room, expect=403)
        assert error(refused) == (403, "adult_confirmation_required")
    finally:
        ENGINES["truth_dare"].levels = ("family", "friends", "ruthless")
        svc.adult = lambda game: False


async def test_a_member_who_left_the_group_cannot_be_invited(w: World) -> None:
    _, eve_id = await w.member("eve")
    assert (await new_room(w, w.alice, invite_person_ids=[eve_id])).status_code == 201
    assert (await w.alice.remove(w.group, eve_id)).status_code == 204
    r = await new_room(w, w.alice, invite_person_ids=[w.b, eve_id])
    assert error(r) == INVALID


async def test_settings_in_a_running_room_keep_their_owner_and_their_band_rules(
    w: World,
) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    await join(w, w.bob, room)
    await join(w, w.alice, room, w.kid)
    path = f"{w.base()}/rooms/{room['id']}/players"
    # a member is an adult: below adult is refused, also in a game that runs
    r = await w.bob.patch(f"{path}/{w.b}", {"band": "child"})
    assert error(r) == INVALID
    # the band of a dependent belongs to the phone of its guardian, not to another member
    r = await w.bob.patch(f"{path}/{w.kid}", {"band": "teen"})
    assert error(r) == NOT_ALLOWED
    # the guardian can
    assert (await w.alice.patch(f"{path}/{w.kid}", {"band": "teen"})).status_code == 200


async def test_a_phone_cannot_act_for_the_guest_of_another_phone(w: World) -> None:
    room = (await new_room(w, w.alice, "chance", options={"mode": "dice"})).json()
    await join(w, w.bob, room)
    r = await w.alice.post(f"{w.base()}/rooms/{room['id']}/guests", {"name": "Guest"})
    guest = next(p["id"] for p in r.json()["players"] if p["guest"])
    # the turn is alice's; bob is neither the guest's phone nor the owner of the turn
    assert error(await act(w, w.bob, room, guest, "roll")) == NOT_ALLOWED
    assert error(await act(w, w.bob, room, w.a, "roll")) == NOT_ALLOWED


async def test_list_waiters_are_capped_per_user_over_all_groups_and_spare_room_waiters(
    w: World,
) -> None:
    hub = RoomHub(w.api.redis)
    await hub.start()
    try:
        user = uuid.uuid4()
        room_waiter = hub.register(uuid.uuid4(), user)
        assert room_waiter is not None
        lists = [hub.register_list(uuid.uuid4(), user) for _ in range(6)]
        assert [x.displaced for x in lists if x] == [True, True, False, False, False, False]
        assert len(hub._lists) == 4 and not room_waiter.displaced
        assert hub._count == 5
        other = hub.register_list(uuid.uuid4(), uuid.uuid4())  # another user is not touched
        assert other is not None and not any(x.displaced for x in lists[2:] if x)
    finally:
        await hub.stop()


async def test_every_reread_of_a_list_without_a_waiter_is_a_charged_read(w: World) -> None:
    svc = w.api.app.state.games
    await new_room(w, w.alice, "truth_dare")
    token = (await listed(w, w.bob)).json()["token"]
    charged: list[int] = []
    reads: list[int] = []
    limit, rooms = svc._limit_read, svc._rooms

    async def counted_limit(member):  # noqa: ANN001, ANN202
        charged.append(1)
        await limit(member)

    async def counted_rooms(member):  # noqa: ANN001, ANN202
        reads.append(1)
        return await rooms(member)

    svc._limit_read, svc._rooms = counted_limit, counted_rooms
    old, svc.hub = svc.hub, RoomHub(w.api.redis, total=0)  # no place to wait
    await svc.hub.start()
    try:
        r = await listed(w, w.bob, f"?after_token={token}&wait=3")
        assert r.status_code == 204
        assert len(reads) >= 2 and len(charged) == len(reads)
    finally:
        await svc.hub.stop()
        svc.hub = old
        svc._limit_read, svc._rooms = limit, rooms
