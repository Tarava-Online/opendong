"""0010_ledger below the service (ADR-0007): the journal, the write door, who reads what and
the guards. Wherever the point is the database, the writer is the application role; the owner
and the superuser only show what even they cannot do."""

from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import user_session
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, add, changed, constraint, lump, paid, put, tenant
from tests.expenses_helpers import remove as remove_expense
from tests.groups_helpers import Users, error
from tests.ledger_helpers import (
    BALANCES,
    FINALIZE,
    MARK,
    POST,
    REOPEN,
    SNAPSHOT,
    TABLES,
    Standard,
    balances,
    bind,
    broken,
    charges,
    due_ids,
    dues,
    entries,
    finalize_in,
    finalize_standard,
    journal,
    new_id,
    owner_session,
    posting,
    standard,
    state,
)
from tests.test_fund_db import _leave

READ_ONLY = "event is read-only"


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def std(world: World) -> Standard:
    return await standard(world)


async def _finalized(world: World, sm: Sm, std: Standard) -> str:
    async with tenant(world, sm, "alice") as s:
        await finalize_standard(s, world, std)
    return std.event["id"]


async def _reopen(world: World, sm: Sm, event_id: str, who: str = "alice") -> None:
    async with tenant(world, sm, who) as s:
        await s.execute(text(REOPEN), {"e": event_id})


async def _refused(world: World, sm: Sm, who: str, statement: str, params: dict, name: str) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, sm, who) as s:
            await s.execute(text(statement), params)
    assert constraint(excinfo) == name, str(excinfo.value.orig)


# ---------------------------------------------------------------- posting
async def test_a_posting_writes_the_journal_and_the_dues(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    assert await state(db_env, event_id) == ("finalized", True, 4)
    assert await balances(db_env, world) == BALANCES
    names = {pid: name for name, pid in world.pid.items()}
    lines = await admin_query(
        db_env.admin_url,
        "SELECT l.account, l.person_id, l.component, l.amount FROM ledger_lines l ORDER BY 1, 3, 4",
    )
    assert sorted((a, names.get(str(p), ""), c, n) for a, p, c, n in lines) == sorted(
        [
            ("member", "alice", "paid", -4000),
            ("member", "alice", "charged", 1000),
            ("member", "bob", "charged", 1500),
            ("member", "carol", "charged", 1000),
            ("member", "alice", "guest_held", 500),
            ("event", "", "paid", 4000),
            ("event", "", "charged", -1000),
            ("event", "", "charged", -1500),
            ("event", "", "charged", -1000),
            ("event", "", "guest_held", -500),
        ]
    )
    assert await admin_query(
        db_env.admin_url,
        "SELECT kind, event_id::text, actor_person_id::text, reverses_entry_id FROM ledger_entries",
    ) == [("event", event_id, world.pid["alice"], None)]
    assert await admin_query(
        db_env.admin_url,
        "SELECT guest_id::text, creditor_person_id::text, amount, received_at "
        "FROM event_guest_dues",
    ) == [(std.guest["id"], world.pid["alice"], 500, None)]
    assert await broken(db_env) == []


@pytest.mark.parametrize("immediate", [False, True])
async def test_a_finalize_without_a_posting_fails(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, immediate: bool
) -> None:
    reached_commit = False
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            if immediate:
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await s.execute(text(SNAPSHOT), {"e": std.event["id"]})
            await s.execute(text(FINALIZE), {"e": std.event["id"]})
            reached_commit = True
    assert constraint(excinfo) == "opendong_event_unposted"
    assert reached_commit is not immediate
    assert await state(db_env, std.event["id"]) == ("scheduled", False, 0)


async def test_the_check_runs_again_after_it_passed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    """Posted, checked at once, reopened and finalized again without a posting, all in one
    transaction: the run of the second finalize judges the rows as they are then."""
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await finalize_standard(s, world, std)
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            await s.execute(text(REOPEN), {"e": std.event["id"]})
            await s.execute(text(SNAPSHOT), {"e": std.event["id"]})
            await s.execute(text(FINALIZE), {"e": std.event["id"]})
    assert constraint(excinfo) == "opendong_event_unposted"
    assert await journal(db_env) == [[], [], []]


@pytest.mark.parametrize("deleted", [False, True])
async def test_an_event_without_a_live_expense_posts_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, deleted: bool
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    if deleted:
        expense = await add(world.alice, world, event)
        assert (await remove_expense(world.alice, world, event, expense)).status_code == 204
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, event["id"], [], [])
    assert await state(db_env, event["id"]) == ("finalized", True, 2)
    assert await journal(db_env) == [[], [], []]


async def test_a_charge_of_zero_writes_no_line(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    charged = charges(world, {"alice": 2500, "bob": 1500, "carol": 0})
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, std.event["id"], charged, [])
    assert await balances(db_env, world) == {"alice": 1500, "bob": -1500}
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM ledger_lines") == [(6,)]


@pytest.fixture
async def rich(world: World) -> Standard:
    """The standard event with two payers (Alice 3000, Bob 1000), a sponsored guest (Carol)
    and a shared one."""
    std = await standard(world)
    await world.guest(world.alice, std.event, mode="sponsor", sponsor_person_id=world.pid["carol"])
    await world.guest(world.alice, std.event, mode="shared")
    r = await put(
        world.alice,
        world,
        std.event,
        std.expense,
        changed(std.expense, payers=paid(world, {"alice": 3000, "bob": 1000})),
    )
    assert r.status_code == 200, r.text
    return std


async def _guest_id(db_env: DbEnv, event_id: str, mode: str) -> str:
    ((guest,),) = await admin_query(
        db_env.admin_url,
        "SELECT id FROM event_guests WHERE event_id = :e AND mode = :m",
        e=event_id,
        m=mode,
    )
    return str(guest)


async def test_a_sponsor_and_an_override_bearer_are_charged(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, rich: Standard
) -> None:
    r = await world.alice.patch(
        world.url(rich.event, f"/attendees/{world.pid['bob']}"),
        {"bearer_person_id": world.pid["dan"]},
    )
    assert r.status_code == 200, r.text
    charged = charges(world, {"alice": 1000, "carol": 1500, "dan": 1000})
    async with tenant(world, app_sessionmaker, "alice") as s:
        # Bob bears the child, Dan bears Bob; Carol sponsors a guest.
        await finalize_in(
            s, rich.event["id"], [*charged, *charges(world, {"bob": 500})], dues(world, rich, {})
        )
    assert await balances(db_env, world) == {
        "alice": 2000,
        "bob": 500,
        "carol": -1500,
        "dan": -1000,
    }
    assert await broken(db_env) == []


