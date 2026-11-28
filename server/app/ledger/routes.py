"""The ledger operations: the dong of an event, reopen, guest dues and the own ledger.

``Member`` runs first: a non-member always gets the same 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.events.routes import Service as Events
from app.events.schemas import EventDetailOut
from app.groups.routes import Member
from app.ledger.schemas import EventDongOut, GuestDueOut, MyBalanceOut, MyLedgerLineOut
from app.ledger.service import LedgerService

router = APIRouter(prefix="/v1/groups/{group_id}", tags=["ledger"])


def ledger_service(request: Request) -> LedgerService:
    return request.app.state.ledger


Ledger = Annotated[LedgerService, Depends(ledger_service)]


@router.get("/events/{event_id}/dong", operation_id="eventDong", response_model=EventDongOut)
async def event_dong(event_id: uuid.UUID, svc: Events, member: Member) -> dict:
    return await svc.dong(member, event_id)


@router.post("/events/{event_id}/reopen", operation_id="eventReopen", response_model=EventDetailOut)
async def event_reopen(event_id: uuid.UUID, svc: Events, member: Member) -> dict | Response:
    reopened = await svc.reopen(member, event_id)
    # As for an organizer transfer (ADR-0005): done, but the caller no longer sees the event.
    return Response(status_code=204) if reopened is None else reopened


@router.put(
    "/events/{event_id}/guest-dues/{due_id}/received",
    operation_id="guestDueMarkReceived",
    response_model=GuestDueOut,
)
async def due_mark(event_id: uuid.UUID, due_id: uuid.UUID, svc: Events, member: Member) -> dict:
    return await svc.mark_guest_due(member, event_id, due_id, received=True)


@router.delete(
    "/events/{event_id}/guest-dues/{due_id}/received",
    operation_id="guestDueUnmarkReceived",
    response_model=GuestDueOut,
)
async def due_unmark(event_id: uuid.UUID, due_id: uuid.UUID, svc: Events, member: Member) -> dict:
    return await svc.mark_guest_due(member, event_id, due_id, received=False)


@router.get("/ledger/me", operation_id="ledgerMine", response_model=MyBalanceOut)
async def ledger_mine(svc: Ledger, member: Member) -> dict:
    return await svc.my_balance(member)


@router.get(
    "/ledger/me/entries", operation_id="ledgerMyEntries", response_model=list[MyLedgerLineOut]
)
async def ledger_my_entries(
    response: Response,
    svc: Ledger,
    member: Member,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> list[dict]:
    lines, next_cursor = await svc.my_entries(member, limit, cursor)
    if next_cursor is not None:
        response.headers["Next-Cursor"] = next_cursor
    return lines
