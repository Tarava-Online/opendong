"""Expense use cases (ADR-0006). All SQL is constant text with bound parameters.

Everything runs in ``tenant_session`` of a confirmed membership. A write locks the group row,
then the event row; a read holds the event row ``FOR SHARE``. RLS shows only the events the
caller may see, so a missing row is the 404 for unknown and invisible ids alike. A write then
checks, in this order: the expense (404), the editor (403), the status (409), the version
(409), the body (400) and the limits (409). Nothing here logs amounts, titles or line names.

A change always writes the expense row first: the UPDATE policy judges the editor against the
payer rows as they were, and the database refuses to change a payer, a line or a receipt
otherwise. So a payer may remove their own payer row in the change that does it.

A receipt upload holds no lock while the body is read and the image decoded: one short
transaction checks before that, a second one checks everything again and writes. The object
of a deleted receipt row is queued by the database in the same transaction and then deleted at
once; the sweeper retries failures.

An object key is no secret from a client: it is the path of the receipt's presigned URL. No
response has it as a field of its own and it is never logged, but nothing rests on that. What
keeps a known key from being signed as something else, or deleted through another row, are the
constraints: the form of each key column and its uniqueness (migration 0009).
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthService
from app.db import tenant_session
from app.errors import ApiError
from app.expenses.schemas import ContentIn, ItemisedUpdateIn, LumpUpdateIn
from app.expenses.validation import (
    Content,
    clean_content,
    create_hash,
    decode_cursor,
    encode_cursor,
    invalid_line,
    invalid_payer,
)
from app.groups.membership import Roster, locked_roster, not_found, read_roster
from app.groups.service import Membership, limit_reached
from app.me.images import ImageDecoder, process_receipt
from app.storage.outbox import ObjectDeleteQueue, own_key
from app.storage.upload import stored_object

logger = logging.getLogger("opendong.expenses")

# Rate limits: (limit, window in seconds).
EXPENSE_CREATE_PER_USER = (100, 3600)
EXPENSE_UPDATE_PER_USER = (200, 3600)
RECEIPT_UPLOAD_PER_USER = (30, 3600)
# The database check has the same limits (migrations 0008 and 0009).
MAX_LIVE_PER_EVENT = 300
MAX_ROWS_PER_EVENT = 1000
MAX_VERSIONS = 200
MAX_RECEIPTS = 5
RECEIPT_URL_TTL_SECONDS = 300
RECEIPT_PREFIX = "receipts/"  # the form of the key is a CHECK of migration 0009

_EVENT = text("SELECT id, status, organizer_person_id FROM events WHERE group_id = :g AND id = :e")
_SHARE_EVENT = text("SELECT id FROM events WHERE group_id = :g AND id = :e FOR SHARE")
_EVENT_FOR_WRITE = text(
    "SELECT id, status, organizer_person_id FROM events WHERE group_id = :g AND id = :e FOR UPDATE"
)
# The expense row is never locked here: FOR UPDATE would apply the editor policy.
_EXPENSE = text(
    "SELECT id, title, category, kind, amount, adjustment, created_by_person_id, create_hash, "
    "version, created_at, updated_at, deleted_at "
    "FROM expenses WHERE group_id = :g AND event_id = :e AND id = :x"
)
_LIST = text(
    "SELECT id, title, category, kind, amount, adjustment, created_by_person_id, "
    "version, created_at, updated_at, deleted_at "
    "FROM expenses WHERE group_id = :g AND event_id = :e "
    "AND (CAST(:with_deleted AS boolean) OR deleted_at IS NULL) "
    "ORDER BY created_at DESC, id"
)
_LIST_EXTRAS = text(
    "SELECT expense_id, payers, line_count, receipt_count FROM app_expense_list_extras(:e)"
)
_COUNTS = text(
    "SELECT count(*) FILTER (WHERE deleted_at IS NULL) AS live, count(*) AS rows "
    "FROM expenses WHERE group_id = :g AND event_id = :e"
)
_PAYERS = text(
    "SELECT person_id, amount FROM expense_payers "
    "WHERE group_id = :g AND event_id = :e AND expense_id = :x ORDER BY person_id"
)
_LINES = text(
    "SELECT id, name, amount, quantity, unit_price FROM expense_lines "
    "WHERE group_id = :g AND event_id = :e AND expense_id = :x ORDER BY position"
)
_RECEIPTS = text(
    "SELECT id, line_id, object_key, width, height, byte_size, uploaded_by_person_id, "
    "created_at FROM expense_receipts "
    "WHERE group_id = :g AND event_id = :e AND expense_id = :x ORDER BY created_at, id"
)
# The database takes created_at from its own clock.
_ADD_RECEIPT = text(
    "INSERT INTO expense_receipts (id, group_id, event_id, expense_id, line_id, object_key, "
    "byte_size, width, height, uploaded_by_person_id) VALUES (:r, :g, :e, :x, :line, :key, "
    ":size, :width, :height, :me)"
)
# The database queues the object of every row that goes.
_DROP_RECEIPT = text(
    "DELETE FROM expense_receipts "
    "WHERE group_id = :g AND event_id = :e AND expense_id = :x AND id = :r RETURNING object_key"
)
_DROP_ALL_RECEIPTS = text(
    "DELETE FROM expense_receipts "
    "WHERE group_id = :g AND event_id = :e AND expense_id = :x RETURNING object_key"
)
# The next version with the content as it is; the receipt rows change after it.
_RECEIPT_VERSION = text(
    "UPDATE expenses SET version = version + 1, change_action = :action "
    "WHERE group_id = :g AND event_id = :e AND id = :x AND version = :version"
)
_ATTENDING = text("SELECT person_id FROM event_attendees WHERE group_id = :g AND event_id = :e")
_REVISIONS = text(
    "SELECT version, action, actor_person_id, at, snapshot FROM expense_revisions "
    "WHERE group_id = :g AND event_id = :e AND expense_id = :x "
    "AND (CAST(:before AS bigint) IS NULL OR version < CAST(:before AS bigint)) "
    "ORDER BY version DESC LIMIT :n"
)

_INSERT = text(
    "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, adjustment, "
    "created_by_person_id, create_hash, version, change_action) VALUES (:x, :g, :e, :title, "
    ":category, :kind, :amount, :adjustment, :me, :hash, 1, 'created')"
)
_UPDATE = text(
    "UPDATE expenses SET title = :title, category = :category, kind = :kind, amount = :amount, "
    "adjustment = :adjustment, version = version + 1, change_action = 'updated' "
    "WHERE group_id = :g AND event_id = :e AND id = :x AND version = :version"
)
# The database takes the time of deleted_at from its own clock.
_DELETE = text(
    "UPDATE expenses SET deleted_at = now(), version = version + 1, change_action = 'deleted' "
    "WHERE group_id = :g AND event_id = :e AND id = :x AND version = :version"
)
# Only rows that change are written: each one runs the guards.
_DROP_PAYERS = text(
    "DELETE FROM expense_payers p "
    "WHERE p.group_id = :g AND p.event_id = :e AND p.expense_id = :x "
    "AND NOT EXISTS (SELECT 1 FROM unnest(CAST(:people AS uuid[]), "
    "CAST(:amounts AS bigint[])) AS t(person, amount) "
    "WHERE t.person = p.person_id AND t.amount = p.amount)"
)
_ADD_PAYERS = text(
    "INSERT INTO expense_payers (group_id, event_id, expense_id, person_id, amount) "
    "SELECT CAST(:g AS uuid), CAST(:e AS uuid), CAST(:x AS uuid), t.person, t.amount "
    "FROM unnest(CAST(:people AS uuid[]), CAST(:amounts AS bigint[])) AS t(person, amount) "
    "WHERE NOT EXISTS (SELECT 1 FROM expense_payers p "
    "WHERE p.group_id = :g AND p.event_id = :e AND p.expense_id = :x "
    "AND p.person_id = t.person)"
)
_DROP_LINES = text(
    "DELETE FROM expense_lines WHERE group_id = :g AND event_id = :e AND expense_id = :x "
    "AND id <> ALL(CAST(:keep AS uuid[]))"
)
_CHANGE_LINES = text(
    "UPDATE expense_lines l SET position = t.position, name = t.name, amount = t.amount, "
    "quantity = t.quantity, unit_price = t.unit_price "
    "FROM unnest(CAST(:ids AS uuid[]), CAST(:positions AS integer[]), "
    "CAST(:names AS text[]), CAST(:amounts AS bigint[]), CAST(:quantities AS integer[]), "
    "CAST(:unit_prices AS bigint[])) AS t(id, position, name, amount, quantity, unit_price) "
    "WHERE l.group_id = :g AND l.event_id = :e AND l.expense_id = :x AND l.id = t.id "
    "AND (l.position, l.name, l.amount, l.quantity, l.unit_price) "
    "IS DISTINCT FROM (t.position, t.name, t.amount, t.quantity, t.unit_price)"
)
_ADD_LINES = text(
    "INSERT INTO expense_lines (id, group_id, event_id, expense_id, position, name, amount, "
    "quantity, unit_price) SELECT t.id, CAST(:g AS uuid), CAST(:e AS uuid), "
    "CAST(:x AS uuid), t.position, t.name, t.amount, t.quantity, t.unit_price "
    "FROM unnest(CAST(:ids AS uuid[]), CAST(:positions AS integer[]), "
    "CAST(:names AS text[]), CAST(:amounts AS bigint[]), CAST(:quantities AS integer[]), "
    "CAST(:unit_prices AS bigint[])) AS t(id, position, name, amount, quantity, unit_price)"
)


def not_expense_editor() -> ApiError:
    return ApiError(403, "not_expense_editor")


def stale_version() -> ApiError:
    return ApiError(409, "stale_version")


@dataclass(frozen=True)
class EventContext:
    """A visible event inside an open transaction."""

    s: AsyncSession
    roster: Roster
    row: Any

    @property
    def keys(self) -> dict[str, uuid.UUID]:
        return {"g": self.roster.group_id, "e": self.row["id"]}

    @property
    def scheduled(self) -> bool:
        return self.row["status"] == "scheduled"

    def require_scheduled(self) -> None:
        if not self.scheduled:
            raise ApiError(409, "not_editable")

    def is_editor(self, expense: Any, payers: Collection[uuid.UUID]) -> bool:
        """The creator, the organizer, an admin or a named payer: the UPDATE policy of
        ``expenses`` says the same."""
        me = self.roster.me.id
        return (
            expense["created_by_person_id"] == me
            or self.row["organizer_person_id"] == me
            or self.roster.is_admin
            or me in payers
        )


def _line_params(content: Content, ids: list[uuid.UUID], chosen: list[int]) -> dict[str, list]:
    """The columns of the lines at the (0-based) indexes ``chosen``."""
    return {
        "ids": [ids[i] for i in chosen],
        "positions": [i + 1 for i in chosen],
        "names": [content.lines[i].name for i in chosen],
        "amounts": [content.lines[i].amount for i in chosen],
        "quantities": [content.lines[i].quantity for i in chosen],
        "unit_prices": [content.lines[i].unit_price for i in chosen],
    }


def _payer_params(content: Content) -> dict[str, list]:
    return {
        "people": [person for person, _ in content.payers],
        "amounts": [amount for _, amount in content.payers],
    }


def _content_params(content: Content) -> dict[str, Any]:
    return {
        "title": content.title,
        "category": content.category,
        "kind": content.kind,
        "amount": content.amount,
        "adjustment": content.adjustment,
    }


class ExpenseService:
    def __init__(
        self, auth: AuthService, deletes: ObjectDeleteQueue, decoder: ImageDecoder
    ) -> None:
        self.auth = auth
        self.store = auth.store
        self.deletes = deletes
        self.decoder = decoder

    # ------------------------------------------------------------------ helpers
    @asynccontextmanager
    async def _event(
        self, member: Membership, event_id: uuid.UUID, *, write: bool
    ) -> AsyncIterator[EventContext]:
        keys = {"g": member.group_id, "e": event_id}
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            read = locked_roster if write else read_roster
            roster = await read(s, member.group_id, member.user_id)
            if write:
                row = (await s.execute(_EVENT_FOR_WRITE, keys)).mappings().first()
            else:
                await s.execute(_SHARE_EVENT, keys)
                # A new statement: visibility is judged after any write the lock waited for.
                row = (await s.execute(_EVENT, keys)).mappings().first()
            if row is None:
                raise not_found()
            yield EventContext(s, roster, row)

    async def _row(self, event: EventContext, expense_id: uuid.UUID) -> Any:
        """The expense, deleted or not; ``None`` when this event has no such id."""
        result = await event.s.execute(_EXPENSE, {**event.keys, "x": expense_id})
        return result.mappings().first()

    async def _existing(
        self, event: EventContext, expense_id: uuid.UUID, *, live: bool = True
    ) -> Any:
        row = await self._row(event, expense_id)
        if row is None or (live and row["deleted_at"] is not None):
            raise not_found()
        return row

    async def _payers(self, event: EventContext, expense_id: uuid.UUID) -> list[dict[str, Any]]:
        result = await event.s.execute(_PAYERS, {**event.keys, "x": expense_id})
        return [dict(r) for r in result.mappings().all()]

    async def _require_editor(self, event: EventContext, expense: Any) -> None:
        payers = {p["person_id"] for p in await self._payers(event, expense["id"])}
        if not event.is_editor(expense, payers):
            raise not_expense_editor()

    async def _names(self, s: AsyncSession) -> dict[uuid.UUID, str | None]:
        """Names of the active members; a member who left shows none."""
        rows = await s.execute(text("SELECT person_id, display_name FROM group_member_profiles()"))
        return {row.person_id: row.display_name for row in rows.all()}

    def _summary(
        self,
        event: EventContext,
        row: Any,
        payers: list[dict[str, Any]],
        names: dict[uuid.UUID, str | None],
        line_count: int,
        receipt_count: int,
    ) -> dict[str, Any]:
        live = row["deleted_at"] is None
        ids = {p["person_id"] for p in payers}
        return {
            **row,
            "created_by_display_name": names.get(row["created_by_person_id"]),
            "payers": [{**p, "display_name": names.get(p["person_id"])} for p in payers],
            "line_count": line_count,
            "receipt_count": receipt_count if live else 0,
            "can_edit": live and event.scheduled and event.is_editor(row, ids),
        }

    async def _detail(self, event: EventContext, expense_id: uuid.UUID) -> dict[str, Any]:
        """The expense as it is now in this transaction."""
        row = await self._existing(event, expense_id)
        names = await self._names(event.s)
        payers = await self._payers(event, expense_id)
        result = await event.s.execute(_LINES, {**event.keys, "x": expense_id})
        lines = [dict(r) for r in result.mappings().all()]
        receipts = await self._receipts(event, expense_id)
        return {
            **self._summary(event, row, payers, names, len(lines), len(receipts)),
            "lines": lines,
            "receipts": receipts,
        }

    async def _receipts(self, event: EventContext, expense_id: uuid.UUID) -> list[dict[str, Any]]:
        """With fresh URLs. Only for an expense response, after the visibility check."""
        result = await event.s.execute(_RECEIPTS, {**event.keys, "x": expense_id})
        receipts = []
        for row in result.mappings().all():
            receipt = dict(row)
            key = receipt.pop("object_key")
            receipt["url"] = self.store.presigned_get_url(key, RECEIPT_URL_TTL_SECONDS)
            receipts.append(receipt)
        return receipts

    async def _discard_all(self, keys: list[str]) -> None:
        """After the commit that queued them. Together, so a slow store is waited for once."""
        own = [k for k in keys if own_key(k, RECEIPT_PREFIX) is not None]
        await asyncio.gather(*(self.deletes.discard(key) for key in own))

    async def _check_payers(self, event: EventContext, content: Content) -> None:
        """Attending active members with an account; together they paid the total. The
        database checks both again at commit."""
        result = await event.s.execute(_ATTENDING, event.keys)
        attending = set(result.scalars().all())
        if any(
            person not in attending or event.roster.active_member(person) is None
            for person, _ in content.payers
        ):
            raise invalid_payer()
        if sum(amount for _, amount in content.payers) != content.amount:
            raise ApiError(400, "payer_sum_mismatch")

    # ------------------------------------------------------------------ reads
    async def list_expenses(
        self, member: Membership, event_id: uuid.UUID, include_deleted: bool
    ) -> dict[str, Any]:
        async with self._event(member, event_id, write=False) as event:
            params = {**event.keys, "with_deleted": include_deleted}
            rows = (await event.s.execute(_LIST, params)).mappings().all()
            result = await event.s.execute(_LIST_EXTRAS, {"e": event_id})
            extras = {r["expense_id"]: r for r in result.mappings().all()}
            names = await self._names(event.s)
            expenses = []
            for row in rows:
                extra = extras[row["id"]]
                payers = [
                    {"person_id": uuid.UUID(p["person_id"]), "amount": p["amount"]}
                    for p in extra["payers"]
                ]
                expenses.append(
                    self._summary(
                        event, row, payers, names, extra["line_count"], extra["receipt_count"]
                    )
                )
            live = [r["amount"] for r in rows if r["deleted_at"] is None]
            return {
                "total": sum(live),
                "expense_count": len(live),
                "can_add": event.scheduled,
                "expenses": expenses,
            }

    async def get_expense(
        self, member: Membership, event_id: uuid.UUID, expense_id: uuid.UUID
    ) -> dict[str, Any]:
        async with self._event(member, event_id, write=False) as event:
            return await self._detail(event, expense_id)

    async def history(
        self,
        member: Membership,
        event_id: uuid.UUID,
        expense_id: uuid.UUID,
        limit: int,
        cursor: str | None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        async with self._event(member, event_id, write=False) as event:
            await self._existing(event, expense_id, live=False)
            before = None if cursor is None else decode_cursor(cursor)
            params = {**event.keys, "x": expense_id, "before": before, "n": limit + 1}
            rows = (await event.s.execute(_REVISIONS, params)).mappings().all()
            names = await self._names(event.s)
        page = [{**r, "actor_display_name": names.get(r["actor_person_id"])} for r in rows[:limit]]
        next_cursor = encode_cursor(page[-1]["version"]) if len(rows) > limit else None
        return page, next_cursor

    # ------------------------------------------------------------------ writes
    async def create_expense(
        self, member: Membership, event_id: uuid.UUID, body: ContentIn
    ) -> tuple[dict[str, Any], bool]:
        """Returns the expense and whether it was created (``False``: an exact replay)."""
        await self.auth.limiter.hit(
            "expense-create:usr", str(member.user_id), *EXPENSE_CREATE_PER_USER
        )
        # Judged here, raised in its place in the order of checks: a replay needs the
        # cleaned body, whatever the event's status is by now.
        content, refused = None, None
        try:
            content = clean_content(body)
        except ApiError as exc:
            refused = exc
        async with self._event(member, event_id, write=True) as event:
            existing = await self._row(event, body.id)
            if existing is not None:
                if (
                    content is None
                    or existing["deleted_at"] is not None
                    or existing["created_by_person_id"] != event.roster.me.id
                    or existing["create_hash"] != create_hash(content)
                ):
                    raise ApiError(409, "expense_id_conflict")
                return await self._detail(event, body.id), False
            event.require_scheduled()
            if content is None:
                raise refused
            await self._check_payers(event, content)
            counts = (await event.s.execute(_COUNTS, event.keys)).one()
            if counts.live >= MAX_LIVE_PER_EVENT or counts.rows >= MAX_ROWS_PER_EVENT:
                raise limit_reached()
            keys = {**event.keys, "x": body.id}
            await event.s.execute(
                _INSERT,
                {
                    **keys,
                    **_content_params(content),
                    "me": event.roster.me.id,
                    "hash": create_hash(content),
                },
            )
            await event.s.execute(_ADD_PAYERS, {**keys, **_payer_params(content)})
            if content.lines:
                ids = [uuid.uuid4() for _ in content.lines]
                chosen = list(range(len(ids)))
                await event.s.execute(_ADD_LINES, {**keys, **_line_params(content, ids, chosen)})
            expense = await self._detail(event, body.id)
        logger.info("expense created")
        return expense, True

    async def update_expense(
        self,
        member: Membership,
        event_id: uuid.UUID,
        expense_id: uuid.UUID,
        body: LumpUpdateIn | ItemisedUpdateIn,
    ) -> dict[str, Any]:
        await self.auth.limiter.hit(
            "expense-update:usr", str(member.user_id), *EXPENSE_UPDATE_PER_USER
        )
        async with self._event(member, event_id, write=True) as event:
            row = await self._existing(event, expense_id)
            await self._require_editor(event, row)
            event.require_scheduled()
            if row["version"] != body.version:
                raise stale_version()
            content = clean_content(body)
            keys = {**event.keys, "x": expense_id}
            result = await event.s.execute(_LINES, keys)
            current = {r.id for r in result.all()}
            sent = [line.id for line in content.lines if line.id is not None]
            if len(set(sent)) != len(sent) or not current.issuperset(sent):
                raise invalid_line()
            await self._check_payers(event, content)
            if row["version"] >= MAX_VERSIONS:
                raise limit_reached()
            # First the expense: the caller may remove their own payer row afterwards.
            written = await event.s.execute(
                _UPDATE, {**keys, **_content_params(content), "version": body.version}
            )
            if written.rowcount != 1:  # the policy disagrees with the check above
                raise not_expense_editor()
            payers = _payer_params(content)
            await event.s.execute(_DROP_PAYERS, {**keys, **payers})
            await event.s.execute(_ADD_PAYERS, {**keys, **payers})
            await event.s.execute(_DROP_LINES, {**keys, "keep": sent})
            ids = [line.id or uuid.uuid4() for line in content.lines]
            for statement, chosen in (
                (_CHANGE_LINES, [i for i, line in enumerate(content.lines) if line.id]),
                (_ADD_LINES, [i for i, line in enumerate(content.lines) if not line.id]),
            ):
                if chosen:
                    await event.s.execute(statement, {**keys, **_line_params(content, ids, chosen)})
            expense = await self._detail(event, expense_id)
        logger.info("expense updated")
        return expense

    async def delete_expense(
        self, member: Membership, event_id: uuid.UUID, expense_id: uuid.UUID, version: int
    ) -> None:
        """Soft delete. No rate or version limit ever refuses it."""
        async with self._event(member, event_id, write=True) as event:
            row = await self._existing(event, expense_id, live=False)
            await self._require_editor(event, row)
            if row["deleted_at"] is not None:
                return  # a retry
            event.require_scheduled()
            if row["version"] != version:
                raise stale_version()
            keys = {**event.keys, "x": expense_id}
            written = await event.s.execute(_DELETE, {**keys, "version": version})
            if written.rowcount != 1:
                raise not_expense_editor()
            objects = list((await event.s.execute(_DROP_ALL_RECEIPTS, keys)).scalars().all())
        logger.info("expense deleted")
        await self._discard_all(objects)

    # ------------------------------------------------------------------ receipts
    async def _receipt_target(
        self,
        event: EventContext,
        expense_id: uuid.UUID,
        line_id: uuid.UUID | None,
    ) -> Any:
        """The expense that may take one more receipt, or the first reason why not."""
        row = await self._existing(event, expense_id)
        await self._require_editor(event, row)
        event.require_scheduled()
        keys = {**event.keys, "x": expense_id}
        if line_id is not None:
            lines = (await event.s.execute(_LINES, keys)).all()
            if line_id not in {line.id for line in lines}:
                raise invalid_line()
        count = len((await event.s.execute(_RECEIPTS, keys)).all())
        if count >= MAX_RECEIPTS or row["version"] >= MAX_VERSIONS:
            raise limit_reached()
        return row

    async def check_receipt_upload(
        self,
        member: Membership,
        event_id: uuid.UUID,
        expense_id: uuid.UUID,
        line_id: uuid.UUID | None,
    ) -> None:
        """Everything that can refuse an upload before its body is read."""
        await self.auth.limiter.hit(
            "receipt-upload:usr", str(member.user_id), *RECEIPT_UPLOAD_PER_USER
        )
        async with self._event(member, event_id, write=False) as event:
            await self._receipt_target(event, expense_id, line_id)

    async def add_receipt(
        self,
        member: Membership,
        event_id: uuid.UUID,
        expense_id: uuid.UUID,
        line_id: uuid.UUID | None,
        upload: bytes,
    ) -> dict[str, Any]:
        """Call ``check_receipt_upload`` first."""
        image = await self.decoder.run(process_receipt, upload)
        object_key = f"{RECEIPT_PREFIX}{uuid.uuid4()}.jpg"
        async with stored_object(self.store, self.deletes, object_key, image.data):
            async with self._event(member, event_id, write=True) as event:
                row = await self._receipt_target(event, expense_id, line_id)
                keys = {**event.keys, "x": expense_id}
                written = await event.s.execute(
                    _RECEIPT_VERSION,
                    {**keys, "action": "receipt_added", "version": row["version"]},
                )
                if written.rowcount != 1:
                    raise not_expense_editor()
                await event.s.execute(
                    _ADD_RECEIPT,
                    {
                        **keys,
                        "r": uuid.uuid4(),
                        "line": line_id,
                        "key": object_key,
                        "size": len(image.data),
                        "width": image.width,
                        "height": image.height,
                        "me": event.roster.me.id,
                    },
                )
                expense = await self._detail(event, expense_id)
        logger.info("receipt added")
        return expense

    async def delete_receipt(
        self,
        member: Membership,
        event_id: uuid.UUID,
        expense_id: uuid.UUID,
        receipt_id: uuid.UUID,
    ) -> dict[str, Any]:
        """No rate or version limit ever refuses it."""
        async with self._event(member, event_id, write=True) as event:
            row = await self._existing(event, expense_id)
            await self._require_editor(event, row)
            keys = {**event.keys, "x": expense_id}
            present = (await event.s.execute(_RECEIPTS, keys)).all()
            if receipt_id not in {receipt.id for receipt in present}:
                raise not_found()
            event.require_scheduled()
            written = await event.s.execute(
                _RECEIPT_VERSION,
                {**keys, "action": "receipt_removed", "version": row["version"]},
            )
            if written.rowcount != 1:
                raise not_expense_editor()
            dropped = await event.s.execute(_DROP_RECEIPT, {**keys, "r": receipt_id})
            objects = list(dropped.scalars().all())
            expense = await self._detail(event, expense_id)
        logger.info("receipt removed")
        await self._discard_all(objects)
        return expense
