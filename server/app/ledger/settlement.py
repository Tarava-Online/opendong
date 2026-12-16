"""The settlement plan (ADR-0007, "Settlement plan"). Behaviour is fixed by
``contract/test-vectors/settlement.json``.

A balance is what the group owes a member; ``sum(balances) == free_cash >= 0``. Every "ties
by id" means the lowercase canonical UUID string, ascending: ``str(uuid)``.
"""

import uuid
from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.ledger.checks import require_int, require_non_negative, require_uuid

PendingKind = Literal["payment", "payout", "deposit"]


@dataclass(frozen=True)
class Transfer:
    """One suggested transfer. ``from_person_id`` is None when the fund pays. ``household``
    marks one between two people with the same bearer."""

    from_person_id: uuid.UUID | None
    to_person_id: uuid.UUID
    amount: int
    household: bool = False


@dataclass(frozen=True)
class PendingItem:
    """A pending transfer. The fund side is None: a ``payment`` has both people, a ``payout``
    only the receiver and a ``deposit`` only the sender. Pending refunds change no balance and
    no free cash, so they are not passed here."""

    id: uuid.UUID
    kind: PendingKind
    created_at: datetime
    amount: int
    from_person_id: uuid.UUID | None = None
    to_person_id: uuid.UUID | None = None


def _check_ledger(balances: Mapping[uuid.UUID, int], free_cash: int) -> None:
    require_non_negative(free_cash, "free_cash")
    for person, balance in balances.items():
        require_uuid(person, "person id")
        require_int(balance, "balance")
    if sum(balances.values()) != free_cash:
        raise ValueError("the balances must sum to free_cash")


def _largest_first(amounts: Mapping[uuid.UUID, int]) -> list[uuid.UUID]:
    return sorted(amounts, key=lambda p: (-amounts[p], str(p)))


def _by_household(
    people: Iterable[uuid.UUID], bearers: Mapping[uuid.UUID, uuid.UUID]
) -> list[list[uuid.UUID]]:
    """The people grouped by bearer, in the order of the bearer's id. Who has no bearer in
    ``bearers`` bears the own share."""
    households: dict[uuid.UUID, list[uuid.UUID]] = {}
    for person in people:
        households.setdefault(bearers.get(person, person), []).append(person)
    return [households[bearer] for bearer in sorted(households, key=str)]


def plan(
    balances: Mapping[uuid.UUID, int],
    free_cash: int,
    inactive: Set[uuid.UUID] = frozenset(),
    bearers: Mapping[uuid.UUID, uuid.UUID] | None = None,
) -> list[Transfer]:
    """Transfers that bring every balance and the free cash to zero.

    At most ``n - 1`` transfers for ``n`` non-zero parties, the fund included. ``inactive``
    only changes the order in which the fund pays.

    ``bearers`` maps a person to who bears their share. Debts and credits of people with the
    same bearer are set off first, as ``household`` transfers, so no other transfer has both
    sides in one household. The balances stay per person: whoever receives is a creditor of
    the journal, never a bearer in their place.
    """
    _check_ledger(balances, free_cash)
    for person, bearer in (bearers or {}).items():
        require_uuid(person, "person id")
        require_uuid(bearer, "bearer id")
    credit = {p: b for p, b in balances.items() if b > 0}
    debt = {p: -b for p, b in balances.items() if b < 0}
    transfers: list[Transfer] = []

    def pay(
        sender: uuid.UUID | None, receiver: uuid.UUID, amount: int, household: bool = False
    ) -> None:
        transfers.append(Transfer(sender, receiver, amount, household))
        credit[receiver] -= amount
        if not credit[receiver]:
            del credit[receiver]
        if sender is not None:
            debt[sender] -= amount
            if not debt[sender]:
                del debt[sender]

    # 0. Inside each household: the largest debtor and the largest creditor.
    for household in _by_household(balances, bearers or {}):
        while True:
            debtors = {p: debt[p] for p in household if p in debt}
            creditors = {p: credit[p] for p in household if p in credit}
            if not debtors or not creditors:
                break
            debtor, creditor = _largest_first(debtors)[0], _largest_first(creditors)[0]
            pay(debtor, creditor, min(debt[debtor], credit[creditor]), household=True)

    # 1. The fund pays: active creditors first, then largest first.
    fund = free_cash
    for creditor in sorted(credit, key=lambda p: (p in inactive, -credit[p], str(p))):
        if not fund:
            break
        amount = min(fund, credit[creditor])
        pay(None, creditor, amount)
        fund -= amount

    # 2. Exact pairs.
    for debtor in _largest_first(debt):
        matches = [c for c, amount in credit.items() if amount == debt[debtor]]
        if matches:
            pay(debtor, min(matches, key=str), debt[debtor])

    # 3. Greedy. The fund is used up, so debts and credits now have the same sum.
    while debt:
        debtor, creditor = _largest_first(debt)[0], _largest_first(credit)[0]
        pay(debtor, creditor, min(debt[debtor], credit[creditor]))
    return transfers


