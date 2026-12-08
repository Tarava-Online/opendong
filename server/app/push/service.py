"""The subscription of the caller's own session (ADR-0008, "API"). Every statement is one call
of a definer function in a transaction bound to the user. The endpoint and keys are stored and
never read back here."""

from typing import Any

from sqlalchemy import text

from app.auth.service import AuthContext, AuthService
from app.errors import ApiError, unauthenticated
from app.push.endpoint import PushOrigins
from app.push.schemas import PushSubscriptionIn

# (limit, window in seconds).
PUSH_SUBSCRIBE_PER_USER = (20, 3600)

_STATUS = text("SELECT push_status(:sid)")
_SUBSCRIBE = text("SELECT push_subscribe(:sid, :endpoint, :p256dh, :auth)")
_UNSUBSCRIBE = text("SELECT push_unsubscribe(:sid)")


class PushService:
    def __init__(self, auth: AuthService, origins: PushOrigins) -> None:
        self.auth = auth
        self.origins = origins

    async def status(self, ctx: AuthContext) -> dict[str, Any]:
        async with self.auth._user(ctx.user_id) as s:
            subscribed = (await s.execute(_STATUS, {"sid": ctx.session_id})).scalar_one()
        return {
            "enabled": self.origins.enabled,
            "subscribed": subscribed,
            "servers": list(self.origins.origins),
            "app_server": self.origins.app_origin,
        }

    async def subscribe(self, ctx: AuthContext, body: PushSubscriptionIn) -> None:
        await self.auth.limiter.hit(
            "push-subscribe:usr", str(ctx.user_id), *PUSH_SUBSCRIBE_PER_USER
        )
        if not self.origins.enabled:
            raise ApiError(409, "push_disabled")
        if not self.origins.allows(body.endpoint):
            raise ApiError(422, "invalid_push_endpoint")
        params = {
            "sid": ctx.session_id,
            "endpoint": body.endpoint,
            "p256dh": body.keys.p256dh,
            "auth": body.keys.auth,
        }
        async with self.auth._user(ctx.user_id) as s:
            stored = (await s.execute(_SUBSCRIBE, params)).scalar_one()
        if not stored:  # revoked since the request was authenticated
            raise unauthenticated()

    async def unsubscribe(self, ctx: AuthContext) -> None:
        async with self.auth._user(ctx.user_id) as s:
            await s.execute(_UNSUBSCRIBE, {"sid": ctx.session_id})
