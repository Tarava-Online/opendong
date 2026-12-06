"""Request and response models of the chat operations (mirror contract/openapi.yaml, tag chat).

Requests carry only the limits of the OpenAPI file; the body and mention rules run in the
service, after the access check and the rate limit (ADR-0010, "Order of checks").
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatMentionIn(_In):
    user_id: uuid.UUID
    offset: Annotated[int, Field(ge=0)]
    length: Annotated[int, Field(ge=2, le=65)]


class ChatSendIn(_In):
    client_msg_id: uuid.UUID
    body: Annotated[str, Field(max_length=16000)]
    reply_to_id: uuid.UUID | None = None
    mentions: Annotated[list[ChatMentionIn], Field(max_length=20)] = Field(default_factory=list)


class ChatEditIn(_In):
    body: Annotated[str, Field(max_length=16000)]
    mentions: Annotated[list[ChatMentionIn], Field(max_length=20)]


class ChatPinIn(_In):
    message_id: uuid.UUID


class ChatReadIn(_In):
    last_read_seq: Annotated[int, Field(ge=0, le=9223372036854775807)]


# ---------------------------------------------------------------- responses
ReactionName = Literal[
    "thumbs_up",
    "thumbs_down",
    "heart",
    "joy",
    "wow",
    "sad",
    "angry",
    "party",
    "pray",
    "clap",
    "fire",
    "check",
]


class ChatSenderOut(BaseModel):
    user_id: uuid.UUID | None
    name: str
    deleted: bool


class ChatMentionOut(BaseModel):
    user_id: uuid.UUID | None
    offset: int
    length: int


class ChatReplyPreviewOut(BaseModel):
    message_id: uuid.UUID
    seq: int
    state: Literal["visible", "deleted", "hidden"]
    sender: ChatSenderOut | None
    excerpt: str | None


class ChatReactionOut(BaseModel):
    # A client ignores a key it does not know, so a plain string keeps a later key readable.
    reaction: str
    count: int
    user_ids: list[uuid.UUID]


class ChatMessageOut(BaseModel):
    id: uuid.UUID
    seq: int
    rev: int
    client_msg_id: uuid.UUID
    sender: ChatSenderOut
    body: str | None
    mentions: list[ChatMentionOut]
    reply_to: ChatReplyPreviewOut | None
    reactions: list[ChatReactionOut]
    attachment: None
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None
    deleted_by: Literal["self", "moderator"] | None


class ChatPinOut(BaseModel):
    message: ChatMessageOut
    pinned_at: datetime
    pinned_by_user_id: uuid.UUID | None


class ChatReadStateOut(BaseModel):
    my_read_seq: int
    others_read_seq: int
    unread: int


class ChatStateOut(BaseModel):
    kind: str
    subject_id: uuid.UUID
    rev: int
    last_seq: int
    my_read_seq: int
    others_read_seq: int
    unread: int
    can_post: bool
    can_moderate: bool
    # ADR-0011 adds ``locked`` and ``not_paid``. A client must treat a value it does not know as
    # read-only (the 0.8.0 clients already read the field as a free string).
    read_only_reason: Literal["draft", "cancelled", "locked", "not_paid"] | None
    pin: ChatPinOut | None
    reaction_set: Literal[1] = 1


class ChatSummaryOut(BaseModel):
    kind: str
    subject_id: uuid.UUID
    rev: int
    last_seq: int
    unread: int
    last_message: ChatMessageOut | None


class ChatMemberOut(BaseModel):
    user_id: uuid.UUID
    name: str
    can_post: bool


class ChatMessagePageOut(BaseModel):
    messages: list[ChatMessageOut]
    has_more: bool
    rev: int


class ChatMessageChangeOut(BaseModel):
    type: Literal["message"]
    rev: int
    message: ChatMessageOut


class ChatHiddenChangeOut(BaseModel):
    type: Literal["hidden"]
    rev: int
    message_id: uuid.UUID
    seq: int


class ChatPinChangeOut(BaseModel):
    type: Literal["pin"]
    rev: int
    pin: ChatPinOut | None


class ChatSenderDeletedChangeOut(BaseModel):
    type: Literal["sender_deleted"]
    rev: int
    user_id: uuid.UUID
    name: str | None


ChatChangeOut = Annotated[
    ChatMessageChangeOut | ChatHiddenChangeOut | ChatPinChangeOut | ChatSenderDeletedChangeOut,
    Field(discriminator="type"),
]


class ChatChangePageOut(BaseModel):
    changes: list[ChatChangeOut]
    rev: int
    next_rev: int
    has_more: bool
    my_read_seq: int
    others_read_seq: int


class ChatWsTicketOut(BaseModel):
    ticket: Annotated[str, Field(pattern=r"^odw1_[A-Za-z0-9_-]{43}$")]
    expires_in: Literal[30]


class ExportChatMessageOut(BaseModel):
    group_id: uuid.UUID
    kind: str
    subject_id: uuid.UUID
    body: str | None
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None
