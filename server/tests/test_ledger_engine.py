"""The dong engine (ADR-0007): shared vectors, properties and input checks. No database."""

import json
import random
import uuid
from dataclasses import replace
from pathlib import Path

import pytest

from app.ledger.engine import Attendance, DongInput, Guest, Payment, compute, split

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "contract" / "test-vectors" / "dong.json").read_text()
)["vectors"]
CASES = 2000


def uid(number: int) -> uuid.UUID:
    return uuid.UUID(int=number)


A, B, C, G = uid(0xA), uid(0xB), uid(0xC), uid(0x101)


def _optional_uuid(value: str | None) -> uuid.UUID | None:
    return None if value is None else uuid.UUID(value)


@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_vector(vector: dict) -> None:
    data = vector["input"]
    result = compute(
        DongInput(
            attendances=[
                Attendance(
                    uuid.UUID(a["person_id"]),
                    a["weight_permille"],
                    uuid.UUID(a["bearer_person_id"]),
                )
                for a in data["attendances"]
            ],
            guests=[
                Guest(
                    uuid.UUID(g["guest_id"]),
                    g["weight_permille"],
                    g["mode"],
                    _optional_uuid(g["sponsor_person_id"]),
                )
                for g in data["guests"]
            ],
            payments=[Payment(uuid.UUID(p["person_id"]), p["amount"]) for p in data["payments"]],
        )
    )
    actual = {
        "total": result.total,
        "attendance_shares": {str(s.person_id): s.share for s in result.attendance_shares},
        "guest_shares": {str(s.guest_id): s.share for s in result.guest_shares},
        "persons": {
            str(p.person_id): {
                "paid": p.paid,
                "charged": p.charged,
                "guest_held": p.guest_held,
                "net": p.net,
            }
            for p in result.persons
        },
        "guest_dues": [
            {
                "guest_id": str(d.guest_id),
                "creditor_person_id": str(d.creditor_person_id),
                "amount": d.amount,
            }
            for d in result.guest_dues
        ],
    }
    assert actual == vector["expected"]


def test_vector_names_are_unique() -> None:
    assert len({v["name"] for v in VECTORS}) == len(VECTORS)
    assert all(v["why"] for v in VECTORS)


# ---------------------------------------------------------------- properties


def _amount(rng: random.Random) -> int:
    return rng.choice(
        [0, rng.randint(0, 10), rng.randint(0, 10**6), rng.randint(0, 3 * 10**14), 3 * 10**14]
    )


def _random_input(rng: random.Random) -> DongInput:
    ids = [uid(rng.getrandbits(128)) for _ in range(20)]
    people, guest_ids = ids[:10], ids[10:]
    # Few distinct weights in some cases, so that equal remainders and ties happen.
    equal = rng.random() < 0.4

    def weight() -> int:
        return rng.choice([500, 1000]) if equal else rng.randint(1, 1000)

    attendances = [
        Attendance(p, weight(), p if rng.random() < 0.6 else rng.choice(people))
        for p in rng.sample(people, rng.randint(1, 7))
    ]
    guests = []
    for guest_id in rng.sample(guest_ids, rng.randint(0, 6)):
        mode = rng.choice(["self", "sponsor", "shared"])
        sponsor = rng.choice(attendances).person_id if mode == "sponsor" else None
        guests.append(Guest(guest_id, weight(), mode, sponsor))
    payments = [Payment(p, _amount(rng)) for p in rng.sample(people, rng.randint(0, 5))]
    return DongInput(attendances, guests, payments)


def test_property_split() -> None:
    rng = random.Random(1)  # noqa: S311
    for _ in range(CASES):
        participants = [
            (uid(rng.getrandbits(128)), rng.choice([1, 1000, rng.randint(1, 1000)]))
            for _ in range(rng.randint(1, 12))
        ]
        total = _amount(rng)
        shares = split(total, participants)
        weight_sum = sum(w for _, w in participants)
        assert sum(shares.values()) == total
        assert set(shares) == {i for i, _ in participants}
        for participant_id, weight in participants:
            # |share - total * weight / weight_sum| < 1, without a float.
            assert abs(shares[participant_id] * weight_sum - total * weight) < weight_sum
        shuffled = rng.sample(participants, len(participants))
        assert list(split(total, shuffled).items()) == list(shares.items())


