"""Personal debts and member payments through the API (ADR-0007). Carol holds the fund and
Alice and Dan are admins: neither sees anything of other people for it."""

import logging

import pytest
from sqlalchemy import text

from tests.conftest import PASSWORD, DbEnv
from tests.debts_helpers import DEBT_ROUTES, money_state
from tests.events_helpers import FixedClock, World, make_world
from tests.fund_helpers import set_custodian
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.ledger_helpers import balances, broken, new_id, owner_session
from tests.test_fund_db import _leave

NOT_FOUND = (404, "not_found")
MAX = 1_000_000_000_000


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


def url(world: World, suffix: str, group: dict | None = None) -> str:
    return f"/v1/groups/{(group or world.group)['id']}{suffix}"


def body(world: World, debtor: str, creditor: str, amount: int, **fields: object) -> dict:
    return {
        "id": new_id(),
        "debtor_person_id": world.pid[debtor],
        "creditor_person_id": world.pid[creditor],
        "amount": amount,
    } | fields


def payment(world: World, sender: str, receiver: str, amount: int, **fields: object) -> dict:
    return {
        "id": new_id(),
        "kind": "payment",
        "from_person_id": world.pid[sender],
        "to_person_id": world.pid[receiver],
        "amount": amount,
    } | fields


async def ok(r, status: int = 200):
    assert r.status_code == status, r.text
    return r.json()


async def send(user: User, world: World, payload: dict, path: str = "/debts"):
    return await user.post(url(world, path), payload)


async def made(user: User, world: World, debtor: str, creditor: str, amount: int, **f) -> dict:
    return await ok(await send(user, world, body(world, debtor, creditor, amount, **f)), 201)


async def paid(user: User, world: World, sender: str, receiver: str, amount: int) -> dict:
    payload = payment(world, sender, receiver, amount)
    return await ok(await send(user, world, payload, "/transfers"), 201)


async def act(user: User, world: World, item: dict, action: str, path: str = "/debts"):
    return await user.post(url(world, f"{path}/{item['id']}/{action}"))


async def listed(user: User, world: World, query: str = "") -> list[dict]:
    return await ok(await user.get(url(world, f"/debts{query}")))


async def waiting_for(user: User, world: World) -> int:
    return (await ok(await user.get(url(world, "/ledger/me"))))["waiting_for_me"]


def flags(debt: dict) -> tuple[bool, bool]:
    return debt["can_accept"], debt["can_cancel"]


# ---------------------------------------------------------------- debts
async def test_the_creditor_records_and_the_debtor_accepts(db_env: DbEnv, world: World) -> None:
    debt = await made(world.alice, world, "bob", "alice", 500, note="  شام‌ها  ")
    assert debt == {
        "id": debt["id"],
        "debtor_person_id": world.pid["bob"],
        "creditor_person_id": world.pid["alice"],
        "amount": 500,
        "note": "شام‌ها",
        "status": "pending",
        "created_by_person_id": world.pid["alice"],
        "created_at": debt["created_at"],
        "decided_at": None,
        "can_accept": False,
        "can_cancel": True,
    }
    (theirs,) = await listed(world.bob, world)
    assert flags(theirs) == (True, False)
    assert error(await act(world.alice, world, debt, "accept")) == (403, "not_debtor")
    assert error(await act(world.alice, world, debt, "reject")) == (403, "not_debtor")
    assert error(await act(world.bob, world, debt, "cancel")) == (403, "not_creditor")
    done = await ok(await act(world.bob, world, debt, "accept"))
    assert done["status"] == "confirmed" and done["decided_at"] is not None
    assert flags(done) == (False, False)
    assert await ok(await act(world.bob, world, debt, "accept")) == done
    assert error(await act(world.bob, world, debt, "reject")) == (409, "not_pending")
    assert error(await act(world.alice, world, debt, "cancel")) == (409, "not_pending")
    assert await balances(db_env, world) == {"bob": -500, "alice": 500}
    # The line of the journal names the debt, for each of the two.
    (line,) = await ok(await world.bob.get(url(world, "/ledger/me/entries")))
    assert (line["kind"], line["debt_id"], line["amount"], line["event"]) == (
        "debt",
        debt["id"],
        -500,
        None,
    )
    assert await broken(db_env) == []


