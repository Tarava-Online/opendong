"""Payment card and IBAN checks. Persian and Arabic-Indic digits become ASCII."""

import re

from app.auth.phone import ascii_digits
from app.errors import ApiError

_CARD = re.compile(r"[0-9]{16}")
_IBAN = re.compile(r"IR[0-9]{24}")


def luhn_ok(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char) * (2 if position % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def iban_mod97_ok(iban: str) -> bool:
    """ISO 13616: first four characters to the end, letters as 10..35, remainder 1."""
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(char, 36)) for char in rearranged)) % 97 == 1


def clean_payment_card(raw: str) -> str:
    card = ascii_digits(raw).replace(" ", "").replace("-", "")
    if not _CARD.fullmatch(card) or not luhn_ok(card):
        raise ApiError(400, "invalid_card")
    return card


def clean_iban(raw: str) -> str:
    # `isascii` first: upper() maps some non-ASCII letters (dotless i) to ASCII ones.
    iban = ascii_digits(raw).replace(" ", "")
    if not iban.isascii():
        raise ApiError(400, "invalid_iban")
    iban = iban.upper()
    if not _IBAN.fullmatch(iban) or not iban_mod97_ok(iban):
        raise ApiError(400, "invalid_iban")
    return iban
