"""Fund first and the fund in a reopen (ADR-0007), as the application role: when a deposit
pays event debt, what payouts may take and when a reopen is refused."""

import hashlib
import random

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.ledger import cover
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, add, constraint, lump, tenant
from tests.fund_helpers import (
    CANCEL,
    CONFIRM,
    CREATE,
    REJECT,
    cash,
    create,
    decide,
    deposit,
    fund_state,
    refused,
    request,
    run,
    set_custodian,
    statuses,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import (
    BALANCES,
    REOPEN,
    Standard,
    balances,
    broken,
    charges,
    dues,
    entries,
    finalize_in,
    finalize_standard,
    new_id,
    owner_session,
    standard,
    state,
)

SHORT = "opendong_fund_insufficient"


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


@pytest.fixture
async def std(world: World) -> Standard:
    """Alice is owed 2500; Bob owes 1500 and Carol 1000 once it is finalized."""
    return await standard(world)


async def _finalize(world: World, sm: Sm, std: Standard) -> None:
    async with tenant(world, sm, "alice") as s:
        await finalize_standard(s, world, std)


async def _reopen(world: World, sm: Sm, event_id: str) -> None:
    await run(world, sm, "alice", REOPEN, {"e": event_id})


async def _covers(db_env: DbEnv, world: World) -> list[tuple[str, int, str | None]]:
    """(person, amount, event) of every cover entry, as written."""
    rows = await admin_query(
        db_env.admin_url,
        "SELECT l.person_id, l.amount, t.event_id FROM ledger_entries t "
        "JOIN ledger_lines l ON l.entry_id = t.id "
        "WHERE t.kind = 'cover' AND l.account = 'deposit'",
    )
    names = {pid: name for name, pid in world.pid.items()}
    return sorted(
        ((names[str(p)], int(n), None if e is None else str(e)) for p, n, e in rows),
        key=repr,
    )


async def _check_fund(db_env: DbEnv, world: World) -> None:
    """The invariants of the fund, which hold after every operation."""
    group = world.group["id"]
    held = await balances(db_env, world)
    deposits = await balances(db_env, world, "deposit")
    in_cash = await cash(db_env, group)
    assert in_cash == sum(deposits.values()) + sum(held.values())
    assert in_cash >= 0
    assert all(amount > 0 for amount in deposits.values()), deposits
    free = sum(held.values())
    ((payouts,),) = await admin_query(
        db_env.admin_url,
        "SELECT COALESCE(sum(amount), 0) FROM ledger_transfers "
        "WHERE group_id = :g AND kind = 'payout' AND status = 'pending'",
        g=group,
    )
    assert free - payouts >= 0
    refunds = await admin_query(
        db_env.admin_url,
        "SELECT to_person_id, sum(amount) FROM ledger_transfers "
        "WHERE kind = 'refund' AND status = 'pending' GROUP BY 1",
    )
    names = {pid: name for name, pid in world.pid.items()}
    for person, amount in refunds:
        assert amount <= deposits.get(names[str(person)], 0)
    assert await admin_query(db_env.admin_url, "SELECT sum(amount) FROM ledger_lines") in (
        [(0,)],
        [(None,)],
    )
    assert await broken(db_env) == []


# ---------------------------------------------------------------- the formula
async def _owner_move(s, world: World, kind: str, lines: list[tuple], **columns) -> None:
    """A journal entry the owner writes; ``lines`` are (account, person or None, amount)."""
    entry = new_id()
    await s.execute(
        text("INSERT INTO ledger_entries (id, group_id, kind) VALUES (:i, :g, :k)"),
        {"i": entry, "g": world.group["id"], "k": kind},
    )
    for account, who, amount in lines:
        await s.execute(
            text(
                "INSERT INTO ledger_lines (entry_id, group_id, account, person_id, amount) "
                "VALUES (:i, :g, :a, :p, :n)"
            ),
            {
                "i": entry,
                "g": world.group["id"],
                "a": account,
                "p": None if who is None else world.pid[who],
                "n": amount,
            },
        )


# Bob owes 50 from an event. (Bob's personal debt to Alice, negative = Alice owes Bob; what
# Bob paid her, negative = she paid him; deposit; pending refund; the cover expected)
_FORMULA = {
    "the example of the ADR": (100, 100, 1000, 0, 50),
    "an unpaid personal debt is never covered": (100, 0, 1000, 0, 50),
    "a payment counts against the personal debt first": (100, 40, 1000, 0, 50),
    "what is paid beyond it counts against the event": (100, 130, 1000, 0, 20),
    "a personal credit lowers what is due": (-30, 0, 1000, 0, 20),
    "a received payment raises what is due": (0, -25, 1000, 0, 75),
    "a received payment and a personal debt": (100, -25, 1000, 0, 75),
    "the deposit is the limit": (0, 0, 30, 0, 30),
    "a pending refund reserves": (0, 0, 100, 80, 20),
    "a refund reserves all of it": (0, 0, 100, 100, 0),
    "a payment cleared the debt": (0, 80, 1000, 0, 0),
    "a personal credit cleared the debt": (-60, 0, 1000, 0, 0),
    "no deposit": (0, 0, 0, 0, 0),
}


@pytest.mark.parametrize("case", _FORMULA)
async def test_the_cover_step_matches_the_pure_rule(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, case: str
) -> None:
    personal_debt, paid, held, refund, expected = _FORMULA[case]
    event = await world.event(world.alice, ("alice", "bob"))
    await add(world.alice, world, event, lump(world, {"alice": 100}))
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, event["id"], charges(world, {"alice": 50, "bob": 50}), [])
    bob, alice = world.pid["bob"], world.pid["alice"]
    async with owner_session(db_env) as s:
        # An accepted debt: member debtor / member creditor.
        if personal_debt:
            await _owner_move(
                s, world, "debt",
                [("member", "bob", personal_debt), ("member", "alice", -personal_debt)],
            )  # fmt: skip
        # A payment: member receiver / member sender.
        if paid:
            await _owner_move(
                s, world, "payment", [("member", "alice", paid), ("member", "bob", -paid)]
            )
        if held:
            await _owner_move(
                s, world, "deposit", [("fund", None, held), ("deposit", "bob", -held)]
            )
        if refund:
            await s.execute(
                text(
                    "INSERT INTO ledger_transfers (id, group_id, kind, to_person_id, "
                    "custodian_person_id, amount, status, created_by_person_id, create_hash) "
                    "VALUES (gen_random_uuid(), :g, 'refund', :b, :a, :n, 'pending', :a, "
                    "sha256('r'))"
                ),
                {"g": world.group["id"], "a": alice, "b": bob, "n": refund},
            )
    # What the rule says, from the same facts: balance(u) = -sum(member lines).
    balance = -50 - personal_debt + paid
    pure = cover.cover(held, refund, cover.due(balance, -personal_debt, paid))
    assert pure == expected
    async with owner_session(db_env) as s:
        await s.execute(
            text("SELECT ledger_cover(:g, ARRAY[CAST(:b AS uuid)], NULL, NULL)"),
            {"g": world.group["id"], "b": bob},
        )
    assert await _covers(db_env, world) == ([("bob", expected, None)] if expected else [])
    assert (await balances(db_env, world)).get("bob", 0) == balance + expected


