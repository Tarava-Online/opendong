"""Request and response models of the expense operations (mirror contract/openapi.yaml).

Money is a strict integer everywhere: a float (also ``1.0``), a string or a boolean is 422.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.auth.schemas import Strict

MAX_AMOUNT = 1_000_000_000_000
MAX_VERSION = 2_147_483_647
MAX_PAYERS = 20
MAX_LINES = 100

Category = Literal[
    "food",
    "drinks",
    "groceries",
    "transport",
    "fuel",
    "accommodation",
    "tickets",
    "entertainment",
    "supplies",
    "other",
]
Kind = Literal["lump", "itemised"]
Action = Literal["created", "updated", "deleted", "receipt_added", "receipt_removed"]

Money = Annotated[int, Field(strict=True, ge=1, le=MAX_AMOUNT)]
Adjustment = Annotated[int, Field(strict=True, ge=-MAX_AMOUNT, le=MAX_AMOUNT)]
Quantity = Annotated[int, Field(strict=True, ge=1, le=100_000)]
Version = Annotated[int, Field(strict=True, ge=1, le=MAX_VERSION)]
# The length after trimming (1..64) and the characters are judged by the service.
Text = Annotated[str, Field(min_length=1, max_length=256)]


class PayerIn(Strict):
    person_id: uuid.UUID
    amount: Money


class LineIn(Strict):
    name: Text
    amount: Money
    quantity: Quantity | None = None
    unit_price: Money | None = None


class LineUpdateIn(LineIn):
    id: uuid.UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def _id_not_null(cls, data: Any) -> Any:
        # A new line leaves the id out; null is not a way to say it.
        if isinstance(data, dict) and "id" in data and data["id"] is None:
            raise ValueError("id cannot be null")
        return data


Payers = Annotated[list[PayerIn], Field(min_length=1, max_length=MAX_PAYERS)]
Lines = Annotated[list[LineIn], Field(min_length=1, max_length=MAX_LINES)]
UpdateLines = Annotated[list[LineUpdateIn], Field(min_length=1, max_length=MAX_LINES)]


class _ContentIn(Strict):
    title: Text
    category: Category
    payers: Payers


class LumpCreateIn(_ContentIn):
    id: uuid.UUID
    kind: Literal["lump"]
    amount: Money


class ItemisedCreateIn(_ContentIn):
    id: uuid.UUID
    kind: Literal["itemised"]
    lines: Lines
    adjustment: Adjustment = 0


class LumpUpdateIn(_ContentIn):
    version: Version
    kind: Literal["lump"]
    amount: Money


class ItemisedUpdateIn(_ContentIn):
    version: Version
    kind: Literal["itemised"]
    lines: UpdateLines
    adjustment: Adjustment = 0


ExpenseCreateIn = Annotated[LumpCreateIn | ItemisedCreateIn, Field(discriminator="kind")]
ExpenseUpdateIn = Annotated[LumpUpdateIn | ItemisedUpdateIn, Field(discriminator="kind")]
ContentIn = LumpCreateIn | ItemisedCreateIn | LumpUpdateIn | ItemisedUpdateIn


class PayerAmountOut(BaseModel):
    person_id: uuid.UUID
    amount: int


class PayerOut(PayerAmountOut):
    display_name: str | None


class LineOut(BaseModel):
    id: uuid.UUID
    name: str
    amount: int
    quantity: int | None
    unit_price: int | None


class ReceiptOut(BaseModel):
    id: uuid.UUID
    line_id: uuid.UUID | None
    url: str
    width: int
    height: int
    byte_size: int
    uploaded_by_person_id: uuid.UUID
    created_at: datetime


class ExpenseSummaryOut(BaseModel):
    id: uuid.UUID
    title: str
    category: Category
    kind: Kind
    amount: int
    created_by_person_id: uuid.UUID
    created_by_display_name: str | None
    payers: list[PayerOut]
    line_count: int
    receipt_count: int
    version: int
    can_edit: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class ExpenseOut(ExpenseSummaryOut):
    adjustment: int
    lines: list[LineOut]
    receipts: list[ReceiptOut]


class ExpenseListOut(BaseModel):
    total: int
    expense_count: int
    can_add: bool
    expenses: list[ExpenseSummaryOut]


class SnapshotReceiptOut(BaseModel):
    id: uuid.UUID
    line_id: uuid.UUID | None


class SnapshotOut(BaseModel):
    title: str
    category: Category
    kind: Kind
    amount: int
    adjustment: int
    payers: list[PayerAmountOut]
    lines: list[LineOut]
    receipts: list[SnapshotReceiptOut]


class RevisionOut(BaseModel):
    version: int
    action: Action
    actor_person_id: uuid.UUID
    actor_display_name: str | None
    at: datetime
    snapshot: SnapshotOut
