"""Test setup: throwaway Postgres, the two roles, migrations run as the owner role."""

import asyncio
import os
import secrets
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import make_engine, make_sessionmaker

SERVER_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class DbEnv:
    admin_url: str
    owner_url: str
    app_url: str


def _url_for(base: str, user: str, password: str | None = None) -> str:
    url = make_url(base).set(username=user)
    if password is not None:
        url = url.set(password=password)
    return url.render_as_string(hide_password=False)


async def _admin_run(admin_url: str, statements: list[str]) -> None:
    engine = make_engine(admin_url, pooled=False)
    try:
        async with engine.begin() as conn:
            for statement in statements:
                await conn.execute(text(statement))
    finally:
        await engine.dispose()


async def _setup_roles(admin_url: str, owner_pw: str, app_pw: str) -> None:
    engine = make_engine(admin_url, pooled=False)
    try:
        async with engine.begin() as conn:
            existing = {r[0] for r in await conn.execute(text("SELECT rolname FROM pg_roles"))}
            if "opendong_owner" not in existing:
                await conn.execute(text("CREATE ROLE opendong_owner LOGIN"))
            if "opendong_app" not in existing:
                await conn.execute(text("CREATE ROLE opendong_app LOGIN"))
            for role, password in (("opendong_owner", owner_pw), ("opendong_app", app_pw)):
                # format() quotes the literal server-side; DDL cannot take bind parameters.
                ddl = await conn.execute(
                    text(
                        "SELECT format('ALTER ROLE %I PASSWORD %L NOSUPERUSER NOBYPASSRLS "
                        "NOCREATEDB NOCREATEROLE', cast(:role AS text), cast(:pw AS text))"
                    ),
                    {"role": role, "pw": password},
                )
                await conn.execute(text(ddl.scalar_one()))
    finally:
        await engine.dispose()


RESET_STATEMENTS = [
    "DROP TABLE IF EXISTS rls_probe",
    "DROP FUNCTION IF EXISTS app_current_group_id()",
    "DROP FUNCTION IF EXISTS app_current_user_id()",
    "DROP TABLE IF EXISTS alembic_version",
    "GRANT USAGE, CREATE ON SCHEMA public TO opendong_owner",
    "GRANT USAGE ON SCHEMA public TO opendong_app",
]


def alembic_config(owner_url: str) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    cfg.attributes["url"] = owner_url
    return cfg


LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def destructive_guard_error(url: str, allow_destructive: bool) -> str | None:
    """Return why the tests must not run against this database, or None when it is safe.

    The test setup resets role passwords and drops objects, so it only runs against a loopback
    (or unix-socket) database whose name ends in ``_test``, unless explicitly overridden.
    Never put the password in the message.
    """
    if allow_destructive:
        return None
    parsed = make_url(url)
    host = parsed.host or str(parsed.query.get("host", ""))
    database = parsed.database or ""
    problems = []
    if not (host == "" or host.startswith("/") or host in LOOPBACK_HOSTS):
        problems.append(f"host {host!r} is not loopback or a unix socket")
    if not database.endswith("_test"):
        problems.append(f"database name {database!r} does not end with '_test'")
    if not problems:
        return None
    return (
        "Refusing to run destructive test setup: "
        + "; ".join(problems)
        + ". Use a disposable local database, or set OPENDONG_TEST_ALLOW_DESTRUCTIVE=1 "
        "(for CI service containers only)."
    )


@pytest.fixture(scope="session")
def db_env() -> DbEnv:
    admin_url = os.environ.get("OPENDONG_TEST_DATABASE_URL")
    if not admin_url:
        pytest.fail("OPENDONG_TEST_DATABASE_URL must point to a disposable test database")
    refusal = destructive_guard_error(
        admin_url, os.environ.get("OPENDONG_TEST_ALLOW_DESTRUCTIVE") == "1"
    )
    if refusal:
        pytest.exit(refusal, returncode=2)
    owner_pw, app_pw = secrets.token_hex(16), secrets.token_hex(16)
    asyncio.run(_setup_roles(admin_url, owner_pw, app_pw))
    asyncio.run(_admin_run(admin_url, RESET_STATEMENTS))
    env = DbEnv(
        admin_url=admin_url,
        owner_url=_url_for(admin_url, "opendong_owner", owner_pw),
        app_url=_url_for(admin_url, "opendong_app", app_pw),
    )
    command.upgrade(alembic_config(env.owner_url), "head")
    return env


@pytest.fixture
async def app_sessionmaker(db_env: DbEnv) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions that connect as the non-owner application role."""
    await _admin_run(db_env.admin_url, ["DELETE FROM rls_probe"])
    engine = make_engine(db_env.app_url, pooled=False)
    try:
        yield make_sessionmaker(engine)
    finally:
        await engine.dispose()


@pytest.fixture
def ids() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """(user, group A, group B)."""
    return uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
