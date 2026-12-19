"""The wake-up side of the long poll (ADR-0016, decision 3).

One Redis subscriber per process listens to ``od:games:room:<room id>`` and to
``od:games:group:<group id>``. The payload is the new ``rev`` and nothing else (the group channel
does not use it): a woken request reads again, with its own access check. The hub holds no
database session: a waiting request has none open.

Limits: at most 2 waiting room requests per user (the older one is answered at once), at most 1
waiting list request per (user, group) and 4 per user over all groups (the older one is answered
at once; the two kinds never displace each other), and 2000 per process. A request over that
limit, and every request while the subscriber has no Redis (the hub is not ``live``), gets no
waiter: the service reads again from time to time and sleeps with ``pause`` in between. A process
that is ending answers every poll at once. Neither the room ids nor the revisions are logged.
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
GROUP_PREFIX = "od:games:group:"
GROUP_PATTERN = GROUP_PREFIX + "*"
MAX_WAITING_PER_USER = 2
MAX_WAITING = 2000
# Waiting list requests of one user over all groups; the oldest is answered at once.
MAX_LIST_WAITERS_PER_USER = 4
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


class ListWaiter(Waiter):
    """A waiting request for the list of rooms of one group. ``room_id`` holds the group id."""

    __slots__ = ()

    @property
    def group_id(self) -> uuid.UUID:
        return self.room_id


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
        self._by_group: dict[uuid.UUID, set[ListWaiter]] = defaultdict(set)
        self._lists: dict[tuple[uuid.UUID, uuid.UUID], ListWaiter] = {}
        self._count = 0
        self._live = False
        self._armed = False
        self._stopping = False
        self._ended = asyncio.Event()  # set by stop(), for the requests that sleep in pause()
        self._tried = asyncio.Event()  # the first attempt to subscribe is over, well or not
        self._task: asyncio.Task[None] | None = None
        self._probe: Any = None

    @property
    def live(self) -> bool:
        """True while the subscription is up. A request does not wait without it."""
        return self._live and not self._stopping

    @property
    def stopping(self) -> bool:
        """True from the start of ``stop``: no request waits in any way from then on."""
        return self._stopping

    async def pause(self, seconds: float) -> None:
        """Sleeps for ``seconds``, or until the hub stops. For a request without a waiter."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(max(0.0, seconds)):
                await self._ended.wait()

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        """Starts the subscriber. A Redis that is down does not stop the server from starting."""
        self._stopping = False
        self._ended.clear()
        self._task = asyncio.create_task(self._run(), name="games-hub")
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS + 1):
                await self._tried.wait()

    async def stop(self) -> None:
        """Ends the subscriber and answers every waiting request."""
        self._stopping = True
        self._live = False
        self._ended.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.wait([task])
        self._wake_all()

    # ------------------------------------------------------------------ waiting
    def register(self, room_id: uuid.UUID, user_id: uuid.UUID) -> Waiter | None:
        """A place to wait for a wake-up, or None when there is no subscriber, the process is full
        or it is ending."""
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

    def register_list(self, group_id: uuid.UUID, user_id: uuid.UUID) -> ListWaiter | None:
        """A place to wait for a change in the rooms of a group; at most one per (user, group),
        the older request is answered. None under the same conditions as ``register``."""
        if not self.live or self._count >= self.total:
            return None
        old = self._lists.get((user_id, group_id))
        if old is not None:
            self._remove_list(old)
            old.displaced = True
            old.event.set()
        mine = [w for (u, _), w in self._lists.items() if u == user_id]  # oldest first
        for older in mine[: max(0, len(mine) + 1 - MAX_LIST_WAITERS_PER_USER)]:
            self._remove_list(older)
            older.displaced = True
            older.event.set()
        waiter = ListWaiter(group_id, user_id)
        self._lists[(user_id, group_id)] = waiter
        self._by_group[group_id].add(waiter)
        self._count += 1
        return waiter

    def unregister(self, waiter: Waiter) -> None:
        if isinstance(waiter, ListWaiter):
            self._remove_list(waiter)
        else:
            self._remove(waiter)

    def _remove_list(self, waiter: ListWaiter) -> None:
        key = (waiter.user_id, waiter.group_id)
        if self._lists.get(key) is not waiter:
            return
        del self._lists[key]
        group = self._by_group.get(waiter.group_id)
        if group is not None:
            group.discard(waiter)
            if not group:
                del self._by_group[waiter.group_id]
        self._count -= 1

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

    def _wake_group(self, group_id: uuid.UUID) -> None:
        for waiter in list(self._by_group.get(group_id, ())):
            waiter.event.set()

    def _wake_all(self) -> None:
        for waiters in list(self._by_room.values()):
            for waiter in list(waiters):
                waiter.event.set()
        for lists in list(self._by_group.values()):
            for waiter in list(lists):
                waiter.event.set()

    # ------------------------------------------------------------------ publishing
    async def publish(self, room_id: uuid.UUID, rev: int) -> None:
        """After the commit. Wakes this process directly and tells the others through Redis; a
        Redis failure is logged without ids and never reaches the caller."""
        self._wake(room_id)
        await self._send(CHANNEL_PREFIX + str(room_id), str(rev))

    async def publish_group(self, group_id: uuid.UUID) -> None:
        """After the commit of any room change, open or delete in the group: the lists wait."""
        self._wake_group(group_id)
        await self._send(GROUP_PREFIX + str(group_id), "1")

    async def _send(self, channel: str, payload: str) -> None:
        try:
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                await self.redis.publish(channel, payload)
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
                    await pubsub.psubscribe(PATTERN, GROUP_PATTERN)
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
        group = channel.startswith(GROUP_PREFIX)
        if not group and not channel.startswith(CHANNEL_PREFIX):
            return
        try:
            key = uuid.UUID(channel[len(GROUP_PREFIX if group else CHANNEL_PREFIX) :])
        except ValueError:
            return
        if group:
            self._wake_group(key)
        else:
            self._wake(key)
