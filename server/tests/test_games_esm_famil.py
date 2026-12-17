"""Esm-famil engine (contract/games.md, 4.3). Pure tests, no database."""

import pytest

from app.games.engine import Ctx, PackItem, Player
from app.games.registry import ENGINES
from tests.test_games_common import (
    at,
    dump,
    jsonable,
    make_ctx,
    make_players,
    make_rng,
    pure,
    random_play,
    refused,
    viewers,
)

E = ENGINES["esm_famil"]
T0 = 1_000_000
TYPES = ["save", "submit", "reject", "confirm"]
COLS3 = ["name", "family", "city"]
ANY = {"answers": {}, "player_id": "p0", "column": "name", "on": True}


def letter(char, difficulty=1, n=0):
    return PackItem(f"L{n}-{char}-d{difficulty}", char, "family", difficulty, None, None)


DIFFICULTIES = [1, 1, 2, 3, 4, 1, 2, 3, 4, 2]
LETTERS = [letter(c, d, n) for n, (c, d) in enumerate(zip("بمسکژتشرنچ", DIFFICULTIES, strict=True))]


def new(n=3, seed=1, bands=None, nokhodi=(), items=None, **opts):
    items = items or [letter("ب")]
    ctx = make_ctx(items, T0, seed)
    return E.start(make_players(n, bands, nokhodi), E.options(opts), ctx), ctx


def go(state, ctx, pid, typ, data=None, now=T0 + 1000):
    return E.apply(state, pid, typ, data or {}, at(ctx, now))


def submit(state, ctx, pid, answers, now=T0 + 1000):
    return go(state, ctx, pid, "submit", {"answers": answers}, now)


def play_round(answers_by_player, items=None, **kw):
    """Everybody submits; returns the state in `check`."""
    n = len(answers_by_player)
    state, ctx = new(n, items=items, columns=COLS3, **kw)
    for i, answers in enumerate(answers_by_player):
        state = submit(state, ctx, f"p{i}", answers)
    assert state["phase"] == "check"
    return state, ctx


def cells(state, ctx, pid, col):
    view = E.view(state, frozenset(), ctx)
    row = next(r for r in view["sheet"] if r["player_id"] == pid)
    return row["answers"][col]


# --- options and start --------------------------------------------------------------------


def test_options():
    assert E.options({}) == {
        "rounds": 3,
        "seconds": 120,
        "columns": ["name", "family", "city", "food", "animal", "fruit", "color", "thing"],
    }
    assert E.options({"columns": ("name", "city", "car")})["columns"] == ["name", "city", "car"]
    assert E.options({"rounds": 10, "seconds": 300})["seconds"] == 300
    allc = ["name", "family", "city", "country", "food", "animal", "fruit", "color", "thing", "job"]
    assert E.options({"columns": allc})["columns"] == allc
    for bad in (
        {"rounds": 0},
        {"rounds": 11},
        {"seconds": 59},
        {"seconds": 301},
        {"columns": ["name", "city"]},
        {"columns": ["name", "city", "city"]},
        {"columns": ["name", "city", "colour"]},
        {"columns": [*COLS3, "food", "animal", "fruit", "color", "thing", "flower", "job", "car"]},
        {"columns": "name"},
        {"columns": [1, 2, 3]},
        {"nope": 1},
    ):
        refused("invalid_action", E.options, bad)
    assert (E.min_players, E.max_players, E.teams, E.late_join) == (2, 20, False, False)
    assert E.levels == ("family",)


def test_start_and_the_first_view():
    state, ctx = new(3, rounds=2)
    jsonable(state)
    assert state["phase"] == "write" and state["round"] == 1
    assert E.deadline(state) == T0 + 120_000 and not E.finished(state)
    assert E.scores(state) == {"p0": 0, "p1": 0, "p2": 0}
    view = E.view(state, frozenset({"p1"}), ctx)
    assert view == {
        "phase": "write",
        "round": 1,
        "rounds": 2,
        "letter": "ب",
        "columns": E.options({})["columns"],
        "submitted": [],
        "my_answers": {"p1": {}},
        "sheet": None,
        "progress": {
            "round": 1,
            "rounds": 2,
            "turns_done": 0,
            "turns_left": 2,
            "deadline": T0 + 120_000,
        },
        "results": None,
        "awards": None,
    }


