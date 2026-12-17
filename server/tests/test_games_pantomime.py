"""Pantomime engine (contract/games.md, 4.1). Pure tests, no database."""

import copy

import pytest

from app.games.engine import Ctx, GameError
from app.games.packs import PACK_DIR, Packs
from app.games.registry import ENGINES
from tests.test_games_common import (
    at,
    dump,
    jsonable,
    make_ctx,
    make_items,
    make_players,
    make_rng,
    pure,
    random_play,
    refused,
    viewers,
)

E = ENGINES["pantomime"]
ITEMS = make_items(family=3, friends=3)
T0 = 1_000_000
EASY = {"category": "cat", "level": "easy"}  # 10 points
IDS = [f"p{i}" for i in range(6)]
TYPES = ["begin", "skip", "correct", "foul", "object", "vote"]


def new(n=6, seed=1, bands=None, nokhodi=(), items=ITEMS, **opts):
    """A game with the teams of the lobby: even players in team 0, odd ones in team 1."""
    teams = {i: i % 2 for i in range(n)}
    ctx = make_ctx(items, T0, seed)
    state = E.start(
        make_players(n, bands, nokhodi, teams), E.options({"balance": "keep", **opts}), ctx
    )
    return state, ctx


def go(state, ctx, pid, typ, data=None, now=T0):
    return E.apply(state, pid, typ, data or {}, at(ctx, now))


def to_result(outcome="correct", now=T0, **kw):
    """Turn 0: p0 acts, p1 judges. Returns the state in `result`."""
    state, ctx = new(**kw)
    state = go(state, ctx, "p0", "begin", EASY, now=now)
    state = go(state, ctx, "p1", outcome, now=now + 1000)
    return state, ctx


def vote_all(state, ctx, ids, agree, now):
    for pid in ids:
        state = go(state, ctx, pid, "vote", {"agree": agree}, now)
    return state


# --- options and start --------------------------------------------------------------------


def test_options_defaults_and_bounds():
    assert E.options({}) == {"rounds": 2, "seconds": 60, "balance": "keep"}
    assert E.options({"rounds": 5, "seconds": 180, "balance": "keep"}) == {
        "rounds": 5,
        "seconds": 180,
        "balance": "keep",
    }
    assert E.options(E.options({"rounds": 3})) == E.options({"rounds": 3})
    for bad in (
        {"rounds": 0},
        {"rounds": 6},
        {"rounds": True},
        {"rounds": "2"},
        {"seconds": 29},
        {"seconds": 181},
        {"balance": "x"},
        {"extra": 1},
    ):
        refused("invalid_action", E.options, bad)
    refused("invalid_action", E.options, [])


def test_class_attributes():
    assert (E.min_players, E.max_players, E.teams, E.late_join) == (4, 20, True, False)
    assert E.levels == ("family", "friends")


