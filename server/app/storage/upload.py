"""Store the object of an upload and then point a row at it (images and shared files)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.errors import ApiError, unavailable
from app.storage import ObjectStore, ObjectStoreError
from app.storage.outbox import ObjectDeleteQueue


@asynccontextmanager
async def stored_object(
    store: ObjectStore,
    deletes: ObjectDeleteQueue,
    key: str,
    data: bytes,
    content_type: str = "image/jpeg",
    content_disposition: str | None = None,
) -> AsyncIterator[None]:
    """Put the object, then run the block, which commits the row that points to ``key``.

    Any failure queues the key, so no object is left without a row. The block must raise
    ``ApiError`` only from inside its transaction: that one is known to have rolled back.
    """
    try:
        extra = {} if content_disposition is None else {"content_disposition": content_disposition}
        await store.put(key, data, content_type, **extra)
    except ObjectStoreError:
        # A timed-out request may still have stored the object.
        await deletes.abandon(key, certainly_unused=False)
        raise unavailable() from None
    except BaseException:
        await deletes.abandon(key, certainly_unused=False)
        raise
    try:
        yield
    except ApiError:  # raised inside the transaction, so it rolled back
        await deletes.abandon(key, certainly_unused=True)
        raise
    except BaseException:
        await deletes.abandon(key, certainly_unused=False)
        raise
