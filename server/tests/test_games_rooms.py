"""Party game rooms over HTTP (ADR-0016, contract/games.md section 2): opening, joining, leaving,
the rules for players, starting, actions, the secrets, limits and the contract.

The engine is the fake of ``tests/games_helpers.py``; the real ones are tested with their own
change. Two groups are in play: a member of group B must never touch a room of group A."""

import asyncio
import json
import uuid
from dataclasses import fields
from types import SimpleNamespace

import httpx
import pytest
import yaml

from app.errors import ApiError
from app.games import store
from app.games.service import check_body_json, default_band, valid_json
from app.games.store import MAX_STATE_BYTES, state_fits
from app.groups.membership import Person
from app.main import create_app
from app.settings import Settings
from tests.conftest import AuthApi, DbEnv, set_enforcement, wipe
from tests.games_helpers import (
    World,
    act,
    confirm_adult,
    get_room,
    join,
    leaked,
    lobby_of_three,
    make_world,
    open_room,
    playing_pair,
    secret_of,
    start,
)
from tests.groups_helpers import UNKNOWN, User, error
from tests.test_contract import CONTRACT
from tests.test_media_gating import buy_media

NOT_FOUND = (404, "not_found")
NOT_ALLOWED = (403, "not_allowed")
WRONG_PHASE = (409, "wrong_phase")
INVALID = (422, "invalid_action")
ROOM_KEYS = {
    "id",
    "group_id",
    "game",
    "level",
    "status",
    "rev",
    "now",
    "deadline",
    "host_id",
    "is_host",
    "my_player_ids",
    "players",
    "options",
    "name",
    "invited_person_ids",
    "view",
}
PLAYER_KEYS = {
    "id",
    "name",
    "dependent",
    "guest",
    "band",
    "nokhodi",
    "driver",
    "team",
    "score",
    "left",
}
FAKE = {
    "game": "fake",
    "levels": ["family", "friends"],
    "locked_levels": [],
    "level_rules": {},
    "min_players": 2,
    "max_players": 4,
}


@pytest.fixture(autouse=True)
async def clean_games(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
    await wipe(
        db_env.admin_url,
        "TRUNCATE game_rooms, event_chat_unlocks, billing_purchase_tokens, billing_purchases, "
        "entitlement_grants CASCADE",
    )


@pytest.fixture
async def w(api: AuthApi) -> World:
    return await make_world(api)


def player_ids(room: dict) -> list[str]:
    return [p["id"] for p in room["players"]]


def player(room: dict, person: str) -> dict:
    return next(p for p in room["players"] if p["id"] == person)


def stable(room: dict) -> dict:
    """A room without the clock of the server."""
    return {k: v for k, v in room.items() if k != "now"}


async def patch(w: World, user: User, room: dict, person: str, **body: object) -> httpx.Response:
    return await user.patch(f"{w.base()}/rooms/{room['id']}/players/{person}", body)


async def leave(w: World, user: User, room: dict, *people: str) -> httpx.Response:
    body = {"player_ids": list(people)} if people else None
    return await user.post(f"{w.base()}/rooms/{room['id']}/leave", body)


async def again(w: World, user: User, room: dict) -> httpx.Response:
    return await user.post(f"{w.base()}/rooms/{room['id']}/again", {})


async def stored(w: World, sql: str) -> object:
    """One value of the single room of the test, as the superuser sees it."""
    return (await w.api.sql(sql))[0][0]


# ---------------------------------------------------------------- the catalog and opening
async def test_the_catalog_lists_the_games(w: World) -> None:
    r = await w.bob.get(w.base())
    assert r.status_code == 200
    assert r.json() == {
        "can_open": True,
        "fal_iraj": "unavailable",
        "adult_confirmed": False,
        "games": [FAKE],
    }


async def test_the_catalog_shows_locked_and_open_levels_and_the_rules(w: World) -> None:
    svc = w.api.app.state.games
    w.engine.levels = ("family", "friends", "ruthless", "adult")
    w.engine.level_rules = {"ruthless": ["one", "two", "three"]}
    try:
        game = (await w.bob.get(w.base())).json()["games"][0]
        assert game["levels"] == ["family", "friends", "ruthless"]
        assert game["locked_levels"] == ["adult"]
        assert game["level_rules"] == {"ruthless": ["one", "two", "three"]}
        # Adult refused without a pack; ruthless is a normal level; adult works with a pack.
        r = await w.alice.post(f"{w.base()}/rooms", {"game": "fake", "level": "adult"})
        assert error(r) == (403, "level_not_allowed")
        room = await open_room(w, w.alice, level="ruthless")
        assert room["level"] == "ruthless"
        svc.adult = lambda game: game == "fake"
        game = (await w.bob.get(w.base())).json()["games"][0]
        assert game["levels"] == ["family", "friends", "ruthless", "adult"]
        assert game["locked_levels"] == []
        await confirm_adult(w.alice)
        room = await open_room(w, w.alice, level="adult")
        assert room["level"] == "adult"
    finally:
        svc.adult = lambda game: False
        del w.engine.levels
        del w.engine.level_rules


async def test_a_level_the_game_does_not_have_is_refused(w: World) -> None:
    r = await w.alice.post(f"{w.base()}/rooms", {"game": "fake", "level": "ruthless"})
    assert error(r) == INVALID
    w.api.app.state.games.adult = lambda game: True
    try:  # an adult pack does not give the level to a game whose engine has no such level
        r = await w.alice.post(f"{w.base()}/rooms", {"game": "fake", "level": "adult"})
        assert error(r) == (403, "level_not_allowed")
    finally:
        w.api.app.state.games.adult = lambda game: False


async def test_opening_a_room(w: World) -> None:
    room = await open_room(w, w.alice, rounds=3)
    assert set(room) == ROOM_KEYS
    assert (room["game"], room["level"]) == ("fake", "family")
    assert (room["status"], room["rev"]) == ("lobby", 1)
    assert room["view"] is None and room["deadline"] is None and isinstance(room["now"], int)
    assert room["group_id"] == w.group["id"]
    assert (room["host_id"], room["is_host"], room["my_player_ids"]) == (w.a, True, [w.a])
    assert room["options"] == {"rounds": 3, "deadline_ms": 30000}
    assert set(room["players"][0]) == PLAYER_KEYS
    assert room["players"] == [
        {
            "id": w.a,
            "name": "alice",
            "dependent": False,
            "guest": False,
            "band": "adult",
            "nokhodi": False,
            "driver": False,
            "team": None,
            "score": 0,
            "left": False,
        }
    ]
    summary = {
        "id": room["id"],
        "game": "fake",
        "level": "family",
        "status": "lobby",
        "host_id": w.a,
        "host_name": "alice",
        "name": None,
        "options": {"rounds": 3, "deadline_ms": 30000},
        "player_count": 1,
        "joined": True,
        "invited": False,
    }
    listed = (await w.alice.get(f"{w.base()}/rooms")).json()
    assert listed["rooms"] == [summary] and isinstance(listed["token"], str)
    seen = (await w.bob.get(f"{w.base()}/rooms")).json()
    # The token hashes the summaries as the caller sees them: `joined` differs, so it does too.
    assert seen["rooms"] == [summary | {"joined": False}] and seen["token"] != listed["token"]


_OPEN = {"game": "fake", "level": "family"}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"game": "fake", "level": "adult"}, (403, "level_not_allowed")),
        ({"game": "nope", "level": "family"}, INVALID),
        ({"game": "fake", "level": "other"}, INVALID),
        (_OPEN | {"options": {"rounds": 9}}, INVALID),
        (_OPEN | {"options": {"unknown": 1}}, INVALID),
        # Three levels deep, a NUL character that the database cannot store, and too big.
        (_OPEN | {"options": {"rounds": {"a": {"b": 1}}}}, INVALID),
        (_OPEN | {"options": {"rounds": "a\u0000b"}}, INVALID),
        (_OPEN | {"options": {"deadline_ms": "x" * 9000}}, INVALID),
    ],
)
async def test_a_room_that_cannot_be_opened(w: World, body: dict, expected: tuple) -> None:
    r = await w.alice.post(f"{w.base()}/rooms", body)
    assert error(r) == expected
    assert (await w.alice.get(f"{w.base()}/rooms")).json()["rooms"] == []


