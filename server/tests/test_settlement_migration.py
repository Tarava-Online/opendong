"""0013_settlement_access as a migration: an upgrade over data of 0012 and a downgrade that
restores 0012 exactly."""

import asyncio

import pytest
from alembic import command

from tests.conftest import DbEnv, alembic_config
from tests.debts_helpers import debt, money_state, pay
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, outcome
from tests.fund_helpers import deposit, run, set_custodian
from tests.groups_helpers import Users
from tests.test_migrations import _schema

BEFORE = "0012_debts_payments"
HEAD = "0013_settlement_access"


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def _migrate(db_env: DbEnv, direction: str, revision: str) -> None:
    run_ = command.upgrade if direction == "up" else command.downgrade
    await asyncio.to_thread(run_, alembic_config(db_env.owner_url), revision)


@pytest.mark.usefixtures("no_receipts")
async def test_an_upgrade_over_data_of_0012_and_back(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    await set_custodian(world, "carol")
    leave = "UPDATE group_people SET left_at = now() WHERE id = :p"
    try:
        await _migrate(db_env, "down", BEFORE)
        await deposit(world, sm, "bob", 500)
        await debt(world, sm, "dan", "dan", "alice", 10)
        await pay(world, sm, "dan", "dan", "alice", 10)
        before = await money_state(db_env)
    finally:
        await _migrate(db_env, "up", "head")
    assert await money_state(db_env) == before
    # The guard judges what was recorded before it existed.
    refusal = await outcome(run(world, sm, "dan", leave, {"p": world.pid["dan"]}))
    assert refusal == "opendong_member_open_state"
    # Nothing of 0013 is data, so the downgrade goes through and loses none.
    try:
        await _migrate(db_env, "down", BEFORE)
        assert await money_state(db_env) == before
    finally:
        await _migrate(db_env, "up", "head")


@pytest.mark.usefixtures("no_receipts")
def test_settlement_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    # Everything up to 0012 built again: what the downgrade of 0013 has to restore.
    command.downgrade(cfg, "0003_profile")
    command.upgrade(cfg, BEFORE)
    before = _schema(url)
    command.upgrade(cfg, HEAD)
    after = _schema(url)
    for part in ("functions", "triggers"):
        assert after[part] != before[part], part
    for part in ("policies", "table_grants", "column_grants", "indexes"):
        assert after[part] == before[part], part
    for _ in range(2):
        command.downgrade(cfg, BEFORE)
        assert _schema(url) == before
        command.upgrade(cfg, HEAD)
        assert _schema(url) == after
    command.upgrade(cfg, "head")