def _good(world: World, std: Standard) -> tuple[list, list]:
    return (
        charges(world, {"alice": 2000, "bob": 800, "carol": 700}),
        dues(world, std, {"alice": 500}),
    )


# name: (charges(world), constraint). Dues stay those of _good.
_FORGED_CHARGES = {
    "an admin outside the event": (
        {"alice": 2000, "bob": 800, "carol": 600, "dan": 100},
        "opendong_post_charges",
    ),
    "an outsider with nothing": (
        {"alice": 2000, "bob": 800, "carol": 700, "dan": 0},
        "opendong_post_charges",
    ),
    "a dependent": (
        {"alice": 2000, "bob": 800, "carol": 600, "child": 100},
        "opendong_post_charges",
    ),
    "another group": (
        {"alice": 2000, "bob": 800, "carol": 600, "eve": 100},
        "opendong_post_charges",
    ),
    "nobody": (
        {"alice": 2000, "bob": 800, "carol": 600, "unknown": 100},
        "opendong_post_charges",
    ),
    "one too much": ({"alice": 2000, "bob": 800, "carol": 701}, "opendong_post_total"),
    "one too little": ({"alice": 2000, "bob": 800, "carol": 699}, "opendong_post_total"),
    "nothing at all": ({}, "opendong_post_total"),
    "negative": ({"alice": 2000, "bob": 2200, "carol": -700}, "opendong_post_input"),
}


@pytest.mark.parametrize("case", _FORGED_CHARGES)
async def test_forged_charges_are_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, rich: Standard, case: str
) -> None:
    amounts, name = _FORGED_CHARGES[case]
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await finalize_in(
                s, rich.event["id"], charges(world, amounts), dues(world, rich, {"alice": 500})
            )
    assert constraint(excinfo) == name
    assert await journal(db_env) == [[], [], []]
    assert await state(db_env, rich.event["id"]) == ("scheduled", False, 0)


async def test_the_unforged_posting_of_that_event_passes(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, rich: Standard
) -> None:
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, rich.event["id"], *_good(world, rich))
    assert await broken(db_env) == []


@pytest.mark.parametrize(
    "case",
    [
        "a due to a non-payer",
        "over the net of the creditor",
        "a sponsored guest",
        "a shared guest",
        "a guest of another event",
        "no guest",
        "zero",
        "negative",
        "the same pair twice",
    ],
)
async def test_forged_dues_are_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, rich: Standard, case: str
) -> None:
    charged, owed = _good(world, rich)
    event_id = rich.event["id"]
    name = "opendong_post_dues"
    if case == "a due to a non-payer":
        owed = dues(world, rich, {"carol": 500})
    elif case == "over the net of the creditor":
        # Alice paid 3000 and is charged 2800: the event owes her 200, not 500.
        charged = charges(world, {"alice": 2800, "bob": 0, "carol": 700})
    elif case in ("a sponsored guest", "a shared guest"):
        mode = "sponsor" if case == "a sponsored guest" else "shared"
        owed[0]["guest_id"] = await _guest_id(db_env, event_id, mode)
    elif case == "a guest of another event":
        other = await world.event(world.alice)
        owed[0]["guest_id"] = (await world.guest(world.alice, other))["id"]
    elif case == "no guest":
        owed[0]["guest_id"] = new_id()
    elif case == "zero":
        owed.append(dues(world, rich, {"bob": 0})[0])
        name = "opendong_post_input"
    elif case == "negative":
        owed = [*dues(world, rich, {"alice": 600}), *dues(world, rich, {"bob": -100})]
        name = "opendong_post_input"
    else:
        owed = [*dues(world, rich, {"alice": 250}), *dues(world, rich, {"alice": 250})]
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await finalize_in(s, event_id, charged, owed)
    assert constraint(excinfo) == name
    assert await journal(db_env) == [[], [], []]


@pytest.mark.parametrize(
    ("charged", "owed", "name"),
    [
        (None, [], "opendong_post_input"),
        ([], None, "opendong_post_input"),
        ({}, [], "opendong_post_input"),
        ([{"amount": 4000}], [], "opendong_post_input"),
        ([{"person_id": None, "amount": 4000}], [], "opendong_post_input"),
        ("duplicate", [], "opendong_post_charges"),
    ],
)
async def test_a_malformed_posting_is_refused(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    charged: object,
    owed: object,
    name: str,
) -> None:
    if charged == "duplicate":
        charged = [*charges(world, {"alice": 2000}), *charges(world, {"alice": 2000})]
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await finalize_in(s, std.event["id"], charged, owed)
    assert constraint(excinfo) == name
    assert await journal(db_env) == [[], [], []]


async def test_a_fraction_is_no_amount(world: World, app_sessionmaker: Sm, std: Standard) -> None:
    charged = [{"person_id": world.pid["alice"], "amount": 3999.5}]
    with pytest.raises(DBAPIError, match="invalid input syntax for type bigint"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await finalize_in(s, std.event["id"], charged, [])


@pytest.mark.parametrize("same_transaction", [True, False])
async def test_an_event_is_posted_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, same_transaction: bool
) -> None:
    again = posting(std.event["id"], charges(world), dues(world, std))
    if same_transaction:
        with pytest.raises(DBAPIError) as excinfo:
            async with tenant(world, app_sessionmaker, "alice") as s:
                await finalize_standard(s, world, std)
                await s.execute(text(POST), again)
        assert constraint(excinfo) == "opendong_post_twice"
        assert await journal(db_env) == [[], [], []]
        return
    await _finalized(world, app_sessionmaker, std)
    before = await journal(db_env)
    await _refused(world, app_sessionmaker, "alice", POST, again, "opendong_post_twice")
    assert await journal(db_env) == before


