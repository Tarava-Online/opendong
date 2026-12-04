"""Outgoing mail: a tiny transport interface, an SMTP and a console backend, message texts."""

import logging
from typing import Protocol

logger = logging.getLogger("opendong.mail")


class Mailer(Protocol):
    async def send(self, to: str, subject: str, body: str, html: str | None = None) -> None:
        """Deliver one message: plain text, plus ``html`` as an alternative. Raises on failure."""
        ...


async def send_quietly(
    mailer: Mailer, to: str, subject: str, body: str, html: str | None = None
) -> None:
    """Send from a background task: a failure is logged without address or content."""
    try:
        await mailer.send(to, subject, body, html)
    except Exception as exc:  # noqa: BLE001 - a mail outage must never break the request
        logger.warning("mail send failed (%s)", type(exc).__name__)