def test_start_refusals():
    ctx = make_ctx([letter("ب")], T0)
    refused("not_enough_players", E.start, make_players(1), E.options({}), ctx)
    refused("invalid_action", E.start, make_players(21), E.options({}), ctx)
    refused("invalid_action", E.start, make_players(2), E.options({}), make_ctx([], T0))
    only_hard = [letter("ب", 3), letter("م", 4, 1)]
    E.start(make_players(2), E.options({}), make_ctx(only_hard, T0))
    refused(
        "invalid_action",
        E.start,
        make_players(2, bands={0: "child"}),
        E.options({}),
        make_ctx(only_hard, T0),
    )


def test_the_time_follows_the_slowest_player():
    for kw, ms in (
        ({}, 120_000),
        ({"bands": {1: "teen"}}, 144_000),
        ({"bands": {1: "child"}}, 180_000),
        ({"bands": {2: "small"}}, 240_000),
        ({"nokhodi": (0,)}, 180_000),
        ({"nokhodi": (0,), "bands": {1: "small"}}, 240_000),
    ):
        state, _ = new(3, **kw)
        assert E.deadline(state) == T0 + ms, kw


def test_letters_follow_the_weakest_band_and_children_get_easy_ones():
    state, ctx = new(3, items=LETTERS, rounds=10, seed=2)
    for _ in range(10):
        assert "-d3" in state["letter"]["id"] or state["round"] > 1
        state = E.tick(state, at(ctx, state["deadline"]))
        state = go(state, ctx, "p0", "confirm", now=T0)
    assert E.finished(state)
    for band in ("child", "small"):
        state, ctx = new(3, items=LETTERS, rounds=10, seed=2, bands={1: band})
        for _ in range(10):
            assert state["letter"]["id"].endswith(("-d1", "-d2")), state["letter"]
            state = E.tick(state, at(ctx, state["deadline"]))
            state = go(state, ctx, "p0", "confirm", now=T0)
    state, ctx = new(3, items=LETTERS, bands={1: "teen"}, seed=2)
    assert state["letter"]["id"].endswith("-d2")


def test_letters_do_not_repeat_until_the_pool_is_empty():
    items = [letter("ب", 1, 0), letter("م", 1, 1), letter("س", 1, 2)]
    state, ctx = new(2, items=items, rounds=6)
    seen = []
    for _ in range(6):
        seen.append(state["letter"]["id"])
        state = E.tick(state, at(ctx, state["deadline"]))
        state = go(state, ctx, "p0", "confirm", now=T0)
    assert len(set(seen[:3])) == 3 and len(set(seen[3:])) == 3 and E.finished(state)


# --- writing ------------------------------------------------------------------------------


def test_save_keeps_a_draft_that_only_the_owner_sees():
    state, ctx = new(3, columns=COLS3)
    data = {"answers": {"name": " بابک ", "city": "بم"}}
    out = pure(E.apply, state, "p1", "save", data, at(ctx, T0 + 5))
    assert out["answers"]["p1"] == {"name": "بابک", "family": "", "city": "بم"}
    assert out["submitted"] == []
    mine = E.view(out, frozenset({"p1"}), ctx)
    assert mine["my_answers"] == {"p1": {"name": "بابک", "family": "", "city": "بم"}}
    for other in (frozenset(), frozenset({"p0"}), frozenset({"p0", "p2"})):
        assert "بابک" not in dump(E.view(out, other, ctx))
    again = go(out, ctx, "p1", "save", {"answers": {"family": "بنی"}})
    assert again["answers"]["p1"] == {"name": "", "family": "بنی", "city": ""}
    assert E.deadline(again) == E.deadline(state)  # saving never moves the clock


def test_submit_is_final():
    state, ctx = new(3, columns=COLS3)
    state = submit(state, ctx, "p1", {"name": "بابک"})
    assert state["submitted"] == ["p1"] and state["phase"] == "write"
    view = E.view(state, frozenset({"p0"}), ctx)
    assert view["submitted"] == ["p1"] and view["my_answers"] == {"p0": {}}
    refused("wrong_phase", submit, state, ctx, "p1", {"name": "بهرام"})
    refused("wrong_phase", go, state, ctx, "p1", "save", {"answers": {}})


