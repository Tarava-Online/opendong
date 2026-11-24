"""/v1/auth/* endpoints."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from app.auth.deps import auth_service, current_auth, request_ip
from app.auth.schemas import (
    LoginIn,
    LoginOut,
    RecoverIn,
    RecoverRequestIn,
    RefreshIn,
    RefreshOut,
    SignupIn,
)
from app.auth.service import AuthContext, AuthService

router = APIRouter(prefix="/v1/auth", tags=["auth"])
Service = Annotated[AuthService, Depends(auth_service)]
Ip = Annotated[str, Depends(request_ip)]


@router.post("/signup", operation_id="authSignup", status_code=201, response_model=LoginOut)
async def signup(body: SignupIn, svc: Service, ip: Ip) -> dict:
    return await svc.signup(ip, body)


@router.post("/login", operation_id="authLogin", response_model=LoginOut)
async def login(body: LoginIn, svc: Service, ip: Ip) -> dict:
    return await svc.login(ip, body)


@router.post("/refresh", operation_id="authRefresh", response_model=RefreshOut)
async def refresh(body: RefreshIn, svc: Service, ip: Ip) -> dict:
    return await svc.refresh(ip, body)


@router.post("/recover/request", operation_id="authRecoverRequest", status_code=202)
async def recover_request(
    body: RecoverRequestIn, svc: Service, ip: Ip, background: BackgroundTasks
) -> Response:
    await svc.recover_request(ip, body, background)
    return Response(status_code=202)


@router.post("/recover", operation_id="authRecover", response_model=LoginOut)
async def recover(body: RecoverIn, svc: Service, ip: Ip, background: BackgroundTasks) -> dict:
    return await svc.recover(ip, body, background)


@router.post("/logout", operation_id="authLogout", status_code=204)
async def logout(svc: Service, ctx: Annotated[AuthContext, Depends(current_auth)]) -> Response:
    await svc.logout(ctx)
    return Response(status_code=204)
