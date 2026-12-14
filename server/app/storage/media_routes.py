"""``GET /v1/media/{token}``: the content of an encrypted object (ADR-0015).

The token is the permission, as a presigned URL of the store is: the API hands it out after its
access check, it names one object and expires after minutes. So the request needs no bearer token,
which the apps do not send to image URLs.
"""

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from starlette.responses import Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from app.errors import ApiError, unavailable
from app.storage import ObjectStoreError
from app.storage.encrypted import EncryptedObjectStore, OpenMedia

router = APIRouter(tags=["media"])

# Downloads at the same time in this process; each holds about half a MiB.
MAX_DOWNLOADS = 200
# 20 MiB at about 25 KiB/s. A client that stops reading does not hold its place for longer.
DOWNLOAD_SECONDS = 900


class _MediaResponse(StreamingResponse):
    """Closes the object however the response ends, also when it never started."""

    def __init__(self, request: Request, media: OpenMedia, headers: dict[str, str]) -> None:
        self._state, self._media = request.app.state, media
        super().__init__(self._chunks(), headers=headers)

    async def _chunks(self) -> AsyncIterator[bytes]:
        # A failure breaks the connection off: the client sees fewer bytes than announced.
        while (chunk := await self._media.next_chunk()) is not None:
            yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with asyncio.timeout(DOWNLOAD_SECONDS):
                await super().__call__(scope, receive, send)
        finally:
            self._media.close()
            self._state.media_downloads -= 1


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
    state = request.app.state
    if state.media_downloads >= MAX_DOWNLOADS:
        raise unavailable()
    state.media_downloads += 1
    try:
        media = await store.open(link.key)
        if media is None:
            raise ApiError(404, "not_found")
    except ObjectStoreError:
        state.media_downloads -= 1
        raise unavailable() from None
    except BaseException:
        state.media_downloads -= 1
        raise
    headers = {"Content-Type": link.content_type, "Content-Length": str(media.size)}
    if link.content_disposition is not None:
        headers["Content-Disposition"] = link.content_disposition
    return _MediaResponse(request, media, headers)
