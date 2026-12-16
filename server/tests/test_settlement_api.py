"""The settlement plan, the payee accounts and the ledger keys of the export through the API
(ADR-0007). Alice and Dan are admins, Carol holds the fund and is not an admin, Eve is alone in
a second group.

The row filter of the plan lives in the service, so every viewer's answer is compared as a
whole, and the rest of the document is searched for what must not be in it."""

import json
import logging
import uuid

import pytest
from sqlalchemy import text

from app.ledger.service import visible_transfers
from app.ledger.settlement import Transfer
from tests.conftest import DbEnv, admin_query
from tests.debts_helpers import debt, pay
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm
from tests.fund_helpers import CANCEL, REJECT, create, decide, deposit, set_custodian
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.ledger_helpers import new_id, owner_session
from tests.test_fund_db import _leave
from tests.test_settlement_db import _credit_from_the_fund, _journal

MEMBERS = ("alice", "bob", "carol", "dan")
CARDS = {
    "alice": "6037991000000014",
    "bob": "6037991000000022",
    "carol": "6037991000000030",
    "dan": "6037991000000048",
    "eve": "6037991000000055",
}


def iban(name: str) -> str:
    return f"IR-{name}"


def account(name: str) -> dict:
    return {"payment_card": CARDS[name], "iban": iban(name)}


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    for name, card in CARDS.items():
        await admin_query(
            world.alice.api.db_env.admin_url,
            "UPDATE users SET payment_card = :c, iban = :i WHERE id = :u",
            c=card,
            i=iban(name),
            u=getattr(world, name).id,
        )
    return world


def url(world: World, suffix: str, group: dict | None = None) -> str:
    return f"/v1/groups/{(group or world.group)['id']}{suffix}"


async def settlement(user: User, world: World, group: dict | None = None) -> dict:
    r = await user.get(url(world, "/settlement", group))
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def row(world: World, sender: str | None, to: str, amount: int, payee: str | None = None) -> dict:
    """A transfer of the answer; ``sender`` None is the fund, held by Carol."""
    return {
        "from": {
            "kind": "fund" if sender is None else "member",
            "person_id": world.pid["carol" if sender is None else sender],
        },
        "to": {"kind": "member", "person_id": world.pid[to]},
        "amount": amount,
        "household": False,
        "payee_account": None if payee is None else account(payee),
    }


def assert_only(world: World, document: dict, *people: str) -> None:
    """No id, card or IBAN of anyone else is anywhere in the document."""
    raw = json.dumps(document)
    for name in MEMBERS:
        if name not in people:
            for secret in (world.pid[name], CARDS[name], iban(name)):
                assert secret not in raw, name


async def _two_debts(world: World, sm: Sm) -> None:
    """Bob owes Alice 100, Dan owes Carol 40: two transfers that share nobody."""
    await debt(world, sm, "bob", "bob", "alice", 100)
    await debt(world, sm, "dan", "dan", "carol", 40)


# ---------------------------------------------------------------- the row filter
def test_the_row_filter() -> None:
    a, b, c, custodian = (uuid.UUID(int=n) for n in range(1, 5))
    plan = [Transfer(None, a, 1), Transfer(None, custodian, 2), Transfer(b, c, 3)]
    assert visible_transfers(plan, a, custodian) == [plan[0]]
    assert visible_transfers(plan, b, custodian) == [plan[2]]
    assert visible_transfers(plan, c, custodian) == [plan[2]]
    assert visible_transfers(plan, custodian, custodian) == plan[:2]
    assert visible_transfers(plan, uuid.UUID(int=9), custodian) == []
    # Without a custodian the fund's transfers concern their receivers alone.
    assert visible_transfers(plan, custodian, None) == [plan[1]]
    assert visible_transfers(plan, b, None) == [plan[2]]