async def test_the_debtor_records_and_it_stands_at_once(db_env: DbEnv, world: World) -> None:
    debt = await made(world.bob, world, "bob", "alice", 500)
    assert (debt["status"], flags(debt)) == ("confirmed", (False, False))
    assert debt["decided_at"] is not None and debt["note"] is None
    assert await balances(db_env, world) == {"bob": -500, "alice": 500}


@pytest.mark.parametrize(
    ("action", "who", "status"), [("reject", "bob", "rejected"), ("cancel", "alice", "cancelled")]
)
async def test_reject_and_cancel(
    db_env: DbEnv, world: World, action: str, who: str, status: str
) -> None:
    debt = await made(world.alice, world, "bob", "alice", 500)
    done = await ok(await act(getattr(world, who), world, debt, action))
    assert (done["status"], flags(done)) == (status, (False, False))
    assert await ok(await act(getattr(world, who), world, debt, action)) == done
    assert error(await act(world.bob, world, debt, "accept")) == (409, "not_pending")
    assert await balances(db_env, world) == {}


async def test_the_refusals_of_a_create(db_env: DbEnv, world: World) -> None:
    assert (await world.dan.leave(world.group)).status_code == 204
    before = await money_state(db_env)
    cases = [
        (world.carol, body(world, "bob", "alice", 5)),  # the caller is not a side
        (world.bob, body(world, "bob", "bob", 5)),
        (world.bob, body(world, "bob", "child", 5)),
        (world.bob, body(world, "bob", "eve", 5)),
        (world.bob, body(world, "bob", "unknown", 5)),
        (world.bob, body(world, "bob", "dan", 5)),  # left
        (world.bob, body(world, "dan", "bob", 5)),
    ]
    for user, payload in cases:
        assert error(await send(user, world, payload)) == (400, "invalid_party"), payload
    assert await money_state(db_env) == before


@pytest.mark.parametrize(
    "change",
    [
        {"amount": 0},
        {"amount": -5},
        {"amount": MAX + 1},
        {"amount": 5.0},
        {"amount": "5"},
        {"amount": True},
        {"amount": None},
        {"note": ""},
        {"note": "a" * 121},
        {"note": 5},
        {"id": "x"},
        {"debtor_person_id": None},
        {"creditor_person_id": "x"},
        {"status": "confirmed"},
        {"created_by_person_id": UNKNOWN},
    ],
)
async def test_a_body_that_is_422(db_env: DbEnv, world: World, change: dict) -> None:
    r = await send(world.bob, world, body(world, "bob", "alice", 5) | change)
    assert r.status_code == 422, r.text
    assert (await money_state(db_env))[-1] == []


@pytest.mark.parametrize("note", ["   ", "a\nb", "a‮b", "a\x00b"])
async def test_a_bad_note_is_400(db_env: DbEnv, world: World, note: str) -> None:
    r = await send(world.bob, world, body(world, "bob", "alice", 5, note=note))
    assert error(r) == (400, "invalid_field")
    assert (await money_state(db_env))[-1] == []


async def test_the_edges_of_a_body(world: World) -> None:
    top = await made(world.bob, world, "bob", "alice", MAX, note="ی" * 120)
    assert (top["amount"], top["note"]) == (MAX, "ی" * 120)