def test_start_random_balance_makes_two_teams_of_at_least_two():
    for n in range(4, 21):
        for seed in range(3):
            ctx = make_ctx(ITEMS, T0, seed)
            state = E.start(make_players(n), E.options({}), ctx)
            sizes = sorted(len(t) for t in state["teams"])
            assert sizes == [n // 2, n - n // 2]
            assert sizes[0] >= 2
            assert sorted(state["teams"][0] + state["teams"][1]) == sorted(
                p["id"] for p in state["players"]
            )
            for p in state["players"]:
                assert p["id"] in state["teams"][p["team"]]
            jsonable(state)


def test_start_is_deterministic_per_seed_and_random_between_seeds():
    a = E.start(make_players(8), E.options({}), make_ctx(ITEMS, T0, 4))
    b = E.start(make_players(8), E.options({}), make_ctx(ITEMS, T0, 4))
    assert a == b
    splits = {
        tuple(E.start(make_players(8), E.options({}), make_ctx(ITEMS, T0, s))["teams"][0])
        for s in range(10)
    }
    assert len(splits) > 1


def test_start_keep_uses_the_lobby_teams_and_spreads_the_rest():
    players = make_players(7, teams={0: 0, 1: 0, 2: 1})
    state = E.start(players, E.options({"balance": "keep"}), make_ctx(ITEMS, T0, 2))
    assert {"p0", "p1"} <= set(state["teams"][0])
    assert "p2" in state["teams"][1]
    assert sorted(len(t) for t in state["teams"]) == [3, 4]
    # Players without a team fill the smaller team first.
    even = E.start(
        make_players(6, teams={0: 0, 1: 0, 2: 0}), E.options({"balance": "keep"}), make_ctx(ITEMS)
    )
    assert [len(t) for t in even["teams"]] == [3, 3]


def test_start_keep_with_a_team_of_one_is_refused():
    players = make_players(6, teams={0: 0, 1: 1, 2: 1, 3: 1, 4: 1, 5: 1})
    refused("not_enough_players", E.start, players, E.options({"balance": "keep"}), make_ctx(ITEMS))


def test_start_refuses_bad_players_and_empty_packs():
    ctx = make_ctx(ITEMS)
    refused("not_enough_players", E.start, make_players(3), E.options({}), ctx)
    refused("invalid_action", E.start, make_players(21), E.options({}), ctx)
    twice = make_players(5)[:4] + make_players(5)[:1]
    refused("invalid_action", E.start, twice, E.options({}), ctx)
    refused("invalid_action", E.start, make_players(4), E.options({}), make_ctx([]))
    # A child is in the room: the pack needs family items.
    only_friends = make_items(family=0, friends=2)
    refused(
        "invalid_action",
        E.start,
        make_players(4, bands={1: "child"}),
        E.options({}),
        make_ctx(only_friends),
    )
    E.start(make_players(4), E.options({}), make_ctx(only_friends))


def test_start_state_and_view():
    state, ctx = new()
    jsonable(state)
    assert state["phase"] == "ready" and state["actor_id"] == "p0" and state["team"] == 0
    assert E.deadline(state) is None and not E.finished(state)
    view = E.view(state, frozenset(), ctx)
    assert view == {
        "phase": "ready",
        "round": 1,
        "rounds": 2,
        "team": 0,
        "actor_id": "p0",
        "choices": None,
        "category": None,
        "points": None,
        "secret": None,
        "team_scores": [0, 0],
        "words_done": 0,
        "word": None,
        "objection": None,
        "objections_left": [1, 1],
        "vote": None,
        "last": None,
        "progress": {"round": 1, "rounds": 2, "turns_done": 0, "turns_left": 4, "deadline": None},
        "results": None,
        "awards": None,
    }
    assert E.scores(state) == {i: 0 for i in IDS}


# --- the turn -----------------------------------------------------------------------------


def test_begin_starts_the_clock_and_gives_the_actor_a_secret():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    assert state["phase"] == "acting"
    assert E.deadline(state) == T0 + 60_000
    secret = E.view(state, frozenset({"p0"}), ctx)["secret"]
    assert secret == {
        "player_id": "p0",
        "text": state["word"]["text"],
        "category": "cat",
    }
    assert E.view(state, frozenset({"p1"}), ctx)["secret"] is None
    assert E.view(state, frozenset(), ctx)["secret"] is None


def test_begin_refusals():
    state, ctx = new()
    refused("not_allowed", go, state, ctx, "p1", "begin")
    refused("not_allowed", go, state, ctx, "p2", "begin")
    refused("not_allowed", go, state, ctx, "ghost", "begin")
    for typ in ("skip", "correct", "foul", "object", "vote"):
        refused("wrong_phase", go, state, ctx, "p0", typ, {"agree": True})
    refused("invalid_action", go, state, ctx, "p0", "dance")
    refused("invalid_action", E.apply, state, "p0", "begin", None, ctx)
    started = go(state, ctx, "p0", "begin")
    refused("wrong_phase", go, started, ctx, "p0", "begin")


def test_seconds_use_the_time_factor_of_the_actor():
    for kw, ms in (
        ({}, 60_000),
        ({"bands": {0: "teen"}}, 72_000),
        ({"bands": {0: "child"}}, 90_000),
        ({"bands": {0: "small"}}, 120_000),
        ({"nokhodi": (0,)}, 90_000),
        ({"bands": {0: "teen"}, "nokhodi": (0,)}, 90_000),
        ({"bands": {0: "small"}, "nokhodi": (0,)}, 120_000),
        ({"bands": {2: "small"}}, 60_000),  # another player's band does not count
    ):
        state, ctx = new(seconds=60, **kw)
        state = go(state, ctx, "p0", "begin")
        assert E.deadline(state) == T0 + ms, kw


def test_skip_once_a_turn_gives_a_new_word():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    first = state["word"]["text"]
    skipped = go(state, ctx, "p0", "skip", now=T0 + 5000)
    assert skipped["word"]["text"] != first
    assert skipped["skipped"] is True
    assert E.deadline(skipped) == T0 + 60_000  # the clock keeps running
    refused("wrong_phase", go, skipped, ctx, "p0", "skip", None, T0 + 6000)
    refused("not_allowed", go, state, ctx, "p1", "skip")
    refused("not_allowed", go, state, ctx, "p2", "skip")
    # A new turn gives a new skip.
    done = go(skipped, ctx, "p1", "foul", now=T0 + 7000)
    done = at_ready(done, ctx)
    done = go(done, ctx, done["actor_id"], "begin", now=T0 + 40_000)
    go(done, ctx, done["actor_id"], "skip", now=T0 + 41_000)


def at_ready(state, ctx):
    """Let the result phase run out."""
    return E.tick(state, at(ctx, state["deadline"]))


def test_correct_and_foul_only_from_the_other_team():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin", EASY)
    for pid in ("p0", "p2", "p4"):  # the actor and the own team
        refused("not_allowed", go, state, ctx, pid, "correct", None, T0 + 1)
        refused("not_allowed", go, state, ctx, pid, "foul", None, T0 + 1)
    refused("not_allowed", go, state, ctx, "ghost", "correct")
    right = go(state, ctx, "p3", "correct", now=T0 + 2000)
    assert right["phase"] == "result" and right["scores"] == [10, 0]
    assert right["last"] == {
        "team": 0,
        "actor_id": "p0",
        "word": state["word"]["text"],
        "points": 10,
        "outcome": "correct",
    }
    assert right["done"] == 1
    assert E.deadline(right) == T0 + 2000 + 10_000
    wrong = go(state, ctx, "p1", "foul", now=T0 + 2000)
    assert wrong["scores"] == [0, 0] and wrong["last"]["outcome"] == "foul"
    refused("wrong_phase", go, right, ctx, "p1", "correct", None, T0 + 3000)
    assert E.scores(right) == {"p0": 10, "p1": 0, "p2": 10, "p3": 0, "p4": 10, "p5": 0}


def test_the_word_is_shown_in_result_and_vote_only():
    state, ctx = to_result()
    word = state["last"]["word"]
    for mine in viewers(IDS):
        view = E.view(state, mine, ctx)
        assert view["word"] == word and view["secret"] is None
    state = go(state, ctx, "p1", "object", now=T0 + 2000)
    assert E.view(state, frozenset(), ctx)["word"] == word
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], True, T0 + 3000)
    assert state["phase"] == "ready"
    assert E.view(state, frozenset(), ctx)["word"] is None


