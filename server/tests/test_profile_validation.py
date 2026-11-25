"""Unit tests: payment card (Luhn), IBAN (ISO 13616) and display name."""

import pytest

from app.auth.service import clean_display_name
from app.errors import ApiError
from app.me.validation import clean_iban, clean_payment_card

# Published test values, not real accounts.
CARD = "4111111111111111"
IBAN = "IR062960000000100324200001"
_PERSIAN = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_ARABIC = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def _code(function, raw: str) -> str:
    with pytest.raises(ApiError) as info:
        function(raw)
    assert info.value.status == 400
    return info.value.code


@pytest.mark.parametrize(
    "raw",
    [
        CARD,
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        CARD.translate(_PERSIAN),
        CARD.translate(_ARABIC),
        " 4111-1111 1111-1111 ",
    ],
)
def test_card_is_normalised_to_ascii_digits(raw: str) -> None:
    assert clean_payment_card(raw) == CARD


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "4111111111111112",  # Luhn
        "411111111111111",  # 15 digits
        "41111111111111110",  # 17 digits
        "411111111111111a",
        "4111.1111.1111.1111",
        "4111\t111111111111",
        "４１１１１１１１１１１１１１１１",  # full-width digits are not accepted
        "4111111111111111\n",
    ],
)
def test_bad_card_is_rejected(raw: str) -> None:
    assert _code(clean_payment_card, raw) == "invalid_card"


@pytest.mark.parametrize(
    "raw",
    [
        IBAN,
        IBAN.lower(),
        "IR06 2960 0000 0010 0324 2000 01",
        "IR" + IBAN[2:].translate(_PERSIAN),
        "ir" + IBAN[2:].translate(_ARABIC),
    ],
)
def test_iban_is_normalised(raw: str) -> None:
    assert clean_iban(raw) == IBAN


@pytest.mark.parametrize(
    "raw",
    [
        "",
        IBAN[:-1] + "2",  # mod 97
        IBAN[:-1],  # too short
        IBAN + "0",
        "DE89370400440532013000",  # valid IBAN, wrong country
        IBAN[2:],
        "IR06-2960-0000-0010-0324-2000-01",
        "ıR" + IBAN[2:],  # dotless i upper-cases to I
        "IR" + "A" * 24,
    ],
)
def test_bad_iban_is_rejected(raw: str) -> None:
    assert _code(clean_iban, raw) == "invalid_iban"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Sara  ", "Sara"),
        ("علی رضایی", "علی رضایی"),
        ("x" * 64, "x" * 64),
        ("😀" * 64, "😀" * 64),
    ],
)
def test_display_name_accepted(raw: str, expected: str) -> None:
    assert clean_display_name(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "   ", "x" * 65, "a\x00b", "a\nb", "a\x7fb", "a" + chr(0x2028) + "b"]
)
def test_display_name_rejected(raw: str) -> None:
    assert _code(clean_display_name, raw) == "invalid_display_name"


@pytest.mark.parametrize(
    "codepoint",
    [
        *range(0x202A, 0x202F),  # embeddings and overrides, including U+202E
        *range(0x2066, 0x206A),  # isolates
        0x200E,
        0x200F,
        0x061C,
        0xFEFF,
        0xE000,  # private use (Co)
        0x10FFFD,  # private use (Co)
        0x0378,  # unassigned (Cn)
        0xFFFF,  # noncharacter (Cn)
    ],
)
@pytest.mark.parametrize("template", ["Ali{}Reza", "{}Ali", "Ali{}"])
def test_display_name_rejects_bidi_controls_private_use_and_unassigned(
    codepoint: int, template: str
) -> None:
    raw = template.format(chr(codepoint))
    assert _code(clean_display_name, raw) == "invalid_display_name"


ZWNJ, ZWJ = chr(0x200C), chr(0x200D)


@pytest.mark.parametrize(
    "name",
    [
        "می" + ZWNJ + "خواهم",  # Persian needs ZWNJ
        "علی" + ZWNJ + "رضا",
        chr(0x1F469) + ZWJ + chr(0x1F4BB),  # ZWJ joins an emoji
    ],
)
def test_display_name_keeps_zwnj_and_zwj(name: str) -> None:
    assert clean_display_name(name) == name
