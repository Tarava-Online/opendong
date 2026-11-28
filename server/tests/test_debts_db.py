"""0012_debts_payments below the service (ADR-0007): personal debts, member payments and who
reads them. The writer is the application role; the owner only shows what even it cannot do.
Carol holds the fund and Alice is an admin: neither sees anything of other people for it."""

import hashlib
import random

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.ledger import cover
from tests.conftest import SERVER_DIR, DbEnv, admin_query
from tests.debts_helpers import (
    ACCEPT_DEBT,
    CANCEL_DEBT,
    CREATE_DEBT,
    REJECT_DEBT,
    debt,
    debt_request,
    debt_statuses,
    money_state,
    pay,
    payment_request,
)
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, add, constraint, lump, tenant
from tests.fund_helpers import (
    ACCEPT,
    CANCEL,
    CONFIRM,
    CREATE,
    OFFER,
    REJECT,
    cash,
    create,
    custodian_of,
    decide,
    deposit,
    refused,
    request,
    run,
    set_custodian,
    statuses,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import (
    balances,
    bind,
    broken,
    charges,
    finalize_in,
    new_id,
    owner_session,
)
from tests.test_fund_cover import _EXPECTED, _FORMULA, _check_fund, _covers, _reopen
from tests.test_fund_db import _leave

NOT_FOUND = "opendong_ledger_not_found"
DEBT_PARTY = "opendong_debt_party"
TRANSFER_PARTY = "opendong_transfer_party"
LIMIT = "opendong_pending_limit"
RELEASE = "SELECT ledger_release_deleted_member()"
DELETE_ACCOUNT = "UPDATE users SET deleted_at = now() WHERE id = app_current_user_id()"


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


async def _event_debt(world: World, sm: Sm, amounts: dict[str, int]) -> str:
    """A finalized event that Alice paid; ``amounts`` are the charges."""
    event = await world.event(world.alice, tuple(amounts))
    await add(world.alice, world, event, lump(world, {"alice": sum(amounts.values())}))
    async with tenant(world, sm, "alice") as s:
        await finalize_in(s, event["id"], charges(world, amounts), [])
    return event["id"]


async def _lines(db_env: DbEnv, world: World, kind: str) -> list[tuple]:
    """(source id, actor, person, amount) of the lines of every entry of a kind."""
    source = "debt_id" if kind == "debt" else "transfer_id"
    rows = await admin_query(
        db_env.admin_url,
        f"SELECT t.{source}, t.actor_person_id, l.account, l.person_id, l.amount, t.event_id "  # noqa: S608
        "FROM ledger_entries t JOIN ledger_lines l ON l.entry_id = t.id WHERE t.kind = :k",
        k=kind,
    )
    names = {pid: name for name, pid in world.pid.items()}
    assert all(r[2] == "member" and r[5] is None for r in rows)
    return sorted((str(r[0]), names[str(r[1])], names[str(r[3])], int(r[4])) for r in rows)


# ---------------------------------------------------------------- the write door only
async def test_the_app_may_only_read_the_debts(db_env: DbEnv) -> None:
    privileges = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
    assert await admin_query(
        db_env.admin_url,
        "SELECT p, has_table_privilege('opendong_app', 'ledger_debts', p) FROM unnest(ARRAY["
        "'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) AS p",
    ) == [(p, p == "SELECT") for p in privileges]
    assert await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM pg_attribute WHERE attrelid = 'ledger_debts'::regclass "
        "AND attacl IS NOT NULL",
    ) == [(0,)]
    assert await admin_query(
        db_env.admin_url,
        "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) "
        "FROM pg_class WHERE oid = 'ledger_debts'::regclass",
    ) == [(True, True, "opendong_owner")]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO ledger_debts (id, group_id, debtor_person_id, creditor_person_id, amount, "
        "status, created_by_person_id, create_hash) SELECT gen_random_uuid(), group_id, "
        "creditor_person_id, debtor_person_id, 1, 'confirmed', creditor_person_id, sha256('x') "
        "FROM ledger_debts",
        "UPDATE ledger_debts SET status = 'confirmed'",
        "DELETE FROM ledger_debts",
    ],
)
async def test_the_app_writes_no_debt(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str
) -> None:
    await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    before = await money_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, app_sessionmaker, "bob", statement)
    assert "permission denied" in str(excinfo.value.orig)
    assert await money_state(db_env) == before


