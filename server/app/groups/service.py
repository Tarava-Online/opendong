"""Group use cases (ADR-0004). All SQL is constant text with bound parameters.

Inside a group everything runs in ``tenant_session(user_id, group_id)``, opened only for a
membership that ``my_group_memberships()`` confirmed; RLS checks it again. Steps before the
caller is a member go through the SECURITY DEFINER functions of migration 0004. Nothing here
logs names, phone numbers or invite codes.
"""

import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.phone import normalise_phone
from app.auth.service import (
    AVATAR_URL_TTL_SECONDS,
    AuthContext,
    AuthService,
    clean_display_name,
)
from app.db import bind_group, tenant_session
from app.errors import ApiError, unauthenticated
from app.groups.codes import InviteCodes, format_code, normalise_code
from app.groups.membership import (
    MY_MEMBERSHIPS,
    Person,
    Roster,
    locked_roster,
    not_found,
    read_roster,
    release_events,
    remove_member,
    revoke_invites_of,
)
from app.groups.schemas import (
    DependentCreateIn,
    GroupCreateIn,
    GroupUpdateIn,
    PersonUpdateIn,
)
from app.groups.validation import clean_group_name
from app.push.notices import PushNotices

logger = logging.getLogger("opendong.groups")

# Rate limits: (limit, window in seconds). The invite-failure limits count failures only.
GROUP_CREATE_PER_USER = (10, 3600)
INVITE_CREATE_PER_GROUP = (20, 3600)
PHONE_INVITE_PER_GROUP = (20, 86400)
INVITE_FAILURES_PER_USER = (10, 3600)
INVITE_FAILURES_PER_IP = (30, 3600)
BEARER_REQUESTS_PER_USER = (10, 86400)
# Size limits. Groups per user (30) and the join functions live in migration 0004.
MAX_PEOPLE_PER_GROUP = 100
# Active invite codes per group. Phone invites are not counted (the 202 of a phone invite must
# not depend on the group's other invites); PHONE_INVITE_PER_GROUP bounds them.
MAX_ACTIVE_INVITES = 20
CODE_INVITE_DAYS = 7
PHONE_INVITE_DAYS = 30

_SELECT_GROUP = text(
    "SELECT id, name, currency, custodian_person_id, created_at FROM groups WHERE id = :g"
)
# Row-level security shows the caller only the requests they made or are asked (ADR-0017).
_PENDING_REQUESTS = text(
    "SELECT id, kind, person_id, to_person_id, requested_by_person_id, created_at, expires_at "
    "FROM bearer_consents WHERE group_id = :g AND status = 'pending' AND expires_at > now() "
    "ORDER BY created_at, id"
)
_SAME_REQUEST = text(
    "SELECT EXISTS (SELECT 1 FROM bearer_consents WHERE kind = :k AND person_id = :p "
    "AND to_person_id = :t AND requested_by_person_id = app_current_person_id() "
    "AND status = 'pending' AND expires_at > now())"
)
_REQUEST = text("SELECT outcome, request_id FROM bearer_request_create(:k, :p, :t)")
_WITHDRAW = text("SELECT bearer_withdraw(:p)")
_ANSWERED = text("SELECT kind, person_id FROM bearer_consents WHERE id = :i")
_ANSWERS = {
    "accept": text("SELECT bearer_request_accept(:i)"),
    "decline": text("SELECT bearer_request_decline(:i)"),
    "cancel": text("SELECT bearer_request_cancel(:i)"),
}
_COUNT_ACTIVE_INVITES = text(
    "SELECT count(*) FROM group_invites WHERE group_id = :g AND kind = 'code' "
    "AND revoked_at IS NULL AND expires_at > now() AND uses < max_uses"
)


@dataclass(frozen=True)
class Membership:
    """A confirmed active membership: the only thing that opens a group session."""

    user_id: uuid.UUID
    group_id: uuid.UUID


def not_admin() -> ApiError:
    return ApiError(403, "not_admin")


def invalid_invite() -> ApiError:
    return ApiError(404, "invalid_invite")


def limit_reached() -> ApiError:
    return ApiError(409, "limit_reached")


def invalid_person() -> ApiError:
    return ApiError(400, "invalid_person")


def bearer_not_allowed() -> ApiError:
    return ApiError(403, "bearer_not_allowed")


def guardian_not_allowed() -> ApiError:
    return ApiError(403, "guardian_not_allowed")


