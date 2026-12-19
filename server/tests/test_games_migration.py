"""0028_games as a migration: the downgrade takes the table, its policies and the function away
(also while rooms exist: they live 24 hours at most), and the upgrade can run again."""

import asyncio

import pytest
from alembic import command

from tests.conftest import AuthApi, DbEnv, admin_query, alembic_config
from tests.games_helpers import make_world, open_room
from tests.test_migrations import _schema

pytestmark = pytest.mark.usefixtures("no_receipts")

BEFORE = "0027_bearer_consent"
HEAD = "0029_adult_confirmation"
# (the table, the functions, the policies, the indexes)
PRESENT = (1, 2, 5, 3)
ABSENT = (0, 0, 0, 0)


def _objects(url: str) -> tuple:
    rows = asyncio.run(_objects_query(url))
    return rows[0]


async def _objects_query(url: str) -> list[tuple]:
    return await admin_query(
        url,
        "SELECT (SELECT count(*) FROM pg_class WHERE relname = 'game_rooms' AND relkind = 'r'), "
        "(SELECT count(*) FROM pg_proc "
        "WHERE proname IN ('games_allowed', 'games_purge_expired')), "
        "(SELECT count(*) FROM pg_policies WHERE tablename = 'game_rooms'), "
        "(SELECT count(*) FROM pg_indexes WHERE tablename = 'game_rooms')",
    )


def _version(url: str) -> list[tuple]:
    return asyncio.run(admin_query(url, "SELECT version_num FROM alembic_version"))


def test_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg, url = alembic_config(db_env.owner_url), db_env.admin_url
    schema = _schema(url)
    assert _objects(url) == PRESENT and _version(url) == [(HEAD,)]
    for _ in range(2):
        command.downgrade(cfg, BEFORE)
        assert _objects(url) == ABSENT and _version(url) == [(BEFORE,)]
        assert _schema(url) != schema
        command.upgrade(cfg, "head")
        assert _objects(url) == PRESENT and _version(url) == [(HEAD,)]
        assert _schema(url) == schema


def test_the_downgrade_goes_through_the_older_migrations(db_env: DbEnv) -> None:
    cfg, url = alembic_config(db_env.owner_url), db_env.admin_url
    command.downgrade(cfg, "0003_profile")
    assert _objects(url) == ABSENT
    command.upgrade(cfg, "head")
    assert _objects(url) == PRESENT


async def test_the_downgrade_drops_the_rooms_that_exist(api: AuthApi, db_env: DbEnv) -> None:
    w = await make_world(api)
    await open_room(w, w.alice)
    assert (await api.sql("SELECT count(*) FROM game_rooms"))[0][0] == 1
    cfg = alembic_config(db_env.owner_url)
    await asyncio.to_thread(command.downgrade, cfg, BEFORE)
    assert (await _objects_query(db_env.admin_url))[0] == ABSENT
    await asyncio.to_thread(command.upgrade, cfg, "head")
    assert (await _objects_query(db_env.admin_url))[0] == PRESENT
    # The table is new and empty, and the server works with it again.
    await api.app.state.engine.dispose()
    assert (await api.sql("SELECT count(*) FROM game_rooms"))[0][0] == 0
    assert (await w.alice.get(f"{w.base()}/rooms")).json() == {"rooms": []}
    assert (await open_room(w, w.alice))["status"] == "lobby"
