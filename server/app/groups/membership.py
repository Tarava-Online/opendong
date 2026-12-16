"""Locking, reading and leaving a group inside an open transaction.

Every change in a group first locks the group row, so the rules that span several rows
(last admin, no bearer chains, size limits) cannot be broken by parallel requests.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import bind_group
from app.errors import ApiError
from app.push.notices import PushNotices

MY_MEMBERSHIPS = text("SELECT group_id, person_id, role FROM my_group_memberships()")
# NO KEY UPDATE: inserting a person or invite (foreign key) is not blocked by it.
_LOCK_GROUP = text("SELECT id FROM groups WHERE id = :g FOR NO KEY UPDATE")
_PEOPLE = text(
    "SELECT id, kind, user_id, display_name, role, weight_permille, bearer_person_id, "
    "guardian_person_id, joined_at FROM group_people "
    "WHERE group_id = :g AND left_at IS NULL "
    "ORDER BY kind DESC, (role = 'admin') DESC NULLS LAST, joined_at, id"
)


def not_found() -> ApiError:
    """The same answer for an unknown group, person or invite and for a non-member."""
    return ApiError(404, "not_found")


@dataclass(frozen=True)
class Person:
    id: uuid.UUID
    kind: str
    user_id: uuid.UUID | None
    display_name: str | None
    role: str | None
    weight_permille: int
    bearer_person_id: uuid.UUID
    guardian_person_id: uuid.UUID | None
    joined_at: datetime

    @property
    def is_member(self) -> bool:
        return self.kind == "member"


@dataclass(frozen=True)
class Roster:
    """The active people of a group, read in the current transaction, and the caller."""

    group_id: uuid.UUID
    people: dict[uuid.UUID, Person]
    me: Person

    @property
    def is_admin(self) -> bool:
        return self.me.role == "admin"

    def members(self) -> list[Person]:
        return [p for p in self.people.values() if p.is_member]

    def active_member(self, person_id: uuid.UUID) -> Person | None:
        person = self.people.get(person_id)
        return person if person is not None and person.is_member else None

    def is_last_admin(self, person: Person) -> bool:
        return person.role == "admin" and not any(
            p.role == "admin" and p.id != person.id for p in self.members()
        )


async def read_roster(s: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> Roster:
    """404 when the caller is not (or no longer) an active member."""
    rows = (await s.execute(_PEOPLE, {"g": group_id})).mappings().all()
    people = {row["id"]: Person(**row) for row in rows}
    me = next((p for p in people.values() if p.user_id == user_id), None)
    if me is None:
        raise not_found()
    return Roster(group_id, people, me)


async def locked_roster(s: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> Roster:
    """Lock the group row, then read: what is read cannot change before the commit."""
    if (await s.execute(_LOCK_GROUP, {"g": group_id})).first() is None:
        raise not_found()
    return await read_roster(s, group_id, user_id)


async def revoke_invites_of(s: AsyncSession, group_id: uuid.UUID, person_id: uuid.UUID) -> None:
    """Revoke the open invites a person created: on leaving, removal and demotion, so nobody
    can still join through someone who may no longer invite."""
    await s.execute(
        text(
            "UPDATE group_invites SET revoked_at = now() "
            "WHERE group_id = :g AND created_by_person_id = :p AND revoked_at IS NULL"
        ),
        {"g": group_id, "p": person_id},
    )


async def release_events(s: AsyncSession) -> None:
    """Take the people who have just left out of the open events of the current group
    (ADR-0005). Runs in the same transaction, after ``left_at`` is set."""
    await s.execute(text("SELECT events_release_left_people()"))


async def remove_member(
    s: AsyncSession, roster: Roster, leaver: Person, notices: PushNotices
) -> None:
    """The cascade of leaving and removal. The caller has locked the group and checked the
    last-admin rule.

    The member's dependents leave too, other members they bore bear their own share, other
    dependents they bore go to their guardian's bearer, the invites they created are revoked,
    and a group without members loses all its invites. The rows are marked as left after all
    other changes: when the leaver is the caller, RLS shows nothing of the group from then on,
    and only the definer function that releases their events still works.
    """
    params: dict[str, Any] = {"g": roster.group_id, "p": leaver.id}
    await s.execute(
        text(
            "UPDATE group_people SET bearer_person_id = id "
            "WHERE group_id = :g AND left_at IS NULL AND kind = 'member' "
            "AND bearer_person_id = :p AND id <> :p"
        ),
        params,
    )
    # After the members: a guardian the leaver paid for bears the own share by now.
    await s.execute(
        text(
            "UPDATE group_people d SET bearer_person_id = m.bearer_person_id "
            "FROM group_people m "
            "WHERE d.group_id = :g AND d.left_at IS NULL AND d.kind = 'dependent' "
            "AND d.bearer_person_id = :p AND d.guardian_person_id <> :p "
            "AND m.group_id = d.group_id AND m.id = d.guardian_person_id"
        ),
        params,
    )
    await s.execute(
        text(
            "UPDATE groups SET custodian_person_id = NULL "
            "WHERE id = :g AND custodian_person_id = :p"
        ),
        params,
    )
    await revoke_invites_of(s, roster.group_id, leaver.id)
    if all(p.id == leaver.id for p in roster.members()):
        await s.execute(
            text(
                "UPDATE group_invites SET revoked_at = now() "
                "WHERE group_id = :g AND revoked_at IS NULL"
            ),
            {"g": roster.group_id},
        )
    await s.execute(
        text(
            "UPDATE group_people SET left_at = now() "
            "WHERE group_id = :g AND left_at IS NULL "
            "AND (id = :p OR guardian_person_id = :p)"
        ),
        params,
    )
    await release_events(s)
    await notices.bearer_ended(s, leaver.id)


async def leave_all_groups(
    s: AsyncSession,
    user_id: uuid.UUID,
    is_open: Callable[[AsyncSession, uuid.UUID], Awaitable[bool]],
    notices: PushNotices,
) -> bool:
    """Account deletion: leave every group inside the deletion transaction.

    Returns whether ``is_open`` was true in any group, asked under the group lock and before
    anything of the caller is released.

    The caller holds the lock on the user row, so no group can be joined or created meanwhile.
    Where the user is the last admin, the longest-standing other member becomes admin. Groups
    are locked in id order, so two deletions cannot deadlock.
    """
    memberships = (await s.execute(MY_MEMBERSHIPS)).all()
    found_open = False
    for group_id in sorted(row.group_id for row in memberships):
        await bind_group(s, group_id)
        try:
            roster = await locked_roster(s, group_id, user_id)
        except ApiError:
            continue  # removed by an admin while this transaction waited for the lock
        found_open = await is_open(s, roster.me.id) or found_open
        if roster.is_last_admin(roster.me):
            others = [p for p in roster.members() if p.id != roster.me.id]
            if others:
                heir = min(others, key=lambda p: (p.joined_at, p.id))
                await s.execute(
                    text("UPDATE group_people SET role = 'admin' WHERE group_id = :g AND id = :p"),
                    {"g": group_id, "p": heir.id},
                )
        # While the caller is still a member: after left_at they can call nothing. It takes
        # effect only because this transaction also deletes the account (ADR-0007).
        await s.execute(text("SELECT ledger_release_deleted_member()"))
        await remove_member(s, roster, roster.me, notices)
    await bind_group(s, None)
    return found_open


async def export_bearer_requests(s: AsyncSession) -> list[dict[str, Any]]:
    """The ``bearer_requests`` key of the data export: the user's own side, without any other
    person (ADR-0017)."""
    rows = await s.execute(
        text(
            "SELECT id, group_id, kind, direction, status, basis, created_at, expires_at, "
            "decided_at, ended_at FROM my_bearer_request_export()"
        )
    )
    return [dict(row) for row in rows.mappings().all()]


async def export_groups(s: AsyncSession) -> list[dict[str, Any]]:
    """The ``groups`` key of the data export: own memberships (also left ones) and the
    dependents the user guards. No other member appears."""
    rows = (
        (
            await s.execute(
                text(
                    "SELECT person_id, group_id, group_name, role, weight_permille, joined_at, "
                    "left_at, dependent_name, dependent_weight_permille, dependent_left_at "
                    "FROM my_group_export()"
                )
            )
        )
        .mappings()
        .all()
    )
    memberships: dict[uuid.UUID, dict[str, Any]] = {}
    for row in rows:
        entry = memberships.setdefault(
            row["person_id"],
            {
                "group_id": row["group_id"],
                "group_name": row["group_name"],
                "role": row["role"],
                "weight_permille": row["weight_permille"],
                "joined_at": row["joined_at"],
                "left_at": row["left_at"],
                "dependents": [],
            },
        )
        if row["dependent_name"] is not None:
            entry["dependents"].append(
                {
                    "display_name": row["dependent_name"],
                    "weight_permille": row["dependent_weight_permille"],
                    "left_at": row["dependent_left_at"],
                }
            )
    return list(memberships.values())
