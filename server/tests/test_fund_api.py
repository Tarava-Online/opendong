"""The fund through the API (ADR-0007): the fund view, the custodian offer and transfers.
Carol holds the fund unless a test says otherwise: a member who is not an admin."""

import logging

import pytest

from tests.conftest import DbEnv
from tests.events_helpers import FixedClock, World, make_world
from tests.fund_helpers import FUND_ROUTES, cash, custodian_of, fund_state, offered, set_custodian
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.ledger_helpers import balances, broken, new_id, standard
from tests.test_fund_db import _leave

NOT_FOUND = (404, "not_found")
MAX = 1_000_000_000_000


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def held(world: World) -> World:
    await set_custodian(world, "carol")
    return world


def url(world: World, suffix: str, group: dict | None = None) -> str:
    return f"/v1/groups/{(group or world.group)['id']}{suffix}"


def body(world: World, kind: str, member: str, amount: int, **fields: object) -> dict:
    side = "from_person_id" if kind == "deposit" else "to_person_id"
    return {"id": new_id(), "kind": kind, side: world.pid[member], "amount": amount} | fields


async def ok(r, status: int = 200):
    assert r.status_code == status, r.text
    return r.json()


async def send(user: User, world: World, payload: dict):
    return await user.post(url(world, "/transfers"), payload)


async def made(user: User, world: World, kind: str, member: str, amount: int, **f: object) -> dict:
    return await ok(await send(user, world, body(world, kind, member, amount, **f)), 201)


async def act(user: User, world: World, transfer: dict, action: str):
    return await user.post(url(world, f"/transfers/{transfer['id']}/{action}"))


async def listed(user: User, world: World, query: str = "") -> list[dict]:
    return await ok(await user.get(url(world, f"/transfers{query}")))


async def fund(user: User, world: World) -> dict:
    return await ok(await user.get(url(world, "/fund")))


async def offer(user: User, world: World, name: str):
    return await user.call(
        "PUT", url(world, "/fund/custodian-offer"), {"person_id": world.pid[name]}
    )


async def accept(user: User, world: World):
    return await user.post(url(world, "/fund/custodian-offer/accept"))


async def withdraw(user: User, world: World):
    return await user.delete(url(world, "/fund/custodian-offer"))


def flags(transfer: dict) -> tuple[bool, bool]:
    return transfer["can_confirm"], transfer["can_cancel"]


# ---------------------------------------------------------------- the fund view
async def test_the_fund_without_a_custodian(world: World) -> None:
    assert await fund(world.bob, world) == {
        "custodian_person_id": None,
        "custodian_account": None,
        "my_deposit": 0,
        "offered_person_id": None,
        "overview": None,
    }


async def test_the_overview_is_for_the_custodian_alone(held: World) -> None:
    await made(held.carol, held, "deposit", "bob", 700)
    await made(held.carol, held, "deposit", "alice", 300)
    seen = await fund(held.carol, held)
    assert seen["overview"] == {
        "cash": 1000,
        "free_cash": 0,
        "deposits": sorted(
            [
                {"person_id": held.pid["bob"], "deposit": 700},
                {"person_id": held.pid["alice"], "deposit": 300},
            ],
            key=lambda d: d["person_id"],
        ),
    }
    # Carol has entered no card: the account is there and empty.
    empty = {"payment_card": None, "iban": None}
    assert (seen["my_deposit"], seen["custodian_account"]) == (0, empty)
    for user, own in ((held.alice, 300), (held.bob, 700), (held.dan, 0)):
        assert await fund(user, held) == {
            "custodian_person_id": held.pid["carol"],
            "custodian_account": empty,
            "my_deposit": own,
            "offered_person_id": None,
            "overview": None,
        }


# ---------------------------------------------------------------- transfers
async def test_a_pending_deposit_is_confirmed_by_the_custodian(held: World) -> None:
    transfer = await made(held.bob, held, "deposit", "bob", 500, note="  شام‌ها  ")
    assert transfer == {
        "id": transfer["id"],
        "kind": "deposit",
        "from_person_id": held.pid["bob"],
        "to_person_id": None,
        "custodian_person_id": held.pid["carol"],
        "amount": 500,
        "note": "شام‌ها",
        "status": "pending",
        "created_by_person_id": held.pid["bob"],
        "created_at": transfer["created_at"],
        "decided_at": None,
        "can_confirm": False,
        "can_cancel": True,
        "receipt_id": None,
        "can_add_receipt": True,
        "can_remove_receipt": False,
    }
    (theirs,) = await listed(held.carol, held)
    assert flags(theirs) == (True, False)
    done = await ok(await act(held.carol, held, transfer, "confirm"))
    assert done["status"] == "confirmed" and done["decided_at"] is not None
    assert flags(done) == (False, False)
    assert await ok(await act(held.carol, held, transfer, "confirm")) == done
    assert (await fund(held.bob, held))["my_deposit"] == 500
    for user, action in ((held.carol, "reject"), (held.bob, "cancel")):
        assert error(await act(user, held, transfer, action)) == (409, "not_pending")


