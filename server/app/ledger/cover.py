"""Fund first (ADR-0007): how much of a member's deposit pays their debt from events."""

from app.ledger.checks import require_int, require_non_negative


def due(balance: int, personal: int, paid_net: int) -> int:
    """The debt a deposit may cover.

    ``personal`` is the effect of accepted personal debts on the balance; ``paid_net`` is the
    confirmed payments sent minus those received. The result is never larger than the net debt
    and never includes an unpaid personal debt.
    """
    require_int(balance, "balance")
    require_int(personal, "personal")
    require_int(paid_net, "paid_net")
    open_pd = min(0, personal + max(0, paid_net))  # personal debt not yet paid
    return max(0, -(balance - open_pd))


def cover(deposit: int, pending_refunds: int, due: int) -> int:
    """The amount to cover now; pending refunds reserve their part of the deposit."""
    require_non_negative(deposit, "deposit")
    require_non_negative(pending_refunds, "pending_refunds")
    require_non_negative(due, "due")
    return max(0, min(deposit - pending_refunds, due))
