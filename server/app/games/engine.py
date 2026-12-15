"""The interface of a game engine (contract/games.md, section 3).

Only the types are here. The engines themselves and the registry are written elsewhere and
replace this file with the same names.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PackItem:
    id: str
    text: str
    level: str
    difficulty: int
    category: str
    kind: str | None


@dataclass(frozen=True)
class Player:
    id: str
    band: str  # adult, teen, child, small
    nokhodi: bool
    team: int | None


@dataclass(frozen=True)
class Ctx:
    now: int  # milliseconds
    rng: random.Random
    items: Sequence[PackItem]  # the pack of the game, already cut to the level of the room


class GameError(Exception):
    code: str  # wrong_phase, not_allowed, invalid_action, not_enough_players

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Engine(Protocol):
    game: str
    levels: tuple[str, ...]
    min_players: int
    max_players: int
    teams: bool
    late_join: bool

    def options(self, raw: dict) -> dict: ...  # validated, with defaults

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict: ...

    def apply(self, state: dict, player_id: str, type: str, data: dict, ctx: Ctx) -> dict: ...

    def tick(self, state: dict, ctx: Ctx) -> dict: ...  # passes every deadline that is over

    def leave(self, state: dict, player_id: str, ctx: Ctx) -> dict: ...

    def join(self, state: dict, player: Player, ctx: Ctx) -> dict: ...  # only with late_join

    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict: ...

    def deadline(self, state: dict) -> int | None: ...

    def scores(self, state: dict) -> dict[str, int]: ...

    def finished(self, state: dict) -> bool: ...
