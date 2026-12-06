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
NAMES = (
    "billing_enforced",
    "chat_gate_reason",
    "chat_unlock_event",
    "chat_unlock_member_left",
    "chat_unlock_organizer_changed",
    "chat_unlock_store",
    "chat_unlock_valid",
    "entitlement_active_in",
    "gating_no_truncate",
)
FUNCTIONS = [(name,) for name in NAMES]
TRIGGERS = [
    ("billing_config", "billing_config_no_truncate"),
    ("event_chat_unlocks", "event_chat_unlocks_no_truncate"),
    ("events", "events_chat_unlock_keep"),
    ("group_people", "group_people_chat_unlock_keep"),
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
            "WHERE n.nspname = 'public' AND p.proname = ANY(:names) ORDER BY 1",
            names=list(NAMES),
        )
    )


def _triggers(url: str) -> list[tuple]:
    return asyncio.run(
        admin_query(
            url,
            "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE NOT t.tgisinternal AND t.tgname = ANY(:names) ORDER BY 1, 2",
            names=[name for _, name in TRIGGERS],
        )
    )


@pytest.mark.usefixtures("no_receipts")
def test_chat_gating_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    command.downgrade(cfg, BEFORE)
    before = _schema(url)
    assert _tables(url) == [] and _functions(url) == [] and _triggers(url) == []
    command.upgrade(cfg, "0020_chat_gating")
    after = _schema(url)
    for part in ("functions", "policies", "indexes", "constraints", "triggers"):
        assert after[part] != before[part], part
    # Nothing is granted on a table or a column: the application has no direct access.
    for part in ("table_grants", "column_grants"):
        assert after[part] == before[part], part
    assert _tables(url) == TABLES
    assert _functions(url) == FUNCTIONS
    assert _triggers(url) == TRIGGERS
    for _ in range(2):
        command.downgrade(cfg, BEFORE)
        # chat_access and chat_audience are the bodies of 0018 again, with their grants.
        assert _schema(url) == before
        assert _tables(url) == [] and _functions(url) == [] and _triggers(url) == []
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


def test_neither_table_can_be_truncated_even_by_the_owner(db_env: DbEnv) -> None:
    """Enforcement cannot be turned off by emptying the switch table (a TRUNCATE needs no DELETE
    policy), and the stored unlocks cannot be dropped in one statement either."""
    owner, admin = db_env.owner_url, db_env.admin_url
    for table in ("billing_config", "event_chat_unlocks"):
        for url in (owner, admin):
            with pytest.raises(DBAPIError) as excinfo:
                asyncio.run(admin_query(url, f"TRUNCATE {table}"))  # noqa: S608  # nosec B608
            assert "cannot be truncated" in str(excinfo.value), (table, url)
    assert asyncio.run(admin_query(admin, "SELECT count(*) FROM billing_config")) == [(1,)]
