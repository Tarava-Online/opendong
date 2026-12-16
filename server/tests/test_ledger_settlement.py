"""Settlement plan, pending items and fund cover (ADR-0007): shared vectors, properties and
input checks. No database."""

import json
import random
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.ledger.cover import cover, due
from app.ledger.settlement import PendingItem, Transfer, apply_pending, plan

VECTORS = json.loads(
    (
        Path(__file__).resolve().parents[2] / "contract" / "test-vectors" / "settlement.json"
    ).read_text()
)
CASES = 2000
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def uid(number: int) -> uuid.UUID:
    return uuid.UUID(int=number)


A, B, C = uid(0xA), uid(0xB), uid(0xC)


def _cases(section: str):
    return pytest.mark.parametrize(
        "vector", VECTORS[section], ids=[v["name"] for v in VECTORS[section]]
    )


def _optional_uuid(value: str | None) -> uuid.UUID | None:
    return None if value is None else uuid.UUID(value)


def _by_uuid(values: dict[str, int]) -> dict[uuid.UUID, int]:
    return {uuid.UUID(k): v for k, v in values.items()}


@_cases("plan")
def test_plan_vector(vector: dict) -> None:
    data = vector["input"]
    transfers = plan(
        _by_uuid(data["balances"]),
        data["free_cash"],
        {uuid.UUID(i) for i in data["inactive"]},
        {uuid.UUID(p): uuid.UUID(b) for p, b in data.get("bearers", {}).items()},
    )
    assert transfers == [
        Transfer(
            _optional_uuid(t["from"]),
            uuid.UUID(t["to"]),
            t["amount"],
            household=t.get("household", False),
        )
        for t in vector["expected"]
    ]


@_cases("apply_pending")
def test_apply_pending_vector(vector: dict) -> None:
    data = vector["input"]
    items = [
        PendingItem(
            id=uuid.UUID(i["id"]),
            kind=i["kind"],
            created_at=datetime.fromisoformat(i["created_at"]),
            amount=i["amount"],
            from_person_id=_optional_uuid(i["from"]),
            to_person_id=_optional_uuid(i["to"]),
        )
        for i in data["pending"]
    ]
    balances, free_cash = apply_pending(
        _by_uuid(data["balances"]), data["free_cash"], _by_uuid(data["due"]), items
    )
    assert balances == _by_uuid(vector["expected"]["balances"])
    assert free_cash == vector["expected"]["free_cash"]


@_cases("due")
def test_due_vector(vector: dict) -> None:
    assert due(**vector["input"]) == vector["expected"]


@_cases("cover")
def test_cover_vector(vector: dict) -> None:
    assert cover(**vector["input"]) == vector["expected"]


def test_vector_names_are_unique() -> None:
    for section in ("plan", "apply_pending", "due", "cover"):
        assert len({v["name"] for v in VECTORS[section]}) == len(VECTORS[section])
        assert all(v["why"] for v in VECTORS[section])


# ---------------------------------------------------------------- properties


def _random_ledger(rng: random.Random) -> tuple[dict[uuid.UUID, int], int]:
    """Balances with ``sum == free_cash >= 0``. Small amounts make ties and exact pairs."""
    top = rng.choice([3, 20, 1000, 10**14])
    people = [uid(rng.getrandbits(128)) for _ in range(rng.randint(1, 10))]
    balances = {p: rng.choice([0, rng.randint(-top, top)]) for p in people}
    total = sum(balances.values())
    if total < 0:
        balances[uid(rng.getrandbits(128))] = -total + rng.choice([0, rng.randint(0, top)])
    elif total and rng.random() < 0.4:  # no free cash
        balances[uid(rng.getrandbits(128))] = -total
    return balances, sum(balances.values())


def _shuffled(rng: random.Random, values: dict) -> dict:
    return dict(rng.sample(list(values.items()), len(values)))


def _check_plan(balances: dict, free_cash: int, inactive: set) -> None:
    transfers = plan(balances, free_cash, inactive)
    left, fund = dict(balances), free_cash
    for transfer in transfers:
        assert transfer.amount > 0
        assert transfer.to_person_id is not None  # the fund never receives
        assert balances[transfer.to_person_id] > 0  # no receiver is a debtor
        left[transfer.to_person_id] -= transfer.amount
        if transfer.from_person_id is None:
            fund -= transfer.amount
        else:
            assert balances[transfer.from_person_id] < 0  # no payer is a creditor
            left[transfer.from_person_id] += transfer.amount
    assert fund == 0
    assert all(value == 0 for value in left.values())

    parties = sum(1 for b in balances.values() if b) + (1 if free_cash else 0)
    assert len(transfers) <= max(0, parties - 1)

    # Fund transfers come first, and no inactive creditor is paid before an active one.
    from_fund = [t.from_person_id is None for t in transfers]
    assert from_fund == sorted(from_fund, reverse=True)
    fund_order = [t.to_person_id in inactive for t in transfers if t.from_person_id is None]
    assert fund_order == sorted(fund_order)
    if any(fund_order):
        funded = {t.to_person_id for t in transfers if t.from_person_id is None}
        assert {p for p, b in balances.items() if b > 0 and p not in inactive} <= funded


