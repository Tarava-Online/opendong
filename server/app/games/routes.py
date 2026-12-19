"""/v1/groups/{group_id}/games endpoints (ADR-0016, contract/games.md).

``Member`` runs before the body is judged: who is not an active member always gets the same 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.games.schemas import (
    ActionIn,
    FalOut,
    GamesOut,
    GuestIn,
    PlayerPatchIn,
    PlayersIn,
    RoomCreateIn,
    RoomListOut,
    RoomOut,
)
from app.games.service import GameService
from app.groups.routes import Member

router = APIRouter(prefix="/v1/groups/{group_id}/games", tags=["games"])


def game_service(request: Request) -> GameService:
    return request.app.state.games


Service = Annotated[GameService, Depends(game_service)]


@router.get("", operation_id="gamesCatalog", response_model=GamesOut)
async def catalog(svc: Service, member: Member) -> dict:
    return await svc.catalog(member)


@router.get("/fal/iraj", operation_id="gamesFalIraj", response_model=FalOut)
async def fal_iraj(svc: Service, member: Member) -> dict:
    return await svc.fal_iraj(member)


@router.get(
    "/rooms",
    operation_id="gamesRooms",
    response_model=RoomListOut,
    responses={204: {"description": "The token did not change."}},
)
async def rooms(
    svc: Service,
    member: Member,
    after_token: Annotated[str | None, Query(max_length=64)] = None,
    wait: Annotated[int, Query(ge=0, le=20)] = 0,
) -> Response | dict:
    found = await svc.list_rooms(member, after_token, wait)
    return Response(status_code=204) if found is None else found


@router.post("/rooms", operation_id="gamesRoomOpen", status_code=201, response_model=RoomOut)
async def room_open(body: RoomCreateIn, svc: Service, member: Member) -> dict:
    return await svc.open_room(member, body)


@router.get(
    "/rooms/{room_id}",
    operation_id="gamesRoom",
    response_model=RoomOut,
    responses={204: {"description": "The revision did not change."}},
)
async def room(
    room_id: uuid.UUID,
    svc: Service,
    member: Member,
    after_rev: Annotated[int | None, Query(ge=0, le=2**62)] = None,
    wait: Annotated[int, Query(ge=0, le=20)] = 0,
) -> Response | dict:
    found = await svc.get_room(member, room_id, after_rev, wait)
    return Response(status_code=204) if found is None else found


@router.delete("/rooms/{room_id}", operation_id="gamesRoomDelete", status_code=204)
async def room_delete(room_id: uuid.UUID, svc: Service, member: Member) -> Response:
    await svc.delete(member, room_id)
    return Response(status_code=204)


@router.post("/rooms/{room_id}/join", operation_id="gamesRoomJoin", response_model=RoomOut)
async def room_join(
    room_id: uuid.UUID, svc: Service, member: Member, body: PlayersIn | None = None
) -> dict:
    return await svc.join(member, room_id, body.player_ids if body else None)


@router.post("/rooms/{room_id}/guests", operation_id="gamesRoomGuest", response_model=RoomOut)
async def room_guest(room_id: uuid.UUID, body: GuestIn, svc: Service, member: Member) -> dict:
    return await svc.add_guest(member, room_id, body)


@router.post("/rooms/{room_id}/leave", operation_id="gamesRoomLeave", status_code=204)
async def room_leave(
    room_id: uuid.UUID, svc: Service, member: Member, body: PlayersIn | None = None
) -> Response:
    await svc.leave(member, room_id, body.player_ids if body else None)
    return Response(status_code=204)


@router.patch(
    "/rooms/{room_id}/players/{player_id}", operation_id="gamesRoomPlayer", response_model=RoomOut
)
async def room_player(
    room_id: uuid.UUID, player_id: uuid.UUID, body: PlayerPatchIn, svc: Service, member: Member
) -> dict:
    return await svc.patch_player(member, room_id, player_id, body)


@router.post("/rooms/{room_id}/start", operation_id="gamesRoomStart", response_model=RoomOut)
async def room_start(room_id: uuid.UUID, svc: Service, member: Member) -> dict:
    return await svc.start(member, room_id)


@router.post("/rooms/{room_id}/actions", operation_id="gamesRoomAction", response_model=RoomOut)
async def room_action(room_id: uuid.UUID, body: ActionIn, svc: Service, member: Member) -> dict:
    return await svc.act(member, room_id, body)


@router.post("/rooms/{room_id}/again", operation_id="gamesRoomAgain", response_model=RoomOut)
async def room_again(room_id: uuid.UUID, svc: Service, member: Member) -> dict:
    return await svc.again(member, room_id)