async def test_replay_and_id_conflict(db_env: DbEnv, world: World) -> None:
    payload = body(world, "bob", "alice", 500, note="dinner")
    first = await ok(await send(world.alice, world, payload), 201)
    before = await money_state(db_env)
    assert await ok(await send(world.alice, world, payload)) == first
    assert await ok(await send(world.alice, world, payload | {"note": "  dinner "})) == first
    changes = [
        {"amount": 501},
        {"note": "lunch"},
        {"note": None},
        {"debtor_person_id": world.pid["carol"]},
        {"creditor_person_id": world.pid["carol"]},
    ]
    for change in changes:
        r = await send(world.alice, world, payload | change)
        assert error(r) == (409, "id_conflict"), change
    for user in (world.bob, world.dan):  # the other side, and one who may not read it
        assert error(await send(user, world, payload)) == (409, "id_conflict")
    assert await money_state(db_env) == before
    await ok(await act(world.bob, world, first, "accept"))
    assert (await ok(await send(world.alice, world, payload)))["status"] == "confirmed"


async def test_one_rate_limit_for_transfers_and_debts(world: World) -> None:
    key = f"od:rl:ledger-create:usr:{world.bob.id}"
    await world.bob.api.redis.set(key, 98, ex=3600)
    payload = body(world, "bob", "alice", 5)
    await ok(await send(world.bob, world, payload), 201)
    await ok(await send(world.bob, world, payload))  # a replay counts
    for target, sent in (
        ("/debts", payload),
        ("/transfers", payment(world, "bob", "alice", 5)),
    ):
        r = await send(world.bob, world, sent, target)
        assert error(r) == (429, "rate_limited") and int(r.headers["retry-after"]) >= 1
    await made(world.alice, world, "bob", "alice", 5)  # per user


async def test_a_create_without_the_rate_limit_store_is_503(db_env: DbEnv, world: World) -> None:
    world.bob.api.server.connected = False
    try:
        r = await send(world.bob, world, body(world, "bob", "alice", 5))
    finally:
        world.bob.api.server.connected = True
    assert error(r) == (503, "unavailable")
    assert (await money_state(db_env))[-1] == []


async def test_the_limit_of_pending_items(world: World) -> None:
    for _ in range(25):
        await made(world.alice, world, "bob", "alice", 1)
        await paid(world.alice, world, "alice", "bob", 1)
    for target, payload in (
        ("/debts", body(world, "bob", "alice", 1)),
        ("/transfers", payment(world, "alice", "bob", 1)),
    ):
        assert error(await send(world.alice, world, payload, target)) == (409, "limit_reached")
    await made(world.alice, world, "alice", "bob", 1)  # accepted at once


async def test_nothing_logs_amounts_or_notes(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="opendong"):
        await made(world.bob, world, "bob", "alice", 987654321, note="secret-note")
        await send(world.carol, world, body(world, "bob", "alice", 987654322, note="secret-note"))
    ours = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("opendong"))
    assert "secret-note" not in ours and "98765432" not in ours


# ---------------------------------------------------------------- the list
async def test_only_the_two_people_read_a_debt(world: World) -> None:
    of_bob = await made(world.bob, world, "bob", "alice", 10)
    of_carol = await made(world.carol, world, "dan", "carol", 20)
    for user, expected in (
        (world.alice, [of_bob]),  # an admin
        (world.bob, [of_bob]),
        (world.carol, [of_carol]),  # the custodian
        (world.dan, [of_carol]),  # an admin
    ):
        assert [d["id"] for d in await listed(user, world)] == [d["id"] for d in expected]
    assert await ok(await world.eve.get(url(world, "/debts", world.other))) == []


