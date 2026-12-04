"""The caller's own messages for the data export (``meExport``, ADR-0010). The host calls it in
the user session of the export, which has no group, so a group the user has left is included."""

from typing import Any

from sqlalchemy import text

_EXPORT = text(
    "SELECT group_id, kind, subject_id, body, created_at, edited_at, deleted_at FROM chat_export()"
)


async def export_chat_messages(s: Any) -> list[dict[str, Any]]:
    """Only ``sender_user_id = app_current_user_id()`` rows. A deleted message has no body."""
    return [dict(row) for row in (await s.execute(_EXPORT)).mappings().all()]
