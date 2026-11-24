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
