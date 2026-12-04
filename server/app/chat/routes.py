"""Chat endpoints (ADR-0010). Every route authenticates first (401); the service answers the 404
of visibility, the 429 and the input rules in that order. ``ws_router`` holds the ticket of the
realtime gateway and the WebSocket itself (contract/chat-ws.md)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, WebSocket

from app.chat import wire
from app.chat.schemas import (
    ChatChangePageOut,
    ChatEditIn,
    ChatMemberOut,
    ChatMessageOut,
    ChatMessagePageOut,
    ChatPinIn,
    ChatReadIn,
    ChatReadStateOut,
    ChatSendIn,
    ChatStateOut,
    ChatSummaryOut,
    ChatWsTicketOut,
)
from app.chat.seams import ChatCaller
from app.chat.service import ChatService

router = APIRouter(prefix="/v1/groups/{group_id}/chats", tags=["chat"])
ws_router = APIRouter(prefix="/v1/chat", tags=["chat"])


def chat_service(request: Request) -> ChatService:
    return request.app.state.chat


Service = Annotated[ChatService, Depends(chat_service)]


async def chat_caller(request: Request, svc: Service) -> ChatCaller:
    return await svc.identity.authenticate(request)


Caller = Annotated[ChatCaller, Depends(chat_caller)]
Kind = Annotated[str, Path(min_length=1, max_length=32)]
ReactionKey = Annotated[str, Path(min_length=1, max_length=32)]

CONVERSATION = "/{kind}/{subject_id}"


@router.get("", operation_id="chatsList", response_model=list[ChatSummaryOut])
async def chats_list(group_id: uuid.UUID, svc: Service, caller: Caller) -> list[dict]:
    return await svc.list_chats(caller, group_id)


@router.get(CONVERSATION, operation_id="chatGet", response_model=ChatStateOut)
async def chat_get(
    group_id: uuid.UUID, kind: Kind, subject_id: uuid.UUID, svc: Service, caller: Caller
) -> dict:
    return await svc.get_state(caller, group_id, kind, subject_id)


@router.get(
    CONVERSATION + "/messages", operation_id="chatMessagesList", response_model=ChatMessagePageOut
)
async def chat_messages_list(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    svc: Service,
    caller: Caller,
    before_seq: Annotated[int | None, Query(ge=1, le=9223372036854775807)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    return await svc.list_messages(caller, group_id, kind, subject_id, before_seq, limit)


@router.post(
    CONVERSATION + "/messages",
    operation_id="chatMessageSend",
    response_model=ChatMessageOut,
    status_code=201,
)
async def chat_message_send(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    body: ChatSendIn,
    response: Response,
    svc: Service,
    caller: Caller,
) -> dict:
    message, created = await svc.send(caller, group_id, kind, subject_id, body)
    if not created:
        response.status_code = 200  # a replay
    return message


@router.patch(
    CONVERSATION + "/messages/{message_id}",
    operation_id="chatMessageEdit",
    response_model=ChatMessageOut,
)
async def chat_message_edit(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    message_id: uuid.UUID,
    body: ChatEditIn,
    svc: Service,
    caller: Caller,
) -> dict:
    return await svc.edit(caller, group_id, kind, subject_id, message_id, body)


@router.delete(
    CONVERSATION + "/messages/{message_id}",
    operation_id="chatMessageDelete",
    response_model=ChatMessageOut,
)
async def chat_message_delete(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    message_id: uuid.UUID,
    svc: Service,
    caller: Caller,
) -> dict:
    return await svc.delete(caller, group_id, kind, subject_id, message_id)


@router.put(
    CONVERSATION + "/messages/{message_id}/hidden",
    operation_id="chatMessageHide",
    status_code=204,
)
async def chat_message_hide(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    message_id: uuid.UUID,
    svc: Service,
    caller: Caller,
) -> Response:
    await svc.hide(caller, group_id, kind, subject_id, message_id)
    return Response(status_code=204)


@router.put(
    CONVERSATION + "/messages/{message_id}/reactions/{reaction}",
    operation_id="chatReactionAdd",
    response_model=ChatMessageOut,
)
async def chat_reaction_add(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    message_id: uuid.UUID,
    reaction: ReactionKey,
    svc: Service,
    caller: Caller,
) -> dict:
    return await svc.react(caller, group_id, kind, subject_id, message_id, reaction, add=True)


@router.delete(
    CONVERSATION + "/messages/{message_id}/reactions/{reaction}",
    operation_id="chatReactionRemove",
    response_model=ChatMessageOut,
)
async def chat_reaction_remove(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    message_id: uuid.UUID,
    reaction: ReactionKey,
    svc: Service,
    caller: Caller,
) -> dict:
    return await svc.react(caller, group_id, kind, subject_id, message_id, reaction, add=False)


@router.put(CONVERSATION + "/pin", operation_id="chatPinSet", response_model=ChatStateOut)
async def chat_pin_set(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    body: ChatPinIn,
    svc: Service,
    caller: Caller,
) -> dict:
    return await svc.pin(caller, group_id, kind, subject_id, body.message_id)


@router.delete(CONVERSATION + "/pin", operation_id="chatPinClear", response_model=ChatStateOut)
async def chat_pin_clear(
    group_id: uuid.UUID, kind: Kind, subject_id: uuid.UUID, svc: Service, caller: Caller
) -> dict:
    return await svc.pin(caller, group_id, kind, subject_id, None)


@router.put(CONVERSATION + "/read", operation_id="chatReadSet", response_model=ChatReadStateOut)
async def chat_read_set(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    body: ChatReadIn,
    svc: Service,
    caller: Caller,
) -> dict:
    return await svc.mark_read(caller, group_id, kind, subject_id, body.last_read_seq)


@router.get(
    CONVERSATION + "/changes", operation_id="chatChangesList", response_model=ChatChangePageOut
)
async def chat_changes_list(
    group_id: uuid.UUID,
    kind: Kind,
    subject_id: uuid.UUID,
    svc: Service,
    caller: Caller,
    after: Annotated[int, Query(ge=0, le=9223372036854775807)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict:
    return await svc.list_changes(caller, group_id, kind, subject_id, after, limit)


@router.get(
    CONVERSATION + "/members", operation_id="chatMembersList", response_model=list[ChatMemberOut]
)
async def chat_members_list(
    group_id: uuid.UUID, kind: Kind, subject_id: uuid.UUID, svc: Service, caller: Caller
) -> list[dict]:
    return await svc.list_members(caller, group_id, kind, subject_id)


@ws_router.post(
    "/ws-ticket", operation_id="chatWsTicket", response_model=ChatWsTicketOut, status_code=201
)
async def chat_ws_ticket(request: Request, svc: Service, caller: Caller) -> dict:
    bucket, limit, window = wire.TICKET_LIMIT
    await svc.limits.hit(bucket, str(caller.user_id), limit, window)
    ticket = await request.app.state.chat_gateway.issue_ticket(caller)
    return {"ticket": ticket, "expires_in": wire.TICKET_TTL_SECONDS}


@ws_router.websocket("/ws")
async def chat_ws(websocket: WebSocket) -> None:
    await websocket.app.state.chat_gateway.serve(websocket)
