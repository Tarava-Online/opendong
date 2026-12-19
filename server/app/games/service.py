"""Rooms of the party games (ADR-0016, contract/games.md).

Every change is one transaction of the caller in the group: the room row is locked
(``SELECT ... FOR UPDATE``), the deadlines that are over are passed (``tick``), the change is
applied, ``rev`` goes up by one, and the new ``rev`` is published after the commit. A read that
finds an overdue deadline writes the ticked state the same way. The phone controls its own
person and the dependents whose guardian it is, and that is checked on every action here, never
taken from the request. The raw state never leaves this module: an answer is built by the
engine's ``view`` for the people the phone controls.

Names are read from the group at request time and never stored, except that of a guest: a guest has
no account and no row in the group, lives only in the ``players`` of one room, and is gone with it.
``with_guests`` adds them to the people of a request as dependents of the phone that brought them.
Nothing here logs a state, a name, a secret or an answer.
"""

import copy
import hashlib
import json
import math
import random
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthService, clean_display_name
from app.db import tenant_session
from app.errors import ApiError
from app.games import store
from app.games.engine import LEVELS, Ctx, Engine, GameError, PackItem, Player
from app.games.packs import FalPoem
from app.games.poll import RoomHub
from app.games.schemas import ActionIn, GuestIn, PlayerPatchIn, RoomCreateIn
from app.games.store import Room, RoomHead
from app.groups.membership import Person, Roster, locked_roster, not_found, read_roster
from app.groups.service import Membership

# Rate limits: (limit, window in seconds), per user. Opening a room and sending an action have
# their own; the other writes share one, and the list and the polls share another.
ROOMS_PER_USER = (10, 3600)
ACTIONS_PER_USER = (120, 60)
WRITES_PER_USER = (120, 60)
READS_PER_USER = (300, 60)
# How often a poll without a waiter reads its room again.
NO_WAITER_POLL_SECONDS = 2.0
MAX_OPEN_ROOMS = 5
MAX_GUESTS = 30
MAX_GUEST_NAME = 64
MAX_ROOM_NAME = 40
MAX_INVITED = 30
RECENT_ACTIONS = 50
MAX_DATA_BYTES = 8 * 1024
MAX_DATA_LEVELS = 2
# Actions of the host only, per game ("" is every game). The engines do not know the host.
HOST_ACTIONS = {"": frozenset({"confirm", "finish"}), "truth_dare": frozenset({"next"})}
# Actions of truth_dare that the current player or the host may send.
HOLD_ACTIONS = frozenset({"hold", "resume"})
# The SQLSTATE of a row that the insert policy refused.
_INSUFFICIENT_PRIVILEGE = "42501"

_ALLOWED = text("SELECT games_allowed()")
# Of the users given, those who are active members of this group and have confirmed they are 18+.
_ADULT_CONFIRMED = text("SELECT * FROM games_adult_confirmed(CAST(:ids AS uuid[]))")
_PROFILES = text("SELECT person_id, display_name FROM group_member_profiles()")

ItemsFn = Callable[[str, str], Sequence[PackItem]]
Clock = Callable[[], int]


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def game_error(exc: GameError) -> ApiError:
    status = {
        "wrong_phase": 409,
        "not_allowed": 403,
        "not_enough_players": 409,
        "hold_used": 409,
    }.get(exc.code)
    return ApiError(422, "invalid_action") if status is None else ApiError(status, exc.code)


def valid_text(value: str) -> bool:
    """Text the database can store: no NUL character and no surrogate (which is not UTF-8)."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in value


def valid_json(value: Any, level: int = 0) -> bool:
    """JSON that fits the limits of a request: two levels of containers at most, finite numbers,
    and keys and strings that are ``valid_text``."""
    if isinstance(value, dict):
        if level >= MAX_DATA_LEVELS:
            return False
        return all(
            isinstance(k, str) and valid_text(k) and valid_json(v, level + 1)
            for k, v in value.items()
        )
    if isinstance(value, list):
        if level >= MAX_DATA_LEVELS:
            return False
        return all(valid_json(v, level + 1) for v in value)
    if isinstance(value, str):
        return valid_text(value)
    if isinstance(value, float):
        return math.isfinite(value)
    return True


def check_body_json(value: dict[str, Any]) -> None:
    """``data`` of an action and ``options`` of a room: at most 8 KiB and 2 levels deep."""
    if not valid_json(value):
        raise ApiError(422, "invalid_action")
    if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_DATA_BYTES:
        raise ApiError(422, "invalid_action")


def list_token(summaries: Sequence[dict[str, Any]]) -> str:
    """Opaque token of the open rooms: a hash of the summaries as the caller sees them, sorted by
    id. A change that no summary shows (a roll, a rating, a band) leaves it alone."""
    ordered = sorted(summaries, key=lambda x: str(x["id"]))
    raw = json.dumps(ordered, separators=(",", ":"), sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


ADULT_REFUSALS = frozenset({"adult_confirmation_required", "level_not_allowed"})


def list_facts(room: Room) -> tuple[Any, ...]:
    """What of a room can change a summary of the list, whoever reads it. The one place that
    decides whether the lists of a group are woken."""
    return (
        room.game,
        room.level,
        room.status,
        room.host_id,
        tuple(sorted(p["id"] for p in room.players if not p["left"])),
        json.dumps(room.options, sort_keys=True, default=str),
        room.meta.get("name"),
        tuple(room.meta.get("invited", [])),
    )


def default_band(person: Person) -> str:
    """The band of a new player: every member is an adult; a dependent by the share weight."""
    if person.is_member or person.weight_permille >= 1000:
        return "adult"
    if person.weight_permille >= 700:
        return "teen"
    if person.weight_permille >= 400:
        return "child"
    return "small"


def controlled(roster: Roster) -> frozenset[uuid.UUID]:
    """The people the caller's phone plays for: itself and the dependents it guards."""
    me = roster.me.id
    guarded = {
        p.id for p in roster.people.values() if p.kind == "dependent" and p.guardian_person_id == me
    }
    return frozenset({me, *guarded})