@pytest.mark.parametrize(
    ("action", "who", "status", "wrong", "code"),
    [
        ("reject", "carol", "rejected", "bob", "not_confirmer"),
        ("cancel", "bob", "cancelled", "carol", "not_creator"),
    ],
)
async def test_reject_and_cancel(
    db_env: DbEnv, held: World, action: str, who: str, status: str, wrong: str, code: str
) -> None:
    transfer = await made(held.bob, held, "deposit", "bob", 500)
    assert error(await act(getattr(held, wrong), held, transfer, action)) == (403, code)
    done = await ok(await act(getattr(held, who), held, transfer, action))
    assert (done["status"], flags(done)) == (status, (False, False))
    assert done["decided_at"] is not None
    assert await ok(await act(getattr(held, who), held, transfer, action)) == done
    assert error(await act(held.carol, held, transfer, "confirm")) == (409, "not_pending")
    assert await cash(db_env, held.group["id"]) == 0


async def test_the_custodian_records_and_the_member_confirms(db_env: DbEnv, held: World) -> None:
    std = await standard(held)
    first = await made(held.carol, held, "deposit", "bob", 2000)
    assert first["status"] == "confirmed" and first["decided_at"] is not None
    await ok(await held.alice.post(held.url(std.event, "/finalize")))
    # Bob's deposit covered his 1500: 500 of it is left, and 1500 is free cash for Alice.
    for kind, member, amount in (("refund", "bob", 500), ("payout", "alice", 1500)):
        pending = await made(held.carol, held, kind, member, amount)
        assert (pending["status"], flags(pending)) == ("pending", (False, True))
        assert (pending["from_person_id"], pending["to_person_id"]) == (None, held.pid[member])
        # Reserved while it waits.
        r = await send(held.carol, held, body(held, kind, member, 1))
        assert error(r) == (409, "fund_insufficient")
        user = getattr(held, member)
        (seen,) = await listed(user, held, "?status=pending")
        assert flags(seen) == (True, False)
        assert error(await act(held.carol, held, pending, "confirm")) == (403, "not_confirmer")
        assert error(await act(user, held, pending, "cancel")) == (403, "not_creator")
        assert (await ok(await act(user, held, pending, "confirm")))["status"] == "confirmed"
    assert await cash(db_env, held.group["id"]) == 0
    assert await broken(db_env) == []


async def test_confirmed_at_once_when_the_caller_confirms(held: World) -> None:
    for kind in ("deposit", "refund"):
        own = await made(held.carol, held, kind, "carol", 100)
        assert (own["status"], flags(own)) == ("confirmed", (False, False))


async def test_confirmed_at_once_when_the_other_side_is_gone(db_env: DbEnv, held: World) -> None:
    await made(held.carol, held, "deposit", "dan", 400)
    assert error(await held.dan.leave(held.group)) == (409, "open_balance")
    await _leave(db_env, held, "dan", "left")
    refund = await made(held.carol, held, "refund", "dan", 400)
    assert (refund["status"], refund["created_by_person_id"]) == ("confirmed", held.pid["carol"])
    assert await cash(db_env, held.group["id"]) == 0


