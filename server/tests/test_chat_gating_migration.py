"""0020_chat_gating as a migration: the downgrade restores 0019 exactly (the bodies of
``chat_access`` and ``chat_audience`` of 0018 byte for byte, through the schema snapshot), the
upgrade can run again, and the switch table holds one row that the owner cannot delete."""

import asyncio

import pytest
from alembic import command
from sqlalchemy.exc import DBAPIError

from tests.conftest import DbEnv, admin_query, alembic_config
from tests.test_migrations import _schema

BEFORE = "0019_billing"
TABLES = [("billing_config",), ("event_chat_unlocks",)]
FUNCTIONS = [
    ("billing_enforced",),
    ("chat_gate_reason",),
    ("chat_unlock_event",),
    ("chat_unlock_valid",),
    ("entitlement_active_in",),
]


def _tables(url: str) -> list[tuple]:
    return asyncio.run(
        admin_query(
            url,
            "SELECT relname FROM pg_class WHERE relkind = 'r' "
            "AND relname IN ('billing_config', 'event_chat_unlocks') ORDER BY 1",
        )
    )


def _functions(url: str) -> list[tuple]:
    return asyncio.run(
        admin_query(
            url,
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname IN ('billing_enforced', "
            "'chat_gate_reason', 'chat_unlock_event', 'chat_unlock_valid', "
            "'entitlement_active_in') ORDER BY 1",
        )
    )


@pytest.mark.usefixtures("no_receipts")
def test_chat_gating_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    command.downgrade(cfg, BEFORE)
    before = _schema(url)
    assert _tables(url) == [] and _functions(url) == []
    command.upgrade(cfg, "0020_chat_gating")
    after = _schema(url)
    for part in ("functions", "policies", "indexes", "constraints"):
        assert after[part] != before[part], part
    # Nothing is granted on a table or a column: the application has no direct access.
    for part in ("table_grants", "column_grants", "triggers"):
        assert after[part] == before[part], part
    assert _tables(url) == TABLES
    assert _functions(url) == FUNCTIONS
    for _ in range(2):
        command.downgrade(cfg, BEFORE)
        # chat_access and chat_audience are the bodies of 0018 again, with their grants.
        assert _schema(url) == before
        assert _tables(url) == [] and _functions(url) == []
        command.upgrade(cfg, "0020_chat_gating")
        assert _schema(url) == after
    command.upgrade(cfg, "head")


def test_the_switch_is_off_after_the_migration_and_has_one_row(db_env: DbEnv) -> None:
    url = db_env.admin_url
    cfg = alembic_config(db_env.owner_url)
    command.downgrade(cfg, BEFORE)
    command.upgrade(cfg, "0020_chat_gating")
    assert asyncio.run(admin_query(url, "SELECT singleton, enforced FROM billing_config")) == [
        (True, False)
    ]
    assert asyncio.run(admin_query(url, "SELECT billing_enforced()")) == [(False,)]
    command.upgrade(cfg, "head")


def test_billing_config_cannot_hold_a_second_row_and_the_owner_cannot_delete_it(
    db_env: DbEnv,
) -> None:
    owner, admin = db_env.owner_url, db_env.admin_url
    for statement in (
        "INSERT INTO billing_config (singleton, enforced) VALUES (true, true)",  # same key
        "INSERT INTO billing_config (singleton, enforced) VALUES (false, true)",  # CHECK
    ):
        with pytest.raises(DBAPIError):
            asyncio.run(admin_query(admin, statement))
    # Forced row level security and no DELETE policy: the owner's DELETE finds nothing to delete.
    assert asyncio.run(admin_query(owner, "DELETE FROM billing_config RETURNING 1")) == []
    assert asyncio.run(admin_query(admin, "SELECT count(*) FROM billing_config")) == [(1,)]
    # The owner reads and updates it (its CLI does), and puts it back.
    assert asyncio.run(
        admin_query(owner, "UPDATE billing_config SET enforced = true RETURNING enforced")
    ) == [(True,)]
    assert asyncio.run(
        admin_query(owner, "UPDATE billing_config SET enforced = false RETURNING enforced")
    ) == [(False,)]
