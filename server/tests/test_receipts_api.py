"""Receipts through the API (ADR-0006, "Receipts" and test items 14 and 17)."""

import asyncio
import io
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from app.me import images
from app.me.images import MAX_PIXELS, process_receipt
from app.me.upload import MAX_BODY_BYTES, MAX_FILE_BYTES
from app.storage import ObjectStoreError
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    add,
    as_replica,
    attach,
    base,
    changed,
    drop_receipt,
    itemised,
    jpeg,
    line,
    lump,
    object_keys,
    put,
    queued,
    remove,
    stored,
    upload,
    url,
    violations,
)
from tests.groups_helpers import UNKNOWN, Users, error
from tests.test_profile_avatar import SECRET_TEXT, _exif, huge_png_header, png_with_metadata

KEY = re.compile(r"receipts/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f-]{17}\.jpg")
NOT_FOUND = (404, "not_found")


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def event(world: World) -> dict:
    """Alice organizes (and is an admin); Bob and Carol attend."""
    return await world.event(world.alice, ("alice", "bob", "carol"))


def _store(world: World):
    return world.alice.api.store


async def _consistent(db_env: DbEnv, world: World) -> None:
    """One object per receipt row, nothing waiting for deletion, the money rules hold."""
    assert sorted(_store(world).objects) == await object_keys(db_env)
    assert await queued(db_env) == []
    assert await violations(db_env) == []


async def _get(world: World, event: dict, expense: dict) -> dict:
    r = await world.alice.get(url(world, event, expense))
    assert r.status_code == 200, r.text
    return r.json()


async def _history(world: World, event: dict, expense: dict) -> list[dict]:
    r = await world.alice.get(url(world, event, expense, "/history?limit=50"))
    assert r.status_code == 200, r.text
    return r.json()


def _key_of(link: str) -> str:
    return urlsplit(link).path.lstrip("/")


