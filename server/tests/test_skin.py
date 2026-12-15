"""The seasonal skin (DONG-124): what is served, and what never is."""

import io
import json
import os
from pathlib import Path

import pytest
from PIL import Image

from app.skin.cli import main as check
from app.skin.loader import SkinError, SkinSource, load_skin

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy" / "skin.example.json"


def skin() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def write(directory: Path, data: dict) -> Path:
    (directory / "skin.json").write_text(json.dumps(data), encoding="utf-8")
    return directory


def picture(size=(320, 160), fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (20, 56, 42)).save(out, format=fmt)
    return out.getvalue()


def test_the_example_is_valid(tmp_path: Path) -> None:
    loaded = load_skin(write(tmp_path, skin()))
    assert loaded is not None
    assert loaded.picture is None
    assert loaded.body["from"] == "2026-12-25"
    assert loaded.body["banner"]["image"] is None
    assert check([str(tmp_path)]) == 0


def test_nothing_to_serve(tmp_path: Path) -> None:
    assert load_skin(tmp_path) is None
    assert SkinSource(None).current() is None
    assert check([str(tmp_path)]) == 0


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.update({"to": "2026-12-24"}),  # ends before it starts
        lambda s: s.update({"to": "2027-03-01"}),  # too long
        lambda s: s["light"].update({"secondary": "#000000"}),  # credit is fixed
        lambda s: s["light"].update({"error": "#000000"}),  # debt is fixed
        lambda s: s["light"].pop("primary"),
        lambda s: s["light"].update({"primary": "red"}),
        lambda s: s["light"].update({"onSurface": s["light"]["surface"]}),
        # A dark surface in the light palette hides the debt colour.
        lambda s: s["light"].update(
            {"surface": "#BA1A1A", "surfaceContainerLowest": "#FFFFFF", "onSurface": "#FFFFFF"}
        ),
        lambda s: s["banner"].update({"text": s["banner"]["background"]}),
        lambda s: s["banner"].update({"image": "../secret.png"}),
        lambda s: s.update({"cover": "../secret.png"}),
        lambda s: s.update({"extra": 1}),
    ],
)
def test_wrong_files_are_refused(tmp_path: Path, change) -> None:
    data = skin()
    change(data)
    write(tmp_path, data)
    with pytest.raises(SkinError):
        load_skin(tmp_path)
    assert SkinSource(tmp_path).current() is None
    assert check([str(tmp_path)]) == 1


@pytest.mark.parametrize(
    "content",
    [b"not a picture", picture(size=(2000, 10)), picture(fmt="GIF"), b"\x89PNG" + b"0" * 600_000],
)
def test_wrong_pictures_are_refused(tmp_path: Path, content: bytes) -> None:
    data = skin()
    data["banner"]["image"] = "banner.png"
    write(tmp_path, data)
    (tmp_path / "banner.png").write_bytes(content)
    with pytest.raises(SkinError):
        load_skin(tmp_path)


def test_a_missing_picture_hides_the_skin_until_it_arrives(tmp_path: Path) -> None:
    data = skin()
    data["banner"]["image"] = "banner.png"
    source = SkinSource(write(tmp_path, data))
    assert source.current() is None
    (tmp_path / "banner.png").write_bytes(picture())
    loaded = source.current()
    assert loaded is not None
    assert loaded.picture is not None
    assert loaded.body["banner"]["image"] == loaded.picture.sha256
    (tmp_path / "skin.json").unlink()
    assert source.current() is None


def test_a_broken_link_does_not_freeze_the_skin(tmp_path: Path) -> None:
    (tmp_path / "stale").symlink_to(tmp_path / "gone")
    source = SkinSource(write(tmp_path, skin()))
    assert source.current() is not None
    (tmp_path / "skin.json").unlink()
    assert source.current() is None


def test_a_pipe_is_refused_without_waiting(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "skin.json")
    with pytest.raises(SkinError):
        load_skin(tmp_path)


def test_an_animated_picture_is_refused(tmp_path: Path) -> None:
    frames = [Image.new("RGB", (8, 8), colour) for colour in ("red", "blue")]
    frames[0].save(tmp_path / "banner.png", save_all=True, append_images=frames[1:])
    data = skin()
    data["banner"]["image"] = "banner.png"
    with pytest.raises(SkinError):
        load_skin(write(tmp_path, data))


async def test_the_picture_has_its_own_lower_limit(make_api) -> None:
    api = await make_api()
    path = "/v1/skin/banner/" + "0" * 64
    for _ in range(30):
        assert (await api.client.get(path)).status_code == 404
    assert (await api.client.get(path)).status_code == 429
    assert (await api.client.get("/v1/skin")).status_code == 200


async def test_the_api_serves_the_skin_without_signing_in(make_api, tmp_path: Path) -> None:
    data = skin()
    data["banner"]["image"] = "banner.webp"
    write(tmp_path, data)
    content = picture(fmt="WEBP")
    (tmp_path / "banner.webp").write_bytes(content)
    api = await make_api(skin_dir=tmp_path)

    answer = await api.client.get("/v1/skin")
    assert answer.status_code == 200
    body = answer.json()["skin"]
    assert body["id"] == "christmas-2026"
    assert (body["from"], body["to"]) == ("2026-12-25", "2027-01-02")
    assert body["light"] == data["light"]

    got = await api.client.get(f"/v1/skin/banner/{body['banner']['image']}")
    assert got.status_code == 200
    assert got.headers["content-type"] == "image/webp"
    assert got.content == content
    assert (await api.client.get("/v1/skin/banner/" + "0" * 64)).status_code == 404


async def test_the_api_answers_null_without_a_directory(make_api) -> None:
    api = await make_api()
    assert (await api.client.get("/v1/skin")).json() == {"skin": None}


async def test_the_api_serves_the_default_cover(make_api, tmp_path: Path) -> None:
    data = skin()
    data["cover"] = "cover.png"
    write(tmp_path, data)
    api = await make_api(skin_dir=tmp_path)
    # Not half a season: the picture is still on its way.
    assert (await api.client.get("/v1/skin")).json() == {"skin": None}
    (tmp_path / "cover.png").write_bytes(picture())

    body = (await api.client.get("/v1/skin")).json()["skin"]
    assert body["banner"]["image"] is None
    got = await api.client.get(f"/v1/skin/cover/{body['cover']}")
    assert got.status_code == 200
    assert got.headers["content-type"] == "image/png"
    assert got.content == picture()
    # Each route gives its own picture only.
    assert (await api.client.get(f"/v1/skin/banner/{body['cover']}")).status_code == 404
    assert (await api.client.get("/v1/skin/cover/" + "0" * 64)).status_code == 404
