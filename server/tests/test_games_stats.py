"""Status header (`progress`), per-player stats, results and awards of the engines
(contract/games.md, 4). Pure tests, no database."""

import pytest

from app.games.registry import ENGINES
from tests import test_games_chance as ch
from tests import test_games_esm_famil as esm
from tests import test_games_pantomime as pan
from tests.test_games_common import jsonable, make_items, make_players

PROGRESS_KEYS = {"round", "rounds", "turns_done", "turns_left", "deadline"}


def check_results(view, engine_scores):
    """The shape that every game returns when it is finished."""
    results = view["results"]
    assert [r["score"] for r in results] == sorted((r["score"] for r in results), reverse=True)
    assert {r["player_id"]: r["score"] for r in results} == engine_scores
    for r in results:
        assert set(r) == {"player_id", "score", "rank", "stats", "parts"}
        assert all(isinstance(v, int) for v in r["stats"].values())
        assert all(set(p) == {"key", "count", "points"} for p in r["parts"])
    for a in view["awards"]:
        assert set(a) == {"key", "player_id", "value"} and a["value"] > 0


# --- pantomime ------------------------------------------------------------------------------


def pan_game(*, objection=None):
    """Four players, one round: p0 (team 0) acts and p1 judges, then p1 acts and p0 judges."""
    E = pan.E
    state, ctx = pan.new(4, rounds=1)
    state = pan.go(state, ctx, "p0", "begin", pan.EASY)
    state = pan.go(state, ctx, "p0", "skip", now=pan.T0 + 100)
    state = pan.go(state, ctx, "p1", "correct", now=pan.T0 + 1000)
    if objection:
        state = pan.go(state, ctx, "p1", "object", now=pan.T0 + 2000)
        for pid, agree in objection:
            state = pan.go(state, ctx, pid, "vote", {"agree": agree}, pan.T0 + 3000)
    else:
        state = E.tick(state, pan.at(ctx, pan.T0 + 12_000))
    return state, ctx


def test_pantomime_progress_in_every_phase():
    E = pan.E
    state, ctx = pan.new(4, rounds=2)
    view = E.view(state, frozenset(), ctx)
    assert view["progress"] == {
        "round": 1,
        "rounds": 2,
        "turns_done": 0,
        "turns_left": 4,
        "deadline": None,
    }
    state = pan.go(state, ctx, "p0", "begin", pan.EASY)
    prog = E.view(state, frozenset(), ctx)["progress"]
    assert prog["deadline"] == state["deadline"] == E.deadline(state) and prog["turns_done"] == 0
    state = pan.go(state, ctx, "p1", "correct", now=pan.T0 + 1000)
    prog = E.view(state, frozenset(), ctx)["progress"]
    assert (prog["turns_done"], prog["turns_left"], prog["deadline"]) == (1, 3, pan.T0 + 11_000)
    state = E.tick(state, pan.at(ctx, pan.T0 + 11_000))  # the next turn: team 1
    prog = E.view(state, frozenset(), ctx)["progress"]
    assert (prog["round"], prog["turns_done"], prog["turns_left"]) == (1, 1, 3)
    assert set(prog) == PROGRESS_KEYS


def test_pantomime_stats_results_and_awards():
    E = pan.E
    state, ctx = pan_game()
    # Turn 1: p1 acts and p0 judges a foul.
    state = pan.go(state, ctx, "p1", "begin", pan.EASY, now=pan.T0 + 12_000)
    state = pan.go(state, ctx, "p0", "foul", now=pan.T0 + 13_000)
    state = E.tick(state, pan.at(ctx, pan.T0 + 24_000))
    assert E.finished(state)
    jsonable(state)
    view = E.view(state, frozenset(), ctx)
    assert view["progress"]["turns_left"] == 0 and view["progress"]["turns_done"] == 2
    check_results(view, E.scores(state))
    by_id = {r["player_id"]: r for r in view["results"]}
    zero = {"guessed": 0, "failed": 0, "swapped": 0, "easy": 0, "medium": 0, "hard": 0}
    assert by_id["p0"]["stats"] == zero | {"guessed": 1, "easy": 1, "swapped": 1}
    assert by_id["p1"]["stats"] == zero | {"failed": 1}
    assert by_id["p0"]["parts"] == [
        {"key": "easy", "count": 1, "points": 10},
        {"key": "medium", "count": 0, "points": 0},
        {"key": "hard", "count": 0, "points": 0},
    ]
    assert by_id["p0"]["rank"] == by_id["p2"]["rank"] == 1 and by_id["p1"]["rank"] == 3
    assert view["awards"] == [{"key": "best_actor", "player_id": "p0", "value": 1}]