async def test_only_a_finalized_event_is_posted(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    params = posting(std.event["id"], charges(world), dues(world, std))
    await _refused(world, app_sessionmaker, "alice", POST, params, "opendong_post_not_finalized")
    assert await journal(db_env) == [[], [], []]


@pytest.mark.parametrize(
    ("caller", "group", "name"),
    [
        # Carol attends: she sees the event and may even update it, but posts nothing.
        ("carol", "group", "opendong_ledger_not_manager"),
        ("bob", "group", "opendong_ledger_not_manager"),
        # An admin who does not see the event, and people of another group.
        ("dan", "group", "opendong_ledger_not_found"),
        ("eve", "group", "opendong_ledger_not_found"),
        ("eve", "other", "opendong_ledger_not_found"),
        ("alice", "other", "opendong_ledger_not_found"),
    ],
)
async def test_only_a_manager_who_sees_the_event_posts_it(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    caller: str,
    group: str,
    name: str,
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(SNAPSHOT), {"e": std.event["id"]})
            await s.execute(text(FINALIZE), {"e": std.event["id"]})
            await bind(s, getattr(world, caller), getattr(world, group)["id"])
            await s.execute(text(POST), posting(std.event["id"], charges(world), dues(world, std)))
    assert constraint(excinfo) == name
    assert await journal(db_env) == [[], [], []]


async def test_an_admin_who_sees_the_event_posts_and_reopens_it(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("alice", "dan"))
    await add(world.alice, world, event, lump(world, {"alice": 100}))
    async with tenant(world, app_sessionmaker, "dan") as s:
        await finalize_in(s, event["id"], charges(world, {"alice": 50, "dan": 50}), [])
    await _reopen(world, app_sessionmaker, event["id"], "dan")
    assert await entries(db_env, event["id"]) == ["event", "event_reversal"]


@pytest.mark.parametrize(
    "settings",
    [
        (None, None),
        ("", ""),
        ("alice", None),
        ("alice", ""),
        (None, "group"),
        ("", "group"),
    ],
)
@pytest.mark.parametrize("function", ["post", "reopen", "mark"])
async def test_the_write_door_needs_a_caller(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    function: str,
    settings: tuple,
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    (due,) = await due_ids(db_env, event_id)
    before = await journal(db_env)
    statement, params = {
        "post": (POST, posting(event_id, charges(world), dues(world, std))),
        "reopen": (REOPEN, {"e": event_id}),
        "mark": (MARK, {"e": event_id, "due": due, "received": True}),
    }[function]
    user, group = settings
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await bind(
                s,
                world.alice if user == "alice" else user,
                world.group["id"] if group == "group" else group,
            )
            await s.execute(text(statement), params)
    assert constraint(excinfo) == "opendong_ledger_not_found"
    assert await journal(db_env) == before


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_the_write_door_needs_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, isolation: str
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    with pytest.raises(DBAPIError, match="read committed"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await bind(s, world.alice, world.group["id"])
            await s.execute(text(REOPEN), {"e": event_id})


@pytest.mark.parametrize("change", ["finalize", "cancel"])
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_a_status_change_by_hand_needs_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, isolation: str, change: str
) -> None:
    """With an older snapshot an expense added meanwhile would be missed: the event would be
    finalized without its entry, or cancelled with a live expense."""
    event_id = std.event["id"]
    before = await state(db_env, event_id)
    statements = {
        "finalize": (SNAPSHOT, FINALIZE),
        "cancel": ("UPDATE events SET status = 'cancelled', cancelled_at = now() WHERE id = :e",),
    }[change]
    with pytest.raises(DBAPIError, match="read committed"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await bind(s, world.alice, world.group["id"])
            for statement in statements:
                await s.execute(text(statement), {"e": event_id})
    assert await state(db_env, event_id) == before


# ---------------------------------------------------------------- grants
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO ledger_entries (group_id, kind, change_txid) "
        "VALUES (gen_random_uuid(), 'debt', pg_current_xact_id())",
        "INSERT INTO ledger_lines (entry_id, group_id, account, amount) "
        "SELECT id, group_id, 'fund', 1 FROM ledger_entries",
        "INSERT INTO event_guest_dues (group_id, event_id, guest_id, creditor_person_id, "
        "amount) SELECT group_id, event_id, guest_id, creditor_person_id, 1 "
        "FROM event_guest_dues",
        "UPDATE ledger_entries SET kind = 'debt'",
        "UPDATE ledger_lines SET amount = 1",
        "UPDATE event_guest_dues SET received_at = now()",
        "UPDATE event_guest_dues SET amount = 1",
        "DELETE FROM ledger_entries",
        "DELETE FROM ledger_lines",
        "DELETE FROM event_guest_dues",
        "TRUNCATE ledger_entries CASCADE",
        "TRUNCATE ledger_lines",
        "TRUNCATE event_guest_dues",
        "SELECT 1 FROM ledger_lines FOR UPDATE",
        "ALTER TABLE ledger_lines DISABLE TRIGGER ALL",
    ],
)
async def test_the_app_writes_no_ledger_table(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, statement: str
) -> None:
    await _finalized(world, app_sessionmaker, std)
    before = await journal(db_env)
    with pytest.raises(DBAPIError, match="permission denied|must be owner"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(statement))
    assert await journal(db_env) == before


@pytest.mark.parametrize("table", TABLES)
async def test_the_app_may_only_read(db_env: DbEnv, table: str) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT p, has_table_privilege('opendong_app', CAST(:t AS text), p), "
        "p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') "
        "AND has_any_column_privilege('opendong_app', CAST(:t AS text), p) FROM unnest("
        "ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) "
        "AS p",
        t=table,
    ) == [
        (p, p == "SELECT", p == "SELECT")
        for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
    ]
    assert await admin_query(
        db_env.admin_url,
        "SELECT c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner), "
        "(SELECT count(*) FROM pg_policies p WHERE p.tablename = c.relname) "
        "FROM pg_class c WHERE c.oid = to_regclass(:t)",
        t=table,
    ) == [(True, True, "opendong_owner", 2)]


async def test_the_app_cannot_become_the_owner(app_sessionmaker: Sm) -> None:
    with pytest.raises(DBAPIError, match="permission denied to set role"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text("SET ROLE opendong_owner"))


