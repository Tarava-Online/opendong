"""Request and response bodies of the party games (contract/games.md, section 2)."""

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.auth.schemas import Strict


# ---------------------------------------------------------------- requests
class RoomCreateIn(Strict):
    game: str = Field(min_length=1, max_length=32)
    level: str = Field(min_length=1, max_length=16)
    options: dict[str, Any] = Field(default_factory=dict)
    # Trimmed and checked like the name of a guest (40 characters); empty is no name.
    name: str | None = Field(default=None, max_length=200)
    # Active members of the group who are asked to join; the rest is refused by the service.
    invite_person_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30)


class PlayersIn(Strict):
    """Whom a phone lets in or out. Left out: the phone itself (joining), all its players
    (leaving)."""

    player_ids: list[uuid.UUID] | None = Field(default=None, max_length=30)


class GuestIn(Strict):
    """A guest without an account. The phone that adds them plays for them."""

    name: str = Field(min_length=1, max_length=64)
    band: Literal["adult", "teen", "child", "small"] = "adult"


class PlayerPatchIn(Strict):
    band: Literal["adult", "teen", "child", "small"] | None = None
    nokhodi: bool | None = None
    # null puts the player in no team; a key that is left out changes nothing.
    team: Literal[0, 1] | None = None
    driver: bool | None = None


class ActionIn(Strict):
    action_id: uuid.UUID
    player_id: uuid.UUID
    type: str = Field(min_length=1, max_length=40)
    data: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- responses
class GameInfoOut(BaseModel):
    game: str
    levels: list[str]  # the levels a room can be opened at
    locked_levels: list[str]  # supported by the game but not available on this server
    level_rules: dict[str, list[str]]  # rules to show before a level starts
    min_players: int
    max_players: int


class FalPoemOut(BaseModel):
    id: str
    title: str
    form: str
    source_url: str
    lines: list[str]
    positions: list[int]
    summary: str | None


class FalOut(BaseModel):
    poem: FalPoemOut


class GamesOut(BaseModel):
    can_open: bool
    fal_iraj: Literal["open", "confirm", "locked", "unavailable"]
    adult_confirmed: bool
    games: list[GameInfoOut]


class RoomPlayerOut(BaseModel):
    id: uuid.UUID
    name: str
    dependent: bool
    guest: bool
    band: str
    nokhodi: bool
    driver: bool
    team: int | None
    score: int
    left: bool


class RoomOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    game: str
    level: str
    status: str
    rev: int
    now: int
    deadline: int | None
    host_id: uuid.UUID
    is_host: bool
    my_player_ids: list[uuid.UUID]
    players: list[RoomPlayerOut]
    options: dict[str, Any]
    name: str | None
    invited_person_ids: list[uuid.UUID]
    view: dict[str, Any] | None


class RoomSummaryOut(BaseModel):
    id: uuid.UUID
    game: str
    level: str
    status: str
    host_id: uuid.UUID
    host_name: str
    name: str | None
    options: dict[str, Any]
    player_count: int
    joined: bool
    invited: bool


class RoomListOut(BaseModel):
    rooms: list[RoomSummaryOut]
    token: str
