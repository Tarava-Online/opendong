"""The background sender (ADR-0008, "Delivery"). Its sessions set no ``app.user_id``.

It posts through an httpx *transport*, not a client: no redirect is followed, no proxy or
netrc of the environment is read, no cookie is kept, and httpx does not log the request URL
(the endpoint). The response body is never read. Nothing here logs endpoints, keys or ids.
"""

import asyncio
import json
import logging
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import tokens
from app.push import webpush
from app.push.endpoint import PushOrigins

logger = logging.getLogger("opendong.push")

INTERVAL_SECONDS = 5.0
BATCH_SIZE = 20
CONCURRENCY = 5
CONNECT_TIMEOUT_SECONDS = 5.0
TOTAL_TIMEOUT_SECONDS = 10.0
TTL_SECONDS = 86400
# A whole round, so that a stuck database step cannot stall the sender without a word.
ROUND_TIMEOUT_SECONDS = 120.0
# Every message is this long before encryption, so its length does not show the kind.
PAYLOAD_BYTES = 256
MAX_ATTEMPTS = 5  # push_claim (migration 0016) has the same limit
_GONE = frozenset({404, 410})
_RETRY = frozenset({408, 429})

_CLAIM = text(
    "SELECT id, session_id, kind, group_id, object_id, attempts, endpoint, p256dh, auth "
    "FROM push_claim(:limit, CAST(:idle AS double precision) * interval '1 second')"
)
_DONE = text("SELECT push_done(:id)")
_GONE_QUERY = text("SELECT push_gone(:id, :endpoint)")


def payload(row: Any) -> bytes:
    """A kind and two ids, nothing else, padded with spaces to ``PAYLOAD_BYTES``."""
    document = json.dumps(
        {
            "v": 1,
            "kind": row["kind"],
            "group_id": str(row["group_id"]),
            "id": str(row["object_id"]),
        },
        separators=(",", ":"),
    ).encode()
    if len(document) >= PAYLOAD_BYTES:
        raise ValueError("the payload does not fit")
    return document.ljust(PAYLOAD_BYTES, b" ")


class PushSender:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        origins: PushOrigins,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TOTAL_TIMEOUT_SECONDS,
    ) -> None:
        """``transport`` and ``timeout`` are test injection points."""
        self.sm = sessionmaker
        self.origins = origins
        self.timeout = timeout
        self.transport = transport or httpx.AsyncHTTPTransport(
            verify=True, trust_env=False, retries=0
        )

    async def aclose(self) -> None:
        await self.transport.aclose()

    async def _post(self, endpoint: str, body: bytes) -> int:
        """The status of one attempt. The timeout bounds the whole of it."""
        request = httpx.Request(
            "POST",
            endpoint,
            content=body,
            headers={
                "TTL": str(TTL_SECONDS),
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
            },
            extensions={
                "timeout": {
                    "connect": CONNECT_TIMEOUT_SECONDS,
                    "read": self.timeout,
                    "write": self.timeout,
                    "pool": CONNECT_TIMEOUT_SECONDS,
                }
            },
        )
        async with asyncio.timeout(self.timeout):
            response = await self.transport.handle_async_request(request)
            await response.aclose()  # unread
        return response.status_code

    async def _record(self, query: Any, object_id: Any, **params: Any) -> None:
        async with self.sm() as s, s.begin():
            await s.execute(query, {"id": object_id, **params})

    async def _deliver(self, row: Any) -> None:
        # Checked again: the operator may have removed the origin since the subscription.
        if not self.origins.allows(row["endpoint"]):
            await self._record(_DONE, row["id"])
            return
        message = payload(row)  # outside the try: too long is a defect, not a bad key
        try:
            body = webpush.encrypt(message, row["p256dh"], row["auth"])
        except ValueError:  # stored keys are checked on the way in
            await self._record(_DONE, row["id"])
            return
        try:
            status = await self._post(row["endpoint"], body)
        except Exception as exc:  # noqa: BLE001 - whatever the network raises, try again
            logger.warning("push delivery failed (%s)", type(exc).__name__)
            status = None
        if status in _GONE:
            await self._record(_GONE_QUERY, row["session_id"], endpoint=row["endpoint"])
        elif status is None or status in _RETRY or 500 <= status < 600:
            # The claim has set the next attempt already.
            if row["attempts"] >= MAX_ATTEMPTS:
                await self._record(_DONE, row["id"])
        else:  # delivered (2xx), or an answer that no retry will change
            await self._record(_DONE, row["id"])

    async def send_once(self) -> int:
        """Claim one batch and send it; returns the number of claimed notices."""
        # Committed before any HTTP.
        async with self.sm() as s, s.begin():
            params = {"limit": BATCH_SIZE, "idle": tokens.REFRESH_TTL}
            rows = (await s.execute(_CLAIM, params)).mappings().all()
        slots = asyncio.Semaphore(CONCURRENCY)

        async def one(row: Any) -> None:
            async with slots:
                try:
                    await self._deliver(row)
                except Exception as exc:  # noqa: BLE001 - one notice cannot stop the others
                    logger.warning("push delivery not recorded (%s)", type(exc).__name__)

        await asyncio.gather(*(one(row) for row in rows))
        return len(rows)

    async def run(
        self, interval: float = INTERVAL_SECONDS, round_timeout: float = ROUND_TIMEOUT_SECONDS
    ) -> None:
        """Send every ``interval`` seconds until cancelled."""
        while True:
            await asyncio.sleep(interval)
            try:
                async with asyncio.timeout(round_timeout):
                    await self.send_once()
            except Exception as exc:  # noqa: BLE001 - the sender must survive any outage
                # Class name only: the message can contain the database URL.
                logger.warning("push round failed (%s)", type(exc).__name__)
