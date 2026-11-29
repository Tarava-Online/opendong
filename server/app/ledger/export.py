"""The ledger keys of the data export (ADR-0007), in the caller's ``user_session``.

The three functions cover every membership of the caller, the left ones too, and cut every row
down to the caller's own side in the database.
"""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LINES = text("SELECT group_id, kind, account, amount, created_at FROM my_ledger_line_export()")
_TRANSFERS = text(
    "SELECT group_id, kind, direction, amount, status, note, created_at, decided_at "
    "FROM my_transfer_export()"
)
_DEBTS = text(
    "SELECT group_id, direction, amount, status, note, created_at, decided_at FROM my_debt_export()"
)


async def export_ledger(s: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    document: dict[str, list[dict[str, Any]]] = {}
    for key, statement in (("ledger_lines", _LINES), ("transfers", _TRANSFERS), ("debts", _DEBTS)):
        document[key] = [dict(r) for r in (await s.execute(statement)).mappings().all()]
    return document