async def test_the_refusals_of_a_create(db_env: DbEnv, world: World) -> None:
    r = await send(world.bob, world, body(world, "deposit", "bob", 5))
    assert error(r) == (409, "no_custodian")
    await set_custodian(world, "carol")
    before = await fund_state(db_env)
    both = {"from_person_id": world.pid["bob"], "to_person_id": world.pid["carol"]}
    cases = [
        (world.alice, body(world, "refund", "bob", 5), (403, "not_custodian")),
        (world.bob, body(world, "payout", "bob", 5), (403, "not_custodian")),
        # The caller is not a side.
        (world.alice, body(world, "deposit", "bob", 5), (400, "invalid_party")),
        # A payment names two members, and the caller is one of them.
        (world.alice, {"id": new_id(), "kind": "payment", "amount": 5} | both, "party"),
        (world.carol, {"id": new_id(), "kind": "deposit", "amount": 5}, "party"),
        (world.carol, {"id": new_id(), "kind": "deposit", "amount": 5} | both, "party"),
        (world.carol, body(world, "deposit", "bob", 5, to_person_id=world.pid["bob"]), "party"),
        (world.carol, body(world, "refund", "bob", 5, from_person_id=world.pid["bob"]), "party"),
        (world.carol, body(world, "deposit", "child", 5), "party"),
        (world.carol, body(world, "deposit", "eve", 5), "party"),
        (world.carol, body(world, "deposit", "unknown", 5), "party"),
        (world.carol, body(world, "refund", "bob", 1), (409, "fund_insufficient")),
        (world.carol, body(world, "payout", "bob", 1), (409, "fund_insufficient")),
    ]
    for user, payload, expected in cases:
        expected = (400, "invalid_party") if expected == "party" else expected
        assert error(await send(user, world, payload)) == expected, payload
    assert await fund_state(db_env) == before


async def test_the_limit_of_pending_transfers(held: World) -> None:
    for _ in range(50):
        await made(held.bob, held, "deposit", "bob", 1)
    r = await send(held.bob, held, body(held, "deposit", "bob", 1))
    assert error(r) == (409, "limit_reached")


async def test_replay_and_id_conflict(db_env: DbEnv, held: World) -> None:
    payload = body(held, "deposit", "bob", 500, note="dinner")
    first = await ok(await send(held.bob, held, payload), 201)
    before = await fund_state(db_env)
    assert await ok(await send(held.bob, held, payload)) == first
    # The hash covers the cleaned note; a null side says what a missing one says.
    again = payload | {"note": "  dinner ", "to_person_id": None}
    assert await ok(await send(held.bob, held, again)) == first
    changes = [
        {"amount": 501},
        {"note": "lunch"},
        {"note": None},
        {"kind": "refund"},
        {"kind": "payment"},
        {"from_person_id": held.pid["alice"]},
        {"to_person_id": held.pid["carol"]},
    ]
    for change in changes:
        r = await send(held.bob, held, payload | change)
        assert error(r) == (409, "id_conflict"), change
    for user in (held.carol, held.alice):  # also for one who may not read the transfer
        assert error(await send(user, held, payload)) == (409, "id_conflict")
    assert await fund_state(db_env) == before
    # A replay shows the transfer as it is now.
    await ok(await act(held.carol, held, first, "confirm"))
    assert (await ok(await send(held.bob, held, payload)))["status"] == "confirmed"


async def test_the_rate_limit_counts_replays(held: World) -> None:
    key = f"od:rl:ledger-create:usr:{held.bob.id}"
    await held.bob.api.redis.set(key, 98, ex=3600)
    payload = body(held, "deposit", "bob", 5)
    await ok(await send(held.bob, held, payload), 201)
    await ok(await send(held.bob, held, payload))
    r = await send(held.bob, held, payload)
    assert error(r) == (429, "rate_limited") and int(r.headers["retry-after"]) >= 1
    await made(held.carol, held, "deposit", "bob", 5)  # per user


async def test_a_create_without_the_rate_limit_store_is_503(db_env: DbEnv, held: World) -> None:
    held.bob.api.server.connected = False
    try:
        r = await send(held.bob, held, body(held, "deposit", "bob", 5))
    finally:
        held.bob.api.server.connected = True
    assert error(r) == (503, "unavailable")
    assert (await fund_state(db_env))[0] == []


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
        {"kind": "debt"},
        {"id": "x"},
        {"from_person_id": "x"},
        {"status": "confirmed"},
        {"custodian_person_id": UNKNOWN},
    ],
)
async def test_a_body_that_is_422(db_env: DbEnv, held: World, change: dict) -> None:
    r = await send(held.carol, held, body(held, "deposit", "bob", 5) | change)
    assert r.status_code == 422, r.text
    assert (await fund_state(db_env))[0] == []


@pytest.mark.parametrize("note", ["   ", "a\nb", "a‮b", "a\x00b"])
async def test_a_bad_note_is_400(db_env: DbEnv, held: World, note: str) -> None:
    r = await send(held.carol, held, body(held, "deposit", "bob", 5, note=note))
    assert error(r) == (400, "invalid_field")
    assert (await fund_state(db_env))[0] == []