async def test_the_list_is_paged_newest_first_with_a_status(world: World) -> None:
    pending = [await made(world.alice, world, "bob", "alice", n) for n in range(1, 6)]
    done = [await made(world.bob, world, "bob", "alice", n) for n in range(6, 9)]
    for status, expected in (
        (None, [*pending, *done]),
        ("pending", pending),
        ("confirmed", done),
        ("cancelled", []),
    ):
        newest = [d["id"] for d in reversed(expected)]
        for size in (1, 3, 100):
            seen, cursor = [], None
            while True:
                query = f"?limit={size}" + (f"&status={status}" if status else "")
                r = await world.bob.get(
                    url(world, "/debts" + query + (f"&cursor={cursor}" if cursor else ""))
                )
                seen += [d["id"] for d in await ok(r)]
                cursor = r.headers.get("next-cursor")
                if cursor is None:
                    break
            assert seen == newest, (status, size)
    # Somebody else's cursor moves the position and widens nothing.
    cursor = (await world.bob.get(url(world, "/debts?limit=1"))).headers["next-cursor"]
    assert await listed(world.carol, world, f"?cursor={cursor}") == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("cursor=", 400),
        ("cursor=nonsense", 400),
        ("cursor=" + "a" * 201, 422),
        ("status=accepted", 422),
        ("limit=0", 422),
        ("limit=101", 422),
    ],
)
async def test_bad_paging(world: World, query: str, expected: int) -> None:
    r = await world.bob.get(url(world, f"/debts?{query}"))
    assert r.status_code == expected, r.text
    if expected == 400:
        assert r.json() == {"error": "invalid_cursor"}


# ---------------------------------------------------------------- payments
async def test_a_payment_is_confirmed_by_the_receiver(db_env: DbEnv, world: World) -> None:
    sent = await paid(world.bob, world, "bob", "alice", 70)
    assert (sent["status"], sent["can_confirm"], sent["can_cancel"]) == ("pending", False, True)
    assert sent["custodian_person_id"] is None
    (seen,) = await ok(await world.alice.get(url(world, "/transfers")))
    assert (seen["can_confirm"], seen["can_cancel"]) == (True, False)
    for user in (world.carol, world.dan):  # the custodian and an admin
        assert await ok(await user.get(url(world, "/transfers"))) == []
        for action in ("confirm", "reject", "cancel"):
            assert error(await act(user, world, sent, action, "/transfers")) == NOT_FOUND
    wrong = await act(world.bob, world, sent, "confirm", "/transfers")
    assert error(wrong) == (403, "not_confirmer")
    wrong = await act(world.alice, world, sent, "cancel", "/transfers")
    assert error(wrong) == (403, "not_creator")
    done = await ok(await act(world.alice, world, sent, "confirm", "/transfers"))
    assert (done["status"], done["can_confirm"], done["can_cancel"]) == ("confirmed", False, False)
    assert await balances(db_env, world) == {"bob": 70, "alice": -70}
    (line,) = await ok(await world.bob.get(url(world, "/ledger/me/entries")))
    assert (line["kind"], line["transfer_id"], line["amount"]) == ("payment", sent["id"], 70)
    sides = {"from_person_id": world.pid["bob"], "to_person_id": world.pid["alice"]}
    assert line["parties"] == sides
    (other,) = await ok(await world.alice.get(url(world, "/ledger/me/entries")))
    assert other["parties"] == sides
    assert await broken(db_env) == []


@pytest.mark.parametrize(("action", "who"), [("reject", "alice"), ("cancel", "bob")])
async def test_a_payment_is_dropped(db_env: DbEnv, world: World, action: str, who: str) -> None:
    sent = await paid(world.bob, world, "bob", "alice", 70)
    done = await ok(await act(getattr(world, who), world, sent, action, "/transfers"))
    assert done["status"] == {"reject": "rejected", "cancel": "cancelled"}[action]
    assert await balances(db_env, world) == {}


async def test_a_payment_confirmed_at_once(world: World) -> None:
    received = await paid(world.alice, world, "bob", "alice", 70)
    assert (received["status"], received["can_confirm"], received["can_cancel"]) == (
        "confirmed",
        False,
        False,
    )
    assert (await world.dan.leave(world.group)).status_code == 204
    assert (await paid(world.bob, world, "bob", "dan", 5))["status"] == "confirmed"
    assert (await paid(world.bob, world, "dan", "bob", 5))["status"] == "confirmed"


