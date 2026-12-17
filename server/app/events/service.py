"""Event use cases (ADR-0005). All SQL is constant text with bound parameters.

Everything runs in ``tenant_session`` of a confirmed membership. RLS shows only the events the
caller may see, so a missing row is the 404 for unknown and invisible ids alike; role checks come
after it. A write locks the group row first (so the roster it validates against cannot change
before the commit) and then the event row. Nothing here logs names or places.
"""

import logging
import uuid
from collections.abc import Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AVATAR_URL_TTL_SECONDS, AuthService, clean_display_name
from app.db import tenant_session
from app.errors import ApiError
from app.events.lifecycle import EDITABLE, Clock, capabilities, phase_of, system_clock, today
from app.events.schemas import (
    AttendeeIn,
    AttendeeUpdateIn,
    EventCreateIn,
    EventUpdateIn,
    GuestCreateIn,
    GuestUpdateIn,
)
from app.events.validation import (
    check_dates,
    clean_event_name,
    clean_location_label,
    coordinates,
    decode_cursor,
    encode_cursor,
)
from app.expenses.service import RECEIPT_URL_TTL_SECONDS
from app.groups.membership import Roster, locked_roster, not_found, read_roster
from app.groups.service import Membership, invalid_person, limit_reached, not_admin
from app.ledger import dong
from app.push.notices import PushNotices

logger = logging.getLogger("opendong.events")

# Rate limit: (limit, window in seconds).
EVENT_CREATE_PER_USER = (30, 3600)
MAX_OPEN_EVENTS_PER_GROUP = 500
MAX_GUESTS_PER_EVENT = 50
COVER_PREFIX = "event-covers/"  # the form of the key is a CHECK of migration 0017

_EVENT = text("SELECT * FROM events WHERE group_id = :g AND id = :e")
# Holds off parallel writes while the several reads of one event run.
_SHARE_EVENT = text("SELECT id FROM events WHERE group_id = :g AND id = :e FOR SHARE")
_EVENT_FOR_WRITE = text("SELECT * FROM events WHERE group_id = :g AND id = :e FOR UPDATE")

# The page is read in the order of the index events_group_date and stops at its size; the counts
# of the whole page come from one call of app_event_counts() (ADR-0006), which judges visibility
# once per event. It takes 100 ids: the extra row that only says "there is more" gets no counts.
_LIST = text(
    "WITH page AS MATERIALIZED ("
    "SELECT e.id, e.name, e.status, e.start_date, e.end_date, e.start_time, e.location_label, "
    "e.organizer_person_id "
    "FROM events e WHERE e.group_id = :g "
    # The first condition is implied by the second; it bounds the index scan.
    "AND e.start_date <= COALESCE(CAST(:after_date AS date), DATE 'infinity') "
    "AND (CAST(:after_date AS date) IS NULL OR e.start_date < CAST(:after_date AS date) "
    "OR e.id > CAST(:after_id AS uuid)) "
    # The phase, as lifecycle.phase_of says it. Only 'scheduled' splits into three.
    "AND (CAST(:phases AS text[]) IS NULL "
    "OR (e.status <> 'scheduled' AND e.status = ANY(CAST(:phases AS text[]))) "
    "OR (e.status = 'scheduled' AND ("
    "('upcoming' = ANY(CAST(:phases AS text[])) AND e.start_date > CAST(:today AS date)) "
    "OR ('active' = ANY(CAST(:phases AS text[])) AND e.start_date <= CAST(:today AS date) "
    "AND COALESCE(e.end_date, e.start_date) >= CAST(:today AS date)) "
    "OR ('past' = ANY(CAST(:phases AS text[])) "
    "AND COALESCE(e.end_date, e.start_date) < CAST(:today AS date))))) "
    "ORDER BY e.start_date DESC, e.id LIMIT :n) "
    "SELECT page.*, c.attendee_count, c.guest_count, c.i_am_attending "
    "FROM page LEFT JOIN app_event_counts(ARRAY("
    "SELECT id FROM page ORDER BY start_date DESC, id LIMIT :size)) c ON c.event_id = page.id "
    "ORDER BY page.start_date DESC, page.id"
)

