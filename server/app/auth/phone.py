"""Phone numbers: any valid number, default region IR, E.164 out."""

import re

import phonenumbers

DEFAULT_REGION = "IR"
_DIGITS = {ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")}  # Persian
_DIGITS |= {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}  # Arabic-Indic
# Only digits and common separators: phonenumbers would otherwise turn letters into digits
# (vanity numbers) and accept ";ext=" suffixes.
_ALLOWED = re.compile(r"[0-9+\-(). ]+")


def ascii_digits(value: str) -> str:
    return value.translate(_DIGITS)


def normalise_phone(raw: str) -> str | None:
    """Return the E.164 form of ``raw`` or None when it is not a valid number."""
    text = ascii_digits(raw.strip())
    if not _ALLOWED.fullmatch(text):
        return None
    try:
        number = phonenumbers.parse(text, DEFAULT_REGION)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def number_forms(e164: str) -> set[str]:
    """Digit strings a password must not equal: E.164 digits, national and 0-prefixed forms."""
    digits = e164.lstrip("+")
    forms = {digits, "00" + digits}
    number = phonenumbers.parse(e164, None)
    national = phonenumbers.national_significant_number(number)
    forms |= {national, "0" + national}
    return forms
