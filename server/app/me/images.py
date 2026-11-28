"""Turn an untrusted upload into a JPEG with no metadata (avatars: ADR-0002, receipts:
ADR-0006)."""

import asyncio
import io
import logging
from collections.abc import Callable
from typing import NamedTuple

from PIL import Image, ImageOps

from app.errors import ApiError, unavailable

# At DEBUG Pillow logs EXIF/PNG tag values, which can hold a location or a name.
logging.getLogger("PIL").setLevel(logging.INFO)

# Only these decoders run on uploads; the format is decided by the content.
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
# Decompression-bomb limit. Pillow itself only raises above twice this value (and warns
# below that), so the size is also checked explicitly before any pixel is decoded.
MAX_PIXELS = 25_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
MAX_SIDE = 512  # of an avatar
RECEIPT_MAX_SIDE = 2048
# A stored receipt is at most this large (also a CHECK of migration 0009). A noisy image at
# the full size can exceed it at the usual quality, so lower ones follow.
RECEIPT_MAX_BYTES = 5 * 1024 * 1024
JPEG_QUALITY = 85
RECEIPT_QUALITIES = (JPEG_QUALITY, 70, 50, 30)

DECODE_WAIT_SECONDS = 5
# A PNG or WebP at the pixel limit needs a few hundred MiB while it is decoded and converted;
# this bounds how many are in memory at once.
MAX_PARALLEL_DECODES = 2


class UnsupportedImage(Exception):
    """The upload is not an acceptable JPEG, PNG or WebP image."""


class Jpeg(NamedTuple):
    data: bytes
    width: int
    height: int


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS)


def _reencode(
    data: bytes, max_side: int, qualities: tuple[int, ...], max_bytes: int | None
) -> Jpeg:
    with _open(data) as probe:
        width, height = probe.size
        if width * height > MAX_PIXELS:
            raise UnsupportedImage
        probe.verify()
    with _open(data) as image:  # verify() leaves the object unusable
        image.draft("RGB", (max_side, max_side))  # JPEG only: decode at reduced size
        image.load()  # the first frame of an animated image
        # Apply the EXIF orientation before the EXIF data is thrown away.
        upright = ImageOps.exif_transpose(image)
        pixels = upright.convert("RGBA" if upright.has_transparency_data else "RGB")
    pixels.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    # A new image has an empty `info`, so no EXIF, ICC profile, XMP or comment is carried
    # over. Transparent areas become white.
    clean = Image.new("RGB", pixels.size, (255, 255, 255))
    clean.paste(pixels, mask=pixels.getchannel("A") if pixels.mode == "RGBA" else None)
    for quality in qualities:
        out = io.BytesIO()
        clean.save(out, "JPEG", quality=quality, optimize=True)
        encoded = out.getvalue()
        if max_bytes is None or len(encoded) <= max_bytes:
            return Jpeg(encoded, *clean.size)
    raise UnsupportedImage


def _safely(
    data: bytes, max_side: int, qualities: tuple[int, ...], max_bytes: int | None = None
) -> Jpeg:
    try:
        return _reencode(data, max_side, qualities, max_bytes)
    except UnsupportedImage:
        raise
    except Exception:  # decoders raise many types on hostile input
        raise UnsupportedImage from None


def process_avatar(data: bytes) -> bytes:
    """CPU-bound: call it in a worker thread. Raises ``UnsupportedImage``."""
    return _safely(data, MAX_SIDE, (JPEG_QUALITY,)).data


def process_receipt(data: bytes) -> Jpeg:
    """CPU-bound: call it in a worker thread. Raises ``UnsupportedImage``."""
    return _safely(data, RECEIPT_MAX_SIDE, RECEIPT_QUALITIES, RECEIPT_MAX_BYTES)


class ImageDecoder:
    """Runs the decoders off the event loop. One instance per application, so avatars and
    receipts share the bound."""

    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(MAX_PARALLEL_DECODES)

    async def run[T](self, process: Callable[[bytes], T], upload: bytes) -> T:
        try:
            async with asyncio.timeout(DECODE_WAIT_SECONDS):
                await self.slots.acquire()
        except TimeoutError:
            raise unavailable() from None
        try:
            return await asyncio.to_thread(process, upload)
        except UnsupportedImage:
            raise ApiError(400, "unsupported_image") from None
        finally:
            self.slots.release()