@pytest.mark.parametrize("typ", ["save", "submit"])
def test_answer_refusals(typ):
    state, ctx = new(3, columns=COLS3)
    for bad in (
        {"answers": {"name": "x" * 41}},
        {"answers": {"name": 5}},
        {"answers": {"name": None}},
        {"answers": {"colour": "a"}},
        {"answers": {"food": "a"}},  # a column that this room does not have
        {"answers": "x"},
        {"answers": []},
        {},
    ):
        refused("invalid_action", go, state, ctx, "p0", typ, bad)
    refused("invalid_action", E.apply, state, "p0", typ, None, at(ctx, T0))
    refused("not_allowed", go, state, ctx, "ghost", typ, {"answers": {}})
    ok = go(state, ctx, "p0", typ, {"answers": {"name": "x" * 40}})
    assert ok["answers"]["p0"]["name"] == "x" * 40
    # Only a trimmed text counts for the length.
    go(state, ctx, "p0", typ, {"answers": {"name": "  " + "y" * 40 + "  "}})
    refused("wrong_phase", go, state, ctx, "p0", typ, {"answers": {}}, T0 + 120_000)


def test_all_submitted_ends_the_write_phase_at_once():
    state, ctx = new(3, columns=COLS3)
    state = submit(state, ctx, "p0", {"name": "بابک"})
    state = submit(state, ctx, "p1", {})
    assert state["phase"] == "write"
    state = submit(state, ctx, "p2", {})
    assert state["phase"] == "check" and E.deadline(state) is None
    view = E.view(state, frozenset(), ctx)
    assert view["sheet"] is not None and view["submitted"] == ["p0", "p1", "p2"]
    refused("wrong_phase", submit, state, ctx, "p0", {})


def test_the_deadline_ends_the_write_phase_with_the_drafts():
    state, ctx = new(3, columns=COLS3)
    state = go(state, ctx, "p0", "save", {"answers": {"name": "بابک"}})
    assert pure(E.tick, state, at(ctx, T0 + 119_999)) == state
    out = pure(E.tick, state, at(ctx, T0 + 120_000))
    assert out["phase"] == "check"
    assert cells(out, ctx, "p0", "name")["text"] == "بابک"
    assert cells(out, ctx, "p0", "name")["points"] == 20
    refused("wrong_phase", go, state, ctx, "p0", "save", {"answers": {}}, T0 + 120_000)


def test_the_first_submit_cuts_the_time_to_twenty_seconds():
    state, ctx = new(3, columns=COLS3)
    state = submit(state, ctx, "p0", {}, T0 + 10_000)
    assert E.deadline(state) == T0 + 30_000
    # A second submit does not cut again.
    state = submit(state, ctx, "p1", {}, T0 + 20_000)
    assert E.deadline(state) == T0 + 30_000
    refused("wrong_phase", go, state, ctx, "p2", "save", {"answers": {}}, T0 + 30_000)
    go(state, ctx, "p2", "save", {"answers": {}}, T0 + 29_999)
    assert E.tick(state, at(ctx, T0 + 29_999))["phase"] == "write"
    assert E.tick(state, at(ctx, T0 + 30_000))["phase"] == "check"
    # Late in the round the cut does not give more time.
    state, ctx = new(3, columns=COLS3)
    state = submit(state, ctx, "p0", {}, T0 + 110_000)
    assert E.deadline(state) == T0 + 120_000


def test_children_may_save_until_forty_seconds_after_the_first_submit():
    state, ctx = new(3, columns=COLS3, bands={2: "child"})  # 90 s for everybody to start with
    assert E.deadline(state) == T0 + 180_000
    state = submit(state, ctx, "p0", {}, T0 + 10_000)
    assert state["deadline"] == T0 + 30_000 and state["grace"] == T0 + 50_000
    # p1 is out of time at 30 s, the child is not; the room waits for the child.
    refused("wrong_phase", go, state, ctx, "p1", "save", {"answers": {}}, T0 + 30_000)
    kid = go(state, ctx, "p2", "save", {"answers": {"name": "بابک"}}, T0 + 49_999)
    assert E.deadline(state) == T0 + 50_000
    assert E.tick(state, at(ctx, T0 + 40_000))["phase"] == "write"
    assert E.tick(state, at(ctx, T0 + 49_999))["phase"] == "write"
    out = E.tick(kid, at(ctx, T0 + 50_000))
    assert out["phase"] == "check" and cells(out, ctx, "p2", "name")["text"] == "بابک"
    refused("wrong_phase", go, state, ctx, "p2", "save", {"answers": {}}, T0 + 50_000)
    # When the child has submitted too, nobody is left to wait for.
    done = submit(state, ctx, "p2", {}, T0 + 20_000)
    assert E.deadline(done) == T0 + 30_000


