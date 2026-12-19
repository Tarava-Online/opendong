"""The pack loader (app/games/packs.py). Pure tests: files in a temporary directory."""

import json

import pytest

from app.games.engine import PackItem
from app.games.packs import PACK_DIR, PackError, PackMissing, Packs, cut_level, parse_pack


def item(n=1, **over):
    base = {"id": f"i{n}", "text": f"text {n}", "level": "family", "difficulty": 2}
    return {**base, **over}


def pack(game="pantomime", items=None, **over):
    body = {"pack": game, "version": 1, "items": [item(1)] if items is None else items}
    return {**body, **over}


def write(directory, game, body):
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    (directory / f"{game}.json").write_text(text, encoding="utf-8")


# --- parse_pack ---------------------------------------------------------------------------


def test_a_valid_pack_gives_pack_items():
    items = parse_pack(
        "pantomime",
        pack(
            items=[
                item(1, category="animal"),
                item(2, level="friends", difficulty=4, text="x" * 200),
                item(3, difficulty=1, text="آب‌پاش"),
            ]
        ),
    )
    assert items == (
        PackItem("i1", "text 1", "family", 2, "animal", None),
        PackItem("i2", "x" * 200, "friends", 4, None, None),
        PackItem("i3", "آب‌پاش", "family", 1, None, None),
    )


def test_an_empty_pack_is_valid():
    assert parse_pack("chance", pack("chance", items=[])) == ()


@pytest.mark.parametrize(
    "bad",
    [
        item(1, id=""),
        item(1, id=5),
        {k: v for k, v in item(1).items() if k != "id"},
        item(1, text=""),
        item(1, text="   "),
        item(1, text="x" * 201),
        item(1, text=7),
        {k: v for k, v in item(1).items() if k != "text"},
        item(1, level="adult"),
        item(1, level="Family"),
        item(1, level=None),
        {k: v for k, v in item(1).items() if k != "level"},
        item(1, difficulty=0),
        item(1, difficulty=5),
        item(1, difficulty=True),
        item(1, difficulty="2"),
        item(1, difficulty=2.0),
        item(1, difficulty=None),
        {k: v for k, v in item(1).items() if k != "difficulty"},
        item(1, category=3),
        item(1, kind="truth"),  # only for truth_dare
        item(1, kind="dare"),
        item(1, kind=""),
        "text",
        None,
        [],
    ],
)
def test_a_bad_item_is_refused(bad):
    with pytest.raises(PackError):
        parse_pack("pantomime", pack(items=[item(0), bad]))


def test_ids_must_be_unique_in_a_pack():
    with pytest.raises(PackError, match="duplicate id i1"):
        parse_pack("pantomime", pack(items=[item(1), item(2), item(1, text="other")]))
    parse_pack("pantomime", pack(items=[item(1), item(2)]))


def test_truth_dare_items_need_a_kind():
    ok = parse_pack(
        "truth_dare",
        pack("truth_dare", items=[item(1, kind="truth"), item(2, kind="dare")]),
    )
    assert [i.kind for i in ok] == ["truth", "dare"]
    for bad in (item(1), item(1, kind=None), item(1, kind="both"), item(1, kind=1)):
        with pytest.raises(PackError):
            parse_pack("truth_dare", pack("truth_dare", items=[bad]))


@pytest.mark.parametrize(
    "body",
    [
        pack(version=2),
        pack(version=True),
        pack(version="1"),
        pack(version=None),
        pack("chance"),  # the file says another game
        pack(items={}),
        pack(items="x"),
        {"pack": "pantomime", "version": 1, "items": None},
        {"pack": "pantomime", "items": []},
        {"version": 1, "items": []},
        [],
        "x",
        None,
    ],
)
def test_a_bad_envelope_is_refused(body):
    with pytest.raises(PackError):
        parse_pack("pantomime", body)


def test_extra_fields_are_ignored():
    items = parse_pack("pantomime", pack(items=[item(1, note="hello")], title="x"))
    assert len(items) == 1


# --- cut_level ----------------------------------------------------------------------------


def test_the_level_of_the_room_cuts_the_items():
    items = parse_pack(
        "pantomime",
        pack(items=[item(1), item(2, level="friends"), item(3), item(4, level="friends")]),
    )
    assert [i.id for i in cut_level(items, "family")] == ["i1", "i3"]
    # `friends` includes the `family` items.
    assert [i.id for i in cut_level(items, "friends")] == ["i1", "i2", "i3", "i4"]
    with pytest.raises(PackError):
        cut_level(items, "other")