def test_property_plan() -> None:
    rng = random.Random(3)  # noqa: S311
    for _ in range(CASES):
        balances, free_cash = _random_ledger(rng)
        inactive = {p for p in balances if rng.random() < 0.3}
        before = dict(balances)
        _check_plan(balances, free_cash, inactive)
        assert balances == before
        assert plan(_shuffled(rng, balances), free_cash, inactive) == plan(
            balances, free_cash, inactive
        )


def test_property_plan_with_households() -> None:
    rng = random.Random(5)  # noqa: S311
    marked = 0
    for _ in range(CASES):
        balances, free_cash = _random_ledger(rng)
        people = list(balances)
        heads = rng.sample(people, rng.randint(1, len(people)))
        bearers = {p: p if p in heads else rng.choice(heads) for p in people}
        transfers = plan(balances, free_cash, frozenset(), bearers)
        left, fund = dict(balances), free_cash
        for t in transfers:
            same = t.from_person_id is not None and (
                bearers[t.from_person_id] == bearers[t.to_person_id]
            )
            assert t.household == same
            # Who receives is a creditor of the journal and who pays a debtor: never a bearer
            # in their place.
            assert 0 < t.amount <= left[t.to_person_id]
            left[t.to_person_id] -= t.amount
            if t.from_person_id is None:
                fund -= t.amount
            else:
                assert t.amount <= -left[t.from_person_id]
                left[t.from_person_id] += t.amount
            marked += t.household
        assert not any(left.values())
        assert fund == 0
        parties = sum(1 for b in balances.values() if b) + (free_cash > 0)
        assert len(transfers) <= max(0, parties - 1)
        assert transfers == plan(
            _shuffled(rng, balances), free_cash, frozenset(), _shuffled(rng, bearers)
        )
    assert marked


