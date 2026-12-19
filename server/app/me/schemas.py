"""Request and export models of the profile operations (mirror contract/openapi.yaml)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from app.auth.schemas import Strict
from app.chat.schemas import ExportChatMessageOut
from app.ledger.schemas import LedgerStatus, TransferKind


class MeUpdateIn(Strict):
    """Only the fields present change; ``model_fields_set`` tells absent from ``null``."""

    display_name: str | None = Field(default=None, min_length=1, max_length=256)
    payment_card: str | None = Field(default=None, max_length=32)
    iban: str | None = Field(default=None, max_length=40)

    @field_validator("display_name")
    @classmethod
    def _name_cannot_be_cleared(cls, value: str | None) -> str:
        if value is None:  # validators run only for fields that were sent
            raise ValueError("cannot be null")
        return value

    @model_validator(mode="after")
    def _at_least_one_field(self) -> "MeUpdateIn":
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self


class AdultConfirmIn(Strict):
    confirm: Literal[True]


class AccountDeleteIn(Strict):
    password: str = Field(min_length=1, max_length=128)
    confirm_balance: StrictBool = False


# The export models are allow-lists: a column reaches the document only if it is named here.
class ExportUserOut(BaseModel):
    id: uuid.UUID
    phone: str
    display_name: str
    email: str | None
    has_avatar: bool
    payment_card: str | None
    iban: str | None
    created_at: datetime
    password_changed_at: datetime


class ExportSessionOut(BaseModel):
    device_name: str
    platform: str
    created_at: datetime
    last_seen_at: datetime
    revoked_at: datetime | None


class ExportDependentOut(BaseModel):
    display_name: str
    weight_permille: int
    left_at: datetime | None


class ExportGroupOut(BaseModel):
    group_id: uuid.UUID
    group_name: str
    role: Literal["admin", "member"]
    weight_permille: int
    joined_at: datetime
    left_at: datetime | None
    dependents: list[ExportDependentOut]


class ExportExpensePaidOut(BaseModel):
    group_id: uuid.UUID
    event_id: uuid.UUID
    expense_id: uuid.UUID
    title: str
    category: str
    my_amount: int
    created_at: datetime
    deleted_at: datetime | None


class ExportExpenseLineOut(BaseModel):
    name: str
    amount: int
    quantity: int | None
    unit_price: int | None


class ExportExpenseContentOut(BaseModel):
    title: str
    category: str
    kind: Literal["lump", "itemised"]
    amount: int
    adjustment: int
    lines: list[ExportExpenseLineOut]
    my_paid_amount: int | None


class ExportExpenseEntryOut(BaseModel):
    group_id: uuid.UUID
    event_id: uuid.UUID
    expense_id: uuid.UUID
    version: int
    action: Literal["created", "updated", "deleted", "receipt_added", "receipt_removed"]
    at: datetime
    content: ExportExpenseContentOut | None


class ExportLedgerLineOut(BaseModel):
    group_id: uuid.UUID
    kind: str
    account: Literal["member", "deposit"]
    amount: int
    created_at: datetime


class ExportTransferOut(BaseModel):
    group_id: uuid.UUID
    kind: TransferKind
    direction: Literal["sent", "received", "held_as_custodian"]
    amount: int
    status: LedgerStatus
    note: str | None
    created_at: datetime
    decided_at: datetime | None


class ExportDebtOut(BaseModel):
    group_id: uuid.UUID
    direction: Literal["i_owe", "owed_to_me"]
    amount: int
    status: LedgerStatus
    note: str | None
    created_at: datetime
    decided_at: datetime | None


class ExportBearerRequestOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    kind: Literal["bearer", "guardian"]
    direction: Literal["sent", "received"]
    status: Literal["pending", "accepted", "declined", "cancelled", "ended"]
    basis: Literal["accepted", "before_consent"]
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    ended_at: datetime | None


class ExportFileOut(BaseModel):
    group_id: uuid.UUID
    event_id: uuid.UUID
    file_id: uuid.UUID
    kind: Literal["photo", "music", "file"]
    name: str
    byte_size: int
    created_at: datetime


class ExportOut(BaseModel):
    format_version: Literal[1] = 1
    exported_at: datetime
    user: ExportUserOut
    sessions: list[ExportSessionOut]
    groups: list[ExportGroupOut]
    expenses_paid: list[ExportExpensePaidOut]
    expense_entries: list[ExportExpenseEntryOut]
    ledger_lines: list[ExportLedgerLineOut]
    transfers: list[ExportTransferOut]
    debts: list[ExportDebtOut]
    bearer_requests: list[ExportBearerRequestOut]
    chat_messages: list[ExportChatMessageOut]
    files_uploaded: list[ExportFileOut]
