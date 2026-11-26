import asyncio

from alembic import command
from sqlalchemy import text

from app.db import make_engine
from tests.conftest import DbEnv, admin_query, alembic_config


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
    command.upgrade(cfg, "head")
    assert function() == new


def test_auth_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)
    command.downgrade(cfg, "0001_base")
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (False, 0)
    assert asyncio.run(_probe_exists(db_env.admin_url)) is True  # 0001 is untouched
    command.upgrade(cfg, "head")
    assert asyncio.run(_auth_objects(db_env.admin_url)) == (True, 4)
