"""Turn an untrusted upload into a small JPEG with no metadata (ADR-0002)."""

import io
import logging

from PIL import Image, ImageOps

# At DEBUG Pillow logs EXIF/PNG tag values, which can hold a location or a name.
logging.getLogger("PIL").setLevel(logging.INFO)

# Only these decoders run on uploads; the format is decided by the content.
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
# Decompression-bomb limit. Pillow itself only raises above twice this value (and warns
# below that), so the size is also checked explicitly before any pixel is decoded.
MAX_PIXELS = 25_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
MAX_SIDE = 512
JPEG_QUALITY = 85


class UnsupportedImage(Exception):
    """The upload is not an acceptable JPEG, PNG or WebP image."""


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS)


def _reencode(data: bytes) -> bytes:
    with _open(data) as probe:
        width, height = probe.size
        if width * height > MAX_PIXELS:
            raise UnsupportedImage
        probe.verify()
    with _open(data) as image:  # verify() leaves the object unusable
        image.draft("RGB", (MAX_SIDE, MAX_SIDE))  # JPEG only: decode at reduced size
        image.load()  # the first frame of an animated image
        # Apply the EXIF orientation before the EXIF data is thrown away.
        upright = ImageOps.exif_transpose(image)
        pixels = upright.convert("RGBA" if upright.has_transparency_data else "RGB")
    pixels.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    # A new image has an empty `info`, so no EXIF, ICC profile, XMP or comment is carried
    # over. Transparent areas become white.
    clean = Image.new("RGB", pixels.size, (255, 255, 255))
    clean.paste(pixels, mask=pixels.getchannel("A") if pixels.mode == "RGBA" else None)
    out = io.BytesIO()
    clean.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def process_avatar(data: bytes) -> bytes:
    """CPU-bound: call it in a worker thread. Raises ``UnsupportedImage``."""
    try:
        return _reencode(data)
    except UnsupportedImage:
        raise
    except Exception:  # decoders raise many types on hostile input
        raise UnsupportedImage from None
