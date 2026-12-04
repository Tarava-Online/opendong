"""Body and mention rules of ADR-0010 ("Message rules"). Nothing here logs or echoes a body."""

import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.chat.errors import ChatError, invalid_mention, invalid_message, invalid_reaction

MAX_BODY = 4000
MAX_MENTIONS = 20
MIN_MENTION = 2
MAX_MENTION = 65

# Reaction set version 1. The wire carries the key, never the character.
REACTIONS = (
    "thumbs_up",
    "thumbs_down",
    "heart",
    "joy",
    "wow",
    "sad",
    "angry",
    "party",
    "pray",
    "clap",
    "fire",
    "check",
)

# The bidirectional controls and the byte order mark of clean_display_name. ZWNJ (U+200C) and
# ZWJ (U+200D) stay allowed: Persian needs the one, emoji the other.
_BIDI = frozenset(
    map(
        chr,
        (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A), 0xFEFF),
    )
)
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs", "Zl", "Zp"})
_JOINERS = frozenset({"‌", "‍"})


def clean_reaction(key: str) -> str:
    if key not in REACTIONS:
        raise invalid_reaction()
    return key


def _lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _normal(text: str) -> str:
    return unicodedata.normalize("NFC", _lines(text))


def _check_characters(text: str) -> None:
    for ch in text:
        if ch == "\n":
            continue
        if ch in _BIDI or unicodedata.category(ch) in _REFUSED_CATEGORIES:
            raise invalid_message()


def clean_body(raw: str) -> str:
    """CRLF and CR to LF, NFC, leading and trailing white space removed; 1 to 4000 code points.

    400 ``invalid_message`` for control characters other than LF, surrogates, line and
    paragraph separators, bidirectional controls, the byte order mark, and a body that is only
    white space, ZWNJ and ZWJ.
    """
    full = _normal(raw)
    _check_characters(full)
    body = full.strip()
    if not 1 <= len(body) <= MAX_BODY:
        raise invalid_message()
    if all(ch.isspace() or ch in _JOINERS for ch in body):
        raise invalid_message()
    return body


@dataclass(frozen=True)
class MentionIn:
    user_id: uuid.UUID
    offset: int
    length: int


def map_mentions(raw: str, mentions: Sequence[MentionIn]) -> list[dict[str, object]]:
    """Map the mention ranges of a request (code points into the body as sent) to the stored
    body, which went through ``clean_body``. Returns the rows for the database function:
    ``{user_id, start_cp, length_cp}`` in ascending order.

    The pieces between the range boundaries are normalized separately; a boundary inside a
    character composition or inside a CRLF makes the pieces differ from the whole and is 400
    ``invalid_mention``, like a range that falls into the trimmed white space. Call it after
    ``clean_body`` accepted the same ``raw``.
    """
    if len(mentions) > MAX_MENTIONS:
        raise invalid_mention()
    if not mentions:
        return []
    total = len(raw)
    end_of_previous = 0
    for m in mentions:
        if m.offset < end_of_previous or m.offset + m.length > total:
            raise invalid_mention()  # not ascending, overlapping or outside the body
        if not MIN_MENTION <= m.length <= MAX_MENTION or raw[m.offset] != "@":
            raise invalid_mention()
        end_of_previous = m.offset + m.length

    pieces: list[str] = []
    ranges: list[str] = []
    cursor = 0
    for m in mentions:
        pieces.append(raw[cursor : m.offset])
        ranges.append(raw[m.offset : m.offset + m.length])
        cursor = m.offset + m.length
    pieces.append(raw[cursor:])

    normal_pieces = [_normal(p) for p in pieces]
    normal_ranges = [_normal(r) for r in ranges]
    joined = normal_pieces[0]
    for rng, piece in zip(normal_ranges, normal_pieces[1:], strict=True):
        joined += rng + piece
    full = _normal(raw)
    if joined != full:
        raise invalid_mention()
    lead = len(full) - len(full.lstrip())
    kept = len(full.strip())

    rows: list[dict[str, object]] = []
    position = len(normal_pieces[0])
    for m, rng, piece in zip(mentions, normal_ranges, normal_pieces[1:], strict=True):
        start, length = position - lead, len(rng)
        position += length + len(piece)
        if start < 0 or start + length > kept or not MIN_MENTION <= length <= MAX_MENTION:
            raise invalid_mention()
        if not rng.startswith("@"):
            raise invalid_mention()
        rows.append({"user_id": str(m.user_id), "start_cp": start, "length_cp": length})
    return rows


__all__ = [
    "REACTIONS",
    "ChatError",
    "MentionIn",
    "clean_body",
    "clean_reaction",
    "map_mentions",
]
