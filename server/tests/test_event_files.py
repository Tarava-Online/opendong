"""Shared files of an event (ADR-0009, migration 0023): the API, who may do what, the quotas,
the database below the service, the object outbox and the migration. Alice is the creator and an
admin, Dan the second admin, Bob and Carol plain members."""

import asyncio
import base64
import io
import uuid
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import yaml
from alembic import command
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.datastructures import Headers

from app.errors import ApiError
from app.events import files as service
from tests.conftest import DbEnv, admin_query, alembic_config
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, as_replica, jpeg, outcome, queued, tenant
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.test_migrations import _schema

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"
NOT_FOUND = (404, "not_found")
MIB = 1024 * 1024
QUOTA = 5 * 1024 * MIB
NOTE = b"a shared note\n"

# A row as the superuser writes it, without an object: to fill quotas or to reach states the
# rules forbid.
ROW = (
    "INSERT INTO event_files (id, group_id, event_id, uploaded_by_person_id, upload_id, "
    "upload_sha256, kind, content_type, name, byte_size, object_key) VALUES (gen_random_uuid(), "
    ":g, :e, :me, gen_random_uuid(), sha256('x'), 'file', 'application/pdf', 'a.pdf', :size, "
    "'event-files/' || gen_random_uuid() || '.pdf')"
)


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


def store(world: World):
    return world.alice.api.store


def files_url(world: World, event: dict | str, suffix: str = "", group: str | None = None) -> str:
    event_id = event if isinstance(event, str) else event["id"]
    return f"/v1/groups/{group or world.group['id']}/events/{event_id}/files{suffix}"


async def upload(
    user: User,
    world: World,
    event: dict | str,
    data: bytes = NOTE,
    name: str = "note.txt",
    upload_id: str | None = None,
    group: str | None = None,
) -> httpx.Response:
    query = f"?upload_id={upload_id or uuid.uuid4()}"
    return await user.api.client.post(
        files_url(world, event, query, group),
        files={"file": (name, data, "application/octet-stream")},
        headers=user.api.bearer(user.tokens),
    )


async def share(user: User, world: World, event: dict, data: bytes = NOTE, **more: str) -> dict:
    r = await upload(user, world, event, data, **more)
    assert r.status_code == 201, r.text
    return r.json()


async def listed(user: User, world: World, event: dict, query: str = "") -> dict:
    r = await user.get(files_url(world, event, query))
    assert r.status_code == 200, r.text
    return r.json()


async def download(user: User, world: World, event: dict, file_id: str) -> httpx.Response:
    return await user.get(files_url(world, event, f"/{file_id}/download"))


async def remove(user: User, world: World, event: dict, file_id: str) -> httpx.Response:
    return await user.delete(files_url(world, event, f"/{file_id}"))


async def file_keys(db_env: DbEnv) -> list[str]:
    rows = await admin_query(db_env.admin_url, "SELECT object_key FROM event_files ORDER BY 1")
    return [key for (key,) in rows]


async def fill(
    db_env: DbEnv, world: World, event: dict, sizes: list[int], who: str = "alice"
) -> None:
    params = {"g": world.group["id"], "e": event["id"], "me": world.pid[who]}
    await as_replica(db_env, *((ROW, params | {"size": size}) for size in sizes))


def add_params(event: dict, size: int = 10, quota: int = QUOTA, **fields: object) -> dict:
    return {
        "id": uuid.uuid4(),
        "e": event["id"],
        "u": uuid.uuid4(),
        "hash": b"h" * 32,
        "kind": "file",
        "content_type": "application/pdf",
        "name": "a.pdf",
        "size": size,
        "key": f"event-files/{uuid.uuid4()}.pdf",
        "preview": None,
        "quota": quota,
    } | fields


async def add_sql(world: World, sm: Sm, who: str, params: dict, group: dict | None = None) -> None:
    async with tenant(world, sm, who, group) as s:
        await s.execute(service._ADD, params)