async def test_a_payment_replay_and_its_refusals(db_env: DbEnv, world: World) -> None:
    payload = payment(world, "bob", "alice", 5)
    first = await ok(await send(world.bob, world, payload, "/transfers"), 201)
    assert await ok(await send(world.bob, world, payload, "/transfers")) == first
    before = await money_state(db_env)
    r = await send(world.alice, world, payload, "/transfers")
    assert error(r) == (409, "id_conflict")
    for change in (
        {"from_person_id": None},
        {"to_person_id": None},
        {"to_person_id": world.pid["bob"]},
        {"to_person_id": world.pid["child"]},
        {"to_person_id": world.pid["eve"]},
    ):
        r = await send(world.bob, world, payload | {"id": new_id()} | change, "/transfers")
        assert error(r) == (400, "invalid_party"), change
    assert await money_state(db_env) == before


# ---------------------------------------------------------------- what waits for me
async def test_waiting_for_me_counts_what_the_caller_decides(world: World) -> None:
    async def counts() -> tuple[int, ...]:
        users = (world.alice, world.bob, world.carol, world.dan)
        return tuple([await waiting_for(user, world) for user in users])

    assert await counts() == (0, 0, 0, 0)
    claim = await made(world.alice, world, "bob", "alice", 1)  # Bob decides
    sent = await paid(world.bob, world, "bob", "alice", 2)  # Alice confirms
    deposit = {"id": new_id(), "kind": "deposit", "from_person_id": world.pid["bob"], "amount": 3}
    await ok(await send(world.bob, world, deposit, "/transfers"), 201)  # Carol confirms
    own = {"id": new_id(), "kind": "deposit", "from_person_id": world.pid["dan"], "amount": 9}
    await ok(await send(world.carol, world, own, "/transfers"), 201)  # at once
    refund = {"id": new_id(), "kind": "refund", "to_person_id": world.pid["dan"], "amount": 4}
    await ok(await send(world.carol, world, refund, "/transfers"), 201)  # Dan confirms
    assert await counts() == (1, 1, 1, 1)
    # Only in this group.
    r = await world.eve.get(url(world, "/ledger/me", world.other))
    assert (await ok(r))["waiting_for_me"] == 0
    await ok(await act(world.bob, world, claim, "accept"))
    await ok(await act(world.alice, world, sent, "reject", "/transfers"))
    assert await counts() == (0, 0, 1, 1)


async def test_waiting_for_me_drops_a_deposit_of_a_former_custodian(
    db_env: DbEnv, world: World
) -> None:
    """A pending deposit blocks the change; the owner, whom the guard does not judge, states it
    here. The recorded custodian who holds no fund any more decides nothing."""
    deposit = {"id": new_id(), "kind": "deposit", "from_person_id": world.pid["bob"], "amount": 3}
    await ok(await send(world.bob, world, deposit, "/transfers"), 201)
    assert await waiting_for(world.carol, world) == 1
    async with owner_session(db_env) as s:
        await s.execute(
            text("UPDATE groups SET custodian_person_id = CAST(:p AS uuid) WHERE id = :g"),
            {"p": world.pid["dan"], "g": world.group["id"]},
        )
    assert (await waiting_for(world.carol, world), await waiting_for(world.dan, world)) == (0, 0)


