"""/v1/me/* endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response

from app.auth.deps import auth_service, current_auth
from app.auth.schemas import (
    EmailCodeIn,
    EmailSetIn,
    MeOut,
    PasswordChangeIn,
    SessionOut,
)
from app.auth.service import AuthContext, AuthService
from app.me.profile import ProfileService
from app.me.schemas import AccountDeleteIn, AdultConfirmIn, ExportOut, MeUpdateIn
from app.me.upload import UPLOAD_BODY, read_upload

router = APIRouter(prefix="/v1/me", tags=["me"])
Service = Annotated[AuthService, Depends(auth_service)]
Auth = Annotated[AuthContext, Depends(current_auth)]


def profile_service(request: Request) -> ProfileService:
    return request.app.state.profile


Profile = Annotated[ProfileService, Depends(profile_service)]


@router.get("", operation_id="meGet", response_model=MeOut)
async def me_get(svc: Service, ctx: Auth) -> dict:
    return await svc.me(ctx)


@router.patch("", operation_id="meUpdate", response_model=MeOut)
async def me_update(body: MeUpdateIn, svc: Profile, ctx: Auth) -> dict:
    return await svc.update(ctx, body)


@router.put("/avatar", operation_id="meAvatarPut", response_model=MeOut, openapi_extra=UPLOAD_BODY)
async def avatar_put(request: Request, svc: Profile, ctx: Auth) -> dict:
    await svc.check_upload_rate(ctx)  # before any of the body is read
    return await svc.put_avatar(ctx, await read_upload(request))


@router.delete("/avatar", operation_id="meAvatarDelete", status_code=204)
async def avatar_delete(svc: Profile, ctx: Auth) -> Response:
    await svc.delete_avatar(ctx)
    return Response(status_code=204)


@router.post("/adult-confirmation", operation_id="meAdultConfirm", response_model=MeOut)
async def adult_confirm(_body: AdultConfirmIn, svc: Profile, ctx: Auth) -> dict:
    return await svc.set_adult(ctx, True)


@router.delete("/adult-confirmation", operation_id="meAdultWithdraw", response_model=MeOut)
async def adult_withdraw(svc: Profile, ctx: Auth) -> dict:
    return await svc.set_adult(ctx, False)


@router.get("/export", operation_id="meExport", response_model=ExportOut)
async def export(response: Response, svc: Profile, ctx: Auth) -> dict:
    document = await svc.export(ctx)
    response.headers["Content-Disposition"] = 'attachment; filename="opendong-export.json"'
    return document


@router.post("/delete", operation_id="meDelete", status_code=204)
async def account_delete(body: AccountDeleteIn, svc: Profile, ctx: Auth) -> Response:
    await svc.delete_account(ctx, body)
    return Response(status_code=204)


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
