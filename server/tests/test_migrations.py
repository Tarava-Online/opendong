import asyncio

import pytest
from alembic import command
from sqlalchemy import text

from app.db import make_engine
from tests.conftest import DbEnv, admin_query, alembic_config

pytestmark = pytest.mark.usefixtures("no_receipts")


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


async def _group_objects(admin_url: str) -> tuple[int, int, int]:
    """(tables, functions, policies) of 0004_groups."""
    ((tables, functions, policies),) = await admin_query(
        admin_url,
        "SELECT (SELECT count(*) FROM pg_class WHERE relkind = 'r' "
        "AND relname IN ('groups', 'group_people', 'group_invites')), "
        "(SELECT count(*) FROM pg_proc WHERE proname IN ('app_is_group_member', "
        "'group_create', 'my_group_memberships', 'group_member_profiles', "
        "'invite_code_lookup', 'invite_code_redeem', 'my_phone_invites', "
        "'phone_invite_accept', 'phone_invite_decline', 'my_group_export')), "
        "(SELECT count(*) FROM pg_policies WHERE tablename "
        "IN ('groups', 'group_people', 'group_invites'))",
    )
    return tables, functions, policies


def test_groups_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    assert asyncio.run(_group_objects(db_env.admin_url)) == (3, 10, 6)
    command.downgrade(cfg, "0003_profile")
    assert asyncio.run(_group_objects(db_env.admin_url)) == (0, 0, 0)
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)  # 0002 is untouched
    command.upgrade(cfg, "head")
    assert asyncio.run(_group_objects(db_env.admin_url)) == (3, 10, 6)


async def _event_objects(admin_url: str) -> tuple[int, int, int]:
    """(tables, functions, columns added to groups) of 0005_events."""
    ((tables, functions, columns),) = await admin_query(
        admin_url,
        "SELECT (SELECT count(*) FROM pg_class WHERE relkind = 'r' "
        "AND relname IN ('events', 'event_attendees', 'event_guests')), "
        "(SELECT count(*) FROM pg_proc WHERE proname IN ('app_can_see_event', "
        "'events_release_left_people', 'events_guard', 'events_child_guard', "
        "'events_count_open')), "
        "(SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'groups' AND column_name = 'open_events')",
    )
    return tables, functions, columns


def test_events_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    assert asyncio.run(_event_objects(db_env.admin_url)) == (3, 5, 1)
    command.downgrade(cfg, "0004_groups")
    assert asyncio.run(_event_objects(db_env.admin_url)) == (0, 0, 0)
    assert asyncio.run(_group_objects(db_env.admin_url)) == (3, 10, 6)  # 0004 is untouched
    command.upgrade(cfg, "head")
    assert asyncio.run(_event_objects(db_env.admin_url)) == (3, 5, 1)


async def _visibility_function(admin_url: str) -> tuple[str, str]:
    """(definition, privileges) of ``app_can_see_event``."""
    ((definition, privileges),) = await admin_query(
        admin_url,
        "SELECT pg_get_functiondef(p.oid), p.proacl::text FROM pg_proc p "
        "WHERE p.oid = to_regprocedure('public.app_can_see_event(uuid)')",
    )
    return definition, privileges


def test_bearer_visibility_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)

    def function() -> tuple[str, str]:
        return asyncio.run(_visibility_function(db_env.admin_url))

    # The function exactly as 0005 creates it.
    command.downgrade(cfg, "0004_groups")
    command.upgrade(cfg, "0005_events")
    old = function()
    assert "p.kind = 'dependent'" in old[0]
    command.upgrade(cfg, "0006_event_bearer_visibility")
    new = function()
    assert "p.kind = 'dependent'" not in new[0]
    assert new[1] == old[1]
    command.downgrade(cfg, "0005_events")
    assert function() == old
    assert asyncio.run(_event_objects(db_env.admin_url)) == (3, 5, 1)
    command.upgrade(cfg, "0006_event_bearer_visibility")
    assert function() == new
    command.upgrade(cfg, "0007_events_hardening")
    # 0007 changes the search path of the function and nothing else of it.
    path, longer = "TO 'pg_catalog', 'public'\n", "TO 'pg_catalog', 'public', 'pg_temp'\n"
    assert path in new[0]
    assert function() == (new[0].replace(path, longer), new[1])
    after_0007 = function()
    # 0018 turns it into a wrapper of event_visible_to(); owner, grants and path stay.
    command.upgrade(cfg, "head")
    wrapper = function()
    assert "event_visible_to(p_event_id, public.app_current_user_id())" in wrapper[0]
    assert "public.event_visible_to" in wrapper[0] and "pg_temp" in wrapper[0]
    assert wrapper[1] == after_0007[1]
    # And its downgrade gives the body of 0007 back, character for character.
    command.downgrade(cfg, "0017_event_cover")
    assert function() == after_0007
    command.upgrade(cfg, "head")