def test_every_level_includes_the_ones_before_it():
    items = parse_pack(
        "pantomime",
        pack(
            items=[
                item(1),
                item(2, level="friends"),
                item(3, level="ruthless"),
            ]
        ),
    )
    extra = (*items, PackItem("a1", "adult text", "adult", 2, None, None))
    ids = {
        lv: [i.id for i in cut_level(extra, lv)]
        for lv in ("family", "friends", "ruthless", "adult")
    }
    assert ids == {
        "family": ["i1"],
        "friends": ["i1", "i2"],
        "ruthless": ["i1", "i2", "i3"],
        "adult": ["i3", "a1"],
    }
    # Without adult items an adult room keeps every level.
    assert [i.id for i in cut_level(items, "adult")] == ["i1", "i2", "i3"]


def test_the_adult_pack_comes_from_its_own_directory(tmp_path):
    repo, adult = tmp_path / "repo", tmp_path / "adult"
    repo.mkdir()
    adult.mkdir()
    write(repo, "pantomime", pack(items=[item(1), item(2, level="ruthless")]))
    write(adult, "pantomime", pack(items=[item(10, level="adult", text="fake adult text")]))
    packs = Packs(repo, adult)
    packs.validate()
    assert packs.has_adult("pantomime") and not packs.has_adult("chance")
    assert [i.id for i in packs.items("pantomime", "ruthless")] == ["i1", "i2"]
    # An adult room deals the ruthless and adult items only.
    assert [i.id for i in packs.items("pantomime", "adult")] == ["i2", "i10"]
    # No directory configured, or no file for the game: no adult level.
    assert not Packs(repo).has_adult("pantomime")
    packs.configure(tmp_path / "nowhere")
    assert not packs.has_adult("pantomime")


@pytest.mark.parametrize(
    "bad",
    [
        pack(items=[item(10, level="family")]),  # an adult pack holds adult items only
        pack(items=[item(10, level="ruthless")]),
        pack(items=[item(1, level="adult"), item(2, level="friends")]),
        pack(items=[item(1, level="adult")]),  # id of an item of the repository
    ],
)
def test_a_bad_adult_pack_raises(tmp_path, bad):
    repo, adult = tmp_path / "repo", tmp_path / "adult"
    repo.mkdir()
    adult.mkdir()
    write(repo, "pantomime", pack(items=[item(1)]))
    write(adult, "pantomime", bad)
    with pytest.raises(PackError):
        Packs(repo, adult).validate()


def test_the_level_adult_is_never_allowed_in_a_pack_of_the_repository(tmp_path):
    with pytest.raises(PackError):
        parse_pack("pantomime", pack(items=[item(1, level="adult")]))
    write(tmp_path, "pantomime", pack(items=[item(1, level="adult")]))
    with pytest.raises(PackError):
        Packs(tmp_path).validate()
    # `ruthless` is fine there.
    assert parse_pack("pantomime", pack(items=[item(1, level="ruthless")]))[0].level == "ruthless"


# --- Packs --------------------------------------------------------------------------------


def test_items_come_cut_to_the_level(tmp_path):
    write(tmp_path, "pantomime", pack(items=[item(1), item(2, level="friends")]))
    packs = Packs(tmp_path)
    assert [i.id for i in packs.items("pantomime", "family")] == ["i1"]
    assert [i.id for i in packs.items("pantomime", "friends")] == ["i1", "i2"]


def test_a_missing_file_is_an_error_only_when_the_game_is_started(tmp_path):
    write(tmp_path, "pantomime", pack())
    packs = Packs(tmp_path)
    packs.validate()  # truth_dare, esm_famil and chance have no file yet: fine
    assert packs.items("pantomime", "family")
    for game in ("truth_dare", "esm_famil", "chance"):
        with pytest.raises(PackMissing):
            packs.items(game, "family")
    assert issubclass(PackMissing, PackError)
    # The content can land later without a restart of the check.
    write(tmp_path, "chance", pack("chance"))
    assert packs.items("chance", "friends")


def test_a_directory_that_does_not_exist_is_like_no_files(tmp_path):
    packs = Packs(tmp_path / "nowhere")
    packs.validate()
    with pytest.raises(PackMissing):
        packs.items("pantomime", "family")


