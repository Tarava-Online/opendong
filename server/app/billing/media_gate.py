"""The media gate (ADR-0011, "Media rules"): the Python adapter of the SQL rule.

The rule itself lives in the database (``media_gate_reason`` and ``media_upload_reason`` of
migration 0022). An upload path calls ``media_gate_reason`` with the session of the request before
it stores anything and refuses the upload when the answer is not ``None``. With enforcement off
the answer is always ``None``. The event guest exception (DONG-113) goes into the SQL function,
not here.
"""

import uuid
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MediaReason = Literal["locked", "not_paid"]

_REASON = text("SELECT media_upload_reason(:event_id)")


async def media_gate_reason(session: AsyncSession, event_id: uuid.UUID) -> MediaReason | None:
    """Why the caller of ``session`` (a tenant session) may not upload media to the event, or
    ``None`` when money does not stop them."""
    reason = (await session.execute(_REASON, {"event_id": event_id})).scalar_one()
    return reason
