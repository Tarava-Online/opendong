"""Request and response models of the group operations (mirror contract/openapi.yaml)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictInt, model_validator

from app.auth.schemas import Strict

Role = Literal["admin", "member"]
Weight = Annotated[StrictInt, Field(ge=1, le=1000)]
Name = Annotated[str, Field(min_length=1, max_length=256)]


class _Patch(Strict):
    """Only the fields present change; at least one, and ``null`` only where it is allowed."""

    @model_validator(mode="before")
    @classmethod
    def _no_nulls(cls, data: Any) -> Any:
        if isinstance(data, dict):
            nullable = cls.nullable_fields()
            if any(value is None and key not in nullable for key, value in data.items()):
                raise ValueError("cannot be null")
        return data

    @model_validator(mode="after")
    def _at_least_one_field(self) -> "_Patch":
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self

    @classmethod
    def nullable_fields(cls) -> frozenset[str]:
        return frozenset()


class GroupCreateIn(Strict):
    name: Name
    my_weight_permille: Weight = 1000


class GroupUpdateIn(_Patch):
    name: Name | None = None
    custodian_person_id: uuid.UUID | None = None

    @classmethod
    def nullable_fields(cls) -> frozenset[str]:
        return frozenset({"custodian_person_id"})


class DependentCreateIn(Strict):
    display_name: Name
    weight_permille: Weight
    guardian_person_id: uuid.UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def _guardian_not_null(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("guardian_person_id", "") is None:
            raise ValueError("guardian_person_id cannot be null")
        return data


class PersonUpdateIn(_Patch):
    display_name: Name | None = None
    weight_permille: Weight | None = None
    bearer_person_id: uuid.UUID | None = None
    role: Role | None = None
    guardian_person_id: uuid.UUID | None = None


class InviteCreateIn(Strict):
    max_uses: Annotated[StrictInt, Field(ge=1, le=50)] = 10


class PhoneInviteIn(Strict):
    phone: str = Field(min_length=3, max_length=32)


class InviteCodeIn(Strict):
    code: str = Field(min_length=1, max_length=32)


class GroupOut(BaseModel):
    id: uuid.UUID
    name: str
    currency: Literal["IRT"]
    custodian_person_id: uuid.UUID | None
    created_at: datetime
    my_person_id: uuid.UUID
    my_role: Role
    member_count: int
    people_count: int


class PersonOut(BaseModel):
    id: uuid.UUID
    kind: Literal["member", "dependent"]
    display_name: str | None
    avatar_url: str | None
    role: Role | None
    weight_permille: int
    bearer_person_id: uuid.UUID
    guardian_person_id: uuid.UUID | None
    is_me: bool
    joined_at: datetime


class InviteOut(BaseModel):
    id: uuid.UUID
    kind: Literal["code", "phone"]
    phone: str | None
    max_uses: int
    uses: int
    expires_at: datetime
    created_at: datetime


class InviteCreatedOut(InviteOut):
    code: str


class InvitePreviewOut(BaseModel):
    group_name: str
    member_count: int
    expires_at: datetime
    already_member: bool


class PhoneInviteOut(BaseModel):
    id: uuid.UUID
    group_name: str
    invited_by: str | None
    expires_at: datetime
