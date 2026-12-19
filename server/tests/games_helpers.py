"""Helpers of the game tests: a tiny fake engine with a secret, a deadline and teams, a world of
two groups, and short calls to the room routes."""

import copy
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from app.games.engine import Ctx, GameError, Player
from tests.conftest import AuthApi
from tests.groups_helpers import User, Users

SECRET = "S3CR3T-"
KEEP = ("rounds", "deadline_ms")


class FakeEngine:
    """Everything a game needs for the tests: each player has a secret that only the phone of
    that player may see, a deadline ends the play phase, and players can be in teams.

    Actions: ``add`` ({"by": int}) adds to a counter, ``score`` gives the player a point,
    ``finish`` ends the game. Anything else is ``invalid_action``. After the deadline the phase
    is ``timeout`` and every action is ``wrong_phase``."""

    game = "fake"
    levels = ("family", "friends")
    min_players = 2
    max_players = 4
    teams = True

    def __init__(self) -> None:
        self.late_join = False

    def options(self, raw: dict) -> dict:
        if set(raw) - set(KEEP):
            raise GameError("invalid_action")
        rounds, ms = raw.get("rounds", 2), raw.get("deadline_ms", 30000)
        if not isinstance(rounds, int) or isinstance(rounds, bool) or not 1 <= rounds <= 5:
            raise GameError("invalid_action")
        if not isinstance(ms, int) or isinstance(ms, bool) or not 100 <= ms <= 600000:
            raise GameError("invalid_action")
        return {"rounds": rounds, "deadline_ms": ms}

    def _secret(self, player_id: str, ctx: Ctx) -> str:
        return f"{SECRET}{player_id[:8]}-{ctx.rng.randrange(10**6)}"

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict:
        return {
            "phase": "play",
            "n": 0,
            "order": [p.id for p in players],
            "teams": {p.id: p.team for p in players},
            "bands": {p.id: p.band for p in players},
            "secrets": {p.id: self._secret(p.id, ctx) for p in players},
            "scores": {p.id: 0 for p in players},
            "left": [],
            "deadline": ctx.now + options["deadline_ms"],
        }

    def apply(self, state: dict, player_id: str, type: str, data: dict, ctx: Ctx) -> dict:
        if state["phase"] != "play" or player_id in state["left"]:
            raise GameError("wrong_phase")
        new = copy.deepcopy(state)
        if type == "add":
            by = data.get("by")
            if not isinstance(by, int) or isinstance(by, bool):
                raise GameError("invalid_action")
            new["n"] += by
        elif type == "score":
            new["scores"][player_id] += 1
        elif type == "finish":
            new["phase"] = "finished"
        else:
            raise GameError("invalid_action")
        return new

    def tick(self, state: dict, ctx: Ctx) -> dict:
        if state["phase"] == "play" and state["deadline"] is not None:
            if ctx.now >= state["deadline"]:
                new = copy.deepcopy(state)
                new["phase"], new["deadline"] = "timeout", None
                return new
        return state

    def leave(self, state: dict, player_id: str, ctx: Ctx) -> dict:
        new = copy.deepcopy(state)
        new["left"].append(player_id)
        return new

    def join(self, state: dict, player: Player, ctx: Ctx) -> dict:
        new = copy.deepcopy(state)
        new["order"].append(player.id)
        new["bands"][player.id] = player.band
        new["secrets"][player.id] = self._secret(player.id, ctx)
        new["scores"][player.id] = 0
        return new

    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict:
        return {
            "phase": state["phase"],
            "n": state["n"],
            "secret": [
                {"player_id": pid, "text": state["secrets"][pid]}
                for pid in state["order"]
                if pid in mine
            ],
        }

    def deadline(self, state: dict) -> int | None:
        return state["deadline"]

    def scores(self, state: dict) -> dict[str, int]:
        return dict(state["scores"])

    def finished(self, state: dict) -> bool:
        return state["phase"] == "finished"


@dataclass
class World:
    """Group A: alice (admin), bob, carol and alice's dependent. Group B: dave alone."""

    api: AuthApi
    users: Users
    engine: FakeEngine
    alice: User
    bob: User
    carol: User
    dave: User
    group: dict
    other: dict
    a: str  # person ids
    b: str
    c: str
    d: str
    kid: str

    def base(self, group: dict | None = None) -> str:
        return f"/v1/groups/{(group or self.group)['id']}/games"

    async def member(self, name: str | None = None) -> tuple[User, str]:
        """A new member of group A and its person id."""
        user = await self.users.new(name)
        view = await user.join(self.alice, self.group)
        return user, view["my_person_id"]


