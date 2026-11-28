"""Read the one uploaded file of a multipart request under a hard size limit.

The route must not declare a ``File()`` parameter: FastAPI would read the whole body before
the caller is authenticated and without any limit. This runs after authentication.
"""

import logging
from collections.abc import AsyncGenerator

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.errors import ApiError

# At DEBUG the parser can log pieces of the body (file name, image bytes).
for _name in ("python_multipart", "multipart"):
    logging.getLogger(_name).setLevel(logging.INFO)

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_BODY_BYTES = MAX_FILE_BYTES + 16 * 1024  # room for the boundaries and part headers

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


class _MemoryOnlyParser(MultiPartParser):
    # Larger than any accepted body: a photo (with its EXIF location) never touches the disk.
    spool_max_size = MAX_BODY_BYTES + 1


def too_large() -> ApiError:
    return ApiError(413, "too_large")


def _invalid(kind: str, message: str) -> RequestValidationError:
    return RequestValidationError([{"loc": ("body", "file"), "msg": message, "type": kind}])


async def _limited(request: Request) -> AsyncGenerator[bytes, None]:
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_BODY_BYTES:
            raise too_large()
        yield chunk


async def read_upload(request: Request) -> bytes:
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "multipart/form-data":
        raise _invalid("missing", "Field required")
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > MAX_BODY_BYTES:
        raise too_large()  # refused before any of the body is read
    parser = _MemoryOnlyParser(request.headers, _limited(request), max_files=1, max_fields=0)
    try:
        form = await parser.parse()
    except MultiPartException:
        raise _invalid("value_error", "Invalid multipart body") from None
    try:
        part = form.get("file")
        if not isinstance(part, UploadFile):
            raise _invalid("missing", "Field required")
        data = await part.read(MAX_FILE_BYTES + 1)
    finally:
        await form.close()
    if len(data) > MAX_FILE_BYTES:
        raise too_large()
    return data