def test_the_submit_of_a_child_or_small_player_does_not_cut_the_time():
    for band in ("child", "small"):
        state, ctx = new(3, columns=COLS3, bands={0: band})
        before = state["deadline"]
        state = submit(state, ctx, "p0", {}, T0 + 1000)
        assert state["deadline"] == before and state["cut"] is False
        state = submit(state, ctx, "p1", {}, T0 + 2000)
        assert state["cut"] is True and state["deadline"] == T0 + 22_000


# --- points -------------------------------------------------------------------------------


def test_points_unique_shared_and_alone():
    state, ctx = play_round(
        [
            {"name": "بهرام", "family": "بهمنی", "city": "تهران"},
            {"name": "بهرام", "family": "", "city": "بوشهر"},
            {"name": "بابک", "family": "", "city": "بم"},
        ]
    )
    # name: two the same (5 each) and one that is unique among three valid ones (10).
    assert [cells(state, ctx, f"p{i}", "name")["points"] for i in range(3)] == [5, 5, 10]
    # family: the only valid answer of the column (20).
    assert [cells(state, ctx, f"p{i}", "family")["points"] for i in range(3)] == [20, 0, 0]
    # city: a wrong first letter gives 0; the two others are unique (10 each).
    assert [cells(state, ctx, f"p{i}", "city")["points"] for i in range(3)] == [0, 10, 10]
    done = go(state, ctx, "p0", "confirm")
    assert E.scores(done) == {"p0": 25, "p1": 15, "p2": 20}
    assert done["round"] == 2 and done["phase"] == "write"


def test_an_empty_text_and_a_wrong_letter_give_nothing():
    state, ctx = play_round([{"name": "", "family": "   ", "city": "مشهد"}, {"name": "بابک"}, {}])
    for col in COLS3:
        assert cells(state, ctx, "p0", col)["points"] == 0
    assert cells(state, ctx, "p0", "city")["text"] == "مشهد"
    assert cells(state, ctx, "p1", "name")["points"] == 20


def test_two_equal_answers_get_five_each_and_a_third_one_is_still_unique():
    state, ctx = play_round(
        [{"name": "بابک"}, {"name": "بابک"}, {"name": "بابک"}, {"name": "بهرام"}]
    )
    assert [cells(state, ctx, f"p{i}", "name")["points"] for i in range(4)] == [5, 5, 5, 10]


def test_letters_are_compared_after_folding():
    # Arabic kaf and yeh, diacritics, the half space, and `آ` counting as `ا`.
    state, ctx = play_round(
        [
            {"name": "كتاب", "family": "کُتب", "city": "کی‌ان"},
            {"name": "کتاب", "family": "کتب", "city": "کیان"},
            {"name": "کفش", "family": "", "city": "كيان"},
        ],
        items=[letter("ک")],
    )
    assert [cells(state, ctx, f"p{i}", "name")["points"] for i in range(3)] == [5, 5, 10]
    assert [cells(state, ctx, f"p{i}", "family")["points"] for i in range(3)] == [5, 5, 0]
    assert [cells(state, ctx, f"p{i}", "city")["points"] for i in range(3)] == [5, 5, 5]
    # The text is shown as it was written.
    assert cells(state, ctx, "p0", "name")["text"] == "كتاب"
    state, ctx = play_round(
        [{"name": "آب"}, {"name": "اسب"}, {"name": "باران"}], items=[letter("آ")]
    )
    assert [cells(state, ctx, f"p{i}", "name")["points"] for i in range(3)] == [10, 10, 0]
    state, ctx = play_round([{"name": "اب"}, {"name": "آب"}], items=[letter("ا")])
    assert [cells(state, ctx, f"p{i}", "name")["points"] for i in range(2)] == [5, 5]