def test_timeout_at_the_deadline_gives_no_point():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    same = pure(E.tick, state, at(ctx, T0 + 59_999))
    assert same == state
    out = pure(E.tick, state, at(ctx, T0 + 60_000))
    assert out["phase"] == "result" and out["scores"] == [0, 0]
    assert out["last"]["outcome"] == "timeout"
    assert E.deadline(out) == T0 + 70_000
    # Actions after the deadline see the timeout.
    refused("wrong_phase", go, state, ctx, "p1", "correct", None, T0 + 60_000)
    refused("wrong_phase", go, state, ctx, "p0", "skip", None, T0 + 61_000)


def test_the_result_runs_out_into_the_next_turn():
    state, ctx = to_result("correct")
    assert pure(E.tick, state, at(ctx, state["deadline"] - 1)) == state
    nxt = pure(E.tick, state, at(ctx, state["deadline"]))
    assert nxt["phase"] == "ready" and nxt["team"] == 1 and nxt["actor_id"] == "p1"
    assert nxt["last"]["outcome"] == "correct"
    assert E.deadline(nxt) is None


def test_actors_of_a_team_take_turns():
    state, ctx = new(rounds=3)
    actors = []
    for _ in range(6):
        actors.append(state["actor_id"])
        state = go(state, ctx, state["actor_id"], "begin")
        state = E.tick(state, at(ctx, state["deadline"] + 10_000))
    assert actors == ["p0", "p1", "p2", "p3", "p4", "p5"]
    assert E.finished(state)


def test_a_long_gap_passes_every_deadline_at_once():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    out = E.tick(state, at(ctx, T0 + 500_000))
    assert out["phase"] == "ready" and out["actor_id"] == "p1"
    assert out["done"] == 1 and out["last"]["outcome"] == "timeout"


def test_the_game_has_rounds_times_two_turns_and_then_finishes():
    state, ctx = new(rounds=1)
    state = go(state, ctx, "p0", "begin")
    state = go(state, ctx, "p1", "correct", now=T0 + 10)
    state = at_ready(state, ctx)
    assert state["team"] == 1 and state["phase"] == "ready"
    state = go(state, ctx, "p1", "begin", now=T0 + 20_000)
    state = go(state, ctx, "p0", "correct", now=T0 + 20_010)
    out = E.tick(state, at(ctx, state["deadline"]))
    assert out["phase"] == "finished" and E.finished(out)
    assert E.deadline(out) is None
    assert out["scores"] == [10, 10]
    view = E.view(out, frozenset(), ctx)
    assert view["phase"] == "finished" and view["team"] is None and view["actor_id"] is None
    assert view["round"] == 1 and view["words_done"] == 2
    for typ in TYPES:
        refused("wrong_phase", go, out, ctx, "p0", typ, {"agree": True}, T0 + 10**6)


