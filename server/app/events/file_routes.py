"""/v1/groups/{group_id}/events/{event_id}/files endpoints (ADR-0009).

``Member`` runs before the body is judged: a non-member always gets the same 404.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel

from app.events.files import EventFileService, receive
from app.groups.routes import Ip, Member
from app.me.upload import UPLOAD_BODY

router = APIRouter(prefix="/v1/groups/{group_id}/events/{event_id}/files", tags=["files"])

FileKind = Literal["photo", "music", "file"]


class EventFileOut(BaseModel):
    id: uuid.UUID
    kind: FileKind
    name: str
    content_type: str
    byte_size: int
    uploaded_by_person_id: uuid.UUID
    uploaded_by_display_name: str | None
    created_at: datetime
    preview: str | None
    can_delete: bool


class EventFileListOut(BaseModel):
    can_upload: bool
    upload_block: Literal["not_paid"] | None
    gift_only: bool
    used_bytes: int
    quota_bytes: int
    files: list[EventFileOut]


class EventFileDownloadOut(BaseModel):
    url: str
    expires_in: int
    name: str
    content_type: str
    byte_size: int


def file_service(request: Request) -> EventFileService:
    return request.app.state.event_files


Service = Annotated[EventFileService, Depends(file_service)]


@router.get("", operation_id="eventFilesList", response_model=EventFileListOut)
async def files_list(
    event_id: uuid.UUID,
    response: Response,
    svc: Service,
    member: Member,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> dict:
    page, next_cursor = await svc.list_files(member, event_id, limit, cursor)
    if next_cursor is not None:
        response.headers["Next-Cursor"] = next_cursor
    return page


@router.post(
    "",
    operation_id="eventFileCreate",
    status_code=201,
    response_model=EventFileOut,
    openapi_extra=UPLOAD_BODY,
)
async def file_create(
    request: Request,
    response: Response,
    event_id: uuid.UUID,
    upload_id: uuid.UUID,
    svc: Service,
    member: Member,
    ip: Ip,
) -> dict:
    # In this order: the rate limit, a slot, every check that needs no body, then the body.
    await svc.check_upload_rate(member)
    with svc.slots.take(member.user_id, ip):
        declared = request.headers.get("content-length", "")
        await svc.check_upload(
            member, event_id, upload_id, int(declared) if declared.isdecimal() else 0
        )
        file, created = await svc.add(member, event_id, upload_id, await receive(request))
    if not created:
        response.status_code = 200
    return file


@router.delete("/{file_id}", operation_id="eventFileDelete", status_code=204)
async def file_delete(
    event_id: uuid.UUID, file_id: uuid.UUID, svc: Service, member: Member
) -> Response:
    await svc.remove(member, event_id, file_id)
    return Response(status_code=204)


@router.get(
    "/{file_id}/download", operation_id="eventFileDownload", response_model=EventFileDownloadOut
)
async def file_download(
    event_id: uuid.UUID, file_id: uuid.UUID, svc: Service, member: Member
) -> dict:
    return await svc.download(member, event_id, file_id)