def test_latin_text_is_compared_without_case():
    answers = [{"name": "Ali"}, {"name": "aLI"}, {"name": "bob"}]
    state, ctx = play_round(answers, items=[letter("a")])
    assert [cells(state, ctx, f"p{i}", "name")["points"] for i in range(3)] == [5, 5, 0]


# --- check: rejections --------------------------------------------------------------------


def reject(state, ctx, pid, target, col, on=True):
    return go(state, ctx, pid, "reject", {"player_id": target, "column": col, "on": on})


def test_an_answer_rejected_by_more_than_half_of_the_others_gives_nothing():
    answers = [{"name": "بابک"}, {"name": "بهرام"}, {"name": "بنفشه"}, {"name": "بیژن"}]
    state, ctx = play_round(answers)  # 4 players: 3 others, more than half means 2
    state = reject(state, ctx, "p1", "p0", "name")
    cell = cells(state, ctx, "p0", "name")
    assert cell == {"text": "بابک", "points": 10, "rejected": False, "votes_against": 1}
    state = reject(state, ctx, "p2", "p0", "name")
    cell = cells(state, ctx, "p0", "name")
    assert cell == {"text": "بابک", "points": 0, "rejected": True, "votes_against": 2}
    # The others are unique among three valid answers.
    assert cells(state, ctx, "p1", "name")["points"] == 10
    # Taking a rejection back brings the answer back.
    state = reject(state, ctx, "p2", "p0", "name", on=False)
    assert cells(state, ctx, "p0", "name")["points"] == 10
    # Rejecting twice is the same as once.
    state = reject(state, ctx, "p1", "p0", "name")
    assert cells(state, ctx, "p0", "name")["votes_against"] == 1
    assert reject(state, ctx, "p3", "p0", "name", on=False) == state


def test_with_two_players_one_rejection_is_enough_and_three_need_two():
    state, ctx = play_round([{"name": "بابک"}, {"name": "بابک"}])
    state = reject(state, ctx, "p1", "p0", "name")
    assert cells(state, ctx, "p0", "name")["points"] == 0
    assert cells(state, ctx, "p1", "name")["points"] == 20  # the only valid one now
    state, ctx = play_round([{"name": "بابک"}, {"name": "بابک"}, {}])
    state = reject(state, ctx, "p1", "p0", "name")
    assert cells(state, ctx, "p0", "name")["points"] == 5
    state = reject(state, ctx, "p2", "p0", "name")
    assert cells(state, ctx, "p0", "name")["points"] == 0
    assert cells(state, ctx, "p1", "name")["points"] == 20


def test_reject_refusals():
    state, ctx = play_round([{"name": "بابک"}, {"name": "بهرام"}, {}])
    refused("not_allowed", reject, state, ctx, "p0", "p0", "name")
    refused("not_allowed", reject, state, ctx, "ghost", "p0", "name")
    refused("invalid_action", reject, state, ctx, "p1", "ghost", "name")
    refused("invalid_action", reject, state, ctx, "p1", "p0", "food")
    refused("invalid_action", go, state, ctx, "p1", "reject", {"player_id": "p0", "column": "name"})
    refused(
        "invalid_action",
        go,
        state,
        ctx,
        "p1",
        "reject",
        {"player_id": "p0", "column": "name", "on": "yes"},
    )
    odd = {"player_id": 3, "column": "name", "on": True}
    refused("invalid_action", go, state, ctx, "p1", "reject", odd)
    write, wctx = new(3, columns=COLS3)
    refused("wrong_phase", reject, write, wctx, "p1", "p0", "name")
    refused("wrong_phase", go, write, wctx, "p1", "confirm")
    refused("invalid_action", go, state, ctx, "p1", "dance")


def test_check_has_no_deadline_and_the_sheet_lists_everybody():
    state, ctx = play_round([{"name": "بابک"}, {}, {}])
    assert E.deadline(state) is None
    assert E.tick(state, at(ctx, T0 + 10**9)) == state
    view = E.view(state, frozenset(), ctx)
    assert [r["player_id"] for r in view["sheet"]] == ["p0", "p1", "p2"]
    assert set(view["sheet"][0]["answers"]) == set(COLS3)