@pytest.mark.parametrize(
    ("signature", "definer", "app_may_run"),
    [
        ("ledger_debts_guard()", False, False),
        ("ledger_post_debt(uuid, uuid, uuid)", False, False),
        ("ledger_create_debt(uuid, uuid, uuid, bigint, text, bytea)", True, True),
        ("ledger_accept_debt(uuid)", True, True),
        ("ledger_reject_debt(uuid)", True, True),
        ("ledger_cancel_debt(uuid)", True, True),
    ],
)
async def test_the_functions_of_0012(
    db_env: DbEnv, signature: str, definer: bool, app_may_run: bool
) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.oid = to_regprocedure(:s)",
        s=signature,
    ) == [
        (
            "opendong_owner",
            definer,
            ["search_path=pg_catalog, public, pg_temp"],
            app_may_run,
            False,
        )
    ]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT ledger_post_debt(gen_random_uuid(), gen_random_uuid(), gen_random_uuid())",
        "SELECT ledger_post_transfer(gen_random_uuid(), gen_random_uuid(), gen_random_uuid())",
    ],
)
async def test_the_app_posts_nothing_itself(
    world: World, app_sessionmaker: Sm, statement: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, app_sessionmaker, "alice", statement)
    assert "permission denied for function" in str(excinfo.value.orig)


@pytest.mark.parametrize("who", ["owner", "superuser"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ledger_debts SET status = 'pending', decided_at = NULL",
        "UPDATE ledger_debts SET status = 'cancelled'",
        "UPDATE ledger_debts SET amount = amount + 1",
        "UPDATE ledger_debts SET status = status",
        "DELETE FROM ledger_debts",
    ],
)
async def test_a_decided_debt_is_final_for_every_role(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str, who: str
) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 100)
    before = await money_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        if who == "owner":
            async with owner_session(db_env) as s:
                await s.execute(text(statement))
        else:
            await admin_query(db_env.admin_url, statement)
    assert constraint(excinfo) == "opendong_debt_final"
    assert await money_state(db_env) == before


