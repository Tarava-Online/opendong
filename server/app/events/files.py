"""Shared files of an event (ADR-0009, migration 0023). All SQL is constant text with bound
parameters.

Row-level security shows the rows to whoever sees the event; the application role has no other
right on them. ``event_file_add`` and ``event_file_remove`` judge the caller, the status and the
limits again in the database. The checks here answer first, before the body of an upload is
read, and no lock is held while it is received, judged or stored.

An object key is no secret from a client: it is the path of the presigned URL. No response has
it as a field of its own and it is never logged, and neither is a file name or a URL.
"""

import asyncio
import base64
import binascii
import hashlib
import logging
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, NamedTuple
from urllib.parse import quote

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthService
from app.billing.media_gate import media_gate_reason, media_gift_room
from app.db import tenant_session
from app.errors import ApiError, named_check_violation, unavailable
from app.events.filetypes import PHOTO, clean_name, sniff
from app.events.photos import process_photo
from app.events.service import EventService, OpenEvent
from app.groups.membership import not_found
from app.groups.service import Membership, limit_reached
from app.me.images import ImageDecoder
from app.me.upload import MAX_OVERHEAD_BYTES, read_part
from app.push.notices import PushNotices
from app.storage.outbox import ObjectDeleteQueue, own_key
from app.storage.upload import stored_object

logger = logging.getLogger("opendong.files")

FILE_PREFIX = "event-files/"  # the form of the key is a CHECK of migration 0023
# Rate limits: (limit, window in seconds).
FILE_UPLOAD_PER_USER = (200, 3600)
FILE_DOWNLOAD_PER_USER = (600, 3600)
# event_file_add() has the same limits (migration 0023).
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILES_PER_EVENT = 500
MAX_EVENT_BYTES = 200 * 1024 * 1024
MAX_GROUP_BYTES = 1024 * 1024 * 1024
# Of one API process.
MAX_PARALLEL_UPLOADS = 3
MAX_UPLOADS_PER_IP = 2
RECEIVE_TIMEOUT_SECONDS = 600
# A slot is not held by a body that stalls, or that is too slow once the grace time is over.
STALL_SECONDS = 30
RATE_GRACE_SECONDS = 60
MIN_BYTES_PER_SECOND = 16 * 1024
URL_TTL_SECONDS = 300
UPLOAD_STATUSES = ("scheduled", "finalized", "settled")

_COLUMNS = (
    "SELECT id, kind, name, content_type, byte_size, uploaded_by_person_id, created_at, preview "
    "FROM event_files WHERE group_id = :g AND event_id = :e "
)
# Constant parts only, values are bound.
_ONE = text(_COLUMNS + "AND id = :f")  # nosemgrep: avoid-sqlalchemy-text
_LIST = text(  # nosemgrep: avoid-sqlalchemy-text
    _COLUMNS + "AND (CAST(:at AS timestamptz) IS NULL OR created_at < CAST(:at AS timestamptz) "
    "OR (created_at = CAST(:at AS timestamptz) AND id > CAST(:after AS uuid))) "
    "ORDER BY created_at DESC, id LIMIT :n"
)
_KEY = text("SELECT object_key FROM event_files WHERE group_id = :g AND event_id = :e AND id = :f")
_REPLAY = text(
    "SELECT id, upload_sha256 FROM event_files WHERE group_id = :g AND event_id = :e "
    "AND uploaded_by_person_id = :me AND upload_id = :u"
)
_ATTENDS = text(
    "SELECT EXISTS (SELECT 1 FROM event_attendees "
    "WHERE group_id = :g AND event_id = :e AND person_id = :me)"
)
_USAGE = text(
    "SELECT event_count, event_bytes, group_bytes, server_full "
    "FROM app_event_file_usage(:e, CAST(:size AS bigint), CAST(:quota AS bigint))"
)
_ADD = text(
    "SELECT event_file_add(:id, :e, :u, :hash, :kind, :content_type, :name, :size, :key, "
    ":preview, :quota)"
)
_REMOVE = text("SELECT event_file_remove(:e, :f)")
_EXPORT = text(
    "SELECT group_id, event_id, file_id, kind, name, byte_size, created_at "
    "FROM my_event_file_export()"
)


def _full(code: str) -> ApiError:
    return ApiError(409, code)