async def test_each_member_sees_only_their_own_transfers(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await _two_debts(world, app_sessionmaker)
    bob_pays = ("bob", "alice", 100)
    dan_pays = ("dan", "carol", 40)
    expected = {
        # Who pays gets the card; who receives does not get the payer's.
        "alice": (100, row(world, *bob_pays)),
        "bob": (-100, row(world, *bob_pays, payee="alice")),
        # The custodian without a fund transfer sees no more than a member.
        "carol": (40, row(world, *dan_pays)),
        # An admin gets nothing for the role: only the own transfer.
        "dan": (-40, row(world, *dan_pays, payee="carol")),
    }
    for name, (balance, transfer) in expected.items():
        seen = await settlement(getattr(world, name), world)
        assert seen == {"balance": balance, "deposit": 0, "transfers": [transfer]}, name
        pair = {"alice": ("alice", "bob"), "bob": ("alice", "bob")}.get(name, ("carol", "dan"))
        assert_only(world, seen, *pair)


async def _set_bearer(world: World, person: str, bearer: str) -> None:
    await admin_query(
        world.alice.api.db_env.admin_url,
        "UPDATE group_people SET bearer_person_id = :b WHERE id = :p",
        b=world.pid[bearer],
        p=world.pid[person],
    )


async def test_a_transfer_inside_a_household_is_marked(world: World, app_sessionmaker: Sm) -> None:
    await _set_bearer(world, "bob", "alice")
    await debt(world, app_sessionmaker, "dan", "dan", "bob", 600)
    await debt(world, app_sessionmaker, "alice", "alice", "bob", 150)
    inside = {**row(world, "alice", "bob", 150, payee="bob"), "household": True}
    alice = await settlement(world.alice, world)
    assert alice == {"balance": -150, "deposit": 0, "transfers": [inside]}
    assert_only(world, alice, "alice", "bob")
    assert (await settlement(world.bob, world))["transfers"] == [
        row(world, "dan", "bob", 600),
        {**inside, "payee_account": None},
    ]
    # Recorded like any other payment, it leaves only the other one.
    await pay(world, app_sessionmaker, "bob", "alice", "bob", 150)
    assert (await settlement(world.alice, world))["transfers"] == []
    assert (await settlement(world.bob, world))["transfers"] == [row(world, "dan", "bob", 600)]


async def test_naming_a_bearer_does_not_steer_the_plan(world: World, app_sessionmaker: Sm) -> None:
    """Nobody is asked before they are named as a bearer, so a debtor who names a creditor must
    not be paired with them: that would show the creditor's balance and card."""
    await debt(world, app_sessionmaker, "dan", "dan", "alice", 500)
    await debt(world, app_sessionmaker, "bob", "bob", "carol", 263)
    before = {name: await settlement(getattr(world, name), world) for name in MEMBERS}
    r = await world.dan.patch(
        url(world, f"/people/{world.pid['dan']}"), {"bearer_person_id": world.pid["carol"]}
    )
    assert r.status_code == 200, r.text
    assert {name: await settlement(getattr(world, name), world) for name in MEMBERS} == before
    assert_only(world, before["dan"], "dan", "alice")


async def test_an_admin_who_takes_no_part_sees_nothing(world: World, app_sessionmaker: Sm) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "carol", 100)
    for name in ("alice", "dan"):
        seen = await settlement(getattr(world, name), world)
        assert seen == {"balance": 0, "deposit": 0, "transfers": []}