def _request_error(outcome: str) -> ApiError:
    """The API error of an outcome of the request functions of migration 0027."""
    match outcome:
        case "not_found":
            return not_found()
        case "invalid":
            return invalid_person()
        case "not_admin":
            return not_admin()
        case "bearer_not_allowed" | "not_allowed":
            return bearer_not_allowed()
        case "guardian_not_allowed":
            return guardian_not_allowed()
        case "chain":
            return ApiError(409, "bearer_chain")
        case "declined":
            return ApiError(409, "request_declined")
        case "closed":
            return ApiError(409, "request_closed")
    raise RuntimeError(f"unknown outcome {outcome!r}")


def _require_admin(roster: Roster) -> None:
    if not roster.is_admin:
        raise not_admin()


def _new_bearer(roster: Roster, target: Person, body: PersonUpdateIn) -> uuid.UUID | None:
    """The bearer an allowed update asks for, ``None`` to keep it. A bearer sees the events of
    the people they pay for, so nobody names themself (ADR-0004, amended 2026-11-26): only a
    member asks someone else to pay their share, and a dependent is paid by the guardian or by
    whoever pays the guardian. Another member as bearer, and a new guardian, take effect only
    when that member accepts (ADR-0017)."""
    bearer_id = body.bearer_person_id
    if target.is_member:
        if bearer_id == target.bearer_person_id:
            return None  # no change, so anyone allowed to update the person may repeat it
        if bearer_id not in (None, target.id) and target.id != roster.me.id:
            raise bearer_not_allowed()
        return bearer_id
    guardian_id = body.guardian_person_id or target.guardian_person_id
    guardian = roster.active_member(guardian_id)
    if bearer_id is None:
        if guardian is None or guardian_id == target.guardian_person_id:
            return None
        return guardian.bearer_person_id  # the default under a new guardian: never a chain
    if guardian is None or bearer_id not in (guardian.id, guardian.bearer_person_id):
        raise bearer_not_allowed()
    return bearer_id


def _household_moves(roster: Roster, target: Person, bearer_id: uuid.UUID | None) -> set[uuid.UUID]:
    """The dependents that follow a member whose bearer changes to ``bearer_id`` (by the member,
    or by an admin's reset): those the member guards who are paid by the member or by the
    member's previous bearer (ADR-0004, amended 2026-11-26)."""
    if bearer_id is None or not target.is_member:
        return set()
    return {
        p.id
        for p in roster.people.values()
        if p.guardian_person_id == target.id
        and p.bearer_person_id != bearer_id
        and p.bearer_person_id in (target.id, target.bearer_person_id)
    }


def _comes_along(roster: Roster, request: Any) -> list[uuid.UUID]:
    """The dependents that move with an accept of ``request``."""
    if request["kind"] == "guardian":
        return [request["person_id"]]
    asker = roster.active_member(request["person_id"])
    if asker is None:
        return []
    payers = (asker.id, asker.bearer_person_id)
    return [
        p.id
        for p in roster.people.values()
        if p.guardian_person_id == asker.id and p.bearer_person_id in payers
    ]


