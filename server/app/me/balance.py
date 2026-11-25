"""The balance check before an account is deleted. E5 wires the real ledger (DONG-37)."""

import uuid
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession


class BalanceGuard(Protocol):
    async def balance(self, session: AsyncSession, user_id: uuid.UUID) -> int:
        """The user's open balance; 0 means settled.

        Called inside the deletion transaction (user row locked, ``app.user_id`` set).
        """
        ...


class NoLedgerBalanceGuard:
    """There is no ledger yet, so every user is settled."""

    async def balance(self, session: AsyncSession, user_id: uuid.UUID) -> int:
        return 0
