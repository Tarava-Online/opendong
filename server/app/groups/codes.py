"""Invite codes (ADR-0004): 10 Crockford base32 characters, stored only as a keyed hash."""

import hashlib
import hmac
import secrets

from app.auth.setup import StartupConfigError
from app.settings import Settings

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford: no I, L, O, U
CODE_LENGTH = 10
MIN_KEY_BYTES = 32
_CONFUSABLE = str.maketrans({"I": "1", "L": "1", "O": "0", " ": None, "-": None})
_VALID = frozenset(ALPHABET)


def normalise_code(raw: str) -> str | None:
    """The stored form of a typed code, or None when it cannot be a code."""
    # `isascii` first: upper() maps some non-ASCII letters (dotless i, long s) to ASCII ones.
    if not raw.isascii():
        return None
    code = raw.upper().translate(_CONFUSABLE)
    if len(code) != CODE_LENGTH or not set(code) <= _VALID:
        return None
    return code


def format_code(code: str) -> str:
    return f"{code[:5]}-{code[5:]}"


class InviteCodes:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def new(self) -> str:
        return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))

    def hash(self, code: str) -> bytes:
        """HMAC-SHA256 of a normalised code."""
        return hmac.new(self._key, code.encode("ascii"), hashlib.sha256).digest()


def build_invite_codes(settings: Settings) -> InviteCodes:
    """Fail fast, without echoing the value, when the key is missing or short."""
    secret = settings.invite_code_key
    key = secret.get_secret_value().strip().encode() if secret is not None else b""
    if not key:
        raise StartupConfigError(
            "OPENDONG_INVITE_CODE_KEY (or OPENDONG_INVITE_CODE_KEY_FILE) is required"
        )
    if len(key) < MIN_KEY_BYTES:
        raise StartupConfigError(f"OPENDONG_INVITE_CODE_KEY must be at least {MIN_KEY_BYTES} bytes")
    return InviteCodes(key)