def phone_of(person: Person | None) -> uuid.UUID | None:
    """The member whose phone plays for this person."""
    if person is None:
        return None
    return person.guardian_person_id if person.kind == "dependent" else person.id


def with_guests(roster: Roster, room: Room | RoomHead) -> Roster:
    """The people of the group and the guests of this room. A guest whose phone is not in the group
    any more is left out, so such a guest counts as gone. Only for questions about this room."""
    people = dict(roster.people)
    for entry in room.players:
        guest = entry.get("guest")
        if guest is None:
            continue
        pid, phone = uuid.UUID(entry["id"]), roster.people.get(uuid.UUID(guest["phone"]))
        if phone is None or not phone.is_member:
            continue
        people[pid] = Person(
            id=pid,
            kind="dependent",
            user_id=None,
            display_name=guest["name"],
            role=None,
            weight_permille=1000,
            bearer_person_id=phone.id,
            guardian_person_id=phone.id,
            joined_at=phone.joined_at,
        )
    return replace(roster, people=people)


def new_player(person: Person) -> dict[str, Any]:
    return {
        "id": str(person.id),
        "band": default_band(person),
        "nokhodi": False,
        "team": None,
        "driver": False,
        "left": False,
    }


def engine_player(entry: dict[str, Any]) -> Player:
    return Player(entry["id"], entry["band"], entry["nokhodi"], entry["team"], entry["driver"])


def next_host(room: Room | RoomHead, roster: Roster) -> uuid.UUID | None:
    """The member who joined first and is still there; for a dependent, the guardian."""
    for entry in room.players:
        if entry["left"]:
            continue
        person = roster.people.get(uuid.UUID(entry["id"]))
        if person is None:
            continue
        if person.is_member:
            return person.id
        guardian = person.guardian_person_id
        if guardian is not None and guardian in roster.people:
            return guardian
    return None


def effective_host(room: Room | RoomHead, roster: Roster) -> uuid.UUID:
    """The host as of now: a host who left, or is not in the group any more, is replaced."""
    roster = with_guests(roster, room)
    host = str(room.host_id)
    if room.host_id in roster.people and any(
        p["id"] == host and not p["left"] for p in room.players
    ):
        return room.host_id
    return next_host(room, roster) or room.host_id


@dataclass
class Txn:
    """What an operation works on, inside the transaction of ``_change``."""

    s: AsyncSession
    roster: Roster
    room: Room
    engine: Engine
    ctx: Ctx
    mine: frozenset[uuid.UUID]
    touched: list[tuple[uuid.UUID, int, bool]]  # (room id, rev, a summary of the list changed)
    deleted: bool = False


async def _noop(_: Txn) -> None:
    return None


