"""The outbox of objects to delete and the background sweeper that empties it.

Table and functions: migration ``0003_profile``, which also explains the privileges. Object
keys are never logged.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.storage import ObjectStore

logger = logging.getLogger("opendong.storage")

BATCH_SIZE = 100

# One step of the sweeper: its name for the log, and what to call.
Step = tuple[str, Callable[[], Awaitable[object]]]

# No conflict target and no RETURNING: both would need SELECT, which the app role lacks.
_ENQUEUE = text("INSERT INTO pending_object_deletes (key) VALUES (:key) ON CONFLICT DO NOTHING")


async def enqueue(session: AsyncSession, key: str) -> None:
    """Record ``key`` for deletion, in the caller's transaction."""
    await session.execute(_ENQUEUE, {"key": key})


def own_key(key: str | None, prefix: str) -> str | None:
    """``key``, read from a row, if it names an object of the kind the caller may delete.

    The constraints of the database allow no other. Should one come back all the same, the
    object can be somebody else's: it is neither queued nor deleted here.
    """
    if key is None or key.startswith(prefix):
        return key
    logger.warning("kept a stored object: its key has an unexpected form")
    return None


class ObjectDeleteQueue:
    """Deletes queued objects. Its sessions set no ``app.user_id``."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: ObjectStore) -> None:
        self.sm = sessionmaker
        self.store = store

    async def add(self, key: str) -> None:
        """Queue ``key`` in a transaction of its own."""
        async with self.sm() as s, s.begin():
            await enqueue(s, key)

    async def discard(self, key: str) -> None:
        """Delete an already queued object right away. If that fails, the sweeper retries."""
        try:
            await self.delete_now(key)
        except Exception as exc:  # noqa: BLE001 - the request already succeeded
            logger.warning("could not clear a queued deletion (%s)", type(exc).__name__)

    async def abandon(self, key: str, *, certainly_unused: bool) -> None:
        """Queue the object of an upload that did not complete.

        It is deleted right away only when no row can point to it. After any other failure
        the commit may have happened although its answer was lost; the sweeper checks that.
        If the key cannot be queued then either (a connection that drops during COMMIT fails
        both), the object stays: an orphan is better than a row without its object.
        """
        try:
            await self.add(key)
        except Exception as exc:  # noqa: BLE001 - the original error must reach the caller
            logger.warning("could not queue an unused object (%s)", type(exc).__name__)
        if certainly_unused:
            await self.discard(key)

    async def _run(self, query: str, key: str) -> None:
        async with self.sm() as s, s.begin():
            await s.execute(text(query), {"key": key})

    async def delete_now(self, key: str) -> bool:
        """Delete the object and then its row. False when the store failed (the row stays)."""
        try:
            await self.store.delete(key)
        except Exception as exc:  # noqa: BLE001 - whatever the store raises, the row stays
            logger.warning("object deletion failed, will retry (%s)", type(exc).__name__)
            return False
        await self._run("SELECT object_delete_done(:key)", key)
        return True

    async def sweep_once(self) -> int:
        """Try one batch of queued objects; returns how many were deleted."""
        async with self.sm() as s, s.begin():
            keys = (
                await s.execute(text("SELECT object_delete_pending(:limit)"), {"limit": BATCH_SIZE})
            ).scalars()
            batch = list(keys)
        deleted = 0
        for key in batch:
            if await self.delete_now(key):
                deleted += 1
            else:
                await self._run("SELECT object_delete_failed(:key)", key)
        return deleted

    async def run(self, interval: float, also: Sequence[Step] = ()) -> None:
        """Sweep every ``interval`` seconds until cancelled. The steps of ``also`` are other
        periodic work of the server; a step that fails stops neither the others nor the loop."""
        steps: list[Step] = [("object sweep", self.sweep_once), *also]
        while True:
            await asyncio.sleep(interval)
            for name, step in steps:
                try:
                    await step()
                except Exception as exc:  # noqa: BLE001 - the sweeper must survive any outage
                    # Class name only: the message can contain keys or the database URL.
                    logger.warning("%s failed (%s)", name, type(exc).__name__)