def test_rounds_are_counted_in_the_view():
    state, ctx = new(rounds=3)
    rounds = []
    for _ in range(6):
        rounds.append(E.view(state, frozenset(), ctx)["round"])
        state = go(state, ctx, state["actor_id"], "begin", now=state["deadline"] or T0)
        state = E.tick(state, at(ctx, state["deadline"] + 10_000))
    assert rounds == [1, 1, 2, 2, 3, 3]
    assert E.finished(state)


# --- objections ---------------------------------------------------------------------------


def objected(outcome="correct", scores=None, nokhodi=(), objector="p1"):
    state, ctx = new(nokhodi=nokhodi)
    if scores:
        state["scores"] = list(scores)
    state = go(state, ctx, "p0", "begin")
    state = go(state, ctx, "p1", outcome, now=T0 + 1000)
    state = go(state, ctx, objector, "object", now=T0 + 2000)
    return state, ctx


def test_object_opens_a_vote_of_everyone_but_the_actor():
    state, ctx = objected()
    assert state["phase"] == "vote" and E.deadline(state) == T0 + 2000 + 15_000
    view = E.view(state, frozenset({"p1", "p0"}), ctx)
    assert view["vote"] == {"yes": 0, "no": 0, "voters": 5, "mine": {}}
    assert view["objection"] == {"team": 1, "player_id": "p1", "from": "correct"}
    assert view["objections_left"] == [1, 0]
    refused("not_allowed", go, state, ctx, "p0", "vote", {"agree": True}, T0 + 3000)
    refused("not_allowed", go, state, ctx, "ghost", "vote", {"agree": True}, T0 + 3000)
    refused("invalid_action", go, state, ctx, "p2", "vote", {"agree": "yes"}, T0 + 3000)
    refused("invalid_action", go, state, ctx, "p2", "vote", {}, T0 + 3000)


def test_vote_counts_mine_and_refuses_a_second_vote():
    state, ctx = objected()
    state = go(state, ctx, "p2", "vote", {"agree": True}, T0 + 3000)
    state = go(state, ctx, "p3", "vote", {"agree": False}, T0 + 3000)
    refused("wrong_phase", go, state, ctx, "p2", "vote", {"agree": False}, T0 + 3500)
    view = E.view(state, frozenset({"p2", "p4"}), ctx)
    assert view["vote"] == {"yes": 1, "no": 1, "voters": 5, "mine": {"p2": True}}
    assert E.view(state, frozenset(), ctx)["vote"]["mine"] == {}


def test_a_majority_turns_correct_into_foul():
    state, ctx = objected("correct")
    assert state["scores"] == [10, 0]
    state = vote_all(state, ctx, ["p1", "p2", "p3"], True, T0 + 3000)
    assert state["phase"] == "vote"
    state = vote_all(state, ctx, ["p4", "p5"], False, T0 + 3000)  # 3 to 2
    assert state["phase"] == "ready" and state["team"] == 1
    assert state["scores"] == [0, 0]
    assert state["last"]["outcome"] == "foul"


def test_a_majority_turns_foul_into_correct_for_the_actors_team():
    state, ctx = objected("foul", objector="p2")
    assert state["objection"]["team"] == 0
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], True, T0 + 3000)
    assert state["scores"] == [10, 0] and state["last"]["outcome"] == "correct"


def test_a_lost_objection_costs_the_objecting_team_a_point():
    state, ctx = objected("correct", scores=[20, 20])
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    assert state["scores"] == [30, 10] and state["last"]["outcome"] == "correct"


def test_a_lost_objection_never_goes_below_zero():
    state, ctx = objected("correct")
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    assert state["scores"] == [10, 0]


def test_a_lost_objection_of_a_nokhodi_player_costs_nothing():
    state, ctx = objected("correct", scores=[20, 20], nokhodi=(1,))
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    assert state["scores"] == [30, 20]
    # A nokhodi player who only judges does not protect the team.
    state, ctx = objected("correct", scores=[20, 20], nokhodi=(3,))
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    assert state["scores"] == [30, 10]


def test_a_tie_cancels_the_word_at_the_deadline():
    state, ctx = objected("correct", scores=[20, 20])
    state = vote_all(state, ctx, ["p1", "p2"], True, T0 + 3000)
    state = vote_all(state, ctx, ["p3", "p4"], False, T0 + 3000)
    assert state["phase"] == "vote"
    out = pure(E.tick, state, at(ctx, T0 + 2000 + 15_000))
    assert out["phase"] == "ready" and out["last"]["outcome"] == "cancelled"
    assert out["scores"] == [20, 20]  # the point of the correct word is taken back
    # A tie after `foul` costs nobody a point.
    state, ctx = objected("foul", scores=[20, 20], objector="p2")
    state = vote_all(state, ctx, ["p1"], True, T0 + 3000)
    state = vote_all(state, ctx, ["p2"], False, T0 + 3000)
    out = E.tick(state, at(ctx, T0 + 2000 + 15_000))
    assert out["last"]["outcome"] == "cancelled" and out["scores"] == [20, 20]