# --- confirm and the next round -----------------------------------------------------------


def test_confirm_adds_the_points_and_starts_the_next_round():
    state, ctx = play_round([{"name": "بابک"}, {"name": "بهرام"}, {}], rounds=2)
    out = pure(E.apply, state, "p2", "confirm", {}, at(ctx, T0 + 50_000))
    assert E.scores(out) == {"p0": 10, "p1": 10, "p2": 0}
    assert out["round"] == 2 and out["phase"] == "write"
    assert out["submitted"] == [] and E.deadline(out) == T0 + 50_000 + 120_000
    view = E.view(out, frozenset({"p0"}), ctx)
    assert view["sheet"] is None and view["my_answers"] == {"p0": {}} and view["round"] == 2
    refused("wrong_phase", go, out, ctx, "p0", "confirm")


def test_the_last_confirm_finishes_and_the_sheet_stays():
    state, ctx = play_round([{"name": "بابک"}, {"name": "بابک"}, {}], rounds=1)
    out = go(state, ctx, "p0", "confirm")
    assert E.finished(out) and E.deadline(out) is None
    assert E.scores(out) == {"p0": 5, "p1": 5, "p2": 0}
    view = E.view(out, frozenset(), ctx)
    assert view["phase"] == "finished" and view["sheet"] is not None
    for typ in TYPES:
        refused("wrong_phase", go, out, ctx, "p0", typ, ANY)


def test_scores_add_up_over_rounds_and_never_drop():
    state, ctx = new(2, columns=COLS3, rounds=3)
    last = {"p0": 0, "p1": 0}
    for _ in range(3):
        state = submit(state, ctx, "p0", {"name": "بابک"})
        state = submit(state, ctx, "p1", {"name": "بهرام"})
        state = go(state, ctx, "p1", "confirm")
        now = E.scores(state)
        assert now["p0"] >= last["p0"] and now["p1"] >= last["p1"]
        last = now
    assert E.finished(state) and last == {"p0": 30, "p1": 30}


# --- leave and join -----------------------------------------------------------------------


def test_join_is_not_possible():
    state, ctx = new()
    refused("wrong_phase", E.join, state, Player("p9", "adult", False, None), ctx)


def test_leave_while_writing_ends_the_round_when_the_rest_has_submitted():
    state, ctx = new(3, columns=COLS3)
    state = submit(state, ctx, "p0", {"name": "بابک"})
    state = submit(state, ctx, "p1", {"name": "بابک"})
    out = pure(E.leave, state, "p2", at(ctx, T0 + 5000))
    assert out["phase"] == "check"
    # The one who left has no row and no points; the others are compared with each other.
    view = E.view(out, frozenset(), ctx)
    assert [r["player_id"] for r in view["sheet"]] == ["p0", "p1"]
    assert cells(out, ctx, "p0", "name")["points"] == 5
    refused("not_allowed", go, out, ctx, "p2", "reject", ANY)
    assert E.leave(out, "p2", ctx) == out and E.leave(out, "ghost", ctx) == out
    assert E.scores(go(out, ctx, "p0", "confirm"))["p2"] == 0


def test_leave_of_a_player_who_has_not_submitted_keeps_the_round_going():
    state, ctx = new(3, columns=COLS3)
    state = submit(state, ctx, "p0", {})
    out = E.leave(state, "p1", ctx)
    assert out["phase"] == "write"
    assert E.deadline(out) == state["deadline"]
    refused("not_allowed", go, out, ctx, "p1", "save", {"answers": {}})
    empty = {"name": "", "family": "", "city": ""}
    assert E.view(out, frozenset({"p0", "p1"}), ctx)["my_answers"] == {"p0": empty}
    out = E.leave(out, "p2", ctx)  # only one is left: below the minimum
    assert E.finished(out)


def test_the_answers_of_a_player_who_left_do_not_count():
    state, ctx = play_round([{"name": "بابک"}, {"name": "بابک"}, {"name": "بهرام"}])
    assert cells(state, ctx, "p1", "name")["points"] == 5
    out = E.leave(state, "p0", ctx)
    assert cells(out, ctx, "p1", "name")["points"] == 10
    done = go(out, ctx, "p1", "confirm")
    assert E.scores(done) == {"p0": 0, "p1": 10, "p2": 10}


