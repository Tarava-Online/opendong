"""Request and response models of the event operations (mirror contract/openapi.yaml)."""

import re
import uuid
from datetime import date, datetime, time
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, model_validator

from app.auth.schemas import Strict
from app.groups.schemas import Name, Patch, Weight

Status = Literal["draft", "scheduled", "cancelled", "finalized", "settled"]
Phase = Literal["draft", "upcoming", "active", "past", "cancelled", "finalized", "settled"]
GuestMode = Literal["self", "sponsor", "shared"]

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _iso_date_only(value: Any) -> Any:
    """Pydantic alone would also take timestamps and datetimes."""
    if value is not None and not (isinstance(value, str) and _ISO_DATE.fullmatch(value)):
        raise ValueError("expected a date as YYYY-MM-DD")
    return value


Date = Annotated[date, BeforeValidator(_iso_date_only)]
ClockTime = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Label = Annotated[str, Field(min_length=1, max_length=480)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]

_CLEARABLE = frozenset({"end_date", "start_time", "location_label", "latitude", "longitude"})


class AttendeeIn(Strict):
    person_id: uuid.UUID
    weight_permille: Weight | None = None
    bearer_person_id: uuid.UUID | None = None


Attendees = Annotated[list[AttendeeIn], Field(max_length=100)]


class EventCreateIn(Strict):
    name: Name
    start_date: Date
    end_date: Date | None = None
    start_time: ClockTime | None = None
    location_label: Label | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    attendees: Attendees | None = None

    @model_validator(mode="before")
    @classmethod
    def _attendees_not_null(cls, data: Any) -> Any:
        # Absent means "everyone"; null is not a way to say it.
        if isinstance(data, dict) and "attendees" in data and data["attendees"] is None:
            raise ValueError("attendees cannot be null")
        return data


class EventUpdateIn(Patch):
    name: Name | None = None
    start_date: Date | None = None
    end_date: Date | None = None
    start_time: ClockTime | None = None
    location_label: Label | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None

    @classmethod
    def nullable_fields(cls) -> frozenset[str]:
        return _CLEARABLE


class OrganizerIn(Strict):
    organizer_person_id: uuid.UUID


class AttendeesReplaceIn(Strict):
    attendees: Attendees


class AttendeeUpdateIn(Patch):
    weight_permille: Weight | None = None
    bearer_person_id: uuid.UUID | None = None

    @classmethod
    def nullable_fields(cls) -> frozenset[str]:
        return frozenset({"weight_permille", "bearer_person_id"})


class GuestCreateIn(Strict):
    display_name: Name
    weight_permille: Weight
    mode: GuestMode
    sponsor_person_id: uuid.UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def _sponsor_not_null(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("sponsor_person_id", "") is None:
            raise ValueError("sponsor_person_id cannot be null")
        return data


class GuestUpdateIn(Patch):
    display_name: Name | None = None
    weight_permille: Weight | None = None
    mode: GuestMode | None = None
    sponsor_person_id: uuid.UUID | None = None

    @classmethod
    def nullable_fields(cls) -> frozenset[str]:
        return frozenset({"sponsor_person_id"})


class EventAttendeeOut(BaseModel):
    id: uuid.UUID
    person_id: uuid.UUID
    kind: Literal["member", "dependent"]
    display_name: str | None
    weight_permille: int
    bearer_person_id: uuid.UUID
    weight_override_permille: int | None
    bearer_override_person_id: uuid.UUID | None
    frozen: bool


class EventGuestOut(BaseModel):
    id: uuid.UUID
    display_name: str
    weight_permille: int
    mode: GuestMode
    sponsor_person_id: uuid.UUID | None


class EventCapabilitiesOut(BaseModel):
    can_manage: bool
    can_edit: bool
    can_publish: bool
    can_cancel: bool
    can_finalize: bool
    can_delete: bool
    can_reopen: bool
    can_edit_cover: bool
    can_remove_cover: bool


class EventAttendeePreviewOut(BaseModel):
    person_id: uuid.UUID
    display_name: str | None
    avatar_url: str | None


class EventSummaryOut(BaseModel):
    id: uuid.UUID
    name: str
    status: Status
    phase: Phase
    start_date: date
    end_date: date | None
    start_time: str | None
    location_label: str | None
    organizer_person_id: uuid.UUID
    attendee_count: int
    guest_count: int
    i_am_attending: bool
    cover_url: str | None
    expense_total: int
    weight_total_permille: int
    attendee_preview: list[EventAttendeePreviewOut]
    my_net: int | None
    recent_file_times: list[datetime]

    @model_validator(mode="before")
    @classmethod
    def _clock_time(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("start_time"), time):
            return {**data, "start_time": data["start_time"].strftime("%H:%M")}
        return data


class EventDetailOut(EventSummaryOut):
    latitude: float | None
    longitude: float | None
    attendees: list[EventAttendeeOut]
    guests: list[EventGuestOut]
    capabilities: EventCapabilitiesOut
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    cancelled_at: datetime | None
    finalized_at: datetime | None
