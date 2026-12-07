"""Request and response models of the push operations (mirror contract/openapi.yaml).

A refused value is never echoed: app/errors.py drops the input from validation answers.
"""

from pydantic import Field, field_validator

from app.auth.schemas import Strict
from app.push import webpush


class PushKeysIn(Strict):
    p256dh: str = Field(min_length=1, max_length=128, repr=False)
    auth: str = Field(min_length=1, max_length=64, repr=False)

    @field_validator("p256dh")
    @classmethod
    def _point(cls, value: str) -> str:
        webpush.decode_p256dh(value)
        return value

    @field_validator("auth")
    @classmethod
    def _secret(cls, value: str) -> str:
        webpush.decode_auth(value)
        return value


class PushSubscriptionIn(Strict):
    # The real limit and shape are app/push/endpoint.py (422 invalid_push_endpoint).
    endpoint: str = Field(min_length=1, max_length=2048, repr=False)
    keys: PushKeysIn


class PushStatusOut(Strict):
    enabled: bool
    subscribed: bool
    servers: list[str]
    # Left out of the answer when the operator named none (ADR-0013).
    app_server: str | None = None
