"""Dates, the derived phase and what the caller may do (ADR-0005). No database access."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

# v1 has one timezone for every group; "today" always means the date there.
TIMEZONE = ZoneInfo("Asia/Tehran")
EDITABLE = ("draft", "scheduled")

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


def today(clock: Clock) -> date:
    """The one place that turns the (timezone-aware) clock into the date the rules use."""
    return clock().astimezone(TIMEZONE).date()


def phase_of(status: str, start: date, end: date | None, on: date) -> str:
    """The SQL of the list filter in ``service.py`` says the same."""
    if status != "scheduled":
        return status
    if on < start:
        return "upcoming"
    return "active" if on <= (end or start) else "past"


def capabilities(
    manages: bool, status: str, start: date, on: date, *, has_expenses: bool = False
) -> dict[str, bool]:
    """``has_expenses``: a live expense exists, which keeps the event from being cancelled."""
    editable = manages and status in EDITABLE
    return {
        "can_manage": manages,
        "can_edit": editable,
        "can_publish": manages and status == "draft",
        "can_cancel": editable and not has_expenses,
        "can_finalize": manages and status == "scheduled" and start <= on,
        "can_delete": manages and status == "draft",
        # The database may still refuse: someone left, or a guest due is marked received.
        "can_reopen": manages and status == "finalized",
        "can_edit_cover": manages and status != "cancelled",
        "can_remove_cover": manages,
    }
