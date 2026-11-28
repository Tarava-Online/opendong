"""The open-state check before an account is deleted (ADR-0007)."""

import uuid
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_OPEN_STATE = text("SELECT app_member_open_state(:p)")


class BalanceGuard(Protocol):
    async def is_open(self, session: AsyncSession, person_id: uuid.UUID) -> bool:
        """Whether the caller has an open state in the group the session is bound to.

        ``person_id`` is the caller's. Called inside the deletion transaction, with the group
        locked and the caller still a member.
        """
        ...


class LedgerBalanceGuard:
    """Asks the database. Anything but a clear "no" counts as open."""

    async def is_open(self, session: AsyncSession, person_id: uuid.UUID) -> bool:
        return (await session.execute(_OPEN_STATE, {"p": person_id})).scalar_one() is not False