class GroupService:
    def __init__(
        self, auth: AuthService, codes: InviteCodes, notices: PushNotices | None = None
    ) -> None:
        self.auth = auth
        self.codes = codes
        self.notices = notices or PushNotices()

    # ------------------------------------------------------------------ helpers
    async def membership(self, ctx: AuthContext, group_id: uuid.UUID) -> Membership:
        async with self.auth._user(ctx.user_id) as s:
            rows = (await s.execute(MY_MEMBERSHIPS)).all()
        if not any(row.group_id == group_id for row in rows):
            raise not_found()
        return Membership(ctx.user_id, group_id)

    @asynccontextmanager
    async def _group(self, member: Membership, *, lock: bool = False):
        """A transaction in the group, with the roster; ``lock`` for anything that writes."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            read = locked_roster if lock else read_roster
            yield s, await read(s, member.group_id, member.user_id)

    async def _group_payload(self, s: AsyncSession, roster: Roster) -> dict[str, Any]:
        row = (await s.execute(_SELECT_GROUP, {"g": roster.group_id})).mappings().first()
        if row is None:
            raise not_found()
        return {
            **row,
            "my_person_id": roster.me.id,
            "my_role": roster.me.role,
            "member_count": len(roster.members()),
            "people_count": len(roster.people),
        }

    async def _profiles(self, s: AsyncSession) -> dict[uuid.UUID, Any]:
        rows = await s.execute(
            text("SELECT person_id, display_name, avatar_key, deleted FROM group_member_profiles()")
        )
        return {row.person_id: row for row in rows.all()}

    async def _asked(self, s: AsyncSession, roster: Roster) -> dict[uuid.UUID, Any]:
        """The caller's own pending requests, by the person they are about."""
        rows = (await s.execute(_PENDING_REQUESTS, {"g": roster.group_id})).mappings().all()
        return {
            row["person_id"]: {k: row[k] for k in ("id", "kind", "to_person_id", "expires_at")}
            for row in rows
            if row["requested_by_person_id"] == roster.me.id
        }

    def _person_payload(
        self,
        person: Person,
        roster: Roster,
        profiles: dict[uuid.UUID, Any],
        asked: dict[uuid.UUID, Any],
    ) -> dict[str, Any]:
        name, url = person.display_name, None
        if person.is_member:
            profile = profiles.get(person.id)
            if profile is not None and not profile.deleted:
                name = profile.display_name
                if profile.avatar_key:
                    url = self.auth.store.presigned_get_url(
                        profile.avatar_key, AVATAR_URL_TTL_SECONDS
                    )
        return {
            "id": person.id,
            "kind": person.kind,
            "display_name": name,
            "avatar_url": url,
            "role": person.role,
            "weight_permille": person.weight_permille,
            "bearer_person_id": person.bearer_person_id,
            "guardian_person_id": person.guardian_person_id,
            "is_me": person.id == roster.me.id,
            "joined_at": person.joined_at,
            "bearer_request": asked.get(person.id),
        }

    async def _one_person(
        self, s: AsyncSession, member: Membership, person_id: uuid.UUID
    ) -> dict[str, Any]:
        roster = await read_roster(s, member.group_id, member.user_id)
        return self._person_payload(
            roster.people[person_id],
            roster,
            await self._profiles(s),
            await self._asked(s, roster),
        )

    # ------------------------------------------------------------------ groups
    async def list_groups(self, ctx: AuthContext) -> list[dict[str, Any]]:
        groups = []
        async with self.auth._user(ctx.user_id) as s:
            for row in (await s.execute(MY_MEMBERSHIPS)).all():
                await bind_group(s, row.group_id)
                try:
                    roster = await read_roster(s, row.group_id, ctx.user_id)
                    groups.append(await self._group_payload(s, roster))
                except ApiError:
                    continue  # left or removed since the list was read
        return groups

    async def create_group(self, ctx: AuthContext, body: GroupCreateIn) -> dict[str, Any]:
        name = clean_group_name(body.name)
        await self.auth.limiter.hit("group-create:usr", str(ctx.user_id), *GROUP_CREATE_PER_USER)
        async with self.auth._user(ctx.user_id) as s:
            row = (
                await s.execute(
                    text("SELECT outcome, new_group_id FROM group_create(:n, :w)"),
                    {"n": name, "w": body.my_weight_permille},
                )
            ).one()
        if row.outcome == "limit":
            raise limit_reached()
        if row.outcome != "created":
            raise unauthenticated()  # the account was deleted after authentication
        return await self.get_group(Membership(ctx.user_id, row.new_group_id))

    async def get_group(self, member: Membership) -> dict[str, Any]:
        async with self._group(member) as (s, roster):
            return await self._group_payload(s, roster)

    async def update_group(self, member: Membership, body: GroupUpdateIn) -> dict[str, Any]:
        sent = body.model_fields_set
        async with self._group(member, lock=True) as (s, roster):
            _require_admin(roster)
            name = clean_group_name(body.name) if body.name is not None else None
            custodian = body.custodian_person_id
            if custodian is not None and roster.active_member(custodian) is None:
                raise invalid_person()
            await s.execute(
                text(
                    "UPDATE groups SET name = COALESCE(CAST(:name AS text), name), "
                    "custodian_person_id = CASE WHEN CAST(:set_custodian AS boolean) "
                    "THEN CAST(:custodian AS uuid) ELSE custodian_person_id END "
                    "WHERE id = :g"
                ),
                {
                    "g": member.group_id,
                    "name": name,
                    "set_custodian": "custodian_person_id" in sent,
                    "custodian": custodian,
                },
            )
            return await self._group_payload(s, roster)

    async def leave(self, member: Membership) -> None:
        async with self._group(member, lock=True) as (s, roster):
            await self._leave(s, roster)

    async def _leave(self, s: AsyncSession, roster: Roster) -> None:
        if roster.is_last_admin(roster.me) and len(roster.members()) > 1:
            raise ApiError(409, "last_admin")
        await remove_member(s, roster, roster.me, self.notices)

    # ------------------------------------------------------------------ people
    async def list_people(self, member: Membership) -> list[dict[str, Any]]:
        async with self._group(member) as (s, roster):
            profiles, asked = await self._profiles(s), await self._asked(s, roster)
            return [
                self._person_payload(p, roster, profiles, asked) for p in roster.people.values()
            ]

    async def create_dependent(self, member: Membership, body: DependentCreateIn) -> dict[str, Any]:
        async with self._group(member, lock=True) as (s, roster):
            guardian_id = body.guardian_person_id or roster.me.id
            if guardian_id != roster.me.id:
                _require_admin(roster)
            name = clean_display_name(body.display_name)
            guardian = roster.active_member(guardian_id)
            if guardian is None:
                raise invalid_person()
            # A bearer sees the dependent's events, so an admin creating for another guardian
            # does not become the payer (ADR-0004, R9).
            if guardian.id != roster.me.id and guardian.bearer_person_id == roster.me.id:
                raise guardian_not_allowed()
            if len(roster.people) >= MAX_PEOPLE_PER_GROUP:
                raise limit_reached()
            person_id = uuid.uuid4()
            # A dependent for another member waits under the admin until that member accepts.
            owner = guardian if guardian.id == roster.me.id else roster.me
            await s.execute(
                text(
                    "INSERT INTO group_people (id, group_id, kind, display_name, "
                    "weight_permille, bearer_person_id, guardian_person_id) "
                    "VALUES (:id, :g, 'dependent', :n, :w, :b, :guardian)"
                ),
                {
                    "id": person_id,
                    "g": member.group_id,
                    "n": name,
                    "w": body.weight_permille,
                    # The guardian, or whoever pays for the guardian: never a chain.
                    "b": owner.bearer_person_id,
                    "guardian": owner.id,
                },
            )
            if owner.id != guardian.id:
                await self._ask(s, member, "guardian", person_id, guardian.id)
            # Also while it waits under the admin: whoever pays for the admin pays for it now.
            await self.notices.bearer_added(s, person_id)
            return await self._one_person(s, member, person_id)

    async def _ask(
        self,
        s: AsyncSession,
        member: Membership,
        kind: str,
        person_id: uuid.UUID,
        to_person_id: uuid.UUID,
    ) -> None:
        """Ask ``to_person_id`` for their consent, in the open transaction. Nothing new is
        asked when the same request is pending or when what it asks for already holds."""
        params = {"k": kind, "p": person_id, "t": to_person_id}
        if not (await s.execute(_SAME_REQUEST, params)).scalar_one():
            await self.auth.limiter.hit(
                "bearer-request:usr", str(member.user_id), *BEARER_REQUESTS_PER_USER
            )
        row = (await s.execute(_REQUEST, params)).one()
        if row.outcome == "created":
            await self.notices.bearer_request(s, row.request_id)
        elif row.outcome not in ("exists", "holds"):
            raise _request_error(row.outcome)

    async def update_person(
        self, member: Membership, person_id: uuid.UUID, body: PersonUpdateIn
    ) -> dict[str, Any]:
        sent = body.model_fields_set
        async with self._group(member, lock=True) as (s, roster):
            target = roster.people.get(person_id)
            if target is None:
                raise not_found()
            # The permission table of groupPersonUpdate. Everything is checked before any write.
            if target.is_member:
                if sent & {"display_name", "guardian_person_id"}:
                    raise ApiError(400, "invalid_field")
                # What a member who is not an admin changes: the own bearer, and the bearer of
                # someone they pay for, back to that member (they stop paying).
                stops_paying = (
                    target.bearer_person_id == roster.me.id and body.bearer_person_id == target.id
                )
                allowed = target.id == roster.me.id or stops_paying
                if not (allowed and sent == {"bearer_person_id"}):
                    _require_admin(roster)
            else:
                if "role" in sent:
                    raise ApiError(400, "invalid_field")
                if not roster.is_admin and target.guardian_person_id != roster.me.id:
                    raise not_admin()
            name = clean_display_name(body.display_name) if body.display_name is not None else None
            guardian_id = body.guardian_person_id
            if guardian_id is not None and roster.active_member(guardian_id) is None:
                raise invalid_person()
            # Only an admin who is not the guardian gets here as someone else: the guardian
            # decides the bearer, so nobody takes that role for themself.
            if guardian_id == roster.me.id and target.guardian_person_id != roster.me.id:
                raise guardian_not_allowed()
            bearer_id = _new_bearer(roster, target, body)
            # Nor through a hand-over to a member who has the admin as payer.
            if (
                guardian_id not in (None, target.guardian_person_id)
                and target.guardian_person_id != roster.me.id
                and bearer_id == roster.me.id
            ):
                raise guardian_not_allowed()
            moved = _household_moves(roster, target, bearer_id)
            if bearer_id is not None:
                self._check_bearer(roster, target, bearer_id, moved)
            if body.role == "member" and roster.is_last_admin(target):
                raise ApiError(409, "last_admin")
            # What needs consent is asked for and not written; the other fields apply at once.
            ask: tuple[str, uuid.UUID] | None = None
            withdraw, written = False, None
            if target.is_member:
                if bearer_id == target.id:
                    withdraw = True
                elif bearer_id is not None:
                    ask = ("bearer", bearer_id)
            elif guardian_id is not None and guardian_id != target.guardian_person_id:
                ask = ("guardian", guardian_id)
            else:
                written = bearer_id
            await s.execute(
                text(
                    "UPDATE group_people SET "
                    "display_name = COALESCE(CAST(:name AS text), display_name), "
                    "weight_permille = COALESCE(CAST(:weight AS integer), weight_permille), "
                    "bearer_person_id = COALESCE(CAST(:bearer AS uuid), bearer_person_id), "
                    "role = COALESCE(CAST(:role AS text), role) "
                    "WHERE group_id = :g AND id = :p AND left_at IS NULL"
                ),
                {
                    "g": member.group_id,
                    "p": target.id,
                    "name": name,
                    "weight": body.weight_permille,
                    "bearer": written,
                    "role": body.role,
                },
            )
            if withdraw:
                outcome = (await s.execute(_WITHDRAW, {"p": target.id})).scalar_one()
                if outcome not in ("withdrawn", "unchanged"):
                    raise _request_error(outcome)
                await self.notices.bearer_ended(s, target.id)
            if ask is not None:
                await self._ask(s, member, ask[0], target.id, ask[1])
            if body.role == "member" and target.role == "admin":
                await revoke_invites_of(s, roster.group_id, target.id)  # only admins invite
            return await self._one_person(s, member, target.id)

    @staticmethod
    def _check_bearer(
        roster: Roster, target: Person, bearer_id: uuid.UUID, moved: set[uuid.UUID]
    ) -> None:
        """No chains once ``target`` and the ``moved`` dependents are paid by ``bearer_id``."""
        bearer = roster.active_member(bearer_id)
        if bearer is None:
            raise invalid_person()
        if bearer.id == target.id:
            return  # bearing the own share never makes a chain
        if bearer.bearer_person_id != bearer.id or any(
            p.bearer_person_id == target.id and p.id != target.id and p.id not in moved
            for p in roster.people.values()
        ):
            raise ApiError(409, "bearer_chain")

    async def remove_person(self, member: Membership, person_id: uuid.UUID) -> None:
        async with self._group(member, lock=True) as (s, roster):
            target = roster.people.get(person_id)
            if target is None:
                raise not_found()
            if target.is_member:
                _require_admin(roster)
                if target.id == roster.me.id:
                    await self._leave(s, roster)  # the same rules as POST /leave
                else:
                    await remove_member(s, roster, target, self.notices)
                return
            if not roster.is_admin and target.guardian_person_id != roster.me.id:
                raise not_admin()
            # A dependent bears nobody (a bearer is a member), so there is nothing to cascade.
            await s.execute(
                text(
                    "UPDATE group_people SET left_at = now() "
                    "WHERE group_id = :g AND id = :p AND left_at IS NULL"
                ),
                {"g": member.group_id, "p": target.id},
            )
            await release_events(s)

    # ------------------------------------------------------------------ requests (ADR-0017)
    async def list_bearer_requests(self, member: Membership) -> dict[str, Any]:
        async with self._group(member) as (s, roster):
            rows = (await s.execute(_PENDING_REQUESTS, {"g": member.group_id})).mappings().all()
            found: dict[str, list[dict[str, Any]]] = {"incoming": [], "outgoing": []}
            for row in rows:
                if row["requested_by_person_id"] == roster.me.id:
                    found["outgoing"].append({**row, "dependent_ids": []})
                elif row["to_person_id"] == roster.me.id:
                    found["incoming"].append({**row, "dependent_ids": _comes_along(roster, row)})
            return found

    async def answer_bearer_request(
        self, member: Membership, request_id: uuid.UUID, action: str
    ) -> None:
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            outcome = (await s.execute(_ANSWERS[action], {"i": request_id})).scalar_one()
            if outcome == "accepted":
                row = (await s.execute(_ANSWERED, {"i": request_id})).one()
                await self.notices.bearer_request(s, request_id)
                if row.kind == "guardian":
                    await self.notices.bearer_added(s, row.person_id)
                else:
                    await self.notices.bearer_ended(s, row.person_id)
        # Raised after the commit: a request that can no longer be accepted stays closed.
        if outcome not in ("accepted", "declined", "cancelled"):
            raise _request_error(outcome)

    # ------------------------------------------------------------------ invites (admins)
    async def list_invites(self, member: Membership) -> list[dict[str, Any]]:
        async with self._group(member) as (s, roster):
            _require_admin(roster)
            rows = await s.execute(
                text(
                    "SELECT id, kind, phone, max_uses, uses, expires_at, created_at "
                    "FROM group_invites WHERE group_id = :g AND revoked_at IS NULL "
                    "AND expires_at > now() AND uses < max_uses ORDER BY created_at DESC, id"
                ),
                {"g": member.group_id},
            )
            return [dict(row) for row in rows.mappings().all()]

    async def _check_admin(self, member: Membership) -> None:
        async with self._group(member) as (_, roster):
            _require_admin(roster)

    async def create_invite(self, member: Membership, max_uses: int) -> dict[str, Any]:
        await self._check_admin(member)  # only an admin's attempts count against the group
        await self.auth.limiter.hit(
            "invite-create:grp", str(member.group_id), *INVITE_CREATE_PER_GROUP
        )
        code = self.codes.new()
        async with self._group(member, lock=True) as (s, roster):
            _require_admin(roster)
            active = await s.execute(_COUNT_ACTIVE_INVITES, {"g": member.group_id})
            if active.scalar_one() >= MAX_ACTIVE_INVITES:
                raise limit_reached()
            row = (
                (
                    await s.execute(
                        text(
                            "INSERT INTO group_invites (group_id, kind, code_hash, max_uses, "
                            "created_by_person_id, expires_at) VALUES (:g, 'code', :h, :m, :p, "
                            "now() + make_interval(days => :days)) "
                            "RETURNING id, kind, phone, max_uses, uses, expires_at, created_at"
                        ),
                        {
                            "g": member.group_id,
                            "h": self.codes.hash(code),
                            "m": max_uses,
                            "p": roster.me.id,
                            "days": CODE_INVITE_DAYS,
                        },
                    )
                )
                .mappings()
                .one()
            )
        logger.info("invite code created")
        return {**row, "code": format_code(code)}

    async def create_phone_invite(self, member: Membership, raw_phone: str) -> None:
        """Does the same work for every number: ``users`` is never consulted here, and the only
        non-202 answers depend on the request and the group (input, admin, rate limit)."""
        await self._check_admin(member)
        phone = normalise_phone(raw_phone)
        if phone is None:
            raise ApiError(400, "invalid_phone")
        await self.auth.limiter.hit(
            "phone-invite:grp", str(member.group_id), *PHONE_INVITE_PER_GROUP
        )
        async with self._group(member, lock=True) as (s, roster):
            _require_admin(roster)
            await s.execute(
                text(
                    "INSERT INTO group_invites (group_id, kind, phone, max_uses, "
                    "created_by_person_id, expires_at) VALUES (:g, 'phone', :phone, 1, :p, "
                    "now() + make_interval(days => :days)) "
                    "ON CONFLICT (group_id, phone) "
                    "WHERE phone IS NOT NULL AND revoked_at IS NULL "
                    "DO UPDATE SET expires_at = EXCLUDED.expires_at, "
                    "created_by_person_id = EXCLUDED.created_by_person_id, "
                    "uses = 0, declined_at = NULL"
                ),
                {
                    "g": member.group_id,
                    "phone": phone,
                    "p": roster.me.id,
                    "days": PHONE_INVITE_DAYS,
                },
            )
        logger.info("phone invite stored")

    async def revoke_invite(self, member: Membership, invite_id: uuid.UUID) -> None:
        async with self._group(member, lock=True) as (s, roster):
            _require_admin(roster)
            done = await s.execute(
                text(
                    "UPDATE group_invites SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE group_id = :g AND id = :i RETURNING id"
                ),
                {"g": member.group_id, "i": invite_id},
            )
            if done.first() is None:
                raise not_found()

    # ------------------------------------------------------------------ joining by code
    async def _reserve_attempt(self, ctx: AuthContext, ip: str) -> None:
        """Count the attempt before the code is looked at; ``_refund_attempt`` undoes it."""
        user = str(ctx.user_id)
        await self.auth.limiter.hit("invite-fail:usr", user, *INVITE_FAILURES_PER_USER)
        try:
            await self.auth.limiter.hit("invite-fail:ip", ip, *INVITE_FAILURES_PER_IP)
        except ApiError:
            await self._refund("invite-fail:usr", user)
            raise

    async def _refund(self, name: str, ident: str) -> None:
        try:
            await self.auth.limiter.refund(name, ident)
        except ApiError:  # the request already has its answer; the count expires by itself
            logger.warning("could not refund a rate-limit hit: store unavailable")

    async def _refund_attempt(self, ctx: AuthContext, ip: str) -> None:
        await self._refund("invite-fail:usr", str(ctx.user_id))
        await self._refund("invite-fail:ip", ip)

    async def preview_code(self, ctx: AuthContext, ip: str, raw: str) -> dict[str, Any]:
        await self._reserve_attempt(ctx, ip)
        code = normalise_code(raw)
        if code is None:
            raise invalid_invite()
        async with self.auth._user(ctx.user_id) as s:
            row = (
                (
                    await s.execute(
                        text(
                            "SELECT group_name, member_count, expires_at, already_member "
                            "FROM invite_code_lookup(:h)"
                        ),
                        {"h": self.codes.hash(code)},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise invalid_invite()
        await self._refund_attempt(ctx, ip)
        return dict(row)

    async def accept_code(self, ctx: AuthContext, ip: str, raw: str) -> dict[str, Any]:
        await self._reserve_attempt(ctx, ip)
        code = normalise_code(raw)
        if code is None:
            raise invalid_invite()
        async with self.auth._user(ctx.user_id) as s:
            row = (
                await s.execute(
                    text("SELECT outcome, joined_group_id FROM invite_code_redeem(:h)"),
                    {"h": self.codes.hash(code)},
                )
            ).one()
        if row.outcome == "invalid":
            raise invalid_invite()
        await self._refund_attempt(ctx, ip)
        return await self._joined(ctx, row)

    async def _joined(self, ctx: AuthContext, row: Any) -> dict[str, Any]:
        if row.outcome == "limit":
            raise limit_reached()
        return await self.get_group(Membership(ctx.user_id, row.joined_group_id))

    # ------------------------------------------------------------------ phone invites (invitee)
    async def my_invites(self, ctx: AuthContext) -> list[dict[str, Any]]:
        async with self.auth._user(ctx.user_id) as s:
            rows = await s.execute(
                text(
                    "SELECT invite_id AS id, group_name, invited_by, expires_at "
                    "FROM my_phone_invites()"
                )
            )
            return [dict(row) for row in rows.mappings().all()]

    async def accept_invite(self, ctx: AuthContext, invite_id: uuid.UUID) -> dict[str, Any]:
        async with self.auth._user(ctx.user_id) as s:
            row = (
                await s.execute(
                    text("SELECT outcome, joined_group_id FROM phone_invite_accept(:i)"),
                    {"i": invite_id},
                )
            ).one()
        if row.outcome == "invalid":
            raise invalid_invite()
        return await self._joined(ctx, row)

    async def decline_invite(self, ctx: AuthContext, invite_id: uuid.UUID) -> None:
        async with self.auth._user(ctx.user_id) as s:
            declined = (
                await s.execute(text("SELECT phone_invite_decline(:i)"), {"i": invite_id})
            ).scalar_one()
        if not declined:
            raise invalid_invite()
