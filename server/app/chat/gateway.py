"""The realtime gateway of the chat module (contract/chat-ws.md, ADR-0010 "Realtime").

One ``ChatGateway`` per API process. It owns the sockets, one Redis PubSub for the whole process
and a pump task that reads it. Sockets never touch each other: the pump only puts text on the
outbound queue of a socket, and a writer task per socket does the sending, so a slow client
cannot hold up the others (it is closed with 1013 past 1 MiB of unsent data).

Rules that hold everywhere in this file:
- A frame is built for ONE recipient (``wire.change_frame`` and friends), never forwarded.
- Access comes from the module's own functions through ``ChatIdentity.tenant_session``, the same
  rules as the HTTP routes, on every subscribe and on every re-check.
- Nothing is logged but the class name of an error: no ids, no frames, no channel names.
"""

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import re
import secrets
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text

from app.chat import wire
from app.chat.errors import ChatError
from app.chat.seams import ChatAccess, ChatCaller, ChatIdentity

logger = logging.getLogger("opendong.chat.ws")

_HEAD = text(
    "SELECT rev, my_read_seq, others_read_seq, can_post, can_moderate, read_only_reason "
    "FROM chat_state(:k, :s)"
)
_TICKET_RE = re.compile(r"^odw1_[A-Za-z0-9_-]{43}$")
_CLIENT_TYPES = frozenset({"auth", "sub", "unsub", "typing", "pong"})
_REDIS_ERRORS = (RedisError, OSError, TimeoutError)
SUBSCRIBE_CONFIRM_SECONDS = 2.0


class BadFrame(Exception):
    def __init__(self, code: int = wire.CLOSE_BAD_FRAME) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Sub:
    """What the last access check of one subscription saw."""

    can_post: bool
    can_moderate: bool = False
    rev: int = 0
    my_read_seq: int = 0
    others_read_seq: int = 0
    read_only_reason: str | None = None


@dataclass(eq=False)
class Sock:
    ws: WebSocket
    user_id: uuid.UUID
    session_id: uuid.UUID
    socket_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    subs: dict[wire.ConvKey, Sub] = field(default_factory=dict)
    channels: set[str] = field(default_factory=set)
    out: asyncio.Queue[tuple[str, int]] = field(default_factory=asyncio.Queue)
    queued: int = 0
    close_code: int | None = None
    done: asyncio.Event = field(default_factory=asyncio.Event)
    stamps: deque[float] = field(default_factory=deque)
    registered: bool = False

    @property
    def user(self) -> str:
        return str(self.user_id)

    @property
    def session(self) -> str:
        return str(self.session_id)

    def close(self, code: int | None) -> None:
        """Ask for the socket to end. Anything not sent yet is dropped: after a revocation
        nothing more goes out on it."""
        if self.done.is_set():
            return
        self.close_code = code
        self.done.set()

    def send(self, frame: str) -> None:
        if self.done.is_set():
            return
        size = len(frame.encode())
        if self.queued + size > wire.MAX_QUEUED_BYTES:
            self.close(wire.CLOSE_BUSY)
            return
        self.queued += size
        self.out.put_nowait((frame, size))