async def test_a_pending_debt_changes_in_its_status_only(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    with pytest.raises(DBAPIError) as excinfo:
        await admin_query(
            db_env.admin_url, "UPDATE ledger_debts SET status = 'confirmed', amount=1"
        )
    assert constraint(excinfo) == "opendong_debt_final"


# ---------------------------------------------------------------- debts
async def test_what_the_debtor_enters_is_accepted_at_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    entered = await debt(world, app_sessionmaker, "bob", "bob", "alice", 100, note="lunch")
    assert await debt_statuses(db_env) == {entered: "confirmed"}
    assert await balances(db_env, world) == {"bob": -100, "alice": 100}
    assert await _lines(db_env, world, "debt") == [
        (entered, "bob", "alice", -100),
        (entered, "bob", "bob", 100),
    ]
    assert await admin_query(
        db_env.admin_url,
        "SELECT note, decided_at IS NOT NULL, created_by_person_id::text FROM ledger_debts",
    ) == [("lunch", True, world.pid["bob"])]
    assert await broken(db_env) == []


async def test_what_the_creditor_enters_waits_for_the_debtor(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    assert await debt_statuses(db_env) == {entered: "pending"}
    assert await balances(db_env, world) == {}
    await run(world, app_sessionmaker, "bob", ACCEPT_DEBT, {"id": entered})
    assert await balances(db_env, world) == {"bob": -100, "alice": 100}
    assert await _lines(db_env, world, "debt") == [
        (entered, "bob", "alice", -100),
        (entered, "bob", "bob", 100),
    ]
    assert await broken(db_env) == []


# (caller, changes of a debt of Bob to Alice that Bob enters)
_WRONG_DEBTS = {
    "a third person": ("dan", {}),
    "the custodian": ("carol", {}),
    "the same person": ("bob", {"creditor": "bob"}),
    "no debtor": ("bob", {"debtor": None}),
    "no creditor": ("bob", {"creditor": None}),
    "a dependent": ("bob", {"creditor": "child"}),
    "a person of another group": ("bob", {"creditor": "eve"}),
    "an unknown person": ("bob", {"creditor": "unknown"}),
}


@pytest.mark.parametrize("case", _WRONG_DEBTS)
async def test_a_wrong_debt_is_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, case: str
) -> None:
    who, change = _WRONG_DEBTS[case]
    params = debt_request(world, "bob", "alice", 100)
    for side, name in change.items():
        params[side] = None if name is None else world.pid[name]
    before = await money_state(db_env)
    await refused(world, app_sessionmaker, who, CREATE_DEBT, params, DEBT_PARTY)
    assert await money_state(db_env) == before


@pytest.mark.parametrize("how", ["left", "deleted"])
@pytest.mark.parametrize(("who", "gone"), [("bob", "alice"), ("alice", "bob")])
async def test_no_debt_with_someone_who_is_gone(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str, who: str, gone: str
) -> None:
    await _leave(db_env, world, gone, how)
    params = debt_request(world, "bob", "alice", 100)
    await refused(world, app_sessionmaker, who, CREATE_DEBT, params, DEBT_PARTY)


@pytest.mark.parametrize(
    ("change", "name"),
    [
        ({"amount": 0}, "ledger_debts_amount"),
        ({"amount": -5}, "ledger_debts_amount"),
        ({"amount": 10**12 + 1}, "ledger_debts_amount"),
        ({"note": ""}, "ledger_debts_note"),
        ({"note": "x" * 121}, "ledger_debts_note"),
    ],
)
async def test_the_limits_of_a_debt(
    world: World, app_sessionmaker: Sm, change: dict, name: str
) -> None:
    params = debt_request(world, "bob", "alice", 100) | change
    await refused(world, app_sessionmaker, "bob", CREATE_DEBT, params, name)
    largest = debt_request(world, "bob", "alice", 10**12, note="x" * 120)
    assert await run(world, app_sessionmaker, "bob", CREATE_DEBT, largest) is True


async def test_a_debt_is_idempotent_for_its_creator(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    params = debt_request(world, "bob", "alice", 100)
    assert await run(world, app_sessionmaker, "bob", CREATE_DEBT, params) is True
    before = await money_state(db_env)
    assert await run(world, app_sessionmaker, "bob", CREATE_DEBT, params) is False
    other_body = debt_request(world, "bob", "alice", 99, debt_id=params["id"])
    conflict = "opendong_debt_id_conflict"
    await refused(world, app_sessionmaker, "bob", CREATE_DEBT, other_body, conflict)
    await refused(world, app_sessionmaker, "alice", CREATE_DEBT, params, conflict)
    await refused(world, app_sessionmaker, "dan", CREATE_DEBT, params, conflict)
    assert await money_state(db_env) == before
    # A replay stands after the other side is gone.
    await _leave(db_env, world, "alice", "left")
    assert await run(world, app_sessionmaker, "bob", CREATE_DEBT, params) is False


async def test_a_debt_id_belongs_to_its_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    frank = await Users(world.alice.api).new("Frank", phone="+989120000099")
    joined = (await frank.join(world.eve, world.other))["my_person_id"]
    params = debt_request(world, "bob", "alice", 5, debt_id=entered) | {
        "debtor": world.pid["eve"],
        "creditor": joined,
    }
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        assert (await s.execute(text(CREATE_DEBT), params)).scalar_one() is True
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM ledger_debts") == [(2,)]
    # Accepting in this group moves this group's debt alone.
    await run(world, app_sessionmaker, "bob", ACCEPT_DEBT, {"id": entered})
    assert await admin_query(
        db_env.admin_url,
        "SELECT group_id::text FROM ledger_entries WHERE kind = 'debt' ORDER BY 1",
    ) == sorted([(world.group["id"],), (world.other["id"],)])


# ---------------------------------------------------------------- deciding a debt
_DECISIONS = {"confirmed": (ACCEPT_DEBT, "bob"), "rejected": (REJECT_DEBT, "bob"),
              "cancelled": (CANCEL_DEBT, "alice")}  # fmt: skip


@pytest.mark.parametrize("first", _DECISIONS)
async def test_a_decision_on_a_debt_is_final(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, first: str
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    statement, who = _DECISIONS[first]
    await run(world, app_sessionmaker, who, statement, {"id": entered})
    assert await debt_statuses(db_env) == {entered: first}
    assert await balances(db_env, world) == (
        {"bob": -100, "alice": 100} if first == "confirmed" else {}
    )
    before = await money_state(db_env)
    await run(world, app_sessionmaker, who, statement, {"id": entered})
    for other, (late, by) in _DECISIONS.items():
        if other != first:
            await refused(
                world, app_sessionmaker, by, late, {"id": entered}, "opendong_debt_not_pending"
            )
    assert await money_state(db_env) == before


# Alice's pending claim on Bob. Carol holds the fund, Dan is an admin.
@pytest.mark.parametrize(
    ("who", "statement", "name"),
    [
        ("alice", ACCEPT_DEBT, "opendong_debt_not_debtor"),
        ("alice", REJECT_DEBT, "opendong_debt_not_debtor"),
        ("bob", CANCEL_DEBT, "opendong_debt_not_creditor"),
        *[
            (who, statement, NOT_FOUND)
            for who in ("carol", "dan", "eve")
            for statement in (ACCEPT_DEBT, REJECT_DEBT, CANCEL_DEBT)
        ],
    ],
)
async def test_only_the_right_person_decides_a_debt(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, who: str, statement: str, name: str
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    before = await money_state(db_env)
    await refused(world, app_sessionmaker, who, statement, {"id": entered}, name)
    assert await money_state(db_env) == before


@pytest.mark.parametrize("statement", [ACCEPT_DEBT, REJECT_DEBT, CANCEL_DEBT])
async def test_another_group_decides_no_debt_here(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    before = await money_state(db_env)
    for debt_id in (entered, new_id()):
        with pytest.raises(DBAPIError) as excinfo:
            async with tenant(world, app_sessionmaker, "eve", world.other) as s:
                await s.execute(text(statement), {"id": debt_id})
        assert constraint(excinfo) == NOT_FOUND
    assert await money_state(db_env) == before


@pytest.mark.parametrize(
    ("user", "group"),
    [(None, None), ("", ""), ("bob", None), ("bob", ""), (None, "group"), ("eve", "group"),
     ("bob", "other")],
)  # fmt: skip
@pytest.mark.parametrize("write", ["create", ACCEPT_DEBT, REJECT_DEBT, CANCEL_DEBT])
async def test_a_debt_write_needs_an_active_member_of_the_bound_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, user, group, write: str
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    before = await money_state(db_env)
    params = debt_request(world, "bob", "alice", 1) if write == "create" else {"id": entered}
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await bind(
                s,
                getattr(world, user) if user else user,
                getattr(world, group)["id"] if group else group,
            )
            await s.execute(text(CREATE_DEBT if write == "create" else write), params)
    assert constraint(excinfo) == NOT_FOUND
    assert await money_state(db_env) == before


# ---------------------------------------------------------------- payments
async def test_a_payment_waits_for_the_receiver(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    payment = await pay(world, app_sessionmaker, "bob", "bob", "alice", 70)
    assert await statuses(db_env) == {payment: "pending"}
    assert await admin_query(
        db_env.admin_url, "SELECT custodian_person_id FROM ledger_transfers"
    ) == [(None,)]
    await decide(world, app_sessionmaker, "alice", CONFIRM, payment)
    # A payment of X from Bob to Alice raises his balance by X and lowers hers.
    assert await balances(db_env, world) == {"bob": 70, "alice": -70}
    assert await _lines(db_env, world, "payment") == [
        (payment, "alice", "alice", 70),
        (payment, "alice", "bob", -70),
    ]
    assert await cash(db_env, world.group["id"]) == 0
    assert await broken(db_env) == []


async def test_what_the_receiver_records_is_confirmed_at_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    payment = await pay(world, app_sessionmaker, "alice", "bob", "alice", 70)
    assert await statuses(db_env) == {payment: "confirmed"}
    assert await balances(db_env, world) == {"bob": 70, "alice": -70}


@pytest.mark.parametrize("how", ["left", "deleted"])
@pytest.mark.parametrize(("who", "gone"), [("bob", "alice"), ("alice", "bob")])
async def test_a_payment_with_someone_who_is_gone_stands(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str, who: str, gone: str
) -> None:
    """The payer records "I paid", the receiver "I received"."""
    await _leave(db_env, world, gone, how)
    payment = await pay(world, app_sessionmaker, who, "bob", "alice", 70)
    assert await statuses(db_env) == {payment: "confirmed"}
    assert await balances(db_env, world) == {"bob": 70, "alice": -70}
    assert await broken(db_env) == []


async def test_a_payment_needs_no_custodian(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await set_custodian(world, None)
    payment = await pay(world, app_sessionmaker, "bob", "bob", "alice", 70)
    await decide(world, app_sessionmaker, "alice", CONFIRM, payment)
    assert await balances(db_env, world) == {"bob": 70, "alice": -70}


# (caller, changes of a payment of Bob to Alice that Bob records)
_WRONG_PAYMENTS = {
    "a third person": ("dan", {}),
    "the custodian": ("carol", {}),
    "no sender": ("bob", {"from_": None}),
    "no receiver": ("bob", {"to_": None}),
    "oneself": ("bob", {"to_": "bob"}),
    "to a dependent": ("bob", {"to_": "child"}),
    "from a dependent": ("alice", {"from_": "child"}),
    "to another group": ("bob", {"to_": "eve"}),
    "from another group": ("alice", {"from_": "eve"}),
    "to an unknown person": ("bob", {"to_": "unknown"}),
}


@pytest.mark.parametrize("case", _WRONG_PAYMENTS)
async def test_a_wrong_payment_is_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, case: str
) -> None:
    who, change = _WRONG_PAYMENTS[case]
    params = payment_request(world, "bob", "alice", 100)
    for side, name in change.items():
        params[side] = None if name is None else world.pid[name]
    before = await money_state(db_env)
    await refused(world, app_sessionmaker, who, CREATE, params, TRANSFER_PARTY)
    assert await money_state(db_env) == before


# Bob's pending payment to Alice.
@pytest.mark.parametrize(
    ("who", "statement", "name"),
    [
        ("bob", CONFIRM, "opendong_transfer_not_confirmer"),
        ("bob", REJECT, "opendong_transfer_not_confirmer"),
        ("alice", CANCEL, "opendong_transfer_not_creator"),
        *[
            (who, statement, NOT_FOUND)
            for who in ("carol", "dan", "eve")
            for statement in (CONFIRM, REJECT, CANCEL)
        ],
    ],
)
async def test_only_the_right_person_decides_a_payment(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, who: str, statement: str, name: str
) -> None:
    payment = await pay(world, app_sessionmaker, "bob", "bob", "alice", 100)
    before = await money_state(db_env)
    await refused(world, app_sessionmaker, who, statement, {"id": payment}, name)
    assert await money_state(db_env) == before


@pytest.mark.parametrize("statement", [CONFIRM, REJECT, CANCEL])
async def test_a_decision_on_a_payment_is_final(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str
) -> None:
    payment = await pay(world, app_sessionmaker, "bob", "bob", "alice", 100)
    who = "bob" if statement == CANCEL else "alice"
    await decide(world, app_sessionmaker, who, statement, payment)
    before = await money_state(db_env)
    await decide(world, app_sessionmaker, who, statement, payment)
    for late, by in ((CONFIRM, "alice"), (REJECT, "alice"), (CANCEL, "bob")):
        if late != statement:
            await refused(
                world, app_sessionmaker, by, late, {"id": payment},
                "opendong_transfer_not_pending",
            )  # fmt: skip
    assert await money_state(db_env) == before
    assert await balances(db_env, world) == (
        {"bob": 100, "alice": -100} if statement == CONFIRM else {}
    )


async def test_a_pending_payment_is_no_fund_transfer(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """It blocks neither a direct change of the custodian, nor an offer or its acceptance."""
    await pay(world, app_sessionmaker, "bob", "bob", "alice", 100)
    await pay(world, app_sessionmaker, "carol", "carol", "alice", 100)
    await set_custodian(world, "dan")
    await set_custodian(world, "carol")
    await deposit(world, app_sessionmaker, "bob", 10)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]})
    await run(world, app_sessionmaker, "bob", ACCEPT)
    assert await custodian_of(db_env, world.group["id"]) == world.pid["bob"]


# ---------------------------------------------------------------- the limit of pending items
async def test_transfers_and_debts_share_the_limit_of_50_pending(
    world: World, app_sessionmaker: Sm
) -> None:
    async with tenant(world, app_sessionmaker, "bob") as s:
        for amount in range(1, 21):
            await s.execute(text(CREATE), request(world, "deposit", "bob", amount))
            await s.execute(text(CREATE), payment_request(world, "bob", "alice", amount))
        first = debt_request(world, "alice", "bob", 1)
        await s.execute(text(CREATE_DEBT), first)
        for amount in range(2, 11):
            await s.execute(text(CREATE_DEBT), debt_request(world, "alice", "bob", amount))
    over = (
        (CREATE_DEBT, debt_request(world, "alice", "bob", 99)),
        (CREATE, payment_request(world, "bob", "alice", 99)),
        (CREATE, request(world, "deposit", "bob", 99)),
    )
    for statement, params in over:
        await refused(world, app_sessionmaker, "bob", statement, params, LIMIT)
    assert await run(world, app_sessionmaker, "bob", CREATE_DEBT, first) is False
    # What is decided at once is not counted, and neither is what others created.
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 5)
    await pay(world, app_sessionmaker, "bob", "alice", "bob", 5)
    await debt(world, app_sessionmaker, "alice", "bob", "alice", 5)
    await run(world, app_sessionmaker, "bob", CANCEL_DEBT, {"id": first["id"]})
    assert await run(world, app_sessionmaker, "bob", over[0][0], over[0][1]) is True
    await refused(world, app_sessionmaker, "bob", over[1][0], over[1][1], LIMIT)


# ---------------------------------------------------------------- read committed
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
@pytest.mark.parametrize(
    "write",
    ["create debt", "accept", "reject", "cancel", "create payment", "confirm payment"],
)
async def test_debts_and_payments_need_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, write: str, isolation: str
) -> None:
    entered = await debt(world, app_sessionmaker, "alice", "bob", "alice", 100)
    payment = await pay(world, app_sessionmaker, "alice", "alice", "bob", 100)
    who, statement, params = {
        "create debt": ("bob", CREATE_DEBT, debt_request(world, "bob", "alice", 1)),
        "accept": ("bob", ACCEPT_DEBT, {"id": entered}),
        "reject": ("bob", REJECT_DEBT, {"id": entered}),
        "cancel": ("alice", CANCEL_DEBT, {"id": entered}),
        "create payment": ("bob", CREATE, payment_request(world, "bob", "alice", 1)),
        "confirm payment": ("bob", CONFIRM, {"id": payment}),
    }[write]
    before = await money_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await bind(s, getattr(world, who), world.group["id"])
            await s.execute(text(statement), params)
    assert "needs the read committed isolation level" in str(excinfo.value.orig)
    assert await money_state(db_env) == before


# ---------------------------------------------------------------- who reads what
async def _seen(s) -> tuple[set[str], set[str], set[str]]:
    """The debts, the transfers and the entries of debts and payments."""
    queries = (
        "SELECT id FROM ledger_debts",
        "SELECT id FROM ledger_transfers",
        "SELECT COALESCE(debt_id, transfer_id) FROM ledger_entries "
        "WHERE kind IN ('debt', 'payment')",
    )
    return tuple([{str(i) for (i,) in await s.execute(text(q))} for q in queries])


@pytest.fixture
async def history(world: World, app_sessionmaker: Sm) -> dict[str, str]:
    """Bob owes Alice (accepted) and claims from Dan (pending); he paid Alice (confirmed)."""
    return {
        "debt": await debt(world, app_sessionmaker, "bob", "bob", "alice", 100),
        "claim": await debt(world, app_sessionmaker, "bob", "dan", "bob", 7),
        "payment": await pay(world, app_sessionmaker, "alice", "bob", "alice", 3),
    }


@pytest.mark.parametrize(
    ("who", "debts", "payments"),
    [
        ("alice", ["debt"], ["payment"]),  # an admin sees her own only
        ("bob", ["debt", "claim"], ["payment"]),
        ("carol", [], []),  # the custodian sees nothing of others
        ("dan", ["claim"], []),  # an admin too
    ],
)
async def test_who_reads_which_debt_and_payment(
    world: World, app_sessionmaker: Sm, history: dict, who, debts: list, payments: list
) -> None:
    posted = {history[n] for n in [*debts, *payments] if n != "claim"}
    async with tenant(world, app_sessionmaker, who) as s:
        assert await _seen(s) == (
            {history[n] for n in debts},
            {history[n] for n in payments},
            posted,
        )


@pytest.mark.parametrize(
    ("user", "group"),
    [(None, None), ("", ""), ("bob", None), ("bob", ""), (None, "group"), ("", "group"),
     ("eve", "group"), ("eve", "other"), ("bob", "other")],
)  # fmt: skip
async def test_wrong_or_empty_settings_read_no_debt(
    world: World, app_sessionmaker: Sm, history: dict, user, group
) -> None:
    async with app_sessionmaker() as s, s.begin():
        await bind(
            s,
            getattr(world, user) if user else user,
            getattr(world, group)["id"] if group else group,
        )
        assert await _seen(s) == (set(), set(), set())


async def test_a_member_who_left_reads_no_debt(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, history: dict
) -> None:
    await _leave(db_env, world, "bob", "left")
    async with tenant(world, app_sessionmaker, "bob") as s:
        assert await _seen(s) == (set(), set(), set())


# ---------------------------------------------------------------- account deletion
@pytest.fixture
async def open_items(world: World, app_sessionmaker: Sm) -> dict[str, str]:
    """Pending: Bob claims from Alice, Dan claims from Bob, Alice claims from Dan, Bob pays
    Alice, Alice pays Bob."""
    sm = app_sessionmaker
    return {
        "bob claims": await debt(world, sm, "bob", "alice", "bob", 1),
        "from bob": await debt(world, sm, "dan", "bob", "dan", 2),
        "others": await debt(world, sm, "alice", "dan", "alice", 3),
        "bob pays": await pay(world, sm, "bob", "bob", "alice", 4),
        "to bob": await pay(world, sm, "alice", "alice", "bob", 5),
        "done": await debt(world, sm, "bob", "bob", "alice", 6),
    }


async def test_a_deletion_cancels_the_pending_debts_and_payments(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, open_items: dict
) -> None:
    async with tenant(world, app_sessionmaker, "bob") as s:
        await s.execute(text(RELEASE))
        await s.execute(text(DELETE_ACCOUNT))
    got = await debt_statuses(db_env) | await statuses(db_env)
    assert {name: got[i] for name, i in open_items.items()} == {
        "bob claims": "cancelled",
        "from bob": "cancelled",
        "others": "pending",
        "bob pays": "cancelled",
        "to bob": "cancelled",
        "done": "confirmed",
    }
    assert await balances(db_env, world) == {"bob": -6, "alice": 6}
    assert await broken(db_env) == []


async def test_without_the_deletion_no_debt_is_cancelled(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, open_items: dict
) -> None:
    before = await money_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, app_sessionmaker, "bob", RELEASE)
    assert constraint(excinfo) == "opendong_release_without_deletion"
    assert await money_state(db_env) == before


# ---------------------------------------------------------------- fund first
@pytest.mark.parametrize("case", _FORMULA)
async def test_the_cover_of_real_debts_and_payments_matches_the_pure_rule(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, case: str
) -> None:
    """The cases of test_fund_cover.py through the write door; Bob owes 50 from an event."""
    personal_debt, paid, held, refund, expected = _FORMULA[case]
    sm = app_sessionmaker
    if held:
        await deposit(world, sm, "bob", held)
    if refund:
        await create(world, sm, "carol", "refund", "bob", refund)
    # An accepted debt, entered by whoever owes; a payment, recorded by the receiver.
    if personal_debt > 0:
        await debt(world, sm, "bob", "bob", "alice", personal_debt)
    elif personal_debt < 0:
        await debt(world, sm, "alice", "alice", "bob", -personal_debt)
    if paid > 0:
        await pay(world, sm, "alice", "bob", "alice", paid)
    elif paid < 0:
        await pay(world, sm, "bob", "alice", "bob", -paid)
    assert await _covers(db_env, world) == []  # a debt or a payment covers nothing
    event = await _event_debt(world, sm, {"alice": 50, "bob": 50})
    balance = -50 - personal_debt + paid
    assert cover.cover(held, refund, cover.due(balance, -personal_debt, paid)) == expected
    assert await _covers(db_env, world) == ([("bob", expected, event)] if expected else [])
    assert (await balances(db_env, world)).get("bob", 0) == balance + expected
    await _check_fund(db_env, world)


async def test_owes_100_personally_and_50_from_an_event_and_pays_100(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The example of the ADR: the payment goes against the personal debt first, so the 50 of
    the event remain and the next deposit covers them, and only them."""
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "dan", 100)
    await _event_debt(world, sm, {"alice": 50, "bob": 50})
    payment = await pay(world, sm, "bob", "bob", "dan", 100)
    await decide(world, sm, "dan", CONFIRM, payment)
    assert (await balances(db_env, world))["bob"] == -50
    await deposit(world, sm, "bob", 1000)
    assert await _covers(db_env, world) == [("bob", 50, None)]
    assert await balances(db_env, world, "deposit") == {"bob": 950}
    await _check_fund(db_env, world)


@pytest.mark.parametrize("how", ["an accepted debt", "a confirmed payment"])
async def test_neither_a_debt_nor_a_payment_runs_the_cover_step(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    """ "Fund first" lists a finalize, a confirmed deposit and a dropped refund only."""
    sm = app_sessionmaker
    await deposit(world, sm, "bob", 100)
    if how == "an accepted debt":
        # Bob is owed 40 personally, then owes 70 from an event: 30 are covered at finalize.
        await _event_debt(world, sm, {"alice": 1, "bob": 70})
        assert (await balances(db_env, world, "deposit"))["bob"] == 30
        before = await _covers(db_env, world)
        claim = await debt(world, sm, "bob", "dan", "bob", 40)
        assert (await debt_statuses(db_env))[claim] == "pending"
        await run(world, sm, "dan", ACCEPT_DEBT, {"id": claim})
    else:
        before = await _covers(db_env, world)
        payment = await pay(world, sm, "dan", "dan", "bob", 40)
        # Bob received money: he owes 40 now, and has a deposit that could pay it.
        await decide(world, sm, "bob", CONFIRM, payment)
    assert await _covers(db_env, world) == before
    await _check_fund(db_env, world)


async def test_a_debt_never_changes_what_a_pending_payout_may_take(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """Debts and payments move balances between members: free cash stays."""
    sm = app_sessionmaker
    await deposit(world, sm, "bob", 500)
    await _event_debt(world, sm, {"alice": 100, "bob": 500})
    payout = await create(world, sm, "carol", "payout", "alice", 500)
    await debt(world, sm, "alice", "alice", "dan", 500)
    await decide(world, sm, "alice", CONFIRM, payout)
    assert await balances(db_env, world) == {"alice": -500, "dan": 500}
    await _check_fund(db_env, world)


# ---------------------------------------------------------------- random sequences
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
async def test_any_sequence_with_debts_and_payments_keeps_the_invariants(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, seed: int
) -> None:
    rng = random.Random(seed)  # noqa: S311 - a repeatable test, nothing secret
    sm = app_sessionmaker
    people = ("alice", "bob", "carol")
    events = []
    for n in range(2):
        event = await world.event(world.alice, people)
        await add(world.alice, world, event, lump(world, {people[(seed + n) % 3]: 900 * (n + 1)}))
        events.append((event["id"], 300 * (n + 1)))
    finalized: set[str] = set()
    # (id, who cancels, who confirms, statements: confirm, reject, cancel)
    items: list[tuple[str, str, str, tuple[str, str, str]]] = []
    ops = ("finalize", "reopen", "fund", "payment", "debt", "decide")
    done = dict.fromkeys(ops, 0)
    for step in range(120):
        op = rng.choices(ops, (1, 1, 3, 3, 3, 5))[0]
        amount = rng.choice((1, 100, 300, 450, 900))
        digest = hashlib.sha256(f"{seed}/{step}".encode()).digest()
        try:
            if op == "finalize":
                left = [e for e in events if e[0] not in finalized]
                if not left:
                    continue
                event_id, share = rng.choice(left)
                async with tenant(world, sm, "alice") as s:
                    await finalize_in(s, event_id, charges(world, dict.fromkeys(people, share)), [])
                finalized.add(event_id)
            elif op == "reopen":
                if not finalized:
                    continue
                event_id = rng.choice(sorted(finalized))
                await _reopen(world, sm, event_id)
                finalized.remove(event_id)
            elif op == "fund":
                kind = rng.choice(("deposit", "deposit", "refund", "payout"))
                member = rng.choice(people)
                who = rng.choice((member, "carol")) if kind == "deposit" else "carol"
                params = request(world, kind, member, amount) | {"hash": digest}
                await run(world, sm, who, CREATE, params)
                confirmer = "carol" if kind == "deposit" else member
                items.append((params["id"], who, confirmer, (CONFIRM, REJECT, CANCEL)))
            elif op in ("payment", "debt"):
                first, second = rng.sample(people, 2)
                who = rng.choice((first, second))
                if op == "payment":
                    params = payment_request(world, first, second, amount) | {"hash": digest}
                    await run(world, sm, who, CREATE, params)
                    items.append((params["id"], who, second, (CONFIRM, REJECT, CANCEL)))
                else:
                    params = debt_request(world, first, second, amount) | {"hash": digest}
                    await run(world, sm, who, CREATE_DEBT, params)
                    statements = (ACCEPT_DEBT, REJECT_DEBT, CANCEL_DEBT)
                    # Only the creditor cancels a debt, also one the debtor entered.
                    items.append((params["id"], second, first, statements))
            else:
                if not items:
                    continue
                item_id, canceller, confirmer, statements = rng.choice(items)
                statement = rng.choice((statements[0], *statements))
                who = canceller if statement == statements[2] else confirmer
                await run(world, sm, who, statement, {"id": item_id})
            done[op] += 1
        except DBAPIError as exc:
            name = exc.orig.__cause__.constraint_name
            expected = {*_EXPECTED, "opendong_debt_not_pending"}
            assert name in expected, f"seed {seed} step {step}: {exc.orig}"
        await _check_fund(db_env, world)
    assert all(done.values()), done
    kinds = await admin_query(db_env.admin_url, "SELECT DISTINCT kind FROM ledger_entries")
    assert {("debt",), ("payment",)} <= set(kinds)


def test_every_refusal_of_0012_has_its_answer_or_is_a_defect() -> None:
    from app.errors import CHECK_VIOLATIONS

    source = (SERVER_DIR / "migrations" / "versions" / "0012_debts_payments.py").read_text()
    raised = {part.split('"')[0] for part in source.split('"opendong_')[1:]}
    defects = {"debt_final"}
    assert {f"opendong_{name}" for name in raised - defects} <= set(CHECK_VIOLATIONS)
    assert not {f"opendong_{name}" for name in defects} & set(CHECK_VIOLATIONS)
