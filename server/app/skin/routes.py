"""/v1/skin: the seasonal skin of this server. Public: the login screen wears it too, and the
request carries nothing about the user."""

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.auth.deps import request_ip
from app.errors import ApiError
from app.skin.loader import Skin
from app.skin.schemas import SkinOut

router = APIRouter(prefix="/v1/skin", tags=["appearance"])

# Requests per window of seconds; one carrier address has many phones. A phone downloads the
# picture once per skin and it is thousands of times the size of the request, so it has less.
PER_IP = (120, 60)
PICTURES_PER_IP = (30, 60)


async def _current(request: Request, name: str, limit: tuple[int, int]) -> Skin | None:
    await request.app.state.auth.limiter.hit(name, request_ip(request), *limit)
    return await run_in_threadpool(request.app.state.skin.current)


@router.get("", operation_id="skinCurrent", response_model=SkinOut)
async def current(request: Request) -> dict:
    """The skin and the days it is meant for; ``null`` when the operator offers none."""
    skin = await _current(request, "skin:ip", PER_IP)
    return {"skin": skin.body if skin else None}


@router.get("/banner/{sha256}", operation_id="skinBanner", response_class=Response)
async def banner(sha256: str, request: Request) -> Response:
    """The picture of the current skin, by its SHA-256; 404 for any other."""
    skin = await _current(request, "skin-picture:ip", PICTURES_PER_IP)
    if skin is None or skin.picture is None or skin.picture.sha256 != sha256:
        raise ApiError(404, "not_found")
    return Response(skin.picture.data, media_type=skin.picture.media_type)