async def test_the_edges_of_a_body(held: World) -> None:
    top = await made(held.carol, held, "deposit", "bob", MAX, note="ی" * 120)
    assert (top["amount"], top["note"]) == (MAX, "ی" * 120)
    assert (await made(held.carol, held, "deposit", "bob", 1, note=None))["note"] is None


async def test_nothing_logs_amounts_or_notes(held: World, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="opendong"):
        await made(held.carol, held, "deposit", "bob", 987654321, note="secret-note")
        await send(held.carol, held, body(held, "refund", "bob", 987654322, note="secret-note"))
    ours = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("opendong"))
    assert "secret-note" not in ours and "98765432" not in ours


# ---------------------------------------------------------------- the list
async def test_who_reads_which_transfers(held: World) -> None:
    of_bob = await made(held.bob, held, "deposit", "bob", 10)
    of_alice = await made(held.carol, held, "deposit", "alice", 20)
    for user, expected in (
        (held.carol, [of_alice, of_bob]),
        (held.bob, [of_bob]),
        (held.alice, [of_alice]),
        (held.dan, []),  # an admin who is no side
    ):
        assert [t["id"] for t in await listed(user, held)] == [t["id"] for t in expected]
    assert await ok(await held.eve.get(url(held, "/transfers", held.other))) == []


async def test_the_list_is_paged_newest_first_with_a_status(held: World) -> None:
    pending = [await made(held.bob, held, "deposit", "bob", n) for n in range(1, 6)]
    done = [await made(held.carol, held, "deposit", "bob", n) for n in range(6, 9)]
    for status, expected in (
        (None, [*pending, *done]),
        ("pending", pending),
        ("confirmed", done),
        ("rejected", []),
    ):
        newest = [t["id"] for t in reversed(expected)]
        for size in (1, 2, 3, 100):
            seen, cursor = [], None
            while True:
                query = f"?limit={size}" + (f"&status={status}" if status else "")
                r = await held.bob.get(
                    url(held, "/transfers" + query + (f"&cursor={cursor}" if cursor else ""))
                )
                seen += [t["id"] for t in await ok(r)]
                cursor = r.headers.get("next-cursor")
                if cursor is None:
                    break
            assert seen == newest, (status, size)
    # Somebody else's cursor moves the position and widens nothing.
    r = await held.carol.get(url(held, "/transfers?limit=1"))
    cursor = r.headers["next-cursor"]
    assert await listed(held.dan, held, f"?cursor={cursor}") == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("cursor=", 400),
        ("cursor=nonsense", 400),
        ("cursor=" + "a" * 201, 422),
        ("status=done", 422),
        ("limit=0", 422),
        ("limit=101", 422),
    ],
)
async def test_bad_paging(held: World, query: str, expected: int) -> None:
    r = await held.bob.get(url(held, f"/transfers?{query}"))
    assert r.status_code == expected, r.text
    if expected == 400:
        assert r.json() == {"error": "invalid_cursor"}


# ---------------------------------------------------------------- the custodian offer
async def test_the_offer(db_env: DbEnv, held: World) -> None:
    assert error(await offer(held.alice, held, "bob")) == (409, "invalid_transition")
    assert error(await accept(held.bob, held)) == NOT_FOUND
    await made(held.carol, held, "deposit", "alice", 100)
    for user in (held.bob, held.carol):
        assert error(await offer(user, held, "bob")) == (403, "not_admin")
    for name in ("carol", "child", "eve", "unknown"):
        assert error(await offer(held.alice, held, name)) == (400, "invalid_party"), name
    seen = await ok(await offer(held.alice, held, "dan"))
    assert (seen["offered_person_id"], seen["overview"]) == (held.pid["dan"], None)
    # A later offer replaces it; every member sees it.
    await ok(await offer(held.dan, held, "bob"))
    assert (await fund(held.carol, held))["offered_person_id"] == held.pid["bob"]
    for user in (held.alice, held.carol, held.dan):
        assert error(await accept(user, held)) == (403, "not_offered")
    assert await custodian_of(db_env, held.group["id"]) == held.pid["carol"]
    taken = await ok(await accept(held.bob, held))
    assert (taken["custodian_person_id"], taken["offered_person_id"]) == (held.pid["bob"], None)
    assert taken["overview"]["cash"] == 100
    assert (await fund(held.carol, held))["overview"] is None
    assert error(await accept(held.bob, held)) == NOT_FOUND


