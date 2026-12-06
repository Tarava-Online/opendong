"""One server-wide cap on the calls to Bazaar (ADR-0011).

A per-account limit does not bound what Bazaar sees: many accounts can each ask a little. This
counter bounds the whole server. It is a fixed window of one hour in Redis (INCR, and the expiry
is set when the counter is created, in one MULTI transaction). The purchase and refresh routes
(``app.billing.service``) and the owner's sweep (``app.billing.cli``) take one unit before every
call and share the counter. It lives here and not in the pure client (``app.billing.bazaar``),
which stays free of Redis.

It fails closed: when Redis cannot be reached no call is allowed. The caller stops, as it does
for the cap itself (HTTP 503 ``billing_unavailable`` with Retry-After 300, or ``stopped=cap``).
"""

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger("opendong.billing")

WINDOW_SECONDS = 3600
RETRY_AFTER_SECONDS = 300
KEY = "od:billing:bazaar-calls"


class BazaarCallCap:
    def __init__(self, redis: Redis, limit: int) -> None:
        self.redis = redis
        self.limit = limit

    async def take(self) -> bool:
        """Count one call. True when it is within the limit of this hour; False when the cap is
        reached (the call must not be made) or Redis failed."""
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.incr(KEY)
                pipe.expire(KEY, WINDOW_SECONDS, nx=True)
                pipe.ttl(KEY)
                count, _, ttl = await pipe.execute()
            if ttl is None or ttl < 0:  # no expiry (should not happen): repair it
                await self.redis.expire(KEY, WINDOW_SECONDS)
        except (RedisError, OSError, TimeoutError):
            logger.error("billing: the Bazaar call counter is unavailable")
            return False
        if count > self.limit:
            logger.warning("billing: the hourly cap of Bazaar calls is reached")
            return False
        return True