# The fields of a whole page from one call, which judges visibility once per event (migration
# 0017). It takes 100 ids, as many as the largest page.
_CARDS = text(
    "SELECT event_id, cover_object_key, expense_total, weight_total_permille, "
    "attendee_preview, my_net FROM app_event_cards(CAST(:ids AS uuid[]))"
)
# When the newest files of others were shared, newest first: the app counts those it has not shown
# yet. Runs under the RLS of event_files; the index on (event_id, created_at) stops each scan.
RECENT_FILES = 20
_RECENT_FILES = text(
    "SELECT asked.id AS event_id, ARRAY("
    "SELECT f.created_at FROM event_files f "
    "WHERE f.event_id = asked.id "
    "AND f.uploaded_by_person_id <> (SELECT app_current_person_id()) "
    "ORDER BY f.created_at DESC, f.id LIMIT :n) AS times "
    "FROM unnest(CAST(:ids AS uuid[])) AS asked(id)"
)
_PROFILES = text("SELECT person_id, display_name, avatar_key FROM group_member_profiles()")
_NO_CARD: dict[str, Any] = {
    "cover_url": None,
    "expense_total": 0,
    "weight_total_permille": 0,
    "attendee_preview": [],
    "my_net": None,
    "recent_file_times": [],
}

_ATTENDEES = text(
    "SELECT a.id, a.person_id, p.kind, p.display_name, "
    "COALESCE(a.weight_permille_snapshot, a.weight_override_permille, p.weight_permille) "
    "AS weight_permille, "
    "COALESCE(a.bearer_person_id_snapshot, a.bearer_override_person_id, p.bearer_person_id) "
    "AS bearer_person_id, "
    "a.weight_override_permille, a.bearer_override_person_id, "
    "a.weight_permille_snapshot IS NOT NULL AS frozen "
    "FROM event_attendees a "
    "JOIN group_people p ON p.group_id = a.group_id AND p.id = a.person_id "
    "WHERE a.event_id = :e ORDER BY p.kind DESC, p.joined_at, p.id"
)
_GUESTS = text(
    "SELECT id, display_name, weight_permille, mode, sponsor_person_id FROM event_guests "
    "WHERE event_id = :e ORDER BY created_at, id"
)

# One statement: the RLS check of every row sees the attendance as it was before the change.
_UPSERT_ATTENDEES = text(
    "INSERT INTO event_attendees (event_id, group_id, person_id, weight_override_permille, "
    "bearer_override_person_id) "
    "SELECT CAST(:e AS uuid), CAST(:g AS uuid), t.person, t.weight, t.bearer "
    "FROM unnest(CAST(:people AS uuid[]), CAST(:weights AS integer[]), "
    "CAST(:bearers AS uuid[])) WITH ORDINALITY AS t(person, weight, bearer, position) "
    "ORDER BY t.position "
    "ON CONFLICT (event_id, person_id) DO UPDATE SET "
    "weight_override_permille = EXCLUDED.weight_override_permille, "
    "bearer_override_person_id = EXCLUDED.bearer_override_person_id"
)

# A live expense keeps its event from being cancelled and its payers from being dropped
# (ADR-0006). The database guards are the rule; these answer first for a caller who sees them.
_HAS_EXPENSES = text(
    "SELECT EXISTS (SELECT 1 FROM expenses "
    "WHERE group_id = :g AND event_id = :e AND deleted_at IS NULL)"
)
_DROPS_PAYER = text(
    "SELECT EXISTS (SELECT 1 FROM expense_payers p JOIN expenses x "
    "ON x.group_id = p.group_id AND x.event_id = p.event_id AND x.id = p.expense_id "
    "WHERE p.group_id = :g AND p.event_id = :e AND x.deleted_at IS NULL "
    "AND p.person_id <> ALL(CAST(:keep AS uuid[])))"
)
_TOUCH = text("UPDATE events SET updated_at = now() WHERE group_id = :g AND id = :e")
_PUBLISH = text(
    "UPDATE events SET status = 'scheduled', published_at = now(), updated_at = now() "
    "WHERE group_id = :g AND id = :e"
)
_CANCEL = text(
    "UPDATE events SET status = 'cancelled', cancelled_at = now(), updated_at = now() "
    "WHERE group_id = :g AND id = :e"
)
_SNAPSHOT = text(
    "UPDATE event_attendees a SET "
    "weight_permille_snapshot = COALESCE(a.weight_override_permille, p.weight_permille), "
    "bearer_person_id_snapshot = COALESCE(a.bearer_override_person_id, p.bearer_person_id) "
    "FROM group_people p "
    "WHERE p.group_id = a.group_id AND p.id = a.person_id AND a.event_id = :e"
)
_FINALIZE = text(
    "UPDATE events SET status = 'finalized', finalized_at = now(), updated_at = now() "
    "WHERE group_id = :g AND id = :e"
)
_REOPEN = text("SELECT ledger_reopen_event(:e)")
_MARK_DUE = text("SELECT ledger_mark_guest_due(:e, :d, :received)")


