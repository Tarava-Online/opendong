"""``GET /v1/media/{token}``: the content of an encrypted object (ADR-0015).

The token is the permission, as a presigned URL of the store is: the API hands it out after its
access check, it names one object and expires after minutes. So the request needs no bearer token,
which the apps do not send to image URLs.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from starlette.responses import Response, StreamingResponse
from starlette.types import Message, Receive, Scope, Send

from app.auth.deps import request_ip
from app.errors import ApiError, unavailable
from app.storage import ObjectStoreError
from app.storage.encrypted import EncryptedObjectStore, OpenMedia

router = APIRouter(tags=["media"])

# Downloads at the same time in this process; each holds about half a MiB.
MAX_DOWNLOADS = 200
# From one address, so that a single client cannot take every place. A mobile network puts many
# phones behind one address, and a screen loads many pictures at once.
MAX_DOWNLOADS_PER_ADDRESS = 40
# 20 MiB at about 25 KiB/s. A client that stops reading does not hold its place for longer.
DOWNLOAD_SECONDS = 900
# One chunk (256 KiB) that does not leave in this time ends the download.
STALL_SECONDS = 30


class HideTokens(logging.Filter):
    """The access log of uvicorn must not hold URLs that still open a file."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                "/v1/media/..." if isinstance(a, str) and a.startswith("/v1/media/") else a
                for a in record.args
            )
        return True


def hide_tokens_in_access_log() -> None:
    log = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, HideTokens) for f in log.filters):
        log.addFilter(HideTokens())


def _release(downloads: Counter[str], address: str) -> None:
    downloads[address] -= 1
    if downloads[address] <= 0:
        del downloads[address]


class _MediaResponse(StreamingResponse):
    """Closes the object however the response ends, also when it never started."""

    def __init__(
        self, downloads: Counter[str], address: str, media: OpenMedia, headers: dict[str, str]
    ) -> None:
        self._downloads, self._address, self._media = downloads, address, media
        super().__init__(self._chunks(), headers=headers)

    async def _chunks(self) -> AsyncIterator[bytes]:
        # A failure breaks the connection off: the client sees fewer bytes than announced.
        while (chunk := await self._media.next_chunk()) is not None:
            yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_in_time(message: Message) -> None:
            async with asyncio.timeout(STALL_SECONDS):
                await send(message)

        try:
            async with asyncio.timeout(DOWNLOAD_SECONDS):
                await super().__call__(scope, receive, send_in_time)
        finally:
            _release(self._downloads, self._address)
            self._media.close()


@router.get(
    "/v1/media/{token}",
    operation_id="mediaGet",
    response_class=Response,
)
async def media_get(request: Request, token: str) -> Response:
    store = request.app.state.auth.store
    link = store.keys.read_token(token) if isinstance(store, EncryptedObjectStore) else None
    if link is None:
        raise ApiError(404, "not_found")
    downloads: Counter[str] = request.app.state.media_downloads
    address = request_ip(request)
    if downloads.total() >= MAX_DOWNLOADS or downloads[address] >= MAX_DOWNLOADS_PER_ADDRESS:
        raise unavailable()
    downloads[address] += 1
    try:
        media = await store.open(link.key)
        if media is None:
            raise ApiError(404, "not_found")
    except ObjectStoreError:
        _release(downloads, address)
        raise unavailable() from None
    except BaseException:
        _release(downloads, address)
        raise
    headers = {"Content-Type": link.content_type, "Content-Length": str(media.size)}
    if link.content_disposition is not None:
        headers["Content-Disposition"] = link.content_disposition
    return _MediaResponse(downloads, address, media, headers)
