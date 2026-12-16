"""Response models of the ledger operations (mirror contract/openapi.yaml)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.auth.schemas import Strict
from app.expenses.schemas import Money

TransferKind = Literal["payment", "deposit", "refund", "payout"]
LedgerStatus = Literal["pending", "confirmed", "rejected", "cancelled"]

EntryKind = Literal[
    "event",
    "event_reversal",
    "cover",
    "cover_reversal",
    "deposit",
    "refund",
    "payout",
    "payment",
    "debt",
]


class DongParticipantOut(BaseModel):
    kind: Literal["attendee", "guest"]
    id: uuid.UUID
    weight_permille: int
    bearer_person_id: uuid.UUID | None
    guest_mode: Literal["self", "sponsor", "shared"] | None
    share: int


class DongBearerOut(BaseModel):
    person_id: uuid.UUID
    paid: int
    charged: int
    guest_held: int
    net: int


class GuestDueOut(BaseModel):
    id: uuid.UUID | None
    guest_id: uuid.UUID
    creditor_person_id: uuid.UUID
    amount: int
    received_at: datetime | None
    can_mark: bool


class EventDongOut(BaseModel):
    preview: bool
    total: int
    participants: list[DongParticipantOut]
    bearers: list[DongBearerOut]
    guest_dues: list[GuestDueOut]


class MyBalanceOut(BaseModel):
    balance: int
    deposit: int
    waiting_for_me: int


class LedgerEventOut(BaseModel):
    id: uuid.UUID
    name: str


class LedgerPartiesOut(BaseModel):
    from_person_id: uuid.UUID | None
    to_person_id: uuid.UUID | None


class MyLedgerLineOut(BaseModel):
    id: uuid.UUID
    kind: EntryKind
    account: Literal["member", "deposit"]
    component: Literal["paid", "charged", "guest_held"] | None
    amount: int
    event: LedgerEventOut | None
    transfer_id: uuid.UUID | None
    debt_id: uuid.UUID | None
    parties: LedgerPartiesOut | None
    created_at: datetime


class CustodianOfferIn(Strict):
    person_id: uuid.UUID


class TransferCreateIn(Strict):
    id: uuid.UUID
    kind: TransferKind
    from_person_id: uuid.UUID | None = None
    to_person_id: uuid.UUID | None = None
    amount: Money
    # The characters, and the length after trimming, are judged by the service.
    note: Annotated[str, Field(min_length=1, max_length=120)] | None = None


class TransferOut(BaseModel):
    id: uuid.UUID
    kind: TransferKind
    from_person_id: uuid.UUID | None
    to_person_id: uuid.UUID | None
    custodian_person_id: uuid.UUID | None
    amount: int
    note: str | None
    status: LedgerStatus
    created_by_person_id: uuid.UUID
    created_at: datetime
    decided_at: datetime | None
    can_confirm: bool
    can_cancel: bool
    receipt_id: uuid.UUID | None
    can_add_receipt: bool
    can_remove_receipt: bool


class TransferReceiptOut(BaseModel):
    id: uuid.UUID
    url: str
    width: int
    height: int
    byte_size: int
    uploaded_by_person_id: uuid.UUID
    created_at: datetime


class DebtCreateIn(Strict):
    id: uuid.UUID
    debtor_person_id: uuid.UUID
    creditor_person_id: uuid.UUID
    amount: Money
    # The characters, and the length after trimming, are judged by the service.
    note: Annotated[str, Field(min_length=1, max_length=120)] | None = None


class DebtOut(BaseModel):
    id: uuid.UUID
    debtor_person_id: uuid.UUID
    creditor_person_id: uuid.UUID
    amount: int
    note: str | None
    status: LedgerStatus
    created_by_person_id: uuid.UUID
    created_at: datetime
    decided_at: datetime | None
    can_accept: bool
    can_cancel: bool


class PaymentAccountOut(BaseModel):
    payment_card: str | None
    iban: str | None


class PartyOut(BaseModel):
    kind: Literal["member", "fund"]
    person_id: uuid.UUID | None


class SettlementTransferOut(BaseModel):
    from_: PartyOut = Field(alias="from")
    to: PartyOut
    amount: int
    household: bool
    payee_account: PaymentAccountOut | None


class MySettlementOut(BaseModel):
    balance: int
    deposit: int
    transfers: list[SettlementTransferOut]


class FundDepositOut(BaseModel):
    person_id: uuid.UUID
    deposit: int


class FundOverviewOut(BaseModel):
    cash: int
    free_cash: int
    deposits: list[FundDepositOut]


class FundOut(BaseModel):
    custodian_person_id: uuid.UUID | None
    custodian_account: PaymentAccountOut | None
    my_deposit: int
    offered_person_id: uuid.UUID | None
    overview: FundOverviewOut | None