def test_pantomime_stats_follow_a_won_objection():
    E = pan.E
    # The judges' objection wins: `correct` becomes `foul`.
    state, ctx = pan_game(objection=[("p1", True), ("p3", True), ("p2", False)])
    stats = state["stats"]["p0"]
    assert (stats["guessed"], stats["easy"], stats["failed"]) == (0, 0, 1)
    assert E.scores(state)["p0"] == 0
    # The objection is lost: the word stays correct.
    state, ctx = pan_game(objection=[("p1", False), ("p3", False), ("p2", False)])
    assert (state["stats"]["p0"]["guessed"], state["stats"]["p0"]["failed"]) == (1, 0)
    # A tie (one yes, one no, one open vote at the deadline) cancels the word: neither counts.
    state, ctx = pan_game(objection=[("p1", True), ("p2", False)])
    state = E.tick(state, pan.at(ctx, pan.T0 + 2000 + 15_000))
    assert state["last"]["outcome"] == "cancelled"
    assert (state["stats"]["p0"]["guessed"], state["stats"]["p0"]["failed"]) == (0, 0)


def test_pantomime_timeout_counts_as_failed():
    E = pan.E
    state, ctx = pan.new(4, rounds=1)
    state = pan.go(state, ctx, "p0", "begin", pan.EASY)
    state = E.tick(state, pan.at(ctx, state["deadline"]))
    assert state["last"]["outcome"] == "timeout" and state["stats"]["p0"]["failed"] == 1


# --- esm_famil ------------------------------------------------------------------------------


def esm_round(answers):
    state, ctx = esm.new(2, rounds=1, columns=["name", "family", "city"])
    for pid, a in answers.items():
        state = esm.submit(state, ctx, pid, a)
    assert state["phase"] == "check"
    return state, ctx


A0 = {"name": "بابک", "family": "بهرامی", "city": "بوشهر"}
A1 = {"name": "بابک", "family": "بنی", "city": ""}


def test_esm_famil_stats_results_and_awards():
    E = esm.E
    state, ctx = esm_round({"p0": A0, "p1": A1})
    state = esm.go(state, ctx, "p0", "confirm")
    assert E.finished(state)
    view = E.view(state, frozenset(), ctx)
    check_results(view, {"p0": 35, "p1": 15})
    r0, r1 = view["results"]
    assert r0["player_id"] == "p0" and (r0["rank"], r1["rank"]) == (1, 2)
    assert r0["stats"] == {
        "unique": 2,
        "unique_points": 30,
        "shared": 1,
        "shared_points": 5,
        "rejected": 0,
        "rounds_won": 1,
    }
    assert r1["stats"]["rounds_won"] == 0 and r1["stats"]["unique"] == 1
    assert r0["parts"] == [
        {"key": "unique", "count": 2, "points": 30},
        {"key": "shared", "count": 1, "points": 5},
        {"key": "rejected", "count": 0, "points": 0},
    ]
    assert view["awards"] == [{"key": "most_unique", "player_id": "p0", "value": 2}]
    assert view["progress"] == {
        "round": 1,
        "rounds": 1,
        "turns_done": 1,
        "turns_left": 0,
        "deadline": None,
    }


def test_esm_famil_rejected_answers_and_a_tie():
    E = esm.E
    state, ctx = esm_round({"p0": A0, "p1": A1})
    state = esm.go(state, ctx, "p1", "reject", {"player_id": "p0", "column": "family", "on": True})
    state = esm.go(state, ctx, "p0", "confirm")
    view = E.view(state, frozenset(), ctx)
    check_results(view, {"p0": 25, "p1": 25})
    by_id = {r["player_id"]: r for r in view["results"]}
    assert by_id["p0"]["stats"]["rejected"] == 1 and by_id["p1"]["stats"]["rejected"] == 0
    assert by_id["p0"]["stats"]["rounds_won"] == by_id["p1"]["stats"]["rounds_won"] == 1
    assert [r["rank"] for r in view["results"]] == [1, 1]
    assert view["awards"] == []  # both have one unique answer


