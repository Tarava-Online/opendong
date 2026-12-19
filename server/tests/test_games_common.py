"""Helpers of the games tests, and tests of the shared engine helpers. No database."""

import copy
import json
import random

import pytest

from app.games.engine import Ctx, GameError, PackItem, Player
from app.games.engines.common import draw, fold, time_ms
from app.games.registry import ENGINES

CODES = {"wrong_phase", "not_allowed", "invalid_action", "not_enough_players", "hold_used"}


def make_rng(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311  (seeded on purpose)


def make_items(
    prefix: str = "w", family: int = 3, friends: int = 3, kinds: bool = False
) -> list[PackItem]:
    """Items of both levels, difficulties 1 to 4, with unique ASCII texts like ``w-family-3-1``."""
    out = []
    for level, count in (("family", family), ("friends", friends)):
        for difficulty in (1, 2, 3, 4):
            for n in range(count):
                kind = ("truth", "dare")[n % 2] if kinds else None
                tag = f"{prefix}-{level}-{difficulty}-{n}"
                out.append(PackItem(tag, f"TEXT-{tag}", level, difficulty, "cat", kind))
    return out


def make_players(
    n: int,
    bands: dict[int, str] | None = None,
    nokhodi: tuple[int, ...] = (),
    teams: dict[int, int] | None = None,
) -> list[Player]:
    bands, teams = bands or {}, teams or {}
    return [Player(f"p{i}", bands.get(i, "adult"), i in nokhodi, teams.get(i)) for i in range(n)]


def make_ctx(items, now: int = 1_000_000, seed: int = 1, level: str = "family") -> Ctx:
    return Ctx(now, make_rng(seed), items, level)


def at(ctx: Ctx, now: int) -> Ctx:
    """The same random source, items and level, another time."""
    return Ctx(now, ctx.rng, ctx.items, ctx.level)


def refused(code: str, fn, *args) -> None:
    with pytest.raises(GameError) as info:
        fn(*args)
    assert info.value.code == code


def jsonable(state: dict) -> None:
    assert json.loads(json.dumps(state)) == state


def pure(fn, state: dict, *args):
    """Call ``fn(state, ...)``, check that the input did not change, return the result."""
    before = copy.deepcopy(state)
    out = fn(state, *args)
    assert state == before
    return out


def dump(view: dict) -> str:
    return json.dumps(view, ensure_ascii=False)


def viewers(ids: list[str]) -> list[frozenset[str]]:
    """No player, each single player, and a phone with several players."""
    return [frozenset(), *(frozenset({i}) for i in ids), frozenset(ids[:3])]


DATAS = [
    {},
    {"agree": True},
    {"agree": False},
    {"agree": "yes"},
    {"kind": "truth"},
    {"kind": "dare"},
    {"kind": "nope"},
    {"answers": {"name": "ali", "city": "x" * 41}},
    {"answers": {"name": "x", "family": "y", "city": "z"}},
    {"answers": {"nope": "a"}},
    {"answers": []},
    {"player_id": "p1", "column": "name", "on": True},
    {"player_id": "p0", "column": "name", "on": False},
    {"player_id": "ghost", "column": "name", "on": True},
    {"player_id": "p2", "column": "zzz", "on": True},
    None,
    [],
]


def random_play(engine, state, items, ids, types, seed, steps=70, joiners=()):
    """Random legal and illegal calls. Only GameError may come out, state stays JSON."""
    rng = make_rng(seed)
    now = 1_000_000
    pool = [*ids, "ghost"]
    joiners = list(joiners)
    for _ in range(steps):
        now += rng.choice([0, 0, 400, 5_000, 25_000, 90_000, 400_000])
        ctx = Ctx(now, rng, items)
        roll = rng.random()
        try:
            if roll < 0.78:
                typ = rng.choice([*types, "bogus"])
                new = engine.apply(state, rng.choice(pool), typ, rng.choice(DATAS), ctx)
            elif roll < 0.86:
                new = engine.leave(state, rng.choice(pool), ctx)
            elif roll < 0.9 and engine.late_join and joiners:
                new = engine.join(state, joiners.pop(), ctx)
            else:
                new = engine.tick(state, ctx)
        except GameError as exc:
            assert exc.code in CODES
            continue
        jsonable(new)
        state = new
        for mine in (frozenset(), frozenset({rng.choice(ids)}), frozenset(ids)):
            jsonable(engine.view(state, mine, ctx))
        assert isinstance(engine.deadline(state), int | None)
        assert all(isinstance(v, int) and v >= 0 for v in engine.scores(state).values())
    return state, now


# --- the shared helpers -------------------------------------------------------------------


def test_registry_has_the_four_engines():
    assert set(ENGINES) == {"pantomime", "truth_dare", "esm_famil", "chance"}
    for name, engine in ENGINES.items():
        assert engine.game == name
        assert engine.min_players <= engine.max_players


def test_fold_arabic_forms_and_marks():
    assert fold("كتاب") == fold("کتاب")
    assert fold("علي") == fold("علی")
    assert fold("آب") == fold("اب")
    assert fold("می‌روم") == fold("میروم")
    assert fold("مَدرَسه") == fold("مدرسه")
    assert fold("  ab   CD ") == "ab cd"
    assert fold("ً") == ""


def test_time_ms_uses_the_largest_factor():
    adult = {"band": "adult", "nokhodi": False}
    nokhodi = {"band": "adult", "nokhodi": True}
    teen_nokhodi = {"band": "teen", "nokhodi": True}
    small = {"band": "small", "nokhodi": True}
    assert time_ms(60, [adult]) == 60_000
    assert time_ms(60, [nokhodi]) == 90_000
    assert time_ms(60, [teen_nokhodi]) == 90_000
    assert time_ms(60, [small]) == 120_000
    assert time_ms(60, [adult, nokhodi]) == 90_000


def test_draw_prefers_the_difficulties_of_the_band_in_order():
    items = make_items(family=1, friends=0)
    rng = make_rng(3)
    # One item per difficulty. The list of the band goes first; after it any item counts.
    for band, order in (
        ("adult", [3, 2, 4, 1]),
        ("teen", [2, 3, 1]),
        ("child", [1, 2]),
        ("small", [1]),
    ):
        used: list[str] = []
        got = []
        for _ in range(4):
            item, used = draw(items, used, band, False, rng)
            got.append(item.difficulty)
        assert got[: len(order)] == order
        assert sorted(got) == [1, 2, 3, 4]


def test_draw_does_not_repeat_until_the_pool_is_empty_then_starts_again():
    items = make_items(family=2, friends=0)
    rng = make_rng(5)
    used: list[str] = []
    seen = []
    for _ in range(len(items)):
        item, used = draw(items, used, "adult", True, rng)
        seen.append(item.id)
    assert sorted(seen) == sorted(i.id for i in items)
    item, used = draw(items, used, "adult", True, rng)
    assert used == [item.id]


def test_draw_family_only_and_kind_and_cap():
    items = make_items(family=2, friends=2, kinds=True)
    rng = make_rng(9)
    for _ in range(40):
        item, _ = draw(items, [], "adult", True, rng, kind="dare", max_difficulty=2)
        assert item.level == "family" and item.kind == "dare" and item.difficulty <= 2
    refused("invalid_action", draw, [], [], "adult", False, rng)
    refused("invalid_action", draw, items, [], "adult", True, rng, "nope")


def test_draw_avoids_the_given_item_when_there_is_a_choice():
    items = make_items(family=2, friends=0)
    rng = make_rng(2)
    for _ in range(60):
        item, _ = draw(items, [], "adult", True, rng, avoid="w-family-3-0")
        assert item.id != "w-family-3-0"
    single = items[:1]
    item, _ = draw(single, [], "adult", True, rng, avoid=single[0].id)
    assert item.id == single[0].id
