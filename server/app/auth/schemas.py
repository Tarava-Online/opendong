"""Request and response models (mirror contract/openapi.yaml)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeviceIn(Strict):
    device_id: uuid.UUID
    name: str = Field(min_length=1, max_length=64)
    platform: Literal["android"]


class SignupIn(Strict):
    phone: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=512)
    display_name: str = Field(min_length=1, max_length=256)
    device: DeviceIn


class LoginIn(Strict):
    phone: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)
    device: DeviceIn


class RefreshIn(Strict):
    refresh_token: str = Field(min_length=1, max_length=128)
    device_id: uuid.UUID


class RecoverRequestIn(Strict):
    phone: str = Field(min_length=3, max_length=32)


class RecoverIn(Strict):
    phone: str = Field(min_length=3, max_length=32)
    code: str = Field(min_length=1, max_length=16)
    new_password: str = Field(min_length=1, max_length=512)
    device: DeviceIn


class PasswordChangeIn(Strict):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=512)


class EmailSetIn(Strict):
    email: str = Field(min_length=3, max_length=254)
    # Required by the contract; optional here so a missing one answers 403, not 422.
    current_password: str | None = Field(default=None, min_length=1, max_length=128)


class EmailCodeIn(Strict):
    code: str = Field(min_length=1, max_length=16)


class TokenPairOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - the auth scheme name, not a secret
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


class MeOut(BaseModel):
    id: uuid.UUID
    phone: str
    display_name: str
    email: str | None
    pending_email: str | None
    avatar_url: str | None
    payment_card: str | None
    iban: str | None
    created_at: datetime
    adult_confirmed: bool


class LoginOut(BaseModel):
    tokens: TokenPairOut
    user: MeOut


class RefreshOut(BaseModel):
    tokens: TokenPairOut


class SessionOut(BaseModel):
    id: uuid.UUID
    device_name: str
    platform: Literal["android"]
    created_at: datetime
    last_seen_at: datetime
    current: bool