# ---------------------------------------------------------------- the API
async def test_upload_list_download_and_delete(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    empty = await listed(world.bob, world, event)
    assert empty == {
        "can_upload": True,
        "upload_block": None,
        "gift_only": False,
        "used_bytes": 0,
        "quota_bytes": 200 * MIB,
        "files": [],
    }

    file = await share(world.bob, world, event, name="../Our trip.apk")
    assert (file["kind"], file["name"], file["content_type"], file["byte_size"]) == (
        "file",
        "Our trip.txt",
        "text/plain; charset=utf-8",
        len(NOTE),
    )
    assert file["preview"] is None and file["can_delete"] is True
    assert file["uploaded_by_person_id"] == world.pid["bob"]
    assert file["uploaded_by_display_name"] == "Bob"
    (key,) = await file_keys(db_env)
    assert key.startswith("event-files/") and key.endswith(".txt") and file["id"] not in key
    assert store(world).objects[key] == (NOTE, "text/plain; charset=utf-8")
    assert store(world).dispositions[key] == "attachment; filename*=UTF-8''Our%20trip.txt"

    page = await listed(world.alice, world, event)
    assert page["used_bytes"] == len(NOTE) and [f["id"] for f in page["files"]] == [file["id"]]
    assert "url" not in page["files"][0] and "object_key" not in page["files"][0]

    r = await download(world.alice, world, event, file["id"])
    assert r.status_code == 200, r.text
    link = r.json()
    assert urlsplit(link["url"]).path.lstrip("/") == key
    assert parse_qs(urlsplit(link["url"]).query) == {
        "expires": ["300"],
        "response-content-disposition": ["attachment; filename*=UTF-8''Our%20trip.txt"],
        "response-content-type": ["text/plain; charset=utf-8"],
    }
    assert (link["expires_in"], link["name"], link["byte_size"]) == (300, "Our trip.txt", len(NOTE))

    assert (await remove(world.bob, world, event, file["id"])).status_code == 204
    assert await file_keys(db_env) == [] and await queued(db_env) == []
    assert store(world).objects == {}
    assert error(await remove(world.bob, world, event, file["id"])) == NOT_FOUND
    assert error(await download(world.bob, world, event, file["id"])) == NOT_FOUND


async def test_a_photo_is_reencoded_and_gets_a_preview(world: World) -> None:
    event = await world.event(world.alice)
    file = await share(world.alice, world, event, jpeg((3000, 1500)), name="p.png")
    assert (file["kind"], file["name"], file["content_type"]) == ("photo", "p.jpg", "image/jpeg")
    ((data, content_type),) = store(world).objects.values()
    assert content_type == "image/jpeg" and len(data) == file["byte_size"]
    assert Image.open(io.BytesIO(data)).size == (2560, 1280)
    preview = base64.b64decode(file["preview"])
    assert len(preview) <= 3072
    assert max(Image.open(io.BytesIO(preview)).size) <= 32


@pytest.mark.parametrize(
    ("data", "answer"),
    [
        (b"", (400, "unsupported_file")),
        (b"\x7fELF\x02\x01\x01\x00", (400, "unsupported_file")),
        (b"PK\x03\x04" + b"\x00" * 60, (400, "unsupported_file")),
        (b"\xff\xd8\xff" + b"\x00" * 60, (400, "unsupported_image")),
        (b"a" * (service.MAX_FILE_BYTES + 1), (413, "too_large")),
    ],
    ids=["empty", "elf", "zip", "broken_photo", "too_large"],
)
async def test_a_refused_upload_stores_nothing(
    db_env: DbEnv, world: World, data: bytes, answer: tuple[int, str]
) -> None:
    event = await world.event(world.alice)
    assert error(await upload(world.alice, world, event, data)) == answer
    assert await file_keys(db_env) == [] and store(world).objects == {}


async def test_the_upload_id_makes_a_retry_safe(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice)
    upload_id = str(uuid.uuid4())
    first = await share(world.alice, world, event, upload_id=upload_id)
    r = await upload(world.alice, world, event, upload_id=upload_id)
    assert r.status_code == 200 and r.json()["id"] == first["id"]
    r = await upload(world.alice, world, event, b"other bytes", upload_id=upload_id)
    assert error(r) == (409, "upload_id_conflict")
    assert len(await file_keys(db_env)) == 1 == len(store(world).objects)

    # Also when the event takes no new file any more.
    assert (await world.alice.post(world.url(event, "/cancel"))).status_code == 200
    r = await upload(world.alice, world, event, upload_id=upload_id)
    assert r.status_code == 200 and r.json()["id"] == first["id"]
    assert error(await upload(world.alice, world, event)) == (409, "not_editable")


async def test_a_retry_after_a_delete_is_a_new_file(world: World) -> None:
    event = await world.event(world.alice)
    upload_id = str(uuid.uuid4())
    first = await share(world.alice, world, event, upload_id=upload_id)
    assert (await remove(world.alice, world, event, first["id"])).status_code == 204
    assert (await share(world.alice, world, event, upload_id=upload_id))["id"] != first["id"]


@pytest.mark.parametrize("status", ["draft", "scheduled", "finalized", "cancelled"])
async def test_the_status_decides_the_upload_only(db_env: DbEnv, world: World, status: str) -> None:
    event = await world.event(world.alice, status=status)
    r = await upload(world.alice, world, event)
    allowed = status in ("scheduled", "finalized")
    if allowed:
        assert r.status_code == 201, r.text
    else:
        assert error(r) == (409, "not_editable")
        await fill(db_env, world, event, [10])
    page = await listed(world.alice, world, event)
    assert page["can_upload"] is allowed
    (file,) = page["files"]
    assert (await download(world.alice, world, event, file["id"])).status_code == 200
    assert (await remove(world.alice, world, event, file["id"])).status_code == 204


async def test_an_event_tells_when_others_shared_files(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    other = await world.event(world.alice, ("alice", "bob"))

    async def times(user: User) -> list[str]:
        base = f"/v1/groups/{world.group['id']}/events"
        detail = (await user.get(f"{base}/{event['id']}")).json()["recent_file_times"]
        cards = {e["id"]: e["recent_file_times"] for e in (await user.get(base)).json()}
        # A file of one event is no news of another.
        assert cards[other["id"]] == [] and cards[event["id"]] == detail
        return detail

    assert await times(world.alice) == []
    files = [await share(world.bob, world, event) for _ in range(3)]
    await share(world.alice, world, event)
    # Newest first, only what others added, and with the exact time of the list.
    assert await times(world.alice) == [f["created_at"] for f in reversed(files)]
    assert len(await times(world.bob)) == 1
    monkeypatch.setattr("app.events.service.RECENT_FILES", 2)
    assert await times(world.alice) == [f["created_at"] for f in files[:0:-1]]
    assert (await remove(world.bob, world, event, files[2]["id"])).status_code == 204
    assert await times(world.alice) == [f["created_at"] for f in files[1::-1]]
    # Who does not attend sees neither the event nor its files.
    r = await world.carol.get(f"/v1/groups/{world.group['id']}/events")
    assert event["id"] not in {e["id"] for e in r.json()}


async def test_who_uploads_and_who_deletes(world: World) -> None:
    # Alice organizes without attending; Dan is an admin who attends.
    event = await world.event(world.alice, ("bob", "carol", "dan"))
    assert error(await upload(world.alice, world, event)) == (403, "not_attendee")
    assert (await listed(world.alice, world, event))["can_upload"] is False
    files = [await share(world.bob, world, event) for _ in range(3)]
    r = await remove(world.carol, world, event, files[0]["id"])
    assert error(r) == (403, "not_file_editor")
    assert [f["can_delete"] for f in (await listed(world.carol, world, event))["files"]] == [
        False,
        False,
        False,
    ]
    for user, file in zip((world.bob, world.alice, world.dan), files, strict=True):
        assert (await remove(user, world, event, file["id"])).status_code == 204


async def test_who_does_not_see_the_event_gets_404_on_every_route(
    db_env: DbEnv, world: World
) -> None:
    event = await world.event(world.bob, ("bob",))
    file = await share(world.bob, world, event)
    before = await file_keys(db_env)
    # A plain member and an admin who do not attend; a user of another group, also through
    # their own group.
    for user, group in (
        (world.carol, None),
        (world.dan, None),
        (world.eve, None),
        (world.eve, world.other["id"]),
    ):
        url = files_url(world, event, group=group)
        assert error(await user.get(url)) == NOT_FOUND
        assert error(await upload(user, world, event, group=group)) == NOT_FOUND
        assert error(await user.get(f"{url}/{file['id']}/download")) == NOT_FOUND
        assert error(await user.delete(f"{url}/{file['id']}")) == NOT_FOUND
    assert error(await upload(world.bob, world, UNKNOWN)) == NOT_FOUND
    assert error(await download(world.bob, world, event, UNKNOWN)) == NOT_FOUND
    assert error(await remove(world.bob, world, event, UNKNOWN)) == NOT_FOUND
    # A file of another event is not of this one.
    other = await world.event(world.bob, ("bob",))
    assert error(await download(world.bob, world, other, file["id"])) == NOT_FOUND
    assert error(await remove(world.bob, world, other, file["id"])) == NOT_FOUND
    assert await file_keys(db_env) == before and len(store(world).objects) == 1


def test_the_tests_above_cover_every_file_operation() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    operations = {
        op["operationId"]
        for item in spec["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and "files" in op.get("tags", [])
    }
    assert operations == {
        "eventFilesList",
        "eventFileCreate",
        "eventFileDownload",
        "eventFileDelete",
        "mediaGet",  # tests/test_storage_encrypted.py
    }


async def test_the_list_is_paged_newest_first(world: World) -> None:
    event = await world.event(world.alice)
    ids = [(await share(world.alice, world, event))["id"] for _ in range(3)]
    r = await world.alice.get(files_url(world, event, "?limit=2"))
    assert [f["id"] for f in r.json()["files"]] == ids[:0:-1]
    cursor = r.headers["next-cursor"]
    r = await world.alice.get(files_url(world, event, f"?limit=2&cursor={cursor}"))
    assert [f["id"] for f in r.json()["files"]] == ids[:1]
    assert "next-cursor" not in r.headers
    r = await world.alice.get(files_url(world, event, "?cursor=nonsense"))
    assert error(r) == (400, "invalid_cursor")


async def test_every_refusal_comes_before_the_body_is_read(
    db_env: DbEnv, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    draft = await world.event(world.alice, status="draft")
    full = await world.event(world.alice)
    await fill(db_env, world, full, [20 * MIB] * 10)

    async def receive(request):
        raise AssertionError("the body was read")

    monkeypatch.setattr("app.events.file_routes.receive", receive)
    assert error(await upload(world.eve, world, event)) == NOT_FOUND
    assert error(await upload(world.bob, world, event)) == NOT_FOUND
    assert error(await upload(world.alice, world, draft)) == (409, "not_editable")
    assert error(await upload(world.alice, world, full)) == (409, "event_storage_full")


async def test_a_server_quota_of_zero_switches_uploads_off(make_api) -> None:
    api = await make_api(clock=FixedClock(), files_server_quota_bytes=0)
    world = await make_world(Users(api))
    event = await world.event(world.alice)
    assert error(await upload(world.alice, world, event)) == (409, "server_storage_full")


async def test_a_refusal_at_commit_leaves_no_object(db_env: DbEnv, make_api) -> None:
    # The check before the body sees only the length of the request.
    api = await make_api(clock=FixedClock(), files_server_quota_bytes=5)
    world = await make_world(Users(api))
    event = await world.event(world.alice)
    r = await upload(world.alice, world, event, b"x" * 100)
    assert error(r) == (409, "server_storage_full")
    assert await file_keys(db_env) == [] and await queued(db_env) == []
    assert store(world).objects == {}


async def test_the_store_being_down_is_503(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice)
    store(world).fail = True
    assert error(await upload(world.alice, world, event)) == (503, "unavailable")
    assert await file_keys(db_env) == [] and len(await queued(db_env)) == 1


async def test_the_rate_limits(world: World) -> None:
    event = await world.event(world.alice)
    file = await share(world.alice, world, event)
    redis = world.alice.api.redis
    await redis.set(f"od:rl:file-upload:usr:{world.alice.id}", 200, ex=3600)
    await redis.set(f"od:rl:file-download:usr:{world.alice.id}", 600, ex=3600)
    assert error(await upload(world.alice, world, event)) == (429, "rate_limited")
    r = await download(world.alice, world, event, file["id"])
    assert error(r) == (429, "rate_limited")
    # Deleting is never limited.
    assert (await remove(world.alice, world, event, file["id"])).status_code == 204


async def test_the_upload_slots(world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    slots = world.alice.api.app.state.event_files.slots
    here = "203.0.113.9"  # the address of the test client
    with slots.take(uuid.UUID(world.alice.id), "198.51.100.1"):  # one per user
        assert error(await upload(world.alice, world, event)) == (503, "unavailable")
        await share(world.bob, world, event)
        with (
            slots.take(uuid.uuid4(), "198.51.100.2"),
            slots.take(uuid.uuid4(), "198.51.100.3"),
        ):  # three together
            assert error(await upload(world.bob, world, event)) == (503, "unavailable")
    with slots.take(uuid.uuid4(), here):
        await share(world.bob, world, event)
        with slots.take(uuid.uuid4(), here):  # two per address
            assert error(await upload(world.bob, world, event)) == (503, "unavailable")
    assert slots.users == {}
    await share(world.alice, world, event)


class SlowRequest:
    """A multipart request whose body arrives in ``(delay, piece)`` steps."""

    headers = Headers({"content-type": "multipart/form-data; boundary=b"})

    def __init__(self, steps: Iterable[tuple[float, bytes]]) -> None:
        self.steps = steps

    async def stream(self) -> AsyncIterator[bytes]:
        for delay, piece in self.steps:
            await asyncio.sleep(delay)
            yield piece


PART = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'


async def test_a_body_that_keeps_coming_is_received(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "STALL_SECONDS", 1)
    steps = [(0.01, PART), (0.01, b"hello"), (0.01, b"\r\n--b--\r\n")]
    received = await service.receive(SlowRequest(steps))
    assert (received.data, received.name) == (b"hello", "a.txt")


@pytest.mark.parametrize(
    ("limits", "steps"),
    [
        ({"STALL_SECONDS": 0.05}, [(0, PART), (5, b"late")]),
        # A byte at a time: never stalled, but far below the rate after the grace time.
        ({"STALL_SECONDS": 1, "RATE_GRACE_SECONDS": 0.1}, [(0, PART), *[(0.02, b"x")] * 200]),
    ],
    ids=["stalled", "too_slow"],
)
async def test_a_stalled_or_slow_body_is_given_up(
    monkeypatch: pytest.MonkeyPatch, limits: dict, steps: list
) -> None:
    for name, value in limits.items():
        monkeypatch.setattr(service, name, value)
    with pytest.raises(ApiError) as excinfo:
        await service.receive(SlowRequest(steps))
    assert (excinfo.value.status, excinfo.value.code) == (503, "unavailable")


# ---------------------------------------------------------------- account, export, deletion
async def test_files_stay_when_their_uploader_deletes_the_account(
    db_env: DbEnv, world: World
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    file = await share(world.bob, world, event)
    r = await world.bob.get("/v1/me/export")
    assert r.status_code == 200, r.text
    (exported,) = r.json()["files_uploaded"]
    assert (exported["file_id"], exported["name"], exported["byte_size"], exported["kind"]) == (
        file["id"],
        "note.txt",
        len(NOTE),
        "file",
    )
    assert (exported["group_id"], exported["event_id"]) == (world.group["id"], event["id"])
    assert (await world.alice.get("/v1/me/export")).json()["files_uploaded"] == []

    r = await world.bob.delete_account(confirm_balance=True)
    assert r.status_code in (200, 204), r.text
    (kept,) = (await listed(world.alice, world, event))["files"]
    assert kept["id"] == file["id"] and kept["uploaded_by_display_name"] is None
    assert await queued(db_env) == [] and len(store(world).objects) == 1
    assert (await remove(world.alice, world, event, file["id"])).status_code == 204


async def test_a_deleted_draft_queues_its_files(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, status="draft")
    await fill(db_env, world, event, [10, 20])
    keys = await file_keys(db_env)
    assert (await world.alice.delete(world.url(event))).status_code == 204
    assert await file_keys(db_env) == [] and await queued(db_env) == keys


@pytest.mark.parametrize("path", ["leave", "removal", "account"])
async def test_a_draft_that_goes_with_its_organizer_queues_its_files(
    db_env: DbEnv, world: World, path: str
) -> None:
    event = await world.event(world.bob, ("bob",), status="draft")
    await fill(db_env, world, event, [10], who="bob")
    keys = await file_keys(db_env)
    if path == "leave":
        r = await world.bob.leave(world.group)
    elif path == "removal":
        r = await world.alice.remove(world.group, world.pid["bob"])
    else:
        r = await world.bob.delete_account()
    assert r.status_code in (200, 204), r.text
    assert await file_keys(db_env) == [] and await queued(db_env) == keys


async def test_a_failed_delete_stays_in_the_outbox(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice)
    file = await share(world.alice, world, event)
    (key,) = await file_keys(db_env)
    store(world).fail = True
    assert (await remove(world.alice, world, event, file["id"])).status_code == 204
    assert await queued(db_env) == [key]
    store(world).fail = False
    assert await world.alice.api.app.state.event_files.deletes.sweep_once() == 1
    assert store(world).objects == {} and await queued(db_env) == []


# ---------------------------------------------------------------- the quotas below the service
async def _race(world: World, sm: Sm, events: list[dict], **params: object) -> list:
    """Three uploads at once, by Alice, Bob and Carol."""
    return await asyncio.gather(
        *(
            outcome(add_sql(world, sm, who, add_params(event, **params)))
            for who, event in zip(("alice", "bob", "carol"), events, strict=True)
        )
    )


EVERYBODY = ("alice", "bob", "carol")


async def test_the_event_quota_is_never_passed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The concurrent uploads of each test below meet at the edge of one limit."""
    event = await world.event(world.alice, EVERYBODY)
    await fill(db_env, world, event, [20 * MIB] * 9 + [20 * MIB - 10])
    results = await _race(world, app_sessionmaker, [event] * 3)
    assert sorted(results, key=str) == [None, *["opendong_file_event_full"] * 2]


async def test_the_file_count_is_never_passed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, EVERYBODY)
    await fill(db_env, world, event, [1] * 499)
    results = await _race(world, app_sessionmaker, [event] * 3)
    assert sorted(results, key=str) == [None, *["opendong_file_limit"] * 2]


async def test_the_group_quota_is_never_passed(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    events = [await world.event(world.alice, EVERYBODY) for _ in range(3)]
    bulk = await world.event(world.alice)
    await fill(db_env, world, bulk, [20 * MIB] * 51 + [4 * MIB - 10])
    results = await _race(world, app_sessionmaker, events)
    assert sorted(results, key=str) == [None, *["opendong_file_group_full"] * 2]


async def test_the_server_quota_is_never_passed_across_groups(
    world: World, app_sessionmaker: Sm
) -> None:
    mine = await world.event(world.alice)
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events",
        {"name": "x", "start_date": mine["start_date"], "attendees": world.attendees("eve")},
    )
    assert r.status_code == 201, r.text
    theirs = r.json()
    r = await world.eve.post(f"/v1/groups/{world.other['id']}/events/{theirs['id']}/publish")
    assert r.status_code == 200, r.text
    results = await asyncio.gather(
        outcome(add_sql(world, app_sessionmaker, "alice", add_params(mine, quota=10))),
        outcome(add_sql(world, app_sessionmaker, "eve", add_params(theirs, quota=10), world.other)),
    )
    assert sorted(results, key=str) == [None, "opendong_file_server_full"]


# ---------------------------------------------------------------- below the service
async def test_the_application_role_only_reads(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.bob, ("bob", "carol"))
    await share(world.bob, world, event)
    count = text("SELECT count(*) FROM event_files")
    for who, seen in (("bob", 1), ("carol", 1), ("alice", 0), ("dan", 0)):
        async with tenant(world, app_sessionmaker, who) as s:
            assert (await s.execute(count)).scalar_one() == seen
            usage = await s.execute(service._USAGE, {"e": event["id"], "size": 1, "quota": 10})
            assert len(usage.all()) == seen
    async with tenant(world, app_sessionmaker, "eve", world.other) as s:
        assert (await s.execute(count)).scalar_one() == 0
    async with app_sessionmaker() as s, s.begin():  # no setting at all
        assert (await s.execute(count)).scalar_one() == 0
    async with app_sessionmaker() as s, s.begin():  # empty settings match no row
        await s.execute(
            text("SELECT set_config('app.user_id', '', true), set_config('app.group_id', '', true)")
        )
        assert (await s.execute(count)).scalar_one() == 0
    row = {"g": world.group["id"], "e": event["id"], "me": world.pid["bob"], "size": 1}
    for statement, params in (
        (ROW, row),
        ("DELETE FROM event_files", {}),
        ("UPDATE event_files SET name = 'b.pdf'", {}),
    ):
        with pytest.raises(DBAPIError) as excinfo:
            async with tenant(world, app_sessionmaker, "bob") as s:
                await s.execute(text(statement), params)
        assert "permission denied" in str(excinfo.value.orig)
    assert len(await file_keys(db_env)) == 1


async def test_the_functions_judge_the_caller(world: World, app_sessionmaker: Sm) -> None:
    event = await world.event(world.bob, ("bob", "carol"))
    draft = await world.event(world.bob, ("bob",), status="draft")
    file = await share(world.bob, world, event)
    for who, target, name in (
        ("alice", event, "opendong_file_not_found"),
        ("bob", draft, "opendong_file_not_editable"),
    ):
        assert await outcome(add_sql(world, app_sessionmaker, who, add_params(target))) == name

    async def drop(who: str) -> None:
        async with tenant(world, app_sessionmaker, who) as s:
            await s.execute(service._REMOVE, {"e": event["id"], "f": file["id"]})

    assert await outcome(drop("carol")) == "opendong_file_not_editor"
    assert await outcome(drop("dan")) == "opendong_file_not_found"
    assert await outcome(drop("bob")) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"key": f"receipts/{uuid.uuid4()}.jpg"},
        {"key": f"event-files/{uuid.uuid4()}.txt"},  # not the extension of the type
        {"name": "a.txt"},
        {"name": "pdf"},
        {"name": "a/b.pdf"},
        {"name": "a\nb.pdf"},
        {"preview": b"x"},  # only a photo has one
        {"kind": "music"},
    ],
    ids=str,
)
async def test_the_checks_of_a_row(world: World, app_sessionmaker: Sm, fields: dict) -> None:
    event = await world.event(world.alice)
    with pytest.raises(DBAPIError) as excinfo:
        await add_sql(world, app_sessionmaker, "alice", add_params(event, **fields))
    assert "check constraint" in str(excinfo.value.orig)


async def test_a_row_never_changes(db_env: DbEnv, world: World) -> None:
    await share(world.alice, world, await world.event(world.alice))
    with pytest.raises(DBAPIError, match="a shared file never changes"):
        await admin_query(db_env.admin_url, "UPDATE event_files SET byte_size = 1")


@pytest.mark.parametrize(
    ("signature", "definer", "app_may_run"),
    [
        ("event_files_guard()", False, False),
        ("event_files_queue_object()", False, False),
        ("app_event_file_usage(uuid, bigint, bigint)", True, True),
        (
            "event_file_add(uuid, uuid, uuid, bytea, text, text, text, integer, text, bytea, "
            "bigint)",
            True,
            True,
        ),
        ("event_file_remove(uuid, uuid)", True, True),
        ("my_event_file_export()", True, True),
        ("object_delete_pending(integer)", True, True),
    ],
)
async def test_the_functions_of_0023(
    db_env: DbEnv, signature: str, definer: bool, app_may_run: bool
) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.oid = to_regprocedure(:s)",
        s=signature,
    ) == [
        ("opendong_owner", definer, ["search_path=pg_catalog, public, pg_temp"], app_may_run, False)
    ]


# ---------------------------------------------------------------- the migration
async def test_the_downgrade_refuses_while_a_file_exists(db_env: DbEnv, world: World) -> None:
    await share(world.alice, world, await world.event(world.alice))
    schema = await asyncio.to_thread(_schema, db_env.admin_url)
    keys = await file_keys(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        await asyncio.to_thread(
            command.downgrade, alembic_config(db_env.owner_url), "0022_media_gating"
        )
    assert "cannot downgrade 0023_event_files" in str(excinfo.value)
    assert await asyncio.to_thread(_schema, db_env.admin_url) == schema
    assert await file_keys(db_env) == keys
    assert await admin_query(db_env.admin_url, "SELECT version_num FROM alembic_version") == [
        ("0029_adult_confirmation",)
    ]


def _pending(url: str) -> list[tuple]:
    return asyncio.run(
        admin_query(
            url,
            "SELECT prosrc, proconfig, proacl::text FROM pg_proc "
            "WHERE proname = 'object_delete_pending'",
        )
    )


@pytest.mark.usefixtures("no_receipts")
def test_event_files_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url
    # Everything up to 0022 built again: what the downgrade of 0023 has to restore.
    command.downgrade(cfg, "0003_profile")
    command.upgrade(cfg, "0022_media_gating")
    before, function = _schema(url), _pending(url)
    command.upgrade(cfg, "0023_event_files")
    after, new = _schema(url), _pending(url)
    for part in ("functions", "triggers", "policies", "table_grants", "indexes"):
        assert after[part] != before[part], part
    assert new[0][0] != function[0][0] and new[0][1:] == function[0][1:]
    for _ in range(2):
        command.downgrade(cfg, "0022_media_gating")
        assert _schema(url) == before and _pending(url) == function
        command.upgrade(cfg, "0023_event_files")
        assert _schema(url) == after and _pending(url) == new
    command.upgrade(cfg, "head")
