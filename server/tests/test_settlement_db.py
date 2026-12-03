"""0013_settlement_access below the service (ADR-0007): the three definer functions and the
open-state guard, as the application role. Alice and Dan are admins, Carol holds the fund and
is not an admin, Eve is alone in a second group."""

import asyncio
import random

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.ledger import cover
from app.ledger.settlement import PendingItem, apply_pending
from tests.conftest import DbEnv, admin_query, wipe
from tests.debts_helpers import (
    ACCEPT_DEBT,
    CANCEL_DEBT,
    CREATE_DEBT,
    debt,
    debt_request,
    pay,
    payment_request,
)
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    Sm,
    as_replica,
    constraint,
    outcome,
    tenant,
    two_sessions,
    until_blocked,
)
from tests.fund_helpers import (
    CANCEL,
    CONFIRM,
    CREATE,
    OFFER,
    WITHDRAW,
    create,
    decide,
    deposit,
    run,
    set_custodian,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import new_id, owner_session

OPEN = "opendong_member_open_state"
HAS_CASH = "opendong_custodian_has_cash"
INPUTS = "SELECT free_cash, balances FROM app_settlement_inputs()"
PAYEE = "SELECT payment_card, iban FROM app_payee_account(:p)"
STATE = "SELECT app_member_open_state(:p)"
LEAVE = "UPDATE group_people SET left_at = now() WHERE id = :p"
RELEASE = "SELECT ledger_release_deleted_member()"
DELETE_ACCOUNT = "UPDATE users SET deleted_at = now() WHERE id = app_current_user_id()"
MEMBERS = ("alice", "bob", "carol", "dan")


def card_of(name: str) -> str:
    return f"card-{name}"


@pytest.fixture
async def world(make_api) -> World:
    """Every user has a card and an IBAN (any text will do below the service)."""
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    for name in (*MEMBERS, "eve"):
        await admin_query(
            world.alice.api.db_env.admin_url,
            "UPDATE users SET payment_card = :c, iban = :i WHERE id = :u",
            c=card_of(name),
            i=f"iban-{name}",
            u=getattr(world, name).id,
        )
    return world


async def _inputs(world: World, sm: Sm, who: str, group: dict | None = None) -> list:
    async with tenant(world, sm, who, group) as s:
        rows = (await s.execute(text(INPUTS))).all()
    names = {pid: name for name, pid in world.pid.items()}
    return [
        (free, {names[b["person_id"]]: b["balance"] for b in balances}) for free, balances in rows
    ]


async def _payee(
    world: World, sm: Sm, who: str, target: str, group: dict | None = None
) -> str | None:
    """The card ``who`` gets for ``target``; the IBAN comes and goes with it."""
    async with tenant(world, sm, who, group) as s:
        rows = (await s.execute(text(PAYEE), {"p": world.pid[target]})).all()
    if not rows:
        return None
    assert [tuple(r) for r in rows] == [(card_of(target), f"iban-{target}")]
    return rows[0][0]


async def _payees(world: World, sm: Sm, who: str) -> set[str]:
    return {
        name for name in (*MEMBERS, "child", "eve", "unknown") if await _payee(world, sm, who, name)
    }


async def _state(
    world: World, sm: Sm, who: str, target: str, group: dict | None = None
) -> bool | None:
    async with tenant(world, sm, who, group) as s:
        return (await s.execute(text(STATE), {"p": world.pid[target]})).scalar_one()


async def _leave(world: World, sm: Sm, who: str, target: str) -> str | None:
    """``who`` marks ``target`` as left; the refusal of the commit, if any."""
    return await outcome(run(world, sm, who, LEAVE, {"p": world.pid[target]}))


async def _left(db_env: DbEnv, world: World, name: str) -> bool:
    ((gone,),) = await admin_query(
        db_env.admin_url,
        "SELECT left_at IS NOT NULL FROM group_people WHERE id = :p",
        p=world.pid[name],
    )
    return gone


async def _gone(db_env: DbEnv, world: World, name: str, how: str) -> None:
    """As the superuser states it, in replica mode: no trigger judges it."""
    if how == "left":
        sql = "UPDATE group_people SET left_at = now() WHERE id = :i"
        ident = world.pid[name]
    else:
        sql = "UPDATE users SET deleted_at = now() WHERE id = :i"
        ident = getattr(world, name).id
    await as_replica(db_env, (sql, {"i": ident}))


# ---------------------------------------------------------------- the functions
@pytest.mark.parametrize(
    ("signature", "definer", "app_may_run"),
    [
        ("app_settlement_inputs()", True, True),
        ("app_payee_account(uuid)", True, True),
        ("app_member_open_state(uuid)", True, True),
        ("my_ledger_line_export()", True, True),
        ("my_transfer_export()", True, True),
        ("my_debt_export()", True, True),
        ("ledger_open_state_guard()", True, False),
        ("ledger_adjusted_state(uuid)", False, False),
        ("ledger_open_state(uuid, uuid)", False, False),
    ],
)
async def test_the_functions_of_0013(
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
        "SELECT * FROM ledger_adjusted_state(app_current_group_id())",
        "SELECT ledger_open_state(app_current_group_id(), app_current_person_id())",
    ],
)
async def test_the_app_cannot_call_the_internal_readers(
    world: World, app_sessionmaker: Sm, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied for function"):
        await run(world, app_sessionmaker, "alice", statement)


@pytest.mark.parametrize("setting", ["nothing", "no user", "no group", "foreign group"])
async def test_the_functions_tell_nothing_without_a_membership(
    world: World, app_sessionmaker: Sm, setting: str
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    values = {
        "nothing": {},
        "no user": {"app.group_id": world.group["id"]},
        "no group": {"app.user_id": world.alice.id},
        "foreign group": {"app.user_id": world.eve.id, "app.group_id": world.group["id"]},
    }[setting]
    async with sm() as s, s.begin():
        for name, value in values.items():
            await s.execute(text("SELECT set_config(:n, :v, true)"), {"n": name, "v": value})
        assert (await s.execute(text(INPUTS))).all() == []
        for target in ("alice", "carol"):
            person = {"p": world.pid[target]}
            assert (await s.execute(text(PAYEE), person)).all() == []
            assert (await s.execute(text(STATE), person)).scalar_one() is None


async def test_a_second_group_and_foreign_people(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    # Eve in her own group sees nothing of the first, whoever she names.
    assert await _inputs(world, sm, "eve", world.other) == [(0, {})]
    for target in MEMBERS:
        assert await _payee(world, sm, "eve", target, world.other) is None
        assert await _state(world, sm, "eve", target, world.other) is None
    # A member of the first group names Eve; bound to Eve's group, they get nothing.
    for caller in ("alice", "bob", "carol"):
        assert await _payee(world, sm, caller, "eve") is None
        assert await _state(world, sm, caller, "eve") is None
        assert await _inputs(world, sm, caller, world.other) == []
        assert await _payee(world, sm, caller, "eve", world.other) is None


async def test_a_gone_member_calls_nothing_and_is_no_target(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    await _gone(db_env, world, "alice", "left")
    assert await _inputs(world, sm, "alice") == []
    assert await _payee(world, sm, "alice", "carol") is None
    assert await _state(world, sm, "alice", "alice") is None
    # The balance stays in the netting; the account does not come with it.
    assert await _inputs(world, sm, "bob") == [(0, {"alice": 100, "bob": -100})]
    assert await _payee(world, sm, "bob", "alice") is None
    assert await _state(world, sm, "dan", "alice") is None


@pytest.mark.parametrize("function", ["my_ledger_line_export", "my_debt_export"])
async def test_the_export_functions_follow_the_session_user(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, function: str
) -> None:
    """Whatever group is bound: nothing without a user and nothing of a deleted account."""
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    count = text(f"SELECT count(*) FROM {function}()")  # noqa: S608
    async with tenant(world, sm, "bob", world.other) as s:
        assert (await s.execute(count)).scalar_one() == 1
    async with sm() as s, s.begin():
        await s.execute(
            text("SELECT set_config('app.group_id', :g, true)"), {"g": world.group["id"]}
        )
        assert (await s.execute(count)).scalar_one() == 0
    async with tenant(world, sm, "eve") as s:
        assert (await s.execute(count)).scalar_one() == 0
    await _gone(db_env, world, "bob", "deleted")
    async with tenant(world, sm, "bob") as s:
        assert (await s.execute(count)).scalar_one() == 0


@pytest.mark.parametrize("target", ["alice", "carol"])
async def test_no_data_of_a_deleted_account(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, target: str
) -> None:
    """Also while the row of the person is not marked as left, and also for the custodian."""
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    assert await _payee(world, sm, "bob", target) == card_of(target)
    await _gone(db_env, world, target, "deleted")
    assert await _payee(world, sm, "bob", target) is None
    assert await _state(world, sm, "dan", target) is None
    assert await _inputs(world, sm, target) == []


# ---------------------------------------------------------------- the payee rule
async def test_the_payee_rule(db_env: DbEnv, world: World, app_sessionmaker: Sm) -> None:
    sm = app_sessionmaker
    # Nothing is open: only the custodian's account, for everyone.
    for caller in MEMBERS:
        assert await _payees(world, sm, caller) == {"carol"}
    await debt(world, sm, "bob", "bob", "alice", 100)
    await debt(world, sm, "dan", "dan", "carol", 40)
    # Who owes sees who is owed. A creditor, even an admin, sees no one else.
    assert await _payees(world, sm, "bob") == {"alice", "carol"}
    assert await _payees(world, sm, "dan") == {"alice", "carol"}
    assert await _payees(world, sm, "alice") == {"carol"}
    # The custodian has no free cash, so owes nobody anything from the fund.
    assert await _payees(world, sm, "carol") == {"carol"}


async def test_the_custodian_sees_creditors_only_with_free_cash(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await _journal(db_env, world, _credit_from_the_fund("alice", 100))
    assert await _inputs(world, sm, "bob") == [(100, {"alice": 100})]
    assert await _payees(world, sm, "carol") == {"alice", "carol"}
    # Another member is no custodian: neither an admin nor one with nothing open.
    assert await _payees(world, sm, "dan") == {"carol"}
    assert await _payees(world, sm, "bob") == {"carol"}
    # A pending payout takes the free cash and the credit.
    waiting = await create(world, sm, "carol", "payout", "alice", 100)
    assert await _inputs(world, sm, "bob") == [(0, {})]
    assert await _payees(world, sm, "carol") == {"carol"}
    await decide(world, sm, "carol", CANCEL, waiting)
    assert await _payees(world, sm, "carol") == {"alice", "carol"}


async def test_a_pending_payment_closes_the_payee_account(
    world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    part = await pay(world, sm, "bob", "bob", "alice", 60)
    assert await _inputs(world, sm, "dan") == [(0, {"alice": 40, "bob": -40})]
    assert await _payee(world, sm, "bob", "alice") == card_of("alice")
    rest = await pay(world, sm, "bob", "bob", "alice", 500)
    assert await _inputs(world, sm, "dan") == [(0, {})]
    assert await _payee(world, sm, "bob", "alice") is None
    # The larger claim alone still covers the whole debt; without both it is open again.
    await decide(world, sm, "bob", CANCEL, part)
    assert await _payee(world, sm, "bob", "alice") is None
    await decide(world, sm, "bob", CANCEL, rest)
    assert await _payee(world, sm, "bob", "alice") == card_of("alice")


async def test_an_unconfirmed_claim_reveals_no_card(world: World, app_sessionmaker: Sm) -> None:
    """A payment of someone who owes nothing counts for nothing: they stay no debtor."""
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 100)
    await pay(world, sm, "dan", "dan", "alice", 500)
    assert await _inputs(world, sm, "dan") == [(0, {"alice": 100, "bob": -100})]
    assert await _payees(world, sm, "dan") == {"carol"}


async def test_without_a_custodian_nobody_is_the_custodian(
    world: World, app_sessionmaker: Sm
) -> None:
    await set_custodian(world, None)
    for caller in MEMBERS:
        assert await _payees(world, app_sessionmaker, caller) == set()


# ---------------------------------------------------------------- the settlement inputs
async def _journal(db_env: DbEnv, world: World, lines: list[tuple]) -> None:
    """One entry of the owner: ``(kind, account, person, amount)``, all of one kind."""
    entry = new_id()
    async with owner_session(db_env) as s:
        await s.execute(
            text("INSERT INTO ledger_entries (id, group_id, kind) VALUES (:i, :g, :k)"),
            {"i": entry, "g": world.group["id"], "k": lines[0][0]},
        )
        for _, account, name, amount in lines:
            await s.execute(
                text(
                    "INSERT INTO ledger_lines (entry_id, group_id, account, person_id, amount) "
                    "VALUES (:i, :g, :a, CAST(:p AS uuid), :n)"
                ),
                {
                    "i": entry,
                    "g": world.group["id"],
                    "a": account,
                    "p": None if name is None else world.pid[name],
                    "n": amount,
                },
            )


def _credit_from_the_fund(name: str, amount: int) -> list[tuple]:
    """Raises a balance and the free cash alike."""
    return [("payout", "fund", None, amount), ("payout", "member", name, -amount)]


async def _raw_pending(db_env: DbEnv, world: World, item: tuple) -> None:
    kind, sender, receiver, amount = item
    async with owner_session(db_env) as s:
        await s.execute(
            text(
                "INSERT INTO ledger_transfers (id, group_id, kind, from_person_id, "
                "to_person_id, custodian_person_id, amount, status, created_by_person_id, "
                "create_hash) VALUES (gen_random_uuid(), :g, :k, CAST(:f AS uuid), "
                "CAST(:t AS uuid), CAST(:c AS uuid), :n, 'pending', :me, sha256('x'))"
            ),
            {
                "g": world.group["id"],
                "k": kind,
                "f": None if sender is None else world.pid[sender],
                "t": None if receiver is None else world.pid[receiver],
                "c": None if kind == "payment" else world.pid["carol"],
                "n": amount,
                "me": world.pid["carol"],
            },
        )


async def _expected(db_env: DbEnv, world: World) -> tuple[int, dict[str, int]]:
    """``apply_pending`` of the service on what the superuser reads."""
    sums = await admin_query(
        db_env.admin_url,
        "SELECT l.person_id, -sum(l.amount), "
        "COALESCE(-sum(l.amount) FILTER (WHERE e.kind = 'debt'), 0), "
        "COALESCE(-sum(l.amount) FILTER (WHERE e.kind = 'payment'), 0) "
        "FROM ledger_lines l JOIN ledger_entries e ON e.id = l.entry_id "
        "WHERE l.account = 'member' GROUP BY 1",
    )
    balances = {p: int(b) for p, b, _, _ in sums}
    due = {p: cover.due(int(b), int(pd), int(net)) for p, b, pd, net in sums}
    rows = await admin_query(
        db_env.admin_url,
        "SELECT id, kind, created_at, amount, from_person_id, to_person_id "
        "FROM ledger_transfers WHERE status = 'pending' AND kind <> 'refund'",
    )
    items = [PendingItem(i, k, at, n, f, t) for i, k, at, n, f, t in rows]
    adjusted, free = apply_pending(balances, sum(balances.values()), due, items)
    names = {pid: name for name, pid in world.pid.items()}
    return free, {names[str(p)]: b for p, b in adjusted.items() if b}


async def test_the_inputs_are_apply_pending(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """Random journals and pending items: the SQL and app/ledger/settlement.py agree."""
    rng = random.Random(13)  # noqa: S311 - repeatable test data
    changed = 0
    for _ in range(25):
        await wipe(
            db_env.admin_url,
            "TRUNCATE ledger_lines, ledger_entries, transfer_receipts, ledger_transfers",
        )
        for _ in range(rng.randint(1, 8)):
            a, b = rng.sample(MEMBERS, 2)
            amount = rng.randint(1, 20) * 5
            kind = rng.choice(["cover", "debt", "payment", "payout"])
            if kind == "payout":
                lines = _credit_from_the_fund(a, amount)
            else:
                lines = [(kind, "member", a, amount), (kind, "member", b, -amount)]
            await _journal(db_env, world, lines)
        before = await _expected(db_env, world)
        for _ in range(rng.randint(0, 7)):
            a, b = rng.sample(MEMBERS, 2)
            kind = rng.choice(["payment", "payout", "deposit", "refund"])
            sides = {
                "payment": (a, b),
                "payout": (None, b),
                "deposit": (a, None),
                "refund": (None, b),
            }[kind]
            await _raw_pending(db_env, world, (kind, *sides, rng.randint(1, 20) * 5))
        free, balances = await _expected(db_env, world)
        assert await _inputs(world, app_sessionmaker, "bob") == [(free, balances)]
        assert sum(balances.values()) == free >= 0
        changed += (free, balances) != before
    assert changed > 5


# ---------------------------------------------------------------- the open state
async def _balance(db_env: DbEnv, world: World, sm: Sm) -> None:
    await debt(world, sm, "bob", "bob", "alice", 5)


async def _deposit(db_env: DbEnv, world: World, sm: Sm) -> None:
    await deposit(world, sm, "bob", 5)


async def _payment_sent(db_env: DbEnv, world: World, sm: Sm) -> None:
    await pay(world, sm, "bob", "bob", "alice", 5)


async def _payment_received(db_env: DbEnv, world: World, sm: Sm) -> None:
    await pay(world, sm, "alice", "alice", "bob", 5)


async def _pending_deposit(db_env: DbEnv, world: World, sm: Sm) -> None:
    await create(world, sm, "bob", "deposit", "bob", 5)


async def _debt_as_debtor(db_env: DbEnv, world: World, sm: Sm) -> None:
    await debt(world, sm, "alice", "bob", "alice", 5)


async def _debt_as_creditor(db_env: DbEnv, world: World, sm: Sm) -> None:
    # Recorded by a creditor who is bob: alice, the debtor, has not accepted it.
    await debt(world, sm, "bob", "alice", "bob", 5)


async def _offer(db_env: DbEnv, world: World, sm: Sm) -> None:
    await deposit(world, sm, "alice", 5)
    await run(world, sm, "alice", OFFER, {"p": world.pid["bob"]})


OPEN_STATES = [
    _balance,
    _deposit,
    _payment_sent,
    _payment_received,
    _pending_deposit,
    _debt_as_debtor,
    _debt_as_creditor,
    _offer,
]


@pytest.mark.parametrize("make", OPEN_STATES)
@pytest.mark.parametrize("who", ["bob", "dan"])
async def test_an_open_state_refuses_leaving_and_removal(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, make, who: str
) -> None:
    sm = app_sessionmaker
    assert await _state(world, sm, "bob", "bob") is False
    await make(db_env, world, sm)
    assert await _state(world, sm, "bob", "bob") is True
    assert await _state(world, sm, "dan", "bob") is True
    assert await _leave(world, sm, who, "bob") == OPEN
    assert not await _left(db_env, world, "bob")


async def test_settled_and_decided_items_do_not_hold_a_member(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 5)
    paid = await pay(world, sm, "bob", "bob", "alice", 5)
    await decide(world, sm, "alice", CONFIRM, paid)
    dropped = await pay(world, sm, "bob", "bob", "alice", 5)
    await decide(world, sm, "bob", CANCEL, dropped)
    await deposit(world, sm, "alice", 5)
    await run(world, sm, "alice", OFFER, {"p": world.pid["bob"]})
    await run(world, sm, "alice", WITHDRAW)
    assert await _state(world, sm, "bob", "bob") is False
    assert await _leave(world, sm, "bob", "bob") is None
    assert await _left(db_env, world, "bob")


async def test_only_the_person_or_an_admin_asks(world: World, app_sessionmaker: Sm) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 5)
    # Carol holds the fund and Alice is a side of nothing of the child: custody gives no answer.
    assert await _state(world, sm, "carol", "bob") is None
    assert await _state(world, sm, "bob", "alice") is None
    assert await _state(world, sm, "bob", "unknown") is None
    assert await _state(world, sm, "alice", "child") is None
    assert (await _state(world, sm, "alice", "bob"), await _state(world, sm, "dan", "dan")) == (
        True,
        False,
    )


async def test_a_dependent_leaves_while_the_group_has_open_items(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 5)
    assert await _leave(world, app_sessionmaker, "bob", "child") is None


@pytest.mark.parametrize("who", ["carol", "dan"])
async def test_the_custodian_with_cash_stays(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, who: str
) -> None:
    """The application leaves the role in place: the new guard alone refuses."""
    sm = app_sessionmaker
    await deposit(world, sm, "bob", 5)
    assert await _state(world, sm, "carol", "carol") is True
    assert await _leave(world, sm, who, "carol") == HAS_CASH
    assert not await _left(db_env, world, "carol")


async def test_the_custodian_without_cash_leaves(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    assert await _leave(world, app_sessionmaker, "carol", "carol") is None


async def test_the_guard_judges_at_commit(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """What is closed after the update but before the commit does not count."""
    sm = app_sessionmaker
    pending = await debt(world, sm, "dan", "bob", "dan", 5)
    async with tenant(world, sm, "dan") as s:
        await s.execute(text(LEAVE), {"p": world.pid["bob"]})
        await s.execute(text(CANCEL_DEBT), {"id": pending})
    assert await _left(db_env, world, "bob")


@pytest.mark.parametrize("mode", ["deferred", "immediate", "deferred then immediate"])
async def test_set_constraints_does_not_pass_the_guard(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, mode: str
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 5)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, sm, "dan") as s:
            if mode == "immediate":
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await s.execute(text(LEAVE), {"p": world.pid["bob"]})
            if mode == "deferred then immediate":
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            if mode == "deferred":
                await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    assert constraint(excinfo) == OPEN
    assert not await _left(db_env, world, "bob")


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_the_guard_needs_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, isolation: str
) -> None:
    """Also with nothing open: an old snapshot could miss what was just committed."""
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await s.execute(
                text(
                    "SELECT set_config('app.user_id', :u, true), "
                    "set_config('app.group_id', :g, true)"
                ),
                {"u": world.bob.id, "g": world.group["id"]},
            )
            await s.execute(text(LEAVE), {"p": world.pid["bob"]})
    assert "needs the read committed isolation level" in str(excinfo.value.orig)
    assert not await _left(db_env, world, "bob")


async def test_an_account_deletion_passes_the_guard(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 5)
    await create(world, sm, "bob", "deposit", "bob", 5)
    async with tenant(world, sm, "bob") as s:
        await s.execute(text(RELEASE))
        await s.execute(text(LEAVE), {"p": world.pid["bob"]})
        await s.execute(text(DELETE_ACCOUNT))
    assert await _left(db_env, world, "bob")
    assert await _inputs(world, sm, "alice") == [(0, {"alice": 5, "bob": -5})]


async def test_a_deletion_judged_before_the_account_is_deleted_is_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """SET CONSTRAINTS IMMEDIATE only makes it stricter."""
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 5)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, sm, "bob") as s:
            await s.execute(text("SET CONSTRAINTS group_people_open_state_guard IMMEDIATE"))
            await s.execute(text(LEAVE), {"p": world.pid["bob"]})
            await s.execute(text(DELETE_ACCOUNT))
    assert constraint(excinfo) == OPEN


async def test_another_persons_deletion_does_not_pass_the_guard(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """An admin deletes their own account in the transaction that removes a debtor."""
    sm = app_sessionmaker
    await debt(world, sm, "bob", "bob", "alice", 5)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, sm, "dan") as s:
            await s.execute(text(LEAVE), {"p": world.pid["bob"]})
            await s.execute(text(DELETE_ACCOUNT))
    assert constraint(excinfo) == OPEN


async def test_a_removal_racing_a_pending_payment_waits_and_is_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The write holds the group lock. The removal takes none itself: the guard does."""
    request = payment_request(world, "carol", "bob", 5)
    async with two_sessions(world, app_sessionmaker, "carol", "dan") as (writer, remover):
        await writer.execute(text(CREATE), request)
        await remover.execute(text(LEAVE), {"p": world.pid["bob"]})
        commit = asyncio.create_task(outcome(remover.commit()))
        await until_blocked(db_env, commit)
        await writer.commit()
        assert await commit == OPEN
    assert not await _left(db_env, world, "bob")


async def test_a_write_racing_a_judged_removal_finds_the_member_gone(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    request = debt_request(world, "carol", "bob", 5)
    async with two_sessions(world, app_sessionmaker, "carol", "dan") as (writer, remover):
        await remover.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        await remover.execute(text(LEAVE), {"p": world.pid["bob"]})
        waiting = asyncio.create_task(outcome(writer.execute(text(CREATE_DEBT), request)))
        await until_blocked(db_env, waiting)
        await remover.commit()
        assert await waiting == "opendong_debt_party"
    assert await _left(db_env, world, "bob")


async def test_a_removal_racing_an_accepted_debt_is_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    waiting_debt = await debt(world, app_sessionmaker, "alice", "bob", "alice", 5)
    async with two_sessions(world, app_sessionmaker, "bob", "dan") as (writer, remover):
        await writer.execute(text(ACCEPT_DEBT), {"id": waiting_debt})
        await remover.execute(text(LEAVE), {"p": world.pid["alice"]})
        commit = asyncio.create_task(outcome(remover.commit()))
        await until_blocked(db_env, commit)
        await writer.commit()
        assert await commit == OPEN
