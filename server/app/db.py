"""Async database access and the tenant (RLS) session helper."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool


def normalize_url(url: str) -> str:
    """Force the asyncpg driver so operators can supply a plain ``postgresql://`` URL."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    return url


def make_engine(url: str, *, pooled: bool = True) -> AsyncEngine:
    target = normalize_url(url)
    # hide_parameters: a database error that gets logged must not carry names or phone numbers.
    options = {"connect_args": {"timeout": 5}, "hide_parameters": True}
    if pooled:
        return create_async_engine(target, pool_pre_ping=True, **options)
    return create_async_engine(target, poolclass=NullPool, **options)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


_SET_TENANT = text(
    "SELECT set_config('app.user_id', :uid, true), set_config('app.group_id', :gid, true)"
)


@asynccontextmanager
async def tenant_session(
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Open a session whose single transaction is bound to one user and group.

    ``set_config(..., true)`` is transaction-local (same as ``SET LOCAL``) and takes bound
    parameters, so the values never touch SQL text. The transaction commits on a clean exit
    and rolls back on an exception; the settings vanish with it.
    """
    async with sessionmaker() as session, session.begin():
        await session.execute(_SET_TENANT, {"uid": str(user_id), "gid": str(group_id)})
        yield session


_SET_GROUP = text("SELECT set_config('app.group_id', :gid, true)")


async def bind_group(session: AsyncSession, group_id: uuid.UUID | None) -> None:
    """Move the open transaction of a user session to one group (``None``: to no group).

    For work that spans the caller's own groups in one transaction (the group list, leaving
    every group when the account is deleted). Same rule as ``tenant_session``: only ids the
    caller is already authorised for, e.g. from ``my_group_memberships()``.
    """
    await session.execute(_SET_GROUP, {"gid": "" if group_id is None else str(group_id)})


_SET_USER = text("SELECT set_config('app.user_id', :uid, true)")


@asynccontextmanager
async def user_session(
    user_id: uuid.UUID,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Open a session whose single transaction is bound to one user (``app.user_id`` only).

    Same pattern as ``tenant_session``: ``set_config(..., true)`` is transaction-local and takes
    a bound parameter. Use it only with a user id that was already authenticated (a verified
    access token) or looked up by one of the ``auth_*`` SECURITY DEFINER functions.
    """
    async with sessionmaker() as session, session.begin():
        await session.execute(_SET_USER, {"uid": str(user_id)})
        yield session
