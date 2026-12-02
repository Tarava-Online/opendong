"""0014_people_hardening: a left_at that is set cannot change again (ADR-0007), for every role, and
the migration that adds the trigger."""

import asyncio

import pytest
from alembic import command

from tests.conftest import DbEnv, admin_query, alembic_config
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, outcome
from tests.fund_helpers import run
from tests.groups_helpers import Users
from tests.test_migrations import _schema

BEFORE = "0013_settlement_access"
HEAD = "0014_people_hardening"
GUARD = "opendong_left_is_final"
LEAVE = "UPDATE group_people SET left_at = now() WHERE id = :p"
LEFT_AT = "SELECT left_at FROM group_people WHERE id = :p"


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def _left_at(db_env: DbEnv, world: World, who: str):
    rows = await admin_query(db_env.admin_url, LEFT_AT, p=world.pid[who])
    return rows[0][0]


@pytest.mark.usefixtures("no_receipts")
async def test_a_left_person_cannot_change_the_time_of_leaving(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    # The step the service takes: an active row gets its time of leaving.
    assert await outcome(run(world, sm, "dan", LEAVE, {"p": world.pid["dan"]})) is None
    left = await _left_at(db_env, world, "dan")
    assert left is not None
    admin = db_env.admin_url
    p = {"p": world.pid["dan"]}
    # Clearing it, or moving it, is refused for the superuser too, and nothing changes.
    for sql in (
        "UPDATE group_people SET left_at = NULL WHERE id = :p",
        "UPDATE group_people SET left_at = now() + interval '1 day' WHERE id = :p",
        "UPDATE group_people SET left_at = left_at - interval '1 day' WHERE id = :p",
    ):
        assert await outcome(admin_query(admin, sql, **p)) == GUARD, sql
        assert await _left_at(db_env, world, "dan") == left
    # The clearing and a later new time in one statement or two: no way round the guard.
    assert (
        await outcome(
            admin_query(
                admin,
                "UPDATE group_people SET left_at = NULL, role = role WHERE id = :p",
                **p,
            )
        )
        == GUARD
    )
    # Writing the same value, or another column, is not a change of the time.
    await admin_query(admin, "UPDATE group_people SET left_at = left_at WHERE id = :p", **p)
    await admin_query(admin, "UPDATE group_people SET role = role WHERE id = :p", **p)
    assert await _left_at(db_env, world, "dan") == left


@pytest.mark.usefixtures("no_receipts")
async def test_the_application_role_cannot_change_it_either(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    assert await outcome(run(world, sm, "alice", LEAVE, {"p": world.pid["bob"]})) is None
    left = await _left_at(db_env, world, "bob")
    assert left is not None
    # Row-level security may hide the row from the group; if it does not, the trigger refuses.
    for who in ("alice", "bob"):
        refusal = await outcome(
            run(
                world,
                sm,
                who,
                "UPDATE group_people SET left_at = NULL WHERE id = :p",
                {"p": world.pid["bob"]},
            )
        )
        assert refusal in (None, GUARD), (who, refusal)
        assert await _left_at(db_env, world, "bob") == left
    # An active member is not affected: the first leave of carol goes through.
    assert await outcome(run(world, sm, "alice", LEAVE, {"p": world.pid["carol"]})) is None
    assert await _left_at(db_env, world, "carol") is not None


@pytest.mark.usefixtures("no_receipts")
async def test_an_upgrade_over_data_of_0013_and_back(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    sm = app_sessionmaker
    p = {"p": world.pid["dan"]}
    admin = db_env.admin_url
    try:
        await asyncio.to_thread(command.downgrade, alembic_config(db_env.owner_url), BEFORE)
        # Without the guard the time can still be cleared: what the migration closes.
        assert await outcome(run(world, sm, "dan", LEAVE, p)) is None
        await admin_query(admin, "UPDATE group_people SET left_at = NULL WHERE id = :p", **p)
        assert await outcome(run(world, sm, "dan", LEAVE, p)) is None
        left = await _left_at(db_env, world, "dan")
    finally:
        await asyncio.to_thread(command.upgrade, alembic_config(db_env.owner_url), "head")
    # Data written before the guard existed is kept, and from now on it is final.
    assert await _left_at(db_env, world, "dan") == left
    assert (
        await outcome(
            admin_query(admin, "UPDATE group_people SET left_at = NULL WHERE id = :p", **p)
        )
        == GUARD
    )


@pytest.mark.usefixtures("no_receipts")
def test_people_hardening_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    # Everything up to 0013 built again: what the downgrade of 0014 has to restore.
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
