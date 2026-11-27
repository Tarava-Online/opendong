"""The expense keys of the data export (ADR-0006), in the caller's ``user_session``.

Both functions cover every membership of the caller and cut every row down to the caller's own
data in the database.
"""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_PAID = text(
    "SELECT group_id, event_id, expense_id, title, category, my_amount, created_at, "
    "deleted_at FROM my_expense_paid_export()"
)
_ENTRIES = text(
    "SELECT group_id, event_id, expense_id, version, action, at, content "
    "FROM my_expense_entry_export()"
)


async def export_expenses(s: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    paid = (await s.execute(_PAID)).mappings().all()
    entries = (await s.execute(_ENTRIES)).mappings().all()
    return {
        "expenses_paid": [dict(r) for r in paid],
        "expense_entries": [dict(r) for r in entries],
    }
