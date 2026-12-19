"""The engine interface of the party games (contract/games.md, section 3).

An engine is pure: it gets a state, an action, the time and a random source, and returns a new
state. State is JSON only (dict, list, str, int, bool, None). No function changes its input and none
does I/O.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

# From the mildest to the sharpest: a room plays the items of its level and of every level before.
LEVELS = ("family", "friends", "ruthless", "adult")
# Levels a pack file of the repository may hold; `adult` comes only from a directory outside git.
REPO_LEVELS = ("family", "friends", "ruthless")
# Levels where a skip is free (no pass is used up, no point is lost).
# A skip is free at ruthless; at adult it costs points like below (owner, 2026-12-18).
FREE_SKIP_LEVELS = ("ruthless",)
# From the weakest band to the strongest.
BANDS = ("small", "child", "teen", "adult")
# Time factor per band in tenths (x 1.0 is 10), and the one of a nokhodi player.
TIME_TENTHS = {"adult": 10, "teen": 12, "child": 15, "small": 20}
NOKHODI_TENTHS = 15
# Difficulties in order of preference per band.
DIFFICULTIES = {"adult": (3, 2, 4, 1), "teen": (2, 3, 1), "child": (1, 2), "small": (1,)}


@dataclass(frozen=True)
class Player:
    id: str
    band: str  # adult, teen, child, small
    nokhodi: bool
    team: int | None
    driver: bool = False  # only the dice of chance looks at it


@dataclass(frozen=True)
class PackItem:
    id: str
    text: str
    level: str  # one of LEVELS
    difficulty: int  # 1 to 4
    category: str | None
    kind: str | None  # truth or dare, only in the pack of truth_dare


@dataclass(frozen=True)
class Ctx:
    now: int  # milliseconds since the epoch
    rng: random.Random
    items: Sequence[PackItem]  # the pack of the game, already cut to the level of the room
    level: str = "family"  # the level of the room
    host: bool = False  # the phone of the host sends this action (only ``apply`` is told)


class GameError(Exception):
    """A refused action. ``code``: wrong_phase, not_allowed, invalid_action, not_enough_players,
    hold_used."""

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
    # Optional: ``level_rules: dict[str, list[str]]``, shown by the app before a level starts.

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
