"""0016_push and 0026_activity_push as migrations: each downgrade restores the schema before it
exactly and the upgrade can run again."""

import asyncio

import pytest
from alembic import command

from tests.conftest import DbEnv, admin_query, alembic_config
from tests.expenses_helpers import as_replica
from tests.test_migrations import _schema

BEFORE = "0015_transfer_receipts"
BEFORE_ACTIVITY = "0024_gift_codes"
# Without a subscription behind it: only the kind matters to the downgrade.
_NOTICE = (
    "INSERT INTO push_outbox (session_id, kind, group_id, object_id) "
    "VALUES (gen_random_uuid(), :kind, gen_random_uuid(), gen_random_uuid())"
)
_KINDS = ("chat_message", "event_files", "event_finalized")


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


@pytest.mark.usefixtures("no_receipts")
def test_activity_push_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    command.downgrade(cfg, BEFORE_ACTIVITY)
    before = _schema(url)
    command.upgrade(cfg, "0026_activity_push")
    after = _schema(url)
    for part in before:
        # New functions, another body of push_claim and another CHECK; nothing else.
        assert (after[part] != before[part]) is (part in ("functions", "constraints")), part
    for _ in range(2):
        asyncio.run(admin_query(url, "DELETE FROM push_outbox"))
        asyncio.run(as_replica(db_env, *((_NOTICE, {"kind": kind}) for kind in _KINDS)))
        command.downgrade(cfg, BEFORE_ACTIVITY)
        assert _schema(url) == before
        # Only the rows of the two kinds went.
        assert asyncio.run(admin_query(url, "SELECT kind FROM push_outbox")) == [
            ("event_finalized",)
        ]
        command.upgrade(cfg, "0026_activity_push")
        assert _schema(url) == after
    asyncio.run(admin_query(url, "DELETE FROM push_outbox"))
    command.upgrade(cfg, "head")
