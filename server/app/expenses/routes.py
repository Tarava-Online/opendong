"""/v1/groups/{group_id}/events/{event_id}/expenses endpoints, receipts included.

``Member`` runs before the body is judged: a non-member always gets the same 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Request, Response

from app.expenses.schemas import (
    MAX_VERSION,
    ExpenseCreateIn,
    ExpenseListOut,
    ExpenseOut,
    ExpenseUpdateIn,
    RevisionOut,
)
from app.expenses.service import ExpenseService
from app.groups.routes import Member
from app.me.upload import UPLOAD_BODY, read_upload

router = APIRouter(prefix="/v1/groups/{group_id}/events/{event_id}/expenses", tags=["expenses"])


def expense_service(request: Request) -> ExpenseService:
    return request.app.state.expenses


Service = Annotated[ExpenseService, Depends(expense_service)]


@router.get("", operation_id="expensesList", response_model=ExpenseListOut)
async def expenses_list(
    event_id: uuid.UUID, svc: Service, member: Member, include_deleted: bool = False
) -> dict:
    return await svc.list_expenses(member, event_id, include_deleted)


@router.post("", operation_id="expenseCreate", status_code=201, response_model=ExpenseOut)
async def expense_create(
    event_id: uuid.UUID,
    body: Annotated[ExpenseCreateIn, Body()],
    response: Response,
    svc: Service,
    member: Member,
) -> dict:
    expense, created = await svc.create_expense(member, event_id, body)
    if not created:
        response.status_code = 200
    return expense


@router.get("/{expense_id}", operation_id="expenseGet", response_model=ExpenseOut)
async def expense_get(
    event_id: uuid.UUID, expense_id: uuid.UUID, svc: Service, member: Member
) -> dict:
    return await svc.get_expense(member, event_id, expense_id)


@router.put("/{expense_id}", operation_id="expenseUpdate", response_model=ExpenseOut)
async def expense_update(
    event_id: uuid.UUID,
    expense_id: uuid.UUID,
    body: Annotated[ExpenseUpdateIn, Body()],
    svc: Service,
    member: Member,
) -> dict:
    return await svc.update_expense(member, event_id, expense_id, body)


@router.delete("/{expense_id}", operation_id="expenseDelete", status_code=204)
async def expense_delete(
    event_id: uuid.UUID,
    expense_id: uuid.UUID,
    svc: Service,
    member: Member,
    version: Annotated[int, Query(ge=1, le=MAX_VERSION)],
) -> Response:
    await svc.delete_expense(member, event_id, expense_id, version)
    return Response(status_code=204)


@router.post(
    "/{expense_id}/receipts",
    operation_id="expenseReceiptCreate",
    status_code=201,
    response_model=ExpenseOut,
    openapi_extra=UPLOAD_BODY,
)
async def receipt_create(
    request: Request,
    event_id: uuid.UUID,
    expense_id: uuid.UUID,
    svc: Service,
    member: Member,
    line_id: uuid.UUID | None = None,
) -> dict:
    # Rate limit and every check of the expense before any of the body is read.
    await svc.check_receipt_upload(member, event_id, expense_id, line_id)
    return await svc.add_receipt(member, event_id, expense_id, line_id, await read_upload(request))


@router.delete(
    "/{expense_id}/receipts/{receipt_id}",
    operation_id="expenseReceiptDelete",
    response_model=ExpenseOut,
)
async def receipt_delete(
    event_id: uuid.UUID,
    expense_id: uuid.UUID,
    receipt_id: uuid.UUID,
    svc: Service,
    member: Member,
) -> dict:
    return await svc.delete_receipt(member, event_id, expense_id, receipt_id)


@router.get(
    "/{expense_id}/history", operation_id="expenseHistory", response_model=list[RevisionOut]
)
async def expense_history(
    event_id: uuid.UUID,
    expense_id: uuid.UUID,
    response: Response,
    svc: Service,
    member: Member,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> list[dict]:
    page, next_cursor = await svc.history(member, event_id, expense_id, limit, cursor)
    if next_cursor is not None:
        response.headers["Next-Cursor"] = next_cursor
    return page