async def test_a_pending_transfer_blocks_the_offer(db_env: DbEnv, held: World) -> None:
    await made(held.carol, held, "deposit", "alice", 100)
    await ok(await offer(held.alice, held, "dan"))
    waiting = await made(held.bob, held, "deposit", "bob", 5)
    for r in (await offer(held.alice, held, "bob"), await accept(held.dan, held)):
        assert error(r) == (409, "pending_fund_transfers")
    assert await offered(db_env) == [held.pid["dan"]]
    await ok(await act(held.bob, held, waiting, "cancel"))
    await ok(await accept(held.dan, held))


async def test_withdraw_and_decline(db_env: DbEnv, held: World) -> None:
    assert (await withdraw(held.alice, held)).status_code == 204  # nothing to withdraw
    assert error(await withdraw(held.bob, held)) == (403, "not_admin")
    await made(held.carol, held, "deposit", "alice", 100)
    for who in ("dan", "bob"):  # an admin withdraws, the offered member declines
        await ok(await offer(held.alice, held, "bob"))
        assert error(await withdraw(held.carol, held)) == (403, "not_admin")
        assert await offered(db_env) == [held.pid["bob"]]
        r = await withdraw(getattr(held, who), held)
        assert (r.status_code, r.content) == (204, b"")
        assert await offered(db_env) == []


# ---------------------------------------------------------------- former custodian
async def test_a_former_custodian(held: World) -> None:
    old = await made(held.bob, held, "deposit", "bob", 100)
    old = await ok(await act(held.carol, held, old, "confirm"))
    await ok(await offer(held.alice, held, "dan"))
    await ok(await accept(held.dan, held))
    new = await made(held.bob, held, "deposit", "bob", 7)
    assert new["custodian_person_id"] == held.pid["dan"]
    # The former custodian reads what was recorded under their name; the new one reads all.
    assert [t["id"] for t in await listed(held.carol, held)] == [old["id"]]
    assert [t["id"] for t in await listed(held.dan, held)] == [new["id"], old["id"]]
    for action in ("confirm", "reject", "cancel"):
        assert error(await act(held.carol, held, new, action)) == NOT_FOUND
    assert flags(await ok(await act(held.carol, held, old, "confirm"))) == (False, False)
    assert error(await act(held.carol, held, old, "reject")) == (409, "not_pending")
    assert error(await act(held.carol, held, old, "cancel")) == (403, "not_creator")
    assert error(await act(held.dan, held, old, "confirm")) == (403, "not_confirmer")
    r = await send(held.carol, held, body(held, "refund", "bob", 1))
    assert error(r) == (403, "not_custodian")
    assert (await fund(held.carol, held))["overview"] is None
    assert flags(await ok(await act(held.dan, held, new, "confirm"))) == (False, False)


# ---------------------------------------------------------------- IDOR
async def _call(user: User, operation: str, world: World, group: str, transfer: str):
    method, path = FUND_ROUTES[operation]
    payload = None
    if operation == "custodianOfferPut":
        payload = {"person_id": world.pid["bob"]}
    elif operation == "transferCreate":
        payload = body(world, "deposit", "bob", 5)
    return await user.call(method, f"/v1/groups/{group}" + path.format(transfer=transfer), payload)


@pytest.fixture
async def waiting(held: World) -> str:
    """Bob's pending deposit and a standing offer to Dan, in a fund with cash."""
    await made(held.carol, held, "deposit", "alice", 100)
    await ok(await offer(held.alice, held, "dan"))
    return (await made(held.bob, held, "deposit", "bob", 5))["id"]


@pytest.mark.parametrize("operation", FUND_ROUTES)
async def test_idor_another_group_gets_404(
    db_env: DbEnv, held: World, waiting: str, operation: str
) -> None:
    before = await fund_state(db_env)
    # An outsider, and Alice with her own ids under a group she is not in.
    for user, group in (
        (held.eve, held.group["id"]),
        (held.alice, held.other["id"]),
        (held.alice, UNKNOWN),
    ):
        r = await _call(user, operation, held, group, waiting)
        assert (r.status_code, r.content) == (404, b'{"error":"not_found"}')
    assert await fund_state(db_env) == before