async def test_a_body_that_does_not_match_the_schema_is_422(w: World) -> None:
    for body in ({"game": "fake"}, _OPEN | {"extra": 1}, {"game": "", "level": "family"}):
        assert (await w.alice.post(f"{w.base()}/rooms", body)).status_code == 422
    assert (await w.alice.get(f"{w.base()}/rooms")).json()["rooms"] == []


async def test_every_call_needs_a_signed_in_user(w: World) -> None:
    for method, path in (
        ("GET", w.base()),
        ("GET", f"{w.base()}/rooms"),
        ("POST", f"{w.base()}/rooms"),
        ("GET", f"{w.base()}/rooms/{UNKNOWN}"),
    ):
        r = await w.api.client.request(method, path)
        assert error(r) == (401, "unauthenticated"), (method, path)


# ---------------------------------------------------------------- tenants
async def test_a_member_of_another_group_gets_404_for_every_operation(w: World) -> None:
    room = await lobby_of_three(w)
    rid, snapshot = room["id"], stable((await get_room(w, w.alice, room)).json())
    action = {"action_id": str(uuid.uuid4()), "player_id": w.a, "type": "add", "data": {"by": 1}}
    own = [("GET", "", None), ("GET", "/rooms", None), ("POST", "/rooms", _OPEN)]
    in_room = [
        ("GET", f"/rooms/{rid}", None),
        ("GET", f"/rooms/{rid}?after_rev=1&wait=1", None),
        ("DELETE", f"/rooms/{rid}", None),
        ("POST", f"/rooms/{rid}/join", {}),
        ("POST", f"/rooms/{rid}/leave", {}),
        ("PATCH", f"/rooms/{rid}/players/{w.a}", {"nokhodi": True}),
        ("POST", f"/rooms/{rid}/start", {}),
        ("POST", f"/rooms/{rid}/actions", action),
        ("POST", f"/rooms/{rid}/again", {}),
    ]
    for method, suffix, payload in own + in_room:
        # The path of group A: dave is not a member at all.
        r = await w.dave.call(method, f"{w.base()}{suffix}", payload)
        assert error(r) == NOT_FOUND, (method, suffix)
    for method, suffix, payload in in_room:
        # The path of his own group, with the room of group A.
        r = await w.dave.call(method, f"{w.base(w.other)}{suffix}", payload)
        assert error(r) == NOT_FOUND, (method, suffix)
    assert stable((await get_room(w, w.alice, room)).json()) == snapshot
    assert (await w.dave.get(f"{w.base(w.other)}/rooms")).json()["rooms"] == []


async def test_the_room_of_a_group_is_not_listed_in_another(w: World) -> None:
    await open_room(w, w.alice)
    assert (await w.dave.get(f"{w.base(w.other)}/rooms")).json()["rooms"] == []
    assert (await w.dave.post(f"{w.base(w.other)}/rooms", _OPEN)).status_code == 201
    assert len((await w.alice.get(f"{w.base()}/rooms")).json()["rooms"]) == 1


# ---------------------------------------------------------------- joining
async def test_joining_a_room(w: World) -> None:
    room = await open_room(w, w.alice)
    joined = (await join(w, w.bob, room)).json()
    assert joined["rev"] == 2 and player_ids(joined) == [w.a, w.b]
    assert (joined["my_player_ids"], joined["is_host"]) == ([w.b], False)
    assert player(joined, w.b)["name"] == "bob"
    # Joining twice changes nothing: not even the revision.
    assert (await join(w, w.bob, room)).json()["rev"] == 2
    seen = (await get_room(w, w.alice, room)).json()
    assert (seen["rev"], player_ids(seen)) == (2, [w.a, w.b])


async def test_joining_with_the_dependents_of_the_phone(w: World) -> None:
    room = await open_room(w, w.alice)
    teen = (await w.alice.dependent(w.group, "Teen", 800))["id"]
    joined = (await join(w, w.alice, room, w.kid, teen)).json()
    bands = {p["id"]: (p["band"], p["dependent"]) for p in joined["players"]}
    assert bands == {w.a: ("adult", False), w.kid: ("child", True), teen: ("teen", True)}
    assert joined["my_player_ids"] == [w.a, w.kid, teen]
    small = (await w.alice.dependent(w.group, "Small", 300))["id"]
    full = (await w.alice.dependent(w.group, "Full", 1000))["id"]
    # Three players are in; two more would be five of at most four: refused whole.
    assert error(await join(w, w.alice, room, small, full, expect=409)) == (409, "room_full")
    assert player_ids((await get_room(w, w.alice, room)).json()) == [w.a, w.kid, teen]
    assert player((await join(w, w.alice, room, small)).json(), small)["band"] == "small"


async def test_joining_with_a_player_the_phone_does_not_control(w: World) -> None:
    room = await open_room(w, w.alice)
    assert error(await join(w, w.bob, room, w.kid, expect=403)) == NOT_ALLOWED
    assert error(await join(w, w.bob, room, w.a, expect=403)) == NOT_ALLOWED
    assert error(await join(w, w.bob, room, w.b, w.c, expect=403)) == NOT_ALLOWED
    # A person of another group is not a person of this one.
    assert error(await join(w, w.bob, room, w.d, expect=404)) == NOT_FOUND
    assert error(await join(w, w.bob, room, UNKNOWN, expect=404)) == NOT_FOUND
    assert player_ids((await get_room(w, w.alice, room)).json()) == [w.a]


