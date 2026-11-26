"""Semantic input rules of events: names, dates, places and the list cursor."""

import base64
import binascii
import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.auth.service import clean_display_name
from app.errors import ApiError

FIRST_DATE = date(2000, 1, 1)
LAST_DATE = date(2100, 12, 31)
MAX_SPAN = timedelta(days=90)
MAX_LOCATION_LABEL = 120


def clean_event_name(raw: str) -> str:
    try:
        return clean_display_name(raw)
    except ApiError:
        raise ApiError(400, "invalid_event_name") from None


def clean_location_label(raw: str | None) -> str | None:
    if raw is None:
        return None
    try:
        return clean_display_name(raw, max_length=MAX_LOCATION_LABEL)
    except ApiError:
        raise ApiError(400, "invalid_location") from None


def check_dates(start: date, end: date | None) -> None:
    last = end or start
    if not (FIRST_DATE <= start <= last <= LAST_DATE) or last - start > MAX_SPAN:
        raise ApiError(400, "invalid_dates")


def coordinates(
    latitude: float | None, longitude: float | None
) -> tuple[Decimal | None, Decimal | None]:
    """Both or none; six decimals are kept. The ranges are part of the body schema."""
    if latitude is None and longitude is None:
        return None, None
    if latitude is None or longitude is None:
        raise ApiError(400, "invalid_location")
    return Decimal(f"{latitude:.6f}"), Decimal(f"{longitude:.6f}")


def encode_cursor(start: date, event_id: uuid.UUID) -> str:
    """Only the sort keys of the last row sent: the next page is filtered by RLS again, so a
    made-up cursor can move the position but never widen what is visible."""
    raw = f"{start.isoformat()}|{event_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[date, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        start, _, event_id = raw.decode("ascii").partition("|")
        return date.fromisoformat(start), uuid.UUID(event_id)
    except (ValueError, binascii.Error):  # UnicodeError is a ValueError
        raise ApiError(400, "invalid_cursor") from None
