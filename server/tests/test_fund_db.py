"""0011_fund below the service (ADR-0007): transfers, the custodian offer and who reads what.
The writer is the application role; the owner only shows what even it cannot do."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, as_replica, constraint, tenant
from tests.fund_helpers import (
    ACCEPT,
    CANCEL,
    CONFIRM,
    CREATE,
    OFFER,
    REJECT,
    WITHDRAW,
    cash,
    create,
    custodian_of,
    decide,
    deposit,
    fund_state,
    offered,
    refused,
    request,
    run,
    set_custodian,
    statuses,
)
from tests.groups_helpers import Users
from tests.ledger_helpers import balances, bind, broken, new_id, owner_session

TABLES = ("ledger_transfers", "fund_custodian_offers")


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


async def _leave(db_env: DbEnv, world: World, name: str, how: str) -> None:
    """The member is gone, as the superuser states it. Leaving with something open is refused
    since 0013, for the superuser too, so "left" is written in replica mode: such a row is
    left over from before, or from the deletion of an account."""
    if how == "left":
        await as_replica(
            db_env,
            ("UPDATE group_people SET left_at = now() WHERE id = :p", {"p": world.pid[name]}),
        )
    else:
        await admin_query(
            db_env.admin_url,
            "UPDATE users SET deleted_at = now() WHERE id = :u",
            u=getattr(world, name).id,
        )


async def _as_owner(db_env: DbEnv, world: World, name: str | None) -> None:
    """Set the custodian as the owner, whom the custodian guard does not judge."""
    async with owner_session(db_env) as s:
        await s.execute(
            text("UPDATE groups SET custodian_person_id = CAST(:p AS uuid) WHERE id = :g"),
            {"p": None if name is None else world.pid[name], "g": world.group["id"]},
        )


# ---------------------------------------------------------------- the write door only
@pytest.mark.parametrize("table", TABLES)
async def test_the_app_may_only_read_the_fund_tables(db_env: DbEnv, table: str) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT p, has_table_privilege('opendong_app', :t, p) FROM unnest(ARRAY['SELECT', "
        "'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) AS p",
        t=table,
    ) == [
        (p, p == "SELECT")
        for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
    ]
    assert await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM pg_attribute WHERE attrelid = to_regclass(:t) AND attacl IS NOT NULL",
        t=table,
    ) == [(0,)]
    assert await admin_query(
        db_env.admin_url,
        "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) "
        "FROM pg_class WHERE oid = to_regclass(:t)",
        t=table,
    ) == [(True, True, "opendong_owner")]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO ledger_transfers (id, group_id, kind, from_person_id, custodian_person_id, "
        "amount, status, created_by_person_id, create_hash) SELECT gen_random_uuid(), id, "
        "'deposit', custodian_person_id, custodian_person_id, 1, 'confirmed', "
        "custodian_person_id, sha256('x') FROM groups",
        "UPDATE ledger_transfers SET status = 'confirmed'",
        "DELETE FROM ledger_transfers",
        "INSERT INTO fund_custodian_offers (group_id, offered_person_id) "
        "SELECT id, custodian_person_id FROM groups",
        "UPDATE fund_custodian_offers SET offered_person_id = offered_person_id",
        "DELETE FROM fund_custodian_offers",
    ],
)
async def test_the_app_writes_no_fund_table(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str
) -> None:
    await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    before = await fund_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, app_sessionmaker, "carol", statement)
    assert "permission denied" in str(excinfo.value.orig)
    assert await fund_state(db_env) == before


# (signature, definer, the application may execute)
_FUNCTIONS = [
    ("ledger_transfers_guard()", False, False),
    ("ledger_drop_custodian_offer()", True, False),
    ("ledger_lock_group()", False, False),
    ("ledger_check_fund(uuid, uuid)", False, False),
    ("ledger_cover(uuid, uuid[], uuid, uuid)", False, False),
    ("ledger_post_transfer(uuid, uuid, uuid)", False, False),
    ("ledger_create_transfer(uuid, text, uuid, uuid, bigint, text, bytea)", True, True),
    ("ledger_confirm_transfer(uuid)", True, True),
    ("ledger_reject_transfer(uuid)", True, True),
    ("ledger_cancel_transfer(uuid)", True, True),
    ("ledger_offer_custodian(uuid)", True, True),
    ("ledger_withdraw_custodian_offer()", True, True),
    ("ledger_accept_custodian_offer()", True, True),
    ("ledger_custodian_guard()", True, False),
    ("ledger_release_guard()", True, False),
    ("ledger_release_deleted_member()", True, True),
    ("app_fund_overview()", True, True),
]


@pytest.mark.parametrize(("signature", "definer", "app_may_run"), _FUNCTIONS)
async def test_the_functions_of_0011(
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
        "SELECT ledger_lock_group()",
        "SELECT ledger_check_fund(gen_random_uuid(), gen_random_uuid())",
        "SELECT ledger_cover(gen_random_uuid(), ARRAY[gen_random_uuid()], NULL, NULL)",
        "SELECT ledger_post_transfer(gen_random_uuid(), gen_random_uuid(), gen_random_uuid())",
    ],
)
async def test_the_app_calls_no_internal_writer_of_the_fund(
    world: World, app_sessionmaker: Sm, statement: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, app_sessionmaker, "carol", statement)
    assert "permission denied for function" in str(excinfo.value.orig)


@pytest.mark.parametrize("who", ["owner", "superuser"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ledger_transfers SET status = 'pending', decided_at = NULL",
        "UPDATE ledger_transfers SET status = 'cancelled'",
        "UPDATE ledger_transfers SET amount = amount + 1",
        "UPDATE ledger_transfers SET status = status",
        "DELETE FROM ledger_transfers",
    ],
)
async def test_a_decided_transfer_is_final_for_every_role(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, statement: str, who: str
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    before = await fund_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        if who == "owner":
            async with owner_session(db_env) as s:
                await s.execute(text(statement))
        else:
            await admin_query(db_env.admin_url, statement)
    assert constraint(excinfo) == "opendong_transfer_final"
    assert await fund_state(db_env) == before


# ---------------------------------------------------------------- creating
async def test_a_member_records_a_deposit_that_the_custodian_confirms(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 700, note="cash")
    assert await statuses(db_env) == {transfer: "pending"}
    assert await cash(db_env, world.group["id"]) == 0
    await decide(world, app_sessionmaker, "carol", CONFIRM, transfer)
    assert await statuses(db_env) == {transfer: "confirmed"}
    assert await cash(db_env, world.group["id"]) == 700
    assert await balances(db_env, world, "deposit") == {"bob": 700}
    assert await admin_query(
        db_env.admin_url,
        "SELECT t.kind, t.event_id, t.transfer_id::text, t.actor_person_id::text, l.account, "
        "l.person_id::text, l.amount FROM ledger_entries t JOIN ledger_lines l "
        "ON l.entry_id = t.id ORDER BY l.account",
    ) == [
        ("deposit", None, transfer, world.pid["carol"], "deposit", world.pid["bob"], -700),
        ("deposit", None, transfer, world.pid["carol"], "fund", None, 700),
    ]
    assert await admin_query(
        db_env.admin_url,
        "SELECT from_person_id::text, to_person_id, custodian_person_id::text, note, "
        "created_by_person_id::text, decided_at IS NOT NULL FROM ledger_transfers",
    ) == [(world.pid["bob"], None, world.pid["carol"], "cash", world.pid["bob"], True)]
    assert await broken(db_env) == []


async def test_the_custodian_as_the_member_confirms_at_once(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    first = await create(world, app_sessionmaker, "carol", "deposit", "carol", 500)
    second = await create(world, app_sessionmaker, "carol", "refund", "carol", 200)
    assert await statuses(db_env) == {first: "confirmed", second: "confirmed"}
    assert await cash(db_env, world.group["id"]) == 300


async def test_a_refund_waits_for_the_member(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 500)
    refund = await create(world, app_sessionmaker, "carol", "refund", "bob", 200)
    assert (await statuses(db_env))[refund] == "pending"
    await refused(
        world, app_sessionmaker, "carol", CONFIRM, {"id": refund},
        "opendong_transfer_not_confirmer",
    )  # fmt: skip
    await decide(world, app_sessionmaker, "bob", CONFIRM, refund)
    assert await cash(db_env, world.group["id"]) == 300
    assert await balances(db_env, world, "deposit") == {"bob": 300}
    assert await broken(db_env) == []


@pytest.mark.parametrize("how", ["left", "deleted"])
async def test_what_the_active_side_records_with_a_gone_member_stands(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    await deposit(world, app_sessionmaker, "bob", 500)
    await _leave(db_env, world, "bob", how)
    refund = await create(world, app_sessionmaker, "carol", "refund", "bob", 500)
    received = await create(world, app_sessionmaker, "carol", "deposit", "bob", 100)
    decided = await statuses(db_env)
    assert (decided[refund], decided[received]) == ("confirmed", "confirmed")
    # The usual limits apply.
    await refused(
        world, app_sessionmaker, "carol", CREATE, request(world, "refund", "bob", 101),
        "opendong_fund_insufficient",
    )  # fmt: skip
    assert await cash(db_env, world.group["id"]) == 100


@pytest.mark.parametrize("how", ["left", "deleted"])
async def test_a_custodian_who_is_gone_holds_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    await _leave(db_env, world, "carol", how)
    await refused(
        world, app_sessionmaker, "bob", CREATE, request(world, "deposit", "bob", 100),
        "opendong_no_custodian",
    )  # fmt: skip


@pytest.mark.parametrize("kind", ["deposit", "refund", "payout"])
async def test_without_a_custodian_nothing_is_recorded(
    world: World, app_sessionmaker: Sm, kind: str
) -> None:
    await set_custodian(world, None)
    await refused(
        world, app_sessionmaker, "bob", CREATE, request(world, kind, "bob", 100),
        "opendong_no_custodian",
    )  # fmt: skip


# (caller, changes of a deposit of Bob by Bob, constraint)
_WRONG = {
    "a refund by the member": ("bob", {"kind": "refund", "from_": None, "to_": "bob"},
                               "opendong_transfer_not_custodian"),
    "a payout by an admin": ("alice", {"kind": "payout", "from_": None, "to_": "bob"},
                             "opendong_transfer_not_custodian"),
    "a deposit by a third person": ("alice", {}, "opendong_transfer_party"),
    "a payment to oneself": ("bob", {"kind": "payment", "to_": "bob"}, "opendong_transfer_party"),
    "an unknown kind": ("bob", {"kind": "cover"}, "opendong_transfer_party"),
    "no kind": ("bob", {"kind": None}, "opendong_transfer_party"),
    "a deposit that names the fund side": ("bob", {"to_": "carol"}, "opendong_transfer_party"),
    "a deposit without a member": ("bob", {"from_": None}, "opendong_transfer_party"),
    "a refund that names a sender": ("carol", {"kind": "refund", "to_": "bob"},
                                     "opendong_transfer_party"),
    "a dependent": ("carol", {"from_": "child"}, "opendong_transfer_party"),
    "a person of another group": ("carol", {"from_": "eve"}, "opendong_transfer_party"),
    "an unknown person": ("carol", {"from_": "unknown"}, "opendong_transfer_party"),
    "nothing": ("bob", {"amount": 0}, "ledger_transfers_amount"),
    "a negative amount": ("bob", {"amount": -5}, "ledger_transfers_amount"),
    "too much": ("bob", {"amount": 10**12 + 1}, "ledger_transfers_amount"),
    "an empty note": ("bob", {"note": ""}, "ledger_transfers_note"),
    "a long note": ("bob", {"note": "x" * 121}, "ledger_transfers_note"),
}  # fmt: skip


@pytest.mark.parametrize("case", _WRONG)
async def test_a_wrong_transfer_is_refused(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, case: str
) -> None:
    who, change, name = _WRONG[case]
    params = request(world, "deposit", "bob", 100) | change
    for side in ("from_", "to_"):
        if side in change and change[side] is not None:
            params[side] = world.pid[change[side]]
    before = await fund_state(db_env)
    await refused(world, app_sessionmaker, who, CREATE, params, name)
    assert await fund_state(db_env) == before


async def test_the_largest_amount_and_note_pass(world: World, app_sessionmaker: Sm) -> None:
    await create(world, app_sessionmaker, "bob", "deposit", "bob", 10**12, note="x" * 120)


async def test_a_create_is_idempotent_for_its_creator(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 500)
    params = request(world, "refund", "bob", 500)
    assert await run(world, app_sessionmaker, "carol", CREATE, params) is True
    before = await fund_state(db_env)
    # All of the deposit is reserved now: a replay is answered before any other check.
    assert await run(world, app_sessionmaker, "carol", CREATE, params) is False
    other_body = request(world, "refund", "bob", 499, transfer_id=params["id"])
    await refused(
        world, app_sessionmaker, "carol", CREATE, other_body, "opendong_transfer_id_conflict"
    )
    # Another caller, also with the same body.
    await refused(world, app_sessionmaker, "bob", CREATE, params, "opendong_transfer_id_conflict")
    assert await fund_state(db_env) == before
    await decide(world, app_sessionmaker, "bob", CONFIRM, params["id"])
    await set_custodian(world, None)  # the fund is empty now
    assert await run(world, app_sessionmaker, "carol", CREATE, params) is False


async def test_an_id_belongs_to_its_group(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    r = await world.eve.patch(
        f"/v1/groups/{world.other['id']}", {"custodian_person_id": world.pid["eve"]}
    )
    assert r.status_code == 200, r.text
    params = request(world, "deposit", "eve", 5, transfer_id=transfer)
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        assert (await s.execute(text(CREATE), params)).scalar_one() is True
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM ledger_transfers") == [(2,)]


async def test_a_creator_has_at_most_50_pending(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    async with tenant(world, app_sessionmaker, "bob") as s:
        first = request(world, "deposit", "bob", 1)
        await s.execute(text(CREATE), first)
        for amount in range(2, 51):
            await s.execute(text(CREATE), request(world, "deposit", "bob", amount))
    over = request(world, "deposit", "bob", 51)
    await refused(world, app_sessionmaker, "bob", CREATE, over, "opendong_pending_limit")
    assert await run(world, app_sessionmaker, "bob", CREATE, first) is False
    # Someone else, and what is confirmed at once, are not counted against Bob.
    await create(world, app_sessionmaker, "alice", "deposit", "alice", 1)
    await deposit(world, app_sessionmaker, "bob", 1)
    await decide(world, app_sessionmaker, "bob", CANCEL, first["id"])
    assert await run(world, app_sessionmaker, "bob", CREATE, over) is True


# ---------------------------------------------------------------- deciding
_DECISIONS = {"confirmed": (CONFIRM, "carol"), "rejected": (REJECT, "carol"),
              "cancelled": (CANCEL, "bob")}  # fmt: skip


@pytest.mark.parametrize("first", _DECISIONS)
async def test_a_decision_is_final(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, first: str
) -> None:
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    statement, who = _DECISIONS[first]
    await decide(world, app_sessionmaker, who, statement, transfer)
    assert await statuses(db_env) == {transfer: first}
    assert await cash(db_env, world.group["id"]) == (100 if first == "confirmed" else 0)
    before = await fund_state(db_env)
    # A repeat succeeds and writes nothing; every other decision is too late.
    await decide(world, app_sessionmaker, who, statement, transfer)
    for other, (late, by) in _DECISIONS.items():
        if other != first:
            await refused(
                world, app_sessionmaker, by, late, {"id": transfer},
                "opendong_transfer_not_pending",
            )  # fmt: skip
    assert await fund_state(db_env) == before


# Bob's pending deposit to Carol. Alice is an admin who is no side of it.
@pytest.mark.parametrize(
    ("who", "statement", "name"),
    [
        ("bob", CONFIRM, "opendong_transfer_not_confirmer"),
        ("bob", REJECT, "opendong_transfer_not_confirmer"),
        ("carol", CANCEL, "opendong_transfer_not_creator"),
        ("alice", CONFIRM, "opendong_ledger_not_found"),
        ("alice", REJECT, "opendong_ledger_not_found"),
        ("alice", CANCEL, "opendong_ledger_not_found"),
        ("dan", CONFIRM, "opendong_ledger_not_found"),
        # Not a member of this group, with its id in the settings.
        ("eve", CONFIRM, "opendong_ledger_not_found"),
        ("eve", CANCEL, "opendong_ledger_not_found"),
    ],
)
async def test_only_the_right_person_decides(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, who: str, statement: str, name: str
) -> None:
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    before = await fund_state(db_env)
    await refused(world, app_sessionmaker, who, statement, {"id": transfer}, name)
    assert await fund_state(db_env) == before


@pytest.mark.parametrize("statement", [CONFIRM, REJECT, CANCEL])
async def test_another_group_decides_nothing_here(
    world: World, app_sessionmaker: Sm, statement: str
) -> None:
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    for transfer_id in (transfer, new_id()):
        with pytest.raises(DBAPIError) as excinfo:
            async with tenant(world, app_sessionmaker, "eve", world.other) as s:
                await s.execute(text(statement), {"id": transfer_id})
        assert constraint(excinfo) == "opendong_ledger_not_found"


async def test_a_deposit_is_confirmed_only_while_the_custodian_holds_the_fund(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    # The owner: no path of the application changes the custodian past a pending deposit.
    await _as_owner(db_env, world, "dan")
    for who, statement in (("carol", CONFIRM), ("carol", REJECT), ("dan", CONFIRM)):
        await refused(
            world, app_sessionmaker, who, statement, {"id": transfer},
            "opendong_transfer_not_confirmer",
        )  # fmt: skip
    await decide(world, app_sessionmaker, "bob", CANCEL, transfer)
    assert await cash(db_env, world.group["id"]) == 0


# ---------------------------------------------------------------- the offer
async def test_the_offered_member_takes_over(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]})
    await run(world, app_sessionmaker, "dan", OFFER, {"p": world.pid["dan"]})  # replaces
    assert await offered(db_env) == [world.pid["dan"]]
    await refused(world, app_sessionmaker, "bob", ACCEPT, None, "opendong_offer_not_offered")
    await run(world, app_sessionmaker, "dan", ACCEPT)
    assert await custodian_of(db_env, world.group["id"]) == world.pid["dan"]
    assert await offered(db_env) == []
    await refused(world, app_sessionmaker, "dan", ACCEPT, None, "opendong_ledger_not_found")
    await create(world, app_sessionmaker, "dan", "refund", "bob", 100)


async def test_an_offer_needs_cash_and_nothing_pending(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    to_bob = {"p": world.pid["bob"]}
    await refused(world, app_sessionmaker, "alice", OFFER, to_bob, "opendong_offer_no_cash")
    pending = await create(world, app_sessionmaker, "alice", "deposit", "alice", 5)
    await refused(world, app_sessionmaker, "alice", OFFER, to_bob, "opendong_offer_no_cash")
    await deposit(world, app_sessionmaker, "bob", 100)
    await refused(world, app_sessionmaker, "alice", OFFER, to_bob, "opendong_offer_pending")
    await decide(world, app_sessionmaker, "alice", CANCEL, pending)
    await run(world, app_sessionmaker, "alice", OFFER, to_bob)
    # Something became pending after the offer.
    late = await create(world, app_sessionmaker, "alice", "deposit", "alice", 5)
    await refused(world, app_sessionmaker, "bob", ACCEPT, None, "opendong_offer_pending")
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]
    await decide(world, app_sessionmaker, "carol", REJECT, late)
    await run(world, app_sessionmaker, "bob", ACCEPT)


@pytest.mark.parametrize(
    ("who", "person", "name"),
    [
        ("bob", "bob", "opendong_offer_not_admin"),
        ("carol", "bob", "opendong_offer_not_admin"),  # the custodian is no admin
        ("alice", "carol", "opendong_transfer_party"),  # holds the fund already
        ("alice", "child", "opendong_transfer_party"),
        ("alice", "eve", "opendong_transfer_party"),
        ("alice", "unknown", "opendong_transfer_party"),
        ("eve", "bob", "opendong_ledger_not_found"),
    ],
)
async def test_who_offers_and_to_whom(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, who: str, person: str, name: str
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await refused(world, app_sessionmaker, who, OFFER, {"p": world.pid[person]}, name)
    assert await offered(db_env) == []


async def test_a_member_who_is_gone_gets_no_offer(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await _leave(db_env, world, "bob", "left")
    await refused(
        world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]},
        "opendong_transfer_party",
    )  # fmt: skip


@pytest.mark.parametrize("who", ["alice", "bob"])
async def test_an_admin_withdraws_and_the_offered_member_declines(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, who: str
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]})
    await refused(world, app_sessionmaker, "carol", WITHDRAW, None, "opendong_offer_not_admin")
    await refused(world, app_sessionmaker, "eve", WITHDRAW, None, "opendong_ledger_not_found")
    assert await offered(db_env) == [world.pid["bob"]]
    await run(world, app_sessionmaker, who, WITHDRAW)
    assert await offered(db_env) == []
    await run(world, app_sessionmaker, "alice", WITHDRAW)  # no offer remains


async def test_a_new_custodian_voids_the_offer_and_clearing_keeps_it(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]})
    await _as_owner(db_env, world, None)
    assert await offered(db_env) == [world.pid["bob"]]
    await _as_owner(db_env, world, "dan")
    assert await offered(db_env) == []
    await refused(world, app_sessionmaker, "bob", ACCEPT, None, "opendong_ledger_not_found")


# ---------------------------------------------------------------- read committed
_WRITES = {
    "create": ("bob", CREATE),
    "confirm": ("carol", CONFIRM),
    "reject": ("carol", REJECT),
    "cancel": ("bob", CANCEL),
    "offer": ("alice", OFFER),
    "withdraw": ("alice", WITHDRAW),
    "accept": ("bob", ACCEPT),
}


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
@pytest.mark.parametrize("write", _WRITES)
async def test_the_fund_needs_read_committed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, write: str, isolation: str
) -> None:
    who, statement = _WRITES[write]
    await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]})
    transfer = await create(world, app_sessionmaker, "bob", "deposit", "bob", 100)
    params = {
        "create": request(world, "deposit", "bob", 1),
        "offer": {"p": world.pid["dan"]},
    }.get(write, {"id": transfer})
    before = await fund_state(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}"))
            await bind(s, getattr(world, who), world.group["id"])
            await s.execute(text(statement), params if ":" in statement else {})
    assert "needs the read committed isolation level" in str(excinfo.value.orig)
    assert await fund_state(db_env) == before


# ---------------------------------------------------------------- who reads what
async def _seen(s) -> tuple[set[str], list[str]]:
    transfers = await s.execute(text("SELECT id FROM ledger_transfers"))
    offers = await s.execute(text("SELECT offered_person_id FROM fund_custodian_offers"))
    return {str(i) for (i,) in transfers}, [str(p) for (p,) in offers]


@pytest.fixture
async def history(world: World, app_sessionmaker: Sm) -> dict[str, str]:
    """``old``: Bob's deposit under Carol. Dan takes the fund over; ``new`` is Alice's pending
    deposit to Dan and there is an offer to Bob after that. ``other``: Eve in group B."""
    old = await deposit(world, app_sessionmaker, "bob", 100)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["dan"]})
    await run(world, app_sessionmaker, "dan", ACCEPT)
    await run(world, app_sessionmaker, "alice", OFFER, {"p": world.pid["bob"]})
    new = await create(world, app_sessionmaker, "alice", "deposit", "alice", 7)
    r = await world.eve.patch(
        f"/v1/groups/{world.other['id']}", {"custodian_person_id": world.pid["eve"]}
    )
    assert r.status_code == 200, r.text
    params = request(world, "deposit", "eve", 5)
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        await s.execute(text(CREATE), params)
    return {"old": old, "new": new, "other": params["id"]}


@pytest.mark.parametrize(
    ("who", "sees"),
    [
        ("alice", ["new"]),  # an admin sees her own side only
        ("bob", ["old"]),
        ("carol", ["old"]),  # the former custodian: what is under her name
        ("dan", ["old", "new"]),  # the current custodian: every fund transfer
    ],
)
async def test_who_reads_which_transfer(
    world: World, app_sessionmaker: Sm, history: dict, who: str, sees: list[str]
) -> None:
    async with tenant(world, app_sessionmaker, who) as s:
        assert await _seen(s) == ({history[name] for name in sees}, [world.pid["bob"]])


async def test_the_other_group_reads_its_own_fund(
    world: World, app_sessionmaker: Sm, history: dict
) -> None:
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        assert await _seen(s) == ({history["other"]}, [])


@pytest.mark.parametrize(
    ("user", "group"),
    [
        (None, None),
        ("", ""),
        ("bob", None),
        ("bob", ""),
        (None, "group"),
        ("", "group"),
        ("eve", "group"),
        ("bob", "other"),
    ],
)
async def test_wrong_or_empty_settings_read_no_fund(
    world: World, app_sessionmaker: Sm, history: dict, user, group
) -> None:
    async with app_sessionmaker() as s, s.begin():
        await bind(
            s,
            getattr(world, user) if user else user,
            getattr(world, group)["id"] if group else group,
        )
        assert await _seen(s) == (set(), [])


async def test_a_former_custodian_who_left_reads_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, history: dict
) -> None:
    await _leave(db_env, world, "carol", "left")
    async with tenant(world, app_sessionmaker, "carol") as s:
        assert await _seen(s) == (set(), [])
