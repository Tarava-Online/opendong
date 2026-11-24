import asyncio

from alembic import command
from sqlalchemy import text

from app.db import make_engine
from tests.conftest import DbEnv, alembic_config


async def _probe_exists(admin_url: str) -> bool:
    engine = make_engine(admin_url, pooled=False)
    try:
        async with engine.connect() as conn:
            return bool(
                (
                    await conn.execute(text("SELECT to_regclass('public.rls_probe') IS NOT NULL"))
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    command.downgrade(cfg, "base")
    assert asyncio.run(_probe_exists(db_env.admin_url)) is False
    command.upgrade(cfg, "head")
    assert asyncio.run(_probe_exists(db_env.admin_url)) is True


async def _auth_objects(admin_url: str) -> tuple[bool, int]:
    engine = make_engine(admin_url, pooled=False)
    try:
        async with engine.connect() as conn:
            tables = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_class WHERE relname IN "
                        "('users', 'sessions', 'refresh_tokens') AND relkind = 'r'"
                    )
                )
            ).scalar_one()
            functions = (
                await conn.execute(
                    text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'auth\\_%'")
                )
            ).scalar_one()
            return tables == 3, functions
    finally:
        await engine.dispose()


def test_auth_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)
    command.downgrade(cfg, "0001_base")
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (False, 0)
    assert asyncio.run(_probe_exists(db_env.admin_url)) is True  # 0001 is untouched
    command.upgrade(cfg, "head")
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)