# name: (definer, executable by the app)
_FUNCTIONS = {
    "ledger_entries_stamp()": (False, False),
    "ledger_lines_guard()": (False, False),
    "ledger_append_only()": (False, False),
    "ledger_entry_balanced()": (True, False),
    "events_ledger_posted()": (True, False),
    "ledger_lock_event(uuid)": (False, False),
    "ledger_write_event(uuid,uuid,uuid,jsonb,jsonb)": (False, False),
    "ledger_reverse_entry(uuid,text,uuid)": (False, False),
    "ledger_post_event(uuid,jsonb,jsonb)": (True, True),
    "ledger_reopen_event(uuid)": (True, True),
    "ledger_mark_guest_due(uuid,uuid,boolean)": (True, True),
    "app_event_posted_lines(uuid)": (True, True),
    "events_guard()": (False, False),
}


@pytest.mark.parametrize("signature", _FUNCTIONS)
async def test_the_functions_of_0010(db_env: DbEnv, signature: str) -> None:
    definer, app = _FUNCTIONS[signature]
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.oid = to_regprocedure(:s)",
        s=signature,
    ) == [("opendong_owner", definer, ["search_path=pg_catalog, public, pg_temp"], app, False)]


@pytest.mark.parametrize(
    "call",
    [
        "SELECT ledger_write_event(:g, :e, :p, '[]'::jsonb, '[]'::jsonb)",
        "SELECT ledger_reverse_entry(:e, 'event_reversal', :p)",
        "SELECT ledger_lock_event(:e)",
    ],
)
async def test_the_app_cannot_call_an_internal_writer(
    world: World, app_sessionmaker: Sm, std: Standard, call: str
) -> None:
    params = {"g": world.group["id"], "e": std.event["id"], "p": world.pid["alice"]}
    with pytest.raises(DBAPIError, match="permission denied for function"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(call), {k: v for k, v in params.items() if f":{k}" in call})


@pytest.mark.parametrize(
    "function",
    [
        "ledger_entries_stamp",
        "ledger_lines_guard",
        "ledger_append_only",
        "ledger_entry_balanced",
        "events_ledger_posted",
    ],
)
async def test_the_app_cannot_attach_the_new_trigger_functions(
    app_sessionmaker: Sm, function: str
) -> None:
    with pytest.raises(DBAPIError, match=f"permission denied for function public.{function}"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text("CREATE TEMP TABLE bait (id uuid) ON COMMIT DROP"))
            await s.execute(
                text(
                    "CREATE TRIGGER bait AFTER INSERT ON bait "  # noqa: S608
                    f"FOR EACH ROW EXECUTE FUNCTION public.{function}()"
                )
            )


# ---------------------------------------------------------------- the journal itself
@pytest.mark.parametrize("who", ["owner", "superuser"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ledger_entries SET created_at = created_at",
        "UPDATE ledger_lines SET amount = amount",
        "DELETE FROM ledger_lines",
        "DELETE FROM ledger_entries",
        "TRUNCATE ledger_lines",
        "TRUNCATE ledger_entries, ledger_lines",
        "TRUNCATE ledger_entries CASCADE",
        # A cascade from a table far away reaches the journal.
        "TRUNCATE group_people CASCADE",
    ],
)
async def test_the_journal_is_append_only_for_every_role(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, statement: str, who: str
) -> None:
    await _finalized(world, app_sessionmaker, std)
    before = await journal(db_env)
    url = db_env.owner_url if who == "owner" else db_env.admin_url
    with pytest.raises(DBAPIError) as excinfo:
        await admin_query(url, statement)
    assert constraint(excinfo) == "opendong_ledger_append_only"
    assert await journal(db_env) == before


async def _owner_entry(s, world: World, kind: str = "debt", **columns: str) -> str:
    entry = new_id()
    names = "".join(f", {name}" for name in columns)
    values = "".join(f", {value}" for value in columns.values())
    await s.execute(
        text(
            f"INSERT INTO ledger_entries (id, group_id, kind{names}) "  # noqa: S608
            f"VALUES (:i, :g, :k{values})"
        ),
        {"i": entry, "g": world.group["id"], "k": kind},
    )
    return entry


async def _owner_line(
    s, world: World, entry: str, account: str, amount: int, who: str | None = None, component=None
) -> None:
    await s.execute(
        text(
            "INSERT INTO ledger_lines (entry_id, group_id, account, person_id, component, "
            "amount) VALUES (:i, :g, :a, :p, :c, :n)"
        ),
        {
            "i": entry,
            "g": world.group["id"],
            "a": account,
            "p": None if who is None else world.pid[who],
            "c": component,
            "n": amount,
        },
    )


