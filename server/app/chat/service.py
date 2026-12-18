"""Chat use cases (ADR-0010). All SQL is constant text with bound parameters.

Every use case is one transaction bound to the caller and the tenant (``ChatIdentity``), and
the same sequence: the 404 of visibility (the kind's ``ChatAccess``), the rate limit, the input
rules, then one call of a database function, which repeats the access and the ownership rules
on its own. After the commit the service hands the changes to the ``ChatPublisher``. Nothing
here logs a body, a name or an id.
"""

import json
import logging
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text

from app.chat.errors import not_found
from app.chat.publisher import Change, ChatPublisher, ConversationRef, NullPublisher
from app.chat.schemas import ChatEditIn, ChatSendIn
from app.chat.seams import ChatAccess, ChatCaller, ChatIdentity, RateLimits
from app.chat.validation import MentionIn, clean_body, clean_reaction, map_mentions

logger = logging.getLogger("opendong.chat")

# (bucket name, limit, window in seconds); ADR-0010, "Rate limits".
SEND_LIMIT = ("chat-send", 30, 60)
WRITE_LIMIT = ("chat-write", 60, 60)  # edit, delete, hide, react, unreact, pin, unpin
READ_MARK_LIMIT = ("chat-read", 120, 60)
GET_LIMIT = ("chat-get", 240, 60)  # state, messages, changes, members
LIST_LIMIT = ("chat-list", 60, 60)

_STATE = text(
    "SELECT rev, last_seq, my_read_seq, others_read_seq, unread, can_post, can_moderate, "
    "read_only_reason, pin FROM chat_state(:k, :s)"
)
_HISTORY = text("SELECT rev, has_more, messages FROM chat_history(:k, :s, :before, :limit)")
_CHANGES = text(
    "SELECT rev, next_rev, has_more, my_read_seq, others_read_seq, changes "
    "FROM chat_changes(:k, :s, :after, :limit)"
)
_MEMBERS = text("SELECT user_id, name, can_post FROM chat_members(:k, :s)")
_SUMMARIES = text(
    "SELECT kind, subject_id, rev, last_seq, unread, last_message FROM chat_summaries()"
)
_MESSAGE = text("SELECT message FROM chat_message(:k, :s, :m)")
_SEND = text(
    "SELECT message_id, created, rev FROM chat_send("
    ":k, :s, :client, :body, :reply, CAST(CAST(:mentions AS text) AS jsonb))"
)
_EDIT = text(
    "SELECT rev, type, message_id FROM chat_edit("
    ":k, :s, :m, :body, CAST(CAST(:mentions AS text) AS jsonb))"
)
_DELETE = text("SELECT rev, type, message_id FROM chat_delete(:k, :s, :m)")
_HIDE = text("SELECT rev, type, message_id FROM chat_hide(:k, :s, :m)")
_REACT = text("SELECT rev, type, message_id FROM chat_react(:k, :s, :m, :reaction, :add)")
_PIN = text("SELECT rev, type, message_id FROM chat_pin(:k, :s, :m)")
_MARK_READ = text("SELECT chat_mark_read(:k, :s, :seq)")


def _json(value: Any) -> Any:
    """jsonb arrives as text or already decoded, depending on the driver setup."""
    if isinstance(value, str | bytes | bytearray):
        return json.loads(value)
    return value


def _changes(rows: Sequence[Any]) -> list[Change]:
    return [Change(row.rev, row.type, row.message_id) for row in rows]


