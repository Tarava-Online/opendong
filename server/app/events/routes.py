"""/v1/groups/{group_id}/events endpoints.

``Member`` runs before the body is judged: a non-member always gets the same 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AfterValidator

from app.events.covers import EventCoverService
from app.events.schemas import (
    AttendeesReplaceIn,
    AttendeeUpdateIn,
    EventAttendeeOut,
    EventCreateIn,
    EventDetailOut,
    EventGuestOut,
    EventSummaryOut,
    EventUpdateIn,
    GuestCreateIn,
    GuestUpdateIn,
    OrganizerIn,
    Phase,
)
from app.events.service import EventService
from app.groups.routes import Member
from app.me.upload import UPLOAD_BODY, read_upload

router = APIRouter(prefix="/v1/groups/{group_id}/events", tags=["events"])


def event_service(request: Request) -> EventService:
    return request.app.state.events


Service = Annotated[EventService, Depends(event_service)]


def cover_service(request: Request) -> EventCoverService:
    return request.app.state.event_covers


Covers = Annotated[EventCoverService, Depends(cover_service)]


def _unique(values: list[str] | None) -> list[str] | None:
    if values is not None and len(set(values)) != len(values):
        raise ValueError("values must be unique")
    return values


Phases = Annotated[list[Phase] | None, Query(max_length=7), AfterValidator(_unique)]


@router.get("", operation_id="eventsList", response_model=list[EventSummaryOut])
async def events_list(
    response: Response,
    svc: Service,
    member: Member,
    phase: Phases = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> list[dict]:
    events, next_cursor = await svc.list_events(member, phase, limit, cursor)
    if next_cursor is not None:
        response.headers["Next-Cursor"] = next_cursor
    return events


@router.post("", operation_id="eventCreate", status_code=201, response_model=EventDetailOut)
async def event_create(body: EventCreateIn, svc: Service, member: Member) -> dict:
    return await svc.create_event(member, body)


@router.get("/{event_id}", operation_id="eventGet", response_model=EventDetailOut)
async def event_get(event_id: uuid.UUID, svc: Service, member: Member) -> dict:
    return await svc.get_event(member, event_id)


@router.patch("/{event_id}", operation_id="eventUpdate", response_model=EventDetailOut)
async def event_update(
    event_id: uuid.UUID, body: EventUpdateIn, svc: Service, member: Member
) -> dict:
    return await svc.update_event(member, event_id, body)


@router.delete("/{event_id}", operation_id="eventDelete", status_code=204)
async def event_delete(event_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.delete_event(member, event_id)
    return Response(status_code=204)


@router.put(
    "/{event_id}/cover",
    operation_id="eventCoverSet",
    response_model=EventDetailOut,
    openapi_extra=UPLOAD_BODY,
)
async def cover_set(request: Request, event_id: uuid.UUID, svc: Covers, member: Member) -> dict:
    # Rate limit and every check of the event before any of the body is read.
    await svc.check_upload(member, event_id)
    return await svc.put(member, event_id, await read_upload(request))


@router.delete("/{event_id}/cover", operation_id="eventCoverDelete", response_model=EventDetailOut)
async def cover_delete(event_id: uuid.UUID, svc: Covers, member: Member) -> dict:
    return await svc.remove(member, event_id)


@router.post("/{event_id}/publish", operation_id="eventPublish", response_model=EventDetailOut)
async def event_publish(event_id: uuid.UUID, svc: Service, member: Member) -> dict:
    return await svc.publish(member, event_id)


@router.post("/{event_id}/cancel", operation_id="eventCancel", response_model=EventDetailOut)
async def event_cancel(event_id: uuid.UUID, svc: Service, member: Member) -> dict:
    return await svc.cancel(member, event_id)


@router.post("/{event_id}/finalize", operation_id="eventFinalize", response_model=EventDetailOut)
async def event_finalize(event_id: uuid.UUID, svc: Service, member: Member) -> dict:
    return await svc.finalize(member, event_id)


@router.put("/{event_id}/organizer", operation_id="eventOrganizerTransfer", status_code=204)
async def event_organizer(
    event_id: uuid.UUID, body: OrganizerIn, svc: Service, member: Member
) -> Response:
    await svc.transfer_organizer(member, event_id, body.organizer_person_id)
    return Response(status_code=204)


@router.put(
    "/{event_id}/attendees", operation_id="eventAttendeesReplace", response_model=EventDetailOut
)
async def attendees_replace(
    event_id: uuid.UUID, body: AttendeesReplaceIn, svc: Service, member: Member
) -> dict:
    return await svc.replace_attendees(member, event_id, body.attendees)


@router.patch(
    "/{event_id}/attendees/{person_id}",
    operation_id="eventAttendeeUpdate",
    response_model=EventAttendeeOut,
)
async def attendee_update(
    event_id: uuid.UUID,
    person_id: uuid.UUID,
    body: AttendeeUpdateIn,
    svc: Service,
    member: Member,
) -> dict:
    return await svc.update_attendee(member, event_id, person_id, body)


@router.post(
    "/{event_id}/guests",
    operation_id="eventGuestCreate",
    status_code=201,
    response_model=EventGuestOut,
)
async def guest_create(
    event_id: uuid.UUID, body: GuestCreateIn, svc: Service, member: Member
) -> dict:
    return await svc.create_guest(member, event_id, body)


@router.patch(
    "/{event_id}/guests/{guest_id}",
    operation_id="eventGuestUpdate",
    response_model=EventGuestOut,
)
async def guest_update(
    event_id: uuid.UUID,
    guest_id: uuid.UUID,
    body: GuestUpdateIn,
    svc: Service,
    member: Member,
) -> dict:
    return await svc.update_guest(member, event_id, guest_id, body)


@router.delete("/{event_id}/guests/{guest_id}", operation_id="eventGuestDelete", status_code=204)
async def guest_delete(
    event_id: uuid.UUID, guest_id: uuid.UUID, svc: Service, member: Member
) -> Response:
    await svc.delete_guest(member, event_id, guest_id)
    return Response(status_code=204)
