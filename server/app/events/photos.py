"""A shared photo (ADR-0009): re-encoded like a receipt, but it keeps where and when it was
taken, and it gets a tiny blurred preview.

The EXIF block of the result is written here from a fixed list of tags, so nothing else of the
upload can get into it. Nothing here logs a tag value.
"""

import struct
from numbers import Rational
from typing import Any, NamedTuple

from PIL import Image, ImageFilter

from app.me.images import (
    UnsupportedImage,
    _check,
    _convert,
    _encode,
    _flatten,
    _open,
)

PHOTO_MAX_SIDE = 2560
PHOTO_MAX_BYTES = 20 * 1024 * 1024  # also a CHECK of migration 0018
PHOTO_QUALITIES = (85, 70, 50, 30)
PREVIEW_MAX_SIDE = 32
PREVIEW_MAX_BYTES = 3072  # also a CHECK of migration 0018
PREVIEW_QUALITIES = (70, 50, 35, 20, 10, 1)

# EXIF tags and the two directories they sit in.
_ORIENTATION = 0x0112
_DATETIME = 0x0132
_EXIF_IFD = 0x8769
_GPS_IFD = 0x8825
# DateTimeOriginal, DateTimeDigitized, their offsets and sub-seconds, and those of DateTime.
_TIME_TAGS = (0x9003, 0x9004, 0x9010, 0x9011, 0x9012, 0x9290, 0x9291, 0x9292)
_MAX_DATE_TEXT = 64
_MAX_GPS_TEXT = 255
_MAX_GPS_BYTES = 1024

# TIFF field types.
_BYTE, _ASCII, _SHORT, _LONG, _RATIONAL, _UNDEFINED = 1, 2, 3, 4, 5, 7
# The GPS tags of the EXIF standard: tag -> (type, count; 0 for any).
_GPS_TAGS: dict[int, tuple[int, int]] = {
    0: (_BYTE, 4),
    5: (_BYTE, 1),
    30: (_SHORT, 1),
    **dict.fromkeys((1, 3, 8, 9, 10, 12, 14, 16, 18, 19, 21, 23, 25, 29), (_ASCII, 0)),
    **dict.fromkeys((2, 4, 7, 20, 22), (_RATIONAL, 3)),
    **dict.fromkeys((6, 11, 13, 15, 17, 24, 26, 31), (_RATIONAL, 1)),
    **dict.fromkeys((27, 28), (_UNDEFINED, 0)),
}

# (tag, type, count, value bytes)
Field = tuple[int, int, int, bytes]


class Photo(NamedTuple):
    data: bytes
    preview: bytes


def _field(tag: int, kind: int, count: int, value: Any) -> Field | None:
    """The tag as a TIFF field, or None when its value is not what the tag holds."""
    if kind == _ASCII:
        if not isinstance(value, str):
            return None
        raw = value.rstrip("\x00").encode("latin-1")
        limit = _MAX_DATE_TEXT if tag == _DATETIME or tag in _TIME_TAGS else _MAX_GPS_TEXT
        if not raw or len(raw) > limit or b"\x00" in raw:
            return None
        return tag, kind, len(raw) + 1, raw + b"\x00"
    if kind in (_BYTE, _UNDEFINED):
        raw = bytes([value]) if isinstance(value, int) else value
        if not isinstance(raw, bytes) or not 0 < len(raw) <= _MAX_GPS_BYTES:
            return None
        if count and len(raw) != count:
            return None
        return tag, kind, len(raw), raw
    values = value if isinstance(value, tuple) else (value,)
    if len(values) != count:
        return None
    if kind == _SHORT:
        return tag, kind, count, struct.pack(f"<{count}H", *values)
    if not all(isinstance(v, Rational) and v.denominator for v in values):
        return None
    parts = [part for v in values for part in (v.numerator, v.denominator)]
    return tag, kind, count, struct.pack(f"<{2 * count}L", *parts)


def _fields(values: dict[int, Any], tags: dict[int, tuple[int, int]]) -> list[Field]:
    """The listed tags that are present and parse. A bad value is dropped, never a refusal."""
    fields = []
    for tag, (kind, count) in tags.items():
        if tag not in values:
            continue
        try:
            field = _field(tag, kind, count, values[tag])
        except Exception:  # noqa: BLE001, S112  # nosec B112 - a hostile value is dropped
            continue
        if field is not None:
            fields.append(field)
    return fields