class ChatService:
    def __init__(
        self,
        identity: ChatIdentity,
        access: Mapping[str, ChatAccess],
        limits: RateLimits,
        publisher: ChatPublisher | None = None,
    ) -> None:
        self.identity = identity
        self.access = dict(access)
        self.limits = limits
        self.publisher: ChatPublisher = publisher or NullPublisher()

    # ------------------------------------------------------------------ helpers
    @asynccontextmanager
    async def _open(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        limit: tuple[str, int, int],
    ) -> AsyncIterator[Any]:
        """The transaction of one conversation: 404 unless the caller is a member who can read,
        then the rate limit (counted after visibility)."""
        adapter = self.access.get(kind)
        if adapter is None:
            raise not_found()
        async with self.identity.tenant_session(caller.user_id, group_id) as s:
            if not await adapter.can_read(s, subject_id):
                raise not_found()
            name, count, window = limit
            await self.limits.hit(
                name, f"{caller.user_id}:{group_id}:{kind}:{subject_id}", count, window
            )
            yield s

    async def _publish(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        changes: list[Change],
    ) -> None:
        """After the commit. A failed publish never fails the request; clients find the change
        through a later rev or the next ping."""
        if not changes:
            return
        try:
            await self.publisher.publish(
                ConversationRef(group_id, kind, subject_id), changes, caller.user_id
            )
        except Exception as exc:
            logger.warning("chat publish failed (%s)", type(exc).__name__)

    async def sessions_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        """For the host to call after the commit of whatever revoked these sessions."""
        try:
            await self.publisher.sessions_revoked(user_id, session_ids)
        except Exception as exc:
            logger.warning("chat revocation publish failed (%s)", type(exc).__name__)

    async def _message(
        self, s: Any, kind: str, subject_id: uuid.UUID, message_id: uuid.UUID
    ) -> dict:
        row = (await s.execute(_MESSAGE, {"k": kind, "s": subject_id, "m": message_id})).first()
        if row is None:
            raise not_found()
        return _json(row.message)

    async def _state(self, s: Any, kind: str, subject_id: uuid.UUID) -> dict:
        row = (await s.execute(_STATE, {"k": kind, "s": subject_id})).mappings().first()
        if row is None:
            raise not_found()
        state = dict(row)
        state["pin"] = _json(state["pin"])
        state.update(kind=kind, subject_id=subject_id, reaction_set=1)
        return state

    # ------------------------------------------------------------------ reads
    async def list_chats(self, caller: ChatCaller, group_id: uuid.UUID) -> list[dict]:
        async with self.identity.tenant_session(caller.user_id, group_id) as s:
            await self.limits.hit(LIST_LIMIT[0], str(caller.user_id), LIST_LIMIT[1], LIST_LIMIT[2])
            rows = (await s.execute(_SUMMARIES)).mappings().all()
        return [{**row, "last_message": _json(row["last_message"])} for row in rows]

    async def get_state(
        self, caller: ChatCaller, group_id: uuid.UUID, kind: str, subject_id: uuid.UUID
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, GET_LIMIT) as s:
            return await self._state(s, kind, subject_id)

    async def list_messages(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        before_seq: int | None,
        limit: int,
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, GET_LIMIT) as s:
            row = (
                await s.execute(
                    _HISTORY, {"k": kind, "s": subject_id, "before": before_seq, "limit": limit}
                )
            ).first()
        if row is None:
            raise not_found()
        return {"messages": _json(row.messages), "has_more": row.has_more, "rev": row.rev}

    async def list_changes(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        after: int,
        limit: int,
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, GET_LIMIT) as s:
            row = (
                (
                    await s.execute(
                        _CHANGES, {"k": kind, "s": subject_id, "after": after, "limit": limit}
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise not_found()
        return {**row, "changes": _json(row["changes"])}

    async def list_members(
        self, caller: ChatCaller, group_id: uuid.UUID, kind: str, subject_id: uuid.UUID
    ) -> list[dict]:
        async with self._open(caller, group_id, kind, subject_id, GET_LIMIT) as s:
            rows = (await s.execute(_MEMBERS, {"k": kind, "s": subject_id})).mappings().all()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ writes
    async def send(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        body: ChatSendIn,
    ) -> tuple[dict, bool]:
        """The stored message and whether this call created it (201), else a replay (200)."""
        async with self._open(caller, group_id, kind, subject_id, SEND_LIMIT) as s:
            stored = clean_body(body.body)
            mentions = map_mentions(body.body, _mentions(body.mentions))
            # Before the posting right is checked, in this transaction (ADR-0011).
            await self.access[kind].before_post(s, subject_id)
            row = (
                await s.execute(
                    _SEND,
                    {
                        "k": kind,
                        "s": subject_id,
                        "client": body.client_msg_id,
                        "body": stored,
                        "reply": body.reply_to_id,
                        "mentions": json.dumps(mentions),
                    },
                )
            ).one()
            if row.created:
                await self.access[kind].after_post(s, subject_id, row.message_id)
            message = await self._message(s, kind, subject_id, row.message_id)
        if row.created:
            await self._publish(
                caller, group_id, kind, subject_id, [Change(row.rev, "message", row.message_id)]
            )
        return message, bool(row.created)

    async def edit(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        message_id: uuid.UUID,
        body: ChatEditIn,
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, WRITE_LIMIT) as s:
            stored = clean_body(body.body)
            mentions = map_mentions(body.body, _mentions(body.mentions))
            rows = (
                await s.execute(
                    _EDIT,
                    {
                        "k": kind,
                        "s": subject_id,
                        "m": message_id,
                        "body": stored,
                        "mentions": json.dumps(mentions),
                    },
                )
            ).all()
            message = await self._message(s, kind, subject_id, message_id)
        await self._publish(caller, group_id, kind, subject_id, _changes(rows))
        return message

    async def delete(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        message_id: uuid.UUID,
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, WRITE_LIMIT) as s:
            rows = (await s.execute(_DELETE, {"k": kind, "s": subject_id, "m": message_id})).all()
            message = await self._message(s, kind, subject_id, message_id)
        await self._publish(caller, group_id, kind, subject_id, _changes(rows))
        return message

    async def hide(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        message_id: uuid.UUID,
    ) -> None:
        async with self._open(caller, group_id, kind, subject_id, WRITE_LIMIT) as s:
            rows = (await s.execute(_HIDE, {"k": kind, "s": subject_id, "m": message_id})).all()
        await self._publish(caller, group_id, kind, subject_id, _changes(rows))

    async def react(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        message_id: uuid.UUID,
        reaction: str,
        *,
        add: bool,
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, WRITE_LIMIT) as s:
            key = clean_reaction(reaction)
            rows = (
                await s.execute(
                    _REACT,
                    {"k": kind, "s": subject_id, "m": message_id, "reaction": key, "add": add},
                )
            ).all()
            message = await self._message(s, kind, subject_id, message_id)
        await self._publish(caller, group_id, kind, subject_id, _changes(rows))
        return message

    async def pin(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        message_id: uuid.UUID | None,
    ) -> dict:
        """Pin a message, or remove the pin with ``None``. Answers the new state."""
        async with self._open(caller, group_id, kind, subject_id, WRITE_LIMIT) as s:
            rows = (await s.execute(_PIN, {"k": kind, "s": subject_id, "m": message_id})).all()
            state = await self._state(s, kind, subject_id)
        await self._publish(caller, group_id, kind, subject_id, _changes(rows))
        return state

    async def mark_read(
        self,
        caller: ChatCaller,
        group_id: uuid.UUID,
        kind: str,
        subject_id: uuid.UUID,
        last_read_seq: int,
    ) -> dict:
        async with self._open(caller, group_id, kind, subject_id, READ_MARK_LIMIT) as s:
            grew = (
                await s.execute(_MARK_READ, {"k": kind, "s": subject_id, "seq": last_read_seq})
            ).scalar_one()
            state = await self._state(s, kind, subject_id)
        if grew:
            await self._publish(caller, group_id, kind, subject_id, [Change(None, "read", None)])
        return {
            "my_read_seq": state["my_read_seq"],
            "others_read_seq": state["others_read_seq"],
            "unread": state["unread"],
        }


def _mentions(items: Sequence[Any]) -> list[MentionIn]:
    return [MentionIn(m.user_id, m.offset, m.length) for m in items]
