"""The host half of the chat module's seams (ADR-0010, "Module boundary"): identity over the
existing auth service and tenant sessions, and the rate limiter. The ``event`` adapter lives with
the events code (``app/events/chat_access.py``)."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from sqlalchemy import text

from app.auth.ratelimit import RateLimiter
from app.auth.service import AuthService
from app.chat.errors import ChatError, not_found
from app.chat.seams import ChatCaller
from app.db import tenant_session, user_session
from app.errors import ApiError, unauthenticated

_IS_MEMBER = text("SELECT app_is_group_member()")
_SESSION_ACTIVE = text(
    "SELECT 1 FROM sessions s JOIN users u ON u.id = s.user_id "
    "WHERE s.id = :sid AND s.revoked_at IS NULL AND u.deleted_at IS NULL"
)


class HostChatIdentity:
    def __init__(self, auth: AuthService) -> None:
        self.auth = auth

    async def authenticate(self, request: Request) -> ChatCaller:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise unauthenticated()
        ctx = await self.auth.authenticate(token.strip())
        request.state.user_id = ctx.user_id
        request.state.session_id = ctx.session_id
        return ChatCaller(ctx.user_id, ctx.session_id)

    async def session_active(self, caller: ChatCaller) -> bool:
        async with user_session(caller.user_id, sessionmaker=self.auth.sm) as s:
            return (
                await s.execute(_SESSION_ACTIVE, {"sid": caller.session_id})
            ).first() is not None

    @asynccontextmanager
    async def tenant_session(self, user_id: uuid.UUID, tenant_id: uuid.UUID) -> AsyncIterator[Any]:
        """The tenant is a group. A non-member (also of an unknown group) gets the 404 that every
        other refusal of visibility gets."""
        async with tenant_session(user_id, tenant_id, sessionmaker=self.auth.sm) as s:
            if not (await s.execute(_IS_MEMBER)).scalar_one():
                raise not_found()
            yield s

    def user_session(self, user_id: uuid.UUID):  # noqa: ANN201 - context manager
        return user_session(user_id, sessionmaker=self.auth.sm)


class ChatRateLimits:
    """The existing Redis limiter, with its refusals turned into the module's error type."""

    def __init__(self, limiter: RateLimiter) -> None:
        self.limiter = limiter

    async def hit(self, name: str, ident: str, limit: int, window: int) -> None:
        try:
            await self.limiter.hit(name, ident, limit, window)
        except ApiError as exc:
            raise ChatError(exc.status, exc.code, exc.headers) from None
