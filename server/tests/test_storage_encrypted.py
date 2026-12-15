"""Encryption of stored objects (ADR-0015): format, store, download route and conversion."""

import asyncio
import io
import logging
import socket
import threading
from collections import Counter
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import uvicorn
from botocore.exceptions import ClientError
from fastapi import FastAPI
from starlette.requests import ClientDisconnect

from app.errors import install_error_handlers
from app.security import SecurityHeadersMiddleware
from app.settings import Settings
from app.storage import ObjectStoreError, encrypt, media_routes
from app.storage.encrypted import EncryptedObjectStore
from app.storage.s3 import S3ObjectStore
from app.storage.sealed import (
    CHUNK,
    HEADER,
    MAGIC,
    MediaKeyError,
    MediaKeys,
    MediaLink,
    SealError,
)
from app.storage.setup import StorageConfigError, build_s3_store, build_store
from tests.conftest import S3_SETTINGS

KEY_A, KEY_B = "a1" * 32, "b2" * 32
NAME = "avatars/0b0e5a39-6b0b-4f0c-9a51-6a1b7c1f6a11.jpg"
FILE = "event-files/0b0e5a39-6b0b-4f0c-9a51-6a1b7c1f6a11.pdf"
PUBLIC = "https://api.example.org"
TAG = 16


class Body(io.BytesIO):
    """Gives less than asked for, as a network does."""

    def read(self, amt: int | None = None) -> bytes:
        return super().read(amt if amt is None else min(amt, 100_000))


class FakeClient:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.bodies: list[Body] = []
        self.error: Exception | None = None

    def put_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> None:
        self.objects[Key] = kwargs

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if self.error:
            raise self.error
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": Key}}, "GetObject")
        data = self.objects[Key]["Body"]
        self.bodies.append(Body(data))
        return {"Body": self.bodies[-1], "ContentLength": len(data)}

    def get_paginator(self, operation: str) -> "FakeClient":
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Bucket: str) -> list[dict[str, Any]]:
        return [{"Contents": [{"Key": key}]} for key in self.objects] + [{}]


def _settings(**extra: Any) -> Settings:
    return Settings(database_url="postgresql://u:p@127.0.0.1:1/db", **(S3_SETTINGS | extra))


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def store(client: FakeClient) -> EncryptedObjectStore:
    built = build_store(_settings(media_keys=KEY_A, public_url=PUBLIC + "/"))
    assert isinstance(built, EncryptedObjectStore)
    built.inner.client = built.inner.upload_client = client
    return built


@pytest.fixture
def http(store: EncryptedObjectStore) -> httpx.AsyncClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(media_routes.router)
    app.state.auth = SimpleNamespace(store=store, trusted_proxy_hops=0, client_ip_header=None)
    app.state.media_downloads = Counter()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC)
    client.app = app  # type: ignore[attr-defined]
    return client


# ---------------------------------------------------------------------- format
@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK, 3 * CHUNK + 7])
def test_content_survives_and_is_not_readable(size: int) -> None:
    keys = MediaKeys(KEY_A)
    plain = (b"\xff\xd8\xff secret picture " * (size // 17 + 1))[:size]
    sealed = keys.seal(NAME, plain)
    assert keys.unseal(NAME, sealed) == plain
    assert b"secret" not in sealed
    assert sealed != keys.seal(NAME, plain)  # a new data key every time


def _sealed() -> bytes:
    return MediaKeys(KEY_A).seal(NAME, bytes(2 * CHUNK + 9))


BLOCK = CHUNK + TAG


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d[:-1],
        lambda d: d + b"x",
        lambda d: d[: HEADER + BLOCK],  # cut at the end of a chunk
        lambda d: d[: HEADER + 2 * BLOCK],
        lambda d: d[:HEADER],
        lambda d: d[: HEADER - 1],
        lambda d: b"",
        lambda d: (
            d[:HEADER]
            + d[HEADER + BLOCK : HEADER + 2 * BLOCK]
            + d[HEADER : HEADER + BLOCK]
            + d[HEADER + 2 * BLOCK :]
        ),  # two chunks swapped
        lambda d: d[: HEADER + 5] + bytes([d[HEADER + 5] ^ 1]) + d[HEADER + 6 :],
        lambda d: d[:30] + bytes([d[30] ^ 1]) + d[31:],  # the wrapped key
        lambda d: b"\xff\xd8\xff plain jpeg" * 30,
    ],
)
def test_changed_objects_are_refused(change: Any) -> None:
    with pytest.raises(SealError):
        MediaKeys(KEY_A).unseal(NAME, change(_sealed()))