def _check_pending(items: list[PendingItem]) -> None:
    seen: set[uuid.UUID] = set()
    for item in items:
        require_uuid(item.id, "pending id")
        if item.id in seen:
            raise ValueError("duplicate pending id")
        seen.add(item.id)
        if not isinstance(item.created_at, datetime) or item.created_at.utcoffset() is None:
            raise ValueError("created_at must be a datetime with a time zone")
        require_non_negative(item.amount, "amount")
        if item.kind == "payment":
            require_uuid(item.from_person_id, "from_person_id")
            require_uuid(item.to_person_id, "to_person_id")
            if item.from_person_id == item.to_person_id:
                raise ValueError("a payment needs two different people")
        elif item.kind == "payout":
            require_uuid(item.to_person_id, "to_person_id")
            if item.from_person_id is not None:
                raise ValueError("a payout is paid by the fund")
        elif item.kind == "deposit":
            require_uuid(item.from_person_id, "from_person_id")
            if item.to_person_id is not None:
                raise ValueError("a deposit is received by the fund")
        else:
            raise ValueError("unknown pending kind")


def apply_pending(
    balances: Mapping[uuid.UUID, int],
    free_cash: int,
    due: Mapping[uuid.UUID, int],
    pending: Iterable[PendingItem],
) -> tuple[dict[uuid.UUID, int], int]:
    """Apply pending items oldest first, so that nobody is told to pay twice.

    A pending item only shrinks what is open: no balance changes its sign. ``due`` maps a
    person to the cover limit ``due(u)`` (missing means 0), which all pending deposits of that
    person use up together. A person who is not in ``balances`` has balance 0, so an item
    cannot count for them. The inputs are not changed.
    """
    _check_ledger(balances, free_cash)
    for person, limit in due.items():
        require_uuid(person, "person id")
        require_non_negative(limit, "due")
    items = list(pending)
    _check_pending(items)

    result = dict(balances)
    fund = free_cash
    due_left = dict(due)

    def debt_of(person: uuid.UUID) -> int:
        return max(0, -result.get(person, 0))

    def credit_of(person: uuid.UUID) -> int:
        return max(0, result.get(person, 0))

    for item in sorted(items, key=lambda i: (i.created_at, str(i.id))):
        sender, receiver = item.from_person_id, item.to_person_id
        if item.kind == "payment":
            counted = min(item.amount, debt_of(sender), credit_of(receiver))
            if counted:
                result[sender] += counted
                result[receiver] -= counted
        elif item.kind == "payout":
            counted = min(item.amount, credit_of(receiver), fund)
            if counted:
                result[receiver] -= counted
                fund -= counted
        else:
            # The cover it would cause. ``due`` was computed before any pending item, so the
            # remaining debt also limits it: an older pending payment may have paid it.
            counted = min(item.amount, due_left.get(sender, 0), debt_of(sender))
            if counted:
                result[sender] += counted
                due_left[sender] -= counted
                fund += counted

    _check_ledger(result, fund)
    return result, fund