def _conflict() -> ApiError:
    return ApiError(409, "upload_id_conflict")


def _disposition(name: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(name, safe='')}"


def encode_cursor(created_at: datetime, file_id: uuid.UUID) -> str:
    """Only the sort keys of the last row sent: the next page is filtered by RLS again."""
    raw = f"{created_at.isoformat()}|{file_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        at, _, file_id = raw.decode("ascii").partition("|")
        created_at = datetime.fromisoformat(at)
        if created_at.tzinfo is None or not 2000 <= created_at.year < 9000:
            raise ValueError("not a cursor of this list")
        return created_at, uuid.UUID(file_id)
    except (ValueError, binascii.Error):  # UnicodeError is a ValueError
        raise ApiError(400, "invalid_cursor") from None


class UploadSlots:
    """The uploads this process is receiving: three together, one per user and two per client
    address. Nobody waits."""

    def __init__(self) -> None:
        self.users: dict[uuid.UUID, str] = {}  # user: client address

    @contextmanager
    def take(self, user_id: uuid.UUID, ip: str) -> Iterator[None]:
        # No await between the tests and the add: the event loop makes this atomic.
        if (
            user_id in self.users
            or len(self.users) >= MAX_PARALLEL_UPLOADS
            or list(self.users.values()).count(ip) >= MAX_UPLOADS_PER_IP
        ):
            raise unavailable()
        self.users[user_id] = ip
        try:
            yield
        finally:
            self.users.pop(user_id, None)


class Upload(NamedTuple):
    data: bytes
    name: str | None
    sha256: bytes


