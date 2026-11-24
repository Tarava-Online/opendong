"""Argon2id hashing (RFC 9106 low-memory profile) in worker threads, and the password policy."""

import asyncio
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.profiles import RFC_9106_LOW_MEMORY
from starlette.concurrency import run_in_threadpool

from app.auth.phone import ascii_digits, number_forms

MIN_LENGTH = 8
MAX_LENGTH = 128
# At most this many hashes run at once: each one needs 64 MiB.
MAX_CONCURRENT_HASHES = 4


def default_hasher() -> PasswordHasher:
    return PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)


def password_is_weak(password: str, e164: str) -> bool:
    """True when the password breaks the policy (length in code points, not the number)."""
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        return True
    return ascii_digits(password) in number_forms(e164)


class PasswordService:
    def __init__(self, hasher: PasswordHasher | None = None) -> None:
        self.hasher = hasher or default_hasher()
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_HASHES)
        # Verified against when the number is unknown, so timing does not reveal existence.
        # Built with the active parameters from a random value nobody knows.
        self.dummy_hash = self.hasher.hash(secrets.token_urlsafe(32))

    async def hash(self, secret: str) -> str:
        async with self._slots:
            return await run_in_threadpool(self.hasher.hash, secret)

    async def verify(self, stored_hash: str, secret: str) -> bool:
        async with self._slots:
            return await run_in_threadpool(self._verify, stored_hash, secret)

    def _verify(self, stored_hash: str, secret: str) -> bool:
        try:
            return self.hasher.verify(stored_hash, secret)
        except (VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, stored_hash: str) -> bool:
        return self.hasher.check_needs_rehash(stored_hash)