# ---------------------------------------------------------------- account deletion
async def test_an_account_deletion_cancels_the_pending_debts_and_payments(
    db_env: DbEnv, world: World
) -> None:
    claim = await made(world.alice, world, "bob", "alice", 1)
    own = await made(world.bob, world, "carol", "bob", 2)
    sent = await paid(world.alice, world, "alice", "bob", 3)
    accepted = await made(world.bob, world, "bob", "alice", 4)
    r = await world.bob.post("/v1/me/delete", {"password": PASSWORD, "confirm_balance": True})
    assert r.status_code == 204, r.text
    got = {d["id"]: d["status"] for d in await listed(world.alice, world)}
    assert (got[claim["id"]], got[accepted["id"]]) == ("cancelled", "confirmed")
    (theirs,) = await listed(world.carol, world)
    assert (theirs["id"], theirs["status"], flags(theirs)) == (
        own["id"],
        "cancelled",
        (False, False),
    )
    (transfer,) = await ok(await world.alice.get(url(world, "/transfers")))
    assert (transfer["id"], transfer["status"]) == (sent["id"], "cancelled")
    assert await waiting_for(world.carol, world) == 0
    # The journal keeps what was accepted; a payment to the deleted member stands at once.
    assert await balances(db_env, world) == {"bob": -4, "alice": 4}
    assert (await paid(world.alice, world, "bob", "alice", 4))["status"] == "confirmed"
    r = await send(world.alice, world, body(world, "alice", "bob", 1))
    assert error(r) == (400, "invalid_party")
    assert await broken(db_env) == []


# ---------------------------------------------------------------- IDOR
async def _call(user: User, operation: str, world: World, group: str, debt: str):
    method, path = DEBT_ROUTES[operation]
    payload = body(world, "bob", "alice", 5) if operation == "debtCreate" else None
    return await user.call(method, f"/v1/groups/{group}" + path.format(debt=debt), payload)


@pytest.fixture
async def waiting(world: World) -> str:
    """Alice's pending claim on Bob."""
    return (await made(world.alice, world, "bob", "alice", 5))["id"]


@pytest.mark.parametrize("operation", DEBT_ROUTES)
async def test_idor_another_group_gets_404(
    db_env: DbEnv, world: World, waiting: str, operation: str
) -> None:
    before = await money_state(db_env)
    # An outsider, and Alice with her own ids under a group she is not in.
    for user, group in (
        (world.eve, world.group["id"]),
        (world.alice, world.other["id"]),
        (world.alice, UNKNOWN),
    ):
        r = await _call(user, operation, world, group, waiting)
        assert (r.status_code, r.content) == (404, b'{"error":"not_found"}')
    assert await money_state(db_env) == before


@pytest.mark.parametrize("operation", DEBT_ROUTES)
async def test_idor_a_member_who_left_gets_404(
    db_env: DbEnv, world: World, waiting: str, operation: str
) -> None:
    # The pending claim names Bob, so a real leave is refused.
    assert error(await world.bob.leave(world.group)) == (409, "open_balance")
    await _leave(db_env, world, "bob", "left")
    before = await money_state(db_env)
    r = await _call(world.bob, operation, world, world.group["id"], waiting)
    assert error(r) == NOT_FOUND
    assert await money_state(db_env) == before


@pytest.mark.parametrize("operation", DEBT_ROUTES)
async def test_the_debts_need_a_token(world: World, waiting: str, operation: str) -> None:
    method, path = DEBT_ROUTES[operation]
    target = url(world, path.format(debt=waiting))
    r = await world.alice.api.client.request(method, target)
    assert error(r) == (401, "unauthenticated")


@pytest.mark.parametrize("action", ["accept", "reject", "cancel"])
async def test_idor_who_may_not_read_a_debt_gets_404(
    db_env: DbEnv, world: World, waiting: str, action: str
) -> None:
    before = await money_state(db_env)
    for user in (world.carol, world.dan):  # the custodian and an admin
        r = await act(user, world, {"id": waiting}, action)
        assert error(r) == NOT_FOUND
        unknown = await act(user, world, {"id": UNKNOWN}, action)
        assert (unknown.status_code, unknown.content) == (r.status_code, r.content)
        assert await listed(user, world) == []
    # From another group with the id of this one.
    r = await world.eve.post(url(world, f"/debts/{waiting}/{action}", world.other))
    assert error(r) == NOT_FOUND
    r = await world.eve.post(url(world, "/debts", world.other), body(world, "bob", "alice", 1))
    assert error(r) == (400, "invalid_party")
    assert await money_state(db_env) == before
