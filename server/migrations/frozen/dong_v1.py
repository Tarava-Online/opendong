"""FROZEN copy of the version 1 dong engine (ADR-0007), for the backfill of 0010_ledger.

Copied from ``app/ledger/engine.py`` with the helpers of ``app/ledger/checks.py``. A later
change of the engine must never alter what the migration replays, so this file is not edited
and imports nothing from ``app``. ``tests/test_ledger_migration.py`` runs
``contract/test-vectors/dong.json`` against it.
"""

import uuid
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

GuestMode = Literal["self", "sponsor", "shared"]
GUEST_MODES = ("self", "sponsor", "shared")
MIN_WEIGHT = 1
MAX_WEIGHT = 1000


def require_int(value: object, name: str) -> int:
    """``bool`` is a subclass of ``int`` and is refused like any other type."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int")
    return value


def require_non_negative(value: object, name: str) -> int:
    number = require_int(value, name)
    if number < 0:
        raise ValueError(f"{name} must not be negative")
    return number


def require_uuid(value: object, name: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise ValueError(f"{name} must be a UUID")
    return value


@dataclass(frozen=True)
class Attendance:
    person_id: uuid.UUID
    weight_permille: int
    bearer_person_id: uuid.UUID


@dataclass(frozen=True)
class Guest:
    guest_id: uuid.UUID
    weight_permille: int
    mode: GuestMode
    sponsor_person_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Payment:
    """What one payer paid in total over the live expenses."""

    person_id: uuid.UUID
    amount: int


@dataclass(frozen=True)
class DongInput:
    attendances: Sequence[Attendance]
    guests: Sequence[Guest] = ()
    payments: Sequence[Payment] = ()


@dataclass(frozen=True)
class AttendanceShare:
    person_id: uuid.UUID
    share: int


@dataclass(frozen=True)
class GuestShare:
    """The final share of a guest; 0 for a ``shared`` guest."""

    guest_id: uuid.UUID
    share: int


@dataclass(frozen=True)
class PersonResult:
    """One payer or bearer (a sponsor bears their guests). ``net = paid - charged``.

    The effect on the group balance is ``net - guest_held``.
    """

    person_id: uuid.UUID
    paid: int
    charged: int
    guest_held: int
    net: int


@dataclass(frozen=True)
class GuestDue:
    guest_id: uuid.UUID
    creditor_person_id: uuid.UUID
    amount: int


@dataclass(frozen=True)
class DongResult:
    total: int
    attendance_shares: tuple[AttendanceShare, ...]
    guest_shares: tuple[GuestShare, ...]
    persons: tuple[PersonResult, ...]
    # By guest id; the parts of one guest in the order they were assigned.
    guest_dues: tuple[GuestDue, ...]


def split(total: int, participants: Iterable[tuple[uuid.UUID, int]]) -> dict[uuid.UUID, int]:
    """Largest-remainder split of ``total`` over ``(id, weight)`` pairs.

    The result sums to ``total`` and is keyed in id order. At least one participant is
    required, ids are unique and weights are positive ints.
    """
    require_non_negative(total, "total")
    weights: dict[uuid.UUID, int] = {}
    for participant_id, weight in participants:
        require_uuid(participant_id, "participant id")
        if require_int(weight, "weight") < 1:
            raise ValueError("weight must be positive")
        if participant_id in weights:
            raise ValueError("duplicate participant id")
        weights[participant_id] = weight
    if not weights:
        raise ValueError("a split needs at least one participant")

    weight_sum = sum(weights.values())
    order = sorted(weights, key=str)
    shares: dict[uuid.UUID, int] = {}
    remainders: dict[uuid.UUID, int] = {}
    for participant_id in order:
        shares[participant_id], remainders[participant_id] = divmod(
            total * weights[participant_id], weight_sum
        )
    left = total - sum(shares.values())
    for participant_id in sorted(order, key=lambda i: (-remainders[i], str(i)))[:left]:
        shares[participant_id] += 1
    return shares


def _require_unique(ids: Iterable[Hashable], name: str) -> None:
    seen: set[Hashable] = set()
    for value in ids:
        if value in seen:
            raise ValueError(f"duplicate {name}")
        seen.add(value)


def _require_weight(value: object) -> None:
    if not MIN_WEIGHT <= require_int(value, "weight_permille") <= MAX_WEIGHT:
        raise ValueError(f"weight_permille must be {MIN_WEIGHT}..{MAX_WEIGHT}")


def _validate(
    attendances: Sequence[Attendance], guests: Sequence[Guest], payments: Sequence[Payment]
) -> None:
    if not attendances:
        raise ValueError("at least one attendance is required")
    for attendance in attendances:
        require_uuid(attendance.person_id, "person_id")
        require_uuid(attendance.bearer_person_id, "bearer_person_id")
        _require_weight(attendance.weight_permille)
    for guest in guests:
        require_uuid(guest.guest_id, "guest_id")
        _require_weight(guest.weight_permille)
        if guest.mode not in GUEST_MODES:
            raise ValueError("unknown guest mode")
        if guest.mode == "sponsor":
            require_uuid(guest.sponsor_person_id, "sponsor_person_id")
        elif guest.sponsor_person_id is not None:
            raise ValueError("only a sponsor guest has a sponsor_person_id")
    for payment in payments:
        require_uuid(payment.person_id, "payer person_id")
        require_non_negative(payment.amount, "amount")
    _require_unique((a.person_id for a in attendances), "attendance")
    _require_unique((g.guest_id for g in guests), "guest id")
    _require_unique((p.person_id for p in payments), "payer id")


def _assign_guest_dues(
    guest_amounts: Sequence[tuple[uuid.UUID, int]], nets: dict[uuid.UUID, int]
) -> tuple[GuestDue, ...]:
    """Step 7. ``guest_amounts`` are the shares of the ``self`` guests in id order.

    The positive nets always cover them: all nets together equal the sum of these shares.
    """
    open_credit = {person: net for person, net in nets.items() if net > 0}
    dues: list[GuestDue] = []
    for guest_id, remainder in guest_amounts:
        while remainder > 0:
            creditor = min(open_credit, key=lambda p: (-open_credit[p], str(p)))
            amount = min(remainder, open_credit[creditor])
            dues.append(GuestDue(guest_id, creditor, amount))
            remainder -= amount
            open_credit[creditor] -= amount
    return tuple(dues)


def compute(data: DongInput) -> DongResult:
    """Compute every share, each payer's and bearer's totals and the guest dues.

    Raises ``ValueError`` on invalid input. A total of 0 is valid.
    """
    attendances = tuple(data.attendances)
    guests = tuple(data.guests)
    payments = tuple(data.payments)
    _validate(attendances, guests, payments)
    attendances = tuple(sorted(attendances, key=lambda a: str(a.person_id)))
    guests = tuple(sorted(guests, key=lambda g: str(g.guest_id)))

    total = sum(p.amount for p in payments)
    attendee_weights = [(a.person_id, a.weight_permille) for a in attendances]
    # An id used by both an attendee and a guest is refused here as a duplicate participant.
    first = split(total, attendee_weights + [(g.guest_id, g.weight_permille) for g in guests])
    redistributed = split(
        sum(first[g.guest_id] for g in guests if g.mode == "shared"), attendee_weights
    )

    attendance_shares = tuple(
        AttendanceShare(a.person_id, first[a.person_id] + redistributed[a.person_id])
        for a in attendances
    )
    guest_shares = tuple(
        GuestShare(g.guest_id, 0 if g.mode == "shared" else first[g.guest_id]) for g in guests
    )

    paid = {p.person_id: p.amount for p in payments}
    charged: dict[uuid.UUID, int] = {}
    for attendance, line in zip(attendances, attendance_shares, strict=True):
        bearer = attendance.bearer_person_id
        charged[bearer] = charged.get(bearer, 0) + line.share
    for guest in guests:
        if guest.sponsor_person_id is not None:
            sponsor = guest.sponsor_person_id
            charged[sponsor] = charged.get(sponsor, 0) + first[guest.guest_id]

    people = sorted(paid.keys() | charged.keys(), key=str)
    nets = {p: paid.get(p, 0) - charged.get(p, 0) for p in people}
    dues = _assign_guest_dues(
        [(g.guest_id, first[g.guest_id]) for g in guests if g.mode == "self"], nets
    )
    held: dict[uuid.UUID, int] = {}
    for due in dues:
        held[due.creditor_person_id] = held.get(due.creditor_person_id, 0) + due.amount

    return DongResult(
        total=total,
        attendance_shares=attendance_shares,
        guest_shares=guest_shares,
        persons=tuple(
            PersonResult(p, paid.get(p, 0), charged.get(p, 0), held.get(p, 0), nets[p])
            for p in people
        ),
        guest_dues=dues,
    )
