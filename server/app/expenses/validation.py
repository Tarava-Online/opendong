"""Semantic rules of an expense body, the hash of a create and the history cursor.

No database access. Whether the payers are eligible is judged by the service, because it
depends on the event; everything here depends on the body alone.
"""

import base64
import binascii
import hashlib
import json
import uuid
from dataclasses import dataclass

from app.auth.service import clean_display_name
from app.errors import ApiError
from app.expenses.schemas import MAX_AMOUNT, MAX_VERSION, ContentIn

MAX_TEXT = 64


@dataclass(frozen=True)
class Line:
    id: uuid.UUID | None  # of a current line to keep; None for a new one
    name: str
    amount: int
    quantity: int | None
    unit_price: int | None


@dataclass(frozen=True)
class Content:
    title: str
    category: str
    kind: str
    amount: int
    adjustment: int
    payers: tuple[tuple[uuid.UUID, int], ...]  # sorted by person id
    lines: tuple[Line, ...]  # in the order sent


def invalid_line() -> ApiError:
    return ApiError(400, "invalid_line")


def invalid_payer() -> ApiError:
    return ApiError(400, "invalid_payer")


def _clean(raw: str, code: str) -> str:
    try:
        return clean_display_name(raw, max_length=MAX_TEXT)
    except ApiError:
        raise ApiError(400, code) from None


def clean_content(body: ContentIn) -> Content:
    """The cleaned body, or the first semantic 400: title, lines, total, payers."""
    title = _clean(body.title, "invalid_expense_title")
    lines: list[Line] = []
    adjustment = 0
    if body.kind == "itemised":
        for line in body.lines:
            name = _clean(line.name, "invalid_line")
            if (
                line.quantity is not None
                and line.unit_price is not None
                and line.quantity * line.unit_price != line.amount
            ):
                raise invalid_line()
            lines.append(
                Line(getattr(line, "id", None), name, line.amount, line.quantity, line.unit_price)
            )
        adjustment = body.adjustment
        amount = sum(line.amount for line in lines) + adjustment
        if not 1 <= amount <= MAX_AMOUNT:
            raise ApiError(400, "invalid_amount")
    else:
        amount = body.amount
    payers = tuple(sorted((p.person_id, p.amount) for p in body.payers))
    if len({person for person, _ in payers}) != len(payers):
        raise invalid_payer()
    return Content(title, body.category, body.kind, amount, adjustment, payers, tuple(lines))


def create_hash(content: Content) -> bytes:
    """SHA-256 of the canonical JSON of a cleaned create body (ADR-0006). A lump expense
    has the amount the client sent; for an itemised one the client sends none."""
    document = {
        "title": content.title,
        "category": content.category,
        "kind": content.kind,
        "amount": content.amount if content.kind == "lump" else None,
        "adjustment": content.adjustment,
        "payers": [{"person_id": str(p), "amount": a} for p, a in content.payers],
        "lines": [
            {
                "name": line.name,
                "amount": line.amount,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
            }
            for line in content.lines
        ],
    }
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).digest()


def encode_cursor(version: int) -> str:
    """The version of the last entry sent. The next page is filtered by RLS again, so a
    made-up cursor only moves the position."""
    return base64.urlsafe_b64encode(str(version).encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        text = raw.decode("ascii")
        if not (text.isdigit() and len(text) <= 10 and 1 <= int(text) <= MAX_VERSION):
            raise ValueError("not a version")
    except (ValueError, binascii.Error):  # UnicodeError is a ValueError
        raise ApiError(400, "invalid_cursor") from None
    return int(text)
