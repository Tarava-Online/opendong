"""The real engines and word packs behind the room routes (ADR-0016): every game opens, starts and
answers with its own pack, the actions of the host are refused for everyone else, and a secret
never reaches another phone."""

import json

import pytest

from app.games.packs import PACKS
from app.games.registry import ENGINES
from tests.conftest import AuthApi, DbEnv, wipe
from tests.games_helpers import World, act, get_room, join, make_world, open_room, start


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


async def play(w: World, game: str, level: str = "family", **options) -> dict:
    """A started room: alice (host) with the dependent, bob, carol."""
    room = await open_room(w, w.alice, game=game, level=level, **options)
    await join(w, w.alice, room, w.a, w.kid)
    await join(w, w.bob, room)
    await join(w, w.carol, room)
    return (await start(w, w.alice, room)).json()


def test_the_packs_of_the_repository_are_valid() -> None:
    PACKS.validate()
    for game, engine in ENGINES.items():
        for level in engine.levels:
            assert PACKS.items(game, level), (game, level)


async def test_every_game_starts_with_its_pack(w: World) -> None:
    for game, engine in ENGINES.items():
        # 18+ needs a pack from outside git, which the repository never has.
        for level in (lv for lv in engine.levels if lv != "adult"):
            room = await play(w, game, level)
            assert (room["status"], room["game"], room["level"]) == ("playing", game, level)
            assert room["view"] is not None
            for user in (w.alice, w.bob):
                assert (await get_room(w, user, room)).status_code == 200
            assert (await w.alice.delete(f"{w.base()}/rooms/{room['id']}")).status_code == 204


async def test_next_of_truth_dare_belongs_to_the_host(w: World) -> None:
    room = await play(w, "truth_dare")
    refused = await act(w, w.bob, room, w.b, "next")
    assert (refused.status_code, refused.json()["error"]) == (403, "not_allowed")
    assert (await get_room(w, w.bob, room)).json()["rev"] == room["rev"]
    done = await act(w, w.alice, room, w.a, "next")
    assert done.status_code == 200, done.text


async def test_hold_of_truth_dare_is_for_the_current_player_or_the_host(w: World) -> None:
    phones = {w.a: w.alice, w.kid: w.alice, w.b: w.bob, w.c: w.carol}
    room = await play(w, "truth_dare", turn_seconds=60)
    while phones[room["view"]["player_id"]] is w.alice:  # the host hands the turn to a guest
        moved = await act(w, w.alice, room, w.a, "next")
        assert moved.status_code == 200, moved.text
        room = moved.json()
    cur = room["view"]["player_id"]
    other = w.c if cur == w.b else w.b  # neither the host nor the current player
    chosen = await act(w, phones[cur], room, cur, "choose", {"kind": "dare"})
    assert chosen.status_code == 200, chosen.text
    room = chosen.json()
    assert room["view"]["hold"]["can_hold"] is True
    refused = await act(w, phones[other], room, other, "hold")
    assert (refused.status_code, refused.json()["error"]) == (403, "not_allowed")
    assert (await act(w, phones[other], room, other, "resume")).status_code == 403
    assert (await get_room(w, phones[other], room)).json()["rev"] == room["rev"]
    held = await act(w, w.alice, room, w.a, "hold")  # the host, who is not the current player
    assert held.status_code == 200, held.text
    assert held.json()["view"]["hold"]["used"] is True
    again = await act(w, phones[cur], room, cur, "hold")
    assert (again.status_code, again.json()["error"]) == (409, "hold_used")
    back = await act(w, phones[cur], room, cur, "resume")  # the current player
    assert back.status_code == 200, back.text
    assert back.json()["view"]["hold"]["until"] is None


async def test_finish_of_chance_belongs_to_the_host(w: World) -> None:
    room = await play(w, "chance", mode="chore")
    # The turn is the first player's; another phone may not roll, the host's phone may.
    assert (await act(w, w.bob, room, w.b, "roll")).status_code == 403
    rolled = await act(w, w.alice, room, w.a, "roll")
    assert rolled.status_code == 200, rolled.text
    texts = {item.text for item in PACKS.items("chance", "family")}
    assert rolled.json()["view"]["card"]["text"] in texts
    # Only truth_dare keeps `next` for the host; in chance it is for the turn owner or the host.
    assert (await act(w, w.bob, room, w.b, "next")).status_code == 403
    assert (await act(w, w.alice, room, w.a, "next")).status_code == 200
    assert (await act(w, w.bob, room, w.b, "finish")).status_code == 403
    done = await act(w, w.alice, room, w.a, "finish")
    assert (done.status_code, done.json()["status"]) == (200, "finished")


async def test_the_word_of_pantomime_reaches_the_phone_of_the_actor_only(w: World) -> None:
    room = await play(w, "pantomime")
    phones = {w.a: w.alice, w.kid: w.alice, w.b: w.bob, w.c: w.carol}
    actor = room["view"]["actor_id"]
    begun = await act(w, phones[actor], room, actor, "begin")
    assert begun.status_code == 200, begun.text
    word = begun.json()["view"]["secret"]
    assert word
    for user in (w.alice, w.bob, w.carol):
        seen = (await get_room(w, user, room)).json()["view"]
        if user is phones[actor]:
            assert seen["secret"] == word
        else:
            assert not seen.get("secret")
            assert json.dumps(word, ensure_ascii=False) not in json.dumps(seen, ensure_ascii=False)


async def test_the_room_shows_the_teams_that_play(w: World) -> None:
    """Nobody picked a team in the lobby: the phones still need to know who judges whom."""
    room = await play(w, "pantomime")
    for user in (w.alice, w.bob, w.carol):
        players = (await get_room(w, user, room)).json()["players"]
        assert sorted(p["team"] for p in players) == [0, 0, 1, 1]
    actor = room["view"]["actor_id"]
    team = {p["id"]: p["team"] for p in room["players"]}
    assert team[actor] == room["view"]["team"]
    phones = {w.a: w.alice, w.kid: w.alice, w.b: w.bob, w.c: w.carol}
    assert (await act(w, phones[actor], room, actor, "begin")).status_code == 200
    judge = next(i for i, t in team.items() if t != team[actor])
    done = await act(w, phones[judge], room, judge, "correct")
    assert (done.status_code, done.json()["view"]["phase"]) == (200, "result"), done.text


async def test_the_teams_of_the_lobby_are_kept(w: World) -> None:
    room = await open_room(w, w.alice, game="pantomime", level="family")
    await join(w, w.alice, room, w.a, w.kid)
    await join(w, w.bob, room)
    await join(w, w.carol, room)
    wanted = {w.a: 1, w.kid: 0, w.b: 1, w.c: 0}
    for pid, team in wanted.items():
        url = f"{w.base()}/rooms/{room['id']}/players/{pid}"
        assert (await w.alice.patch(url, {"team": team})).status_code == 200
    started = (await start(w, w.alice, room)).json()
    assert {p["id"]: p["team"] for p in started["players"]} == wanted