def test_open_votes_are_counted_at_the_deadline():
    state, ctx = objected("correct", scores=[20, 20])
    state = vote_all(state, ctx, ["p1", "p3"], True, T0 + 3000)
    state = vote_all(state, ctx, ["p4"], False, T0 + 3000)
    assert E.tick(state, at(ctx, T0 + 16_999))["phase"] == "vote"
    out = E.tick(state, at(ctx, T0 + 17_000))
    assert out["last"]["outcome"] == "foul" and out["scores"] == [20, 20]
    # Nobody voted: a tie.
    state, ctx = objected("correct", scores=[20, 20])
    out = E.tick(state, at(ctx, T0 + 17_000))
    assert out["last"]["outcome"] == "cancelled" and out["scores"] == [20, 20]


def test_object_refusals():
    state, ctx = to_result("correct")
    refused("not_allowed", go, state, ctx, "p0", "object", None, T0 + 2000)  # the actor
    refused("not_allowed", go, state, ctx, "p2", "object", None, T0 + 2000)  # the winners
    refused("not_allowed", go, state, ctx, "ghost", "object", None, T0 + 2000)
    # After the result has run out it is too late.
    refused("wrong_phase", go, state, ctx, "p1", "object", None, T0 + 1000 + 10_000)
    # After `foul` the judges cannot object, only the actors.
    foul, fctx = to_result("foul")
    refused("not_allowed", go, foul, fctx, "p1", "object", None, T0 + 2000)
    go(foul, fctx, "p2", "object", None, T0 + 2000)
    # No objection against a timeout, or before a turn has a result.
    fresh, fctx = new()
    refused("wrong_phase", go, fresh, fctx, "p1", "object")
    acting = go(fresh, fctx, "p0", "begin")
    timeout = E.tick(acting, at(fctx, T0 + 60_000))
    refused("wrong_phase", go, timeout, fctx, "p1", "object", None, T0 + 60_001)


def test_one_objection_per_team_and_round():
    state, ctx = objected("correct")
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    # Turn 1: team 1 acts and loses the point with `foul`; its objection is spent.
    state = go(state, ctx, "p1", "begin", now=T0 + 4000)
    state = go(state, ctx, "p0", "foul", now=T0 + 5000)
    assert state["objections_left"] == [1, 0]
    refused("wrong_phase", go, state, ctx, "p3", "object", None, T0 + 6000)
    # The objection of team 0 is still there: it can object when team 1 scores.
    state, ctx = objected("correct")
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    state = go(state, ctx, "p1", "begin", now=T0 + 4000)
    state = go(state, ctx, "p0", "correct", now=T0 + 5000)
    go(state, ctx, "p2", "object", None, T0 + 6000)


def test_objections_come_back_with_the_next_round():
    state, ctx = objected("correct")
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], False, T0 + 3000)
    state = go(state, ctx, "p1", "begin", now=T0 + 4000)
    state = E.tick(state, at(ctx, T0 + 4000 + 60_000))
    assert state["phase"] == "result" and state["objections_left"] == [1, 0]
    state = E.tick(state, at(ctx, state["deadline"]))
    assert state["turn"] == 2 and state["objections_left"] == [1, 1]
    assert E.view(state, frozenset(), ctx)["round"] == 2


# --- leave and join -----------------------------------------------------------------------


def test_join_is_not_possible():
    state, ctx = new()
    refused("wrong_phase", E.join, state, make_players(7)[6], ctx)


def test_leave_of_the_actor_in_ready_passes_the_turn_to_a_teammate():
    state, ctx = new()
    out = pure(E.leave, state, "p0", ctx)
    assert out["phase"] == "ready" and out["actor_id"] == "p2" and out["team"] == 0
    assert E.scores(out)["p0"] == 0
    refused("not_allowed", go, out, ctx, "p0", "begin")
    refused("not_allowed", go, out, ctx, "p0", "correct")
    # The same player leaving twice, and a stranger, change nothing.
    assert E.leave(out, "p0", ctx) == out
    assert E.leave(out, "ghost", ctx) == out


def test_leave_of_the_actor_while_acting_cancels_the_turn():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    out = pure(E.leave, state, "p0", at(ctx, T0 + 5000))
    assert out["phase"] == "result" and out["last"]["outcome"] == "cancelled"
    assert out["scores"] == [0, 0] and out["done"] == 1
    assert E.deadline(out) == T0 + 5000 + 10_000
    refused("wrong_phase", go, out, ctx, "p1", "object", None, T0 + 6000)


