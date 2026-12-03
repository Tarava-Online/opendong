"""The ledger operations: the dong of an event, reopen, guest dues, the own ledger, the fund,
the transfers and the personal debts.

``Member`` runs first: a non-member always gets the same 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Request, Response

from app.events.routes import Service as Events
from app.events.schemas import EventDetailOut
from app.groups.routes import Member
from app.ledger.debts import DebtService
from app.ledger.fund import FundService
from app.ledger.receipts import TransferReceiptService
from app.ledger.schemas import (
    CustodianOfferIn,
    DebtCreateIn,
    DebtOut,
    EventDongOut,
    FundOut,
    GuestDueOut,
    LedgerStatus,
    MyBalanceOut,
    MyLedgerLineOut,
    MySettlementOut,
    TransferCreateIn,
    TransferOut,
    TransferReceiptOut,
)
from app.ledger.service import LedgerService
from app.ledger.statement import Lang
from app.ledger.statements import StatementService
from app.me.upload import UPLOAD_BODY, read_upload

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


@router.get("/settlement", operation_id="settlementMine", response_model=MySettlementOut)
async def settlement_mine(svc: Ledger, member: Member) -> dict:
    return await svc.my_settlement(member)


# ---------------------------------------------------------------- the fund
def fund_service(request: Request) -> FundService:
    return request.app.state.fund


Funds = Annotated[FundService, Depends(fund_service)]


@router.get("/fund", operation_id="fundGet", response_model=FundOut)
async def fund_get(svc: Funds, member: Member) -> dict:
    return await svc.fund(member)


@router.put("/fund/custodian-offer", operation_id="custodianOfferPut", response_model=FundOut)
async def custodian_offer_put(
    body: Annotated[CustodianOfferIn, Body()], svc: Funds, member: Member
) -> dict:
    return await svc.offer(member, body.person_id)


@router.delete("/fund/custodian-offer", operation_id="custodianOfferDelete", status_code=204)
async def custodian_offer_delete(svc: Funds, member: Member) -> Response:
    await svc.withdraw_offer(member)
    return Response(status_code=204)


@router.post(
    "/fund/custodian-offer/accept", operation_id="custodianOfferAccept", response_model=FundOut
)
async def custodian_offer_accept(svc: Funds, member: Member) -> dict:
    return await svc.accept_offer(member)


@router.get("/transfers", operation_id="transfersList", response_model=list[TransferOut])
async def transfers_list(
    response: Response,
    svc: Funds,
    member: Member,
    status: LedgerStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> list[dict]:
    page, next_cursor = await svc.transfers(member, status, limit, cursor)
    if next_cursor is not None:
        response.headers["Next-Cursor"] = next_cursor
    return page


@router.post(
    "/transfers", operation_id="transferCreate", status_code=201, response_model=TransferOut
)
async def transfer_create(
    body: Annotated[TransferCreateIn, Body()], response: Response, svc: Funds, member: Member
) -> dict:
    transfer, created = await svc.create_transfer(member, body)
    if not created:
        response.status_code = 200
    return transfer


@router.post(
    "/transfers/{transfer_id}/confirm", operation_id="transferConfirm", response_model=TransferOut
)
async def transfer_confirm(transfer_id: uuid.UUID, svc: Funds, member: Member) -> dict:
    return await svc.decide(member, transfer_id, "confirm")


@router.post(
    "/transfers/{transfer_id}/reject", operation_id="transferReject", response_model=TransferOut
)
async def transfer_reject(transfer_id: uuid.UUID, svc: Funds, member: Member) -> dict:
    return await svc.decide(member, transfer_id, "reject")


@router.post(
    "/transfers/{transfer_id}/cancel", operation_id="transferCancel", response_model=TransferOut
)
async def transfer_cancel(transfer_id: uuid.UUID, svc: Funds, member: Member) -> dict:
    return await svc.decide(member, transfer_id, "cancel")


# ---------------------------------------------------------------- the receipt of a transfer
def receipt_service(request: Request) -> TransferReceiptService:
    return request.app.state.transfer_receipts


Receipts = Annotated[TransferReceiptService, Depends(receipt_service)]


@router.get(
    "/transfers/{transfer_id}/receipt",
    operation_id="transferReceiptGet",
    response_model=TransferReceiptOut,
)
async def transfer_receipt_get(transfer_id: uuid.UUID, svc: Receipts, member: Member) -> dict:
    return await svc.receipt(member, transfer_id)


@router.post(
    "/transfers/{transfer_id}/receipt",
    operation_id="transferReceiptCreate",
    status_code=201,
    response_model=TransferOut,
    openapi_extra=UPLOAD_BODY,
)
async def transfer_receipt_create(
    request: Request, transfer_id: uuid.UUID, svc: Receipts, member: Member
) -> dict:
    # Rate limit and every check of the transfer before any of the body is read.
    await svc.check_upload(member, transfer_id)
    return await svc.add(member, transfer_id, await read_upload(request))


@router.delete(
    "/transfers/{transfer_id}/receipt/{receipt_id}",
    operation_id="transferReceiptDelete",
    response_model=TransferOut,
)
async def transfer_receipt_delete(
    transfer_id: uuid.UUID, receipt_id: uuid.UUID, svc: Receipts, member: Member
) -> dict:
    return await svc.remove(member, transfer_id, receipt_id)


# ---------------------------------------------------------------- personal debts
def debt_service(request: Request) -> DebtService:
    return request.app.state.debts


Debts = Annotated[DebtService, Depends(debt_service)]


@router.get("/debts", operation_id="debtsList", response_model=list[DebtOut])
async def debts_list(
    response: Response,
    svc: Debts,
    member: Member,
    status: LedgerStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> list[dict]:
    page, next_cursor = await svc.debts(member, status, limit, cursor)
    if next_cursor is not None:
        response.headers["Next-Cursor"] = next_cursor
    return page


@router.post("/debts", operation_id="debtCreate", status_code=201, response_model=DebtOut)
async def debt_create(
    body: Annotated[DebtCreateIn, Body()], response: Response, svc: Debts, member: Member
) -> dict:
    debt, created = await svc.create_debt(member, body)
    if not created:
        response.status_code = 200
    return debt


@router.post("/debts/{debt_id}/accept", operation_id="debtAccept", response_model=DebtOut)
async def debt_accept(debt_id: uuid.UUID, svc: Debts, member: Member) -> dict:
    return await svc.decide(member, debt_id, "accept")


@router.post("/debts/{debt_id}/reject", operation_id="debtReject", response_model=DebtOut)
async def debt_reject(debt_id: uuid.UUID, svc: Debts, member: Member) -> dict:
    return await svc.decide(member, debt_id, "reject")


@router.post("/debts/{debt_id}/cancel", operation_id="debtCancel", response_model=DebtOut)
async def debt_cancel(debt_id: uuid.UUID, svc: Debts, member: Member) -> dict:
    return await svc.decide(member, debt_id, "cancel")


# ---------------------------------------------------------------- statements (PDF)
def statement_service(request: Request) -> StatementService:
    return request.app.state.statements


Statements = Annotated[StatementService, Depends(statement_service)]
_PDF_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Disposition": 'attachment; filename="statement.pdf"',
}


@router.get(
    "/ledger/me/statement",
    operation_id="myStatementGet",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def my_statement(
    svc: Statements, member: Member, lang: Annotated[Lang, Query()] = "fa"
) -> Response:
    pdf = await svc.mine(member, lang)
    return Response(pdf, media_type="application/pdf", headers=_PDF_HEADERS)


@router.get(
    "/fund/statement",
    operation_id="fundStatementGet",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def fund_statement(
    svc: Statements, member: Member, lang: Annotated[Lang, Query()] = "fa"
) -> Response:
    pdf = await svc.custodian(member, lang)
    return Response(pdf, media_type="application/pdf", headers=_PDF_HEADERS)