@pytest.mark.parametrize("operation", FUND_ROUTES)
async def test_idor_a_member_who_left_gets_404(
    db_env: DbEnv, held: World, waiting: str, operation: str
) -> None:
    # Dan has an offer open, so a real leave is refused.
    assert error(await held.dan.leave(held.group)) == (409, "open_balance")
    await _leave(db_env, held, "dan", "left")
    before = await fund_state(db_env)
    r = await _call(held.dan, operation, held, held.group["id"], waiting)
    assert error(r) == NOT_FOUND
    assert await fund_state(db_env) == before


@pytest.mark.parametrize("operation", FUND_ROUTES)
async def test_the_fund_needs_a_token(held: World, waiting: str, operation: str) -> None:
    method, path = FUND_ROUTES[operation]
    target = url(held, path.format(transfer=waiting))
    r = await held.alice.api.client.request(method, target)
    assert error(r) == (401, "unauthenticated")


async def test_idor_in_a_second_group(db_env: DbEnv, held: World, waiting: str) -> None:
    """Eve, admin and custodian of her own group, reaches nothing of group A from there."""
    r = await held.eve.patch(
        f"/v1/groups/{held.other['id']}", {"custodian_person_id": held.pid["eve"]}
    )
    assert r.status_code == 200, r.text
    before = await fund_state(db_env)
    base = url(held, "", held.other)
    for action in ("confirm", "reject", "cancel"):
        assert error(await held.eve.post(f"{base}/transfers/{waiting}/{action}")) == NOT_FOUND
    seen = await ok(await held.eve.get(f"{base}/fund"))
    assert (seen["offered_person_id"], seen["overview"]) == (
        None,
        {"cash": 0, "free_cash": 0, "deposits": []},
    )
    assert await ok(await held.eve.get(f"{base}/transfers")) == []
    r = await held.eve.call("PUT", f"{base}/fund/custodian-offer", {"person_id": held.pid["bob"]})
    assert error(r) == (400, "invalid_party")
    assert error(await held.eve.post(f"{base}/fund/custodian-offer/accept")) == NOT_FOUND
    assert (await held.eve.delete(f"{base}/fund/custodian-offer")).status_code == 204
    r = await held.eve.post(f"{base}/transfers", body(held, "deposit", "bob", 5))
    assert error(r) == (400, "invalid_party")
    assert await fund_state(db_env) == before


@pytest.mark.parametrize("action", ["confirm", "reject", "cancel"])
async def test_idor_who_may_not_read_a_transfer_gets_404(
    db_env: DbEnv, held: World, waiting: str, action: str
) -> None:
    before = await fund_state(db_env)
    for user in (held.alice, held.dan):  # admins who are no side of it
        r = await act(user, held, {"id": waiting}, action)
        assert error(r) == NOT_FOUND
        unknown = await act(user, held, {"id": UNKNOWN}, action)
        assert (unknown.status_code, unknown.content) == (r.status_code, r.content)
    assert error(await act(held.carol, held, {"id": UNKNOWN}, action)) == NOT_FOUND
    assert await fund_state(db_env) == before


# ---------------------------------------------------------------- end to end
async def test_deposit_cover_new_custodian_refund_and_reopen(db_env: DbEnv, held: World) -> None:
    std = await standard(held)
    mine = await made(held.bob, held, "deposit", "bob", 2000)
    await ok(await act(held.carol, held, mine, "confirm"))
    await ok(await held.alice.post(held.url(std.event, "/finalize")))
    assert (await fund(held.bob, held))["my_deposit"] == 500
    overview = (await fund(held.carol, held))["overview"]
    assert (overview["cash"], overview["free_cash"]) == (2000, 1500)

    await ok(await offer(held.alice, held, "dan"))
    assert (await ok(await accept(held.dan, held)))["overview"] == overview
    assert await custodian_of(db_env, held.group["id"]) == held.pid["dan"]

    refund = await made(held.dan, held, "refund", "bob", 500)
    await ok(await act(held.bob, held, refund, "confirm"))

    await ok(await held.alice.post(held.url(std.event, "/reopen")))
    # The cover is undone: the deposit is Bob's again, and nobody owes anything.
    assert await balances(db_env, held) == {}
    assert await balances(db_env, held, "deposit") == {"bob": 1500}
    assert (await fund(held.dan, held))["overview"] == {
        "cash": 1500,
        "free_cash": 0,
        "deposits": [{"person_id": held.pid["bob"], "deposit": 1500}],
    }
    assert await broken(db_env) == []
