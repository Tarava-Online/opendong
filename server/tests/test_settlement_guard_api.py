"""Leaving, removal and account deletion with an open state, through the API (ADR-0007)."""

import pytest

from tests.conftest import DbEnv, admin_query
from tests.debts_helpers import debt, pay
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, add, lump
from tests.fund_helpers import create, custodian_of, deposit, set_custodian, statuses
from tests.groups_helpers import Users, error


@pytest.fixture
async def world(make_api) -> World:
    world = await make_world(Users(await make_api(clock=FixedClock())))
    await set_custodian(world, "carol")
    return world


async def _gone(db_env: DbEnv, world: World, name: str) -> tuple[bool, bool]:
    """(left the group, account deleted)."""
    ((row),) = await admin_query(
        db_env.admin_url,
        "SELECT p.left_at IS NOT NULL, u.deleted_at IS NOT NULL FROM group_people p "
        "JOIN users u ON u.id = p.user_id WHERE p.id = :p",
        p=world.pid[name],
    )
    return tuple(row)


@pytest.mark.parametrize("how", ["leave", "remove self", "removed by an admin"])
async def test_leaving_and_removal_with_an_open_state(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, how: str
) -> None:
    # Dan is an admin: dan leaves, dan removes dan, or Alice removes dan.
    await debt(world, app_sessionmaker, "dan", "dan", "alice", 5)
    r = await {
        "leave": lambda: world.dan.leave(world.group),
        "remove self": lambda: world.dan.remove(world.group, world.pid["dan"]),
        "removed by an admin": lambda: world.alice.remove(world.group, world.pid["dan"]),
    }[how]()
    assert (r.status_code, r.json()) == (409, {"error": "open_balance"})
    assert await _gone(db_env, world, "dan") == (False, False)


async def test_a_refused_leave_changes_nothing(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The cascade is rolled back with it: Bob's dependent stays."""
    await pay(world, app_sessionmaker, "bob", "bob", "alice", 5)
    assert error(await world.bob.leave(world.group)) == (409, "open_balance")
    people = await world.alice.people(world.group)
    assert {world.pid["bob"], world.pid["child"]} <= set(people)


async def test_the_custodian_and_the_cash(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 5)
    for r in (
        await world.carol.leave(world.group),
        await world.alice.remove(world.group, world.pid["carol"]),
    ):
        assert (r.status_code, r.json()) == (409, {"error": "custodian_has_cash"})
    assert await custodian_of(db_env, world.group["id"]) == world.pid["carol"]
    assert error(await world.bob.leave(world.group)) == (409, "open_balance")


async def test_the_custodian_with_a_pending_deposit_and_no_cash(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The custodian guard of 0011 judges first and keeps its answer."""
    await create(world, app_sessionmaker, "bob", "deposit", "bob", 5)
    for r in (
        await world.carol.leave(world.group),
        await world.alice.remove(world.group, world.pid["carol"]),
    ):
        assert (r.status_code, r.json()) == (409, {"error": "pending_fund_transfers"})
    assert await _gone(db_env, world, "carol") == (False, False)


async def test_a_settled_member_leaves_while_others_are_open(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 5)
    assert (await world.dan.leave(world.group)).status_code == 204
    assert (await world.alice.remove(world.group, world.pid["carol"])).status_code == 204


@pytest.mark.parametrize("name", ["bob", "alice"])
async def test_deletion_with_an_open_state_asks_for_the_confirmation(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, name: str
) -> None:
    """Both sides of a pending payment. Alice is the last admin once Dan is gone."""
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 5)
    waiting = await pay(world, app_sessionmaker, "bob", "bob", "alice", 5)
    user = getattr(world, name)
    r = await user.delete_account()
    assert (r.status_code, r.json()) == (409, {"error": "balance_not_zero"})
    assert await _gone(db_env, world, name) == (False, False)
    assert await statuses(db_env) == {waiting: "pending"}
    assert (await user.get("/v1/me")).status_code == 200
    r = await user.call(
        "POST", "/v1/me/delete", {"password": "correct horse battery", "confirm_balance": True}
    )
    assert r.status_code == 204, r.text
    assert await _gone(db_env, world, name) == (True, True)
    assert await statuses(db_env) == {waiting: "cancelled"}


async def test_an_open_state_in_any_group_counts(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """Eve is settled in her own group and open in the first, which she joins second."""
    await world.eve.join(world.alice, world.group)
    people = await world.eve.people(world.group)
    ((eve,),) = await admin_query(
        db_env.admin_url,
        "SELECT id FROM group_people WHERE group_id = :g AND user_id = :u",
        g=world.group["id"],
        u=world.eve.id,
    )
    assert str(eve) in people
    world.pid["eve_in_a"] = str(eve)
    await debt(world, app_sessionmaker, "alice", "eve_in_a", "alice", 5)
    assert error(await world.eve.delete_account()) == (409, "balance_not_zero")
    assert await admin_query(
        db_env.admin_url,
        "SELECT count(*) FROM group_people WHERE user_id = :u AND left_at IS NULL",
        u=world.eve.id,
    ) == [(2,)]


async def test_the_custodian_with_cash_deletes_after_confirming(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await deposit(world, app_sessionmaker, "bob", 5)
    assert error(await world.carol.delete_account()) == (409, "balance_not_zero")
    r = await world.carol.call(
        "POST", "/v1/me/delete", {"password": "correct horse battery", "confirm_balance": True}
    )
    assert r.status_code == 204, r.text
    assert await custodian_of(db_env, world.group["id"]) is None


async def test_a_settled_account_needs_no_confirmation(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 5)
    assert (await world.carol.delete_account()).status_code == 204


@pytest.mark.parametrize("confirm", [False, True])
async def test_the_payer_rule_comes_first(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, confirm: bool
) -> None:
    await debt(world, app_sessionmaker, "bob", "bob", "alice", 5)
    event = await world.event(world.alice, ("alice", "bob"))
    await add(world.alice, world, event, lump(world, {"bob": 100}))
    r = await world.bob.call(
        "POST",
        "/v1/me/delete",
        {"password": "correct horse battery", "confirm_balance": confirm},
    )
    assert (r.status_code, r.json()) == (409, {"error": "member_is_payer"})
    for r in (
        await world.bob.leave(world.group),
        await world.alice.remove(world.group, world.pid["bob"]),
    ):
        assert (r.status_code, r.json()) == (409, {"error": "member_is_payer"})
    assert await _gone(db_env, world, "bob") == (False, False)