class ChatGateway:
    def __init__(
        self,
        redis: Redis,
        identity: ChatIdentity,
        access: dict[str, ChatAccess],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.redis = redis
        self.identity = identity
        self.access = dict(access)
        self.clock = clock
        # Instance values so a test can shorten them; production keeps the contract's.
        self.ping_seconds: float = wire.PING_SECONDS
        self.auth_timeout: float = wire.AUTH_TIMEOUT_SECONDS
        self.idle_timeout: float = wire.IDLE_TIMEOUT_SECONDS
        self.frame_limit: tuple[int, float] = wire.FRAME_LIMIT
        self.max_unauthenticated: int = wire.MAX_UNAUTHENTICATED
        self.max_sockets_per_user: int = wire.MAX_SOCKETS_PER_USER
        self.reconnect_delay: float = 1.0
        self._socks: set[Sock] = set()
        self._unauthenticated = 0
        # The PubSub of this process and the sockets of each channel.
        self._pubsub: Any = None
        self._channels: dict[str, set[Sock]] = {}
        self._active: set[str] = set()
        self._confirm: dict[str, asyncio.Future[None]] = {}
        self._lock = asyncio.Lock()
        self._has_channels = asyncio.Event()
        self._reconnected = False
        self._armed = False
        self._probe: Any = None
        self._pump_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._pump_task = asyncio.create_task(self._pump(), name="chat-gateway-pump")

    async def stop(self) -> None:
        """Close every socket with 1012 (clients reconnect and catch up), then stop the pump."""
        for sock in list(self._socks):
            sock.close(wire.CLOSE_RESTART)
        for _ in range(50):  # the socket tasks tear themselves down
            if not self._socks:
                break
            await asyncio.sleep(0.02)
        if self._pump_task is not None:
            self._pump_task.cancel()
            await asyncio.wait([self._pump_task])
            self._pump_task = None
        pubsub, self._pubsub = self._pubsub, None
        if pubsub is not None:
            with contextlib.suppress(Exception):
                await pubsub.aclose()

    # ------------------------------------------------------------------ tickets
    async def issue_ticket(self, caller: ChatCaller) -> str:
        """A single-use ticket: 32 random bytes, only the SHA-256 of the ticket text is stored
        (with the user and the session) for 30 seconds."""
        raw = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
        ticket = wire.TICKET_PREFIX + raw
        try:
            await self.redis.set(
                _ticket_key(ticket),
                f"{caller.user_id}:{caller.session_id}",
                ex=wire.TICKET_TTL_SECONDS,
            )
        except _REDIS_ERRORS:
            raise ChatError(503, "unavailable") from None
        return ticket

    # ------------------------------------------------------------------ one socket
    async def serve(self, ws: WebSocket) -> None:
        # Every refusal before ``auth`` is a close code, so the handshake is accepted first
        # (closing before it would be an HTTP 403).
        await ws.accept()
        if self._unauthenticated >= self.max_unauthenticated:
            await _shut(ws, wire.CLOSE_BUSY)
            return
        self._unauthenticated += 1
        try:
            sock = await self._authenticate(ws)
        finally:
            self._unauthenticated -= 1
        if sock is None:
            return
        tasks = [
            asyncio.create_task(self._write_loop(sock)),
            asyncio.create_task(self._read_loop(sock)),
            asyncio.create_task(self._recheck_loop(sock)),
        ]
        finished = asyncio.create_task(sock.done.wait())
        try:
            sock.send(wire.encode({"t": "ready", "ping_seconds": self.ping_seconds}))
            # Ends when the socket is closed, or when any of its tasks ends by itself (a bug):
            # a socket must never stay open without a reader.
            await asyncio.wait([finished, *tasks], return_when=asyncio.FIRST_COMPLETED)
            sock.close(wire.CLOSE_BUSY)
        finally:
            for task in [finished, *tasks]:
                task.cancel()
            await asyncio.gather(finished, *tasks, return_exceptions=True)
            await self._teardown(sock)

    async def _authenticate(self, ws: WebSocket) -> Sock | None:
        try:
            async with asyncio.timeout(self.auth_timeout):
                message = await ws.receive()
        except TimeoutError:
            await _shut(ws, wire.CLOSE_UNAUTHENTICATED)
            return None
        if message["type"] != "websocket.receive":
            return None
        try:
            frame = _parse(message)
        except BadFrame as bad:
            await _shut(ws, bad.code)
            return None
        if frame["t"] != "auth":
            known = frame["t"] in _CLIENT_TYPES
            await _shut(ws, wire.CLOSE_UNAUTHENTICATED if known else wire.CLOSE_BAD_FRAME)
            return None
        ticket = frame.get("ticket")
        if not isinstance(ticket, str):
            await _shut(ws, wire.CLOSE_BAD_FRAME)
            return None
        if not _TICKET_RE.match(ticket):
            await _shut(ws, wire.CLOSE_UNAUTHENTICATED)
            return None
        try:
            stored = await self.redis.getdel(_ticket_key(ticket))  # works once
        except _REDIS_ERRORS:
            await _shut(ws, wire.CLOSE_BUSY)
            return None
        try:
            user_text, _, session_text = str(stored).partition(":")
            sock = Sock(ws, uuid.UUID(user_text), uuid.UUID(session_text))
        except ValueError:  # also a missing ticket
            await _shut(ws, wire.CLOSE_UNAUTHENTICATED)
            return None
        self._socks.add(sock)
        try:
            code = await self._admit(sock)
        except BaseException:  # cancelled while the server shuts down
            sock.close(None)
            await self._teardown(sock)
            raise
        if code is not None:
            sock.close(code)
            await self._teardown(sock)
            return None
        return sock

    async def _admit(self, sock: Sock) -> int | None:
        """The part of ``auth`` after the ticket: subscribe the user's channel FIRST, then check
        the session, so a revocation cannot fall between. Returns a close code, or ``None``."""
        try:
            await self._join(sock, wire.user_channel(sock.user))
            if not await self.identity.session_active(ChatCaller(sock.user_id, sock.session_id)):
                return wire.CLOSE_UNAUTHENTICATED
            await self._register(sock)
        except _REDIS_ERRORS:
            return wire.CLOSE_BUSY
        except Exception as exc:
            logger.warning("chat auth failed (%s)", type(exc).__name__)
            return wire.CLOSE_BUSY
        return None

    async def _teardown(self, sock: Sock) -> None:
        self._socks.discard(sock)
        if sock.close_code is not None:
            with contextlib.suppress(Exception):
                await sock.ws.close(sock.close_code)
        for channel in list(sock.channels):
            await self._leave(sock, channel)
        if sock.registered:
            with contextlib.suppress(*_REDIS_ERRORS):
                await self.redis.zrem(_registry_key(sock.user), sock.socket_id)
                await self.redis.delete(_beat_key(sock.socket_id))

    async def _write_loop(self, sock: Sock) -> None:
        while True:
            frame, size = await sock.out.get()
            sock.queued -= size
            if sock.done.is_set():
                return
            try:
                await sock.ws.send_text(frame)
            except Exception:  # the client is gone
                sock.close(None)
                return

    # ------------------------------------------------------------------ the five sockets
    async def _register(self, sock: Sock) -> None:
        """At most N open sockets per user across all processes: a sorted set of socket ids by
        connection time, each alive while its own key is. The oldest beyond the limit is told to
        close (4409) over the user's channel."""
        key = _registry_key(sock.user)
        now_ms = int(time.time() * 1000)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zadd(key, {sock.socket_id: now_ms})
            pipe.set(_beat_key(sock.socket_id), "1", ex=self._beat_ttl())
            pipe.expire(key, 24 * 3600)
            await pipe.execute()
        sock.registered = True
        members = [str(m) for m in await self.redis.zrange(key, 0, -1)]
        alive = []
        for member in members:
            if member == sock.socket_id or await self.redis.exists(_beat_key(member)):
                alive.append(member)
            else:
                await self.redis.zrem(key, member)
        excess = [m for m in alive[: -self.max_sockets_per_user] if m != sock.socket_id]
        if excess:
            await self.redis.zrem(key, *excess)
            await self.redis.publish(
                wire.user_channel(sock.user), wire.encode({"replaced_socket_ids": excess})
            )

    def _beat_ttl(self) -> int:
        return max(90, int(self.ping_seconds * 3))

    async def _beat(self, sock: Sock) -> None:
        with contextlib.suppress(*_REDIS_ERRORS):
            await self.redis.set(_beat_key(sock.socket_id), "1", ex=self._beat_ttl())
            # A socket that stays open for longer than the registry TTL must keep counting.
            await self.redis.expire(_registry_key(sock.user), 24 * 3600)

    # ------------------------------------------------------------------ reading frames
    def _within_rate(self, sock: Sock, now: float) -> bool:
        limit, window = self.frame_limit
        stamps = sock.stamps
        while stamps and now - stamps[0] > window:
            stamps.popleft()
        stamps.append(now)
        return len(stamps) <= limit

    async def _read_loop(self, sock: Sock) -> None:
        ws = sock.ws
        while True:
            try:
                async with asyncio.timeout(self.idle_timeout):
                    message = await ws.receive()
            except TimeoutError:  # sent nothing for the idle time, not even a pong
                sock.close(wire.CLOSE_NORMAL)
                return
            if message["type"] != "websocket.receive":
                sock.close(None)
                return
            if not self._within_rate(sock, self.clock()):
                sock.close(wire.CLOSE_TOO_MANY_FRAMES)
                return
            try:
                frame = _parse(message)
                await self._dispatch(sock, frame)
            except BadFrame as bad:
                sock.close(bad.code)
                return
            except Exception as exc:  # a bug in a handler closes this socket, never hangs it
                logger.warning("chat frame handling failed (%s)", type(exc).__name__)
                sock.close(wire.CLOSE_BUSY)
                return

    async def _dispatch(self, sock: Sock, frame: dict[str, Any]) -> None:
        kind = frame["t"]
        if kind == "pong":
            return
        if kind == "sub":
            await self._sub(sock, _frame_id(frame), _conv(frame))
        elif kind == "unsub":
            await self._unsub(sock, _frame_id(frame), _conv(frame))
        elif kind == "typing":
            await self._typing(sock, _conv(frame))
        else:  # auth again
            raise BadFrame

    def _error(self, sock: Sock, frame_id: str | None, code: str) -> None:
        sock.send(wire.encode({"t": "error", "id": frame_id, "code": code}))

    async def _sub(self, sock: Sock, frame_id: str, key: wire.ConvKey) -> None:
        if key not in sock.subs and len(sock.subs) >= wire.MAX_SUBSCRIPTIONS:
            self._error(sock, frame_id, "limit_reached")
            return
        adapter = self.access.get(key[1])
        if adapter is None:
            self._error(sock, frame_id, "not_found")
            return
        group, subject = uuid.UUID(key[0]), uuid.UUID(key[2])
        fresh = key not in sock.subs
        try:
            # The module's own access function, on every subscribe.
            async with self.identity.tenant_session(sock.user_id, group) as s:
                readable = await adapter.can_read(s, subject)
            if readable:
                # Registered BEFORE the head is read, so nothing falls between.
                await self._join(sock, wire.conv_channel(key))
                head = await self._head(sock, key)
            else:
                head = None
        except ChatError:  # not a member of the group
            head = None
        except Exception as exc:
            logger.warning("chat subscribe failed (%s)", type(exc).__name__)
            if (
                fresh
            ):  # joined before the head read: do not stay on a channel without a subscription
                await self._leave(sock, wire.conv_channel(key))
            self._error(sock, frame_id, "unavailable")
            return
        if head is None:
            sock.subs.pop(key, None)
            await self._leave(sock, wire.conv_channel(key))
            self._error(sock, frame_id, "not_found")
            return
        sock.subs[key] = head
        sock.send(
            wire.encode(
                {
                    "t": "ack",
                    "id": frame_id,
                    "op": "sub",
                    **wire.conv_fields(key),
                    **_sub_json(head),
                }
            )
        )

    async def _unsub(self, sock: Sock, frame_id: str, key: wire.ConvKey) -> None:
        sock.subs.pop(key, None)
        await self._leave(sock, wire.conv_channel(key))
        sock.send(wire.encode({"t": "ack", "id": frame_id, "op": "unsub"}))

    async def _head(self, sock: Sock, key: wire.ConvKey) -> Sub | None:
        async with self.identity.tenant_session(sock.user_id, uuid.UUID(key[0])) as s:
            return await _read_head(s, key)

    async def _typing(self, sock: Sock, key: wire.ConvKey) -> None:
        sub = sock.subs.get(key)
        if sub is None:
            self._error(sock, None, "not_found")
            return
        if not sub.can_post:
            self._error(sock, None, "chat_read_only")
            return
        name = wire.typing_key(key, sock.user)
        try:
            # While more than 2 s of the 5 s remain, a repeat is dropped silently.
            if await self.redis.pttl(name) > wire.TYPING_REPEAT_DROP_MS:
                return
            await self.redis.set(name, "1", ex=wire.TYPING_TTL_SECONDS)
            await self.redis.publish(
                wire.conv_channel(key), wire.encode(wire.typing_envelope(sock.user))
            )
        except _REDIS_ERRORS:
            self._error(sock, None, "unavailable")

    # ------------------------------------------------------------------ access while connected
    async def _recheck_loop(self, sock: Sock) -> None:
        while True:
            await asyncio.sleep(self.ping_seconds)
            await self._check(sock)

    async def _check(self, sock: Sock) -> None:
        """Session, user and every subscription again, then the ``ping`` that lists them."""
        await self._beat(sock)
        by_group: dict[str, list[wire.ConvKey]] = {}
        for key in list(sock.subs):
            by_group.setdefault(key[0], []).append(key)
        try:
            if not await self.identity.session_active(ChatCaller(sock.user_id, sock.session_id)):
                sock.close(wire.CLOSE_UNAUTHENTICATED)
                return
            listed: list[dict[str, Any]] = []
            for group, keys in by_group.items():
                async with self.identity.tenant_session(sock.user_id, uuid.UUID(group)) as s:
                    for key in keys:
                        head = await _read_head(s, key)
                        if head is None:
                            sock.close(wire.CLOSE_ACCESS_LOST)
                            return
                        if key in sock.subs:  # not unsubscribed while we were asking
                            sock.subs[key] = head
                        listed.append({**wire.conv_fields(key), **_sub_json(head)})
        except ChatError:  # no longer a member of a group
            sock.close(wire.CLOSE_ACCESS_LOST)
            return
        except Exception as exc:  # the database is down: try again at the next tick
            logger.warning("chat access check failed (%s)", type(exc).__name__)
            return
        sock.send(wire.encode({"t": "ping", "conversations": listed}))

    # ------------------------------------------------------------------ PubSub
    async def _join(self, sock: Sock, channel: str) -> None:
        """Put the socket on the channel and return once Redis confirms the subscription."""
        async with self._lock:
            if channel in sock.channels:
                return
            self._channels.setdefault(channel, set()).add(sock)
            sock.channels.add(channel)
            try:
                await self._ensure_subscribed(channel)
            except BaseException:
                self._drop(sock, channel)
                raise

    async def _ensure_subscribed(self, channel: str) -> None:
        if channel in self._active:
            return
        if self._pubsub is None:
            self._pubsub = self.redis.pubsub()
            self._watch_reconnects(self._pubsub)
        loop = asyncio.get_running_loop()
        confirmed: asyncio.Future[None] = loop.create_future()
        self._confirm[channel] = confirmed
        try:
            await self._pubsub.subscribe(channel)
            self._armed = True
            self._has_channels.set()
            await asyncio.wait_for(confirmed, SUBSCRIBE_CONFIRM_SECONDS)
        except BaseException:
            self._confirm.pop(channel, None)
            raise

    def _drop(self, sock: Sock, channel: str) -> None:
        sock.channels.discard(channel)
        members = self._channels.get(channel)
        if members is not None:
            members.discard(sock)
            if not members:
                del self._channels[channel]

    async def _leave(self, sock: Sock, channel: str) -> None:
        async with self._lock:
            members = self._channels.get(channel)
            if members is None or sock not in members:
                sock.channels.discard(channel)
                return
            self._drop(sock, channel)
            if channel in self._channels:  # others remain
                return
            self._active.discard(channel)
            if not self._channels:
                self._has_channels.clear()
            if self._pubsub is not None:
                with contextlib.suppress(*_REDIS_ERRORS):
                    await self._pubsub.unsubscribe(channel)

    def _watch_reconnects(self, pubsub: Any) -> None:
        """redis-py can reconnect and subscribe again by itself; messages sent in between are
        lost, so a second connect closes the sockets like a lost connection does."""
        original = getattr(pubsub, "on_connect", None)
        if original is None:
            return

        gateway = self

        class _Probe:
            # redis-py keeps connect callbacks as weak *bound methods*, so this must be a method of
            # an object that stays alive as long as the pubsub (kept on the gateway below).
            async def on_connect(self, connection: Any) -> Any:
                # Armed once the first subscribe has returned: whatever connects after that is a
                # reconnect, whether or not redis-py ran the callback for the first connection.
                if gateway._armed:
                    gateway._reconnected = True
                return await original(connection)

        self._probe = _Probe()
        pubsub.on_connect = self._probe.on_connect

    async def _pump(self) -> None:
        while True:
            try:
                await self._has_channels.wait()
                pubsub = self._pubsub
                if pubsub is None:
                    await asyncio.sleep(0.05)
                    continue
                message = await pubsub.get_message(timeout=1.0)
                if self._reconnected:
                    raise ConnectionError("pubsub reconnected")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("chat pubsub lost (%s)", type(exc).__name__)
                await self._lost()
                continue
            if message is not None:
                try:
                    self._handle(message)
                except Exception as exc:  # one bad message must not stop the pump
                    logger.warning("chat pubsub message dropped (%s)", type(exc).__name__)
            await asyncio.sleep(0)

    async def _lost(self) -> None:
        """The connection is gone: every local socket closes with 1012 so its client catches up,
        and the next subscriber starts a new PubSub."""
        for sock in list(self._socks):
            sock.close(wire.CLOSE_RESTART)
        error = ConnectionError("pubsub lost")
        for future in self._confirm.values():  # before the lock: a join may hold it, waiting
            if not future.done():
                future.set_exception(error)
                future.exception()  # marked as retrieved
        self._confirm.clear()
        async with self._lock:
            self._channels.clear()
            self._active.clear()
            self._has_channels.clear()
            self._reconnected = False
            self._armed = False
            pubsub, self._pubsub = self._pubsub, None
            if pubsub is not None:
                with contextlib.suppress(Exception):
                    await pubsub.aclose()
        await asyncio.sleep(self.reconnect_delay)

    def _handle(self, message: dict[str, Any]) -> None:
        kind = _text(message.get("type"))
        channel = _text(message.get("channel"))
        if kind == "subscribe":
            self._active.add(channel)
            future = self._confirm.pop(channel, None)
            if future is not None and not future.done():
                future.set_result(None)
            return
        if kind != "message":
            return
        members = self._channels.get(channel)
        if not members:
            return
        data = json.loads(_text(message.get("data")))
        if channel.startswith(wire.USER_PREFIX):
            self._on_user(members, data)
        elif channel.startswith(wire.CONV_PREFIX):
            group, kind_name, subject = channel[len(wire.CONV_PREFIX) :].split(":", 2)
            self._on_conversation((group, kind_name, subject), members, data)

    def _on_user(self, members: set[Sock], data: dict[str, Any]) -> None:
        revoked = set(data.get("revoked_session_ids") or ())
        replaced = set(data.get("replaced_socket_ids") or ())
        for sock in list(members):
            if sock.session in revoked:
                sock.close(wire.CLOSE_UNAUTHENTICATED)
            elif sock.socket_id in replaced:
                sock.close(wire.CLOSE_REPLACED)

    def _on_conversation(
        self, key: wire.ConvKey, members: set[Sock], envelope: dict[str, Any]
    ) -> None:
        kind = envelope.get("type")
        if kind == "typing":
            frame = wire.typing_frame(key, envelope["user_id"])
            for sock in list(members):
                if sock.user != envelope["user_id"]:  # never back to the typing user
                    sock.send(frame)
            return
        build = (
            wire.change_frame if kind == "change" else wire.read_frame if kind == "read" else None
        )
        if build is None:
            return
        frames: dict[str, str | None] = {}
        for sock in list(members):
            if sock.user not in frames:
                frames[sock.user] = build(sock.user, key, envelope)
            frame = frames[sock.user]
            if frame is not None:
                sock.send(frame)


# ---------------------------------------------------------------------- helpers
def _ticket_key(ticket: str) -> str:
    return "od:chat:ticket:" + hashlib.sha256(ticket.encode()).hexdigest()


def _registry_key(user: str) -> str:
    return f"od:chat:socks:{user}"


def _beat_key(socket_id: str) -> str:
    return f"od:chat:sock:{socket_id}"


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes | bytearray) else str(value)