def invalid_bearer(status: int = 400) -> ApiError:
    return ApiError(status, "invalid_bearer")


def invalid_sponsor(status: int = 400) -> ApiError:
    return ApiError(status, "invalid_sponsor")


def invalid_transition() -> ApiError:
    return ApiError(409, "invalid_transition")


@dataclass(frozen=True)
class OpenEvent:
    """A visible event inside an open transaction."""

    s: AsyncSession
    roster: Roster
    row: Any

    @property
    def id(self) -> uuid.UUID:
        return self.row["id"]

    @property
    def status(self) -> str:
        return self.row["status"]

    @property
    def keys(self) -> dict[str, uuid.UUID]:
        return {"g": self.roster.group_id, "e": self.id}

    @property
    def manages(self) -> bool:
        return self.roster.is_admin or self.row["organizer_person_id"] == self.roster.me.id

    async def has_expenses(self) -> bool:
        return (await self.s.execute(_HAS_EXPENSES, self.keys)).scalar_one()

    def require_manager(self) -> None:
        if not self.manages:
            raise not_admin()

    def require_editable(self) -> None:
        self.require_manager()
        if self.status not in EDITABLE:
            raise ApiError(409, "not_editable")

    def require_cover_editor(self) -> None:
        """A cover is set in every status but cancelled, also after finalize. Removing one
        needs only ``require_manager``."""
        self.require_manager()
        if self.status == "cancelled":
            raise ApiError(409, "not_editable")

    def require_status(self, *allowed: str) -> None:
        self.require_manager()
        if self.status not in allowed:
            raise invalid_transition()


def _eligible_bearer(roster: Roster, person_id: uuid.UUID) -> bool:
    """An active member who bears their own share, so there are no chains."""
    person = roster.active_member(person_id)
    return person is not None and person.bearer_person_id == person.id


def _grants_view(roster: Roster, person_id: uuid.UUID, bearer_override: uuid.UUID | None) -> bool:
    """Whether this attendance lets the caller see a published event (rules 2 and 3): it is the
    caller's own, or the caller is its effective bearer (the override, else the live value; an
    attendance that can still change has no snapshot)."""
    if person_id == roster.me.id:
        return True
    person = roster.people.get(person_id)
    return person is not None and (bearer_override or person.bearer_person_id) == roster.me.id


def _keep_access(event: OpenEvent, after: Iterable[tuple[uuid.UUID, uuid.UUID | None]]) -> None:
    """Refuse an attendance change after which the caller could no longer see the event.
    ``after`` holds (person, bearer override) of every attendance after the change."""
    if event.row["organizer_person_id"] == event.roster.me.id:
        return
    if event.status != "draft" and any(_grants_view(event.roster, p, b) for p, b in after):
        return
    raise ApiError(409, "would_lose_access")


def _check_override(
    roster: Roster, person_id: uuid.UUID, bearer: uuid.UUID | None, stored: uuid.UUID | None
) -> None:
    """A bearer override that changes names the attendee themself, their guardian, their live
    bearer or the caller (ADR-0017). One that stays as it is is not judged."""
    if bearer is None or bearer == stored:
        return
    person = roster.people.get(person_id)
    allowed = {person_id, roster.me.id}
    if person is not None:
        allowed |= {person.bearer_person_id, person.guardian_person_id}
    if bearer not in allowed:
        raise ApiError(403, "bearer_not_allowed")


def _check_attendees(
    roster: Roster,
    attendees: list[AttendeeIn],
    stored: Mapping[uuid.UUID, uuid.UUID | None],
) -> None:
    ids = [a.person_id for a in attendees]
    if len(set(ids)) != len(ids) or any(i not in roster.people for i in ids):
        raise invalid_person()
    for attendee in attendees:
        bearer = attendee.bearer_person_id
        if bearer is not None and not _eligible_bearer(roster, bearer):
            raise invalid_bearer()
    for attendee in attendees:
        previous = stored.get(attendee.person_id)
        _check_override(roster, attendee.person_id, attendee.bearer_person_id, previous)