async def make_world(api: AuthApi) -> World:
    users = Users(api)
    engine = FakeEngine()
    # The registry of the tests: the engines and the pack of an app without the real ones.
    api.app.state.games.engines = {engine.game: engine}
    api.app.state.games.items = lambda game, level: ()
    alice, bob, carol, dave = (
        await users.new("alice"),
        await users.new("bob"),
        await users.new("carol"),
        await users.new("dave"),
    )
    group = await alice.create_group("A")
    b = (await bob.join(alice, group))["my_person_id"]
    c = (await carol.join(alice, group))["my_person_id"]
    other = await dave.create_group("B")
    kid = await alice.dependent(group, "Kid", 500)
    return World(
        api,
        users,
        engine,
        alice,
        bob,
        carol,
        dave,
        group,
        other,
        group["my_person_id"],
        b,
        c,
        other["my_person_id"],
        kid["id"],
    )


# ---------------------------------------------------------------- calls
async def confirm_adult(user: User) -> httpx.Response:
    r = await user.post("/v1/me/adult-confirmation", {"confirm": True})
    assert r.status_code == 200, r.text
    return r


async def withdraw_adult(user: User) -> httpx.Response:
    r = await user.delete("/v1/me/adult-confirmation")
    assert r.status_code == 200, r.text
    return r


def adult_engine(w: World) -> None:
    """The fake game gets the level ``adult`` and a loaded adult pack."""
    w.engine.levels = ("family", "friends", "ruthless", "adult")
    w.api.app.state.games.adult = lambda game: True


async def open_room(
    w: World, user: User, *, game: str = "fake", level: str = "family", **options: Any
) -> dict:
    r = await user.post(f"{w.base()}/rooms", {"game": game, "level": level, "options": options})
    assert r.status_code == 201, r.text
    return r.json()


async def join(
    w: World, user: User, room: dict | str, *player_ids: str, expect: int = 200
) -> httpx.Response:
    body = {"player_ids": list(player_ids)} if player_ids else None
    r = await user.post(f"{w.base()}/rooms/{room_id(room)}/join", body)
    assert r.status_code == expect, r.text
    return r


async def start(w: World, user: User, room: dict | str, expect: int = 200) -> httpx.Response:
    r = await user.post(f"{w.base()}/rooms/{room_id(room)}/start", {})
    assert r.status_code == expect, r.text
    return r


async def act(
    w: World,
    user: User,
    room: dict | str,
    player: str,
    type: str = "add",
    data: dict | None = None,
    *,
    action_id: str | None = None,
) -> httpx.Response:
    body = {
        "action_id": action_id or str(uuid.uuid4()),
        "player_id": player,
        "type": type,
        "data": {"by": 1} if data is None and type == "add" else (data or {}),
    }
    return await user.post(f"{w.base()}/rooms/{room_id(room)}/actions", body)


async def get_room(w: World, user: User, room: dict | str, query: str = "") -> httpx.Response:
    return await user.get(f"{w.base()}/rooms/{room_id(room)}{query}")


async def lobby_of_three(w: World) -> dict:
    """Alice opens a room, bob and carol join."""
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    await join(w, w.carol, room)
    return room


async def playing_pair(w: World, **options: Any) -> dict:
    """A started room with alice and bob."""
    room = await open_room(w, w.alice, **options)
    await join(w, w.bob, room)
    return (await start(w, w.alice, room)).json()


def room_id(room: dict | str) -> str:
    return room if isinstance(room, str) else room["id"]


def secret_of(room: dict, player: str) -> str | None:
    for item in (room["view"] or {}).get("secret", []):
        if item["player_id"] == player:
            return item["text"]
    return None


def leaked(response: Any, *player_ids: str) -> bool:
    """True when the secret marker of one of these players is anywhere in a response."""
    text = response.text if hasattr(response, "text") else json.dumps(response)
    return any(f"{SECRET}{pid[:8]}" in text for pid in player_ids)