def _ifd(fields: list[Field], offset: int) -> bytes:
    """One TIFF directory that starts at ``offset``, with the values that do not fit inline."""
    fields = sorted(fields)
    data_at = offset + 2 + 12 * len(fields) + 4
    entries, data = b"", b""
    for tag, kind, count, value in fields:
        if len(value) <= 4:
            inline = value.ljust(4, b"\x00")
        else:
            inline = struct.pack("<L", data_at + len(data))
            data += value + b"\x00" * (len(value) % 2)  # values start on even offsets
        entries += struct.pack("<HHL", tag, kind, count) + inline
    return struct.pack("<H", len(fields)) + entries + struct.pack("<L", 0) + data


def _exif_block(main: list[Field], times: list[Field], gps: list[Field]) -> bytes:
    """A little-endian EXIF block of orientation 1 and the given fields."""
    subs = [(tag, fields) for tag, fields in ((_EXIF_IFD, times), (_GPS_IFD, gps)) if fields]

    def first(offsets: list[int]) -> bytes:
        pointers = [
            (tag, _LONG, 1, struct.pack("<L", at))
            for (tag, _), at in zip(subs, offsets, strict=True)
        ]
        orientation = (_ORIENTATION, _SHORT, 1, struct.pack("<H", 1))
        return _ifd([orientation, *main, *pointers], 8)

    # The pointers do not change the size of the first directory: measure it, then place.
    at = 8 + len(first([0] * len(subs)))
    offsets, blocks = [], b""
    for _, fields in subs:
        offsets.append(at + len(blocks))
        blocks += _ifd(fields, at + len(blocks))
    return b"Exif\x00\x00II*\x00" + struct.pack("<L", 8) + first(offsets) + blocks


def _capture_exif(exif: Image.Exif) -> bytes:
    """The new EXIF block of an upload: where and when, and nothing else."""

    def directory(tag: int) -> dict[int, Any]:
        try:
            return dict(exif.get_ifd(tag))
        except Exception:  # noqa: BLE001 - a broken directory is dropped
            return {}

    time_types = dict.fromkeys(_TIME_TAGS, (_ASCII, 0))
    try:
        main = _fields({_DATETIME: exif.get(_DATETIME)}, {_DATETIME: (_ASCII, 0)})
    except Exception:  # noqa: BLE001
        main = []
    times = _fields(directory(_EXIF_IFD), time_types)
    gps = _fields(directory(_GPS_IFD), _GPS_TAGS)
    return _exif_block(main, times, gps)


# How each EXIF orientation is undone.
_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def _preview(clean: Image.Image) -> bytes:
    small = clean.copy()
    small.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE), Image.Resampling.LANCZOS)
    small = small.filter(ImageFilter.GaussianBlur(1))
    return _encode(small, PREVIEW_QUALITIES, PREVIEW_MAX_BYTES).data


def _process(data: bytes) -> Photo:
    _check(data)
    with _open(data) as image:
        image.draft("RGB", (PHOTO_MAX_SIDE, PHOTO_MAX_SIDE))
        image.load()  # the first frame of an animated image
        method = None
        block = _exif_block([], [], [])
        try:
            exif = image.getexif()
            method = _TRANSPOSE.get(exif.get(_ORIENTATION))
            block = _capture_exif(exif)
        except Exception:  # noqa: BLE001, S110  # nosec B110 - unreadable metadata is dropped
            pass
        # Not ImageOps.exif_transpose: it rewrites the old EXIF block, which can fail.
        upright = image if method is None else image.transpose(method)
        pixels = _convert(upright)
    clean = _flatten(pixels, PHOTO_MAX_SIDE)
    encoded = _encode(clean, PHOTO_QUALITIES, PHOTO_MAX_BYTES, exif=block)
    return Photo(encoded.data, _preview(clean))


def process_photo(data: bytes) -> Photo:
    """CPU-bound: call it in a worker thread. Raises ``UnsupportedImage``."""
    try:
        return _process(data)
    except UnsupportedImage:
        raise
    except Exception:  # decoders raise many types on hostile input
        raise UnsupportedImage from None
