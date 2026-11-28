"""Response models of the ledger operations (mirror contract/openapi.yaml)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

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


class MyLedgerLineOut(BaseModel):
    id: uuid.UUID
    kind: EntryKind
    account: Literal["member", "deposit"]
    component: Literal["paid", "charged", "guest_held"] | None
    amount: int
    event: LedgerEventOut | None
    transfer_id: uuid.UUID | None
    debt_id: uuid.UUID | None
    created_at: datetime