class GameService:
    """``engines`` is the registry (game name to engine) and ``items`` gives the pack of a game
    cut to a level; both are arguments so that tests can bring their own."""

    def __init__(
        self,
        auth: AuthService,
        engines: dict[str, Engine],
        items: ItemsFn,
        hub: RoomHub,
        *,
        clock: Clock = now_ms,
        rng: random.Random | None = None,
        adult: Callable[[str], bool] | None = None,
        fal: Callable[[], Sequence[FalPoem]] | None = None,
        adult_caller: Callable[[AsyncSession, Membership], Awaitable[bool]] | None = None,
    ) -> None:
        self.auth = auth
        self.engines = engines
        self.items = items
        # Tells whether the adult pack of a game is loaded; without it no game has one.
        self.adult = adult or (lambda game: False)
        # The poems of the Iraj Mirza fal (18+, outside git); none when the pack is not loaded.
        self.fal = fal or (lambda: ())
        # Whether the caller may get 18+ content: only when their own user has confirmed it
        # (``users.adult_confirmed_at``). Runs in the session of the request.
        self.adult_caller = adult_caller or self._caller_confirmed
        self.hub = hub
        self.clock = clock
        self.rng = rng or random.SystemRandom()

    # ------------------------------------------------------------------ helpers
    def _session(self, member: Membership):  # noqa: ANN202 - context manager
        return tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm)

    async def _confirmed(self, s: AsyncSession, user_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """The one rule of 18+ content: of these users, who is an active member of the group of
        the session and has confirmed their own age. A confirmation of someone else never counts
        for a user not named here."""
        ids = list(dict.fromkeys(str(i) for i in user_ids))
        if not ids:
            return set()
        return set((await s.execute(_ADULT_CONFIRMED, {"ids": ids})).scalars().all())

    async def _caller_confirmed(self, s: AsyncSession, member: Membership) -> bool:
        return member.user_id in await self._confirmed(s, [member.user_id])

    async def _need_adult_players(self, t: Txn, people: Sequence[Person]) -> None:
        """For a room of the level ``adult``: only members play, and each one has confirmed."""
        if any(not p.is_member or p.user_id is None for p in people):
            raise ApiError(403, "level_not_allowed")  # a dependent or a guest never plays it
        users = [p.user_id for p in people if p.user_id is not None]
        if len(await self._confirmed(t.s, users)) != len(set(users)):
            raise ApiError(403, "adult_confirmation_required")

    async def _hides(self, s: AsyncSession, member: Membership, room: Room) -> bool:
        """True when the game of this room must not be shown to the caller: 18+ content is only for
        a user who has confirmed, also when they only watch or have withdrawn while playing."""
        if room.level != "adult" or room.status == "lobby":  # nothing to show in a lobby
            return False
        return not await self.adult_caller(s, member)

    def _engine(self, game: str) -> Engine:
        engine = self.engines.get(game)
        if engine is None:
            raise not_found()
        return engine

    def _ctx(self, room: Room) -> Ctx:
        return Ctx(
            now=self.clock(),
            rng=self.rng,
            items=self.items(room.game, room.level),
            level=room.level,
        )

    async def _names(self, s: AsyncSession, roster: Roster) -> dict[uuid.UUID, str]:
        rows = (await s.execute(_PROFILES)).all()
        names = {row.person_id: row.display_name or "" for row in rows}
        for person in roster.people.values():
            if not person.is_member:
                names[person.id] = person.display_name or ""
        return names

    def _present(
        self,
        room: Room,
        engine: Engine,
        ctx: Ctx,
        roster: Roster,
        names: dict[uuid.UUID, str],
        *,
        hide: bool,
    ) -> dict[str, Any]:
        """The ``Room`` of the contract for the caller's phone. A player who is not in the group
        any more shows as left. ``hide`` (see ``_hides``) leaves the view out."""
        roster = with_guests(roster, room)
        mine = controlled(roster)
        scores = engine.scores(room.state) if room.status != "lobby" else {}
        # The engine spreads players without a team at the start, so in play the teams are in its
        # state; the entry keeps the choice of the lobby for the next game.
        teams: dict[str, int | None] = {}
        if engine.teams and room.status != "lobby":
            teams = {p["id"]: p.get("team") for p in room.state.get("players", [])}
        players: list[dict[str, Any]] = []
        my_ids: list[uuid.UUID] = []
        for entry in room.players:
            pid = uuid.UUID(entry["id"])
            person = roster.people.get(pid)
            gone = entry["left"] or person is None
            players.append(
                {
                    "id": pid,
                    "name": entry["guest"]["name"] if "guest" in entry else names.get(pid, ""),
                    "dependent": person is not None and not person.is_member,
                    "guest": "guest" in entry,
                    "band": entry["band"],
                    "nokhodi": entry["nokhodi"],
                    "driver": entry["driver"],
                    "team": teams.get(entry["id"], entry["team"]),
                    "score": int(scores.get(entry["id"], 0)),
                    "left": gone,
                }
            )
            if not gone and pid in mine:
                my_ids.append(pid)
        host = effective_host(room, roster)
        view = None
        deadline = None
        if room.status != "lobby":
            if not hide:
                view = engine.view(room.state, frozenset(str(i) for i in my_ids), ctx)
            if room.status == "playing":
                deadline = engine.deadline(room.state)
        return {
            "id": room.id,
            "group_id": room.group_id,
            "game": room.game,
            "level": room.level,
            "status": room.status,
            "rev": room.rev,
            "now": ctx.now,
            "deadline": deadline,
            "host_id": host,
            "is_host": host == roster.me.id,
            "my_player_ids": my_ids,
            "players": players,
            "options": room.options,
            "name": room.meta.get("name"),
            "invited_person_ids": [uuid.UUID(i) for i in room.meta.get("invited", [])],
            "view": view,
        }

    # ---- the pure rules on a working copy of a room
    def _remove(self, room: Room, engine: Engine | None, ctx: Ctx | None, ids: set[str]) -> None:
        """Takes players out: gone in a lobby, skipped (``left``) in a game."""
        if not ids:
            return
        if room.status == "lobby":
            room.players = [p for p in room.players if p["id"] not in ids]
            return
        for entry in room.players:
            if entry["id"] in ids and not entry["left"]:
                if room.status == "playing" and engine is not None and ctx is not None:
                    room.state = engine.leave(room.state, entry["id"], ctx)
                entry["left"] = True

    def _settle(self, room: Room, engine: Engine | None, ctx: Ctx | None, roster: Roster) -> bool:
        """After every change: players who left the group are skipped, a host who left is
        replaced, a game below ``min_players`` or over finishes. True when nobody is left."""
        known = set(with_guests(roster, room).people)
        gone = {p["id"] for p in room.players if not p["left"] and uuid.UUID(p["id"]) not in known}
        self._remove(room, engine, ctx, gone)
        active = [p for p in room.players if not p["left"]]
        if not active:
            return True
        room.host_id = effective_host(room, roster)
        if room.status == "playing" and engine is not None:
            if engine.finished(room.state) or len(active) < engine.min_players:
                room.status = "finished"
        return False

    def _depart(self, room: Room, ids: set[str], roster: Roster) -> bool:
        """Takes players out of a room that is not the one of the request. True: delete it."""
        engine = self.engines.get(room.game)
        ctx = self._ctx(room) if engine is not None else None
        if room.status == "playing" and engine is not None and ctx is not None:
            room.state = engine.tick(room.state, ctx)
        self._remove(room, engine, ctx, ids)
        return self._settle(room, engine, ctx, roster)

    async def _save(
        self,
        s: AsyncSession,
        room: Room,
        loaded: Room,
        deleted: bool,
        touched: list[tuple[uuid.UUID, int, bool]],
    ) -> None:
        if deleted:
            await store.delete(s, room.id)
            touched.append((room.id, loaded.rev + 1, True))
        elif room != loaded:
            if not store.state_fits(room.state):
                # Ends the transaction with a rollback: the room keeps its old state.
                raise ApiError(409, "wrong_phase")
            room.rev = loaded.rev + 1
            await store.update(s, room)
            touched.append((room.id, room.rev, list_facts(room) != list_facts(loaded)))

    async def _leave_elsewhere(
        self,
        s: AsyncSession,
        roster: Roster,
        keep: uuid.UUID | None,
        touched: list[tuple[uuid.UUID, int, bool]],
    ) -> None:
        """A phone is in one room of a group: its players leave every other open room. The caller
        holds the lock of the group, so two such requests cannot run together."""
        for other in await store.lock_open_rooms(s, roster.group_id):
            mine = {str(i) for i in controlled(with_guests(roster, other))}
            ids = {p["id"] for p in other.players if not p["left"] and p["id"] in mine}
            if other.id == keep or not ids:
                continue
            loaded = copy.deepcopy(other)
            empty = self._depart(other, ids, roster)
            await self._save(s, other, loaded, empty, touched)

    async def _publish(
        self, touched: list[tuple[uuid.UUID, int, bool]], group_id: uuid.UUID
    ) -> None:
        """The room channels, then the channel of the group (the lists wait on it) only when a
        summary of the list can have changed: open, delete, and what ``list_facts`` holds."""
        for room_id, rev, _ in touched:
            await self.hub.publish(room_id, rev)
        if any(visible for _, _, visible in touched):
            await self.hub.publish_group(group_id)

    async def _change(
        self,
        member: Membership,
        room_id: uuid.UUID,
        op: Callable[[Txn], Awaitable[None]],
        *,
        lock_group: bool = False,
    ) -> dict[str, Any] | None:
        """The one way to change a room. ``op`` works on a ``Txn`` and raises ``ApiError`` or
        ``GameError`` to refuse; the deadlines that were over are still written then. Returns the
        room for the caller, or None when the room is gone."""
        touched: list[tuple[uuid.UUID, int, bool]] = []
        failure: ApiError | GameError | None = None
        response: dict[str, Any] | None = None
        async with self._session(member) as s:
            # Lock order: the group (when asked for), then the room, then the people are read.
            if lock_group:
                roster = await locked_roster(s, member.group_id, member.user_id)
            room = await store.fetch(s, room_id, lock=True)
            if room is None or room.group_id != member.group_id:
                raise not_found()
            if not lock_group:
                roster = await read_roster(s, member.group_id, member.user_id)
            roster = with_guests(roster, room)
            engine = self._engine(room.game)
            ctx = self._ctx(room)
            loaded = copy.deepcopy(room)
            if room.status == "playing":
                room.state = engine.tick(room.state, ctx)
            t = Txn(s, roster, room, engine, ctx, controlled(roster), touched)
            t.deleted = self._settle(room, engine, ctx, roster)
            if t.deleted:
                failure = not_found()  # nobody is in the room any more
            else:
                ticked = copy.deepcopy(room)
                try:
                    await op(t)
                except (ApiError, GameError) as exc:
                    failure = exc
                    t.room, t.deleted = ticked, False
                else:
                    if not t.deleted:
                        t.deleted = self._settle(t.room, engine, ctx, roster)
            await self._save(s, t.room, loaded, t.deleted, touched)
            if failure is None and not t.deleted:
                names = await self._names(s, roster)
                hide = await self._hides(s, member, t.room)
                response = self._present(t.room, engine, ctx, roster, names, hide=hide)
        await self._publish(touched, member.group_id)
        if isinstance(failure, GameError):
            raise game_error(failure)
        if failure is not None:
            raise failure
        return response

    # ------------------------------------------------------------------ reading
    async def catalog(self, member: Membership) -> dict[str, Any]:
        async with self._session(member) as s:
            allowed = bool((await s.execute(_ALLOWED)).scalar_one())
            confirmed = await self.adult_caller(s, member)
        games = []
        for e in sorted(self.engines.values(), key=lambda e: e.game):
            open_adult = self.adult(e.game)
            games.append(
                {
                    "game": e.game,
                    # `adult` is available only when the game has an adult pack; else it is locked.
                    "levels": [lv for lv in e.levels if lv != "adult" or open_adult],
                    "locked_levels": ["adult"] if "adult" in e.levels and not open_adult else [],
                    "level_rules": {k: list(v) for k, v in getattr(e, "level_rules", {}).items()},
                    "min_players": e.min_players,
                    "max_players": e.max_players,
                }
            )
        if not self.fal():
            fal = "unavailable"
        elif not allowed:
            fal = "locked"
        elif not confirmed:
            fal = "confirm"
        else:
            fal = "open"
        return {"can_open": allowed, "fal_iraj": fal, "adult_confirmed": confirmed, "games": games}

    async def fal_iraj(self, member: Membership) -> dict[str, Any]:
        """A random poem of the 18+ fal. Needs the games right and the right to 18+ content."""
        await self._limit_read(member)
        async with self._session(member) as s:
            if not bool((await s.execute(_ALLOWED)).scalar_one()):
                raise ApiError(403, "games_locked")
            confirmed = await self.adult_caller(s, member)
        poems = self.fal()
        if not poems:
            raise ApiError(404, "fal_unavailable")
        if not confirmed:
            raise ApiError(403, "adult_confirmation_required")
        return {"poem": self.rng.choice(poems).to_json()}

    async def purge_expired(self) -> int:
        """A step of the sweeper: one batch of the expired rooms of all groups. No user."""
        async with self.auth.sm() as s, s.begin():
            return await store.purge_all_expired(s)

    async def _limit_read(self, member: Membership) -> None:
        await self.auth.limiter.hit("games:read:usr", str(member.user_id), *READS_PER_USER)

    async def _limit_write(self, member: Membership) -> None:
        await self.auth.limiter.hit("games:write:usr", str(member.user_id), *WRITES_PER_USER)

    async def _rooms(self, member: Membership) -> dict[str, Any]:
        async with self._session(member) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            rooms = await store.open_rooms(s, member.group_id)
            names = await self._names(s, roster)
        summaries = []
        for room in rooms:
            here = with_guests(roster, room)
            mine = {str(i) for i in controlled(here)}
            known = {str(i) for i in here.people}
            active = [p for p in room.players if not p["left"] and p["id"] in known]
            host = effective_host(room, roster)
            joined = any(p["id"] in mine for p in active)
            summaries.append(
                {
                    "id": room.id,
                    "game": room.game,
                    "level": room.level,
                    "status": room.status,
                    "host_id": host,
                    "host_name": names.get(host, ""),
                    "name": room.meta.get("name"),
                    "options": room.options,
                    "player_count": len(active),
                    "joined": joined,
                    "invited": not joined and str(roster.me.id) in room.meta.get("invited", []),
                }
            )
        return {"rooms": summaries, "token": list_token(summaries)}

    async def list_rooms(
        self, member: Membership, after_token: str | None = None, wait: int = 0
    ) -> dict[str, Any] | None:
        """The open rooms, or None (204) when the token is still ``after_token`` after ``wait``
        seconds. The wait is the one of ``get_room``, with its own limit in the hub (one waiting
        list request per user and group) so that it never displaces a poll of a room."""
        await self._limit_read(member)
        if after_token is None or wait <= 0:
            out = await self._rooms(member)
            return out if after_token is None or out["token"] != after_token else None
        started = time.monotonic()
        waiter = self.hub.register_list(member.group_id, member.user_id)
        try:
            while True:
                if waiter is not None:
                    waiter.event.clear()
                out = await self._rooms(member)
                if out["token"] != after_token:
                    return out
                remaining = wait - (time.monotonic() - started)
                if remaining <= 0 or self.hub.stopping or (waiter is not None and waiter.displaced):
                    return None
                if waiter is None:
                    await self.hub.pause(min(remaining, NO_WAITER_POLL_SECONDS))
                    await self._limit_read(member)  # every re-read without a waiter is a read
                elif self.hub.live:
                    await waiter.wait(remaining)
                else:
                    await waiter.wait(min(remaining, NO_WAITER_POLL_SECONDS))
                    await self._limit_read(member)
        finally:
            if waiter is not None:
                self.hub.unregister(waiter)

    async def _read(self, member: Membership, room_id: uuid.UUID) -> dict[str, Any]:
        """The room for the caller. No lock and no write unless a deadline is over."""
        async with self._session(member) as s:
            room = await store.fetch(s, room_id)
            if room is None or room.group_id != member.group_id:
                raise not_found()
            roster = await read_roster(s, member.group_id, member.user_id)
            engine = self._engine(room.game)
            ctx = self._ctx(room)
            if room.status != "playing" or engine.tick(room.state, ctx) == room.state:
                names = await self._names(s, roster)
                hide = await self._hides(s, member, room)
                return self._present(room, engine, ctx, roster, names, hide=hide)
        return await self._changed(member, room_id, _noop)

    async def get_room(
        self, member: Membership, room_id: uuid.UUID, after_rev: int | None, wait: int
    ) -> dict[str, Any] | None:
        """The room, or None (204) when its ``rev`` is still ``after_rev`` after ``wait`` seconds.

        No transaction is open while the request waits; every wake-up reads the room again, with
        the access check of a normal read. The wait ends at the deadline of the room, where the
        read writes the ticked state and so changes ``rev``. Without a subscriber, or without a
        free place to wait, the room is read again every ``NO_WAITER_POLL_SECONDS``.
        """
        await self._limit_read(member)
        if after_rev is None or wait <= 0:
            room = await self._read(member, room_id)
            return room if after_rev is None or room["rev"] != after_rev else None
        started = time.monotonic()
        waiter = self.hub.register(room_id, member.user_id)
        try:
            while True:
                if waiter is not None:
                    waiter.event.clear()  # a change after this point is seen by the read below
                room = await self._read(member, room_id)
                if room["rev"] != after_rev:
                    return room
                remaining = wait - (time.monotonic() - started)
                if remaining <= 0 or self.hub.stopping or (waiter is not None and waiter.displaced):
                    return None
                until_deadline = (
                    None if room["deadline"] is None else (room["deadline"] - room["now"]) / 1000
                )
                if until_deadline is not None and until_deadline > 0:
                    remaining = min(remaining, until_deadline + 0.05)
                if waiter is None:
                    await self.hub.pause(min(remaining, NO_WAITER_POLL_SECONDS))
                elif self.hub.live:
                    await waiter.wait(remaining)
                else:  # the subscriber is gone: nobody would set the event for a change
                    await waiter.wait(min(remaining, NO_WAITER_POLL_SECONDS))
        finally:
            if waiter is not None:
                self.hub.unregister(waiter)

    # ------------------------------------------------------------------ opening
    async def open_room(self, member: Membership, body: RoomCreateIn) -> dict[str, Any]:
        engine = self.engines.get(body.game)
        if engine is None:
            raise ApiError(422, "invalid_action")
        if body.level == "adult" and not (body.level in engine.levels and self.adult(body.game)):
            raise ApiError(403, "level_not_allowed")
        if body.level not in LEVELS or body.level not in engine.levels:
            raise ApiError(422, "invalid_action")
        check_body_json(body.options)
        if store.META_KEY in body.options:  # the key where a room keeps its name and invitations
            raise ApiError(422, "invalid_action")
        try:
            options = engine.options(body.options)
        except GameError as exc:
            raise game_error(exc) from None
        name = self._room_name(body.name)
        await self.auth.limiter.hit("games:room:usr", str(member.user_id), *ROOMS_PER_USER)
        touched: list[tuple[uuid.UUID, int, bool]] = []
        try:
            async with self._session(member) as s:
                roster = await locked_roster(s, member.group_id, member.user_id)
                invited = self._invited(roster, body.invite_person_ids)
                if not bool((await s.execute(_ALLOWED)).scalar_one()):
                    raise ApiError(403, "games_locked")
                if body.level == "adult" and not await self.adult_caller(s, member):
                    raise ApiError(403, "adult_confirmation_required")
                await store.purge_expired(s, member.group_id)
                await self._leave_elsewhere(s, roster, None, touched)
                if await store.count_open(s, member.group_id) >= MAX_OPEN_ROOMS:
                    raise ApiError(409, "too_many_rooms")
                room = Room(
                    id=uuid.uuid4(),
                    group_id=member.group_id,
                    game=body.game,
                    level=body.level,
                    status="lobby",
                    host_id=roster.me.id,
                    players=[new_player(roster.me)],
                    options=options,
                    state={},
                    recent=[],
                    rev=1,
                    meta={k: v for k, v in (("name", name), ("invited", invited)) if v},
                )
                ctx = self._ctx(room)
                t = Txn(s, roster, room, engine, ctx, controlled(roster), touched)
                try:
                    await self._maybe_autostart(t)
                except GameError as exc:
                    raise game_error(exc) from None
                await store.insert(s, room)
                touched.append((room.id, room.rev, True))
                names = await self._names(s, roster)
                # A lobby has no view to hide. A room that started at once may be an adult
                # truth_dare room, so the view is hidden for a caller who did not confirm.
                hide = await self._hides(s, member, room)
                response = self._present(room, engine, ctx, roster, names, hide=hide)
        except DBAPIError as exc:
            # The insert policy refused the row: the right to open a room ended meanwhile.
            if getattr(exc.orig, "sqlstate", None) == _INSUFFICIENT_PRIVILEGE:
                raise ApiError(403, "games_locked") from None
            raise
        await self._publish(touched, member.group_id)
        return response

    @staticmethod
    def _room_name(raw: str | None) -> str | None:
        """The name of a room: trimmed, at most 40 characters, the character rules of a guest name;
        empty is no name."""
        if raw is None or not raw.strip():
            return None
        try:
            return clean_display_name(raw, max_length=MAX_ROOM_NAME)
        except ApiError:
            raise ApiError(422, "invalid_action") from None

    @staticmethod
    def _invited(roster: Roster, ids: Sequence[uuid.UUID]) -> list[str]:
        """Active members of this group only: a guest, a dependent, an unknown id or one of
        another group is refused."""
        out = list(dict.fromkeys(ids))
        if len(out) > MAX_INVITED or any(roster.active_member(i) is None for i in out):
            raise ApiError(422, "invalid_action")
        return [str(i) for i in out]

    # ------------------------------------------------------------------ changing
    async def join(
        self, member: Membership, room_id: uuid.UUID, player_ids: list[uuid.UUID] | None
    ) -> dict[str, Any]:
        async def op(t: Txn) -> None:
            await self._op_join(t, player_ids)

        await self._limit_write(member)
        return await self._changed(member, room_id, op, lock_group=True)

    async def add_guest(
        self, member: Membership, room_id: uuid.UUID, body: GuestIn
    ) -> dict[str, Any]:
        try:
            name = clean_display_name(body.name, max_length=MAX_GUEST_NAME)
        except ApiError:
            raise ApiError(422, "invalid_action") from None

        async def op(t: Txn) -> None:
            await self._op_guest(t, name, body.band)

        await self._limit_write(member)
        return await self._changed(member, room_id, op)

    async def leave(
        self, member: Membership, room_id: uuid.UUID, player_ids: list[uuid.UUID] | None
    ) -> None:
        async def op(t: Txn) -> None:
            self._op_leave(t, player_ids)

        await self._limit_write(member)
        await self._change(member, room_id, op)

    async def patch_player(
        self, member: Membership, room_id: uuid.UUID, player_id: uuid.UUID, body: PlayerPatchIn
    ) -> dict[str, Any]:
        async def op(t: Txn) -> None:
            self._op_patch(t, player_id, body)

        await self._limit_write(member)
        return await self._changed(member, room_id, op)

    async def start(self, member: Membership, room_id: uuid.UUID) -> dict[str, Any]:
        await self._limit_write(member)
        return await self._changed(member, room_id, self._op_start)

    async def again(self, member: Membership, room_id: uuid.UUID) -> dict[str, Any]:
        # The room becomes open again: the lock of the group keeps the count of open rooms true.
        await self._limit_write(member)
        return await self._changed(member, room_id, self._op_again, lock_group=True)

    async def delete(self, member: Membership, room_id: uuid.UUID) -> None:
        await self._limit_write(member)
        await self._change(member, room_id, self._op_delete)

    async def act(self, member: Membership, room_id: uuid.UUID, body: ActionIn) -> dict[str, Any]:
        check_body_json(body.data)
        await self.auth.limiter.hit("games:action:usr", str(member.user_id), *ACTIONS_PER_USER)

        async def op(t: Txn) -> None:
            self._op_action(t, body)

        return await self._changed(member, room_id, op)

    async def _changed(
        self,
        member: Membership,
        room_id: uuid.UUID,
        op: Callable[[Txn], Awaitable[None]],
        *,
        lock_group: bool = False,
    ) -> dict[str, Any]:
        room = await self._change(member, room_id, op, lock_group=lock_group)
        if room is None:  # the room ended with this change; the caller asked for a room
            raise not_found()
        return room

    # ---- the operations, each on the working copy of the locked room
    def _need_host(self, t: Txn) -> None:
        if t.room.host_id != t.roster.me.id:
            raise ApiError(403, "not_allowed")

    async def _op_join(self, t: Txn, player_ids: list[uuid.UUID] | None) -> None:
        room, roster = t.room, t.roster
        ids = list(dict.fromkeys(player_ids)) if player_ids else [roster.me.id]
        persons: list[Person] = []
        for pid in ids:
            person = roster.people.get(pid)
            if person is None:
                raise not_found()
            if pid not in t.mine:
                raise ApiError(403, "not_allowed")
            persons.append(person)
        existing = {p["id"]: p for p in room.players}
        fresh: list[Person] = []
        for person in persons:
            entry = existing.get(str(person.id))
            if entry is None:
                fresh.append(person)
            elif entry["left"]:
                raise ApiError(409, "wrong_phase")  # who left a game that started stays out
        if not fresh:
            return
        if room.level == "adult":
            await self._need_adult_players(t, fresh)
        if room.status == "finished" or (room.status == "playing" and not t.engine.late_join):
            raise ApiError(409, "wrong_phase")
        active = sum(1 for p in room.players if not p["left"])
        if active + len(fresh) > t.engine.max_players:
            raise ApiError(409, "room_full")
        for person in fresh:
            entry = new_player(person)
            room.players.append(entry)
            if room.status == "playing":
                room.state = t.engine.join(room.state, engine_player(entry), t.ctx)
        await self._maybe_autostart(t)
        # Last, so that a refusal above leaves the other rooms alone.
        await self._leave_elsewhere(t.s, roster, room.id, t.touched)

    def _patch_state(
        self, t: Txn, entry: dict[str, Any], player_id: uuid.UUID, body: PlayerPatchIn
    ) -> None:
        """Carries the settings of a player into the state of a game that runs. The new row is
        first tried as a join of that player (a pack for the band must exist), on a copy."""
        person = t.roster.people.get(player_id)
        if body.band is not None and body.band != "adult" and (person is None or person.is_member):
            raise ApiError(422, "invalid_action")
        new = {
            "band": body.band if body.band is not None else entry["band"],
            "nokhodi": body.nokhodi if body.nokhodi is not None else entry["nokhodi"],
            "driver": body.driver if body.driver is not None else entry["driver"],
        }
        rows = t.room.state.get("players", [])
        row = next((r for r in rows if r["id"] == entry["id"] and not r["left"]), None)
        if row is None:
            return
        probe = copy.deepcopy(t.room.state)
        next(r for r in probe["players"] if r["id"] == entry["id"])["left"] = True
        player = Player(entry["id"], new["band"], new["nokhodi"], entry["team"], new["driver"])
        t.engine.join(probe, player, t.ctx)  # raises GameError when the game cannot take it
        row.update({k: v for k, v in new.items() if k in row})

    async def _maybe_autostart(self, t: Txn) -> None:
        """The one place that starts a lobby by itself: a game that can be joined while it runs
        starts as soon as its active players reach ``min_players``, with the checks of ``start``.
        Every path that adds a player (open, join, guest) ends here."""
        room = t.room
        if room.status != "lobby" or not t.engine.late_join:
            return
        if sum(1 for p in room.players if not p["left"]) >= t.engine.min_players:
            try:
                await self._begin(t)
            except ApiError as exc:
                if exc.code not in ADULT_REFUSALS:
                    raise
                # The 18+ checks failed (a withdrawn confirmation, a player who left the group):
                # the room stays a lobby; ``start`` by the host stays strict. ``_begin`` changes
                # the room only after its checks.
                return

    async def _begin(self, t: Txn) -> None:
        """Lobby to playing: the 18+ checks of every player, the minimum, the engine's start."""
        room = t.room
        entries = [p for p in room.players if not p["left"]]
        if room.level == "adult":
            # A confirmation can be withdrawn after the player joined: every player again.
            people = [t.roster.people.get(uuid.UUID(p["id"])) for p in entries]
            if any(p is None for p in people):
                # Not in the group any more: cannot have confirmed for this group.
                raise ApiError(403, "adult_confirmation_required")
            await self._need_adult_players(t, [p for p in people if p is not None])
        active = [engine_player(p) for p in entries]
        if len(active) < t.engine.min_players:
            raise ApiError(409, "not_enough_players")
        room.state = t.engine.start(active, room.options, t.ctx)
        room.status = "playing"
        room.recent = []

    async def _op_guest(self, t: Txn, name: str, band: str) -> None:
        room, me = t.room, str(t.roster.me.id)
        if room.level == "adult":
            raise ApiError(403, "level_not_allowed")  # a guest has no account to confirm
        # Only a phone that plays here brings a guest: the guest goes where that phone goes.
        if not any(p["id"] == me and not p["left"] for p in room.players):
            raise ApiError(403, "not_allowed")
        if room.status == "finished" or (room.status == "playing" and not t.engine.late_join):
            raise ApiError(409, "wrong_phase")
        if sum(1 for p in room.players if not p["left"]) >= t.engine.max_players:
            raise ApiError(409, "room_full")
        # Who comes and goes in a game that runs stays in the row, so that is bounded too.
        if sum(1 for p in room.players if "guest" in p) >= MAX_GUESTS:
            raise ApiError(409, "room_full")
        entry = {
            "id": str(uuid.uuid4()),
            "band": band,
            "nokhodi": False,
            "team": None,
            "driver": False,
            "left": False,
            "guest": {"name": name, "phone": me},
        }
        room.players.append(entry)
        if room.status == "playing":
            room.state = t.engine.join(room.state, engine_player(entry), t.ctx)
        await self._maybe_autostart(t)

    def _op_leave(self, t: Txn, player_ids: list[uuid.UUID] | None) -> None:
        room = t.room
        if player_ids is None:
            gone = {p["id"] for p in room.players if not p["left"] and uuid.UUID(p["id"]) in t.mine}
        else:
            gone = set()
            for pid in dict.fromkeys(player_ids):
                entry = next((p for p in room.players if p["id"] == str(pid)), None)
                if entry is None:
                    raise not_found()
                if pid not in t.mine:
                    raise ApiError(403, "not_allowed")
                if not entry["left"]:
                    gone.add(entry["id"])
        self._remove(room, t.engine, t.ctx, gone)

    def _op_patch(self, t: Txn, player_id: uuid.UUID, body: PlayerPatchIn) -> None:
        room = t.room
        entry = next((p for p in room.players if p["id"] == str(player_id) and not p["left"]), None)
        if entry is None:
            raise not_found()
        if room.host_id != t.roster.me.id and player_id not in t.mine:
            raise ApiError(403, "not_allowed")
        fields = body.model_fields_set
        changes = {"band", "nokhodi", "team", "driver"} & fields
        live = room.status == "playing" and t.engine.late_join and "team" not in changes
        if changes and room.status != "lobby":
            # A game that is joined while it runs starts by itself, so the settings of a player
            # are still changed in it, by the phone of that player (never by the host for others).
            if not live or player_id not in t.mine:
                raise ApiError(409, "wrong_phase")
            self._patch_state(t, entry, player_id, body)
        if body.band is not None:
            person = t.roster.people.get(player_id)
            if body.band != "adult" and (person is None or person.is_member):
                raise ApiError(422, "invalid_action")  # only a dependent is below adult
            # The band of a dependent belongs to the phone of the guardian, not to the host.
            if player_id not in t.mine:
                raise ApiError(403, "not_allowed")
            entry["band"] = body.band
        if body.nokhodi is not None:
            entry["nokhodi"] = body.nokhodi
        if body.driver is not None:
            entry["driver"] = body.driver
        if "team" in fields:
            if body.team is not None and not t.engine.teams:
                raise ApiError(422, "invalid_action")
            entry["team"] = body.team

    async def _op_start(self, t: Txn) -> None:
        room = t.room
        self._need_host(t)
        if room.status == "playing":
            return  # already started (also by itself): the room is the answer
        if room.status != "lobby":
            raise ApiError(409, "wrong_phase")
        await self._begin(t)

    async def _op_again(self, t: Txn) -> None:
        room = t.room
        self._need_host(t)
        if room.status != "finished":
            raise ApiError(409, "wrong_phase")
        # A finished room is not open, so this is the same as opening one.
        if not bool((await t.s.execute(_ALLOWED)).scalar_one()):
            raise ApiError(403, "games_locked")
        if await store.count_open(t.s, room.group_id) >= MAX_OPEN_ROOMS:
            raise ApiError(409, "too_many_rooms")
        # A phone is in one room of a group. Who went on to another open room stays there; the host
        # asked for this one, so the phone of the host leaves the others.
        people = t.roster.people
        busy = {
            phone_of(with_guests(t.roster, other).people.get(uuid.UUID(p["id"])))
            for other in await store.open_rooms(t.s, room.group_id)
            for p in other.players
            if not p["left"]
        } - {t.roster.me.id}
        room.players = [
            p
            for p in room.players
            if not p["left"] and phone_of(people.get(uuid.UUID(p["id"]))) not in busy
        ]
        room.status = "lobby"
        room.state = {}
        room.recent = []
        # A game that is joined while it runs plays again at once when it has enough players.
        await self._maybe_autostart(t)
        # Last, so that a refusal above leaves the other rooms alone.
        await self._leave_elsewhere(t.s, t.roster, room.id, t.touched)

    async def _op_delete(self, t: Txn) -> None:
        self._need_host(t)
        t.deleted = True

    def _op_action(self, t: Txn, body: ActionIn) -> None:
        room = t.room
        entry = next((p for p in room.players if p["id"] == str(body.player_id)), None)
        if entry is None:
            raise not_found()
        # The phone must control the player it names; the request is not trusted for that.
        if body.player_id not in t.mine:
            raise ApiError(403, "not_allowed")
        if entry["left"]:
            raise ApiError(409, "wrong_phase")
        if body.type in HOST_ACTIONS[""] | HOST_ACTIONS.get(room.game, frozenset()):
            self._need_host(t)
        elif (
            room.game == "truth_dare"
            and body.type in HOLD_ACTIONS
            and entry["id"] != room.state.get("current")
        ):  # a hold is for the current player, or for the host
            self._need_host(t)
        action_id = str(body.action_id)
        if action_id in room.recent:  # a repeat changes nothing
            return
        if room.status != "playing":
            raise ApiError(409, "wrong_phase")
        ctx = replace(t.ctx, host=effective_host(room, t.roster) == t.roster.me.id)
        room.state = t.engine.apply(room.state, entry["id"], body.type, body.data, ctx)
        room.recent = [*room.recent, action_id][-RECENT_ACTIONS:]