async def test_the_room_has_room_for_max_players_only(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    await join(w, w.carol, room)
    await join(w, w.alice, room, w.kid)  # four players
    extra, _ = await w.member("eve")
    r = await extra.post(f"{w.base()}/rooms/{room['id']}/join")
    assert error(r) == (409, "room_full")


async def test_joining_a_started_game_needs_a_game_that_allows_it(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    await start(w, w.alice, room)
    assert error(await join(w, w.carol, room, expect=409)) == WRONG_PHASE
    w.engine.late_join = True
    late = (await join(w, w.carol, room)).json()
    assert player_ids(late) == [w.a, w.b, w.c]
    assert secret_of(late, w.c) and secret_of(late, w.a) is None
    # Nobody gets in once the game is over.
    await act(w, w.alice, room, w.a, "finish")
    extra, _ = await w.member("eve")
    assert error(await extra.post(f"{w.base()}/rooms/{room['id']}/join")) == WRONG_PHASE


async def test_a_phone_is_in_one_room_of_a_group(w: World) -> None:
    first = await open_room(w, w.alice)
    second = await open_room(w, w.bob)
    # Joining the second room leaves the first, which is then empty and gone.
    joined = (await join(w, w.alice, second)).json()
    assert player_ids(joined) == [w.b, w.a]
    assert (await get_room(w, w.alice, first)).status_code == 404
    listed = (await w.alice.get(f"{w.base()}/rooms")).json()["rooms"]
    assert [r["id"] for r in listed] == [second["id"]]
    # Opening a room leaves the room the phone is in; bob is the host there and stays so.
    third = await open_room(w, w.alice)
    left = (await get_room(w, w.bob, second)).json()
    assert (player_ids(left), left["host_id"], left["is_host"]) == ([w.b], w.b, True)
    assert third["id"] != second["id"]


async def test_a_phone_in_a_game_leaves_it_when_it_joins_another_room(w: World) -> None:
    game = await playing_pair(w)
    other = await open_room(w, w.carol)
    await join(w, w.alice, other)
    gone = (await get_room(w, w.bob, game)).json()
    assert player(gone, w.a)["left"] and not player(gone, w.b)["left"]
    # One player is below the minimum of two: the game is over, and bob hosts it.
    assert (gone["status"], gone["host_id"]) == ("finished", w.b)


# ---------------------------------------------------------------- leaving
async def test_leaving_a_lobby_and_the_host_handover(w: World) -> None:
    room = await lobby_of_three(w)
    assert (await leave(w, w.alice, room)).status_code == 204
    after = (await get_room(w, w.bob, room)).json()
    assert (player_ids(after), after["host_id"], after["is_host"]) == ([w.b, w.c], w.b, True)
    assert (await get_room(w, w.carol, room)).json()["is_host"] is False
    assert (await leave(w, w.bob, room)).status_code == 204
    assert (await get_room(w, w.carol, room)).json()["host_id"] == w.c
    assert (await leave(w, w.carol, room)).status_code == 204
    # The last player left: the room is gone.
    assert (await get_room(w, w.carol, room)).status_code == 404


async def test_leaving_with_named_players(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.alice, room, w.kid)
    await join(w, w.bob, room)
    assert error(await leave(w, w.bob, room, w.a)) == NOT_ALLOWED
    assert error(await leave(w, w.alice, room, w.c)) == NOT_FOUND
    assert (await leave(w, w.alice, room, w.kid)).status_code == 204
    after = (await get_room(w, w.alice, room)).json()
    assert player_ids(after) == [w.a, w.b] and after["my_player_ids"] == [w.a]
    # A phone that is not in the room leaves nothing, and that is fine.
    assert (await leave(w, w.carol, room)).status_code == 204


async def test_leaving_a_game_skips_the_player_and_a_small_game_finishes(w: World) -> None:
    room = await lobby_of_three(w)
    await start(w, w.alice, room)
    assert (await leave(w, w.bob, room)).status_code == 204
    after = (await get_room(w, w.alice, room)).json()
    assert after["status"] == "playing" and player_ids(after) == [w.a, w.b, w.c]
    assert [p["left"] for p in after["players"]] == [False, True, False]
    # Bob is skipped: he may not play any more, and the others can.
    assert error(await act(w, w.bob, room, w.b)) == WRONG_PHASE
    assert (await act(w, w.alice, room, w.a)).status_code == 200
    # Two players are the minimum: with the next one gone the game is over.
    assert (await leave(w, w.carol, room)).status_code == 204
    done = (await get_room(w, w.alice, room)).json()
    assert done["status"] == "finished" and done["deadline"] is None


async def test_the_host_of_a_game_who_leaves_hands_over(w: World) -> None:
    room = await lobby_of_three(w)
    await start(w, w.alice, room)
    await leave(w, w.alice, room)
    after = (await get_room(w, w.bob, room)).json()
    assert (after["host_id"], after["is_host"]) == (w.b, True)
    assert error(await start(w, w.alice, room, expect=403)) == NOT_ALLOWED
    assert (await start(w, w.bob, room)).json()["status"] == "playing"  # idempotent for the host


# ---------------------------------------------------------------- players
async def test_the_host_and_the_phone_of_a_player_change_it(w: World) -> None:
    room = await lobby_of_three(w)
    r = await patch(w, w.alice, room, w.b, team=1)
    assert r.status_code == 200 and player(r.json(), w.b)["team"] == 1
    mine = player((await patch(w, w.bob, room, w.b, nokhodi=True, team=0)).json(), w.b)
    assert (mine["nokhodi"], mine["team"]) == (True, 0)
    # team: null takes the player out of the team; a key that is left out changes nothing.
    mine = player((await patch(w, w.bob, room, w.b, team=None)).json(), w.b)
    assert (mine["nokhodi"], mine["team"]) == (True, None)
    assert (await patch(w, w.bob, room, w.b)).status_code == 200
    # Nobody else may.
    assert error(await patch(w, w.carol, room, w.b, team=1)) == NOT_ALLOWED
    assert error(await patch(w, w.bob, room, w.a, team=1)) == NOT_ALLOWED
    assert error(await patch(w, w.bob, room, w.d, team=1)) == NOT_FOUND
    assert error(await patch(w, w.bob, room, UNKNOWN, team=1)) == NOT_FOUND


async def test_only_a_dependent_gets_a_band_below_adult(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.alice, room, w.kid)
    await join(w, w.bob, room)
    # A member is an adult, also when the host asks.
    for user, person in ((w.alice, w.b), (w.bob, w.b), (w.alice, w.a)):
        assert error(await patch(w, user, room, person, band="teen")) == INVALID
    for band in ("teen", "small", "adult"):
        r = await patch(w, w.alice, room, w.kid, band=band)
        assert player(r.json(), w.kid)["band"] == band
    # The phone of another member does not control the dependent.
    assert error(await patch(w, w.bob, room, w.kid, band="teen")) == NOT_ALLOWED
    # A value that is no band is a body error.
    assert (await patch(w, w.alice, room, w.kid, band="giant")).status_code == 422


async def test_only_the_phone_of_the_guardian_sets_the_band_of_a_dependent(w: World) -> None:
    room = await open_room(w, w.bob)
    await join(w, w.alice, room, w.a, w.kid)
    # Bob hosts and does not control the dependent, whose weight says `child`.
    for band in ("small", "child", "teen", "adult"):
        assert error(await patch(w, w.bob, room, w.kid, band=band)) == NOT_ALLOWED
    assert player((await get_room(w, w.bob, room)).json(), w.kid)["band"] == "child"
    # The host may still change the rest, and a refused band changes nothing else.
    assert (await patch(w, w.bob, room, w.kid, nokhodi=True)).status_code == 200
    assert error(await patch(w, w.bob, room, w.kid, band="small", nokhodi=False)) == NOT_ALLOWED
    kid = player((await get_room(w, w.bob, room)).json(), w.kid)
    assert kid["band"] == "child" and kid["nokhodi"] is True
    for band in ("adult", "small", "teen"):
        r = await patch(w, w.alice, room, w.kid, band=band)
        assert r.status_code == 200 and player(r.json(), w.kid)["band"] == band


# ---------------------------------------------------------------- guests
async def guest(w: World, user: User, room: dict, name: str = "Mina", **body: object):
    return await user.post(f"{w.base()}/rooms/{room['id']}/guests", {"name": name, **body})


async def test_the_phone_that_brings_a_guest_plays_for_them(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    r = await guest(w, w.bob, room, "  Mina J ", band="child")
    assert r.status_code == 200, r.text
    mina = next(p for p in r.json()["players"] if p["guest"])
    assert (mina["name"], mina["band"], mina["dependent"]) == ("Mina J", "child", True)
    assert r.json()["my_player_ids"] == [w.b, mina["id"]]
    seen = (await get_room(w, w.alice, room)).json()
    assert player(seen, mina["id"])["name"] == "Mina J" and seen["my_player_ids"] == [w.a]
    # The level belongs to the phone of the guest, the host cannot set it.
    assert error(await patch(w, w.alice, room, mina["id"], band="teen")) == NOT_ALLOWED
    assert (await patch(w, w.bob, room, mina["id"], band="teen")).status_code == 200
    playing = (await start(w, w.alice, room)).json()
    assert not leaked(playing, mina["id"])
    mine = (await get_room(w, w.bob, room)).json()
    assert secret_of(mine, mina["id"]) and secret_of(mine, w.a) is None
    assert error(await act(w, w.alice, room, mina["id"])) == NOT_ALLOWED
    assert (await act(w, w.bob, room, mina["id"])).status_code == 200
    # A guest is nobody in the group and leaves with the phone.
    people = (await w.alice.get(f"/v1/groups/{w.group['id']}/people")).text
    assert "Mina" not in people
    assert (await leave(w, w.bob, room)).status_code == 204
    left = (await get_room(w, w.alice, room)).json()
    assert player(left, mina["id"])["left"] and left["my_player_ids"] == [w.a]


async def test_who_may_bring_a_guest(w: World) -> None:
    room = await open_room(w, w.alice)
    assert error(await guest(w, w.carol, room)) == NOT_ALLOWED  # not in the room
    assert error(await guest(w, w.dave, room)) == NOT_FOUND  # not in the group
    for bad in ("", "   ", "a\u0000b", "x" * 65):
        assert (await guest(w, w.alice, room, bad)).status_code == 422, bad
    assert (await guest(w, w.alice, room, band="giant")).status_code == 422
    for name in ("g1", "علی\u200cرضا", "g3"):  # with the half-space of Persian
        assert (await guest(w, w.alice, room, name)).status_code == 200
    assert error(await guest(w, w.alice, room)) == (409, "room_full")
    await start(w, w.alice, room)
    assert error(await guest(w, w.alice, room)) == WRONG_PHASE


async def test_a_guest_goes_with_the_phone_to_another_room(w: World) -> None:
    first = await lobby_of_three(w)
    mina = next(p for p in (await guest(w, w.bob, first)).json()["players"] if p["guest"])
    second = await open_room(w, w.bob)
    assert player_ids((await get_room(w, w.alice, first)).json()) == [w.a, w.c]
    # An id of a guest is worth nothing in another room.
    r = await w.bob.post(f"{w.base()}/rooms/{second['id']}/join", {"player_ids": [mina["id"]]})
    assert error(r) == NOT_FOUND


async def test_again_keeps_the_guest_with_the_name(w: World) -> None:
    room = await open_room(w, w.alice)
    mina = next(p for p in (await guest(w, w.alice, room)).json()["players"] if p["guest"])
    await start(w, w.alice, room)
    assert (await act(w, w.alice, room, w.a, "finish")).status_code == 200
    back = (await again(w, w.alice, room)).json()
    assert back["status"] == "lobby" and player(back, mina["id"])["name"] == "Mina"


async def test_the_driver_flag(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    r = await patch(w, w.alice, room, w.b, driver=True)
    assert player(r.json(), w.b)["driver"] is True
    assert error(await patch(w, w.bob, room, w.a, driver=True)) == NOT_ALLOWED
    await start(w, w.alice, room)
    assert error(await patch(w, w.alice, room, w.b, driver=False)) == WRONG_PHASE


async def test_a_team_needs_a_game_with_teams_and_a_known_team(w: World) -> None:
    room = await lobby_of_three(w)
    assert (await patch(w, w.alice, room, w.b, team=2)).status_code == 422
    w.engine.teams = False
    assert error(await patch(w, w.alice, room, w.b, team=1)) == INVALID
    assert (await patch(w, w.alice, room, w.b, team=None)).status_code == 200


async def test_band_nokhodi_and_team_change_only_in_the_lobby(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.alice, room, w.kid)
    await join(w, w.bob, room)
    await start(w, w.alice, room)
    for change in ({"band": "teen"}, {"nokhodi": True}, {"team": 1}):
        assert error(await patch(w, w.alice, room, w.kid, **change)) == WRONG_PHASE
    # Nothing to change is not a change.
    assert (await patch(w, w.alice, room, w.kid)).status_code == 200
    assert player((await get_room(w, w.alice, room)).json(), w.kid)["band"] == "child"


# ---------------------------------------------------------------- starting
async def test_starting_a_game(w: World) -> None:
    room = await open_room(w, w.alice)
    assert error(await start(w, w.alice, room, expect=409)) == (409, "not_enough_players")
    await join(w, w.bob, room)
    assert error(await start(w, w.bob, room, expect=403)) == NOT_ALLOWED
    started = (await start(w, w.alice, room)).json()
    assert started["status"] == "playing" and started["rev"] == room["rev"] + 2
    assert started["view"]["phase"] == "play" and started["view"]["n"] == 0
    assert isinstance(started["deadline"], int) and started["deadline"] > started["now"]
    # A start of a room that already plays is not an error: the room is the answer.
    again = (await start(w, w.alice, room)).json()
    assert again["status"] == "playing" and again["rev"] == started["rev"]
    assert error(await start(w, w.bob, room, expect=403)) == NOT_ALLOWED


async def test_the_options_and_the_players_reach_the_engine(w: World) -> None:
    room = await open_room(w, w.alice, deadline_ms=5000)
    await join(w, w.bob, room)
    await patch(w, w.alice, room, w.b, team=1)
    started = (await start(w, w.alice, room)).json()
    assert started["deadline"] - started["now"] == 5000
    assert started["options"] == {"rounds": 2, "deadline_ms": 5000}
    state = json.loads(await stored(w, "SELECT state::text FROM game_rooms"))
    assert state["teams"] == {w.a: None, w.b: 1}
    assert state["bands"] == {w.a: "adult", w.b: "adult"}


# ---------------------------------------------------------------- actions
async def test_an_action_changes_the_game_for_everyone(w: World) -> None:
    room = await playing_pair(w)
    r = await act(w, w.alice, room, w.a)
    assert r.status_code == 200
    assert (r.json()["rev"], r.json()["view"]["n"]) == (room["rev"] + 1, 1)
    seen = (await get_room(w, w.bob, room)).json()
    assert (seen["rev"], seen["view"]["n"]) == (room["rev"] + 1, 1)
    scored = (await act(w, w.bob, room, w.b, "score")).json()
    assert {p["id"]: p["score"] for p in scored["players"]} == {w.a: 0, w.b: 1}


async def test_a_phone_acts_only_for_its_own_players(w: World) -> None:
    room = await playing_pair(w)
    before = stable((await get_room(w, w.alice, room)).json())
    # The player of another phone: whatever the request says.
    assert error(await act(w, w.bob, room, w.a)) == NOT_ALLOWED
    # A person of the group who does not play, and a person of another group.
    assert error(await act(w, w.bob, room, w.c)) == NOT_FOUND
    assert error(await act(w, w.alice, room, w.kid)) == NOT_FOUND
    assert error(await act(w, w.alice, room, w.d)) == NOT_FOUND
    assert stable((await get_room(w, w.alice, room)).json()) == before
    # Alice plays for her dependent once it has joined; bob still may not.
    w.engine.late_join = True
    await join(w, w.alice, room, w.kid)
    assert (await act(w, w.alice, room, w.kid, "score")).status_code == 200
    assert error(await act(w, w.bob, room, w.kid)) == NOT_ALLOWED


async def test_a_repeated_action_changes_nothing(w: World) -> None:
    room = await playing_pair(w)
    action = str(uuid.uuid4())
    first = (await act(w, w.alice, room, w.a, action_id=action)).json()
    repeat = await act(w, w.alice, room, w.a, action_id=action)
    assert repeat.status_code == 200
    assert (repeat.json()["rev"], repeat.json()["view"]["n"]) == (first["rev"], 1)
    # Another action with the same effect is a new one.
    assert (await act(w, w.alice, room, w.a)).json()["view"]["n"] == 2
    # The phone of another player cannot use the id to get anything.
    assert error(await act(w, w.bob, room, w.a, action_id=action)) == NOT_ALLOWED


async def test_only_the_last_50_action_ids_are_remembered(w: World) -> None:
    room = await playing_pair(w)
    first = str(uuid.uuid4())
    await act(w, w.alice, room, w.a, action_id=first)
    for _ in range(50):
        await act(w, w.alice, room, w.a)
    assert await stored(w, "SELECT jsonb_array_length(recent_actions) FROM game_rooms") == 50
    # The first one has been forgotten, so it counts again.
    assert (await act(w, w.alice, room, w.a, action_id=first)).json()["view"]["n"] == 52


async def test_two_actions_at_once_both_count(w: World) -> None:
    room = await playing_pair(w)
    first, second = await asyncio.gather(act(w, w.alice, room, w.a), act(w, w.bob, room, w.b))
    assert first.status_code == second.status_code == 200
    final = (await get_room(w, w.alice, room)).json()
    assert (final["rev"], final["view"]["n"]) == (room["rev"] + 2, 2)
    # And many more.
    many = await asyncio.gather(
        *(act(w, w.alice if i % 2 else w.bob, room, w.a if i % 2 else w.b) for i in range(8))
    )
    assert [r.status_code for r in many] == [200] * 8
    final = (await get_room(w, w.alice, room)).json()
    assert (final["rev"], final["view"]["n"]) == (room["rev"] + 10, 10)


async def test_the_engine_decides_what_an_action_may_be(w: World) -> None:
    room = await playing_pair(w)
    assert error(await act(w, w.alice, room, w.a, "bogus")) == INVALID
    assert error(await act(w, w.alice, room, w.a, "add", {"by": "x"})) == INVALID
    assert error(await act(w, w.alice, room, w.a, "add", {})) == INVALID
    done = (await act(w, w.alice, room, w.a, "finish")).json()
    assert done["status"] == "finished" and done["deadline"] is None
    assert error(await act(w, w.alice, room, w.a)) == WRONG_PHASE
    # A refused action changes nothing.
    assert (await get_room(w, w.bob, room)).json()["rev"] == done["rev"]


async def test_an_action_needs_a_game_that_is_playing(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    assert error(await act(w, w.alice, room, w.a)) == WRONG_PHASE


async def test_the_data_of_an_action_is_bounded(w: World) -> None:
    room = await playing_pair(w)
    before = (await get_room(w, w.alice, room)).json()["rev"]
    big = {"by": 1, "text": "a" * 9000}
    deep = {"by": 1, "x": {"y": {"z": 1}}}
    nul = {"by": 1, "x": "a\u0000b"}
    for data in (big, deep, nul, {"by": 1, "list": [[1]]}):
        assert error(await act(w, w.alice, room, w.a, "add", data)) == INVALID
    # A body that is not an object is a body error, never a 500.
    r = await w.alice.post(
        f"{w.base()}/rooms/{room['id']}/actions",
        {"action_id": str(uuid.uuid4()), "player_id": w.a, "type": "add", "data": []},
    )
    assert r.status_code == 422
    assert (await get_room(w, w.alice, room)).json()["rev"] == before
    ok = {"by": 1, "x": {"y": 1}, "z": [1, 2, 3]}
    assert (await act(w, w.alice, room, w.a, "add", ok)).status_code == 200


def test_the_limits_of_a_body() -> None:
    assert valid_json({"a": {"b": 1}, "c": [1, "x", None, True, 1.5]})
    assert not valid_json({"a": {"b": [1]}})  # a list at the third level
    assert not valid_json([[[1]]])
    assert not valid_json({"a": float("nan")}) and not valid_json({"a": float("inf")})
    assert not valid_json({"a": "\x00"}) and not valid_json({"\x00": 1})
    check_body_json({"a": "b" * 8000})
    with pytest.raises(ApiError) as excinfo:
        check_body_json({"a": "b" * 8200})
    assert (excinfo.value.status, excinfo.value.code) == INVALID
    with pytest.raises(ApiError):
        check_body_json({"a": {"b": {"c": 1}}})


def test_a_surrogate_is_not_valid_json() -> None:
    assert valid_json({"a": "\U0001f600"})  # a pair that is one character
    for value in ({"a": "\ud800"}, {"a": ["x\udfff"]}, {"\ud800": 1}, {"a": {"\udc00": 1}}):
        assert not valid_json(value), ascii(value)
        with pytest.raises(ApiError) as excinfo:
            check_body_json(value)
        assert (excinfo.value.status, excinfo.value.code) == INVALID


async def test_an_action_with_a_surrogate_is_refused(w: World) -> None:
    room = await playing_pair(w)
    # Sent as an escape: a client library would not encode the character itself.
    for data in ('{"by": 1, "x": "a\\ud800b"}', '{"by": 1, "x": {"\\udfff": 1}}'):
        body = (
            f'{{"action_id": "{uuid.uuid4()}", "player_id": "{w.a}", "type": "add", '
            f'"data": {data}}}'
        )
        r = await w.api.client.post(
            f"{w.base()}/rooms/{room['id']}/actions",
            content=body.encode(),
            headers=w.api.bearer(w.alice.tokens) | {"Content-Type": "application/json"},
        )
        assert error(r) == INVALID, data
    assert (await get_room(w, w.alice, room)).json()["rev"] == room["rev"]


async def test_a_state_that_is_too_large_is_refused_and_the_old_one_stays(w: World) -> None:
    room = await playing_pair(w)
    before = await stored(w, "SELECT state::text FROM game_rooms")
    real = w.engine.apply

    def grow(state: dict, *args: object) -> dict:
        return real(state, *args) | {"pad": "a" * (MAX_STATE_BYTES + 1)}

    w.engine.apply = grow
    assert error(await act(w, w.alice, room, w.a)) == WRONG_PHASE
    assert await stored(w, "SELECT state::text FROM game_rooms") == before
    assert await stored(w, "SELECT rev FROM game_rooms") == room["rev"]
    assert await stored(w, "SELECT jsonb_array_length(recent_actions) FROM game_rooms") == 0
    w.engine.apply = real
    assert (await act(w, w.alice, room, w.a)).status_code == 200


def test_the_size_of_a_state_is_measured_as_the_database_prints_it() -> None:
    frame = len('{"a": ""}')
    assert state_fits({"a": "b" * (MAX_STATE_BYTES - frame)})
    assert not state_fits({"a": "b" * (MAX_STATE_BYTES - frame + 1)})


def test_the_default_band_of_a_dependent() -> None:
    def person(kind: str, weight: int) -> Person:
        guardian = None if kind == "member" else uuid.uuid4()
        return Person(uuid.uuid4(), kind, None, None, None, weight, uuid.uuid4(), guardian, None)

    assert default_band(person("member", 1)) == "adult"
    cases = {1000: "adult", 999: "teen", 700: "teen", 699: "child", 400: "child"}
    cases |= {399: "small", 1: "small"}
    for weight, band in cases.items():
        assert default_band(person("dependent", weight)) == band, weight


async def test_a_failed_action_still_writes_the_deadline_that_was_over(w: World) -> None:
    room = await playing_pair(w, deadline_ms=100)
    await asyncio.sleep(0.3)
    # The deadline has passed: the engine answers wrong_phase, and the pass is written anyway.
    assert error(await act(w, w.alice, room, w.a, "bogus")) == WRONG_PHASE
    after = (await get_room(w, w.bob, room)).json()
    assert (after["view"]["phase"], after["rev"]) == ("timeout", room["rev"] + 1)
    assert after["deadline"] is None


async def test_a_read_passes_the_deadline_and_writes_it_once(w: World) -> None:
    room = await playing_pair(w, deadline_ms=100)
    await asyncio.sleep(0.3)
    first = (await get_room(w, w.bob, room)).json()
    assert (first["view"]["phase"], first["rev"]) == ("timeout", room["rev"] + 1)
    assert (await get_room(w, w.alice, room)).json()["rev"] == first["rev"]


# ---------------------------------------------------------------- again and delete
async def test_again_puts_the_same_players_back_in_the_lobby(w: World) -> None:
    room = await lobby_of_three(w)
    await patch(w, w.alice, room, w.b, team=1)
    await start(w, w.alice, room)
    assert error(await again(w, w.alice, room)) == WRONG_PHASE
    await leave(w, w.carol, room)
    finished = (await act(w, w.alice, room, w.a, "finish")).json()
    assert finished["status"] == "finished"
    assert error(await again(w, w.bob, room)) == NOT_ALLOWED
    r = await again(w, w.alice, room)
    back = r.json()
    assert r.status_code == 200 and back["status"] == "lobby" and back["view"] is None
    # Who left is not taken along; the others keep their team.
    assert player_ids(back) == [w.a, w.b] and player(back, w.b)["team"] == 1
    assert back["rev"] == finished["rev"] + 1 and back["deadline"] is None
    assert (await start(w, w.alice, room)).json()["view"]["n"] == 0


async def test_again_needs_the_right_to_open_a_room(w: World, db_env: DbEnv) -> None:
    room = await playing_pair(w)
    finished = (await act(w, w.alice, room, w.a, "finish")).json()
    await set_enforcement(db_env.admin_url, True)
    assert error(await again(w, w.alice, room)) == (403, "games_locked")
    seen = (await get_room(w, w.alice, room)).json()
    assert (seen["status"], seen["rev"]) == ("finished", finished["rev"])
    await buy_media(db_env, w.alice, kind="chat")
    assert (await again(w, w.alice, room)).json()["status"] == "lobby"


async def test_again_counts_against_the_open_rooms_of_the_group(w: World) -> None:
    room = await playing_pair(w)
    await act(w, w.alice, room, w.a, "finish")
    openers = [(await w.member(f"opener{i}"))[0] for i in range(5)]
    others = [await open_room(w, user) for user in openers]
    assert error(await again(w, w.alice, room)) == (409, "too_many_rooms")
    assert (await get_room(w, w.alice, room)).json()["status"] == "finished"
    assert (await openers[0].delete(f"{w.base()}/rooms/{others[0]['id']}")).status_code == 204
    assert (await again(w, w.alice, room)).json()["status"] == "lobby"


async def test_again_keeps_every_phone_in_one_room(w: World) -> None:
    def ids(answer: dict) -> set[str]:
        return {p["id"] for p in answer["players"] if not p["left"]}

    first = await playing_pair(w)
    await act(w, w.alice, first, w.a, "finish")
    # Bob goes on to a room of his own and stays there.
    second = await open_room(w, w.bob)
    again_room = (await again(w, w.alice, first)).json()
    assert ids(again_room) == {str(w.a)}
    assert ids((await get_room(w, w.bob, second)).json()) == {str(w.b)}
    # The host who went on leaves the other room for the one that starts again.
    await join(w, w.carol, first)
    await start(w, w.alice, first)
    await act(w, w.alice, first, w.a, "finish")
    await join(w, w.alice, second)
    again_room = (await again(w, w.alice, first)).json()
    assert ids(again_room) == {str(w.a), str(w.c)}
    assert ids((await get_room(w, w.bob, second)).json()) == {str(w.b)}


async def test_only_the_host_deletes_a_room(w: World) -> None:
    room = await lobby_of_three(w)
    assert error(await w.bob.delete(f"{w.base()}/rooms/{room['id']}")) == NOT_ALLOWED
    assert (await w.alice.delete(f"{w.base()}/rooms/{room['id']}")).status_code == 204
    assert (await get_room(w, w.bob, room)).status_code == 404
    assert (await w.alice.get(f"{w.base()}/rooms")).json()["rooms"] == []
    assert (await w.alice.delete(f"{w.base()}/rooms/{room['id']}")).status_code == 404


# ---------------------------------------------------------------- 24 hours
async def age(w: World, room: dict, hours: int) -> None:
    await w.api.sql(
        "UPDATE game_rooms SET updated_at = now() - make_interval(hours => :h) WHERE id = :i",
        h=hours,
        i=uuid.UUID(room["id"]),
    )


async def test_rooms_untouched_for_a_day_are_gone(w: World) -> None:
    old = await open_room(w, w.alice)
    await age(w, old, 25)
    # Taken as not found when read, whatever is asked.
    assert (await get_room(w, w.alice, old)).status_code == 404
    assert error(await join(w, w.bob, old, expect=404)) == NOT_FOUND
    assert error(await start(w, w.alice, old, expect=404)) == NOT_FOUND
    assert (await w.alice.delete(f"{w.base()}/rooms/{old['id']}")).status_code == 404
    assert (await w.api.sql("SELECT count(*) FROM game_rooms"))[0][0] == 1
    # Not listed. Listing deletes nothing; the sweeper does, without any request of the group.
    assert (await w.bob.get(f"{w.base()}/rooms")).json()["rooms"] == []
    assert (await w.api.sql("SELECT count(*) FROM game_rooms"))[0][0] == 1
    assert await w.api.app.state.games.purge_expired() == 1
    assert (await w.api.sql("SELECT count(*) FROM game_rooms"))[0][0] == 0


async def test_the_list_reads_no_state(w: World) -> None:
    await playing_pair(w)
    member = SimpleNamespace(group_id=uuid.UUID(w.group["id"]), user_id=uuid.UUID(w.alice.id))
    svc = w.api.app.state.games
    async with svc._session(member) as s:
        (head,) = await store.open_rooms(s, member.group_id)
    assert {f.name for f in fields(head)} == {
        "id",
        "group_id",
        "game",
        "level",
        "status",
        "host_id",
        "players",
        "rev",
        "options",
        "meta",
    }
    for column in ("state", "recent_actions"):
        assert column not in store._OPEN.text, column


async def test_opening_a_room_deletes_the_old_ones_and_a_change_keeps_a_room(w: World) -> None:
    old, young = await open_room(w, w.alice), await open_room(w, w.bob)
    await age(w, old, 23)
    await age(w, young, 23)
    await join(w, w.carol, young)  # a change: the day starts again
    await age(w, old, 25)
    eve, _ = await w.member("eve")
    opened = await open_room(w, eve)
    rows = await w.api.sql("SELECT id FROM game_rooms")
    assert {str(r[0]) for r in rows} == {opened["id"], young["id"]}


# ---------------------------------------------------------------- people who leave the group
async def test_a_removed_member_loses_access_at_once_and_is_skipped(w: World) -> None:
    room = await lobby_of_three(w)
    await start(w, w.alice, room)
    assert (await w.alice.remove(w.group, w.b)).status_code == 204
    assert (await get_room(w, w.bob, room)).status_code == 404
    assert error(await act(w, w.bob, room, w.b)) == NOT_FOUND
    assert (await w.bob.get(f"{w.base()}/rooms")).status_code == 404
    seen = (await get_room(w, w.alice, room)).json()
    assert player(seen, w.b)["left"] and seen["status"] == "playing"
    # Reading changes nothing in the room.
    assert await stored(w, "SELECT players->1->>'left' FROM game_rooms") == "false"
    # The next change takes bob out of the game.
    assert (await act(w, w.alice, room, w.a)).status_code == 200
    assert await stored(w, "SELECT players->1->>'left' FROM game_rooms") == "true"
    assert w.b in str(await stored(w, "SELECT state->'left' FROM game_rooms"))


async def test_a_host_who_left_the_group_is_replaced(w: World) -> None:
    room = await lobby_of_three(w)
    assert (await w.alice.person(w.group, w.b, role="admin")).status_code == 200
    assert (await w.bob.remove(w.group, w.a)).status_code == 204
    # Before any change the room already shows who the host is now.
    seen = (await get_room(w, w.carol, room)).json()
    assert (seen["host_id"], seen["is_host"]) == (w.b, False)
    assert player(seen, w.a)["left"] and player(seen, w.a)["name"] == ""
    assert (await get_room(w, w.alice, room)).status_code == 404
    started = (await start(w, w.bob, room)).json()
    assert (started["host_id"], started["is_host"], started["status"]) == (w.b, True, "playing")
    assert error(await start(w, w.carol, room, expect=403)) == NOT_ALLOWED


async def test_names_are_read_when_the_room_is_read(w: World) -> None:
    room = await lobby_of_three(w)
    await join(w, w.alice, room, w.kid)
    await w.api.sql("UPDATE users SET display_name = 'Zed' WHERE id = :u", u=uuid.UUID(w.bob.id))
    assert (await w.alice.person(w.group, w.kid, display_name="Kiddo")).status_code == 200
    seen = (await get_room(w, w.carol, room)).json()
    names = {p["id"]: p["name"] for p in seen["players"]}
    assert names == {w.a: "alice", w.b: "Zed", w.c: "carol", w.kid: "Kiddo"}
    text = await stored(w, "SELECT players::text FROM game_rooms")
    assert not any(name in str(text) for name in ("Zed", "alice", "Kiddo"))


# ---------------------------------------------------------------- secrets
async def test_a_secret_reaches_only_the_phone_of_its_player(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.alice, room, w.kid)
    await join(w, w.bob, room)
    await join(w, w.carol, room)
    # Every operation that answers with a room, for every phone.
    started = (await start(w, w.alice, room)).json()
    assert secret_of(started, w.a) and secret_of(started, w.kid)
    assert secret_of(started, w.b) is None and secret_of(started, w.c) is None
    older = f"?after_rev={started['rev'] - 1}&wait=1"
    responses = {
        "get": await get_room(w, w.bob, room),
        "poll": await get_room(w, w.bob, room, older),
        "join": await join(w, w.bob, room),
        "patch": await patch(w, w.bob, room, w.b),
        "act": await act(w, w.bob, room, w.b),
        "act_refused": await act(w, w.bob, room, w.a),
        "act_refused_by_engine": await act(w, w.bob, room, w.b, "bogus"),
        "list": await w.bob.get(f"{w.base()}/rooms"),
        "outsider": await w.dave.get(f"{w.base(w.other)}/rooms/{room['id']}"),
    }
    for name, r in responses.items():
        assert not leaked(r, w.a, w.kid, w.c), name
        assert "secrets" not in r.text and '"order"' not in r.text, name
    mine = responses["act"].json()
    assert secret_of(mine, w.b) and secret_of(mine, w.a) is None
    for name in ("get", "poll", "join", "patch"):
        assert secret_of(responses[name].json(), w.b), name
    assert not leaked(await get_room(w, w.carol, room), w.a, w.kid, w.b)
    # Alice's phone sees the secret of her dependent, and not those of the others.
    alice = await get_room(w, w.alice, room)
    assert secret_of(alice.json(), w.a) and secret_of(alice.json(), w.kid)
    assert not leaked(alice, w.b, w.c)
    # The end of the game and the way back to the lobby.
    assert not leaked(await act(w, w.alice, room, w.a, "finish"), w.b, w.c)
    assert not leaked(await get_room(w, w.bob, room), w.a, w.kid, w.c)
    back = await again(w, w.alice, room)
    assert back.json()["view"] is None and not leaked(back, w.a, w.b, w.c, w.kid)
    # A member who does not play sees no secret at all.
    spectator, _ = await w.member("eve")
    await start(w, w.alice, room)
    seen = await get_room(w, spectator, room)
    assert not leaked(seen, w.a, w.b, w.c, w.kid) and seen.json()["my_player_ids"] == []


async def test_a_player_who_joins_late_gets_a_secret_of_its_own(w: World) -> None:
    w.engine.late_join = True
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    await start(w, w.alice, room)
    late = await join(w, w.carol, room)
    assert secret_of(late.json(), w.c) and not leaked(late, w.a, w.b)
    assert not leaked(await get_room(w, w.bob, room), w.c, w.a)


# ---------------------------------------------------------------- limits
async def test_ten_rooms_an_hour_per_user(w: World) -> None:
    for _ in range(10):
        await open_room(w, w.alice)
    r = await w.alice.post(f"{w.base()}/rooms", _OPEN)
    assert error(r) == (429, "rate_limited") and int(r.headers["Retry-After"]) >= 1
    # Another account has its own count.
    assert (await open_room(w, w.bob))["status"] == "lobby"


async def test_a_group_has_at_most_five_open_rooms(w: World) -> None:
    openers = [w.alice, w.bob, w.carol]
    for name in ("eve", "fay"):
        openers.append((await w.member(name))[0])
    rooms = [await open_room(w, user) for user in openers]
    late, _ = await w.member("gil")
    assert error(await late.post(f"{w.base()}/rooms", _OPEN)) == (409, "too_many_rooms")
    # A room that was deleted does not count.
    await w.alice.delete(f"{w.base()}/rooms/{rooms[0]['id']}")
    assert (await open_room(w, late))["status"] == "lobby"


async def test_a_finished_room_is_not_open(w: World) -> None:
    room = await playing_pair(w)
    await act(w, w.alice, room, w.a, "finish")
    assert (await w.alice.get(f"{w.base()}/rooms")).json()["rooms"] == []
    assert (await get_room(w, w.alice, room)).json()["status"] == "finished"


async def test_120_actions_a_minute_per_user(w: World) -> None:
    room = await playing_pair(w)
    for _ in range(120):
        assert (await act(w, w.alice, room, w.a)).status_code == 200
    assert error(await act(w, w.alice, room, w.a)) == (429, "rate_limited")
    assert (await act(w, w.bob, room, w.b)).status_code == 200


async def spend(w: World, name: str, user: User, hits: int) -> None:
    """As if ``user`` had made ``hits`` requests under the limit ``name`` in this minute."""
    await w.api.redis.set(f"od:rl:{name}:{user.id}", hits, ex=60)


async def test_the_write_routes_share_120_a_minute_per_user(w: World) -> None:
    room = await lobby_of_three(w)
    path = f"{w.base()}/rooms/{room['id']}"
    writes = [
        ("POST", f"{path}/join", {}),
        ("POST", f"{path}/leave", {}),
        ("PATCH", f"{path}/players/{w.a}", {"nokhodi": True}),
        ("POST", f"{path}/start", {}),
        ("POST", f"{path}/again", {}),
        ("DELETE", path, None),
    ]
    await spend(w, "games:write:usr", w.alice, 119)
    assert (await patch(w, w.alice, room, w.a)).status_code == 200  # the 120th
    before = stable((await get_room(w, w.alice, room)).json())
    for method, url, body in writes:
        r = await w.alice.call(method, url, body)
        assert error(r) == (429, "rate_limited"), (method, url)
        assert int(r.headers["Retry-After"]) >= 1
    assert stable((await get_room(w, w.alice, room)).json()) == before
    # Another user has its own count, and reading is another limit.
    assert (await patch(w, w.bob, room, w.b, nokhodi=True)).status_code == 200


@pytest.mark.parametrize("route", ["join", "leave", "patch", "start", "again", "delete"])
async def test_every_write_route_counts(w: World, route: str) -> None:
    room = await lobby_of_three(w)
    path = f"{w.base()}/rooms/{room['id']}"
    calls = {
        "join": ("POST", f"{path}/join", {}),
        "leave": ("POST", f"{path}/leave", {}),
        "patch": ("PATCH", f"{path}/players/{w.a}", {}),
        "start": ("POST", f"{path}/start", {}),
        "again": ("POST", f"{path}/again", {}),
        "delete": ("DELETE", path, None),
    }
    key = f"od:rl:games:write:usr:{w.alice.id}"
    await w.api.redis.delete(key)
    await w.alice.call(*calls[route])
    assert int(await w.api.redis.get(key)) == 1


async def test_the_list_and_the_polls_share_300_a_minute_per_user(w: World) -> None:
    room = await playing_pair(w)
    await spend(w, "games:read:usr", w.alice, 298)
    assert (await w.alice.get(f"{w.base()}/rooms")).status_code == 200
    assert (await get_room(w, w.alice, room)).status_code == 200
    poll = f"?after_rev={room['rev']}&wait=1"
    for r in (
        await w.alice.get(f"{w.base()}/rooms"),
        await get_room(w, w.alice, room),
        await get_room(w, w.alice, room, poll),
    ):
        assert error(r) == (429, "rate_limited")
    assert (await get_room(w, w.bob, room)).status_code == 200
    # Actions have their own limit.
    assert (await act(w, w.alice, room, w.a)).status_code == 200


async def test_a_limiter_without_redis_answers_503_and_not_500(w: World) -> None:
    room = await playing_pair(w)

    class Down:
        def pipeline(self, **_: object) -> None:
            raise ConnectionError("down")

    limiter = w.api.app.state.auth.limiter
    real, limiter.redis = limiter.redis, Down()
    try:
        poll = f"?after_rev={room['rev']}&wait=1"
        assert error(await get_room(w, w.alice, room, poll)) == (503, "unavailable")
        assert error(await w.alice.get(f"{w.base()}/rooms")) == (503, "unavailable")
        assert error(await patch(w, w.alice, room, w.a)) == (503, "unavailable")
    finally:
        limiter.redis = real


# ---------------------------------------------------------------- the right to open a room
async def test_opening_needs_the_chat_right_but_joining_does_not(w: World, db_env: DbEnv) -> None:
    room = await open_room(w, w.alice)
    await set_enforcement(db_env.admin_url, True)
    assert (await w.bob.get(w.base())).json()["can_open"] is False
    assert error(await w.bob.post(f"{w.base()}/rooms", _OPEN)) == (403, "games_locked")
    # Joining, playing and leaving are not gated.
    assert (await join(w, w.bob, room)).status_code == 200
    assert (await start(w, w.alice, room)).status_code == 200
    assert (await act(w, w.bob, room, w.b)).status_code == 200
    assert (await leave(w, w.bob, room)).status_code == 204
    # Carol bought chat: she may open.
    await buy_media(db_env, w.carol, kind="chat")
    assert (await w.carol.get(w.base())).json()["can_open"] is True
    assert (await open_room(w, w.carol))["status"] == "lobby"


# ---------------------------------------------------------------- the contract
def _contract() -> dict:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


def _generated() -> dict:
    return create_app(Settings(database_url="postgresql://u:p@127.0.0.1:1/db")).openapi()


def _game_operations(spec: dict) -> dict[tuple[str, str], dict]:
    return {
        (path, method): op
        for path, item in spec["paths"].items()
        if "/games" in path
        for method, op in item.items()
        if method in ("get", "post", "patch", "delete", "put")
    }


def test_the_contract_has_the_game_operations_the_server_serves() -> None:
    contract, served = _game_operations(_contract()), _game_operations(_generated())
    assert len(served) == 13 and set(contract) == set(served)
    for key, op in served.items():
        assert contract[key]["operationId"] == op["operationId"], key
        assert contract[key].get("x-opendong-status") != "planned", key
        ok = {code for code in op["responses"] if code.startswith("2")}
        assert {code for code in contract[key]["responses"] if code.startswith("2")} == ok, key


def test_the_game_errors_are_in_the_contract() -> None:
    errors = _contract()["components"]["schemas"]["Error"]["properties"]["error"]
    text = " ".join(errors["description"].split())
    codes = (
        "games_locked level_not_allowed not_allowed wrong_phase not_enough_players room_full "
        "too_many_rooms invalid_action fal_unavailable"
    ).split()
    guide = (CONTRACT.parent / "games.md").read_text(encoding="utf-8")
    for code in codes:
        assert code in text, code
        assert f"`{code}`" in guide, code


def test_the_contract_room_has_the_fields_the_server_sends() -> None:
    contract = _contract()["components"]["schemas"]
    generated = _generated()["components"]["schemas"]
    assert set(contract["GameRoom"]["properties"]) == set(generated["RoomOut"]["properties"])
    assert set(contract["GameRoom"]["properties"]) == ROOM_KEYS
    assert set(contract["GamePlayer"]["properties"]) == set(
        generated["RoomPlayerOut"]["properties"]
    )
    assert set(contract["GamePlayer"]["properties"]) == PLAYER_KEYS
    summary = set(contract["GameRoomSummary"]["properties"])
    assert summary == set(generated["RoomSummaryOut"]["properties"])