async def _write_attendees(
    s: AsyncSession, roster: Roster, event_id: uuid.UUID, attendees: list[AttendeeIn]
) -> None:
    if not attendees:
        return
    # Rows that keep the event visible to the caller go first: the read-only trigger checks the
    # event under RLS row by row.
    ordered = sorted(
        attendees,
        key=lambda a: not _grants_view(roster, a.person_id, a.bearer_person_id),
    )
    await s.execute(
        _UPSERT_ATTENDEES,
        {
            "e": event_id,
            "g": roster.group_id,
            "people": [a.person_id for a in ordered],
            "weights": [a.weight_permille for a in ordered],
            "bearers": [a.bearer_person_id for a in ordered],
        },
    )


class EventService:
    def __init__(
        self,
        auth: AuthService,
        clock: Clock = system_clock,
        notices: PushNotices | None = None,
    ) -> None:
        self.auth = auth
        self.clock = clock
        self.notices = notices or PushNotices()

    # ------------------------------------------------------------------ helpers
    @asynccontextmanager
    async def _group(self, member: Membership, *, lock: bool = False):
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            read = locked_roster if lock else read_roster
            yield s, await read(s, member.group_id, member.user_id)

    @asynccontextmanager
    async def _event(self, member: Membership, event_id: uuid.UUID, *, write: bool = True):
        async with self._group(member, lock=write) as (s, roster):
            query = _EVENT_FOR_WRITE if write else _EVENT
            result = await s.execute(query, {"g": member.group_id, "e": event_id})
            row = result.mappings().first()
            if row is None:
                raise not_found()
            yield OpenEvent(s, roster, row)

    def visible_event(self, member: Membership, event_id: uuid.UUID, *, write: bool = True):
        """The transaction of an event the caller sees (404 otherwise), for covers.py."""
        return self._event(member, event_id, write=write)

    async def read_detail(self, event: OpenEvent) -> dict[str, Any]:
        return await self._detail(event.s, event.roster, event.id)

    async def _cards(
        self, s: AsyncSession, event_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Cover, sums, first attendees, own result and times of the newest shared files of each
        visible event: three statements for any number of events."""
        rows = (await s.execute(_CARDS, {"ids": event_ids})).mappings().all()
        profiles = {row.person_id: row for row in (await s.execute(_PROFILES)).all()}
        result = await s.execute(_RECENT_FILES, {"ids": event_ids, "n": RECENT_FILES})
        recent = {row.event_id: row.times for row in result.all()}
        store = self.auth.store

        def person(entry: dict[str, Any]) -> dict[str, Any]:
            person_id = uuid.UUID(entry["person_id"])
            name, url = entry["display_name"], None
            if entry["kind"] == "member":
                # As in _attendees: a member's name and photo live on the account.
                profile = profiles.get(person_id)
                name = None if profile is None else profile.display_name
                if profile is not None and profile.avatar_key:
                    url = store.presigned_get_url(profile.avatar_key, AVATAR_URL_TTL_SECONDS)
            return {"person_id": person_id, "display_name": name, "avatar_url": url}

        return {
            row["event_id"]: {
                "cover_url": None
                if row["cover_object_key"] is None
                else store.presigned_get_url(row["cover_object_key"], RECEIPT_URL_TTL_SECONDS),
                "expense_total": row["expense_total"],
                "weight_total_permille": row["weight_total_permille"],
                "attendee_preview": [person(entry) for entry in row["attendee_preview"]],
                "my_net": row["my_net"],
                "recent_file_times": recent.get(row["event_id"], []),
            }
            for row in rows
        }

    async def _names(self, s: AsyncSession) -> dict[uuid.UUID, str | None]:
        """Names of the active members; ``None`` for a deleted account."""
        rows = await s.execute(text("SELECT person_id, display_name FROM group_member_profiles()"))
        return {row.person_id: row.display_name for row in rows.all()}

    async def _attendees(
        self, s: AsyncSession, event_id: uuid.UUID, person_id: uuid.UUID | None = None
    ) -> list[dict[str, Any]]:
        names = await self._names(s)
        rows = (await s.execute(_ATTENDEES, {"e": event_id})).mappings().all()
        return [
            {
                **row,
                # A member's name lives on the account; a member who left shows none.
                "display_name": names.get(row["person_id"])
                if row["kind"] == "member"
                else row["display_name"],
            }
            for row in rows
            if person_id is None or row["person_id"] == person_id
        ]

    async def _guests(self, s: AsyncSession, event_id: uuid.UUID) -> list[dict[str, Any]]:
        return [dict(r) for r in (await s.execute(_GUESTS, {"e": event_id})).mappings().all()]

    async def _detail(self, s: AsyncSession, roster: Roster, event_id: uuid.UUID) -> dict[str, Any]:
        """The event as it is now in this transaction."""
        keys = {"g": roster.group_id, "e": event_id}
        await s.execute(_SHARE_EVENT, keys)
        # A new statement: visibility is judged again after any write the lock waited for.
        row = (await s.execute(_EVENT, keys)).mappings().first()
        if row is None:
            raise not_found()
        event = OpenEvent(s, roster, row)
        attendees = await self._attendees(s, event_id)
        guests = await self._guests(s, event_id)
        on = today(self.clock)
        cards = await self._cards(s, [event_id])
        return {
            **row,
            **cards.get(event_id, _NO_CARD),
            "phase": phase_of(row["status"], row["start_date"], row["end_date"], on),
            "attendee_count": len(attendees),
            "guest_count": len(guests),
            "i_am_attending": any(a["person_id"] == roster.me.id for a in attendees),
            "attendees": attendees,
            "guests": guests,
            "capabilities": capabilities(
                event.manages,
                row["status"],
                row["start_date"],
                on,
                # Only can_cancel needs it.
                has_expenses=event.manages
                and row["status"] in EDITABLE
                and await event.has_expenses(),
            ),
        }

    # ------------------------------------------------------------------ events
    async def list_events(
        self, member: Membership, phases: list[str] | None, limit: int, cursor: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        async with self._group(member) as (s, _):
            after_date, after_id = (None, None) if cursor is None else decode_cursor(cursor)
            on = today(self.clock)
            rows = (
                (
                    await s.execute(
                        _LIST,
                        {
                            "g": member.group_id,
                            "after_date": after_date,
                            "after_id": after_id,
                            "phases": phases or None,
                            "today": on,
                            "n": limit + 1,
                            "size": limit,
                        },
                    )
                )
                .mappings()
                .all()
            )
            cards = await self._cards(s, [r["id"] for r in rows[:limit]])
        page = [
            {
                **r,
                # No card: the event went out of sight between the two statements.
                **cards.get(r["id"], _NO_CARD),
                "phase": phase_of(r["status"], r["start_date"], r["end_date"], on),
            }
            for r in rows[:limit]
        ]
        more = len(rows) > limit
        next_cursor = encode_cursor(page[-1]["start_date"], page[-1]["id"]) if more else None
        return page, next_cursor

    async def create_event(self, member: Membership, body: EventCreateIn) -> dict[str, Any]:
        name = clean_event_name(body.name)
        check_dates(body.start_date, body.end_date)
        label = clean_location_label(body.location_label)
        latitude, longitude = coordinates(body.latitude, body.longitude)
        await self.auth.limiter.hit("event-create:usr", str(member.user_id), *EVENT_CREATE_PER_USER)
        async with self._group(member, lock=True) as (s, roster):
            attendees = body.attendees
            if attendees is None:
                attendees = [AttendeeIn(person_id=p) for p in roster.people]
            else:
                _check_attendees(roster, attendees, {})
            open_events = await s.execute(
                text("SELECT open_events FROM groups WHERE id = :g"), {"g": member.group_id}
            )
            if open_events.scalar_one() >= MAX_OPEN_EVENTS_PER_GROUP:
                raise limit_reached()
            event_id = uuid.uuid4()
            # No RETURNING: the visibility policy cannot see a row of its own statement.
            await s.execute(
                text(
                    "INSERT INTO events (id, group_id, name, start_date, end_date, start_time, "
                    "location_label, latitude, longitude, organizer_person_id) "
                    "VALUES (:e, :g, :name, :start, :end, CAST(CAST(:time AS text) AS time), "
                    ":label, :lat, :lon, :me)"
                ),
                {
                    "e": event_id,
                    "g": member.group_id,
                    "name": name,
                    "start": body.start_date,
                    "end": body.end_date,
                    "time": body.start_time,
                    "label": label,
                    "lat": latitude,
                    "lon": longitude,
                    "me": roster.me.id,
                },
            )
            await _write_attendees(s, roster, event_id, attendees)
            created = await self._detail(s, roster, event_id)
        logger.info("event created")
        return created

    async def get_event(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any]:
        async with self._event(member, event_id, write=False) as event:
            return await self._detail(event.s, event.roster, event.id)

    async def update_event(
        self, member: Membership, event_id: uuid.UUID, body: EventUpdateIn
    ) -> dict[str, Any]:
        sent = body.model_fields_set
        async with self._event(member, event_id) as event:
            event.require_editable()
            row = event.row

            def merged(field: str) -> Any:
                return getattr(body, field) if field in sent else row[field]

            name = clean_event_name(body.name) if body.name is not None else row["name"]
            start, end = merged("start_date"), merged("end_date")
            check_dates(start, end)
            label = (
                clean_location_label(body.location_label)
                if "location_label" in sent
                else row["location_label"]
            )
            place = (merged("latitude"), merged("longitude"))  # stored values are Decimal
            latitude, longitude = coordinates(*(None if v is None else float(v) for v in place))
            start_time = row["start_time"]
            if "start_time" in sent:
                start_time = body.start_time
            elif start_time is not None:
                start_time = start_time.strftime("%H:%M:%S")
            await event.s.execute(
                text(
                    "UPDATE events SET name = :name, start_date = :start, end_date = :end, "
                    "start_time = CAST(CAST(:time AS text) AS time), location_label = :label, "
                    "latitude = :lat, longitude = :lon, updated_at = now() "
                    "WHERE group_id = :g AND id = :e"
                ),
                {
                    **event.keys,
                    "name": name,
                    "start": start,
                    "end": end,
                    "time": start_time,
                    "label": label,
                    "lat": latitude,
                    "lon": longitude,
                },
            )
            updated = await self._detail(event.s, event.roster, event.id)
        logger.info("event updated")
        return updated

    async def delete_event(self, member: Membership, event_id: uuid.UUID) -> None:
        async with self._event(member, event_id) as event:
            event.require_status("draft")
            for statement in (
                "DELETE FROM event_guests WHERE group_id = :g AND event_id = :e",
                "DELETE FROM event_attendees WHERE group_id = :g AND event_id = :e",
                "DELETE FROM events WHERE group_id = :g AND id = :e",
            ):
                await event.s.execute(text(statement), event.keys)
        logger.info("event draft deleted")

    # ------------------------------------------------------------------ lifecycle
    async def publish(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any]:
        async with self._event(member, event_id) as event:
            event.require_status("draft")
            await event.s.execute(_PUBLISH, event.keys)
            return await self._detail(event.s, event.roster, event.id)

    async def cancel(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any]:
        async with self._event(member, event_id) as event:
            event.require_status(*EDITABLE)
            if await event.has_expenses():
                raise ApiError(409, "event_has_expenses")
            await event.s.execute(_CANCEL, event.keys)
            return await self._detail(event.s, event.roster, event.id)

    async def finalize(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any]:
        """Checks, snapshot and status change in one transaction, the event row locked."""
        async with self._event(member, event_id) as event:
            event.require_status("scheduled")
            if event.row["start_date"] > today(self.clock):
                raise ApiError(409, "event_not_started")
            attendees = await self._attendees(event.s, event.id)
            if not attendees:
                raise ApiError(409, "no_attendees")
            if not all(_eligible_bearer(event.roster, a["bearer_person_id"]) for a in attendees):
                raise invalid_bearer(409)
            attending = {a["person_id"] for a in attendees}
            for guest in await self._guests(event.s, event.id):
                sponsor = guest["sponsor_person_id"]
                if guest["mode"] == "sponsor" and not (
                    sponsor in attending and _eligible_bearer(event.roster, sponsor)
                ):
                    raise invalid_sponsor(409)
            await event.s.execute(_SNAPSHOT, {"e": event.id})
            await event.s.execute(_FINALIZE, event.keys)
            # The ledger posting, from the snapshot, in the same transaction (ADR-0007).
            await dong.post_event(
                event.s,
                event.keys,
                await self._attendees(event.s, event.id),
                await self._guests(event.s, event.id),
            )
            await self.notices.event_finalized(event.s, event.id)
            return await self._detail(event.s, event.roster, event.id)

    async def reopen(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any] | None:
        """Back to ``scheduled``. The database function does it all and is the check of every
        refusal: it sees the rows that this caller may not see."""
        async with self._event(member, event_id) as event:
            event.require_manager()
            if event.status != "finalized":
                raise ApiError(409, "not_finalized")
            await event.s.execute(_REOPEN, {"e": event.id})
            try:
                reopened = await self._detail(event.s, event.roster, event.id)
            except ApiError:
                # Without the snapshot the live bearers count again, so an admin who saw the
                # event as a former bearer may not see it now. The reopen stands.
                reopened = None
        logger.info("event reopened")
        return reopened

    # ------------------------------------------------------------------ dong
    async def dong(self, member: Membership, event_id: uuid.UUID) -> dict[str, Any]:
        async with self._event(member, event_id, write=False) as visible:
            s, keys = visible.s, visible.keys
            await s.execute(_SHARE_EVENT, keys)
            # A new statement, after any reopen or finalize that the lock waited for.
            row = (await s.execute(_EVENT, keys)).mappings().first()
            if row is None:
                raise not_found()
            if row["status"] not in ("scheduled", "finalized"):
                raise invalid_transition()
            attendees = await self._attendees(s, event_id)
            guests = await self._guests(s, event_id)
            if row["status"] == "finalized":
                return await dong.posted(s, keys, attendees, guests, visible.roster.me.id)
            if not attendees:
                raise ApiError(409, "no_attendees")
            return await dong.preview(s, keys, attendees, guests)

    async def mark_guest_due(
        self, member: Membership, event_id: uuid.UUID, due_id: uuid.UUID, *, received: bool
    ) -> dict[str, Any]:
        """Only the creditor; the database function checks that, and that the due exists."""
        async with self._event(member, event_id) as event:
            await event.s.execute(_MARK_DUE, {"e": event.id, "d": due_id, "received": received})
            due = await dong.one_due(event.s, event.keys, due_id, event.roster.me.id)
            if due is None:
                raise not_found()
            return due

    async def transfer_organizer(
        self, member: Membership, event_id: uuid.UUID, person_id: uuid.UUID
    ) -> None:
        async with self._event(member, event_id) as event:
            event.require_editable()
            if person_id == event.row["organizer_person_id"]:
                return
            attending = {a["person_id"] for a in await self._attendees(event.s, event.id)}
            if event.roster.active_member(person_id) is None or person_id not in attending:
                raise ApiError(400, "invalid_organizer")
            # Last statement: the caller may not see the event after it.
            await event.s.execute(
                text(
                    "UPDATE events SET organizer_person_id = :p, updated_at = now() "
                    "WHERE group_id = :g AND id = :e"
                ),
                {**event.keys, "p": person_id},
            )

    # ------------------------------------------------------------------ attendees
    async def replace_attendees(
        self, member: Membership, event_id: uuid.UUID, attendees: list[AttendeeIn]
    ) -> dict[str, Any]:
        async with self._event(member, event_id) as event:
            event.require_editable()
            stored = {
                a["person_id"]: a["bearer_override_person_id"]
                for a in await self._attendees(event.s, event.id)
            }
            _check_attendees(event.roster, attendees, stored)
            keep = {a.person_id for a in attendees}
            if any(
                g["sponsor_person_id"] is not None and g["sponsor_person_id"] not in keep
                for g in await self._guests(event.s, event.id)
            ):
                raise invalid_sponsor(409)
            dropped = await event.s.execute(_DROPS_PAYER, {**event.keys, "keep": list(keep)})
            if dropped.scalar_one():
                raise ApiError(409, "attendee_is_payer")
            _keep_access(event, ((a.person_id, a.bearer_person_id) for a in attendees))
            await _write_attendees(event.s, event.roster, event.id, attendees)
            await event.s.execute(
                text(
                    "DELETE FROM event_attendees WHERE group_id = :g AND event_id = :e "
                    "AND person_id <> ALL(CAST(:keep AS uuid[]))"
                ),
                {**event.keys, "keep": list(keep)},
            )
            await event.s.execute(_TOUCH, event.keys)
            return await self._detail(event.s, event.roster, event.id)

    async def update_attendee(
        self,
        member: Membership,
        event_id: uuid.UUID,
        person_id: uuid.UUID,
        body: AttendeeUpdateIn,
    ) -> dict[str, Any]:
        sent = body.model_fields_set
        async with self._event(member, event_id) as event:
            event.require_editable()
            current = {a["person_id"]: a for a in await self._attendees(event.s, event.id)}
            if person_id not in current:
                raise not_found()
            old = current[person_id]
            weight = old["weight_override_permille"]
            if "weight_permille" in sent:
                weight = body.weight_permille
            bearer = old["bearer_override_person_id"]
            if "bearer_person_id" in sent:
                bearer = body.bearer_person_id
                if bearer is not None and not _eligible_bearer(event.roster, bearer):
                    raise invalid_bearer()
                _check_override(event.roster, person_id, bearer, old["bearer_override_person_id"])
            current[person_id] = {**old, "bearer_override_person_id": bearer}
            _keep_access(
                event,
                ((p, a["bearer_override_person_id"]) for p, a in current.items()),
            )
            await event.s.execute(
                text(
                    "UPDATE event_attendees SET weight_override_permille = :weight, "
                    "bearer_override_person_id = :bearer "
                    "WHERE group_id = :g AND event_id = :e AND person_id = :p"
                ),
                {**event.keys, "p": person_id, "weight": weight, "bearer": bearer},
            )
            await event.s.execute(_TOUCH, event.keys)
            return (await self._attendees(event.s, event.id, person_id))[0]

    # ------------------------------------------------------------------ guests
    async def _check_sponsor(self, event: OpenEvent, sponsor: uuid.UUID | None) -> None:
        if sponsor is None or not _eligible_bearer(event.roster, sponsor):
            raise invalid_sponsor()
        if sponsor not in {a["person_id"] for a in await self._attendees(event.s, event.id)}:
            raise invalid_sponsor()

    async def create_guest(
        self, member: Membership, event_id: uuid.UUID, body: GuestCreateIn
    ) -> dict[str, Any]:
        async with self._event(member, event_id) as event:
            event.require_editable()
            name = clean_display_name(body.display_name)
            if body.mode == "sponsor":
                await self._check_sponsor(event, body.sponsor_person_id)
            elif body.sponsor_person_id is not None:
                raise invalid_sponsor()
            if len(await self._guests(event.s, event.id)) >= MAX_GUESTS_PER_EVENT:
                raise limit_reached()
            guest = {
                "id": uuid.uuid4(),
                "display_name": name,
                "weight_permille": body.weight_permille,
                "mode": body.mode,
                "sponsor_person_id": body.sponsor_person_id,
            }
            await event.s.execute(
                text(
                    "INSERT INTO event_guests (id, event_id, group_id, display_name, "
                    "weight_permille, mode, sponsor_person_id) VALUES (:id, :e, :g, "
                    ":display_name, :weight_permille, :mode, :sponsor_person_id)"
                ),
                {**event.keys, **guest},
            )
            await event.s.execute(_TOUCH, event.keys)
        logger.info("event guest added")
        return guest

    async def _guest(self, event: OpenEvent, guest_id: uuid.UUID) -> dict[str, Any]:
        for guest in await self._guests(event.s, event.id):
            if guest["id"] == guest_id:
                return guest
        raise not_found()

    async def update_guest(
        self, member: Membership, event_id: uuid.UUID, guest_id: uuid.UUID, body: GuestUpdateIn
    ) -> dict[str, Any]:
        sent = body.model_fields_set
        async with self._event(member, event_id) as event:
            event.require_editable()
            old = await self._guest(event, guest_id)
            guest = dict(old)
            if body.display_name is not None:
                guest["display_name"] = clean_display_name(body.display_name)
            if body.weight_permille is not None:
                guest["weight_permille"] = body.weight_permille
            guest["mode"] = body.mode or old["mode"]
            if guest["mode"] == "sponsor":
                if "sponsor_person_id" in sent:
                    guest["sponsor_person_id"] = body.sponsor_person_id
                await self._check_sponsor(event, guest["sponsor_person_id"])
            else:
                if body.sponsor_person_id is not None:
                    raise invalid_sponsor()
                guest["sponsor_person_id"] = None
            await event.s.execute(
                text(
                    "UPDATE event_guests SET display_name = :display_name, "
                    "weight_permille = :weight_permille, mode = :mode, "
                    "sponsor_person_id = :sponsor_person_id "
                    "WHERE group_id = :g AND event_id = :e AND id = :id"
                ),
                {**event.keys, **guest},
            )
            await event.s.execute(_TOUCH, event.keys)
        return guest

    async def delete_guest(
        self, member: Membership, event_id: uuid.UUID, guest_id: uuid.UUID
    ) -> None:
        async with self._event(member, event_id) as event:
            event.require_editable()
            await self._guest(event, guest_id)
            await event.s.execute(
                text("DELETE FROM event_guests WHERE group_id = :g AND event_id = :e AND id = :i"),
                {**event.keys, "i": guest_id},
            )
            await event.s.execute(_TOUCH, event.keys)
