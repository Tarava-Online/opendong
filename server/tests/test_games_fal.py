"""The 18+ Iraj Mirza fal (contract/games.md section 5): the pack outside git, the catalog state
and the endpoint. Every poem here is a FAKE with invented placeholder lines; no real text is in
the repo.
"""

import json
import random
from pathlib import Path

import pytest

from app.games.packs import FAL, FalPoem, PackError, Packs, parse_fal
from tests.conftest import AuthApi, DbEnv, set_enforcement, wipe
from tests.games_helpers import World, confirm_adult, make_world, withdraw_adult
from tests.groups_helpers import error


def poem(n: int, **over: object) -> dict:
    base = {
        "id": f"fake-{n}",
        "title": f"fake title {n}",
        "form": "ghete",
        "source_url": f"/fake/{n}",
        "lines": ["line one", "line two", "line three", "line four"],
        "positions": [0, 1, 0, 1],
        "summary": None,
    }
    return base | over


def pack(*poems: dict, **over: object) -> dict:
    return {"pack": FAL, "version": 1, "source": "fake", "poems": list(poems)} | over


def write(directory: Path, raw: object) -> None:
    directory.mkdir(exist_ok=True)
    (directory / f"{FAL}.json").write_text(json.dumps(raw), encoding="utf-8")


def poems_of(*ns: int) -> tuple[FalPoem, ...]:
    return parse_fal(pack(*(poem(n) for n in ns)))


# ---------------------------------------------------------------- the pack file
def test_a_good_pack_is_read_from_the_adult_directory(tmp_path: Path) -> None:
    write(tmp_path, pack(poem(1), poem(2, summary="fake summary", positions=[2, 3, -1, 0])))
    packs = Packs(tmp_path / "repo", tmp_path)
    packs.directory.mkdir()  # no word pack files: validate() skips them
    packs.validate()
    assert [p.id for p in packs.fal()] == ["fake-1", "fake-2"]
    assert packs.fal()[1].to_json()["summary"] == "fake summary"
    assert packs.fal()[0].to_json() == poem(1) | {"lines": poem(1)["lines"]}


