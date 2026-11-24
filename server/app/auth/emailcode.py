"""Emailed 6-digit codes (ADR-0003): Redis only, one live code per (purpose, user).

Layout per (purpose, user id): ``code`` = SHA-256 hex of ``purpose|user_id|code`` with a 600 s
TTL, and ``tries`` = number of checks, same TTL. Issuing replaces the old code and resets the
counter. Only the first 5 checks of a code can succeed (the counter is incremented first, so
parallel guesses cannot exceed 5); the 5th wrong one deletes the code; success deletes it
atomically (GETDEL), so a code works once. Redis problems fail closed (503).
"""

import hashlib
import hmac
import re
import secrets
import uuid

from redis.asyncio import Redis

from app.auth.phone import ascii_digits
from app.auth.ratelimit import PREFIX, fail_closed

PURPOSE_VERIFY_EMAIL = "verify_email"
PURPOSE_RESET_PASSWORD = "reset_password"  # noqa: S105  # nosec B105
CODE_TTL_SECONDS = 600
MAX_TRIES = 5
_SIX_DIGITS = re.compile(r"[0-9]{6}")


def normalise_input(raw: str) -> str:
    """Persian / Arabic-Indic digits to ASCII, spaces dropped."""
    return ascii_digits(raw).replace(" ", "")


def _digest(purpose: str, user_id: uuid.UUID, code: str) -> str:
    return hashlib.sha256(f"{purpose}|{user_id}|{code}".encode()).hexdigest()


class EmailCodes:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    @staticmethod
    def _keys(purpose: str, user_id: uuid.UUID) -> tuple[str, str]:
        base = f"{PREFIX}code:{purpose}:{user_id}"
        return f"{base}:hash", f"{base}:tries"

    async def issue(self, purpose: str, user_id: uuid.UUID) -> str:
        """Create a new code (replacing any earlier one) and return it."""
        code = f"{secrets.randbelow(10**6):06d}"
        hash_key, tries_key = self._keys(purpose, user_id)
        with fail_closed():
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.delete(tries_key)
                pipe.set(hash_key, _digest(purpose, user_id, code), ex=CODE_TTL_SECONDS)
                await pipe.execute()
        return code

    async def revoke(self, purpose: str, user_id: uuid.UUID) -> None:
        """Delete the outstanding code of (purpose, user), if any."""
        with fail_closed():
            await self.redis.delete(*self._keys(purpose, user_id))

    async def check(self, purpose: str, user_id: uuid.UUID, raw: str) -> bool:
        """True once for the right, live code. Wrong or missing codes return False."""
        given = normalise_input(raw)
        if not _SIX_DIGITS.fullmatch(given):
            given = "invalid"  # still counted as a try
        hash_key, tries_key = self._keys(purpose, user_id)
        with fail_closed():
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.get(hash_key)
                pipe.incr(tries_key)
                pipe.expire(tries_key, CODE_TTL_SECONDS, nx=True)
                stored, tries, _ = await pipe.execute()
            if stored is None:
                return False
            if tries <= MAX_TRIES and hmac.compare_digest(
                str(stored), _digest(purpose, user_id, given)
            ):
                taken = await self.redis.getdel(hash_key)  # only one caller gets the value
                if taken is not None:
                    await self.redis.delete(tries_key)
                    return True
                return False
            if tries >= MAX_TRIES:
                await self.redis.delete(hash_key, tries_key)
            return False
