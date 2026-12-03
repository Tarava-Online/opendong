"""Read the one uploaded file of a multipart request under a hard size limit.

The route must not declare a ``File()`` parameter: FastAPI would read the whole body before
the caller is authenticated and without any limit. This runs after authentication.
"""

import logging
from collections.abc import AsyncGenerator, AsyncIterator

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.errors import ApiError

# At DEBUG the parser can log pieces of the body (file name, image bytes).
for _name in ("python_multipart", "multipart"):
    logging.getLogger(_name).setLevel(logging.INFO)

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_OVERHEAD_BYTES = 16 * 1024  # room for the boundaries and part headers
MAX_BODY_BYTES = MAX_FILE_BYTES + MAX_OVERHEAD_BYTES

# The upload is read by hand, so the routes declare its schema themselves.
UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


def too_large() -> ApiError:
    return ApiError(413, "too_large")


def _invalid(kind: str, message: str) -> RequestValidationError:
    return RequestValidationError([{"loc": ("body", "file"), "msg": message, "type": kind}])


async def _limited(chunks: AsyncIterator[bytes], max_body: int) -> AsyncGenerator[bytes, None]:
    received = 0
    async for chunk in chunks:
        received += len(chunk)
        if received > max_body:
            raise too_large()
        yield chunk


async def read_upload(request: Request) -> bytes:
    data, _ = await read_part(request, MAX_FILE_BYTES)
    return data


async def read_part(
    request: Request, max_file_bytes: int, chunks: AsyncIterator[bytes] | None = None
) -> tuple[bytes, str | None]:
    """The content of the part and its file name, which is only a label. ``chunks`` is the
    body when the caller watches how it arrives; by default the stream of the request."""
    max_body = max_file_bytes + MAX_OVERHEAD_BYTES
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "multipart/form-data":
        raise _invalid("missing", "Field required")
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > max_body:
        raise too_large()  # refused before any of the body is read
    body = _limited(request.stream() if chunks is None else chunks, max_body)
    parser = MultiPartParser(request.headers, body, max_files=1, max_fields=0)
    # Larger than any accepted body: a photo (with its EXIF location) never touches the disk.
    parser.spool_max_size = max_body + 1
    try:
        form = await parser.parse()
    except MultiPartException:
        raise _invalid("value_error", "Invalid multipart body") from None
    try:
        part = form.get("file")
        if not isinstance(part, UploadFile):
            raise _invalid("missing", "Field required")
        name = part.filename
        data = await part.read(max_file_bytes + 1)
    finally:
        await form.close()
    if len(data) > max_file_bytes:
        raise too_large()
    return data, name