def test_property_engine() -> None:
    rng = random.Random(2)  # noqa: S311
    for _ in range(CASES):
        data = _random_input(rng)
        result = compute(data)
        total = sum(p.amount for p in data.payments)
        persons = {p.person_id: p for p in result.persons}
        modes = {g.guest_id: g.mode for g in data.guests}
        guest_shares = {s.guest_id: s.share for s in result.guest_shares}
        attendance_shares = {s.person_id: s.share for s in result.attendance_shares}

        assert result.total == total
        assert sum(attendance_shares.values()) + sum(guest_shares.values()) == total
        assert all(share >= 0 for share in attendance_shares.values())
        assert all(guest_shares[g] == 0 for g, mode in modes.items() if mode == "shared")

        # The two splits of the ADR give exactly these shares.
        weights = [(a.person_id, a.weight_permille) for a in data.attendances]
        first = split(total, weights + [(g.guest_id, g.weight_permille) for g in data.guests])
        again = split(sum(first[g] for g, mode in modes.items() if mode == "shared"), weights)
        assert attendance_shares == {p: first[p] + again[p] for p, _ in weights}
        assert all(guest_shares[g] == first[g] for g, mode in modes.items() if mode != "shared")

        bearers = {a.bearer_person_id for a in data.attendances}
        sponsors = {g.sponsor_person_id for g in data.guests if g.mode == "sponsor"}
        assert set(persons) == bearers | sponsors | {p.person_id for p in data.payments}
        for person_id, row in persons.items():
            borne = [a.person_id for a in data.attendances if a.bearer_person_id == person_id]
            sponsored = [g.guest_id for g in data.guests if g.sponsor_person_id == person_id]
            assert row.charged == sum(attendance_shares[p] for p in borne) + sum(
                guest_shares[g] for g in sponsored
            )

        assert sum(p.paid for p in result.persons) == total
        assert sum(p.paid - p.charged - p.guest_held for p in result.persons) == 0
        charged = sum(p.charged for p in result.persons)
        assert charged + sum(d.amount for d in result.guest_dues) == total
        for row in result.persons:
            assert row.net == row.paid - row.charged
            assert 0 <= row.guest_held <= max(0, row.net)
            assert row.guest_held == sum(
                d.amount for d in result.guest_dues if d.creditor_person_id == row.person_id
            )
        for guest_id, mode in modes.items():
            owed = sum(d.amount for d in result.guest_dues if d.guest_id == guest_id)
            assert owed == (guest_shares[guest_id] if mode == "self" else 0)
        assert all(d.amount > 0 for d in result.guest_dues)
        pairs = [(d.guest_id, d.creditor_person_id) for d in result.guest_dues]
        assert len(set(pairs)) == len(pairs)

        shuffled = DongInput(
            rng.sample(list(data.attendances), len(data.attendances)),
            rng.sample(list(data.guests), len(data.guests)),
            rng.sample(list(data.payments), len(data.payments)),
        )
        assert compute(shuffled) == result


def test_inputs_may_be_any_sequence_and_are_not_changed() -> None:
    attendances = [Attendance(B, 1000, B), Attendance(A, 1000, A)]
    before = list(attendances)
    compute(DongInput(attendances, payments=[Payment(A, 3)]))
    assert attendances == before


# ---------------------------------------------------------------- validation

ATTENDANCE = Attendance(A, 1000, A)
GUEST = Guest(G, 1000, "self")
PAYMENT = Payment(A, 10)

INVALID = {
    "no attendance": DongInput([]),
    "weight 0": DongInput([replace(ATTENDANCE, weight_permille=0)]),
    "weight 1001": DongInput([replace(ATTENDANCE, weight_permille=1001)]),
    "weight bool": DongInput([replace(ATTENDANCE, weight_permille=True)]),
    "weight float": DongInput([replace(ATTENDANCE, weight_permille=500.0)]),
    "guest weight 0": DongInput([ATTENDANCE], [replace(GUEST, weight_permille=0)]),
    "guest weight 1001": DongInput([ATTENDANCE], [replace(GUEST, weight_permille=1001)]),
    "guest weight str": DongInput([ATTENDANCE], [replace(GUEST, weight_permille="1")]),
    "duplicate attendance": DongInput([ATTENDANCE, replace(ATTENDANCE, bearer_person_id=B)]),
    "duplicate guest": DongInput([ATTENDANCE], [GUEST, GUEST]),
    "guest id of an attendee": DongInput([ATTENDANCE], [replace(GUEST, guest_id=A)]),
    "duplicate payer": DongInput([ATTENDANCE], payments=[PAYMENT, Payment(A, 1)]),
    "negative amount": DongInput([ATTENDANCE], payments=[Payment(A, -1)]),
    "amount bool": DongInput([ATTENDANCE], payments=[Payment(A, True)]),
    "amount float": DongInput([ATTENDANCE], payments=[Payment(A, 1.0)]),
    "amount None": DongInput([ATTENDANCE], payments=[Payment(A, None)]),
    "sponsor mode without sponsor": DongInput([ATTENDANCE], [replace(GUEST, mode="sponsor")]),
    "self with sponsor": DongInput([ATTENDANCE], [replace(GUEST, sponsor_person_id=A)]),
    "shared with sponsor": DongInput(
        [ATTENDANCE], [replace(GUEST, mode="shared", sponsor_person_id=A)]
    ),
    "unknown mode": DongInput([ATTENDANCE], [replace(GUEST, mode="host")]),
    "person id str": DongInput([replace(ATTENDANCE, person_id=str(A))]),
    "bearer None": DongInput([replace(ATTENDANCE, bearer_person_id=None)]),
    "guest id str": DongInput([ATTENDANCE], [replace(GUEST, guest_id=str(G))]),
    "payer id str": DongInput([ATTENDANCE], payments=[Payment(str(A), 1)]),
}


@pytest.mark.parametrize("data", INVALID.values(), ids=INVALID.keys())
def test_invalid_input(data: DongInput) -> None:
    with pytest.raises(ValueError):
        compute(data)


@pytest.mark.parametrize(
    ("total", "participants"),
    [
        (-1, [(A, 1)]),
        (True, [(A, 1)]),
        (1.0, [(A, 1)]),
        (1, []),
        (0, []),
        (1, [(A, 0)]),
        (1, [(A, True)]),
        (1, [(A, 1), (A, 2)]),
        (1, [(str(C), 1)]),
    ],
)
def test_invalid_split(total: int, participants: list) -> None:
    with pytest.raises(ValueError):
        split(total, participants)


def test_weight_limits_are_valid() -> None:
    result = compute(DongInput([Attendance(A, 1, A), Attendance(B, 1000, B)], payments=[PAYMENT]))
    assert [s.share for s in result.attendance_shares] == [0, 10]
