"""``ObjectStore`` that keeps only encrypted objects in an S3 store (ADR-0015).

The store never sees plain content, a content type or a file name. Its presigned URLs would hand
out encrypted bytes, so the URLs point to ``GET /v1/media/{token}`` of this API, which decrypts
while it sends.
"""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from app.storage import ObjectStoreError
from app.storage.s3 import ObjectBody, S3ObjectStore
from app.storage.sealed import MediaKeys, MediaLink, SealedReader, SealError

logger = logging.getLogger("opendong.storage")

SEALED_CONTENT_TYPE = "application/octet-stream"
# Reads of slow downloads must not take the threads that check passwords and decode images.
_READ_THREADS = 8


def _close(body: ObjectBody) -> None:
    try:
        body.close()
    except Exception as exc:  # noqa: BLE001 - nothing depends on it
        logger.info("closing a stored object failed (%s)", type(exc).__name__)


class OpenMedia:
    """A stored object being read, with its first chunk already verified."""

    def __init__(
        self,
        body: ObjectBody,
        reader: SealedReader,
        first: bytes,
        run: Callable[[Callable[[], bytes | None]], "asyncio.Future[bytes | None]"],
    ) -> None:
        self.size = reader.plain_size
        self._body, self._reader, self._run = body, reader, run
        self._first: bytes | None = first
        self._reading: asyncio.Future[bytes | None] | None = None

    async def next_chunk(self) -> bytes | None:
        if self._first is not None:
            first, self._first = self._first, None
            return first
        try:
            self._reading = self._run(self._reader.next_chunk)
            # A cancelled request does not stop the thread: close() has to know that it still reads.
            return await asyncio.shield(self._reading)
        except Exception as exc:
            logger.warning("reading a stored object failed (%s)", type(exc).__name__)
            raise ObjectStoreError("object store request failed") from None

    def close(self) -> None:
        """Never waits: closing a body that a thread still reads would block until the read ends."""
        if self._reading is None or self._reading.done():
            _close(self._body)
        else:
            self._reading.add_done_callback(self._close_after)

    def _close_after(self, reading: "asyncio.Future[bytes | None]") -> None:
        if not reading.cancelled():
            reading.exception()  # nobody waits for it any more
        _close(self._body)


class EncryptedObjectStore:
    def __init__(self, inner: S3ObjectStore, keys: MediaKeys, public_url: str) -> None:
        self.inner = inner
        self.keys = keys
        self.public_url = public_url.rstrip("/")
        self._threads = ThreadPoolExecutor(_READ_THREADS, thread_name_prefix="media")

    async def put(
        self, key: str, data: bytes, content_type: str, content_disposition: str | None = None
    ) -> None:
        sealed = await asyncio.to_thread(self.keys.seal, key, data)
        # The disposition holds the name of the file: the store gets a bare one.
        disposition = None if content_disposition is None else "attachment"
        await self.inner.put(key, sealed, SEALED_CONTENT_TYPE, disposition)

    async def delete(self, key: str) -> None:
        await self.inner.delete(key)

    def presigned_get_url(
        self,
        key: str,
        expires_in: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        if content_type is None:  # avatars, receipts and covers
            content_type = "image/jpeg" if key.endswith(".jpg") else SEALED_CONTENT_TYPE
        token = self.keys.token(MediaLink(key, content_type, content_disposition), expires_in)
        return f"{self.public_url}/v1/media/{token}?v={self.keys.version(key)}"

    async def open(self, key: str) -> OpenMedia | None:
        """The object for reading, or None when it is gone. The caller closes it."""

        def start() -> tuple[ObjectBody, SealedReader, bytes] | None:
            found = self.inner.get(key)
            if found is None:
                return None
            body, size = found
            try:
                reader = SealedReader(self.keys, key, body.read, size)
                return body, reader, reader.next_chunk() or b""
            except BaseException:
                _close(body)
                raise

        loop = asyncio.get_running_loop()
        starting = loop.run_in_executor(self._threads, start)
        try:
            opened = await asyncio.shield(starting)
        except asyncio.CancelledError:
            # The thread still finishes: do not leave its connection open.
            starting.add_done_callback(_close_started)
            raise
        except SealError as exc:
            # The text says which of the three it is and nothing about the object.
            logger.error("a stored object cannot be decrypted: %s", exc)
            raise ObjectStoreError("object store request failed") from None
        except Exception as exc:
            logger.warning("object store request failed (%s)", type(exc).__name__)
            raise ObjectStoreError("object store request failed") from None
        if opened is None:
            return None
        return OpenMedia(*opened, lambda work: loop.run_in_executor(self._threads, work))


def _close_started(
    starting: "asyncio.Future[tuple[ObjectBody, SealedReader, bytes] | None]",
) -> None:
    if not starting.cancelled() and starting.exception() is None:
        opened = starting.result()
        if opened is not None:
            _close(opened[0])