def test_leave_of_a_judge_while_acting_changes_nothing_else():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    out = E.leave(state, "p1", ctx)
    assert out["phase"] == "acting" and out["deadline"] == state["deadline"]
    go(out, ctx, "p3", "correct")
    refused("not_allowed", go, out, ctx, "p1", "correct")


def test_the_turns_skip_players_who_left():
    state, ctx = new()
    state = E.leave(state, "p2", ctx)  # p2 would be the next actor of team 0
    state = go(state, ctx, "p0", "begin")
    state = go(state, ctx, "p1", "foul", None, T0 + 100)
    state = at_ready(state, ctx)  # team 1 acts
    state = go(state, ctx, "p1", "begin")
    state = E.tick(state, at(ctx, state["deadline"] + 10_000))
    assert state["team"] == 0 and state["actor_id"] == "p4"


def test_leave_of_a_voter_closes_the_vote_when_the_rest_has_voted():
    state, ctx = objected("correct", scores=[20, 20])
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4"], True, T0 + 3000)
    assert state["phase"] == "vote"
    out = E.leave(state, "p5", at(ctx, T0 + 4000))
    assert out["phase"] == "ready" and out["last"]["outcome"] == "foul"
    assert out["scores"] == [20, 20]
    # A vote that was cast before leaving no longer counts.
    state, ctx = objected("correct", scores=[20, 20])
    state = vote_all(state, ctx, ["p1", "p2", "p3"], True, T0 + 3000)
    state = vote_all(state, ctx, ["p4"], False, T0 + 3000)
    out = E.leave(state, "p1", at(ctx, T0 + 4000))
    assert out["phase"] == "vote"
    assert E.view(out, frozenset(), ctx)["vote"]["voters"] == 4


def test_leave_of_the_objector_keeps_the_objection():
    state, ctx = objected("correct", scores=[20, 20])
    state = E.leave(state, "p1", ctx)
    state = vote_all(state, ctx, ["p2", "p3", "p4", "p5"], False, T0 + 3000)
    assert state["scores"] == [30, 10]


def test_leave_of_the_actor_during_the_vote_keeps_the_vote_going():
    state, ctx = objected("correct", scores=[20, 20])
    state = E.leave(state, "p0", ctx)
    state = vote_all(state, ctx, ["p1", "p2", "p3", "p4", "p5"], True, T0 + 3000)
    assert state["last"]["outcome"] == "foul" and state["phase"] == "ready"
    assert state["actor_id"] == "p1"


def test_the_last_player_of_a_team_leaving_finishes_the_game():
    state, ctx = new(n=8)  # two teams of four
    for pid in ("p1", "p3", "p5"):
        state = E.leave(state, pid, ctx)
        assert not E.finished(state)
    state = E.leave(state, "p7", ctx)  # five players are left in the room, but team 1 is empty
    assert E.finished(state)
    # Two leave from each team: four are left and the game goes on.
    state, ctx = new(n=8)
    state = E.leave(E.leave(state, "p1", ctx), "p3", ctx)
    state = E.leave(E.leave(state, "p0", ctx), "p2", ctx)
    assert state["phase"] == "ready" and len(state["teams"][0]) == 4


def test_below_four_players_the_game_finishes_in_every_phase():
    for phase_steps in range(4):
        state, ctx = new(n=4)
        if phase_steps >= 1:
            state = go(state, ctx, "p0", "begin")
        if phase_steps >= 2:
            state = go(state, ctx, "p1", "correct", now=T0 + 10)
        if phase_steps >= 3:
            state = go(state, ctx, "p1", "object", now=T0 + 20)
        out = pure(E.leave, state, "p3", at(ctx, T0 + 30))
        assert E.finished(out) and E.deadline(out) is None
        assert E.leave(out, "p2", ctx)["players"][2]["left"] is True
        for typ in TYPES:
            refused("wrong_phase", go, out, ctx, "p0", typ, {"agree": True}, T0 + 40)


def test_leave_after_finish_only_marks_the_player():
    state, ctx = new(n=4)
    state = E.leave(state, "p3", ctx)
    assert E.finished(state)
    assert E.leave(state, "p1", ctx)["players"][1]["left"] is True


# --- words and bands ----------------------------------------------------------------------


def test_the_level_follows_the_actor_not_the_room():
    adult_levels, child_levels = set(), set()
    for seed in range(40):
        state, ctx = new(rounds=3, bands={3: "child"}, seed=seed)
        while not E.finished(state):
            actor = state["actor_id"]
            state = go(state, ctx, actor, "begin", now=state["deadline"] or T0)
            level = state["word"]["level"]
            (child_levels if actor == "p3" else adult_levels).add(level)
            state = E.tick(state, at(ctx, state["deadline"] + 10_000))
    assert child_levels == {"family"}
    assert adult_levels == {"family", "friends"}