def test_without_a_directory_or_a_file_there_is_no_fal(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    for packs in (Packs(tmp_path / "repo"), Packs(tmp_path / "repo", tmp_path)):
        packs.validate()
        assert packs.fal() == ()


@pytest.mark.parametrize(
    "bad",
    [
        [],
        pack(),  # no poems
        pack(poem(1), pack=None),
        pack(poem(1), version=2),
        pack(poem(1), poems="x"),
        pack(poem(1), poem(1)),  # duplicate id
        pack("not an object"),
        pack(poem(1, id="")),
        pack(poem(1, title=3)),
        pack(poem(1, lines=[])),
        pack(poem(1, lines=["line one", ""], positions=[0, 1])),
        pack(poem(1, lines=["line one", 5], positions=[0, 1])),
        pack(poem(1, positions=[0, 1])),  # not the length of the lines
        pack(poem(1, positions=[0, 1, 0, 4])),
        pack(poem(1, positions=[0, 1, 0, True])),
        pack(poem(1, positions=[0, 1, 0, "1"])),
        pack(poem(1, summary=5)),
        pack(poem(1, source_url=None)),
    ],
)
def test_a_bad_pack_file_stops_the_start(tmp_path: Path, bad: object) -> None:
    (tmp_path / "repo").mkdir()
    write(tmp_path, bad)
    with pytest.raises(PackError):
        Packs(tmp_path / "repo", tmp_path).validate()


def test_a_file_that_is_not_json_stops_the_start(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    (tmp_path / f"{FAL}.json").write_text("{", encoding="utf-8")
    with pytest.raises(PackError):
        Packs(tmp_path / "repo", tmp_path).validate()


# ---------------------------------------------------------------- over HTTP
@pytest.fixture(autouse=True)
async def clean_fal(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
    await wipe(
        db_env.admin_url,
        "TRUNCATE game_rooms, event_chat_unlocks, billing_purchase_tokens, billing_purchases, "
        "entitlement_grants CASCADE",
    )


@pytest.fixture
async def w(api: AuthApi) -> World:
    return await make_world(api)


def fal_url(w: World, group: dict | None = None) -> str:
    return f"{w.base(group)}/fal/iraj"


async def test_the_catalog_says_unavailable_without_a_pack(w: World) -> None:
    assert (await w.bob.get(w.base())).json()["fal_iraj"] == "unavailable"


async def test_the_catalog_says_open_with_a_pack_for_a_confirmed_member(w: World) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    await confirm_adult(w.bob)
    body = (await w.bob.get(w.base())).json()
    assert body["fal_iraj"] == "open" and body["adult_confirmed"] is True


async def test_the_catalog_says_confirm_until_the_caller_confirms(w: World) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    body = (await w.bob.get(w.base())).json()
    assert body["fal_iraj"] == "confirm" and body["adult_confirmed"] is False
    await confirm_adult(w.carol)  # someone else's confirmation does not count for bob
    assert (await w.bob.get(w.base())).json()["fal_iraj"] == "confirm"
    assert (await w.carol.get(w.base())).json()["fal_iraj"] == "open"
    await confirm_adult(w.bob)
    assert (await w.bob.get(w.base())).json()["fal_iraj"] == "open"
    await withdraw_adult(w.bob)
    assert (await w.bob.get(w.base())).json()["fal_iraj"] == "confirm"


async def test_the_catalog_says_unavailable_before_confirm(w: World) -> None:
    body = (await w.bob.get(w.base())).json()
    assert body["fal_iraj"] == "unavailable" and body["adult_confirmed"] is False


async def test_the_catalog_says_locked_without_the_games_right(w: World, db_env: DbEnv) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    await set_enforcement(db_env.admin_url, True)
    body = (await w.bob.get(w.base())).json()
    assert body["can_open"] is False and body["fal_iraj"] == "locked"


async def test_a_pack_that_is_not_loaded_is_404(w: World) -> None:
    assert error(await w.bob.get(fal_url(w))) == (404, "fal_unavailable")


async def test_an_adult_gets_a_random_poem(w: World) -> None:
    await confirm_adult(w.bob)
    await confirm_adult(w.alice)
    svc = w.api.app.state.games
    svc.fal = lambda: poems_of(1, 2, 3)
    svc.rng = random.Random(7)  # noqa: S311 - a seeded generator for the test
    seeded = random.Random(7)  # noqa: S311
    expected = seeded.choice(poems_of(1, 2, 3)).to_json()
    r = await w.bob.get(fal_url(w))
    assert r.status_code == 200, r.text
    assert r.json() == {"poem": expected}
    assert set(r.json()["poem"]) == {
        "id",
        "title",
        "form",
        "source_url",
        "lines",
        "positions",
        "summary",
    }
    seen = {(await w.alice.get(fal_url(w))).json()["poem"]["id"] for _ in range(30)}
    assert seen == {"fake-1", "fake-2", "fake-3"}


async def test_without_the_confirmation_it_is_403_and_after_it_200(w: World) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    assert error(await w.bob.get(fal_url(w))) == (403, "adult_confirmation_required")
    await confirm_adult(w.carol)
    assert error(await w.bob.get(fal_url(w))) == (403, "adult_confirmation_required")
    await confirm_adult(w.bob)
    assert (await w.bob.get(fal_url(w))).status_code == 200
    await withdraw_adult(w.bob)
    assert error(await w.bob.get(fal_url(w))) == (403, "adult_confirmation_required")


async def test_the_confirmation_of_another_group_member_does_not_open_the_fal(w: World) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    await confirm_adult(w.dave)  # dave is in group B only
    assert error(await w.bob.get(fal_url(w))) == (403, "adult_confirmation_required")


async def test_without_the_games_right_it_is_games_locked(w: World, db_env: DbEnv) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    await set_enforcement(db_env.admin_url, True)
    assert error(await w.bob.get(fal_url(w))) == (403, "games_locked")


async def test_a_group_the_caller_is_not_in_is_not_found(w: World) -> None:
    w.api.app.state.games.fal = lambda: poems_of(1)
    await confirm_adult(w.dave)
    assert error(await w.dave.get(fal_url(w))) == (404, "not_found")
    assert (await w.dave.get(fal_url(w, w.other))).status_code == 200
    assert error(await w.alice.get(fal_url(w, w.other))) == (404, "not_found")


async def test_the_fal_needs_a_signed_in_user(w: World, api: AuthApi) -> None:
    r = await api.client.get(fal_url(w))
    assert error(r) == (401, "unauthenticated")
