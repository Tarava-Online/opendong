"""Request and response models of the billing routes (mirror contract/openapi.yaml).

No model carries a purchase token (except the request that brings one), a payload hash or the
Bazaar API token.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.auth.schemas import Strict
from app.billing.bazaar import MAX_TOKEN_LENGTH

Kind = Literal["chat", "media"]
Source = Literal["purchase", "grant"]


class ProductOut(BaseModel):
    sku: str
    kind: Kind
    period_days: int | None


class ProductsOut(BaseModel):
    configured: bool
    enforced: bool
    products: list[ProductOut]


class ChatEntitlementOut(BaseModel):
    active: bool
    source: Source | None


class MediaEntitlementOut(BaseModel):
    active: bool
    valid_until: datetime | None
    source: Source | None
    ends_in_days: int | None


class EntitlementsOut(BaseModel):
    enforced: bool
    chat: ChatEntitlementOut
    media: MediaEntitlementOut


class IntentIn(Strict):
    sku: str = Field(min_length=1, max_length=64)


class IntentOut(BaseModel):
    payload: str = Field(repr=False)
    expires_at: datetime


class PurchaseIn(Strict):
    sku: str = Field(min_length=1, max_length=64)
    # Never in a repr (a log line or a traceback of a validation error shows the model).
    purchase_token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH, repr=False)
    # Optional: without one, or with one this account did not issue, the purchase is restored
    # (ADR-0011, "Purchase flow"). Null is the same as missing.
    payload: str | None = Field(default=None, min_length=1, max_length=256, repr=False)
