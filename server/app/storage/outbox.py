"""The outbox of objects to delete and the background sweeper that empties it.

Table and functions: migration ``0003_profile``, which also explains the privileges. Object
keys are never logged.
"""

import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.storage import ObjectStore

logger = logging.getLogger("opendong.storage")

BATCH_SIZE = 100

# No conflict target and no RETURNING: both would need SELECT, which the app role lacks.
_ENQUEUE = text("INSERT INTO pending_object_deletes (key) VALUES (:key) ON CONFLICT DO NOTHING")


async def enqueue(session: AsyncSession, key: str) -> None:
    """Record ``key`` for deletion, in the caller's transaction."""
    await session.execute(_ENQUEUE, {"key": key})


class ObjectDeleteQueue:
    """Deletes queued objects. Its sessions set no ``app.user_id``."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], store: ObjectStore) -> None:
        self.sm = sessionmaker
        self.store = store

    async def add(self, key: str) -> None:
        """Queue ``key`` in a transaction of its own."""
        async with self.sm() as s, s.begin():
            await enqueue(s, key)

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

    async def run(self, interval: float) -> None:
        """Sweep every ``interval`` seconds until cancelled."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self.sweep_once()
            except Exception as exc:  # noqa: BLE001 - the sweeper must survive any outage
                # Class name only: the message can contain keys or the database URL.
                logger.warning("object sweep failed (%s)", type(exc).__name__)