def test_the_difficulty_follows_the_band_of_the_actor():
    bands = {"adult": {"2", "3", "4"}, "teen": {"2", "3"}, "child": {"1"}, "small": {"1"}}
    for band, expected in bands.items():
        seen = set()
        for seed in range(60):
            state, ctx = new(bands={0: band}, items=make_items(family=1, friends=0), seed=seed)
            state = go(state, ctx, "p0", "begin")
            seen.add(state["word"]["id"].split("-")[-2])
        assert seen == expected, band


def test_words_do_not_repeat_until_the_pool_runs_empty():
    items = make_items(family=0, friends=0) + make_items("z", family=1, friends=0)[:3]
    assert len(items) == 3
    state, ctx = new(rounds=3, items=items)
    seen = []
    for _ in range(6):
        state = go(state, ctx, state["actor_id"], "begin", now=state["deadline"] or T0)
        seen.append(state["word"]["id"])
        state = E.tick(state, at(ctx, state["deadline"] + 10_000))
    assert len(set(seen[:3])) == 3 and len(set(seen[3:])) == 3
    assert E.finished(state)


def test_a_pool_of_one_word_still_works_with_skip():
    items = make_items(family=0, friends=0) + make_items("z", family=1, friends=0)[:1]
    state, ctx = new(items=items)
    state = go(state, ctx, "p0", "begin")
    state = go(state, ctx, "p0", "skip")
    assert state["word"]["id"] == items[0].id


# --- no leak, purity ----------------------------------------------------------------------


def test_view_never_leaks_the_word_before_the_result():
    items = make_items("x", family=2, friends=2)
    state, ctx = new(items=items, rounds=2)
    for turn in range(4):
        actor = state["actor_id"]
        if turn == 0:
            for mine in viewers(IDS):
                assert "TEXT-" not in dump(E.view(state, mine, ctx))
        state = go(state, ctx, actor, "begin")
        skipped = None
        for step in range(2):
            word = state["word"]["text"]
            for mine in viewers(IDS):
                text = dump(E.view(state, mine, ctx))
                assert (word in text) == (actor in mine), (turn, step, sorted(mine))
                if skipped:
                    assert skipped not in text
            if step == 0:
                skipped = word
                state = go(state, ctx, actor, "skip")
        other = "p1" if state["team"] == 0 else "p0"
        state = go(state, ctx, other, "correct")
        for mine in viewers(IDS):  # the result shows the word to everybody
            view = E.view(state, mine, ctx)
            assert view["word"] == word and view["secret"] is None
        state = E.tick(state, at(ctx, state["deadline"]))
    assert E.finished(state)


def test_view_only_shows_the_secret_of_the_actor_to_the_phone_of_the_actor():
    state, ctx = new()
    state = go(state, ctx, "p0", "begin")
    word = state["word"]["text"]
    for mine in viewers(IDS):
        view = E.view(state, mine, ctx)
        if "p0" in mine:
            assert view["secret"]["text"] == word
        else:
            assert word not in dump(view) and view["secret"] is None


def test_nothing_changes_its_input_and_state_is_json():
    state, ctx = new()
    moves = [
        ("p0", "begin", {}),
        ("p0", "skip", {}),
        ("p1", "correct", {}),
        ("p1", "object", {}),
        ("p2", "vote", {"agree": True}),
        ("p3", "vote", {"agree": False}),
    ]
    now = T0
    for pid, typ, data in moves:
        now += 100
        state = pure(E.apply, state, pid, typ, data, at(ctx, now))
        jsonable(state)
        pure(E.view, state, frozenset({pid}), at(ctx, now))
        pure(E.tick, state, at(ctx, now))
        pure(E.leave, state, "p5", at(ctx, now))
    before = copy.deepcopy(state)
    refused("invalid_action", E.apply, state, "p0", "nope", {}, at(ctx, now))
    assert state == before


# --- random play --------------------------------------------------------------------------


def finish(state, items, seed):
    """Play legally to the end: every turn runs out of time."""
    rng = make_rng(seed)
    now = 10**9
    for _ in range(500):
        now += 400_000
        ctx = Ctx(now, rng, items)
        state = E.tick(state, ctx)
        if E.finished(state):
            return state
        if state["phase"] == "ready":
            state = E.apply(state, state["actor_id"], "begin", {}, ctx)
    raise AssertionError("the game does not finish")