async def _paced(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """``chunks`` while they keep coming: 503 after ``STALL_SECONDS`` without one, and, once
    ``RATE_GRACE_SECONDS`` have passed, when the average rate falls below the minimum."""
    loop = asyncio.get_running_loop()
    start = loop.time()
    received = 0
    while True:
        # The moment the average gets too low if nothing more arrives.
        too_slow = start + max(RATE_GRACE_SECONDS, received / MIN_BYTES_PER_SECOND)
        try:
            async with asyncio.timeout_at(min(loop.time() + STALL_SECONDS, too_slow)):
                chunk = await anext(chunks, None)
        except TimeoutError:
            raise unavailable() from None
        if chunk is None:
            return
        received += len(chunk)
        yield chunk


async def receive(request: Request) -> Upload:
    """The body, under the size limit and in a bounded time, in memory only."""
    try:
        async with asyncio.timeout(RECEIVE_TIMEOUT_SECONDS):
            data, name = await read_part(request, MAX_FILE_BYTES, _paced(request.stream()))
    except TimeoutError:
        raise unavailable() from None
    digest = await asyncio.to_thread(hashlib.sha256, data)
    return Upload(data, name, digest.digest())


class EventFileService:
    def __init__(
        self,
        auth: AuthService,
        events: EventService,
        deletes: ObjectDeleteQueue,
        decoder: ImageDecoder,
        server_quota: int,
        notices: PushNotices | None = None,
    ) -> None:
        self.auth = auth
        self.events = events
        self.notices = notices or PushNotices()
        self.store = auth.store
        self.deletes = deletes
        self.decoder = decoder
        self.server_quota = server_quota
        self.slots = UploadSlots()

    # ------------------------------------------------------------------ helpers
    async def _attends(self, event: OpenEvent) -> bool:
        params = {**event.keys, "me": event.roster.me.id}
        return (await event.s.execute(_ATTENDS, params)).scalar_one()

    async def _names(self, s: AsyncSession) -> dict[uuid.UUID, str | None]:
        """Names of the active members; none for who left or deleted the account."""
        rows = await s.execute(text("SELECT person_id, display_name FROM group_member_profiles()"))
        return {row.person_id: row.display_name for row in rows.all()}

    def _payload(
        self, event: OpenEvent, row: Any, names: dict[uuid.UUID, str | None]
    ) -> dict[str, Any]:
        me = event.roster.me.id
        preview = row["preview"]
        return {
            **row,
            "uploaded_by_display_name": names.get(row["uploaded_by_person_id"]),
            "preview": None if preview is None else base64.b64encode(preview).decode(),
            "can_delete": row["uploaded_by_person_id"] == me or event.manages,
        }

    async def _file(self, event: OpenEvent, file_id: uuid.UUID) -> Any:
        result = await event.s.execute(_ONE, {**event.keys, "f": file_id})
        row = result.mappings().first()
        if row is None:
            raise not_found()
        return row

    # ------------------------------------------------------------------ reads
    async def list_files(
        self, member: Membership, event_id: uuid.UUID, limit: int, cursor: str | None
    ) -> tuple[dict[str, Any], str | None]:
        async with self.events.visible_event(member, event_id, write=False) as event:
            at, after = (None, None) if cursor is None else decode_cursor(cursor)
            params = {**event.keys, "at": at, "after": after, "n": limit + 1}
            rows = (await event.s.execute(_LIST, params)).mappings().all()
            params = {"e": event_id, "size": 0, "quota": self.server_quota}
            usage = (await event.s.execute(_USAGE, params)).first()
            if usage is None:  # no longer visible
                raise not_found()
            names = await self._names(event.s)
            files = [self._payload(event, row, names) for row in rows[:limit]]
            can_upload = event.status in UPLOAD_STATUSES and await self._attends(event)
            upload_block, gift_only = None, False
            if can_upload:  # money is reported only when it is the one thing in the way
                reason = await media_gate_reason(event.s, event_id)
                if reason == "locked":  # no longer visible
                    raise not_found()
                if reason == "not_paid":
                    can_upload, upload_block = False, "not_paid"
                else:
                    gift_only = (await media_gift_room(event.s)).only
        next_cursor = None
        if len(rows) > limit:
            next_cursor = encode_cursor(files[-1]["created_at"], files[-1]["id"])
        page = {
            "can_upload": can_upload,
            "upload_block": upload_block,
            "gift_only": gift_only,
            "used_bytes": usage.event_bytes,
            "quota_bytes": MAX_EVENT_BYTES,
            "files": files,
        }
        return page, next_cursor

    async def download(
        self, member: Membership, event_id: uuid.UUID, file_id: uuid.UUID
    ) -> dict[str, Any]:
        await self.auth.limiter.hit(
            "file-download:usr", str(member.user_id), *FILE_DOWNLOAD_PER_USER
        )
        async with self.events.visible_event(member, event_id, write=False) as event:
            row = await self._file(event, file_id)
            result = await event.s.execute(_KEY, {**event.keys, "f": file_id})
            key = own_key(result.scalar_one_or_none(), FILE_PREFIX)
            if key is None:
                raise not_found()
        return {
            # Signed as response headers too: a store that ignores the stored metadata still
            # serves an attachment of a safe type.
            "url": self.store.presigned_get_url(
                key,
                URL_TTL_SECONDS,
                content_disposition=_disposition(row["name"]),
                content_type=row["content_type"],
            ),
            "expires_in": URL_TTL_SECONDS,
            "name": row["name"],
            "content_type": row["content_type"],
            "byte_size": row["byte_size"],
        }

    # ------------------------------------------------------------------ upload
    async def check_upload_rate(self, member: Membership) -> None:
        """Counted before anything else, so replays and refusals count."""
        await self.auth.limiter.hit("file-upload:usr", str(member.user_id), *FILE_UPLOAD_PER_USER)

    async def check_upload(
        self, member: Membership, event_id: uuid.UUID, upload_id: uuid.UUID, declared: int
    ) -> None:
        """Everything that can refuse an upload before its body is read: 404, 403 (not an
        attendee), a replay of a stored ``upload_id`` (nothing more is judged), then for a new
        upload 409 for the status, 403 ``media_not_paid``, 409 ``gift_full`` and the limits.
        ``declared`` is the Content-Length."""
        async with self.events.visible_event(member, event_id, write=False) as event:
            if not await self._attends(event):
                raise ApiError(403, "not_attendee")
            params = {**event.keys, "me": event.roster.me.id, "u": upload_id}
            if (await event.s.execute(_REPLAY, params)).first() is not None:
                return  # judged once its bytes are here
            if event.status not in UPLOAD_STATUSES:
                raise ApiError(409, "not_editable")
            # Money (ADR-0011, "Media rules") after the status and before the limits. `locked`
            # is an event the caller cannot see: the same 404 as any other.
            reason = await media_gate_reason(event.s, event_id)
            if reason == "locked":
                raise not_found()
            if reason == "not_paid":
                raise ApiError(403, "media_not_paid")
            # Whether this file fits is judged by event_file_add: a photo is stored smaller.
            if (await media_gift_room(event.s)).full:
                raise _full("gift_full")
            size = max(declared - MAX_OVERHEAD_BYTES, 1)
            params = {"e": event_id, "size": size, "quota": self.server_quota}
            usage = (await event.s.execute(_USAGE, params)).first()
            if usage is None:
                raise not_found()
        if usage.event_count >= MAX_FILES_PER_EVENT:
            raise limit_reached()
        if usage.event_bytes + size > MAX_EVENT_BYTES:
            raise _full("event_storage_full")
        if usage.group_bytes + size > MAX_GROUP_BYTES:
            raise _full("group_storage_full")
        if usage.server_full:
            raise _full("server_storage_full")

    async def _replayed(
        self, member: Membership, event_id: uuid.UUID, upload_id: uuid.UUID, sha256: bytes
    ) -> dict[str, Any] | None:
        """The stored file of this upload, or None when it is a new one."""
        async with self.events.visible_event(member, event_id, write=False) as event:
            if not await self._attends(event):
                raise ApiError(403, "not_attendee")
            params = {**event.keys, "me": event.roster.me.id, "u": upload_id}
            found = (await event.s.execute(_REPLAY, params)).first()
            if found is None:
                return None
            if found.upload_sha256 != sha256:
                raise _conflict()
            row = await self._file(event, found.id)
            return self._payload(event, row, await self._names(event.s))

    async def add(
        self, member: Membership, event_id: uuid.UUID, upload_id: uuid.UUID, upload: Upload
    ) -> tuple[dict[str, Any], bool]:
        """Call ``check_upload`` first. Returns the file and whether it was stored now."""
        existing = await self._replayed(member, event_id, upload_id, upload.sha256)
        if existing is not None:
            return existing, False
        kind = await asyncio.to_thread(sniff, upload.data)
        if kind is None:
            raise ApiError(400, "unsupported_file")
        data, preview = upload.data, None  # music and documents: byte for byte
        if kind == PHOTO:
            photo = await self.decoder.run(process_photo, upload.data)
            data, preview = photo.data, photo.preview
        name = clean_name(upload.name, kind.extension)
        file_id = uuid.uuid4()
        key = f"{FILE_PREFIX}{uuid.uuid4()}.{kind.extension}"  # not the id of the file
        async with stored_object(
            self.store, self.deletes, key, data, kind.content_type, _disposition(name)
        ):
            async with tenant_session(
                member.user_id, member.group_id, sessionmaker=self.auth.sm
            ) as s:
                try:
                    stored = (
                        await s.execute(
                            _ADD,
                            {
                                "id": file_id,
                                "e": event_id,
                                "u": upload_id,
                                "hash": upload.sha256,
                                "kind": kind.kind,
                                "content_type": kind.content_type,
                                "name": name,
                                "size": len(data),
                                "key": key,
                                "preview": preview,
                                "quota": self.server_quota,
                            },
                        )
                    ).scalar_one()
                except DBAPIError as exc:
                    known = named_check_violation(exc)
                    if known is None:
                        raise
                    # A refusal by name rolled back: the object is certainly unused.
                    raise ApiError(*known) from None
                if stored == file_id:  # not for a replay
                    await self.notices.event_file(s, file_id)
        created = stored == file_id
        if not created:  # the same upload was committed meanwhile
            await self.deletes.abandon(key, certainly_unused=True)
        async with self.events.visible_event(member, event_id, write=False) as event:
            row = await self._file(event, stored)
            payload = self._payload(event, row, await self._names(event.s))
        if created:
            logger.info("event file added")
        return payload, created

    # ------------------------------------------------------------------ delete
    async def remove(self, member: Membership, event_id: uuid.UUID, file_id: uuid.UUID) -> None:
        """No rate limit ever refuses it. The database judges everything."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            key = (await s.execute(_REMOVE, {"e": event_id, "f": file_id})).scalar_one()
        logger.info("event file removed")
        # After the commit that queued it.
        if own_key(key, FILE_PREFIX) is not None:
            await self.deletes.discard(key)


async def export_files(s: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    """The caller's own files, without their content, in the caller's ``user_session``."""
    rows = (await s.execute(_EXPORT)).mappings().all()
    return {"files_uploaded": [dict(r) for r in rows]}
