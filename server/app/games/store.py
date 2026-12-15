"""The SQL of ``game_rooms`` (migration 0025). Everything runs in a tenant session, so row level
security decides what is visible; the statements also name the group or the room.

A room that was not changed for 24 hours is gone for every read here (``updated_at`` is judged by
the database clock) and ``purge_expired`` deletes them. The statements are constants: no value is
ever put into the text of a statement.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class Room:
    """One row. ``players`` hold ``{id, band, nokhodi, team, left}`` in the order of joining,
    ``state`` is the raw state of the engine and never leaves the server."""

    id: uuid.UUID
    group_id: uuid.UUID
    game: str
    level: str
    status: str
    host_id: uuid.UUID
    players: list[dict[str, Any]]
    options: dict[str, Any]
    state: dict[str, Any]
    recent: list[str]
    rev: int


_FETCH = text(
    "SELECT id, group_id, game, level, status, host_person_id, players, options, state, "
    "recent_actions, rev FROM game_rooms "
    "WHERE id = :i AND updated_at > now() - interval '24 hours'"
)
_FETCH_LOCK = text(
    "SELECT id, group_id, game, level, status, host_person_id, players, options, state, "
    "recent_actions, rev FROM game_rooms "
    "WHERE id = :i AND updated_at > now() - interval '24 hours' FOR UPDATE"
)
# Newest first. Finished rooms are not listed and do not count against the limit.
_OPEN = text(
    "SELECT id, group_id, game, level, status, host_person_id, players, options, state, "
    "recent_actions, rev FROM game_rooms "
    "WHERE group_id = :g AND status <> 'finished' AND updated_at > now() - interval '24 hours' "
    "ORDER BY created_at DESC, id"
)
# In the order of the key, so two requests that lock several rooms cannot wait for each other.
_OPEN_LOCK = text(
    "SELECT id, group_id, game, level, status, host_person_id, players, options, state, "
    "recent_actions, rev FROM game_rooms "
    "WHERE group_id = :g AND status <> 'finished' AND updated_at > now() - interval '24 hours' "
    "ORDER BY id FOR UPDATE"
)
_COUNT_OPEN = text(
    "SELECT count(*) FROM game_rooms "
    "WHERE group_id = :g AND status <> 'finished' AND updated_at > now() - interval '24 hours'"
)
_PURGE = text(
    "DELETE FROM game_rooms WHERE group_id = :g AND updated_at <= now() - interval '24 hours'"
)
_INSERT = text(
    "INSERT INTO game_rooms (id, group_id, game, level, status, host_person_id, players, "
    "options, state, recent_actions, rev) "
    "VALUES (:id, :g, :game, :level, :status, :host, CAST(:players AS jsonb), "
    "CAST(:options AS jsonb), CAST(:state AS jsonb), CAST(:recent AS jsonb), :rev)"
)
_UPDATE = text(
    "UPDATE game_rooms SET status = :status, host_person_id = :host, "
    "players = CAST(:players AS jsonb), options = CAST(:options AS jsonb), "
    "state = CAST(:state AS jsonb), recent_actions = CAST(:recent AS jsonb), "
    "rev = :rev, updated_at = now() WHERE id = :id"
)
_DELETE = text("DELETE FROM game_rooms WHERE id = :id")


def _json(value: Any) -> Any:
    if isinstance(value, str | bytes | bytearray):
        return json.loads(value)
    return value


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _room(row: Any) -> Room:
    return Room(
        id=row["id"],
        group_id=row["group_id"],
        game=row["game"],
        level=row["level"],
        status=row["status"],
        host_id=row["host_person_id"],
        players=_json(row["players"]),
        options=_json(row["options"]),
        state=_json(row["state"]),
        recent=_json(row["recent_actions"]),
        rev=row["rev"],
    )


def _params(room: Room) -> dict[str, Any]:
    return {
        "id": room.id,
        "g": room.group_id,
        "game": room.game,
        "level": room.level,
        "status": room.status,
        "host": room.host_id,
        "players": _dump(room.players),
        "options": _dump(room.options),
        "state": _dump(room.state),
        "recent": _dump(room.recent),
        "rev": room.rev,
    }


async def fetch(s: AsyncSession, room_id: uuid.UUID, *, lock: bool = False) -> Room | None:
    row = (await s.execute(_FETCH_LOCK if lock else _FETCH, {"i": room_id})).mappings().first()
    return None if row is None else _room(row)


async def open_rooms(s: AsyncSession, group_id: uuid.UUID, *, lock: bool = False) -> list[Room]:
    rows = (await s.execute(_OPEN_LOCK if lock else _OPEN, {"g": group_id})).mappings().all()
    return [_room(row) for row in rows]


async def count_open(s: AsyncSession, group_id: uuid.UUID) -> int:
    return (await s.execute(_COUNT_OPEN, {"g": group_id})).scalar_one()


async def purge_expired(s: AsyncSession, group_id: uuid.UUID) -> None:
    await s.execute(_PURGE, {"g": group_id})


async def insert(s: AsyncSession, room: Room) -> None:
    await s.execute(_INSERT, _params(room))


async def update(s: AsyncSession, room: Room) -> None:
    params = _params(room)
    for name in ("g", "game", "level"):  # the group, the game and the level never change
        del params[name]
    await s.execute(_UPDATE, params)


async def delete(s: AsyncSession, room_id: uuid.UUID) -> None:
    await s.execute(_DELETE, {"id": room_id})
