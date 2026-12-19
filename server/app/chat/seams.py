"""What the chat module expects from its host (ADR-0010, "Module boundary").

The host passes implementations at construction. ``session`` is a database session that
``ChatIdentity.tenant_session`` already bound to a user and a tenant.
"""

import uuid
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi import Request


@dataclass(frozen=True)
class ChatCaller:
    user_id: uuid.UUID
    session_id: uuid.UUID


class ChatAccess(Protocol):
    """The three questions of one kind of conversation. The database functions enforce the same
    rules on their own; these answers give the clean errors."""

    kind: str

    async def can_read(self, session: Any, subject_id: uuid.UUID) -> bool: ...

    async def can_post(self, session: Any, subject_id: uuid.UUID) -> bool: ...

    async def can_moderate(self, session: Any, subject_id: uuid.UUID) -> bool: ...

    async def before_post(self, session: Any, subject_id: uuid.UUID) -> None:
        """Called in the transaction of a send, before the database function that checks the
        posting right. The host may store a state that the right depends on (the event kind
        stores the chat unlock). It must not decide anything: the database function does."""
        ...

    async def after_post(self, session: Any, subject_id: uuid.UUID, message_id: uuid.UUID) -> None:
        """Called in the transaction of a send that stored a new message, not for a replay. The
        host may queue what follows from it (the event kind queues push notices). It must not
        make the send fail."""
        ...


class ChatIdentity(Protocol):
    async def authenticate(self, request: Request) -> ChatCaller:
        """Verify the bearer token (401 otherwise) and that the session is live."""
        ...

    async def session_active(self, caller: ChatCaller) -> bool:
        """The session is not revoked and the user is not deleted."""
        ...

    def tenant_session(
        self, user_id: uuid.UUID, tenant_id: uuid.UUID
    ) -> AbstractAsyncContextManager[Any]:
        """One transaction bound to the user and the tenant; ``ChatError`` 404 for a
        non-member. Commits on a clean exit."""
        ...

    def user_session(self, user_id: uuid.UUID) -> AbstractAsyncContextManager[Any]:
        """One transaction bound to the user only (for the caller's own export)."""
        ...


class RateLimits(Protocol):
    async def hit(self, name: str, ident: str, limit: int, window: int) -> None:
        """Count one request; raise ``ChatError`` 429 (with Retry-After) over the limit, 503
        when the store is down."""
        ...
