"""Avatar upload: content sniffing, limits, re-encoding, metadata removal, storage."""

import io
import re
import struct
import zlib

import pytest
from PIL import Image, ImageCms, PngImagePlugin

from app.me import profile
from app.me.images import MAX_PIXELS, UnsupportedImage, process_avatar
from app.me.upload import MAX_BODY_BYTES, MAX_FILE_BYTES
from tests.conftest import AuthApi

KEY_PATTERN = re.compile(r"avatars/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f-]{17}\.jpg")
SECRET_TEXT = "SecretCameraOwner"


def _save(image: Image.Image, fmt: str, **options: object) -> bytes:
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()


def _exif() -> Image.Exif:
    exif = Image.Exif()
    exif[0x013B] = SECRET_TEXT  # Artist
    exif[0x8825] = {1: "N", 2: (35.0, 41.0, 21.0), 3: "E", 4: (51.0, 23.0, 20.0)}  # GPS
    return exif


def _icc() -> bytes:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def png_with_metadata(size=(900, 600)) -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", SECRET_TEXT)
    return _save(
        Image.new("RGB", size, (10, 120, 200)),
        "PNG",
        exif=_exif(),
        pnginfo=info,
        icc_profile=_icc(),
    )


def assert_clean_jpeg(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    assert image.format == "JPEG" and image.mode == "RGB"
    assert max(image.size) <= 512
    assert dict(image.getexif()) == {}
    assert not set(image.info) & {"exif", "icc_profile", "comment", "xmp", "photoshop"}
    for marker in (SECRET_TEXT.encode(), b"Exif", b"ICC_PROFILE", b"http://ns.adobe.com"):
        assert marker not in data
    return image


def huge_png_header(width: int, height: int) -> bytes:
    """A tiny file that declares enormous dimensions."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + body))
        return struct.pack(">I", len(body)) + kind + body + crc

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 64))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------- processing (unit)
def test_source_png_really_carries_metadata() -> None:
    source = Image.open(io.BytesIO(png_with_metadata()))
    assert source.getexif().get_ifd(0x8825) and "icc_profile" in source.info


def test_png_with_gps_becomes_a_small_jpeg_without_metadata() -> None:
    image = assert_clean_jpeg(process_avatar(png_with_metadata()))
    assert image.size == (512, 341)


@pytest.mark.parametrize("fmt", ["JPEG", "WEBP"])
def test_jpeg_and_webp_metadata_is_removed(fmt: str) -> None:
    options = {"exif": _exif(), "icc_profile": _icc()}
    if fmt == "JPEG":
        options["comment"] = SECRET_TEXT.encode()
    source = _save(Image.new("RGB", (1600, 1200), (200, 10, 10)), fmt, **options)
    assert_clean_jpeg(process_avatar(source))


def test_exif_orientation_is_applied_before_it_is_removed() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise to display
    source = _save(Image.new("RGB", (400, 200), (0, 0, 0)), "JPEG", exif=exif)
    assert assert_clean_jpeg(process_avatar(source)).size == (200, 400)


def test_small_image_is_not_enlarged() -> None:
    source = _save(Image.new("RGB", (40, 30)), "PNG")
    assert assert_clean_jpeg(process_avatar(source)).size == (40, 30)


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_transparency_becomes_white(mode: str) -> None:
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    options: dict = {}
    if mode == "LA":
        image = image.convert("LA")
    elif mode == "P":
        image = Image.new("P", (64, 64), 0)
        image.putpalette([0, 0, 0] * 256)
        options["transparency"] = 0
    result = assert_clean_jpeg(process_avatar(_save(image, "PNG", **options)))
    assert min(result.getpixel((32, 32))) >= 250


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_animated_image_keeps_only_the_first_frame(fmt: str) -> None:
    frames = [Image.new("RGB", (80, 80), color) for color in ((255, 0, 0), (0, 0, 255))]
    source = _save(frames[0], fmt, save_all=True, append_images=frames[1:], duration=100)
    assert getattr(Image.open(io.BytesIO(source)), "n_frames", 1) == 2
    result = assert_clean_jpeg(process_avatar(source))
    red, _, blue = result.getpixel((40, 40))
    assert red > 200 and blue < 60
    assert getattr(result, "n_frames", 1) == 1


@pytest.mark.parametrize(
    ("width", "height"),
    [(5001, 5000), (8000, 8000), (100_000, 100_000), (2_000_000_000, 1)],
)
def test_decompression_bomb_and_huge_dimensions_are_refused(width: int, height: int) -> None:
    assert width * height > MAX_PIXELS == Image.MAX_IMAGE_PIXELS
    data = huge_png_header(width, height)
    assert len(data) < 200
    with pytest.raises(UnsupportedImage):
        process_avatar(data)


def test_real_image_just_over_the_pixel_limit_is_refused() -> None:
    # Between the limit and twice the limit Pillow itself only warns.
    data = _save(Image.new("1", (5001, 5000)), "PNG")
    with pytest.raises(UnsupportedImage):
        process_avatar(data)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"this is a text file renamed to photo.jpg",
        b"\xff\xd8\xff\xe0" + b"\x00" * 100,
        _save(Image.new("RGB", (300, 300), (1, 2, 3)), "PNG")[:60],
        _save(Image.effect_noise((300, 300), 64), "JPEG")[:1000],
        _save(Image.new("RGB", (20, 20)), "GIF"),
        _save(Image.new("RGB", (20, 20)), "BMP"),
        _save(Image.new("RGB", (20, 20)), "TIFF"),
        b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n",
        b'<svg xmlns="http://www.w3.org/2000/svg"/>',
    ],
)
def test_non_images_and_other_formats_are_refused(data: bytes) -> None:
    with pytest.raises(UnsupportedImage):
        process_avatar(data)


# ---------------------------------------------------------------- API
async def _signup(api: AuthApi, phone: str = "09121234567") -> dict:
    return (await api.signup(phone=phone)).json()["tokens"]


async def _upload(
    api: AuthApi, tokens: dict, data: bytes, name: str = "me.png", content_type: str = "image/png"
):
    return await api.client.put(
        "/v1/me/avatar", files={"file": (name, data, content_type)}, headers=api.bearer(tokens)
    )


async def _me(api: AuthApi, tokens: dict) -> dict:
    return (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()


async def test_upload_stores_a_clean_jpeg_under_a_random_key(api: AuthApi) -> None:
    tokens = await _signup(api)
    r = await _upload(api, tokens, png_with_metadata(), name="Ali Rezaei.png")
    assert r.status_code == 200
    ((key, (data, content_type)),) = api.store.objects.items()
    assert KEY_PATTERN.fullmatch(key) and content_type == "image/jpeg"
    assert_clean_jpeg(data)
    expected = f"https://objects.invalid/{key}?expires=300"
    assert r.json()["avatar_url"] == expected
    assert (await _me(api, tokens))["avatar_url"] == expected
    assert await api.sql("SELECT avatar_key FROM users") == [(key,)]
    # Login also answers with the presigned URL.
    assert (await api.login()).json()["user"]["avatar_url"] == expected


async def test_content_decides_not_the_header_or_name(api: AuthApi) -> None:
    tokens = await _signup(api)
    r = await _upload(api, tokens, b"not an image", name="a.jpg", content_type="image/jpeg")
    assert r.status_code == 400 and r.json() == {"error": "unsupported_image"}
    assert api.store.objects == {}
    r = await _upload(api, tokens, png_with_metadata(), name="a.txt", content_type="text/plain")
    assert r.status_code == 200


async def test_replacing_removes_the_old_object(api: AuthApi) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens, png_with_metadata())
    (first,) = api.store.objects
    await _upload(api, tokens, png_with_metadata((100, 100)))
    (second,) = api.store.objects
    assert first != second
    assert await api.sql("SELECT avatar_key FROM users") == [(second,)]


async def test_old_object_is_deleted_only_after_the_commit(api: AuthApi) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens, png_with_metadata())
    seen: list = []
    real_delete = api.store.delete

    async def delete(key: str) -> None:
        seen.append((key, await api.sql("SELECT avatar_key FROM users")))
        await real_delete(key)

    api.store.delete = delete
    (old,) = api.store.objects
    await _upload(api, tokens, png_with_metadata((100, 100)))
    ((deleted, rows),) = seen
    assert deleted == old and rows[0][0] not in (None, old)


async def test_file_over_5_mib_is_413(api: AuthApi) -> None:
    tokens = await _signup(api)
    # Over the file limit but within the body allowance, then far over both.
    for size in (MAX_FILE_BYTES + 1, MAX_BODY_BYTES + 1, 8 * 1024 * 1024):
        r = await _upload(api, tokens, b"\x00" * size)
        assert r.status_code == 413 and r.json() == {"error": "too_large"}, size
    assert api.store.objects == {}


async def test_exactly_5_mib_is_not_too_large(api: AuthApi) -> None:
    tokens = await _signup(api)
    image = png_with_metadata((64, 64))
    r = await _upload(api, tokens, image + b"\x00" * (MAX_FILE_BYTES - len(image)))
    assert r.status_code == 200


def _multipart_chunks(total: int, counter: list[int]):
    async def stream():
        head = b'--B\r\nContent-Disposition: form-data; name="file"; filename="a"\r\n\r\n'
        yield head
        for _ in range(total // 65536):
            counter[0] += 65536
            yield b"\x00" * 65536
        yield b"\r\n--B--\r\n"

    return stream()


async def test_oversized_stream_without_length_is_cut_off_early(api: AuthApi) -> None:
    tokens = await _signup(api)
    counter = [0]
    r = await api.client.put(
        "/v1/me/avatar",
        content=_multipart_chunks(64 * 1024 * 1024, counter),
        headers=api.bearer(tokens) | {"Content-Type": "multipart/form-data; boundary=B"},
    )
    assert r.status_code == 413 and r.json() == {"error": "too_large"}
    assert counter[0] <= MAX_BODY_BYTES + 65536


async def test_declared_oversize_is_refused_before_reading(api: AuthApi) -> None:
    tokens = await _signup(api)
    counter = [0]
    r = await api.client.put(
        "/v1/me/avatar",
        content=_multipart_chunks(64 * 1024 * 1024, counter),
        headers=api.bearer(tokens)
        | {"Content-Type": "multipart/form-data; boundary=B", "Content-Length": "99999999"},
    )
    assert r.status_code == 413
    assert counter[0] == 0


async def test_unauthenticated_upload_is_refused_without_reading_the_body(api: AuthApi) -> None:
    counter = [0]
    r = await api.client.put(
        "/v1/me/avatar",
        content=_multipart_chunks(1024 * 1024, counter),
        headers={"Content-Type": "multipart/form-data; boundary=B"},
    )
    assert r.status_code == 401 and counter[0] == 0


@pytest.mark.parametrize(
    "request_options",
    [
        {},
        {"json": {"file": "x"}},
        {"data": {"file": "x"}},
        {"files": {"photo": ("a.png", b"x", "image/png")}},
        {"files": [("file", ("a", b"x")), ("file", ("b", b"y"))]},
        {"content": b"garbage", "headers": {"Content-Type": "multipart/form-data"}},
        {"content": b"garbage", "headers": {"Content-Type": "multipart/form-data; boundary=B"}},
    ],
)
async def test_malformed_upload_is_422(api: AuthApi, request_options: dict) -> None:
    tokens = await _signup(api)
    headers = api.bearer(tokens) | request_options.pop("headers", {})
    r = await api.client.put("/v1/me/avatar", headers=headers, **request_options)
    assert r.status_code == 422 and isinstance(r.json()["detail"], list)
    assert api.store.objects == {}


async def test_store_outage_on_upload_is_503_and_keeps_the_old_avatar(api: AuthApi) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens, png_with_metadata())
    before = await api.sql("SELECT avatar_key FROM users")
    api.store.fail = True
    r = await _upload(api, tokens, png_with_metadata((100, 100)))
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}
    assert await api.sql("SELECT avatar_key FROM users") == before


async def test_upload_racing_a_deletion_leaves_no_object(api: AuthApi) -> None:
    tokens = await _signup(api)
    real_put = api.store.put

    async def put_then_account_disappears(key: str, data: bytes, content_type: str) -> None:
        await real_put(key, data, content_type)
        await api.sql("UPDATE users SET deleted_at = now()")

    api.store.put = put_then_account_disappears
    r = await _upload(api, tokens, png_with_metadata())
    assert r.status_code == 401
    assert api.store.objects == {}
    assert await api.sql("SELECT avatar_key FROM users") == [(None,)]


async def test_delete_avatar(api: AuthApi) -> None:
    tokens = await _signup(api)
    headers = api.bearer(tokens)
    await _upload(api, tokens, png_with_metadata())
    r = await api.client.delete("/v1/me/avatar", headers=headers)
    assert r.status_code == 204
    assert api.store.objects == {}
    assert (await _me(api, tokens))["avatar_url"] is None
    assert await api.sql("SELECT avatar_key FROM users") == [(None,)]
    # Also when there is none.
    assert (await api.client.delete("/v1/me/avatar", headers=headers)).status_code == 204


async def test_delete_avatar_succeeds_when_the_store_is_down(api: AuthApi) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens, png_with_metadata())
    api.store.fail = True
    r = await api.client.delete("/v1/me/avatar", headers=api.bearer(tokens))
    assert r.status_code == 204
    assert await api.sql("SELECT avatar_key FROM users") == [(None,)]


async def test_avatar_only_changes_the_callers_row(api: AuthApi) -> None:
    a = await _signup(api, "09121234567")
    b = await _signup(api, "09351234567")
    await _upload(api, b, png_with_metadata())
    await _upload(api, a, png_with_metadata())
    await api.client.delete("/v1/me/avatar", headers=api.bearer(a))
    assert (await _me(api, a))["avatar_url"] is None
    assert (await _me(api, b))["avatar_url"] is not None
    assert len(api.store.objects) == 1


async def test_upload_is_limited_to_10_per_hour_per_user(api: AuthApi) -> None:
    a = await _signup(api, "09121234567")
    b = await _signup(api, "09351234567")
    image = png_with_metadata((32, 32))
    for attempt in range(10):  # refused uploads count too
        r = await _upload(api, a, image if attempt % 2 else b"not an image")
        assert r.status_code in (200, 400)
    r = await _upload(api, a, image)
    assert r.status_code == 429 and r.json() == {"error": "rate_limited"}
    assert 0 < int(r.headers["retry-after"]) <= 3600
    assert (await _upload(api, b, image)).status_code == 200


async def test_rate_limit_is_checked_before_the_body_is_read(api: AuthApi) -> None:
    tokens = await _signup(api)
    for _ in range(10):
        await _upload(api, tokens, b"x")
    counter = [0]
    r = await api.client.put(
        "/v1/me/avatar",
        content=_multipart_chunks(1024 * 1024, counter),
        headers=api.bearer(tokens) | {"Content-Type": "multipart/form-data; boundary=B"},
    )
    assert r.status_code == 429 and counter[0] == 0


async def test_upload_is_503_when_redis_is_down(api: AuthApi) -> None:
    tokens = await _signup(api)
    api.server.connected = False
    r = await _upload(api, tokens, png_with_metadata((32, 32)))
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}
    assert api.store.objects == {}


async def test_busy_decoder_is_503_after_a_short_wait(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert profile.DECODE_WAIT_SECONDS == 5
    monkeypatch.setattr(profile, "DECODE_WAIT_SECONDS", 0.05)
    tokens = await _signup(api)
    decodes = api.app.state.profile._decodes
    for _ in range(profile.MAX_PARALLEL_DECODES):
        await decodes.acquire()
    r = await _upload(api, tokens, png_with_metadata((32, 32)))
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}
    assert api.store.objects == {}
    for _ in range(profile.MAX_PARALLEL_DECODES):
        decodes.release()
    # No slot was lost, whether the decode succeeds or fails.
    for data, status in [(b"x", 400)] * 3 + [(png_with_metadata((32, 32)), 200)] * 3:
        assert (await _upload(api, tokens, data)).status_code == status


async def test_avatar_requires_authentication(api: AuthApi) -> None:
    assert (await api.client.delete("/v1/me/avatar")).status_code == 401
