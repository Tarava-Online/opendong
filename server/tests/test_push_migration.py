"""0016_push as a migration: the downgrade restores 0015 exactly and the upgrade can run
again."""

import asyncio

import pytest
from alembic import command

from tests.conftest import DbEnv, admin_query, alembic_config
from tests.test_migrations import _schema

BEFORE = "0015_transfer_receipts"


def _tables(url: str) -> list[tuple]:
    return asyncio.run(
        admin_query(
            url,
            "SELECT relname FROM pg_class WHERE relkind = 'r' "
            "AND relname IN ('push_subscriptions', 'push_outbox') ORDER BY 1",
        )
    )


@pytest.mark.usefixtures("no_receipts")
def test_push_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    # Everything up to 0015 built again: what the downgrade of 0016 has to restore.
    command.downgrade(cfg, "0003_profile")
    command.upgrade(cfg, BEFORE)
    before = _schema(url)
    command.upgrade(cfg, "0016_push")
    after = _schema(url)
    for part in ("functions", "triggers", "policies", "indexes", "constraints"):
        assert after[part] != before[part], part
    # Nothing is granted on a table or a column.
    for part in ("table_grants", "column_grants"):
        assert after[part] == before[part], part
    assert _tables(url) == [("push_outbox",), ("push_subscriptions",)]
    for _ in range(2):
        command.downgrade(cfg, BEFORE)
        assert _schema(url) == before and _tables(url) == []
        command.upgrade(cfg, "0016_push")
        assert _schema(url) == after
    command.upgrade(cfg, "head")