# ---------------------------------------------------------------- when it runs
async def test_a_finalize_covers_from_the_deposits_and_records_the_event(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await deposit(world, app_sessionmaker, "bob", 2000)
    await deposit(world, app_sessionmaker, "carol", 400)
    await deposit(world, app_sessionmaker, "alice", 300)  # a creditor is not covered
    await _finalize(world, app_sessionmaker, std)
    event_id = std.event["id"]
    assert await _covers(db_env, world) == [("bob", 1500, event_id), ("carol", 400, event_id)]
    assert await balances(db_env, world) == {"alice": 2500, "carol": -600}
    assert await balances(db_env, world, "deposit") == {"alice": 300, "bob": 500}
    assert await entries(db_env, event_id) == ["cover", "cover", "event"]
    await _check_fund(db_env, world)


@pytest.mark.parametrize("recorded_by", ["the custodian", "the member"])
async def test_a_confirmed_deposit_covers_and_records_no_event(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, recorded_by: str
) -> None:
    await _finalize(world, app_sessionmaker, std)
    for amount in (1000, 1000):
        if recorded_by == "the member":
            transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", amount,
                                    note=new_id())  # fmt: skip
            before = await _covers(db_env, world)
            await _check_fund(db_env, world)  # pending: nothing is covered
            assert await _covers(db_env, world) == before
            await decide(world, app_sessionmaker, "carol", CONFIRM, transfer)
            await decide(world, app_sessionmaker, "carol", CONFIRM, transfer)  # once only
        else:
            await create(world, app_sessionmaker, "carol", "deposit", "bob", amount,
                         note=new_id())  # fmt: skip
    assert await _covers(db_env, world) == [("bob", 1000, None), ("bob", 500, None)]
    assert await balances(db_env, world, "deposit") == {"bob": 500}
    assert await balances(db_env, world) == {"alice": 2500, "carol": -1000}
    await _check_fund(db_env, world)