_SCHEMA = {
    # Effective privileges: a NULL ACL and the same one written out are equal.
    "functions": "SELECT p.oid::regprocedure::text, pg_get_functiondef(p.oid), "
    "ARRAY(SELECT a.grantee::regrole::text || ':' || a.privilege_type "
    "FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a ORDER BY 1)::text "
    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
    "WHERE n.nspname = 'public' ORDER BY 1",
    "policies": "SELECT tablename, policyname, roles::text, cmd, qual, with_check "
    "FROM pg_policies WHERE schemaname = 'public' ORDER BY 1, 2",
    "table_grants": "SELECT c.relname, a.grantee::regrole::text, a.privilege_type "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a "
    "WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 1, 2, 3",
    "column_grants": "SELECT c.relname, t.attname, a.grantee::regrole::text, a.privilege_type "
    "FROM pg_attribute t JOIN pg_class c ON c.oid = t.attrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(t.attacl) a "
    "WHERE n.nspname = 'public' ORDER BY 1, 2, 3, 4",
    "indexes": "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1",
    "triggers": "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal ORDER BY 1",
    "constraints": "SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid) "
    "FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
    "WHERE n.nspname = 'public' ORDER BY 1, 2, 3",
}


def _schema(admin_url: str) -> dict[str, list[tuple]]:
    return {name: asyncio.run(admin_query(admin_url, sql)) for name, sql in _SCHEMA.items()}


_TRIGGER_FUNCTIONS = ("events_child_guard", "events_count_open", "events_guard")


def _trigger_settings(admin_url: str) -> dict[str, tuple[list[str], bool]]:
    """(proconfig, PUBLIC may execute) of the trigger functions of the events."""
    rows = asyncio.run(
        admin_query(
            admin_url,
            "SELECT p.proname, p.proconfig, "
            "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
            "WHERE a.grantee = 0) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = ANY(:names)",
            names=list(_TRIGGER_FUNCTIONS),
        )
    )
    return {name: (config, public) for name, config, public in rows}


def test_hardening_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    # 0004 to 0006 built from nothing: what the downgrade of 0007 has to restore.
    command.downgrade(cfg, "0003_profile")
    command.upgrade(cfg, "0006_event_bearer_visibility")
    before = _schema(db_env.admin_url)
    command.upgrade(cfg, "0007_events_hardening")
    after = _schema(db_env.admin_url)
    for part in ("functions", "policies", "table_grants", "column_grants", "indexes"):
        assert after[part] != before[part], part
    assert after["triggers"] == before["triggers"]
    # The invoker triggers: path and PUBLIC execution, which 0007 changes and gives back.
    old = (["search_path=pg_catalog, public"], True)
    new = (["search_path=pg_catalog, public, pg_temp"], False)
    assert _trigger_settings(db_env.admin_url) == dict.fromkeys(_TRIGGER_FUNCTIONS, new)
    for _ in range(2):
        command.downgrade(cfg, "0006_event_bearer_visibility")
        assert _schema(db_env.admin_url) == before
        assert _trigger_settings(db_env.admin_url) == dict.fromkeys(_TRIGGER_FUNCTIONS, old)
        command.upgrade(cfg, "0007_events_hardening")
        assert _schema(db_env.admin_url) == after
        assert _trigger_settings(db_env.admin_url) == dict.fromkeys(_TRIGGER_FUNCTIONS, new)
    command.upgrade(cfg, "head")


_EXPENSE_FUNCTIONS = {
    # name: (SECURITY DEFINER, executable by the app)
    "app_expense_list_extras": (True, True),
    "event_attendees_keep_payers": (True, False),
    "events_keep_expenses": (True, False),
    "expense_children_guard": (False, False),
    "expense_commit": (True, False),
    "expenses_guard": (False, False),
    "group_people_keep_payers": (True, False),
    "my_expense_entry_export": (True, True),
    "my_expense_paid_export": (True, True),
    "users_keep_payers": (True, False),
}


