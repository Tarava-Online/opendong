"""``GET /v1/media/{token}``: the content of an encrypted object (ADR-0015).

The token is the permission, as a presigned URL of the store is: the API hands it out after its
access check, it names one object and expires after minutes. So the request needs no bearer token,
which the apps do not send to image URLs.
"""

import asyncio
import ipaddress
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
# Sent in pieces; one that does not leave in this time (about 2 KiB/s) ends the download.
PIECE = 64 * 1024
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


def _client(request: Request) -> str:
    """The address downloads are counted for: an IPv6 host has a whole /64 of them."""
    address = request_ip(request)
    if ":" not in address:
        return address
    return str(ipaddress.ip_network(f"{address.partition('%')[0]}/64", strict=False))


def _abort(receive: Receive) -> None:
    """Drop the connection and what is buffered for it. The server would otherwise close it only
    once the client has read the rest, and one that never reads would keep it for ever. ASGI has
    no message for this: ``receive`` is a method of uvicorn's request, which knows the transport.
    """
    transport = getattr(getattr(receive, "__self__", None), "transport", None)
    if transport is not None:
        transport.abort()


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
            for start in range(0, len(chunk), PIECE):
                yield chunk[start : start + PIECE]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_in_time(message: Message) -> None:
            try:
                async with asyncio.timeout(STALL_SECONDS):
                    await send(message)
            except TimeoutError:
                _abort(receive)
                raise

        limit = asyncio.timeout(DOWNLOAD_SECONDS)
        try:
            async with limit:
                await super().__call__(scope, receive, send_in_time)
        finally:
            if limit.expired():
                _abort(receive)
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
    address = _client(request)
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
