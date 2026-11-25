"""Redis rate limits and progressive lockout (ADR-0002, ADR-0003).

* Rate limits are **fixed windows**: INCR a counter, set its expiry when it is created (one
  MULTI transaction, so a crash cannot leave a counter without expiry). Every attempt counts.
  Over the limit -> 429 with ``Retry-After`` = remaining window.
* Lockout is decided **before** the secret is checked, in one atomic Lua script
  (``begin_attempt``): if the identifier is locked the attempt is refused; otherwise the
  attempt is counted (INCR) and, when it is the 5th or later, the lock is set right away for
  60 s, doubling per further attempt up to 1 h. So parallel guesses can never get more than 5
  checks in a lock cycle, and exactly one more after each lock expires. A success calls
  ``reset`` (deletes counter and lock); a failure needs no bookkeeping. The counter expires
  after 24 h without an attempt.
* Identifiers are SHA-256 digests of the normalised phone number (never the raw number).
* Any Redis problem fails closed: 503 ``unavailable``.
"""

import hashlib
import math
from collections.abc import Iterator
from contextlib import contextmanager

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.errors import ApiError, rate_limited, unavailable

LOCK_AFTER = 5
LOCK_BASE_SECONDS = 60
LOCK_MAX_SECONDS = 3600
FAILURE_MEMORY_SECONDS = 24 * 3600
PREFIX = "od:"

# KEYS: attempts counter, lock. ARGV: lock-after, base seconds, max seconds, memory seconds.
# Returns {granted (1/0), remaining lock in ms}.
_BEGIN_ATTEMPT = """
local pttl = redis.call('PTTL', KEYS[2])
if pttl > 0 then return {0, pttl} end
local n = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))
local after = tonumber(ARGV[1])
if n >= after then
  local steps = math.min(n - after, 20)
  local secs = math.min(tonumber(ARGV[2]) * (2 ^ steps), tonumber(ARGV[3]))
  redis.call('SET', KEYS[2], '1', 'EX', math.floor(secs))
end
return {1, 0}
"""


# KEYS: a rate-limit counter. Gives one hit back; DECR keeps the window's expiry, and a window
# that has ended is not recreated.
_REFUND = """
if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then return redis.call('DECR', KEYS[1]) end
return 0
"""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def lock_seconds(attempts: int) -> int:
    """Lock length after the ``attempts``-th consecutive attempt (0 = no lock yet)."""
    if attempts < LOCK_AFTER:
        return 0
    return min(LOCK_BASE_SECONDS * 2 ** min(attempts - LOCK_AFTER, 20), LOCK_MAX_SECONDS)


@contextmanager
def fail_closed() -> Iterator[None]:
    try:
        yield
    except ApiError:
        raise
    except (RedisError, OSError, TimeoutError):
        raise unavailable() from None


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self._begin = redis.register_script(_BEGIN_ATTEMPT)
        self._refund = redis.register_script(_REFUND)

    async def refund(self, name: str, ident: str) -> None:
        """Take back one ``hit``, for limits where only failures count (count first, then
        refund a success, so parallel attempts can never exceed the limit)."""
        with fail_closed():
            await self._refund(keys=[f"{PREFIX}rl:{name}:{ident}"])

    async def hit(self, name: str, ident: str, limit: int, window: int) -> None:
        """Count one attempt; raise 429 once more than ``limit`` happened in the window."""
        key = f"{PREFIX}rl:{name}:{ident}"
        with fail_closed():
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window, nx=True)
                pipe.ttl(key)
                count, _, ttl = await pipe.execute()
            if ttl is None or ttl < 0:  # no expiry (should not happen): repair it
                await self.redis.expire(key, window)
                ttl = window
        if count > limit:
            raise rate_limited(ttl)

    async def begin_attempt(self, scope: str, ident: str) -> None:
        """Atomically refuse (429) while locked, else count this attempt and lock if due."""
        base = f"{PREFIX}lock:{scope}:{ident}"
        with fail_closed():
            granted, pttl = await self._begin(
                keys=[f"{base}:attempts", f"{base}:until"],
                args=[LOCK_AFTER, LOCK_BASE_SECONDS, LOCK_MAX_SECONDS, FAILURE_MEMORY_SECONDS],
            )
        if not granted:
            raise rate_limited(math.ceil(int(pttl) / 1000))

    async def reset(self, scope: str, ident: str) -> None:
        base = f"{PREFIX}lock:{scope}:{ident}"
        with fail_closed():
            await self.redis.delete(f"{base}:attempts", f"{base}:until")
