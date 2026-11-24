"""/v1/me/* endpoints (profile edit, avatar, export and deletion come in later tasks)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from app.auth.deps import auth_service, current_auth
from app.auth.schemas import (
    EmailCodeIn,
    EmailSetIn,
    MeOut,
    PasswordChangeIn,
    SessionOut,
)
from app.auth.service import AuthContext, AuthService

router = APIRouter(prefix="/v1/me", tags=["me"])
Service = Annotated[AuthService, Depends(auth_service)]
Auth = Annotated[AuthContext, Depends(current_auth)]


@router.get("", operation_id="meGet", response_model=MeOut)
async def me_get(svc: Service, ctx: Auth) -> dict:
    return await svc.me(ctx)


@router.post("/password", operation_id="mePasswordChange", status_code=204)
async def password_change(body: PasswordChangeIn, svc: Service, ctx: Auth) -> Response:
    await svc.change_password(ctx, body)
    return Response(status_code=204)


@router.put("/email", operation_id="meEmailSet", status_code=202, response_model=MeOut)
async def email_set(body: EmailSetIn, svc: Service, ctx: Auth, background: BackgroundTasks) -> dict:
    return await svc.set_email(ctx, body, background)


@router.post("/email/verify", operation_id="meEmailVerify", response_model=MeOut)
async def email_verify(
    body: EmailCodeIn, svc: Service, ctx: Auth, background: BackgroundTasks
) -> dict:
    return await svc.verify_email(ctx, body, background)


@router.get("/sessions", operation_id="meSessionsList", response_model=list[SessionOut])
async def sessions_list(svc: Service, ctx: Auth) -> list[dict]:
    return await svc.list_sessions(ctx)


@router.post("/sessions/revoke-others", operation_id="meSessionsRevokeOthers", status_code=204)
async def sessions_revoke_others(svc: Service, ctx: Auth) -> Response:
    await svc.revoke_other_sessions(ctx)
    return Response(status_code=204)


@router.delete("/sessions/{session_id}", operation_id="meSessionRevoke", status_code=204)
async def session_revoke(session_id: uuid.UUID, svc: Service, ctx: Auth) -> Response:
    await svc.revoke_session(ctx, session_id)
    return Response(status_code=204)