def test_below_two_players_the_game_finishes_in_every_phase():
    state, ctx = new(2, columns=COLS3)
    out = pure(E.leave, state, "p1", at(ctx, T0 + 5))
    assert E.finished(out) and E.deadline(out) is None
    assert E.view(out, frozenset({"p0"}), ctx)["sheet"] is None  # nothing was shown yet
    state, ctx = play_round([{"name": "بابک"}, {"name": "بهرام"}])
    out = E.leave(state, "p1", ctx)
    assert E.finished(out)
    for typ in TYPES:
        refused("wrong_phase", go, out, ctx, "p0", typ, ANY)


# --- no leak, purity ----------------------------------------------------------------------


def test_view_never_leaks_the_answers_of_another_player_before_the_check():
    items = [letter("a")]
    state, ctx = new(4, items=items, columns=COLS3)
    secrets = {f"p{i}": f"asecretword{i}" for i in range(4)}
    ids = list(secrets)
    for pid in ids:
        draft = {"name": secrets[pid], "city": secrets[pid] + "x"}
        state = go(state, ctx, pid, "save", {"answers": draft})
    state = submit(state, ctx, "p3", {"name": secrets["p3"]})
    assert state["phase"] == "write"
    for mine in viewers(ids):
        text = dump(E.view(state, mine, ctx))
        for pid, secret in secrets.items():
            assert (secret in text) == (pid in mine), (pid, sorted(mine))
    out = E.tick(state, at(ctx, T0 + 10**7))
    assert out["phase"] == "check"
    for mine in viewers(ids):  # at the check everything is public
        text = dump(E.view(out, mine, ctx))
        assert all(secret in text for secret in secrets.values())


def test_nothing_changes_its_input_and_state_is_json():
    state, ctx = new(3, columns=COLS3, rounds=2)
    moves = [
        ("p0", "save", {"answers": {"name": "بابک"}}),
        ("p0", "submit", {"answers": {"name": "بابک"}}),
        ("p1", "submit", {"answers": {"name": "بابک"}}),
        ("p2", "submit", {"answers": {}}),
        ("p1", "reject", {"player_id": "p0", "column": "name", "on": True}),
        ("p2", "confirm", {}),
    ]
    now = T0
    for pid, typ, data in moves:
        now += 100
        state = pure(E.apply, state, pid, typ, data, at(ctx, now))
        jsonable(state)
        pure(E.view, state, frozenset({pid}), at(ctx, now))
        pure(E.tick, state, at(ctx, now + 10**6))
        pure(E.leave, state, "p2", at(ctx, now))


# --- random play --------------------------------------------------------------------------


def finish(state, items, seed):
    rng = make_rng(seed)
    now = 10**9
    for _ in range(100):
        now += 1_000_000
        ctx = Ctx(now, rng, items)
        state = E.tick(state, ctx)
        if E.finished(state):
            return state
        if state["phase"] == "check":
            who = next(p["id"] for p in state["players"] if not p["left"])
            state = E.apply(state, who, "confirm", {}, ctx)
    raise AssertionError("the game does not finish")


@pytest.mark.parametrize("batch", range(6))
def test_random_games_only_raise_game_errors_and_can_finish(batch):
    for k in range(50):
        seed = batch * 50 + k
        rng = make_rng(seed)
        n = rng.randint(2, 6)
        bands = {i: rng.choice(["adult", "adult", "teen", "child", "small"]) for i in range(n)}
        nokhodi = tuple(i for i in range(n) if rng.random() < 0.2)
        items = LETTERS if seed % 3 else [letter("آ"), letter("ب", 2, 1)]
        ctx = make_ctx(items, T0, seed)
        state = E.start(
            make_players(n, bands, nokhodi),
            E.options({"rounds": rng.randint(1, 4), "columns": COLS3}),
            ctx,
        )
        ids = [f"p{i}" for i in range(n)]
        state, _ = random_play(E, state, items, ids, TYPES, seed, steps=90)
        state = finish(state, items, seed)
        assert E.finished(state)
        assert all(v >= 0 for v in E.scores(state).values())