def test_an_object_moved_to_another_name_is_refused() -> None:
    with pytest.raises(SealError):
        MediaKeys(KEY_A).unseal(FILE, _sealed())


def test_keys_can_be_replaced() -> None:
    old = MediaKeys(KEY_A).seal(NAME, b"photo")
    both = MediaKeys(f"{KEY_B}\n{KEY_A}\n")
    assert both.unseal(NAME, old) == b"photo"
    assert not both.is_current(old)
    new = both.seal(NAME, b"photo")
    assert both.is_current(new)
    assert MediaKeys(KEY_B).unseal(NAME, new) == b"photo"
    with pytest.raises(SealError, match="unknown media key"):
        MediaKeys(KEY_B).unseal(NAME, old)


@pytest.mark.parametrize("text", ["", "zz" * 32, "a1" * 31, "a1" * 33, f"{KEY_A}\nsecret"])
def test_bad_keys_are_refused_without_echoing_them(text: str) -> None:
    with pytest.raises(MediaKeyError) as info:
        MediaKeys(text)
    assert "secret" not in str(info.value) and "a1a1" not in str(info.value)


# ---------------------------------------------------------------------- tokens
def test_tokens_are_opaque_and_expire(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = MediaKeys(KEY_A)
    link = MediaLink(FILE, "application/pdf", "attachment; filename*=UTF-8''secret.pdf")
    token = keys.token(link, 300)
    assert keys.read_token(token) == link
    assert MediaKeys(f"{KEY_B}\n{KEY_A}").read_token(token) == link
    assert MediaKeys(KEY_B).read_token(token) is None
    assert "/" not in token and "=" not in token
    for bad in ("", "x", "é", "!" * 80, token[:-2], token + "AAAA", "A" + token[1:] + "A"):
        assert keys.read_token(bad) is None
    now = __import__("time").time()
    monkeypatch.setattr("app.storage.sealed.time.time", lambda: now + 301)
    assert keys.read_token(token) is None


# ---------------------------------------------------------------------- store and route
async def test_the_store_gets_no_plain_content_type_or_name(
    store: EncryptedObjectStore, client: FakeClient
) -> None:
    await store.put(FILE, b"%PDF secret", "application/pdf", "attachment; filename*=UTF-8''me.pdf")
    stored = client.objects[FILE]
    assert stored["Body"].startswith(MAGIC) and b"secret" not in stored["Body"]
    assert stored["ContentType"] == "application/octet-stream"
    assert stored["ContentDisposition"] == "attachment"


async def test_a_download_through_the_route(
    store: EncryptedObjectStore, client: FakeClient, http: httpx.AsyncClient
) -> None:
    plain = bytes(range(256)) * 3000  # several chunks
    await store.put(FILE, plain, "application/pdf", "attachment; filename*=UTF-8''me.pdf")
    disposition = "attachment; filename*=UTF-8''%DB%8C.pdf"
    url = store.presigned_get_url(
        FILE, 300, content_disposition=disposition, content_type="application/pdf"
    )
    assert url.startswith(PUBLIC + "/v1/media/") and "event-files" not in url
    answer = await http.get(url)
    assert answer.status_code == 200 and answer.content == plain
    assert answer.headers["content-length"] == str(len(plain))
    assert answer.headers["content-type"] == "application/pdf"
    assert answer.headers["content-disposition"] == disposition
    assert all(body.closed for body in client.bodies)
    assert not http.app.state.media_downloads  # type: ignore[attr-defined]


async def test_an_image_url_says_jpeg(store: EncryptedObjectStore, http: httpx.AsyncClient) -> None:
    await store.put(NAME, b"\xff\xd8", "image/jpeg")
    answer = await http.get(store.presigned_get_url(NAME, 300))
    assert answer.headers["content-type"] == "image/jpeg"
    assert "content-disposition" not in answer.headers


async def test_every_url_of_an_object_has_the_same_version(
    store: EncryptedObjectStore, http: httpx.AsyncClient
) -> None:
    await store.put(NAME, b"photo", "image/jpeg")
    first, second = (httpx.URL(store.presigned_get_url(NAME, 300)) for _ in range(2))
    assert first.path != second.path
    version = first.params["v"]
    assert version == second.params["v"] and len(version) == 32
    assert version != httpx.URL(store.presigned_get_url(FILE, 300)).params["v"]
    # It is no permission: the token alone decides.
    assert (await http.get(f"{PUBLIC}/v1/media/nonsense?v={version}")).status_code == 404
    assert (await http.get(str(first.copy_remove_param("v")))).status_code == 200


async def test_bad_expired_and_vanished_are_not_found(
    store: EncryptedObjectStore, http: httpx.AsyncClient
) -> None:
    await store.put(NAME, b"photo", "image/jpeg")
    for url in (
        f"{PUBLIC}/v1/media/nonsense",
        store.presigned_get_url(NAME, -1),
        store.presigned_get_url(FILE, 300),  # no such object
    ):
        answer = await http.get(url)
        assert (answer.status_code, answer.json()) == (404, {"error": "not_found"})
    assert not http.app.state.media_downloads  # type: ignore[attr-defined]


async def test_without_encryption_the_route_finds_nothing(
    store: EncryptedObjectStore, http: httpx.AsyncClient
) -> None:
    http.app.state.auth.store = store.inner  # type: ignore[attr-defined]
    assert (await http.get(store.presigned_get_url(NAME, 300))).status_code == 404


async def test_plain_and_unreadable_objects_are_never_served(
    store: EncryptedObjectStore,
    client: FakeClient,
    http: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="opendong.storage")
    url = store.presigned_get_url(NAME, 300)
    for data in (b"\xff\xd8 planted" * 30, MediaKeys(KEY_B).seal(NAME, b"x")):
        client.objects[NAME] = {"Body": data}
        answer = await http.get(url)
        assert (answer.status_code, answer.json()) == (503, {"error": "unavailable"})
    client.error = OSError("https://store.invalid avatars/")
    assert (await http.get(url)).status_code == 503
    assert all(body.closed for body in client.bodies)
    assert not http.app.state.media_downloads  # type: ignore[attr-defined]
    assert "avatars/" not in caplog.text and "store.invalid" not in caplog.text


async def test_a_change_after_the_first_chunk_breaks_the_download_off(
    store: EncryptedObjectStore, client: FakeClient, http: httpx.AsyncClient
) -> None:
    await store.put(FILE, bytes(3 * CHUNK), "application/pdf")
    data = client.objects[FILE]["Body"]
    client.objects[FILE]["Body"] = data[:-1] + bytes([data[-1] ^ 1])
    with pytest.raises(ObjectStoreError):
        await http.get(store.presigned_get_url(FILE, 300))
    assert client.bodies[-1].closed
    assert not http.app.state.media_downloads  # type: ignore[attr-defined]


async def test_downloads_are_bounded(store: EncryptedObjectStore, http: httpx.AsyncClient) -> None:
    await store.put(NAME, b"photo", "image/jpeg")
    url = store.presigned_get_url(NAME, 300)
    running = http.app.state.media_downloads  # type: ignore[attr-defined]
    for others, status in (
        ({"192.0.2.1": media_routes.MAX_DOWNLOADS}, 503),
        ({"127.0.0.1": media_routes.MAX_DOWNLOADS_PER_ADDRESS}, 503),
        ({"192.0.2.1": media_routes.MAX_DOWNLOADS_PER_ADDRESS}, 200),
    ):
        running.clear()
        running.update(others)
        assert (await http.get(url)).status_code == status
        assert running == others


async def test_closing_never_waits_for_a_stalled_read(
    store: EncryptedObjectStore, client: FakeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    stall, reading, go_on = threading.Event(), threading.Event(), threading.Event()
    closed = asyncio.Event()

    class StallingBody(Body):
        def read(self, amt: int | None = None) -> bytes:
            if stall.is_set():
                reading.set()
                assert go_on.wait(10)
            return super().read(amt)

        def close(self) -> None:
            super().close()
            closed.set()

    monkeypatch.setitem(globals(), "Body", StallingBody)
    await store.put(FILE, bytes(3 * CHUNK), "application/pdf")
    media = await store.open(FILE)
    assert media is not None
    await media.next_chunk()
    stall.set()
    waiting = asyncio.create_task(media.next_chunk())
    assert await asyncio.to_thread(reading.wait, 10)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    media.close()
    assert not closed.is_set()  # the thread still reads it
    go_on.set()
    await asyncio.wait_for(closed.wait(), 10)


async def test_a_client_that_stops_reading_loses_its_place(
    store: EncryptedObjectStore,
    client: FakeClient,
    http: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media_routes, "STALL_SECONDS", 0.05)
    await store.put(NAME, b"photo", "image/jpeg")
    app = http.app  # type: ignore[attr-defined]
    url = httpx.URL(store.presigned_get_url(NAME, 300))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "path": url.path,
        "raw_path": url.path.encode(),
        "query_string": url.query,
        "root_path": "",
        "scheme": "https",
        "headers": [],
        "client": ("192.0.2.1", 1),
        "server": ("api.example.org", 443),
    }

    async def receive() -> dict[str, Any]:
        await asyncio.Event().wait()
        raise AssertionError

    async def send(message: Any) -> None:
        if message["type"] == "http.response.body":
            await asyncio.Event().wait()

    async with asyncio.timeout(10):
        with pytest.raises(ClientDisconnect):
            await app(scope, receive, send)
    assert client.bodies[-1].closed
    assert not app.state.media_downloads


@pytest.mark.parametrize("limit", ["STALL_SECONDS", "DOWNLOAD_SECONDS"])
async def test_a_stalled_connection_is_dropped_by_the_real_server(
    store: EncryptedObjectStore,
    http: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
) -> None:
    """Not only the place: the socket and its buffer have to go too."""
    monkeypatch.setattr(media_routes, limit, 0.3)
    await store.put(FILE, bytes(20 * 1024 * 1024), "application/pdf")
    path = store.presigned_get_url(FILE, 300).removeprefix(PUBLIC)
    app = SecurityHeadersMiddleware(http.app)  # type: ignore[attr-defined]
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_config=None))
    serving = asyncio.create_task(server.serve([listener]))
    client = socket.socket()
    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    client.setblocking(False)
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(20):
            await loop.sock_connect(client, listener.getsockname())
            await loop.sock_sendall(client, f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            while not server.server_state.connections:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
            while server.server_state.connections:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        assert not http.app.state.media_downloads  # type: ignore[attr-defined]
    finally:
        client.close()
        server.should_exit = True
        await serving


@pytest.mark.parametrize(
    ("address", "counted"),
    [
        ("192.0.2.7", "192.0.2.7"),
        ("2001:db8:1:2:3::4", "2001:db8:1:2::/64"),
        ("fe80::1%eth0", "fe80::/64"),
    ],
)
async def test_an_ipv6_host_counts_once(
    store: EncryptedObjectStore,
    http: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    address: str,
    counted: str,
) -> None:
    monkeypatch.setattr(media_routes, "request_ip", lambda request: address)
    await store.put(NAME, b"photo", "image/jpeg")
    running = http.app.state.media_downloads  # type: ignore[attr-defined]
    running[counted] = media_routes.MAX_DOWNLOADS_PER_ADDRESS
    assert (await http.get(store.presigned_get_url(NAME, 300))).status_code == 503


def test_the_access_log_holds_no_token() -> None:
    media_routes.hide_tokens_in_access_log()
    media_routes.hide_tokens_in_access_log()
    log = logging.getLogger("uvicorn.access")
    (hide,) = (f for f in log.filters if isinstance(f, media_routes.HideTokens))
    for path, shown in (("/v1/media/secret", "/v1/media/..."), ("/v1/me", "/v1/me")):
        args = ("192.0.2.1:1", "GET", path, "1.1", 200)
        record = logging.LogRecord(
            "uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', args, None
        )
        assert hide.filter(record)
        assert record.getMessage() == f'192.0.2.1:1 - "GET {shown} HTTP/1.1" 200'


# ---------------------------------------------------------------------- settings
def test_no_media_key_keeps_the_plain_store(caplog: pytest.LogCaptureFixture) -> None:
    for value in (None, "", " \n"):
        assert isinstance(build_store(_settings(media_keys=value)), S3ObjectStore)
        assert "stored unencrypted" in caplog.text
        caplog.clear()


@pytest.mark.parametrize("url", [None, "", "api.example.org", "http://api.example.org"])
def test_media_keys_need_a_public_https_url(url: str | None) -> None:
    with pytest.raises(StorageConfigError, match="OPENDONG_PUBLIC_URL"):
        build_store(_settings(media_keys=KEY_A, public_url=url))


def test_a_bad_media_key_stops_the_start_without_echoing_it() -> None:
    with pytest.raises(StorageConfigError, match="OPENDONG_MEDIA_KEYS") as info:
        build_store(_settings(media_keys="hunter2", public_url=PUBLIC))
    assert "hunter2" not in str(info.value)


def test_with_media_keys_the_store_may_be_internal() -> None:
    endpoint = "http://garage:3900"
    with pytest.raises(StorageConfigError):
        build_s3_store(_settings(s3_endpoint_url=endpoint))
    build_s3_store(_settings(s3_endpoint_url=endpoint, media_keys=KEY_A))


# ---------------------------------------------------------------------- conversion
def test_conversion_encrypts_once_and_can_be_undone(client: FakeClient) -> None:
    plain = {NAME: b"\xff\xd8 photo", FILE: b"%PDF" + bytes(CHUNK)}
    for key, data in plain.items():
        client.put_object(Bucket="b", Key=key, Body=data, ContentType="x")
    keys = MediaKeys(KEY_A)
    assert encrypt.convert(client, "b", keys) == encrypt.Counts(changed=2)
    assert all(o["Body"].startswith(MAGIC) for o in client.objects.values())
    assert client.objects[FILE]["ContentDisposition"] == "attachment"
    assert encrypt.convert(client, "b", keys) == encrypt.Counts(current=2)
    both = MediaKeys(f"{KEY_B} {KEY_A}")
    assert encrypt.convert(client, "b", both) == encrypt.Counts(changed=2)
    only_new = MediaKeys(KEY_B)
    assert only_new.unseal(NAME, client.objects[NAME]["Body"]) == plain[NAME]
    assert encrypt.convert(client, "b", only_new, decrypt=True) == encrypt.Counts(changed=2)
    assert {k: o["Body"] for k, o in client.objects.items()} == plain
    types = {k: o["ContentType"] for k, o in client.objects.items()}
    assert types == {NAME: "image/jpeg", FILE: "application/pdf"}


@pytest.mark.parametrize("decrypt", [False, True])
def test_an_object_of_a_lost_key_is_left_alone(client: FakeClient, decrypt: bool) -> None:
    sealed = MediaKeys(KEY_A).seal(NAME, b"photo")
    client.put_object(Bucket="b", Key=NAME, Body=sealed)
    with pytest.raises(SealError):
        encrypt.convert(client, "b", MediaKeys(KEY_B), decrypt=decrypt)
    assert client.objects[NAME]["Body"] == sealed


def test_the_command_prints_counts_only(
    client: FakeClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(encrypt, "Settings", lambda: _settings(media_keys=KEY_A, public_url=PUBLIC))
    fake = SimpleNamespace(upload_client=client, bucket="b")
    monkeypatch.setattr(encrypt, "build_s3_store", lambda settings: fake)
    client.put_object(Bucket="b", Key=NAME, Body=b"photo")
    assert encrypt.main([]) == 0
    assert capsys.readouterr().err == "encrypted 1 objects, 0 already were\n"
    client.error = RuntimeError(NAME)
    assert encrypt.main([]) == 1
    assert NAME not in capsys.readouterr().err
    monkeypatch.setattr(encrypt, "Settings", _settings)
    assert encrypt.main([]) == 1
