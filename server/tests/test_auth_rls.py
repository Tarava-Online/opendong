"""RLS and SECURITY DEFINER functions of 0002_auth, checked as the non-owner app role."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import user_session
from tests.conftest import DbEnv, admin_query

Sm = async_sessionmaker[AsyncSession]
TABLES = ("users", "sessions", "refresh_tokens")


@pytest.fixture
async def two_users(db_env: DbEnv, app_sessionmaker: Sm) -> tuple[uuid.UUID, uuid.UUID]:
    """Two users with one session and one refresh token each (seeded as superuser)."""
    await admin_query(db_env.admin_url, "TRUNCATE refresh_tokens, sessions, users CASCADE")
    ids = []
    for i, phone in enumerate(("+989121111111", "+989122222222")):
        (uid,) = (
            await admin_query(
                db_env.admin_url,
                "INSERT INTO users (phone_e164, password_hash, display_name) "
                "VALUES (:p, 'h', :n) RETURNING id",
                p=phone,
                n=f"user{i}",
            )
        )[0]
        (sid,) = (
            await admin_query(
                db_env.admin_url,
                "INSERT INTO sessions (user_id, device_id, device_name, platform) "
                "VALUES (:u, gen_random_uuid(), 'd', 'android') RETURNING id",
                u=uid,
            )
        )[0]
        await admin_query(
            db_env.admin_url,
            "INSERT INTO refresh_tokens (session_id, user_id, token_hash, expires_at) "
            "VALUES (:s, :u, gen_random_uuid()::text::bytea, now() + interval '1 day')",
            s=sid,
            u=uid,
        )
        ids.append(uid)
    return ids[0], ids[1]


async def _counts(s: AsyncSession) -> dict[str, int]:
    return {
        t: (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one()  # noqa: S608
        for t in TABLES
    }


async def test_unset_user_sees_nothing(app_sessionmaker: Sm, two_users) -> None:
    async with app_sessionmaker() as s, s.begin():
        assert await _counts(s) == dict.fromkeys(TABLES, 0)


async def test_empty_user_setting_sees_nothing(app_sessionmaker: Sm, two_users) -> None:
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT set_config('app.user_id', '', true)"))
        assert await _counts(s) == dict.fromkeys(TABLES, 0)


async def test_user_sees_only_own_rows(app_sessionmaker: Sm, two_users) -> None:
    a, b = two_users
    async with user_session(a, sessionmaker=app_sessionmaker) as s:
        assert await _counts(s) == dict.fromkeys(TABLES, 1)
        owners = (await s.execute(text("SELECT id FROM users"))).scalars().all()
        assert owners == [a]
        for table in ("sessions", "refresh_tokens"):
            rows = (await s.execute(text(f"SELECT user_id FROM {table}"))).scalars().all()  # noqa: S608
            assert rows == [a]
        # Another user's row cannot be touched.
        upd = await s.execute(text("UPDATE users SET display_name = 'x' WHERE id = :b"), {"b": b})
        assert upd.rowcount == 0
        rev = await s.execute(
            text("UPDATE sessions SET revoked_at = now() WHERE user_id = :b"), {"b": b}
        )
        assert rev.rowcount == 0


async def test_cannot_insert_into_users_directly(app_sessionmaker: Sm, two_users) -> None:
    a, _ = two_users
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a, sessionmaker=app_sessionmaker) as s:
            await s.execute(
                text(
                    "INSERT INTO users (phone_e164, password_hash, display_name) "
                    "VALUES ('+989123333333', 'h', 'n')"
                )
            )


async def test_cannot_delete_users_or_insert_session_for_another_user(
    app_sessionmaker: Sm, two_users
) -> None:
    a, b = two_users
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a, sessionmaker=app_sessionmaker) as s:
            await s.execute(text("DELETE FROM users"))
    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(a, sessionmaker=app_sessionmaker) as s:
            await s.execute(
                text(
                    "INSERT INTO sessions (user_id, device_id, device_name, platform) "
                    "VALUES (:b, gen_random_uuid(), 'd', 'android')"
                ),
                {"b": b},
            )


async def test_tables_force_rls_and_are_owned_by_owner(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT relname, relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) "
        "FROM pg_class WHERE relname IN ('users', 'sessions', 'refresh_tokens') "
        "AND relkind = 'r' ORDER BY relname",
    )
    assert [r[0] for r in rows] == ["refresh_tokens", "sessions", "users"]
    for _, enabled, forced, owner in rows:
        assert enabled and forced and owner == "opendong_owner"


async def test_security_definer_functions(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "p.proacl IS NOT NULL, "
        "EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0), "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE') "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND p.proname LIKE 'auth\\_%' ORDER BY p.proname",
    )
    assert [r[0] for r in rows] == [
        "auth_login_lookup",
        "auth_recovery_lookup",
        "auth_refresh_lookup",
        "auth_signup",
    ]
    for name, secdef, config, owner, has_acl, public_execute, app_execute in rows:
        assert secdef, name
        assert config == ["search_path=pg_catalog, public, pg_temp"], name
        assert owner == "opendong_owner", name
        assert has_acl and not public_execute, name  # REVOKE ALL FROM PUBLIC took effect
        assert app_execute, name


async def test_auth_functions_work_for_app_role_without_user_context(
    app_sessionmaker: Sm, two_users
) -> None:
    async with app_sessionmaker() as s, s.begin():
        found = (
            (await s.execute(text("SELECT user_id FROM auth_login_lookup('+989121111111')")))
            .scalars()
            .all()
        )
        assert found == [two_users[0]]
        assert (
            await s.execute(text("SELECT count(*) FROM auth_login_lookup('+98900')"))
        ).scalar() == 0
        created = (
            await s.execute(text("SELECT auth_signup('+989121111111', 'h', 'dup')"))
        ).scalar_one()
        assert created is None  # taken number: ON CONFLICT DO NOTHING
        fresh = (
            await s.execute(text("SELECT auth_signup('+989124444444', 'h', 'new')"))
        ).scalar_one()
        assert isinstance(fresh, uuid.UUID)
        # Direct reads of the tables still show nothing without a user context.
        assert await _counts(s) == dict.fromkeys(TABLES, 0)


async def test_recovery_lookup_returns_only_verified_emails(
    db_env: DbEnv, app_sessionmaker: Sm, two_users
) -> None:
    a, b = two_users
    # A: unverified (only a pending address). B: verified.
    await admin_query(
        db_env.admin_url, "UPDATE users SET pending_email = 'a@example.org' WHERE id = :i", i=a
    )
    await admin_query(
        db_env.admin_url,
        "UPDATE users SET email = 'b@example.org', email_verified_at = now() WHERE id = :i",
        i=b,
    )
    async with app_sessionmaker() as s, s.begin():
        unverified = (
            await s.execute(text("SELECT * FROM auth_recovery_lookup('+989121111111')"))
        ).all()
        verified = (
            await s.execute(
                text("SELECT user_id, email FROM auth_recovery_lookup('+989122222222')")
            )
        ).all()
        assert unverified == []
        assert [tuple(r) for r in verified] == [(b, "b@example.org")]
        # Email set but never verified is not enough either.
    await admin_query(
        db_env.admin_url,
        "UPDATE users SET email = 'a@example.org', email_verified_at = NULL WHERE id = :i",
        i=a,
    )
    async with app_sessionmaker() as s, s.begin():
        assert (
            await s.execute(text("SELECT * FROM auth_recovery_lookup('+989121111111')"))
        ).all() == []
    # A deleted account with a verified email is not found either.
    await admin_query(db_env.admin_url, "UPDATE users SET deleted_at = now() WHERE id = :i", i=b)
    async with app_sessionmaker() as s, s.begin():
        assert (
            await s.execute(text("SELECT * FROM auth_recovery_lookup('+989122222222')"))
        ).all() == []


async def test_users_table_has_no_recovery_hash_column(db_env: DbEnv) -> None:
    cols = await admin_query(
        db_env.admin_url,
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'",
    )
    names = {c[0] for c in cols}
    assert "recovery_hash" not in names
    assert {"email", "email_verified_at", "pending_email"} <= names