def test_everyone_for_themself_is_the_plan_without_households() -> None:
    rng = random.Random(6)  # noqa: S311
    for _ in range(CASES // 4):
        balances, free_cash = _random_ledger(rng)
        alone = {p: p for p in balances}
        assert plan(balances, free_cash, frozenset(), alone) == plan(balances, free_cash)


def _random_pending(rng: random.Random, balances: dict) -> list[PendingItem]:
    people = list(balances) + [uid(rng.getrandbits(128))]  # one with no balance
    debtors = [p for p, b in balances.items() if b < 0] or people
    creditors = [p for p, b in balances.items() if b > 0] or people
    top = max([abs(b) for b in balances.values()] + [1])
    items = []
    for _ in range(rng.randint(0, 12)):
        kind = rng.choice(["payment", "payout", "deposit"])
        sender = rng.choice(debtors if rng.random() < 0.7 else people)
        receiver = rng.choice(creditors if rng.random() < 0.7 else people)
        if kind == "payment" and sender == receiver:
            continue
        items.append(
            PendingItem(
                id=uid(rng.getrandbits(128)),
                kind=kind,
                created_at=T0 + timedelta(seconds=rng.randint(0, 3)),
                amount=rng.randint(0, 2 * top),
                from_person_id=None if kind == "payout" else sender,
                to_person_id=None if kind == "deposit" else receiver,
            )
        )
    return items


def test_property_apply_pending() -> None:
    rng = random.Random(4)  # noqa: S311
    for _ in range(CASES):
        balances, free_cash = _random_ledger(rng)
        limits = {
            p: rng.choice([0, max(0, -b), rng.randint(0, max(0, -b))]) for p, b in balances.items()
        }
        items = _random_pending(rng, balances)
        inputs = (dict(balances), dict(limits), list(items))

        result, fund = apply_pending(balances, free_cash, limits, items)

        assert (balances, limits, items) == inputs
        assert set(result) == set(balances)
        assert sum(result.values()) == fund >= 0
        deposited: dict[uuid.UUID, int] = {}
        for item in items:
            if item.kind == "deposit":
                deposited[item.from_person_id] = deposited.get(item.from_person_id, 0) + item.amount
        for person, old in balances.items():
            new = result[person]
            # What is open only shrinks: no sign changes and nothing new appears.
            if old > 0:
                assert 0 <= new <= old
            elif old < 0:
                assert old <= new <= 0
            else:
                assert new == 0
        # Only deposits add free cash, and never more than due or what was deposited.
        assert fund - free_cash <= sum(
            min(amount, limits.get(person, 0)) for person, amount in deposited.items()
        )

        assert apply_pending(
            _shuffled(rng, balances),
            free_cash,
            _shuffled(rng, limits),
            rng.sample(items, len(items)),
        ) == (result, fund)

        # The adjusted ledger is a valid input of the plan.
        _check_plan(result, fund, set())


def test_property_due_and_cover() -> None:
    rng = random.Random(5)  # noqa: S311
    for _ in range(CASES):
        balance, personal, paid_net = (rng.randint(-100, 100) for _ in range(3))
        limit = due(balance, personal, paid_net)
        assert 0 <= limit <= max(0, -balance)
        deposit, refunds = rng.randint(0, 150), rng.randint(0, 150)
        amount = cover(deposit, refunds, limit)
        assert 0 <= amount <= limit
        assert amount <= max(0, deposit - refunds)


# ---------------------------------------------------------------- validation


@pytest.mark.parametrize(
    ("balances", "free_cash"),
    [
        ({A: -1, B: 0}, -1),  # negative free cash
        ({A: 5, B: -5}, 1),  # sum differs
        ({A: 5}, 0),
        ({}, 1),
        ({A: True}, 1),
        ({A: 1.0}, 1),
        ({A: 1}, True),
        ({str(A): 0}, 0),
    ],
)
def test_invalid_ledger(balances: dict, free_cash: int) -> None:
    with pytest.raises(ValueError):
        plan(balances, free_cash)
    with pytest.raises(ValueError):
        apply_pending(balances, free_cash, {}, [])


def test_empty_ledger() -> None:
    assert plan({}, 0) == []
    assert apply_pending({}, 0, {}, []) == ({}, 0)


PAYMENT = PendingItem(uid(1), "payment", T0, 5, from_person_id=A, to_person_id=B)
PAYOUT = PendingItem(uid(2), "payout", T0, 5, to_person_id=B)
DEPOSIT = PendingItem(uid(3), "deposit", T0, 5, from_person_id=A)

INVALID_PENDING = {
    "unknown kind": [replace(PAYMENT, kind="refund")],
    "duplicate id": [PAYMENT, replace(DEPOSIT, id=PAYMENT.id)],
    "negative amount": [replace(PAYMENT, amount=-1)],
    "amount bool": [replace(PAYMENT, amount=True)],
    "id str": [replace(PAYMENT, id=str(uid(1)))],
    "naive time": [replace(PAYMENT, created_at=datetime(2026, 1, 1))],
    "time str": [replace(PAYMENT, created_at="2026-01-01T00:00:00+00:00")],
    "payment to self": [replace(PAYMENT, to_person_id=A)],
    "payment without sender": [replace(PAYMENT, from_person_id=None)],
    "payment without receiver": [replace(PAYMENT, to_person_id=None)],
    "payout with sender": [replace(PAYOUT, from_person_id=A)],
    "payout without receiver": [replace(PAYOUT, to_person_id=None)],
    "deposit with receiver": [replace(DEPOSIT, to_person_id=B)],
    "deposit without sender": [replace(DEPOSIT, from_person_id=None)],
}


@pytest.mark.parametrize("items", INVALID_PENDING.values(), ids=INVALID_PENDING.keys())
def test_invalid_pending(items: list) -> None:
    with pytest.raises(ValueError):
        apply_pending({A: -5, B: 5}, 0, {A: 5}, items)


@pytest.mark.parametrize("limits", [{A: -1}, {A: True}, {A: 1.5}, {str(A): 1}])
def test_invalid_due_map(limits: dict) -> None:
    with pytest.raises(ValueError):
        apply_pending({A: -5, B: 5}, 0, limits, [DEPOSIT])


def test_items_of_people_without_a_balance_count_as_nothing() -> None:
    items = [replace(PAYMENT, from_person_id=C), replace(DEPOSIT, from_person_id=C)]
    assert apply_pending({A: -5, B: 5}, 0, {C: 5}, items) == ({A: -5, B: 5}, 0)


@pytest.mark.parametrize("args", [(True, 0, 0), (0, 1.0, 0), (0, 0, None)])
def test_invalid_due(args: tuple) -> None:
    with pytest.raises(ValueError):
        due(*args)


@pytest.mark.parametrize("args", [(-1, 0, 0), (0, -1, 0), (0, 0, -1), (True, 0, 0), (1.0, 0, 0)])
def test_invalid_cover(args: tuple) -> None:
    with pytest.raises(ValueError):
        cover(*args)