@pytest.mark.parametrize("immediate", [False, True])
@pytest.mark.parametrize(
    "lines",
    [
        [],
        [("member", 5, "alice")],
        [("member", 5, "alice"), ("member", -4, "bob")],
        [("member", 5, "alice"), ("member", -5, "bob"), ("fund", 1, None)],
        # Sums to zero, but something stays on the event account.
        [("member", -5, "alice"), ("event", 5, None)],
    ],
)
async def test_an_unbalanced_entry_is_not_committed(
    db_env: DbEnv, world: World, lines: list, immediate: bool
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with owner_session(db_env) as s:
            if immediate:
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            entry = await _owner_entry(s, world)
            for account, amount, who in lines:
                await _owner_line(s, world, entry, account, amount, who)
    assert constraint(excinfo) == "opendong_ledger_unbalanced"
    assert await journal(db_env) == [[], [], []]


async def test_a_balanced_entry_is_committed_and_takes_no_later_line(
    db_env: DbEnv, world: World
) -> None:
    forged = {"change_txid": "'1'::xid8", "created_at": "TIMESTAMPTZ '2000-01-01Z'"}
    async with owner_session(db_env) as s:
        entry = await _owner_entry(s, world, **forged)
        await _owner_line(s, world, entry, "member", 5, "alice")
        await _owner_line(s, world, entry, "member", -5, "bob")
        now = (await s.execute(text("SELECT now()"))).scalar_one()
    # The caller's transaction id and time were ignored.
    assert await admin_query(
        db_env.admin_url, "SELECT created_at, change_txid::text <> '1' FROM ledger_entries"
    ) == [(now, True)]
    before = await journal(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with owner_session(db_env) as s:
            await _owner_line(s, world, entry, "member", 1, "alice")
            await _owner_line(s, world, entry, "member", -1, "bob")
    assert constraint(excinfo) == "opendong_ledger_closed_entry"
    assert await journal(db_env) == before


async def test_a_later_line_is_checked_after_an_early_check(db_env: DbEnv, world: World) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with owner_session(db_env) as s:
            entry = await _owner_entry(s, world)
            await _owner_line(s, world, entry, "member", 5, "alice")
            await _owner_line(s, world, entry, "member", -5, "bob")
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            await _owner_line(s, world, entry, "member", 1, "alice")
    assert constraint(excinfo) == "opendong_ledger_unbalanced"
    assert await journal(db_env) == [[], [], []]


@pytest.mark.parametrize(
    ("account", "amount", "who", "component", "refused"),
    [
        ("member", 0, "alice", None, "ledger_lines_amount_check"),
        ("member", 1, None, None, "ledger_lines_account_person"),
        ("deposit", 1, None, None, "ledger_lines_account_person"),
        ("fund", 1, "alice", None, "ledger_lines_account_person"),
        ("event", 1, "alice", None, "ledger_lines_account_person"),
        ("cash", 1, None, None, "ledger_lines_account_check"),
        ("member", 1, "alice", "paid", "opendong_ledger_component"),
        ("member", 1, "eve", None, "ledger_lines_person"),
    ],
)
async def test_the_shape_of_a_line(
    db_env: DbEnv, world: World, account: str, amount: int, who, component, refused: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with owner_session(db_env) as s:
            entry = await _owner_entry(s, world)
            await _owner_line(s, world, entry, account, amount, who, component)
    assert constraint(excinfo) == refused


async def test_an_entry_never_crosses_groups_and_is_reversed_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    with pytest.raises(DBAPIError) as excinfo:
        async with owner_session(db_env) as s:
            await s.execute(
                text(
                    "INSERT INTO ledger_entries (group_id, kind, event_id) VALUES (:g, 'event', :e)"
                ),
                {"g": world.other["id"], "e": event_id},
            )
    assert constraint(excinfo) == "ledger_entries_event"
    ((entry,),) = await admin_query(db_env.admin_url, "SELECT id FROM ledger_entries")
    with pytest.raises(DBAPIError) as excinfo:
        async with owner_session(db_env) as s:
            for _ in range(2):
                await s.execute(
                    text("SELECT ledger_reverse_entry(:i, 'event_reversal', :p)"),
                    {"i": entry, "p": world.pid["alice"]},
                )
    assert constraint(excinfo) == "ledger_entries_reversed_once"


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM event_guests WHERE event_id = :e",
        "DELETE FROM event_attendees WHERE event_id = :e",
        "DELETE FROM events WHERE id = :e",
    ],
)
async def test_a_finalized_event_and_its_guests_are_never_deleted(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, statement: str
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    for url in (db_env.owner_url, db_env.admin_url):
        with pytest.raises(DBAPIError, match="read-only|only a draft event is deleted"):
            await admin_query(url, statement, e=event_id)
    assert await state(db_env, event_id) == ("finalized", True, 4)


# ---------------------------------------------------------------- who reads what
async def _seen(s) -> tuple[list, list, list]:
    """(people of the lines, kinds of the entries, creditors of the dues) the caller reads."""
    people = await s.execute(text("SELECT DISTINCT person_id FROM ledger_lines"))
    kinds = await s.execute(text("SELECT kind FROM ledger_entries"))
    creditors = await s.execute(text("SELECT creditor_person_id FROM event_guest_dues"))
    return (
        sorted(str(p) for (p,) in people),
        sorted(k for (k,) in kinds),
        [str(c) for (c,) in creditors],
    )


async def _posted_lines(s, event_id: str) -> list[tuple]:
    rows = await s.execute(text("SELECT * FROM app_event_posted_lines(:e)"), {"e": event_id})
    return sorted((str(p), c, n) for p, c, n in rows)


@pytest.fixture
async def two_groups(world: World, app_sessionmaker: Sm, std: Standard) -> tuple[str, str]:
    """The standard event of group A and one of group B, both posted."""
    first = await _finalized(world, app_sessionmaker, std)
    eve = World(**(world.__dict__ | {"group": world.other}))
    other = await eve.event(world.eve, ("eve",))
    await eve.guest(world.eve, other)
    await add(world.eve, eve, other, lump(world, {"eve": 100}))
    guest = await _guest_id(world.eve.api.db_env, other["id"], "self")
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        await finalize_in(
            s,
            other["id"],
            charges(world, {"eve": 50}),
            [{"guest_id": guest, "creditor_person_id": world.pid["eve"], "amount": 50}],
        )
    return first, other["id"]


@pytest.mark.parametrize(
    ("who", "sees_event"),
    # Alice: organizer, creditor and admin. Bob and Carol attend. Dan is an admin who does
    # not see the event.
    [("alice", True), ("bob", True), ("carol", True), ("dan", False)],
)
async def test_the_matrix_of_who_reads_what(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    two_groups: tuple[str, str],
    who: str,
    sees_event: bool,
) -> None:
    first, second = two_groups
    own = [world.pid[who]] if sees_event else []
    async with tenant(world, app_sessionmaker, who) as s:
        assert await _seen(s) == (
            own,
            ["event"] if sees_event else [],
            [world.pid["alice"]] if sees_event else [],
        )
        lines = await _posted_lines(s, first)
        assert len(lines) == (5 if sees_event else 0)
        assert await _posted_lines(s, second) == []


async def test_the_second_group_reads_its_own_only(
    world: World, app_sessionmaker: Sm, two_groups: tuple[str, str]
) -> None:
    first, second = two_groups
    eve = world.pid["eve"]
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        assert await _seen(s) == ([eve], ["event"], [eve])
        assert await _posted_lines(s, first) == []
        assert await _posted_lines(s, second) == [
            (eve, "charged", 50),
            (eve, "guest_held", 50),
            (eve, "paid", 100),
        ]


@pytest.mark.parametrize(
    ("user", "group"),
    [
        (None, None),
        ("", ""),
        ("alice", None),
        ("alice", ""),
        (None, "group"),
        ("", "group"),
        ("eve", "group"),
        ("alice", "other"),
    ],
)
async def test_wrong_or_empty_settings_read_nothing(
    world: World, app_sessionmaker: Sm, two_groups: tuple[str, str], user, group
) -> None:
    async with app_sessionmaker() as s, s.begin():
        await bind(
            s,
            getattr(world, user) if user else user,
            getattr(world, group)["id"] if group else group,
        )
        assert await _seen(s) == ([], [], [])
        for event_id in two_groups:
            assert await _posted_lines(s, event_id) == []


async def test_a_user_session_without_a_group_reads_nothing(
    world: World, app_sessionmaker: Sm, two_groups: tuple[str, str]
) -> None:
    async with user_session(world.alice.id, sessionmaker=app_sessionmaker) as s:
        assert await _seen(s) == ([], [], [])


async def test_a_member_who_left_reads_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, two_groups: tuple[str, str]
) -> None:
    assert error(await world.carol.leave(world.group)) == (409, "open_balance")
    await _leave(db_env, world, "carol", "left")
    async with tenant(world, app_sessionmaker, "carol") as s:
        assert await _seen(s) == ([], [], [])
        assert await _posted_lines(s, two_groups[0]) == []


# ---------------------------------------------------------------- reopen
@pytest.mark.parametrize(
    "assignment",
    [
        "status = 'scheduled'",
        "status = 'scheduled', finalized_at = NULL",
        "status = 'scheduled', finalized_at = NULL, updated_at = now()",
        "status = 'draft'",
        "status = 'cancelled'",
        "status = 'settled', settled_at = now()",
        "finalized_at = NULL",
    ],
)
async def test_the_app_reopens_nothing_by_an_update(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, assignment: str
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    with pytest.raises(DBAPIError, match=READ_ONLY):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(f"UPDATE events SET {assignment}"))  # noqa: S608
    assert await state(db_env, event_id) == ("finalized", True, 4)


async def test_the_app_reopens_nothing_by_an_update_even_after_a_reopen_of_its_own(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    """A reversal of this transaction exists, and the event is finalized again."""
    event_id = await _finalized(world, app_sessionmaker, std)
    with pytest.raises(DBAPIError, match=READ_ONLY):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(REOPEN), {"e": event_id})
            await finalize_standard(s, world, std)
            await s.execute(text("UPDATE events SET status = 'scheduled', finalized_at = NULL"))
    assert await entries(db_env, event_id) == ["event"]


@pytest.mark.parametrize(
    ("reverse", "assignment"),
    [
        # No reversal at all.
        (False, "status = 'scheduled', finalized_at = NULL"),
        # Reversed, but the update does more or less than a reopen.
        (True, "status = 'scheduled', finalized_at = NULL, name = 'x'"),
        (True, "status = 'scheduled'"),
        (True, "status = 'scheduled', finalized_at = NULL, published_at = now()"),
        (True, "status = 'draft', finalized_at = NULL"),
        (True, "status = 'cancelled', finalized_at = NULL"),
    ],
)
async def test_even_the_owner_reopens_only_as_the_function_does(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    reverse: bool,
    assignment: str,
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    ((entry,),) = await admin_query(db_env.admin_url, "SELECT id FROM ledger_entries")
    with pytest.raises(DBAPIError, match=READ_ONLY):
        async with owner_session(db_env) as s:
            if reverse:
                await s.execute(
                    text("SELECT ledger_reverse_entry(:i, 'event_reversal', :p)"),
                    {"i": entry, "p": world.pid["alice"]},
                )
            await s.execute(
                text(f"UPDATE events SET {assignment} WHERE id = :e"),  # noqa: S608
                {"e": event_id},
            )
    assert await state(db_env, event_id) == ("finalized", True, 4)


async def test_a_reversal_of_an_earlier_transaction_does_not_reopen(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    ((entry,),) = await admin_query(db_env.admin_url, "SELECT id FROM ledger_entries")
    async with owner_session(db_env) as s:
        await s.execute(
            text("SELECT ledger_reverse_entry(:i, 'event_reversal', :p)"),
            {"i": entry, "p": world.pid["alice"]},
        )
    with pytest.raises(DBAPIError, match=READ_ONLY):
        async with owner_session(db_env) as s:
            await s.execute(
                text("UPDATE events SET status = 'scheduled', finalized_at = NULL WHERE id = :e"),
                {"e": event_id},
            )


async def _open_events(db_env: DbEnv, world: World) -> int:
    ((count,),) = await admin_query(
        db_env.admin_url, "SELECT open_events FROM groups WHERE id = :g", g=world.group["id"]
    )
    return count


async def test_a_reopen_reverses_everything_and_a_finalize_posts_anew(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    assert await _open_events(db_env, world) == 1
    event_id = await _finalized(world, app_sessionmaker, std)
    assert await _open_events(db_env, world) == 0
    await _reopen(world, app_sessionmaker, event_id)
    assert await state(db_env, event_id) == ("scheduled", False, 0)
    assert await _open_events(db_env, world) == 1
    assert await entries(db_env, event_id) == ["event", "event_reversal"]
    assert await balances(db_env, world) == {}
    assert await due_ids(db_env, event_id) == []
    # The reversal is the exact opposite, without components, and names what it reverses.
    assert await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM ledger_entries r JOIN ledger_entries t "
        "ON t.id = r.reverses_entry_id WHERE r.kind = 'event_reversal' AND t.kind = 'event' "
        "AND r.actor_person_id = :p AND NOT EXISTS ("
        "(SELECT account, person_id, -amount FROM ledger_lines WHERE entry_id = t.id "
        "EXCEPT ALL SELECT account, person_id, amount FROM ledger_lines WHERE entry_id = r.id)) "
        "AND NOT EXISTS (SELECT 1 FROM ledger_lines WHERE entry_id = r.id "
        "AND component IS NOT NULL)",
        p=world.pid["alice"],
    ) == [(1,)]
    assert await broken(db_env) == []
    # The expenses can change again.
    r = await put(
        world.alice,
        world,
        std.event,
        std.expense,
        changed(std.expense, amount=800, payers=paid(world, {"bob": 800})),
    )
    assert r.status_code == 200, r.text
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(
            s,
            event_id,
            charges(world, {"alice": 200, "bob": 300, "carol": 200}),
            dues(world, std, {"bob": 100}),
        )
    assert await balances(db_env, world) == {"alice": -200, "bob": 400, "carol": -200}
    assert await entries(db_env, event_id) == ["event", "event", "event_reversal"]
    assert await broken(db_env) == []
    # And once more, so that only the standing entry is reversed.
    await _reopen(world, app_sessionmaker, event_id)
    assert await balances(db_env, world) == {}
    assert await entries(db_env, event_id) == ["event"] * 2 + ["event_reversal"] * 2


async def test_an_event_that_posted_nothing_is_reopened(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("alice", "bob"), status="scheduled")
    async with tenant(world, app_sessionmaker, "alice") as s:
        await finalize_in(s, event["id"], [], [])
    await _reopen(world, app_sessionmaker, event["id"])
    assert await state(db_env, event["id"]) == ("scheduled", False, 0)
    assert await journal(db_env) == [[], [], []]


@pytest.mark.parametrize("status", ["draft", "scheduled", "cancelled"])
async def test_only_a_finalized_event_is_reopened(
    world: World, app_sessionmaker: Sm, status: str
) -> None:
    event = await world.event(world.alice, status=status)
    await _refused(
        world,
        app_sessionmaker,
        "alice",
        REOPEN,
        {"e": event["id"]},
        "opendong_reopen_not_finalized",
    )


async def test_an_event_is_reopened_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    await _reopen(world, app_sessionmaker, event_id)
    before = await journal(db_env)
    await _refused(
        world, app_sessionmaker, "alice", REOPEN, {"e": event_id}, "opendong_reopen_not_finalized"
    )
    assert await journal(db_env) == before


@pytest.mark.parametrize(
    ("who", "name"),
    [
        ("bob", "opendong_ledger_not_manager"),
        ("carol", "opendong_ledger_not_manager"),
        ("dan", "opendong_ledger_not_found"),
    ],
)
async def test_who_does_not_manage_the_event_does_not_reopen_it(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard, who: str, name: str
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    before = await journal(db_env)
    await _refused(world, app_sessionmaker, who, REOPEN, {"e": event_id}, name)
    assert await journal(db_env) == before
    assert await state(db_env, event_id) == ("finalized", True, 4)


async def test_a_second_group_reopens_nothing_here(
    world: World, app_sessionmaker: Sm, two_groups: tuple[str, str]
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "eve", world.other) as s:
            await s.execute(text(REOPEN), {"e": two_groups[0]})
    assert constraint(excinfo) == "opendong_ledger_not_found"


async def _refused_reopen(
    db_env: DbEnv, world: World, sm: Sm, event_id: str, name: str, who: str = "alice"
) -> None:
    before = await journal(db_env)
    was = await state(db_env, event_id)
    await _refused(world, sm, who, REOPEN, {"e": event_id}, name)
    assert await journal(db_env) == before
    assert await state(db_env, event_id) == was


@pytest.mark.parametrize(
    "gone",
    [
        "organizer",
        "attendee",
        "dependent",
        "override bearer",
        "sponsor",
        "line holder",
        "deleted account",
    ],
)
async def test_nobody_of_the_event_may_be_gone(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, gone: str
) -> None:
    """Dan reopens: an admin who sees the event as an attendee."""
    # Carol organizes and attends nowhere else; Bob pays.
    organizer = world.carol if gone == "organizer" else world.alice
    who = ("alice", "bob", "dan", "child") if gone == "organizer" else None
    who = who or ("alice", "bob", "carol", "dan", "child")
    if gone in ("override bearer", "sponsor", "line holder"):
        who = ("alice", "bob", "dan", "child")
    event = await world.event(organizer, who)
    charged = {name: 100 for name in who if name != "child"}
    charged["bob"] += 100  # the child
    if gone == "override bearer":
        r = await organizer.patch(
            world.url(event, f"/attendees/{world.pid['alice']}"),
            {"bearer_person_id": world.pid["carol"]},
        )
        assert r.status_code == 200, r.text
        charged["carol"] = charged.pop("alice")
    elif gone == "sponsor":
        # Sponsors attend, so the sponsor is checked as a guest's sponsor and an attendee.
        await world.guest(organizer, event, mode="sponsor", sponsor_person_id=world.pid["bob"])
        charged["bob"] += 100
    total = sum(charged.values())
    await add(organizer, world, event, lump(world, {"bob": total}))
    async with tenant(world, app_sessionmaker, organizer.name.lower()) as s:
        await finalize_in(s, event["id"], charges(world, charged), [])
    leaver = {
        "organizer": "carol",
        "attendee": "carol",
        "dependent": "child",
        "override bearer": "carol",
        "sponsor": "bob",
        "line holder": "bob",
        "deleted account": "carol",
    }[gone]
    if gone == "dependent":
        assert (await world.bob.remove(world.group, world.pid["child"])).status_code == 204
    elif gone == "deleted account":
        # As far as the account goes: the row keeps its group membership here.
        await admin_query(
            db_env.admin_url,
            "UPDATE users SET deleted_at = now() WHERE id = :u",
            u=world.carol.id,
        )
    elif gone == "organizer":  # attends nowhere, so nothing of Carol is open
        r = await getattr(world, leaver).leave(world.group)
        assert r.status_code == 204, r.text
    else:
        assert error(await getattr(world, leaver).leave(world.group)) == (409, "open_balance")
        await _leave(db_env, world, leaver, "left")
    await _refused_reopen(
        db_env, world, app_sessionmaker, event["id"], "opendong_reopen_member_left", "dan"
    )


async def test_a_received_due_blocks_the_reopen_until_its_mark_is_removed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    (due,) = await due_ids(db_env, event_id)
    params = {"e": event_id, "due": due}
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(text(MARK), params | {"received": True})
    await _refused_reopen(db_env, world, app_sessionmaker, event_id, "opendong_reopen_due_received")
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(text(MARK), params | {"received": False})
    await _reopen(world, app_sessionmaker, event_id)


@pytest.mark.parametrize(("open_events", "passes"), [(499, True), (500, False)])
async def test_the_limit_of_open_events(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    open_events: int,
    passes: bool,
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    await admin_query(
        db_env.admin_url,
        "UPDATE groups SET open_events = :n WHERE id = :g",
        n=open_events,
        g=world.group["id"],
    )
    if not passes:
        await _refused_reopen(db_env, world, app_sessionmaker, event_id, "opendong_reopen_limit")
        return
    await _reopen(world, app_sessionmaker, event_id)
    assert await _open_events(db_env, world) == 500


async def test_a_reopened_event_keeps_its_payer_guards(
    world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    await _reopen(world, app_sessionmaker, event_id)
    for statement, name in (
        ("UPDATE group_people SET left_at = now() WHERE id = :p", "opendong_member_is_payer"),
        ("DELETE FROM event_attendees WHERE person_id = :p", "opendong_attendee_is_payer"),
    ):
        await _refused(world, app_sessionmaker, "alice", statement, {"p": world.pid["alice"]}, name)
    await _refused(
        world,
        app_sessionmaker,
        "alice",
        "UPDATE events SET status = 'cancelled' WHERE id = :e",
        {"e": event_id},
        "opendong_event_has_expenses",
    )


# ---------------------------------------------------------------- guest dues
async def _received(db_env: DbEnv) -> datetime | None:
    ((at,),) = await admin_query(db_env.admin_url, "SELECT received_at FROM event_guest_dues")
    return at


async def test_the_creditor_marks_a_due_and_removes_the_mark(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, std: Standard
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    (due,) = await due_ids(db_env, event_id)
    params = {"e": event_id, "due": due}
    before = await balances(db_env, world)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(text(MARK), params | {"received": True})
        now = (await s.execute(text("SELECT now()"))).scalar_one()
    assert await _received(db_env) == now
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(text(MARK), params | {"received": True})
    assert await _received(db_env) == now  # the first time stays
    for _ in range(2):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(MARK), params | {"received": False})
        assert await _received(db_env) is None
    assert await balances(db_env, world) == before  # a due changes no balance


@pytest.mark.parametrize("received", [True, False])
@pytest.mark.parametrize(
    ("who", "name"),
    [
        ("bob", "opendong_due_not_creditor"),
        ("carol", "opendong_due_not_creditor"),
        ("dan", "opendong_ledger_not_found"),
    ],
)
async def test_only_the_creditor_marks_a_due(
    db_env: DbEnv,
    world: World,
    app_sessionmaker: Sm,
    std: Standard,
    who: str,
    name: str,
    received: bool,
) -> None:
    event_id = await _finalized(world, app_sessionmaker, std)
    (due,) = await due_ids(db_env, event_id)
    before = await journal(db_env)
    params = {"e": event_id, "due": due, "received": received}
    await _refused(world, app_sessionmaker, who, MARK, params, name)
    assert await journal(db_env) == before


async def test_a_due_is_named_through_its_own_event_and_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, two_groups: tuple[str, str]
) -> None:
    first, second = two_groups
    (due,) = await due_ids(db_env, first)
    (foreign,) = await due_ids(db_env, second)
    other = await world.event(world.alice)
    before = await journal(db_env)
    for event_id, due_id in (
        (first, foreign),
        (second, foreign),
        (second, due),
        (other["id"], due),
        (first, new_id()),
        (new_id(), due),
    ):
        params = {"e": event_id, "due": due_id, "received": True}
        await _refused(world, app_sessionmaker, "alice", MARK, params, "opendong_ledger_not_found")
    assert await journal(db_env) == before


# ---------------------------------------------------------------- the gaps of 0007
_NEW_EVENT = (
    "INSERT INTO events (group_id, name, start_date, organizer_person_id{names}) "
    "VALUES (:g, 'x', DATE '2026-01-01', :p{values})"
)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("created_at", "TIMESTAMPTZ '2000-01-01Z'"),
        ("created_at", "now() + interval '1 second'"),
        ("finalized_at", "now()"),
        ("cancelled_at", "now()"),
        ("settled_at", "now()"),
    ],
)
async def test_a_new_event_takes_no_lifecycle_time_of_the_caller(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, column: str, value: str
) -> None:
    statement = _NEW_EVENT.format(names=f", {column}", values=f", {value}")
    params = {"g": world.group["id"], "p": world.pid["alice"]}
    await _refused(world, app_sessionmaker, "alice", statement, params, f"opendong_event_{column}")
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM events") == [(0,)]


async def test_a_new_event_takes_no_publish_time(world: World, app_sessionmaker: Sm) -> None:
    statement = _NEW_EVENT.format(names=", published_at", values=", now()")
    params = {"g": world.group["id"], "p": world.pid["alice"]}
    await _refused(world, app_sessionmaker, "alice", statement, params, "events_published")


@pytest.mark.parametrize("status", ["draft", "scheduled"])
@pytest.mark.parametrize(
    "assignment",
    [
        "",
        ", cancelled_at = NULL",
        ", cancelled_at = TIMESTAMPTZ '2000-01-01Z'",
        ", cancelled_at = TIMESTAMPTZ '2099-01-01Z'",
    ],
)
async def test_cancelling_takes_the_time_of_the_database(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, status: str, assignment: str
) -> None:
    await world.event(world.alice, status=status)
    async with tenant(world, app_sessionmaker, "alice") as s:
        now = (await s.execute(text("SELECT now()"))).scalar_one()
        await s.execute(text(f"UPDATE events SET status = 'cancelled'{assignment}"))  # noqa: S608
    assert await admin_query(db_env.admin_url, "SELECT cancelled_at FROM events") == [(now,)]


async def test_the_release_function_cancels_with_the_time_of_the_database(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await world.event(world.bob, ("bob", "child"))
    async with tenant(world, app_sessionmaker, "bob") as s:
        now = (await s.execute(text("SELECT now()"))).scalar_one()
        await s.execute(
            text("UPDATE group_people SET left_at = now() WHERE id = :p OR id = :c"),
            {"p": world.pid["bob"], "c": world.pid["child"]},
        )
        await s.execute(text("SELECT events_release_left_people()"))
    assert await admin_query(db_env.admin_url, "SELECT status, cancelled_at FROM events") == [
        ("cancelled", now)
    ]
