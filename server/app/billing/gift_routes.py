"""/v1/groups/{group_id}/gift endpoints (ADR-0011, "Gift codes").

``Member`` runs before the body is judged: a non-member always gets the same 404.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.auth.schemas import Strict
from app.billing.gifts import GiftService
from app.groups.routes import Ip, Member

router = APIRouter(prefix="/v1/groups/{group_id}/gift", tags=["billing"])


class GiftCodeIn(Strict):
    code: str = Field(min_length=1, max_length=64, repr=False)


class GroupGiftOut(BaseModel):
    active: bool
    valid_until: datetime
    photos_max: int
    photos_used: int
    bytes_max: int
    bytes_used: int


class GroupGiftStateOut(BaseModel):
    can_redeem: bool
    gift: GroupGiftOut | None


def gift_service(request: Request) -> GiftService:
    return request.app.state.gifts


Service = Annotated[GiftService, Depends(gift_service)]


@router.get("", operation_id="groupGift", response_model=GroupGiftStateOut)
async def group_gift(svc: Service, member: Member) -> dict:
    return await svc.state(member)


@router.post("", operation_id="groupGiftRedeem", status_code=201, response_model=GroupGiftStateOut)
async def group_gift_redeem(
    body: GiftCodeIn, response: Response, svc: Service, member: Member, ip: Ip
) -> dict:
    state, created = await svc.redeem(member, ip, body.code)
    if not created:
        response.status_code = 200
    return state