async def _shut(ws: WebSocket, code: int) -> None:
    with contextlib.suppress(Exception):
        await ws.close(code)


def _parse(message: dict[str, Any]) -> dict[str, Any]:
    """One client frame: a text message of at most 4096 bytes, a JSON object with a string ``t``
    that this protocol knows. Anything else is a bad frame (4400); too large is 1009."""
    body = message.get("text")
    if body is None:  # binary
        raise BadFrame
    if len(body.encode()) > wire.MAX_CLIENT_FRAME_BYTES:
        raise BadFrame(wire.CLOSE_TOO_BIG)
    try:
        frame = json.loads(body)
    except (ValueError, RecursionError):  # deeply nested brackets
        raise BadFrame from None
    if not isinstance(frame, dict):
        raise BadFrame
    kind = frame.get("t")
    if not isinstance(kind, str) or kind not in _CLIENT_TYPES:
        raise BadFrame
    return frame


def _frame_id(frame: dict[str, Any]) -> str:
    value = frame.get("id")
    if not isinstance(value, str) or not 1 <= len(value) <= 36:
        raise BadFrame
    return value


def _conv(frame: dict[str, Any]) -> wire.ConvKey:
    group, kind, subject = frame.get("group_id"), frame.get("kind"), frame.get("subject_id")
    if not (isinstance(group, str) and isinstance(kind, str) and isinstance(subject, str)):
        raise BadFrame
    if not 1 <= len(kind) <= 32:
        raise BadFrame
    try:
        return (str(uuid.UUID(group)), kind, str(uuid.UUID(subject)))
    except ValueError:
        raise BadFrame from None


async def _read_head(s: Any, key: wire.ConvKey) -> Sub | None:
    row = (await s.execute(_HEAD, {"k": key[1], "s": uuid.UUID(key[2])})).first()
    if row is None:
        return None
    return Sub(
        can_post=bool(row.can_post),
        can_moderate=bool(row.can_moderate),
        rev=int(row.rev),
        my_read_seq=int(row.my_read_seq),
        others_read_seq=int(row.others_read_seq),
        read_only_reason=row.read_only_reason,
    )


def _sub_json(head: Sub) -> dict[str, Any]:
    return {
        "rev": head.rev,
        "my_read_seq": head.my_read_seq,
        "others_read_seq": head.others_read_seq,
        "can_post": head.can_post,
        "can_moderate": head.can_moderate,
        "read_only_reason": head.read_only_reason,
    }