@pytest.mark.parametrize(
    ("who", "statement", "covered"),
    [("bob", REJECT, 300), ("carol", CANCEL, 300), ("bob", CONFIRM, 0)],
)
async def test_what_a_pending_refund_reserved_is_covered_when_it_is_dropped(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    who: str,
    statement: str,
    covered: int,
) -> None:
    await deposit(world, app_sessionmaker, "bob", 2000)
    refund = await create(world, app_sessionmaker, "carol", "refund", "bob", 800)
    await _finalize(world, app_sessionmaker, std)
    assert await _covers(db_env, world) == [("bob", 1200, std.event["id"])]
    await decide(world, app_sessionmaker, who, statement, refund)
    await decide(world, app_sessionmaker, who, statement, refund)
    later = [("bob", covered, None)] if covered else []
    assert await _covers(db_env, world) == sorted(
        [("bob", 1200, std.event["id"]), *later], key=repr
    )
    assert (await balances(db_env, world)).get("bob", 0) == -300 + covered
    assert (await balances(db_env, world, "deposit")).get("bob", 0) == (500 if covered else 0)
    await _check_fund(db_env, world)


# ---------------------------------------------------------------- payouts
async def test_a_payout_is_limited_by_the_free_cash_and_what_waits(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await _finalize(world, app_sessionmaker, std)

    async def too_much(member: str, amount: int) -> None:
        params = request(world, "payout", member, amount, note=new_id())
        await refused(world, app_sessionmaker, "carol", CREATE, params, SHORT)

    await too_much("alice", 1)  # nothing in the fund
    await deposit(world, app_sessionmaker, "bob", 1500)  # free cash 1500
    await too_much("alice", 1501)
    first = await create(world, app_sessionmaker, "carol", "payout", "alice", 1000)
    await too_much("alice", 501)  # 500 of the free cash is left
    await create(world, app_sessionmaker, "carol", "payout", "alice", 500)
    await too_much("alice", 1)
    await deposit(world, app_sessionmaker, "carol", 1000)  # free cash 2500
    await too_much("alice", 1001)  # her credit less what waits for her
    await too_much("bob", 1)  # no credit
    await decide(world, app_sessionmaker, "alice", CONFIRM, first)
    assert await balances(db_env, world) == {"alice": 1500}
    assert await cash(db_env, world.group["id"]) == 1500
    await too_much("alice", 1001)
    await create(world, app_sessionmaker, "carol", "payout", "alice", 1000)
    await _check_fund(db_env, world)


async def test_refunds_reserve_the_deposit(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 500)
    await deposit(world, app_sessionmaker, "alice", 500)
    first = await create(world, app_sessionmaker, "carol", "refund", "bob", 400)
    over = request(world, "refund", "bob", 101)
    await refused(world, app_sessionmaker, "carol", CREATE, over, SHORT)
    await create(world, app_sessionmaker, "carol", "refund", "bob", 100)
    await decide(world, app_sessionmaker, "bob", CONFIRM, first)
    await refused(world, app_sessionmaker, "carol", CREATE, over, SHORT)
    await _check_fund(db_env, world)


async def test_a_gone_creditor_is_paid_at_once_and_within_the_limits(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await _finalize(world, app_sessionmaker, std)
    await deposit(world, app_sessionmaker, "bob", 1500)
    await admin_query(
        db_env.admin_url, "UPDATE users SET deleted_at = now() WHERE id = :u", u=world.alice.id
    )
    over = request(world, "payout", "alice", 1501)
    await refused(world, app_sessionmaker, "carol", CREATE, over, SHORT)
    paid = await create(world, app_sessionmaker, "carol", "payout", "alice", 1500)
    assert (await statuses(db_env))[paid] == "confirmed"
    assert await balances(db_env, world) == {"alice": 1000, "carol": -1000}
    await _check_fund(db_env, world)


@pytest.mark.parametrize("kind", ["payout", "refund"])
async def test_a_confirmation_checks_the_invariants_again(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, kind: str
) -> None:
    """No path of the application can take reserved money; the owner stands for a defect."""
    await deposit(world, app_sessionmaker, "bob", 2000)
    await _finalize(world, app_sessionmaker, std)  # 1500 covered, 500 left
    member = "alice" if kind == "payout" else "bob"
    transfer = await create(world, app_sessionmaker, "carol", kind, member, 500)
    async with owner_session(db_env) as s:
        if kind == "payout":
            lines = [("member", "alice", 1100), ("fund", None, -1100)]
        else:
            lines = [("deposit", "bob", 100), ("fund", None, -100)]
        await _owner_move(s, world, "payment", lines)
    before = await fund_state(db_env)
    await refused(world, app_sessionmaker, member, CONFIRM, {"id": transfer}, SHORT)
    assert await fund_state(db_env) == before


# ---------------------------------------------------------------- reopen
async def test_a_reopen_takes_back_the_cover_of_its_finalize_again_and_again(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await deposit(world, app_sessionmaker, "bob", 2000)
    event_id = std.event["id"]
    for rounds in (1, 2, 3):
        await _finalize(world, app_sessionmaker, std)
        assert await balances(db_env, world) == {"alice": 2500, "carol": -1000}
        await _check_fund(db_env, world)
        await _reopen(world, app_sessionmaker, event_id)
        assert await state(db_env, event_id) == ("scheduled", False, 0)
        assert await balances(db_env, world) == {}
        assert await balances(db_env, world, "deposit") == {"bob": 2000}
        assert await entries(db_env, event_id) == sorted(
            ["cover", "cover_reversal", "event", "event_reversal"] * rounds
        )
        await _check_fund(db_env, world)
    # Each reversal names a different entry and its lines cancel it.
    assert await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM ledger_entries r JOIN ledger_entries t "
        "ON t.id = r.reverses_entry_id WHERE r.kind <> t.kind || '_reversal' "
        "OR r.event_id <> t.event_id",
    ) == [(0,)]


async def test_cover_of_a_later_deposit_stays_and_the_member_becomes_a_creditor(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await _finalize(world, app_sessionmaker, std)
    await deposit(world, app_sessionmaker, "bob", 1500)
    await _reopen(world, app_sessionmaker, std.event["id"])
    assert await balances(db_env, world) == {"bob": 1500}
    assert await balances(db_env, world, "deposit") == {}
    assert await _covers(db_env, world) == [("bob", 1500, None)]
    await _check_fund(db_env, world)
    # The fund pays them back.
    await create(world, app_sessionmaker, "carol", "payout", "bob", 1500)


async def test_a_payout_used_the_money_until_it_is_deposited_back(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await deposit(world, app_sessionmaker, "bob", 1500)
    await _finalize(world, app_sessionmaker, std)
    payout = await create(world, app_sessionmaker, "carol", "payout", "alice", 1500)
    await decide(world, app_sessionmaker, "alice", CONFIRM, payout)
    event_id = std.event["id"]

    async def still_refused() -> None:
        before = await fund_state(db_env)
        await refused(world, app_sessionmaker, "alice", REOPEN, {"e": event_id}, SHORT)
        assert await fund_state(db_env) == before
        assert await state(db_env, event_id) == ("finalized", True, 4)
        assert len(await admin_query(db_env.admin_url, "SELECT 1 FROM event_guest_dues")) == 1

    await still_refused()
    await deposit(world, app_sessionmaker, "alice", 1499)  # she is a creditor: no cover
    await still_refused()
    await create(world, app_sessionmaker, "carol", "deposit", "alice", 1, note="rest")
    await _reopen(world, app_sessionmaker, event_id)
    # The reopen's own cover took Alice's deposit, and records no event.
    assert ("alice", 1500, None) in await _covers(db_env, world)
    assert await balances(db_env, world) == {}
    assert await balances(db_env, world, "deposit") == {"bob": 1500}
    assert await cash(db_env, world.group["id"]) == 1500
    await _check_fund(db_env, world)
    # And the cover of that reopen stays through another round.
    await _finalize(world, app_sessionmaker, std)
    await _reopen(world, app_sessionmaker, event_id)
    assert await balances(db_env, world) == {}
    await _check_fund(db_env, world)


async def test_a_pending_payout_holds_the_cover_of_the_finalize(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await deposit(world, app_sessionmaker, "bob", 1500)
    await _finalize(world, app_sessionmaker, std)
    payout = await create(world, app_sessionmaker, "carol", "payout", "alice", 1)
    await refused(
        world, app_sessionmaker, "alice", REOPEN, {"e": std.event["id"]}, SHORT
    )  # one toman short
    await decide(world, app_sessionmaker, "carol", CANCEL, payout)
    await _reopen(world, app_sessionmaker, std.event["id"])
    await _check_fund(db_env, world)


async def test_free_cash_that_equals_the_pending_payouts_is_enough(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await _finalize(world, app_sessionmaker, std)
    await deposit(world, app_sessionmaker, "bob", 1500)  # not the cover of the finalize
    payout = await create(world, app_sessionmaker, "carol", "payout", "alice", 1500)
    await _reopen(world, app_sessionmaker, std.event["id"])
    await _check_fund(db_env, world)
    # The money changes hands although the reopen removed Alice's credit.
    await decide(world, app_sessionmaker, "alice", REJECT, payout)
    assert await balances(db_env, world) == {"bob": 1500}


async def test_the_cover_step_of_a_reopen_pays_other_debts(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    other = await world.event(world.alice, ("alice", "bob"))
    await add(world.alice, world, other, lump(world, {"alice": 600}))
    await deposit(world, app_sessionmaker, "bob", 1500)
    await _finalize(world, app_sessionmaker, std)  # takes all of it
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, other["id"], charges(world, {"alice": 300, "bob": 300}), [])
    await _reopen(world, app_sessionmaker, std.event["id"])
    assert await _covers(db_env, world) == sorted(
        [("bob", 1500, std.event["id"]), ("bob", 300, None)], key=repr
    )
    assert await balances(db_env, world) == {"alice": 300}
    assert await balances(db_env, world, "deposit") == {"bob": 1200}
    await _check_fund(db_env, world)


async def test_a_reopen_without_a_fund_is_never_short(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    await _finalize(world, app_sessionmaker, std)
    await _reopen(world, app_sessionmaker, std.event["id"])
    assert await balances(db_env, world) == {}
    await _finalize(world, app_sessionmaker, std)
    assert await balances(db_env, world) == BALANCES
    assert await _covers(db_env, world) == []


# ---------------------------------------------------------------- any sequence
# What a random operation may be refused for; anything else is a defect.
_EXPECTED = {
    SHORT,
    "opendong_reopen_not_finalized",
    "opendong_transfer_not_pending",
}


@pytest.mark.parametrize("seed", range(4))
async def test_any_sequence_keeps_the_invariants(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, seed: int
) -> None:
    rng = random.Random(seed)  # noqa: S311 - a repeatable test, nothing secret
    people = ("alice", "bob", "carol")
    events = []
    for n in range(2):
        event = await world.event(world.alice, people)
        payer = people[(seed + n) % 3]
        await add(world.alice, world, event, lump(world, {payer: 900 * (n + 1)}))
        events.append((event["id"], 300 * (n + 1)))
    finalized: set[str] = set()
    transfers: list[tuple[str, str, str]] = []  # (id, kind, member)
    done = {"finalize": 0, "reopen": 0, "create": 0, "decide": 0}
    refusals = 0
    for step in range(90):
        op = rng.choices(("finalize", "reopen", "create", "decide"), (1, 2, 5, 4))[0]
        try:
            if op == "finalize":
                left = [e for e in events if e[0] not in finalized]
                if not left:
                    continue
                event_id, share = rng.choice(left)
                async with tenant(world, app_sessionmaker, "alice") as s:
                    await finalize_in(s, event_id, charges(world, dict.fromkeys(people, share)), [])
                finalized.add(event_id)
            elif op == "reopen":
                if not finalized:
                    continue
                event_id = rng.choice(sorted(finalized))
                await _reopen(world, app_sessionmaker, event_id)
                finalized.remove(event_id)
            elif op == "create":
                kind = rng.choice(("deposit", "deposit", "refund", "payout"))
                member = rng.choice(people)
                who = rng.choice((member, "carol")) if kind == "deposit" else "carol"
                amount = rng.choice((1, 100, 300, 450, 900))
                params = request(world, kind, member, amount, note=str(step))
                params["hash"] = hashlib.sha256(f"{seed}/{step}".encode()).digest()
                await run(world, app_sessionmaker, who, CREATE, params)
                transfers.append((params["id"], kind, member))
            else:
                if not transfers:
                    continue
                transfer_id, kind, member = rng.choice(transfers)
                statement = rng.choice((CONFIRM, CONFIRM, REJECT, CANCEL))
                confirmer = "carol" if kind == "deposit" else member
                if statement == CANCEL:
                    ((creator,),) = await admin_query(
                        db_env.admin_url,
                        "SELECT created_by_person_id FROM ledger_transfers WHERE id = :i",
                        i=transfer_id,
                    )
                    confirmer = next(n for n in people if world.pid[n] == str(creator))
                await decide(world, app_sessionmaker, confirmer, statement, transfer_id)
            done[op] += 1
        except DBAPIError as exc:
            name = exc.orig.__cause__.constraint_name
            assert name in _EXPECTED, f"seed {seed} step {step}: {exc.orig}"
            refusals += 1
        await _check_fund(db_env, world)
    assert all(done.values()), (done, refusals)


async def test_constraint_of_a_short_reopen_names_the_fund(
    world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    """The reopen and a payout answer the same code."""
    await deposit(world, app_sessionmaker, "bob", 1500)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, std.event["id"], charges(world), dues(world, std))
    await create(world, app_sessionmaker, "carol", "payout", "alice", 1500)
    with pytest.raises(DBAPIError) as excinfo:
        await _reopen(world, app_sessionmaker, std.event["id"])
    assert constraint(excinfo) == SHORT