# ---------------------------------------------------------------- the ordinary path
async def test_upload_read_and_remove(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    r = await upload(world.alice, world, event, expense)
    assert r.status_code == 201, r.text
    after = r.json()
    assert after["version"] == 2 and after["receipt_count"] == 1
    ((receipt),) = after["receipts"]
    ((key, size),) = [(k, len(data)) for k, (data, _) in _store(world).objects.items()]
    assert KEY.fullmatch(key)
    assert _store(world).objects[key][1] == "image/jpeg"
    assert set(receipt) == {
        "id",
        "line_id",
        "url",
        "width",
        "height",
        "byte_size",
        "uploaded_by_person_id",
        "created_at",
    }
    assert (receipt["width"], receipt["height"], receipt["byte_size"]) == (40, 30, size)
    assert receipt["line_id"] is None
    assert receipt["uploaded_by_person_id"] == world.pid["alice"]
    assert _key_of(receipt["url"]) == key
    ((lifetime,),) = parse_qs(urlsplit(receipt["url"]).query).values()
    assert 0 < int(lifetime) <= 300
    assert (await _get(world, event, expense))["receipts"] == after["receipts"]

    # Counts in the list, ids in the history: no URL and no key in either.
    listed = await world.alice.get(base(world, event))
    history = await world.alice.get(url(world, event, expense, "/history"))
    assert listed.json()["expenses"][0]["receipt_count"] == 1
    newest = history.json()[0]
    assert (newest["version"], newest["action"]) == (2, "receipt_added")
    assert newest["snapshot"]["receipts"] == [{"id": receipt["id"], "line_id": None}]
    for response in (listed, history):
        assert "url" not in response.text and key not in response.text
    export = await world.alice.get("/v1/me/export")
    assert export.status_code == 200
    for secret in (key, receipt["id"], "objects.invalid"):
        assert secret not in export.text
    assert [e["action"] for e in export.json()["expense_entries"]] == [
        "created",
        "receipt_added",
    ]
    assert export.json()["expense_entries"][1]["content"] is None
    await _consistent(db_env, world)

    r = await drop_receipt(world.alice, world, event, expense, receipt["id"])
    assert r.status_code == 200, r.text
    assert (r.json()["version"], r.json()["receipts"], r.json()["receipt_count"]) == (3, [], 0)
    assert _store(world).objects == {}
    history = await _history(world, event, expense)
    assert (history[0]["action"], history[0]["snapshot"]["receipts"]) == ("receipt_removed", [])
    assert history[1]["snapshot"]["receipts"] == [{"id": receipt["id"], "line_id": None}]
    # Removed: no such receipt any more.
    r = await drop_receipt(world.alice, world, event, expense, receipt["id"])
    assert error(r) == NOT_FOUND
    await _consistent(db_env, world)


async def test_every_expense_response_has_fresh_urls_oldest_first(
    db_env: DbEnv, world: World, event: dict
) -> None:
    body = lump(world)
    expense = await add(world.alice, world, event, body)
    first = await attach(world.alice, world, event, expense)
    second = await attach(world.alice, world, event, expense)
    ids = [r["id"] for r in second["receipts"]]
    assert ids[0] == first["receipts"][0]["id"] and len(ids) == 2
    replay = await world.alice.post(base(world, event), body)
    updated = await put(world.alice, world, event, second, changed(second, title="x"))
    for response in (replay, updated):
        assert response.status_code == 200, response.text
        assert [r["id"] for r in response.json()["receipts"]] == ids
        assert all(r["url"].endswith("?expires=300") for r in response.json()["receipts"])
    removed = await drop_receipt(world.alice, world, event, updated.json(), ids[0])
    assert [r["id"] for r in removed.json()["receipts"]] == ids[1:]
    await _consistent(db_env, world)


async def test_a_named_payer_is_an_editor_and_a_viewer_is_not(
    db_env: DbEnv, world: World, event: dict
) -> None:
    # Bob is only a payer of this expense; Carol only sees it.
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    added = await attach(world.bob, world, event, expense)
    receipt_id = added["receipts"][0]["id"]
    before = await stored(db_env)
    r = await upload(world.carol, world, event, expense)
    assert error(r) == (403, "not_expense_editor")
    r = await drop_receipt(world.carol, world, event, expense, receipt_id)
    assert error(r) == (403, "not_expense_editor")
    assert await stored(db_env) == before
    assert (await world.carol.get(url(world, event, expense))).json()["receipts"][0]["url"]
    r = await drop_receipt(world.bob, world, event, expense, receipt_id)
    assert r.status_code == 200, r.text
    # An admin who attends and the organizer too.
    shared = await world.event(world.bob, ("bob", "carol", "dan"))
    of_carol = await add(world.carol, world, shared, lump(world, {"carol": 1}))
    for editor in (world.dan, world.bob, world.carol):
        added = await attach(editor, world, shared, of_carol)
        assert added["receipts"][-1]["id"]
    await _consistent(db_env, world)


@pytest.mark.parametrize("how", ["leave", "attendance"])
async def test_who_lost_access_gets_no_url(
    db_env: DbEnv, world: World, event: dict, how: str
) -> None:
    expense = await add(world.alice, world, event)
    expense = await attach(world.alice, world, event, expense)
    assert (await world.carol.get(url(world, event, expense))).status_code == 200
    if how == "leave":
        assert (await world.carol.leave(world.group)).status_code == 204
    else:
        r = await world.alice.call(
            "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
        )
        assert r.status_code == 200, r.text
    for response in (
        await world.carol.get(url(world, event, expense)),
        await upload(world.carol, world, event, expense),
        await drop_receipt(world.carol, world, event, expense, expense["receipts"][0]["id"]),
    ):
        assert error(response) == NOT_FOUND
        assert "objects.invalid" not in response.text
    await _consistent(db_env, world)


async def test_ids_of_elsewhere_are_not_found(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event, itemised(world))
    expense = await attach(world.alice, world, event, expense)
    second = await world.event(world.alice, ("alice",))
    other = await add(world.alice, world, second, itemised(world))
    other = await attach(world.alice, world, second, other)
    sibling = await add(world.alice, world, event, itemised(world))
    before = await stored(db_env)
    objects = dict(_store(world).objects)
    own = expense["receipts"][0]["id"]
    # A receipt of another expense or event, or no receipt at all, under this URL.
    for expense_url, receipt_id in (
        (expense, other["receipts"][0]["id"]),
        (expense, UNKNOWN),
        (sibling, own),
    ):
        r = await drop_receipt(world.alice, world, event, expense_url, receipt_id)
        assert error(r) == NOT_FOUND
    # The expense of another event under this URL.
    assert error(await upload(world.alice, world, event, other)) == NOT_FOUND
    r = await drop_receipt(world.alice, world, event, other, other["receipts"][0]["id"])
    assert error(r) == NOT_FOUND
    for line_id in (other["lines"][0]["id"], sibling["lines"][0]["id"], UNKNOWN):
        r = await upload(world.alice, world, event, expense, line_id=line_id)
        assert error(r) == (400, "invalid_line")
    # Another group: its user with these ids, under either group.
    for group in (world.group["id"], world.other["id"]):
        path = f"/v1/groups/{group}/events/{event['id']}/expenses/{expense['id']}/receipts/{own}"
        assert error(await world.eve.delete(path)) == NOT_FOUND
    assert error(await upload(world.eve, world, event, expense)) == NOT_FOUND
    assert await stored(db_env) == before and _store(world).objects == objects


async def test_receipts_of_a_removed_line_stay_without_it(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event, itemised(world))
    kept, dropped = (entry["id"] for entry in expense["lines"])
    expense = await attach(world.alice, world, event, expense, line_id=kept)
    expense = await attach(world.alice, world, event, expense, line_id=dropped)
    assert [r["line_id"] for r in expense["receipts"]] == [kept, dropped]
    ids = [r["id"] for r in expense["receipts"]]

    lines = [expense["lines"][0] | {"name": "renamed"}, line("new", 300)]
    r = await put(world.alice, world, event, expense, changed(expense, lines=lines))
    assert r.status_code == 200, r.text
    assert [(x["id"], x["line_id"]) for x in r.json()["receipts"]] == [
        (ids[0], kept),
        (ids[1], None),
    ]
    # And when the expense becomes a lump one, all of them lose their line.
    body = {k: v for k, v in changed(r.json()).items() if k not in ("lines", "adjustment")}
    r = await put(world.alice, world, event, r.json(), body | {"kind": "lump", "amount": 400})
    assert r.status_code == 200, r.text
    assert [(x["id"], x["line_id"]) for x in r.json()["receipts"]] == [(i, None) for i in ids]
    history = {
        h["version"]: h["snapshot"]["receipts"] for h in await _history(world, event, expense)
    }
    assert history[3] == [{"id": ids[0], "line_id": kept}, {"id": ids[1], "line_id": dropped}]
    assert history[4] == [{"id": ids[0], "line_id": kept}, {"id": ids[1], "line_id": None}]
    assert history[5] == [{"id": i, "line_id": None} for i in ids]
    await _consistent(db_env, world)


async def test_deleting_the_expense_deletes_the_images(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    for _ in range(5):
        expense = await attach(world.alice, world, event, expense)
    assert len(_store(world).objects) == 5
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    assert _store(world).objects == {}
    history = await _history(world, event, expense)
    assert history[0]["snapshot"]["receipts"] == []
    assert len(history[1]["snapshot"]["receipts"]) == 5
    assert error(await upload(world.alice, world, event, expense)) == NOT_FOUND
    r = await drop_receipt(
        world.alice, world, event, expense, history[1]["snapshot"]["receipts"][0]["id"]
    )
    assert error(r) == NOT_FOUND
    listed = await world.alice.get(base(world, event, "?include_deleted=true"))
    assert listed.json()["expenses"][0]["receipt_count"] == 0
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    await _consistent(db_env, world)


@pytest.mark.parametrize("how", ["receipt", "expense"])
async def test_a_failed_delete_stays_queued_for_the_sweeper(
    db_env: DbEnv, world: World, event: dict, how: str
) -> None:
    expense = await add(world.alice, world, event)
    expense = await attach(world.alice, world, event, expense)
    keys = await object_keys(db_env)
    _store(world).fail = True
    if how == "receipt":
        r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
        assert r.status_code == 200, r.text
    else:
        assert (await remove(world.alice, world, event, expense)).status_code == 204
    assert await queued(db_env) == keys and list(_store(world).objects) == keys
    queue = world.alice.api.app.state.expenses.deletes
    assert await queue.sweep_once() == 0
    _store(world).fail = False
    assert await queue.sweep_once() == 1
    await _consistent(db_env, world)


async def test_the_sweeper_never_deletes_a_receipt_in_use(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    await attach(world.alice, world, event, expense)
    ((key),) = await object_keys(db_env)
    queue = world.alice.api.app.state.expenses.deletes
    await queue.add(key)
    assert await queue.sweep_once() == 0
    await _consistent(db_env, world)


# ---------------------------------------------------------------- the image
def _save(image: Image.Image, fmt: str, **options: object) -> bytes:
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()


def _assert_clean(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    assert image.format == "JPEG" and image.mode == "RGB"
    assert dict(image.getexif()) == {}
    assert not set(image.info) & {"exif", "icc_profile", "comment", "xmp", "photoshop"}
    for marker in (SECRET_TEXT.encode(), b"Exif", b"ICC_PROFILE", b"http://ns.adobe.com"):
        assert marker not in data
    return image


@pytest.mark.parametrize(
    ("data", "size"),
    [
        (png_with_metadata((3000, 1500)), (2048, 1024)),
        (_save(Image.new("RGB", (900, 600)), "WEBP", exif=_exif()), (900, 600)),
        (_save(Image.new("RGB", (60, 40)), "JPEG", exif=_exif(), comment=b"x"), (60, 40)),
    ],
    ids=["png", "webp", "jpeg"],
)
async def test_the_stored_image_has_no_metadata(
    db_env: DbEnv, world: World, event: dict, data: bytes, size: tuple[int, int]
) -> None:
    expense = await add(world.alice, world, event)
    r = await upload(world.alice, world, event, expense, data)
    assert r.status_code == 201, r.text
    ((stored_bytes, content_type),) = _store(world).objects.values()
    assert content_type == "image/jpeg"
    assert _assert_clean(stored_bytes).size == size
    (receipt,) = r.json()["receipts"]
    assert (receipt["width"], receipt["height"], receipt["byte_size"]) == (
        *size,
        len(stored_bytes),
    )


def test_the_orientation_is_applied() -> None:
    source = Image.new("RGB", (80, 40), (0, 0, 0))
    source.paste((255, 255, 255), (0, 0, 40, 40))  # the left half is white
    exif = Image.Exif()
    exif[0x0112] = 6  # to be shown turned 90 degrees clockwise
    result = process_receipt(_save(source, "JPEG", exif=exif, quality=95))
    assert (result.width, result.height) == (40, 80)
    image = _assert_clean(result.data)
    assert image.getpixel((20, 10))[0] > 200 and image.getpixel((20, 70))[0] < 50


def test_transparency_is_white_and_only_the_first_frame_counts() -> None:
    clear = _save(Image.new("RGBA", (10, 10), (0, 0, 0, 0)), "PNG")
    assert _assert_clean(process_receipt(clear).data).getpixel((5, 5)) == (255, 255, 255)
    frames = [Image.new("RGB", (10, 10), c) for c in ((250, 0, 0), (0, 0, 250))]
    animated = _save(frames[0], "WEBP", save_all=True, append_images=frames[1:], lossless=True)
    red, _, blue = _assert_clean(process_receipt(animated).data).getpixel((5, 5))
    assert red > 200 and blue < 50


def test_an_image_too_large_at_the_usual_quality_is_saved_smaller(monkeypatch) -> None:
    noise = _save(Image.frombytes("RGB", (400, 400), os.urandom(400 * 400 * 3)), "PNG")
    usual = len(process_receipt(noise).data)
    monkeypatch.setattr(images, "RECEIPT_MAX_BYTES", usual - 1)
    assert len(process_receipt(noise).data) < usual
    monkeypatch.setattr(images, "RECEIPT_MAX_BYTES", 100)
    with pytest.raises(images.UnsupportedImage):
        process_receipt(noise)


@pytest.mark.parametrize(
    ("data", "answer"),
    [
        (b"", (400, "unsupported_image")),
        (b"not an image" * 100, (400, "unsupported_image")),
        (_save(Image.new("RGB", (10, 10)), "GIF"), (400, "unsupported_image")),
        (_save(Image.new("RGB", (10, 10)), "BMP"), (400, "unsupported_image")),
        (huge_png_header(MAX_PIXELS, 2), (400, "unsupported_image")),
        (jpeg()[:100], (400, "unsupported_image")),
        (b"\xff" * (MAX_FILE_BYTES + 1), (413, "too_large")),
        (b"\xff" * (MAX_BODY_BYTES + 1), (413, "too_large")),
    ],
    ids=["empty", "text", "gif", "bmp", "pixels", "cut", "file_limit", "body_limit"],
)
async def test_refused_uploads_store_nothing(
    db_env: DbEnv, world: World, event: dict, data: bytes, answer: tuple[int, str]
) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    assert error(await upload(world.alice, world, event, expense, data)) == answer
    assert await stored(db_env) == before
    await _consistent(db_env, world)


async def test_the_multipart_body_has_the_one_part_file(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    path = url(world, event, expense, "/receipts")
    headers = world.alice.api.bearer(world.alice.tokens)
    client = world.alice.api.client
    for kwargs in (
        {"files": {"photo": ("a.jpg", jpeg(), "image/jpeg")}},
        {"files": [("file", ("a.jpg", jpeg(), "image/jpeg"))] * 2},
        {"files": {"file": ("a.jpg", jpeg(), "image/jpeg")}, "data": {"note": "x"}},
        {"content": jpeg()},
        {"json": {"file": "x"}},
    ):
        r = await client.post(path, headers=headers, **kwargs)
        assert r.status_code == 422, (kwargs.keys(), r.text)
    assert (await client.post(path + "?line_id=x", headers=headers)).status_code == 422
    assert (await client.post(path)).status_code == 401
    await _consistent(db_env, world)


async def test_decoding_shares_the_bound_of_the_avatars(
    db_env: DbEnv, world: World, event: dict, monkeypatch
) -> None:
    state = world.alice.api.app.state
    assert state.expenses.decoder is state.profile.decoder
    monkeypatch.setattr(images, "DECODE_WAIT_SECONDS", 0.05)
    expense = await add(world.alice, world, event)
    for _ in range(images.MAX_PARALLEL_DECODES):
        await state.profile.decoder.slots.acquire()
    r = await upload(world.alice, world, event, expense)
    assert error(r) == (503, "unavailable")
    for _ in range(images.MAX_PARALLEL_DECODES):
        state.profile.decoder.slots.release()
    await attach(world.alice, world, event, expense)
    await _consistent(db_env, world)


# ---------------------------------------------------------------- order and limits
def _body_must_not_be_read(monkeypatch) -> None:
    async def read(request):
        raise AssertionError("the body was read")

    monkeypatch.setattr("app.expenses.routes.read_upload", read)


async def test_every_refusal_comes_before_the_body_is_read(
    db_env: DbEnv, world: World, event: dict, monkeypatch
) -> None:
    expense = await add(world.alice, world, event, itemised(world))
    full = await add(world.alice, world, event)
    for _ in range(5):
        full = await attach(world.alice, world, event, full)
    old = await add(world.alice, world, event)
    await as_replica(db_env, ("UPDATE expenses SET version = 200 WHERE id = :x", {"x": old["id"]}))
    closed = await world.event(world.alice, ("alice",))
    locked = await add(world.alice, world, closed)
    assert (await world.alice.post(world.url(closed, "/finalize"))).status_code == 200
    _body_must_not_be_read(monkeypatch)
    before = await stored(db_env)
    for response, answer in (
        (await upload(world.eve, world, event, expense), NOT_FOUND),
        (await upload(world.alice, world, event, UNKNOWN), NOT_FOUND),
        (await upload(world.carol, world, event, expense), (403, "not_expense_editor")),
        (await upload(world.alice, world, closed, locked), (409, "not_editable")),
        (await upload(world.alice, world, event, expense, line_id=UNKNOWN), (400, "invalid_line")),
        (await upload(world.alice, world, event, full), (409, "limit_reached")),
        (await upload(world.alice, world, event, old), (409, "limit_reached")),
    ):
        assert error(response) == answer, response.text
    assert await stored(db_env) == before


async def test_a_finalized_event_keeps_its_receipts(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    expense = await attach(world.alice, world, event, expense)
    assert (await world.alice.post(world.url(event, "/finalize"))).status_code == 200
    receipt_id = expense["receipts"][0]["id"]
    r = await drop_receipt(world.alice, world, event, expense, receipt_id)
    assert error(r) == (409, "not_editable")
    assert error(await upload(world.alice, world, event, expense)) == (409, "not_editable")
    assert (await _get(world, event, expense))["receipts"][0]["url"]
    await _consistent(db_env, world)


async def test_five_receipts_and_no_sixth(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    for _ in range(5):
        expense = await attach(world.alice, world, event, expense)
    assert error(await upload(world.alice, world, event, expense)) == (409, "limit_reached")
    r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
    assert r.status_code == 200, r.text
    expense = await attach(world.alice, world, event, r.json())
    assert len(expense["receipts"]) == 5
    await _consistent(db_env, world)


async def test_thirty_uploads_per_hour_and_removal_is_not_limited(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    expense = await attach(world.alice, world, event, expense)
    # Refused uploads count too.
    for _ in range(29):
        r = await upload(world.alice, world, event, UNKNOWN)
        assert error(r) == NOT_FOUND
    r = await upload(world.alice, world, event, expense)
    assert error(r) == (429, "rate_limited") and int(r.headers["Retry-After"]) > 0
    # Another user has an own count.
    own = await add(world.bob, world, event, lump(world, {"bob": 1}))
    await attach(world.bob, world, event, own)
    r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
    assert r.status_code == 200, r.text
    await _consistent(db_env, world)


async def test_the_rate_limit_fails_closed_and_deletes_need_no_store(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    expense = await attach(world.alice, world, event, expense)
    expense = await attach(world.alice, world, event, expense)
    world.alice.api.server.connected = False
    before = await stored(db_env)
    assert error(await upload(world.alice, world, event, expense)) == (503, "unavailable")
    assert await stored(db_env) == before
    r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
    assert r.status_code == 200, r.text
    assert (await remove(world.alice, world, event, r.json())).status_code == 204
    await _consistent(db_env, world)


async def test_no_version_limit_refuses_a_removal(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    for _ in range(2):
        expense = await attach(world.alice, world, event, expense)
    await as_replica(
        db_env,
        ("UPDATE expenses SET version = 250", {}),
        # The revision the next version is compared with.
        (
            "UPDATE expense_revisions SET version = 250 WHERE version = "
            "(SELECT max(version) FROM expense_revisions)",
            {},
        ),
    )
    assert error(await upload(world.alice, world, event, expense)) == (409, "limit_reached")
    r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
    assert r.status_code == 200 and r.json()["version"] == 251, r.text
    assert (await remove(world.alice, world, event, r.json())).status_code == 204
    assert _store(world).objects == {} and await queued(db_env) == []


async def test_a_receipt_raises_no_count_of_the_event(
    db_env: DbEnv, world: World, event: dict
) -> None:
    """More expense rows than the limits allow (set up by the owner): receipts still come
    and go, because only a new expense raises a count."""
    expense = await add(world.alice, world, event)
    await as_replica(
        db_env,
        (
            "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, "
            "created_by_person_id, create_hash, version, change_action, change_txid, "
            "deleted_at) SELECT gen_random_uuid(), CAST(:g AS uuid), CAST(:e AS uuid), "
            "'f', 'other', 'lump', 1, CAST(:me AS uuid), sha256('f'), 1, 'created', "
            "'3'::xid8, CASE WHEN n > 305 THEN now() END FROM generate_series(1, 1005) n",
            {"g": world.group["id"], "e": event["id"], "me": world.pid["alice"]},
        ),
    )
    expense = await attach(world.alice, world, event, expense)
    r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- the second transaction
def _during_decode(world: World, change) -> None:
    """Run ``change`` after the first check of an upload and before its second one."""
    decoder = world.alice.api.app.state.expenses.decoder
    real = decoder.run

    async def run(process, data):
        decoder.run = real
        await change()
        return await real(process, data)

    decoder.run = run


@pytest.mark.parametrize(
    ("what", "answer"),
    [
        ("finalized", (409, "not_editable")),
        ("line_removed", (400, "invalid_line")),
        ("fifth_added", (409, "limit_reached")),
        ("editor_lost", (403, "not_expense_editor")),
        ("expense_deleted", NOT_FOUND),
        ("viewer_lost", NOT_FOUND),
    ],
)
async def test_everything_is_checked_again_after_the_upload(
    db_env: DbEnv, world: World, event: dict, what: str, answer: tuple[int, str]
) -> None:
    # Bob edits as a payer only.
    expense = await add(world.alice, world, event, itemised(world, payer="bob"))
    line_id = expense["lines"][1]["id"]
    if what == "fifth_added":
        for _ in range(4):
            expense = await attach(world.alice, world, event, expense)

    async def change() -> None:
        if what == "finalized":
            r = await world.alice.post(world.url(event, "/finalize"))
        elif what == "line_removed":
            lines = [expense["lines"][0], line("new", 300)]
            r = await put(world.alice, world, event, expense, changed(expense, lines=lines))
        elif what == "fifth_added":
            r = await upload(world.alice, world, event, expense)
        elif what == "editor_lost":
            payers = [{"person_id": world.pid["alice"], "amount": expense["amount"]}]
            r = await put(world.alice, world, event, expense, changed(expense, payers=payers))
        elif what == "expense_deleted":
            r = await remove(world.alice, world, event, expense)
        else:
            r = await world.alice.call(
                "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
            )
            if r.status_code != 200:  # Bob has to stop being a payer first
                payers = [{"person_id": world.pid["alice"], "amount": expense["amount"]}]
                r = await put(world.alice, world, event, expense, changed(expense, payers=payers))
                assert r.status_code == 200, r.text
                r = await world.alice.call(
                    "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
                )
        assert r.status_code in (200, 201, 204), r.text

    _during_decode(world, change)
    r = await upload(world.bob, world, event, expense, line_id=line_id)
    assert error(r) == answer, r.text
    await _consistent(db_env, world)


async def test_an_upload_keeps_a_version_that_changed_meanwhile(
    db_env: DbEnv, world: World, event: dict
) -> None:
    """An upload names no version: another change in between is no conflict."""
    expense = await add(world.alice, world, event)

    async def change() -> None:
        r = await put(world.alice, world, event, expense, changed(expense, title="x"))
        assert r.status_code == 200, r.text

    _during_decode(world, change)
    after = await attach(world.alice, world, event, expense)
    assert (after["version"], after["title"]) == (3, "x")
    await _consistent(db_env, world)


# ---------------------------------------------------------------- failures after the put
async def _sweep(world: World) -> int:
    return await world.alice.api.app.state.expenses.deletes.sweep_once()


async def test_a_failed_put_queues_the_key(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    store = _store(world)
    real_put = store.put

    async def put_then_time_out(key: str, data: bytes, content_type: str) -> None:
        await real_put(key, data, content_type)
        raise ObjectStoreError("timed out")

    store.put = put_then_time_out
    assert error(await upload(world.alice, world, event, expense)) == (503, "unavailable")
    assert await queued(db_env) == list(store.objects) and len(store.objects) == 1
    assert await _sweep(world) == 1
    await _consistent(db_env, world)


async def test_a_failure_before_the_commit_leaves_no_orphan(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)

    async def broken(*args):
        raise ConnectionError("database connection lost")

    service = world.alice.api.app.state.expenses
    real, service._detail = service._detail, broken
    with pytest.raises(ConnectionError):
        await upload(world.alice, world, event, expense)
    service._detail = real
    assert await stored(db_env) == before
    assert await queued(db_env) == list(_store(world).objects) and len(_store(world).objects) == 1
    assert await _sweep(world) == 1
    await _consistent(db_env, world)


async def test_a_lost_commit_answer_never_deletes_the_receipt(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.alice, world, event)
    service = world.alice.api.app.state.expenses
    real = service._event

    @asynccontextmanager
    async def answer_lost(member, event_id, *, write):
        async with real(member, event_id, write=write) as context:
            yield context
        if write:  # committed
            raise ConnectionError("database connection lost")

    service._event = answer_lost
    with pytest.raises(ConnectionError):
        await upload(world.alice, world, event, expense)
    service._event = real
    (key,) = await object_keys(db_env)
    assert await queued(db_env) == [key]
    assert await _sweep(world) == 0
    await _consistent(db_env, world)


async def test_the_limit_of_the_database_answers_409_and_removes_the_object(
    db_env: DbEnv, world: World, event: dict, monkeypatch
) -> None:
    """With the check of the service switched off, the commit check refuses the sixth."""
    expense = await add(world.alice, world, event)
    for _ in range(5):
        expense = await attach(world.alice, world, event, expense)
    monkeypatch.setattr("app.expenses.service.MAX_RECEIPTS", 99)
    before = await stored(db_env)
    assert error(await upload(world.alice, world, event, expense)) == (409, "limit_reached")
    assert await stored(db_env) == before
    # Whether the commit happened is not known to the server there: the sweeper decides.
    assert len(await queued(db_env)) == 1
    assert await _sweep(world) == 1
    await _consistent(db_env, world)


# ---------------------------------------------------------------- concurrency
async def test_a_sixth_receipt_in_parallel(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    for _ in range(4):
        expense = await attach(world.alice, world, event, expense)
    for _ in range(5):
        responses = await asyncio.gather(
            *(upload(world.alice, world, event, expense) for _ in range(3))
        )
        assert sorted(r.status_code for r in responses) == [201, 409, 409], [
            r.text for r in responses
        ]
        assert [r.json()["error"] for r in responses if r.status_code == 409] == [
            "limit_reached"
        ] * 2
        assert len(await object_keys(db_env)) == 5
        await _consistent(db_env, world)
        current = await _get(world, event, expense)
        r = await drop_receipt(world.alice, world, event, expense, current["receipts"][0]["id"])
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("rival", ["delete", "finalize", "update", "remove_receipt"])
async def test_an_upload_against_another_write(
    db_env: DbEnv, world: World, event: dict, rival: str
) -> None:
    for _ in range(4):
        expense = await add(world.alice, world, event, itemised(world))
        expense = await attach(world.alice, world, event, expense)
        first_line = expense["lines"][0]["id"]
        if rival == "delete":
            other = remove(world.alice, world, event, expense)
        elif rival == "finalize":
            other = world.alice.post(world.url(event, "/finalize"))
        elif rival == "update":
            lines = [expense["lines"][1], line("new", 100)]
            other = put(world.alice, world, event, expense, changed(expense, lines=lines))
        else:
            other = drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
        added, response = await asyncio.gather(
            upload(world.alice, world, event, expense, line_id=first_line), other
        )
        assert added.status_code in (201, 400, 404, 409), added.text
        assert response.status_code in (200, 204, 409), response.text
        await _consistent(db_env, world)
        if rival == "finalize":
            break  # the event is closed now


# ---------------------------------------------------------------- logs
async def test_logs_hold_no_key_url_file_or_content(
    db_env: DbEnv, world: World, event: dict, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    expense = await add(world.alice, world, event, lump(world, {"alice": 987654321}, title="Zebra"))
    r = await upload(world.alice, world, event, expense, png_with_metadata((32, 32)))
    assert r.status_code == 201, r.text
    keys = await object_keys(db_env)
    receipt = r.json()["receipts"][0]
    _store(world).fail = True
    r = await drop_receipt(world.alice, world, event, expense, receipt["id"])
    assert r.status_code == 200, r.text
    await _sweep(world)
    assert error(await upload(world.alice, world, event, expense)) == (503, "unavailable")
    _store(world).fail = False
    await _sweep(world)
    assert "receipt added" in caplog.text and "will retry" in caplog.text
    server_logs = "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")
    for secret in (*keys, SECRET_TEXT, "Zebra", "987654321", "photo.jpg", "objects.invalid"):
        assert secret not in server_logs, secret
    assert KEY.search(server_logs) is None
    assert "key" not in json.dumps((await world.alice.get(base(world, event))).json())
    assert (await admin_query(db_env.admin_url, "SELECT count(*) FROM expense_receipts")) == [(0,)]
