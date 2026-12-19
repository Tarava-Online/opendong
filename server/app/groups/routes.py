"""/v1/groups/*, /v1/invites/* and /v1/me/invites/* endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.auth.deps import current_auth, request_ip
from app.auth.service import AuthContext
from app.groups.schemas import (
    BearerRequestsOut,
    DependentCreateIn,
    GroupCreateIn,
    GroupOut,
    GroupUpdateIn,
    InviteCodeIn,
    InviteCreatedOut,
    InviteCreateIn,
    InviteOut,
    InvitePreviewOut,
    PersonOut,
    PersonUpdateIn,
    PhoneInviteIn,
    PhoneInviteOut,
)
from app.groups.service import GroupService, Membership

router = APIRouter(prefix="/v1", tags=["groups"])


def group_service(request: Request) -> GroupService:
    return request.app.state.groups


Service = Annotated[GroupService, Depends(group_service)]
Auth = Annotated[AuthContext, Depends(current_auth)]
Ip = Annotated[str, Depends(request_ip)]


async def group_membership(group_id: uuid.UUID, svc: Service, ctx: Auth) -> Membership:
    """Runs before the body is judged: a non-member always gets the same 404."""
    return await svc.membership(ctx, group_id)


Member = Annotated[Membership, Depends(group_membership)]


# ---------------------------------------------------------------- invitee
@router.get("/me/invites", operation_id="meInvitesList", response_model=list[PhoneInviteOut])
async def my_invites(svc: Service, ctx: Auth) -> list[dict]:
    return await svc.my_invites(ctx)


@router.post(
    "/me/invites/{invite_id}/accept", operation_id="meInviteAccept", response_model=GroupOut
)
async def my_invite_accept(invite_id: uuid.UUID, svc: Service, ctx: Auth) -> dict:
    return await svc.accept_invite(ctx, invite_id)


@router.post("/me/invites/{invite_id}/decline", operation_id="meInviteDecline", status_code=204)
async def my_invite_decline(invite_id: uuid.UUID, svc: Service, ctx: Auth) -> Response:
    await svc.decline_invite(ctx, invite_id)
    return Response(status_code=204)


@router.post("/invites/preview", operation_id="inviteCodePreview", response_model=InvitePreviewOut)
async def invite_preview(body: InviteCodeIn, svc: Service, ctx: Auth, ip: Ip) -> dict:
    return await svc.preview_code(ctx, ip, body.code)


@router.post("/invites/accept", operation_id="inviteCodeAccept", response_model=GroupOut)
async def invite_accept(body: InviteCodeIn, svc: Service, ctx: Auth, ip: Ip) -> dict:
    return await svc.accept_code(ctx, ip, body.code)


# ---------------------------------------------------------------- groups
@router.get("/groups", operation_id="groupsList", response_model=list[GroupOut])
async def groups_list(svc: Service, ctx: Auth) -> list[dict]:
    return await svc.list_groups(ctx)


@router.post("/groups", operation_id="groupCreate", status_code=201, response_model=GroupOut)
async def group_create(body: GroupCreateIn, svc: Service, ctx: Auth) -> dict:
    return await svc.create_group(ctx, body)


@router.get("/groups/{group_id}", operation_id="groupGet", response_model=GroupOut)
async def group_get(svc: Service, member: Member) -> dict:
    return await svc.get_group(member)


@router.patch("/groups/{group_id}", operation_id="groupUpdate", response_model=GroupOut)
async def group_update(body: GroupUpdateIn, svc: Service, member: Member) -> dict:
    return await svc.update_group(member, body)


@router.post("/groups/{group_id}/leave", operation_id="groupLeave", status_code=204)
async def group_leave(svc: Service, member: Member) -> Response:
    await svc.leave(member)
    return Response(status_code=204)


# ---------------------------------------------------------------- people
@router.get(
    "/groups/{group_id}/people", operation_id="groupPeopleList", response_model=list[PersonOut]
)
async def people_list(svc: Service, member: Member) -> list[dict]:
    return await svc.list_people(member)


@router.post(
    "/groups/{group_id}/dependents",
    operation_id="groupDependentCreate",
    status_code=201,
    response_model=PersonOut,
)
async def dependent_create(body: DependentCreateIn, svc: Service, member: Member) -> dict:
    return await svc.create_dependent(member, body)


@router.patch(
    "/groups/{group_id}/people/{person_id}",
    operation_id="groupPersonUpdate",
    response_model=PersonOut,
)
async def person_update(
    person_id: uuid.UUID, body: PersonUpdateIn, svc: Service, member: Member
) -> dict:
    return await svc.update_person(member, person_id, body)


@router.delete(
    "/groups/{group_id}/people/{person_id}", operation_id="groupPersonRemove", status_code=204
)
async def person_remove(person_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.remove_person(member, person_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- payer and guardian requests
@router.get(
    "/groups/{group_id}/bearer-requests",
    operation_id="groupBearerRequestsList",
    response_model=BearerRequestsOut,
)
async def bearer_requests_list(svc: Service, member: Member) -> dict:
    return await svc.list_bearer_requests(member)


@router.post(
    "/groups/{group_id}/bearer-requests/{request_id}/accept",
    operation_id="groupBearerRequestAccept",
    status_code=204,
)
async def bearer_request_accept(request_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.answer_bearer_request(member, request_id, "accept")
    return Response(status_code=204)


@router.post(
    "/groups/{group_id}/bearer-requests/{request_id}/decline",
    operation_id="groupBearerRequestDecline",
    status_code=204,
)
async def bearer_request_decline(request_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.answer_bearer_request(member, request_id, "decline")
    return Response(status_code=204)


@router.delete(
    "/groups/{group_id}/bearer-requests/{request_id}",
    operation_id="groupBearerRequestCancel",
    status_code=204,
)
async def bearer_request_cancel(request_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.answer_bearer_request(member, request_id, "cancel")
    return Response(status_code=204)


# ---------------------------------------------------------------- invites (admins)
@router.get(
    "/groups/{group_id}/invites", operation_id="groupInvitesList", response_model=list[InviteOut]
)
async def invites_list(svc: Service, member: Member) -> list[dict]:
    return await svc.list_invites(member)


@router.post(
    "/groups/{group_id}/invites",
    operation_id="groupInviteCreate",
    status_code=201,
    response_model=InviteCreatedOut,
)
async def invite_create(body: InviteCreateIn, svc: Service, member: Member) -> dict:
    return await svc.create_invite(member, body.max_uses)


@router.delete(
    "/groups/{group_id}/invites/{invite_id}", operation_id="groupInviteRevoke", status_code=204
)
async def invite_revoke(invite_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.revoke_invite(member, invite_id)
    return Response(status_code=204)


@router.post(
    "/groups/{group_id}/phone-invites", operation_id="groupPhoneInviteCreate", status_code=202
)
async def phone_invite_create(body: PhoneInviteIn, svc: Service, member: Member) -> Response:
    await svc.create_phone_invite(member, body.phone)
    return Response(status_code=202)