def _expense_functions(admin_url: str) -> dict[str, tuple]:
    """name: (owner, definer, proconfig, app may execute, PUBLIC may execute)."""
    rows = asyncio.run(
        admin_query(
            admin_url,
            "SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
            "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
            "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
            "WHERE a.grantee = 0) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = ANY(:names)",
            names=list(_EXPENSE_FUNCTIONS),
        )
    )
    return {name: tuple(rest) for name, *rest in rows}


def test_expenses_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    # Everything up to 0007 built again: what the downgrade of 0008 has to restore.
    command.downgrade(cfg, "0003_profile")
    command.upgrade(cfg, "0007_events_hardening")
    before = _schema(db_env.admin_url)
    command.upgrade(cfg, "0008_expenses")
    after = _schema(db_env.admin_url)
    for part in before:
        assert after[part] != before[part], part
    expected = {
        name: (
            "opendong_owner",
            definer,
            ["search_path=pg_catalog, public, pg_temp"],
            app,
            False,
        )
        for name, (definer, app) in _EXPENSE_FUNCTIONS.items()
    }
    assert _expense_functions(db_env.admin_url) == expected
    for _ in range(2):
        command.downgrade(cfg, "0007_events_hardening")
        assert _schema(db_env.admin_url) == before
        assert _expense_functions(db_env.admin_url) == {}
        command.upgrade(cfg, "0008_expenses")
        assert _schema(db_env.admin_url) == after
        assert _expense_functions(db_env.admin_url) == expected
    command.upgrade(cfg, "head")


_REPLACED_BY_0009 = ("app_expense_list_extras", "expense_commit", "object_delete_pending")


def _replaced(admin_url: str) -> dict[str, tuple]:
    """name: (owner, proconfig, prosrc, the ACL as stored)."""
    rows = asyncio.run(
        admin_query(
            admin_url,
            "SELECT p.proname, pg_get_userbyid(p.proowner), p.proconfig, p.prosrc, "
            "p.proacl::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = ANY(:names)",
            names=list(_REPLACED_BY_0009),
        )
    )
    return {name: tuple(rest) for name, *rest in rows}


def _outbox_privileges(admin_url: str) -> list[list[tuple]]:
    """The grants (table and columns) and policies of pending_object_deletes, as stored."""
    return [
        asyncio.run(admin_query(admin_url, sql))
        for sql in (
            "SELECT relacl::text FROM pg_class WHERE oid = 'pending_object_deletes'::regclass",
            "SELECT attname, attacl::text FROM pg_attribute "
            "WHERE attrelid = 'pending_object_deletes'::regclass AND attacl IS NOT NULL",
            "SELECT policyname, permissive, roles::text, cmd, qual, with_check "
            "FROM pg_policies WHERE tablename = 'pending_object_deletes' ORDER BY 1",
        )
    ]


def test_receipts_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    # Everything up to 0008 built again: what the downgrade of 0009 has to restore.
    command.downgrade(cfg, "0003_profile")
    command.upgrade(cfg, "0008_expenses")
    before, replaced, outbox = _schema(url), _replaced(url), _outbox_privileges(url)
    assert set(replaced) == set(_REPLACED_BY_0009)
    command.upgrade(cfg, "0009_expense_receipts")
    after, new = _schema(url), _replaced(url)
    for part in before:
        # 0009 grants no single column.
        assert (after[part] != before[part]) is (part != "column_grants"), part
    assert _outbox_privileges(url) == outbox  # 0009 gives the app nothing more there
    for name, (owner, config, source, acl) in new.items():
        old_owner, old_config, old_source, old_acl = replaced[name]
        assert (owner, config, acl) == (old_owner, old_config, old_acl), name
        assert owner == "opendong_owner"
        assert config == ["search_path=pg_catalog, public, pg_temp"], name
        assert source != old_source, name
    for _ in range(2):
        command.downgrade(cfg, "0008_expenses")
        assert _replaced(url) == replaced
        assert _outbox_privileges(url) == outbox
        assert _schema(url) == before
        command.upgrade(cfg, "0009_expense_receipts")
        assert _replaced(url) == new
        assert _outbox_privileges(url) == outbox
        assert _schema(url) == after
    command.upgrade(cfg, "head")


def test_auth_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)
    command.downgrade(cfg, "0001_base")
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (False, 0)
    assert asyncio.run(_probe_exists(db_env.admin_url)) is True  # 0001 is untouched
    command.upgrade(cfg, "head")
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)