async def test_the_custodian_sees_all_fund_payouts_and_no_other_transfer(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    # The fund owes Alice 100 and Bob 50; apart from it Dan owes Bob 30.
    await _journal(db_env, world, _credit_from_the_fund("alice", 100))
    await _journal(db_env, world, _credit_from_the_fund("bob", 50))
    await debt(world, app_sessionmaker, "dan", "dan", "bob", 30)
    to_alice = (None, "alice", 100)
    to_bob = (None, "bob", 50)
    carols = await settlement(world.carol, world)
    assert carols["transfers"] == [
        row(world, *to_alice, payee="alice"),
        row(world, *to_bob, payee="bob"),
    ]
    assert_only(world, carols, "alice", "bob", "carol")
    alices = await settlement(world.alice, world)
    assert alices["transfers"] == [row(world, *to_alice)]
    assert_only(world, alices, "alice", "carol")
    assert (await settlement(world.bob, world))["transfers"] == [
        row(world, *to_bob),
        row(world, "dan", "bob", 30),
    ]
    dans = await settlement(world.dan, world)
    assert dans["transfers"] == [row(world, "dan", "bob", 30, payee="bob")]
    assert_only(world, dans, "bob", "dan")


async def test_a_new_custodian_takes_over_the_fund_view(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The journal holds no cash here, so the role moves directly."""
    await _journal(db_env, world, _credit_from_the_fund("alice", 100))
    async with owner_session(db_env) as s:
        await s.execute(
            text("UPDATE groups SET custodian_person_id = :p WHERE id = :g"),
            {"p": world.pid["dan"], "g": world.group["id"]},
        )
    assert (await settlement(world.carol, world))["transfers"] == []
    (seen,) = (await settlement(world.dan, world))["transfers"]
    assert seen["from"] == {"kind": "fund", "person_id": world.pid["dan"]}
    assert seen["payee_account"] == account("alice")


async def test_without_a_custodian_the_fund_names_nobody(db_env: DbEnv, world: World) -> None:
    """The fund holds cash and has no custodian, as after the deletion of one."""
    await _journal(db_env, world, _credit_from_the_fund("alice", 100))
    async with owner_session(db_env) as s:
        await s.execute(
            text("UPDATE groups SET custodian_person_id = NULL WHERE id = :g"),
            {"g": world.group["id"]},
        )
    (seen,) = (await settlement(world.alice, world))["transfers"]
    assert seen["from"] == {"kind": "fund", "person_id": None}
    assert seen["payee_account"] is None
    for name in ("bob", "carol", "dan"):
        assert (await settlement(getattr(world, name), world))["transfers"] == [], name


async def test_a_second_group_stays_apart(world: World, app_sessionmaker: Sm) -> None:
    await _two_debts(world, app_sessionmaker)
    seen = await settlement(world.eve, world, world.other)
    assert seen == {"balance": 0, "deposit": 0, "transfers": []}
    # Alice joins Eve's group: what is open in the first one does not show there.
    await world.alice.join(world.eve, world.other)
    seen = await settlement(world.alice, world, world.other)
    assert seen == {"balance": 0, "deposit": 0, "transfers": []}


@pytest.mark.parametrize("path", ["/settlement", "/fund"])
async def test_idor_and_token(db_env: DbEnv, world: World, path: str) -> None:
    for user, group in (
        (world.eve, world.group["id"]),
        (world.alice, world.other["id"]),
        (world.alice, UNKNOWN),
    ):
        r = await user.get(f"/v1/groups/{group}{path}")
        assert (r.status_code, r.content) == (404, b'{"error":"not_found"}')
    await _leave(db_env, world, "bob", "left")
    assert error(await world.bob.get(url(world, path))) == (404, "not_found")
    r = await world.alice.api.client.get(url(world, path))
    assert error(r) == (401, "unauthenticated")


# ---------------------------------------------------------------- pending items and people
async def test_the_balance_is_confirmed_and_the_plan_counts_pending_items(
    world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    part = await pay(world, sm, "bob", "bob", "alice", 60)
    seen = await settlement(world.bob, world)
    assert seen == {
        "balance": -100,
        "deposit": 0,
        "transfers": [row(world, "bob", "alice", 40, payee="alice")],
    }
    await pay(world, sm, "bob", "bob", "alice", 40)
    seen = await settlement(world.bob, world)
    assert (seen["balance"], seen["transfers"]) == (-100, [])
    assert_only(world, seen, "bob")
    await decide(world, sm, "bob", CANCEL, part)
    assert (await settlement(world.bob, world))["transfers"] == [
        row(world, "bob", "alice", 60, payee="alice")
    ]


async def test_pending_fund_transfers_in_the_plan(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """A pending refund changes nothing; a pending deposit counts as the cover it would cause,
    and the custodian already gets the payee of the fund transfer it opens."""
    sm = app_sessionmaker
    # A debt a deposit may cover: not a personal one.
    await _journal(
        db_env, world, [("cover", "member", "bob", 100), ("cover", "member", "alice", -100)]
    )
    await deposit(world, sm, "dan", 30)
    await create(world, sm, "carol", "refund", "dan", 30)
    assert (await settlement(world.carol, world))["transfers"] == []
    await create(world, sm, "bob", "deposit", "bob", 70)
    assert (await settlement(world.carol, world))["transfers"] == [
        row(world, None, "alice", 70, payee="alice")
    ]
    assert (await settlement(world.bob, world))["transfers"] == [
        row(world, "bob", "alice", 30, payee="alice")
    ]
    seen = await settlement(world.dan, world)
    assert (seen["deposit"], seen["transfers"]) == (30, [])


@pytest.mark.parametrize("how", ["left", "deleted"])
async def test_a_gone_creditor_stays_in_the_plan_without_an_account(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 100)
    if how == "deleted":
        r = await world.alice.delete_account(confirm_balance=True)
        assert r.status_code == 204, r.text
    else:
        await _leave(db_env, world, "alice", "left")
    seen = await settlement(world.bob, world)
    assert seen["transfers"] == [row(world, "bob", "alice", 100)]


async def test_the_fund_pays_active_creditors_first(db_env: DbEnv, world: World) -> None:
    """The gone creditor is owed more, and still comes second."""
    await _journal(db_env, world, _credit_from_the_fund("alice", 100))
    await _journal(db_env, world, _credit_from_the_fund("bob", 10))
    await _journal(
        db_env,
        world,
        [("debt", "member", "dan", 50), ("debt", "member", "alice", -50)],
    )
    await _leave(db_env, world, "alice", "left")
    assert [t["to"]["person_id"] for t in (await settlement(world.carol, world))["transfers"]] == [
        world.pid["bob"],
        world.pid["alice"],
    ]


# ---------------------------------------------------------------- the custodian's account
async def test_every_member_sees_the_custodians_account(world: World) -> None:
    for name in MEMBERS:
        r = await getattr(world, name).get(url(world, "/fund"))
        assert r.json()["custodian_account"] == account("carol"), name
        assert_only(world, r.json(), "carol")
    await set_custodian(world, None)
    r = await world.bob.get(url(world, "/fund"))
    assert r.json()["custodian_account"] is None


@pytest.mark.parametrize("how", ["left", "deleted"])
async def test_no_account_of_a_gone_custodian(db_env: DbEnv, world: World, how: str) -> None:
    await _leave(db_env, world, "carol", how)
    r = await world.bob.get(url(world, "/fund"))
    assert r.status_code == 200, r.text
    assert r.json()["custodian_account"] is None


async def test_no_card_reaches_the_log(
    world: World, app_sessionmaker: Sm, caplog: pytest.LogCaptureFixture
) -> None:
    await _two_debts(world, app_sessionmaker)
    with caplog.at_level(logging.DEBUG):
        await settlement(world.bob, world)
        await world.bob.get(url(world, "/fund"))
    for name in MEMBERS:
        assert CARDS[name] not in caplog.text


# ---------------------------------------------------------------- the export
async def _export(user: User) -> dict:
    r = await user.get("/v1/me/export")
    assert r.status_code == 200, r.text
    return r.json()


def _bare(rows: list[dict]) -> list[dict]:
    """Without the times, which are checked to be there."""
    times = ("created_at", "decided_at")
    assert all(r["created_at"] for r in rows)
    return [{k: v for k, v in r.items() if k not in times} for r in rows]


async def test_the_export_has_the_callers_own_side_only(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100, note="bob-note")
    claim = await debt(world, sm, "alice", "dan", "alice", 7, note="alice-note")
    await pay(world, sm, "bob", "bob", "alice", 60, note="pay-note")
    await create(world, sm, "dan", "deposit", "dan", 5, note="deposit-note", transfer_id=new_id())
    assert claim
    group = world.group["id"]
    bobs = await _export(world.bob)
    assert _bare(bobs["ledger_lines"]) == [
        {"group_id": group, "kind": "debt", "account": "member", "amount": -100}
    ]
    assert _bare(bobs["debts"]) == [
        {
            "group_id": group,
            "direction": "i_owe",
            "amount": 100,
            "status": "confirmed",
            "note": "bob-note",
        }
    ]
    assert _bare(bobs["transfers"]) == [
        {
            "group_id": group,
            "kind": "payment",
            "direction": "sent",
            "amount": 60,
            "status": "pending",
            "note": "pay-note",
        }
    ]
    alices = await _export(world.alice)
    # The note of the other side is not theirs.
    assert [(d["direction"], d["amount"], d["note"]) for d in alices["debts"]] == [
        ("owed_to_me", 100, None),
        ("owed_to_me", 7, "alice-note"),
    ]
    assert [(t["direction"], t["note"]) for t in alices["transfers"]] == [("received", None)]
    carols = await _export(world.carol)
    assert carols["ledger_lines"] == carols["debts"] == []
    assert [(t["kind"], t["direction"], t["note"]) for t in carols["transfers"]] == [
        ("deposit", "held_as_custodian", None)
    ]
    assert (await _export(world.eve))["transfers"] == []
    for name, document in (("bob", bobs), ("alice", alices), ("carol", carols)):
        keys = {k: document[k] for k in ("ledger_lines", "transfers", "debts")}
        raw = json.dumps(keys)
        for pid in world.pid.values():
            assert pid not in raw, name


async def test_the_export_covers_a_left_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    paid = await pay(world, sm, "alice", "alice", "bob", 1)
    await decide(world, sm, "bob", REJECT, paid)
    await _leave(db_env, world, "bob", "left")
    bobs = await _export(world.bob)
    assert [len(bobs[k]) for k in ("ledger_lines", "debts", "transfers")] == [1, 1, 1]