@pytest.mark.parametrize("batch", range(6))
def test_random_games_only_raise_game_errors_and_can_finish(batch):
    for k in range(50):
        seed = batch * 50 + k
        rng = make_rng(seed)
        n = rng.randint(4, 9)
        bands = {i: rng.choice(["adult", "adult", "teen", "child", "small"]) for i in range(n)}
        nokhodi = tuple(i for i in range(n) if rng.random() < 0.2)
        items = ITEMS if seed % 5 else make_items(family=1, friends=1)
        ctx = make_ctx(items, T0, seed)
        state = E.start(
            make_players(n, bands, nokhodi),
            E.options({"rounds": rng.randint(1, 3), "balance": rng.choice(["random", "keep"])}),
            ctx,
        )
        ids = [f"p{i}" for i in range(n)]
        state, _ = random_play(E, state, items, ids, TYPES, seed)
        state = finish(state, items, seed)
        assert E.finished(state)
        assert all(v >= 0 for v in E.scores(state).values())


def test_a_bad_input_is_a_game_error_not_a_crash():
    state, ctx = new()
    for typ in ("begin", "vote", 5, None, "", "Begin"):
        for data in (None, [], "x", 3):
            with pytest.raises(GameError):
                E.apply(state, "p0", typ, data, ctx)


# --- category, level and points -----------------------------------------------------------


def choices(state, ctx, pid="p0"):
    return E.view(state, frozenset({pid}), ctx)["choices"]


def test_only_the_actor_sees_the_choices():
    state, ctx = new()
    assert choices(state, ctx) == [{"category": "cat", "levels": ["easy", "medium", "hard"]}]
    assert choices(state, ctx, "p1") is None and choices(state, ctx, "p2") is None
    state = go(state, ctx, "p0", "begin", EASY)
    assert choices(state, ctx) is None


def test_the_levels_of_each_band_and_their_points():
    for band, levels in (
        ("adult", {"easy": (2, 10), "medium": (3, 20), "hard": (4, 30)}),
        ("teen", {"easy": (2, 10), "medium": (3, 20), "hard": (4, 30)}),
        ("child", {"easy": (1, 10), "medium": (2, 20), "hard": (3, 30)}),
        ("small", {"easy": (1, 10), "medium": (2, 20)}),
    ):
        state, ctx = new(bands={0: band})
        assert choices(state, ctx)[0]["levels"] == list(levels)
        for level, (difficulty, points) in levels.items():
            out = go(state, ctx, "p0", "begin", {"category": "cat", "level": level})
            for _ in range(2):  # the second time after a skip
                assert out["word"]["id"].split("-")[-2] == str(difficulty)
                assert band == "adult" or out["word"]["level"] == "family"
                for mine in viewers(IDS):
                    view = E.view(out, mine, ctx)
                    assert (view["category"], view["points"]) == ("cat", points)
                out = go(out, ctx, "p0", "skip") if not out["skipped"] else out
            out = go(out, ctx, "p1", "correct")
            assert out["scores"] == [points, 0] and out["last"]["points"] == points


def test_the_same_pick_twice_in_a_row_is_refused_for_the_team():
    state, ctx = to_result()
    state = E.tick(state, at(ctx, state["deadline"]))
    now = T0 + 20_000
    assert state["actor_id"] == "p1"  # the other team may pick it
    state = go(state, ctx, "p1", "begin", EASY, now)
    state = E.tick(state, at(ctx, state["deadline"] + 10_000))
    now = T0 + 200_000
    assert state["actor_id"] == "p2"
    assert choices(state, ctx, "p2")[0]["levels"] == ["medium", "hard"]
    refused("invalid_action", go, state, ctx, "p2", "begin", EASY, now)
    hard = go(state, ctx, "p2", "begin", {"category": "cat", "level": "hard"}, now)
    assert hard["word"]["points"] == 30


def test_bad_picks_are_refused():
    state, ctx = new(bands={0: "small"})
    for bad in (
        {"category": "cat"},
        {"level": "easy"},
        {"category": "cat", "level": "hard"},  # not for a small child
        {"category": "nope", "level": "easy"},
        {"category": ["cat"], "level": "easy"},
        {"category": "cat", "level": {"x": 1}},
        {"category": "cat", "level": 1},
    ):
        refused("invalid_action", go, state, ctx, "p0", "begin", bad)


def test_a_random_word_has_the_points_of_its_difficulty():
    seen = set()
    for seed in range(40):
        state, ctx = new(seed=seed)
        state = go(state, ctx, "p0", "begin")
        difficulty = int(state["word"]["id"].split("-")[-2])
        assert state["word"]["points"] == {2: 10, 3: 20, 4: 30}[difficulty]
        seen.add(difficulty)
    assert seen == {2, 3, 4}


def test_every_category_of_the_real_pack_can_be_picked():
    items = Packs(PACK_DIR).items("pantomime", "friends")
    state, ctx = new(items=items)
    offered = choices(state, ctx)
    assert len(offered) == 18
    for c in offered:
        for level in c["levels"]:
            out = go(state, ctx, "p0", "begin", {"category": c["category"], "level": level})
            assert out["word"]["category"] == c["category"]
