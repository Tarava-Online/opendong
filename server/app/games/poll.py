"""The wake-up side of the long poll (ADR-0016, decision 3).

One Redis subscriber per process listens to ``od:games:room:<room id>``. The payload is the new
``rev`` and nothing else: a woken request reads the room again, with its own access check. The
hub holds no database session: a waiting request has none open.

Limits: at most 2 waiting requests per user (the older one is answered at once) and 2000 per
process (a request over the limit is answered at once). While Redis cannot be reached the hub is
not ``live``: nobody waits, every poll is answered at once, and nothing ever fails with a 500.
Neither the room ids nor the revisions are logged.
"""

import asyncio
import contextlib
import logging
import uuid
from collections import defaultdict
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger("opendong.games")

CHANNEL_PREFIX = "od:games:room:"
PATTERN = CHANNEL_PREFIX + "*"
MAX_WAITING_PER_USER = 2
MAX_WAITING = 2000
# Every call to Redis ends after this long, so a poll never hangs on a dead connection.
REDIS_TIMEOUT_SECONDS = 2.0
RETRY_SECONDS = 1.0
_REDIS_ERRORS = (RedisError, OSError, TimeoutError)


class Waiter:
    """One waiting request. ``event`` is set by a change of the room, by the end of the hub and
    by a request that displaces this one (``displaced``)."""

    __slots__ = ("displaced", "event", "room_id", "user_id")

    def __init__(self, room_id: uuid.UUID, user_id: uuid.UUID) -> None:
        self.room_id = room_id
        self.user_id = user_id
        self.event = asyncio.Event()
        self.displaced = False

    async def wait(self, seconds: float) -> None:
        """Returns when the event is set or after ``seconds``."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(max(0.0, seconds)):
                await self.event.wait()


def _text(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes | bytearray) else str(value)


class RoomHub:
    def __init__(
        self,
        redis: Redis,
        *,
        per_user: int = MAX_WAITING_PER_USER,
        total: int = MAX_WAITING,
    ) -> None:
        self.redis = redis
        self.per_user = per_user
        self.total = total
        self._by_room: dict[uuid.UUID, set[Waiter]] = defaultdict(set)
        self._by_user: dict[uuid.UUID, list[Waiter]] = defaultdict(list)
        self._count = 0
        self._live = False
        self._armed = False
        self._stopping = False
        self._tried = asyncio.Event()  # the first attempt to subscribe is over, well or not
        self._task: asyncio.Task[None] | None = None
        self._probe: Any = None

    @property
    def live(self) -> bool:
        """True while the subscription is up. A request does not wait without it."""
        return self._live and not self._stopping

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        """Starts the subscriber. A Redis that is down does not stop the server from starting."""
        self._stopping = False
        self._task = asyncio.create_task(self._run(), name="games-hub")
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS + 1):
                await self._tried.wait()

    async def stop(self) -> None:
        """Ends the subscriber and answers every waiting request."""
        self._stopping = True
        self._live = False
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.wait([task])
        self._wake_all()

    # ------------------------------------------------------------------ waiting
    def register(self, room_id: uuid.UUID, user_id: uuid.UUID) -> Waiter | None:
        """A place to wait, or None when the process is full or ending (answer at once)."""
        if not self.live or self._count >= self.total:
            return None
        waiter = Waiter(room_id, user_id)
        mine = self._by_user[user_id]
        while len(mine) >= self.per_user:  # the older request is answered
            self._displace(mine[0])
        mine.append(waiter)
        self._by_room[room_id].add(waiter)
        self._count += 1
        return waiter

    def unregister(self, waiter: Waiter) -> None:
        self._remove(waiter)

    def _remove(self, waiter: Waiter) -> bool:
        room = self._by_room.get(waiter.room_id)
        if room is None or waiter not in room:
            return False
        room.discard(waiter)
        if not room:
            del self._by_room[waiter.room_id]
        mine = self._by_user[waiter.user_id]
        mine.remove(waiter)
        if not mine:
            del self._by_user[waiter.user_id]
        self._count -= 1
        return True

    def _displace(self, waiter: Waiter) -> None:
        if not self._remove(waiter):  # cannot happen; the caller's loop must still end
            self._by_user[waiter.user_id].remove(waiter)
        waiter.displaced = True
        waiter.event.set()

    def _wake(self, room_id: uuid.UUID) -> None:
        for waiter in list(self._by_room.get(room_id, ())):
            waiter.event.set()

    def _wake_all(self) -> None:
        for waiters in list(self._by_room.values()):
            for waiter in list(waiters):
                waiter.event.set()

    # ------------------------------------------------------------------ publishing
    async def publish(self, room_id: uuid.UUID, rev: int) -> None:
        """After the commit. Wakes this process directly and tells the others through Redis; a
        Redis failure is logged without ids and never reaches the caller."""
        self._wake(room_id)
        try:
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                await self.redis.publish(CHANNEL_PREFIX + str(room_id), str(rev))
        except _REDIS_ERRORS as exc:
            logger.warning("games publish failed (%s)", type(exc).__name__)

    # ------------------------------------------------------------------ the subscriber
    async def _run(self) -> None:
        while not self._stopping:
            pubsub = None
            try:
                pubsub = self.redis.pubsub()
                self._watch_reconnects(pubsub)
                async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                    await pubsub.psubscribe(PATTERN)
                self._armed = True
                self._live = True
                self._tried.set()
                while True:
                    async with asyncio.timeout(REDIS_TIMEOUT_SECONDS + 1):
                        message = await pubsub.get_message(
                            ignore_subscribe_messages=True, timeout=1.0
                        )
                    if message is not None:
                        self._handle(message)
            except asyncio.CancelledError:
                raise
            except _REDIS_ERRORS as exc:
                logger.warning("games subscriber lost (%s)", type(exc).__name__)
            except Exception as exc:  # a defect must not leave the polls without a subscriber
                logger.error("games subscriber failed (%s)", type(exc).__name__)
            finally:
                self._live = False
                self._armed = False
                self._tried.set()
                self._wake_all()  # the waiting requests find out that nobody can wake them
                if pubsub is not None:
                    with contextlib.suppress(Exception):
                        await pubsub.aclose()
            if not self._stopping:
                await asyncio.sleep(RETRY_SECONDS)

    def _watch_reconnects(self, pubsub: Any) -> None:
        """redis-py can reconnect and subscribe again by itself; what was published in between is
        lost, so every waiting request reads its room again when that happens."""
        original = getattr(pubsub, "on_connect", None)
        if original is None:
            return
        hub = self

        class _Probe:
            # redis-py keeps connect callbacks as weak bound methods: this object must live as
            # long as the pubsub, which it does on the hub.
            async def on_connect(self, connection: Any) -> Any:
                if hub._armed:
                    hub._wake_all()
                return await original(connection)

        self._probe = _Probe()
        pubsub.on_connect = self._probe.on_connect

    def _handle(self, message: dict[str, Any]) -> None:
        if _text(message.get("type")) != "pmessage":
            return
        channel = _text(message.get("channel"))
        if not channel.startswith(CHANNEL_PREFIX):
            return
        try:
            room_id = uuid.UUID(channel[len(CHANNEL_PREFIX) :])
        except ValueError:
            return
        self._wake(room_id)