def test_esm_famil_progress_over_two_rounds():
    E = esm.E
    state, ctx = esm.new(2, rounds=2, columns=["name", "family", "city"])
    assert E.view(state, frozenset(), ctx)["progress"]["turns_left"] == 2
    for pid in ("p0", "p1"):
        state = esm.submit(state, ctx, pid, A0)
    state = esm.go(state, ctx, "p0", "confirm")
    prog = E.view(state, frozenset(), ctx)["progress"]
    assert (prog["round"], prog["turns_done"], prog["turns_left"]) == (2, 1, 1)
    assert prog["deadline"] == E.deadline(state) and prog["deadline"] is not None


# --- chance ---------------------------------------------------------------------------------


def test_chance_progress_has_no_end():
    E = ch.E
    state, ctx = ch.new(3, "wheel")
    assert E.view(state, frozenset(), ctx)["progress"] == {
        "round": 1,
        "rounds": None,
        "turns_done": 0,
        "turns_left": None,
        "deadline": None,
    }
    state = ch.go(state, ctx, "p0", "roll")
    prog = E.view(state, frozenset(), ctx)["progress"]
    assert (prog["round"], prog["turns_done"]) == (1, 0)
    state = ch.go(state, ctx, "p0", "next")
    prog = E.view(state, frozenset(), ctx)["progress"]
    assert (prog["round"], prog["turns_done"], prog["turns_left"]) == (2, 1, None)


@pytest.mark.parametrize("mode", ["chore", "qahvechi", "dice", "wheel"])
def test_chance_stats_and_results(mode):
    E = ch.E
    state, ctx = ch.new(3, mode)
    for _ in range(4):
        state = ch.go(state, ctx, "p0", "roll")
        if mode == "qahvechi":
            picked = state["picked"]
            voter = next(p for p in ("p0", "p1", "p2") if p != picked)
            state = ch.go(state, ctx, voter, "rate", {"agree": True})
        state = ch.go(state, ctx, "p1", "next")
    state = ch.go(state, ctx, "p0", "roll")
    state = ch.go(state, ctx, "p0", "finish")
    assert E.finished(state)
    view = E.view(state, frozenset(), ctx)
    check_results(view, E.scores(state))
    assert view["awards"] == [] and view["progress"]["turns_done"] == 5
    stats = {r["player_id"]: r["stats"] for r in view["results"]}
    assert stats["p0"]["rolls"] == 5 and stats["p1"]["rolls"] == 0
    assert sum(s[f"picks_{mode}"] for s in stats.values()) == 5
    for r in view["results"]:
        assert r["parts"][0]["key"] == f"picks_{mode}"
    if mode == "dice":
        assert all("sips" in s for s in stats.values())
        assert sum(s["sips"] for s in stats.values()) == sum(state["had"].values())
    if mode == "qahvechi":
        assert sum(s["agrees"] for s in stats.values()) == sum(E.scores(state).values()) == 4
        assert any(p["key"] == "agrees" for r in view["results"] for p in r["parts"])


def test_chance_a_swap_moves_the_pick():
    E = ch.E
    state, ctx = ch.new(4, "chore")
    state = ch.go(state, ctx, "p0", "roll")
    first = state["picked"]
    state = ch.go(state, ctx, first, "swap")
    stats = state["stats"]
    assert stats[first]["swaps"] == 1 and stats[first]["picks_chore"] == 0
    assert sum(s["picks_chore"] for s in stats.values()) == 1
    assert E.view(state, frozenset(), ctx)["results"] is None


def test_a_joiner_has_stats_too():
    E = ch.E
    state, ctx = ch.new(2, "dice")
    state = E.join(state, make_players(3)[2], ctx)
    assert state["stats"]["p2"] == {"rolls": 0, "picks_dice": 0, "sips": 0}


# --- every engine ---------------------------------------------------------------------------


def test_every_engine_has_a_progress_in_the_view_with_the_same_keys():
    items = make_items(family=3, friends=3, kinds=True)
    for name, engine in ENGINES.items():
        n = {"pantomime": 4}.get(name, 2)
        players = make_players(n, teams={i: i % 2 for i in range(n)})
        ctx = ch.make_ctx(items if name != "esm_famil" else [esm.letter("ب")], pan.T0)
        state = engine.start(players, engine.options({}), ctx)
        view = engine.view(state, frozenset(), ctx)
        assert set(view["progress"]) == PROGRESS_KEYS, name
        assert view["results"] is None and view["awards"] is None, name