def test_a_bad_file_raises_at_startup(tmp_path):
    write(tmp_path, "pantomime", pack())
    write(tmp_path, "chance", pack("chance", items=[item(1, difficulty=9)]))
    with pytest.raises(PackError, match="chance"):
        Packs(tmp_path).validate()
    # Also a bad file of a game that is never used.
    (tmp_path / "chance.json").unlink()
    write(tmp_path, "esm_famil", "{not json")
    with pytest.raises(PackError, match="not JSON"):
        Packs(tmp_path).validate()


@pytest.mark.parametrize("content", ["", "[]", "null", '{"pack": "pantomime"}', "﻿{}"])
def test_bad_content_raises(tmp_path, content):
    write(tmp_path, "pantomime", content)
    with pytest.raises(PackError):
        Packs(tmp_path).validate()
    with pytest.raises(PackError):
        Packs(tmp_path).items("pantomime", "family")


def test_a_file_that_is_not_utf8_raises(tmp_path):
    (tmp_path / "pantomime.json").write_bytes(b'{"pack": "\xff\xfe"}')
    with pytest.raises(PackError):
        Packs(tmp_path).validate()


def test_a_file_of_the_wrong_game_raises(tmp_path):
    write(tmp_path, "pantomime", pack("chance"))
    with pytest.raises(PackError):
        Packs(tmp_path).validate()


def test_an_unknown_game_and_a_bad_level_raise(tmp_path):
    write(tmp_path, "pantomime", pack())
    packs = Packs(tmp_path)
    with pytest.raises(PackError):
        packs.items("poker", "family")
    with pytest.raises(PackError):
        packs.items("pantomime", "other")
    # A name that could point out of the directory is not a game.
    with pytest.raises(PackError):
        packs.items("../pantomime", "family")


def test_a_pack_is_read_once(tmp_path):
    write(tmp_path, "pantomime", pack())
    packs = Packs(tmp_path)
    first = packs.items("pantomime", "family")
    write(tmp_path, "pantomime", "{broken")
    assert packs.items("pantomime", "family") == first


def test_the_packs_of_the_repository_are_valid():
    # The content may not be there yet; what is there must load.
    Packs(PACK_DIR).validate()


def test_only_the_cards_of_truth_dare_have_a_place_for_a_name():
    packs = Packs(PACK_DIR)
    for game in ("pantomime", "truth_dare", "esm_famil", "chance"):
        for i in packs.items(game, "friends"):
            rest = i.text.replace("{b}", "") if game == "truth_dare" else i.text
            assert "{" not in rest and "}" not in rest, i.id


def test_the_ruthless_cards_of_truth_dare():
    packs = Packs(PACK_DIR)
    ruthless = [i for i in packs.items("truth_dare", "ruthless") if i.level == "ruthless"]
    assert all(i.difficulty == 4 for i in ruthless)
    # 27 new dares, td-1293 to td-1319, plus the old sharp cards of friends.
    new = [i for i in ruthless if int(i.id.split("-")[1]) >= 1293]
    assert len(new) == 27 and {i.kind for i in new} == {"dare"}
    assert {i.category for i in new} == {"جرئت"}
    assert len(ruthless) > 27
    # Friends keeps difficulty 3 and lower; nothing sharp is left in it.
    friends = [i for i in packs.items("truth_dare", "friends") if i.level == "friends"]
    assert friends and max(i.difficulty for i in friends) == 3
    # The repository holds no adult item.
    assert all(i.level != "adult" for i in packs.items("truth_dare", "adult"))
    for kind in ("truth", "dare"):
        assert any(i.kind == kind for i in packs.items("truth_dare", "friends"))


def test_truth_dare_has_enough_cards_without_a_name_for_every_band():
    cards = Packs(PACK_DIR).items("truth_dare", "family")
    for kind in ("truth", "dare"):
        for difficulty in (1, 2, 3):
            same = [c for c in cards if c.kind == kind and c.difficulty == difficulty]
            assert len([c for c in same if "{b}" not in c.text]) >= 15


def test_pantomime_has_thousands_of_different_words():
    words = Packs(PACK_DIR).items("pantomime", "friends")
    assert len(words) >= 3000
    assert len({w.text.replace("\u200c", "").replace(" ", "") for w in words}) == len(words)
    assert all(w.category and len(w.text) <= 80 for w in words)
    family = Packs(PACK_DIR).items("pantomime", "family")
    for difficulty, least in ((1, 200), (2, 800), (3, 1400), (4, 450)):
        assert sum(w.difficulty == difficulty for w in family) >= least
