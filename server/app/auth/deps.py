"""FastAPI dependencies: the auth service and the authenticated caller."""

from fastapi import Request

from app.auth.clientip import client_ip
from app.auth.service import AuthContext, AuthService
from app.errors import unauthenticated


def auth_service(request: Request) -> AuthService:
    return request.app.state.auth


def request_ip(request: Request) -> str:
    auth = request.app.state.auth
    return client_ip(request, auth.trusted_proxy_hops, auth.client_ip_header)


async def current_auth(request: Request) -> AuthContext:
    """Verify the bearer JWT, then check in the database that the session is still active."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthenticated()
    ctx = await auth_service(request).authenticate(token.strip())
    request.state.user_id = ctx.user_id
    request.state.session_id = ctx.session_id
    return ctx
