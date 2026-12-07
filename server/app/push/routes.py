"""/v1/me/push endpoints (ADR-0008). All act on the caller's own session only."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.auth.deps import current_auth
from app.auth.service import AuthContext
from app.push.schemas import PushStatusOut, PushSubscriptionIn
from app.push.service import PushService

router = APIRouter(prefix="/v1/me/push", tags=["me"])


def push_service(request: Request) -> PushService:
    return request.app.state.push


Push = Annotated[PushService, Depends(push_service)]
Auth = Annotated[AuthContext, Depends(current_auth)]


@router.get(
    "", operation_id="mePushGet", response_model=PushStatusOut, response_model_exclude_none=True
)
async def push_get(svc: Push, ctx: Auth) -> dict:
    return await svc.status(ctx)


@router.put("/subscription", operation_id="mePushSubscribe", status_code=204)
async def push_subscribe(body: PushSubscriptionIn, svc: Push, ctx: Auth) -> Response:
    await svc.subscribe(ctx, body)
    return Response(status_code=204)


@router.delete("/subscription", operation_id="mePushUnsubscribe", status_code=204)
async def push_unsubscribe(svc: Push, ctx: Auth) -> Response:
    await svc.unsubscribe(ctx)
    return Response(status_code=204)
