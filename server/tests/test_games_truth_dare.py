"""Truth or dare engine (contract/games.md, 4.2). Pure tests, no database."""

import pytest

from app.games.engine import Ctx, PackItem, Player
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

E = ENGINES["truth_dare"]
ITEMS = make_items(family=2, friends=2, kinds=True)
T0 = 1_000_000
TYPES = ["choose", "done", "pass", "vote", "next", "hold", "resume"]


def new(n=3, seed=1, bands=None, nokhodi=(), items=ITEMS, level="family", **opts):
    ctx = make_ctx(items, T0, seed, level)
    return E.start(make_players(n, bands, nokhodi), E.options(opts), ctx), ctx


def go(state, ctx, pid, typ, data=None, now=T0):
    return E.apply(state, pid, typ, data or {}, at(ctx, now))


def others(state):
    return [p["id"] for p in state["players"] if p["id"] != state["current"] and not p["left"]]


def to_card(n=3, kind="truth", **kw):
    state, ctx = new(n, **kw)
    state = go(state, ctx, state["current"], "choose", {"kind": kind})
    return state, ctx


def to_vote(n=3, **kw):
    state, ctx = to_card(n, **kw)
    return go(state, ctx, state["current"], "done"), ctx


# --- options and start --------------------------------------------------------------------


def test_options():
    default = {
        "rounds": 3,
        "cards": None,
        "turn_seconds": 0,
        "passes": 2,
        "truth_points": 1,
        "dare_points": 2,
    }
    assert E.options({}) == default
    assert E.options(E.options({})) == default  # what the room stores validates again
    # Old clients: only `cards` counts as a number of turns, as before.
    old = E.options({"cards": 5})
    assert old == default | {"rounds": None, "cards": 5} and E.options(old) == old
    assert E.options({"cards": 60})["cards"] == 60
    assert E.options({"rounds": 10, "cards": 5})["rounds"] == 10  # `rounds` wins
    full = {"rounds": 1, "turn_seconds": 90, "passes": 5, "truth_points": 5, "dare_points": 3}
    assert E.options(full) == default | full
    assert E.options({"rounds": 5, "turn_seconds": 30, "passes": 0})["passes"] == 0
    for bad in (
        {"cards": 4},
        {"cards": 61},
        {"cards": True},
        {"cards": "9"},
        {"x": 1},
        {"rounds": 0},
        {"rounds": 11},
        {"rounds": True},
        {"turn_seconds": 45},
        {"turn_seconds": -30},
        {"turn_seconds": True},
        {"turn_seconds": "30"},
        {"passes": 6},
        {"passes": -1},
        {"truth_points": 0},
        {"truth_points": 6},
        {"dare_points": 0},
        {"dare_points": 6},
    ):
        refused("invalid_action", E.options, bad)
    refused("invalid_action", E.options, [])
    assert (E.min_players, E.max_players, E.teams, E.late_join) == (2, 20, False, True)


def test_start():
    state, ctx = new(4, cards=7)
    jsonable(state)
    assert state["phase"] == "choose" and state["cards_left"] == 7
    assert state["current"] in {"p0", "p1", "p2", "p3"}
    assert E.deadline(state) is None and not E.finished(state)
    assert E.scores(state) == {f"p{i}": 0 for i in range(4)}
    assert E.view(state, frozenset(), ctx) == {
        "phase": "choose",
        "player_id": state["current"],
        "card": None,
        "cards_left": 7,
        "passes_left": 2,
        "passes_by_player": {f"p{i}": 2 for i in range(4)},
        "free_skip": False,
        "vote": None,
        "hold": {"until": None, "used": False, "can_hold": False},
        "progress": {"round": 1, "rounds": 2, "turns_done": 0, "turns_left": 7, "deadline": None},
        "results": None,
        "awards": None,
    }
    firsts = {new(4, seed=s)[0]["current"] for s in range(12)}
    assert len(firsts) > 1


def test_start_refusals():
    ctx = make_ctx(ITEMS, T0)
    refused("not_enough_players", E.start, make_players(1), E.options({}), ctx)
    refused("invalid_action", E.start, make_players(21), E.options({}), ctx)
    refused("invalid_action", E.start, make_players(2) + make_players(1), E.options({}), ctx)
    no_dares = [i for i in make_items(kinds=True) if i.kind == "truth"]
    assert {i.kind for i in no_dares} == {"truth"}
    refused("invalid_action", E.start, make_players(3), E.options({}), make_ctx(no_dares))
    friends_only = make_items(family=0, friends=2, kinds=True)
    E.start(make_players(3), E.options({}), make_ctx(friends_only))
    refused(
        "invalid_action",
        E.start,
        make_players(3, bands={1: "teen"}),
        E.options({}),
        make_ctx(friends_only),
    )


# --- a turn -------------------------------------------------------------------------------


def test_choose_draws_a_public_card_of_the_kind():
    for kind in ("truth", "dare"):
        state, ctx = new(cards=10)
        cur = state["current"]
        out = pure(E.apply, state, cur, "choose", {"kind": kind}, at(ctx, T0))
        assert out["phase"] == "card" and out["cards_left"] == 9
        assert out["card"]["kind"] == kind
        for mine in viewers(["p0", "p1", "p2"]):
            view = E.view(out, mine, ctx)
            assert view["card"] == {
                "id": out["card"]["id"],
                "kind": kind,
                "text": out["card"]["text"],
                "other_id": None,
            }
            assert view["cards_left"] == 9 and view["player_id"] == cur
        assert "level" not in E.view(out, frozenset(), ctx)["card"]


def test_choose_refusals():
    state, ctx = new()
    cur = state["current"]
    other = others(state)[0]
    refused("not_allowed", go, state, ctx, other, "choose", {"kind": "truth"})
    refused("not_allowed", go, state, ctx, "ghost", "choose", {"kind": "truth"})
    refused("invalid_action", go, state, ctx, cur, "choose", {"kind": "maybe"})
    refused("invalid_action", go, state, ctx, cur, "choose", {})
    refused("invalid_action", go, state, ctx, cur, "choose", {"kind": ["truth"]})
    refused("wrong_phase", go, state, ctx, cur, "done")
    refused("wrong_phase", go, state, ctx, cur, "pass")
    refused("wrong_phase", go, state, ctx, other, "vote", {"agree": True})
    refused("invalid_action", go, state, ctx, cur, "juggle")
    refused("invalid_action", E.apply, state, cur, "choose", [], at(ctx, T0))
    card, _ = to_card()
    refused("wrong_phase", go, card, ctx, card["current"], "choose", {"kind": "dare"})


def test_done_and_pass_only_for_the_current_player():
    state, ctx = to_card()
    other = others(state)[0]
    refused("not_allowed", go, state, ctx, other, "done")
    refused("not_allowed", go, state, ctx, other, "pass")
    refused("wrong_phase", go, state, ctx, state["current"], "vote", {"agree": True})


def test_done_opens_a_vote_of_the_others_for_twenty_seconds():
    state, ctx = to_card(4)
    state = go(state, ctx, state["current"], "done", now=T0 + 500)
    assert state["phase"] == "vote" and E.deadline(state) == T0 + 500 + 20_000
    view = E.view(state, frozenset({others(state)[0]}), ctx)
    assert view["vote"] == {"yes": 0, "no": 0, "voters": 3, "mine": {}}
    assert view["card"] is not None
    refused("not_allowed", go, state, ctx, state["current"], "vote", {"agree": True})
    refused("not_allowed", go, state, ctx, "ghost", "vote", {"agree": True})
    refused("invalid_action", go, state, ctx, others(state)[0], "vote", {"agree": 1})
    refused("invalid_action", go, state, ctx, others(state)[0], "vote", {})


def test_half_or_more_agree_gives_a_point():
    # 4 players, 3 voters: 2 yes, 1 no; 1 yes, 1 no, 1 open; 1 yes, 2 no.
    for votes, point in (
        ([True, True, False], 1),
        ([True, False], 1),
        ([True], 1),
        ([False], 0),
        ([False, False], 0),
        ([True, False, False], 0),
        ([False, False, True], 0),
    ):
        state, ctx = to_vote(4)
        cur = state["current"]
        for pid, agree in zip(others(state), votes, strict=False):
            state = go(state, ctx, pid, "vote", {"agree": agree}, T0 + 1000)
        if len(votes) < 3:
            assert state["phase"] == "vote"
            state = E.tick(state, at(ctx, T0 + 20_000))
        assert state["phase"] == "choose" and state["current"] != cur
        assert state["scores"][cur] == point, votes


def test_no_vote_at_all_gives_a_point():
    state, ctx = to_vote(4)
    cur = state["current"]
    assert pure(E.tick, state, at(ctx, T0 + 19_999)) == state
    out = pure(E.tick, state, at(ctx, T0 + 20_000))
    assert out["scores"][cur] == 1 and out["phase"] == "choose"


def test_with_two_players_the_other_one_votes_alone():
    state, ctx = to_vote(2)
    cur = state["current"]
    other = others(state)[0]
    assert E.view(state, frozenset(), ctx)["vote"]["voters"] == 1
    out = go(state, ctx, other, "vote", {"agree": True})
    assert out["scores"][cur] == 1 and out["current"] == other and out["phase"] == "choose"


def test_the_vote_ends_early_when_everybody_has_voted_and_a_vote_cannot_be_repeated():
    state, ctx = to_vote(3)
    first, second = others(state)
    state = go(state, ctx, first, "vote", {"agree": True})
    refused("wrong_phase", go, state, ctx, first, "vote", {"agree": False})
    view = E.view(state, frozenset({first, second}), ctx)
    assert view["vote"] == {"yes": 1, "no": 0, "voters": 2, "mine": {first: True}}
    state = go(state, ctx, second, "vote", {"agree": False})
    assert state["phase"] == "choose"
    refused("wrong_phase", go, state, ctx, second, "vote", {"agree": False})


def test_the_next_player_is_the_next_in_the_order_who_is_still_here():
    state, ctx = new(4)
    order = [p["id"] for p in state["players"]]
    start = order.index(state["current"])
    seen = []
    for _ in range(5):
        seen.append(state["current"])
        state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        state = go(state, ctx, state["current"], "pass")
    assert seen == [order[(start + k) % 4] for k in range(5)]
    state, ctx = new(4, cards=60)
    gone = order[(order.index(state["current"]) + 1) % 4]
    state = E.leave(state, gone, ctx)
    seen = []
    for _ in range(3):
        seen.append(state["current"])
        state = go(state, ctx, state["current"], "next")
    assert gone not in seen and len(set(seen)) == 3


# --- passes -------------------------------------------------------------------------------


def test_two_passes_are_free_and_the_third_costs_a_point():
    state, ctx = new(2, cards=60)
    state["scores"] = {"p0": 2, "p1": 2}
    taken = {"p0": 0, "p1": 0}
    for _ in range(6):  # each player passes three times
        who = state["current"]
        before = state["scores"][who]
        assert E.view(state, frozenset(), ctx)["passes_left"] == max(0, 2 - taken[who])
        state = go(state, ctx, who, "choose", {"kind": "dare"})
        state = go(state, ctx, who, "pass")
        taken[who] += 1
        assert state["scores"][who] == before - (1 if taken[who] > 2 else 0)
    assert state["scores"] == {"p0": 1, "p1": 1}


def test_a_pass_without_passes_left_costs_a_point_but_never_below_zero():
    for score, expected in ((3, 2), (1, 0), (0, 0)):
        state, ctx = to_card(3)
        cur = state["current"]
        state["passes"][cur] = 0
        state["scores"][cur] = score
        out = pure(E.apply, state, cur, "pass", {}, at(ctx, T0))
        assert out["scores"][cur] == expected
        assert out["current"] != cur and out["phase"] == "choose"
    state, ctx = to_card(3)
    cur = state["current"]
    state["passes"][cur] = 1
    out = go(state, ctx, cur, "pass")
    assert out["passes"][cur] == 0 and out["scores"][cur] == 0


def test_a_nokhodi_player_loses_nothing_for_a_pass():
    state, ctx = to_card(3, nokhodi=(0, 1, 2))
    cur = state["current"]
    state["passes"][cur] = 0
    state["scores"][cur] = 2
    assert go(state, ctx, cur, "pass")["scores"][cur] == 2


def test_passes_are_per_player_and_start_with_two():
    state, ctx = new(3, cards=60)
    first = state["current"]
    state = go(state, ctx, first, "choose", {"kind": "truth"})
    state = go(state, ctx, first, "pass")
    assert E.view(state, frozenset(), ctx)["passes_left"] == 2  # the next player has his own
    assert state["passes"][first] == 1


# --- next, finish -------------------------------------------------------------------------


def test_next_skips_the_current_player_in_every_phase():
    for steps in range(3):
        state, ctx = new(3)
        if steps >= 1:
            state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        if steps >= 2:
            state = go(state, ctx, state["current"], "done")
        cur = state["current"]
        scores = dict(state["scores"])
        out = pure(E.apply, state, others(state)[0], "next", {}, at(ctx, T0 + 5))
        assert out["current"] != cur and out["phase"] == "choose" and out["card"] is None
        assert out["scores"] == scores  # nobody gets or loses a point
        assert out["votes"] == {} and E.deadline(out) is None
    refused("not_allowed", go, state, ctx, "ghost", "next")


def test_the_game_finishes_after_the_last_card():
    state, ctx = new(3, cards=5)
    for n in range(5):
        assert not E.finished(state)
        state = go(state, ctx, state["current"], "choose", {"kind": "dare"})
        assert state["cards_left"] == 4 - n
        state = go(state, ctx, state["current"], "done")
        state = E.tick(state, at(ctx, T0 + 30_000))
    assert E.finished(state) and E.deadline(state) is None
    assert sum(E.scores(state).values()) == 10  # nobody voted: the 2 points of a dare each time
    view = E.view(state, frozenset(), ctx)
    assert view["phase"] == "finished" and view["player_id"] is None and view["card"] is None
    assert view["cards_left"] == 0 and view["passes_left"] == 0
    for typ in TYPES:
        refused("wrong_phase", go, state, ctx, "p0", typ, {"agree": True, "kind": "truth"})
    refused("wrong_phase", E.join, state, Player("p9", "adult", False, None), ctx)


def test_next_cannot_keep_a_finished_game_alive_and_the_last_pass_finishes():
    state, ctx = new(2, cards=5)
    for _ in range(5):
        state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        state = go(state, ctx, state["current"], "pass")
    assert E.finished(state)


# --- leave and join -----------------------------------------------------------------------


def test_leave_of_the_current_player_passes_the_turn_in_every_phase():
    for steps in range(3):
        state, ctx = new(4, cards=30)
        if steps >= 1:
            state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        if steps >= 2:
            state = go(state, ctx, state["current"], "done")
        cur = state["current"]
        out = pure(E.leave, state, cur, at(ctx, T0 + 5))
        assert out["current"] != cur and out["phase"] == "choose" and out["card"] is None
        assert E.scores(out)[cur] == 0 and out["votes"] == {}
        refused("not_allowed", go, out, ctx, cur, "choose", {"kind": "truth"})
        assert E.leave(out, cur, ctx) == out
        assert E.leave(out, "ghost", ctx) == out


def test_leave_of_a_voter_ends_the_vote_when_the_rest_has_voted():
    state, ctx = to_vote(4)
    cur = state["current"]
    a, b, c = others(state)
    state = go(state, ctx, a, "vote", {"agree": True})
    state = go(state, ctx, b, "vote", {"agree": True})
    out = E.leave(state, c, at(ctx, T0 + 100))
    assert out["phase"] == "choose" and out["scores"][cur] == 1
    state, ctx = to_vote(4)
    state = go(state, ctx, a, "vote", {"agree": True})
    out = E.leave(state, c, at(ctx, T0 + 100))
    assert out["phase"] == "vote"
    assert E.view(out, frozenset(), ctx)["vote"]["voters"] == 2


def test_below_two_players_the_game_finishes_in_every_phase():
    for steps in range(3):
        state, ctx = new(2)
        if steps >= 1:
            state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        if steps >= 2:
            state = go(state, ctx, state["current"], "done")
        out = pure(E.leave, state, others(state)[0], at(ctx, T0 + 5))
        assert E.finished(out) and E.deadline(out) is None
    after = E.leave(out, out["players"][0]["id"], ctx)
    assert all(p["left"] for p in after["players"])


def test_join_adds_a_player_with_two_passes_at_the_end_of_the_order():
    for steps in range(3):
        state, ctx = new(2, cards=30)
        if steps >= 1:
            state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        if steps >= 2:
            state = go(state, ctx, state["current"], "done")
        out = pure(E.join, state, Player("p9", "adult", False, None), at(ctx, T0 + 5))
        jsonable(out)
        assert out["players"][-1]["id"] == "p9" and out["passes"]["p9"] == 2
        assert E.scores(out)["p9"] == 0
        assert out["phase"] == state["phase"] and out["current"] == state["current"]
        assert E.join(out, Player("p9", "adult", False, None), ctx) == out  # already there
    # In the vote of the last round the new player votes too: the other one and the new one.
    assert E.view(out, frozenset(), ctx)["vote"]["voters"] == 2


def test_a_player_who_left_can_join_again_and_keeps_the_score():
    state, ctx = new(3, cards=30)
    state["scores"]["p2"] = 4
    state = E.leave(state, "p2", ctx)
    assert state["players"][2]["left"]
    state = E.join(state, Player("p2", "teen", False, None), ctx)
    assert not state["players"][2]["left"] and state["players"][2]["band"] == "teen"
    assert state["scores"]["p2"] == 4 and len(state["players"]) == 3


def test_a_dependent_cannot_join_without_family_cards():
    state, ctx = to_card(2, cards=30)
    kid = Player("k", "child", False, None)
    E.join(state, kid, ctx)  # a friends card on the table does not matter
    state["card"]["level"] = "friends"
    E.join(state, kid, ctx)
    friends_only = make_items(family=0, friends=2, kinds=True)
    state, ctx = new(2, items=friends_only)
    refused("not_allowed", E.join, state, kid, make_ctx(friends_only))
    E.join(state, Player("a", "adult", False, None), make_ctx(friends_only))


# --- bands and the pool -------------------------------------------------------------------


def test_the_level_follows_the_current_player_not_the_room():
    adult_levels, child_levels = set(), set()
    for seed in range(30):
        state, ctx = new(3, bands={2: "child"}, cards=60, seed=seed)
        for n in range(30):
            cur = state["current"]
            state = go(state, ctx, cur, "choose", {"kind": ("truth", "dare")[n % 2]})
            (child_levels if cur == "p2" else adult_levels).add(state["card"]["level"])
            state = go(state, ctx, cur, "pass")
    assert child_levels == {"family"}
    assert adult_levels == {"family", "friends"}


def test_a_child_who_joins_later_does_not_change_the_cards_of_adults():
    state, ctx = new(2, cards=60, seed=4)
    state = E.join(state, Player("k", "child", False, None), ctx)
    adult_levels = set()
    for n in range(45):
        cur = state["current"]
        state = go(state, ctx, cur, "choose", {"kind": ("truth", "dare")[n % 2]})
        if cur == "k":
            assert state["card"]["level"] == "family"
        else:
            adult_levels.add(state["card"]["level"])
        state = go(state, ctx, cur, "pass")
    assert adult_levels == {"family", "friends"}


def test_cards_do_not_repeat_until_the_pool_of_the_kind_is_empty():
    # A pool of exactly one truth and one dare.
    items = [i for i in make_items("q", family=2, friends=0, kinds=True) if i.difficulty == 3]
    items = [i for i in items if i.id.endswith(("-0", "-1"))]
    assert sorted(i.kind for i in items) == ["dare", "truth"]
    state, ctx = new(2, items=items, cards=60)
    ids = []
    for _ in range(6):
        state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        ids.append(state["card"]["id"])
        state = go(state, ctx, state["current"], "pass")
    assert len(set(ids)) == 1  # one truth card: it comes back when the pool is empty
    state = go(state, ctx, state["current"], "choose", {"kind": "dare"})
    assert state["card"]["kind"] == "dare"
    big = make_items("b", family=3, friends=3, kinds=True)
    state, ctx = new(2, items=big, cards=60)
    truths = {i.id for i in big if i.kind == "truth"}
    drawn = []
    for _ in range(len(truths)):
        state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        drawn.append(state["card"]["id"])
        state = go(state, ctx, state["current"], "pass")
    assert set(drawn) == truths and len(drawn) == len(set(drawn))


def test_the_difficulty_follows_the_band_of_the_current_player():
    items = make_items(family=2, friends=0, kinds=True)
    for band, expected in (("adult", "3"), ("teen", "3"), ("child", "1"), ("small", "1")):
        state, ctx = new(2, bands={0: band, 1: band}, items=items)
        state = go(state, ctx, state["current"], "choose", {"kind": "dare"})
        assert state["card"]["id"].split("-")[-2] == expected, band


# --- no leak, purity ----------------------------------------------------------------------


def test_the_view_holds_only_the_public_fields():
    state, ctx = to_vote(3)
    for mine in viewers(["p0", "p1", "p2"]):
        view = E.view(state, mine, ctx)
        assert set(view) == {
            "phase",
            "player_id",
            "card",
            "cards_left",
            "passes_left",
            "passes_by_player",
            "free_skip",
            "vote",
            "hold",
            "progress",
            "results",
            "awards",
        }
        assert set(view["card"]) == {"id", "kind", "text", "other_id"}
        assert set(view["hold"]) == {"until", "used", "can_hold"}
        text = dump(view)
        assert "level" not in text and '"used": [' not in text and "remaining" not in text


def test_nothing_changes_its_input():
    state, ctx = new(3, cards=30)
    cur = state["current"]
    moves = [
        (cur, "choose", {"kind": "truth"}),
        (cur, "done", {}),
        (others(state)[0], "vote", {"agree": True}),
        (others(state)[1], "vote", {"agree": False}),
    ]
    now = T0
    for pid, typ, data in moves:
        now += 100
        state = pure(E.apply, state, pid, typ, data, at(ctx, now))
        jsonable(state)
        pure(E.view, state, frozenset({pid}), at(ctx, now))
        pure(E.tick, state, at(ctx, now + 30_000))
        pure(E.leave, state, "p2", at(ctx, now))
        pure(E.join, state, Player("zz", "adult", False, None), at(ctx, now))


# --- random play --------------------------------------------------------------------------


def finish(state, items, seed):
    rng = make_rng(seed)
    now = 10**9
    for _ in range(400):
        now += 100_000
        ctx = Ctx(now, rng, items)
        state = E.tick(state, ctx)
        if E.finished(state):
            return state
        cur = state["current"]
        if state["phase"] == "choose":
            state = E.apply(state, cur, "choose", {"kind": rng.choice(["truth", "dare"])}, ctx)
        elif state["phase"] == "card":
            state = E.apply(state, cur, "pass", {}, ctx)
    raise AssertionError("the game does not finish")


@pytest.mark.parametrize("batch", range(6))
def test_random_games_only_raise_game_errors_and_can_finish(batch):
    for k in range(50):
        seed = batch * 50 + k
        rng = make_rng(seed)
        n = rng.randint(2, 6)
        bands = {i: rng.choice(["adult", "adult", "teen", "child", "small"]) for i in range(n)}
        nokhodi = tuple(i for i in range(n) if rng.random() < 0.3)
        items = ITEMS if seed % 4 else make_items(family=2, friends=0, kinds=True)
        ctx = make_ctx(items, T0, seed)
        state = E.start(
            make_players(n, bands, nokhodi), E.options({"cards": rng.randint(5, 12)}), ctx
        )
        ids = [f"p{i}" for i in range(n)] + ["j0", "j1"]
        joiners = [Player("j0", "adult", False, None), Player("j1", "child", False, None)]
        state, _ = random_play(E, state, items, ids, TYPES, seed, joiners=joiners)
        state = finish(state, items, seed)
        assert E.finished(state)
        assert all(v >= 0 for v in E.scores(state).values())


# --- names on cards and the order of the cards ---------------------------------------------


def card(n, level="family", difficulty=3, text="{b}?", kind="truth"):
    return PackItem(f"c{n}", text, level, difficulty, None, kind)


def pool(*cards):
    return (*cards, card(90, text="plain", kind="dare"), card(91, text="plain", difficulty=1))


def choose(state, ctx, pid="p0"):
    state = {**state, "current": pid, "phase": "choose"}
    return go(state, ctx, pid, "choose", {"kind": "truth"})


def test_a_card_names_another_player_who_is_here():
    for seed in range(30):
        state, ctx = new(4, seed=seed, items=pool(card(1)))
        state = E.leave(state, "p3", ctx)
        out = choose(state, ctx)
        view = E.view(out, frozenset(), ctx)["card"]
        assert view["text"] == "{b}?" and view["other_id"] in ("p1", "p2")


def test_a_card_for_friends_never_names_a_child():
    items = pool(card(1, level="friends"))
    for seed in range(30):
        state, ctx = new(3, seed=seed, items=items, bands={1: "child"})
        assert E.view(choose(state, ctx), frozenset(), ctx)["card"]["other_id"] == "p2"
        state, ctx = new(2, seed=seed, items=items, bands={1: "child"})
        assert E.view(choose(state, ctx), frozenset(), ctx)["card"]["id"] == "c91"


def test_the_sharper_cards_come_in_the_second_half():
    items = pool(card(1, text="warm"), card(2, text="sharp", difficulty=4))
    state, ctx = new(2, items=items, cards=10)
    assert choose(state, ctx)["card"]["text"] == "warm"
    assert choose({**state, "cards_left": 5}, ctx)["card"]["text"] == "sharp"
    # A child gets the easy ones all the time.
    state, ctx = new(2, items=items, cards=10, bands={0: "child"})
    assert choose({**state, "cards_left": 2}, ctx)["card"]["id"] == "c91"


# --- ruthless and adult levels -------------------------------------------------------------


def test_the_ruthless_cards_come_in_the_second_half_and_never_to_a_child():
    items = pool(card(1, text="warm"), card(2, level="ruthless", difficulty=4, text="sharp"))
    state, ctx = new(2, items=items, cards=10, level="ruthless")
    assert choose(state, ctx)["card"]["text"] == "warm"
    assert choose({**state, "cards_left": 5}, ctx)["card"]["text"] == "sharp"
    # A child in the turn drops to the cards of the family level, as at the level friends.
    state, ctx = new(2, items=items, cards=10, bands={0: "child"}, level="ruthless")
    assert choose({**state, "cards_left": 2}, ctx)["card"]["id"] == "c91"
    # A card above family names only adults.
    state, ctx = new(3, items=pool(card(3, level="ruthless")), level="ruthless", bands={1: "child"})
    for seed in range(10):
        ctx = make_ctx(ctx.items, T0, seed, "ruthless")
        out = choose(state, ctx)
        if out["card"]["id"] == "c3":
            assert out["card"]["other"] == "p2"


def test_a_friends_room_has_no_sharp_card_and_still_has_enough_cards():
    items = pool(card(1, text="warm"), card(2, level="friends"))
    state, ctx = new(2, items=items, cards=10, level="friends")
    assert choose({**state, "cards_left": 2}, ctx)["card"]["id"] in {"c1", "c2", "c90", "c91"}


@pytest.mark.parametrize("level", ["ruthless"])
def test_a_skip_is_free_at_the_sharp_levels(level):
    state, ctx = new(3, cards=30, level=level, passes=0)
    cur = state["current"]
    state["scores"][cur] = 3
    assert E.view(state, frozenset(), ctx)["free_skip"] is True
    state = go(state, ctx, cur, "choose", {"kind": "dare"})
    out = go(state, ctx, cur, "pass")
    assert out["scores"][cur] == 3 and out["passes"][cur] == 0 and out["current"] != cur
    assert out["stats"][cur]["passes"] == 1
    # With passes to spare none is used up either.
    state, ctx = new(3, cards=30, level=level, passes=2)
    cur = state["current"]
    out = go(go(state, ctx, cur, "choose", {"kind": "truth"}), ctx, cur, "pass")
    assert out["passes"][cur] == 2


def test_a_skip_costs_below_ruthless_and_at_adult():
    for level in ("family", "friends", "adult"):
        state, ctx = new(3, cards=30, level=level, passes=0)
        cur = state["current"]
        state["scores"][cur] = 3
        out = go(go(state, ctx, cur, "choose", {"kind": "truth"}), ctx, cur, "pass")
        assert out["scores"][cur] == 2


def test_the_rules_of_the_ruthless_level():
    assert set(E.level_rules) == {"ruthless"}
    assert len(E.level_rules["ruthless"]) == 3 and all(E.level_rules["ruthless"])
    assert E.levels == ("family", "friends", "ruthless", "adult")


# --- rounds, the timer, points -------------------------------------------------------------


def test_a_round_is_one_turn_of_every_player():
    state, ctx = new(3, rounds=2)
    assert state["cards"] == 6 and E.view(state, frozenset(), ctx)["cards_left"] == 6
    for turn in range(6):
        prog = E.view(state, frozenset(), ctx)["progress"]
        assert prog == {
            "round": turn // 3 + 1,
            "rounds": 2,
            "turns_done": turn,
            "turns_left": 6 - turn,
            "deadline": None,
        }
        state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        busy = E.view(state, frozenset(), ctx)["progress"]  # the turn is not done yet
        assert (busy["turns_done"], busy["turns_left"]) == (turn, 6 - turn)
        state = go(state, ctx, state["current"], "pass")
    assert E.finished(state)
    assert E.view(state, frozenset(), ctx)["progress"] == {
        "round": 2,
        "rounds": 2,
        "turns_done": 6,
        "turns_left": 0,
        "deadline": None,
    }


def test_the_old_cards_option_still_sets_the_number_of_turns():
    state, ctx = new(3, cards=7)
    assert state["cards"] == 7
    assert E.view(state, frozenset(), ctx)["progress"]["rounds"] == 3


def test_the_points_of_a_turn_are_those_of_the_kind_of_the_card():
    for kind, points in (("truth", 4), ("dare", 5)):
        state, ctx = new(2, truth_points=4, dare_points=5)
        cur = state["current"]
        state = go(state, ctx, cur, "choose", {"kind": kind})
        state = go(state, ctx, cur, "done")
        out = go(state, ctx, others(state)[0], "vote", {"agree": True})
        assert out["scores"][cur] == points
    state, ctx = new(2)  # the defaults: 1 for a truth, 2 for a dare
    cur = state["current"]
    state = go(go(state, ctx, cur, "choose", {"kind": "dare"}), ctx, cur, "done")
    assert go(state, ctx, others(state)[0], "vote", {"agree": True})["scores"][cur] == 2


def test_the_number_of_passes_is_an_option():
    state, ctx = new(3, passes=4)
    assert E.view(state, frozenset(), ctx)["passes_by_player"] == {"p0": 4, "p1": 4, "p2": 4}
    state = E.join(state, Player("p9", "adult", False, None), ctx)
    assert state["passes"]["p9"] == 4 and state["stats"]["p9"]["passes"] == 0


def test_without_a_timer_there_is_no_deadline_but_the_vote():
    state, ctx = new(3)
    assert E.deadline(state) is None
    state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
    assert E.deadline(state) is None and state["deadline"] is None
    assert pure(E.tick, state, at(ctx, T0 + 10**9)) == state


def test_the_choice_times_out():
    state, ctx = new(3, turn_seconds=30, cards=30)
    cur = state["current"]
    assert E.deadline(state) == T0 + 30_000
    assert E.view(state, frozenset(), ctx)["progress"]["deadline"] == T0 + 30_000
    assert pure(E.tick, state, at(ctx, T0 + 29_999)) == state
    out = pure(E.tick, state, at(ctx, T0 + 30_000))
    assert out["current"] != cur and out["phase"] == "choose" and out["card"] is None
    assert out["stats"][cur]["timed_out"] == 1 and out["scores"] == state["scores"]
    assert out["passes"] == state["passes"]  # no pass is used
    assert out["cards_left"] == state["cards_left"] - 1  # the turn is gone
    assert E.deadline(out) == T0 + 60_000  # the next player has the full time
    # An action after the deadline meets the new turn: the late player is refused.
    refused("not_allowed", go, state, ctx, cur, "choose", {"kind": "truth"}, T0 + 31_000)


def test_the_card_times_out():
    state, ctx = new(3, turn_seconds=60, cards=30)
    cur = state["current"]
    state = go(state, ctx, cur, "choose", {"kind": "dare"}, T0 + 5_000)
    assert state["phase"] == "card" and E.deadline(state) == T0 + 65_000
    assert pure(E.tick, state, at(ctx, T0 + 64_999)) == state
    out = pure(E.tick, state, at(ctx, T0 + 65_000))
    assert out["current"] != cur and out["phase"] == "choose" and out["card"] is None
    assert out["stats"][cur]["timed_out"] == 1 and out["scores"] == state["scores"]
    assert out["passes"] == state["passes"] and out["cards_left"] == state["cards_left"]
    assert E.deadline(out) == T0 + 125_000


def test_the_timer_ends_the_game_after_the_last_turn_and_the_vote_keeps_its_own_time():
    state, ctx = new(2, turn_seconds=30, rounds=1)
    cur = state["current"]
    state = go(state, ctx, cur, "choose", {"kind": "truth"})
    state = go(state, ctx, cur, "done", now=T0 + 1_000)
    assert E.deadline(state) == T0 + 21_000  # the vote, not the turn timer
    state = E.tick(state, at(ctx, T0 + 21_000))
    assert state["phase"] == "choose" and E.deadline(state) == T0 + 51_000
    state = E.tick(state, at(ctx, T0 + 51_000))  # the second player does not choose
    assert E.finished(state) and E.deadline(state) is None
    assert sum(s["timed_out"] for s in state["stats"].values()) == 1


# --- hold time of a dare -------------------------------------------------------------------

NO_HOLD = {"until": None, "remaining": None, "used": False}


def hold_view(state, ctx, now):
    return E.view(state, frozenset(), at(ctx, now))["hold"]


def test_a_hold_by_the_current_player_keeps_the_time_left():
    state, ctx = to_card(3, kind="dare", turn_seconds=60, cards=30)
    cur = state["current"]
    assert hold_view(state, ctx, T0) == {"until": None, "used": False, "can_hold": True}
    held = go(state, ctx, cur, "hold", now=T0 + 10_000)
    assert held["hold"] == {"until": T0 + 310_000, "remaining": 50_000, "used": True}
    assert held["phase"] == "card" and E.deadline(held) == T0 + 310_000
    view = E.view(held, frozenset(), at(ctx, T0 + 10_000))
    assert view["hold"] == {"until": T0 + 310_000, "used": True, "can_hold": False}
    assert view["progress"]["deadline"] == T0 + 310_000
    jsonable(held)


def test_the_host_or_anybody_the_route_lets_in_can_hold_and_resume():
    # The engine cannot know the host: the route checks it (test_games_real).
    state, ctx = to_card(3, kind="dare", turn_seconds=30, cards=30)
    other = others(state)[0]
    held = go(state, ctx, other, "hold", now=T0 + 5_000)
    assert held["hold"]["remaining"] == 25_000
    back = go(held, ctx, other, "resume", now=T0 + 6_000)
    assert back["current"] == state["current"] and E.deadline(back) == T0 + 31_000


def test_a_second_hold_in_a_turn_is_refused_even_after_the_first_ended():
    state, ctx = to_card(3, kind="dare", turn_seconds=30, cards=30)
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 1_000)
    refused("hold_used", go, held, ctx, cur, "hold", None, T0 + 2_000)
    back = go(held, ctx, cur, "resume", now=T0 + 2_000)
    assert back["hold"] == {"until": None, "remaining": None, "used": True}
    refused("hold_used", go, back, ctx, cur, "hold", None, T0 + 3_000)
    assert hold_view(back, ctx, T0 + 3_000)["can_hold"] is False


def test_a_hold_on_a_truth_or_in_another_phase_is_refused():
    state, ctx = to_card(3, kind="truth")
    refused("wrong_phase", go, state, ctx, state["current"], "hold")
    assert hold_view(state, ctx, T0)["can_hold"] is False
    fresh, ctx = new(3)
    refused("wrong_phase", go, fresh, ctx, fresh["current"], "hold")
    voting, ctx = to_vote(3)
    refused("wrong_phase", go, voting, ctx, voting["current"], "hold")
    assert hold_view(voting, ctx, T0)["can_hold"] is False


def test_resume_needs_a_running_hold():
    state, ctx = to_card(3, kind="dare", turn_seconds=30)
    refused("wrong_phase", go, state, ctx, state["current"], "resume")
    fresh, ctx = new(3)
    refused("wrong_phase", go, fresh, ctx, fresh["current"], "resume")


def test_the_hold_ends_by_itself_and_the_turn_timer_goes_on():
    state, ctx = to_card(3, kind="dare", turn_seconds=60, cards=30)
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 20_000)  # 40 s were left
    assert pure(E.tick, held, at(ctx, T0 + 319_999)) == held
    out = pure(E.tick, held, at(ctx, T0 + 320_000))
    assert out["current"] == cur and out["phase"] == "card" and out["card"] == held["card"]
    assert out["stats"][cur]["timed_out"] == 0 and out["cards_left"] == held["cards_left"]
    assert out["hold"] == {"until": None, "remaining": None, "used": True}
    assert E.deadline(out) == T0 + 360_000  # now + the 40 s that were left
    view = E.view(held, frozenset(), at(ctx, T0 + 320_000))
    assert view["hold"] == {"until": None, "used": True, "can_hold": False}
    assert view["progress"]["deadline"] == T0 + 360_000
    # The turn is lost only when the resumed time is over too.
    lost = pure(E.tick, out, at(ctx, T0 + 360_000))
    assert lost["current"] != cur and lost["stats"][cur]["timed_out"] == 1


def test_a_late_tick_counts_the_time_left_from_the_end_of_the_hold():
    state, ctx = to_card(3, kind="dare", turn_seconds=60, cards=30)
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 20_000)  # 40 s left, hold until T0 + 320 s
    out = pure(E.tick, held, at(ctx, T0 + 330_000))  # noticed 10 s late
    assert out["current"] == cur and E.deadline(out) == T0 + 360_000
    # Noticed after the resumed time is over as well: the next tick loses the turn.
    late = pure(E.tick, held, at(ctx, T0 + 400_000))
    assert E.deadline(late) == T0 + 360_000
    lost = pure(E.tick, late, at(ctx, T0 + 400_000))
    assert lost["current"] != cur and lost["stats"][cur]["timed_out"] == 1


def test_resume_early_gives_back_the_time_that_was_left():
    state, ctx = to_card(3, kind="dare", turn_seconds=90, cards=30)
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 30_000)
    back = go(held, ctx, cur, "resume", now=T0 + 100_000)
    assert E.deadline(back) == T0 + 160_000 and back["hold"]["until"] is None
    assert E.view(back, frozenset(), at(ctx, T0 + 100_000))["progress"]["deadline"] == T0 + 160_000


def test_done_during_a_hold_goes_to_the_vote_and_clears_the_hold():
    state, ctx = to_card(3, kind="dare", turn_seconds=60, cards=30)
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 1_000)
    voting = go(held, ctx, cur, "done", now=T0 + 50_000)
    assert voting["phase"] == "vote" and E.deadline(voting) == T0 + 70_000
    assert voting["hold"]["until"] is None and voting["hold"]["remaining"] is None
    out = pure(E.tick, voting, at(ctx, T0 + 70_000))  # the vote ends as before
    assert out["phase"] == "choose" and out["stats"][cur]["dares"] == 1


def test_the_next_turn_can_hold_again():
    state, ctx = to_card(2, kind="dare", turn_seconds=30, cards=30)
    first = state["current"]
    state = go(state, ctx, first, "hold", now=T0 + 1_000)
    state = go(state, ctx, first, "done", now=T0 + 2_000)
    state = go(state, ctx, others(state)[0], "vote", {"agree": True}, now=T0 + 3_000)
    second = state["current"]
    assert second != first and state["hold"] == NO_HOLD
    state = go(state, ctx, second, "choose", {"kind": "dare"}, now=T0 + 4_000)
    assert hold_view(state, ctx, T0 + 4_000)["can_hold"] is True
    state = go(state, ctx, second, "hold", now=T0 + 5_000)
    assert state["hold"]["used"] is True and state["hold"]["remaining"] == 29_000
    # A pass or a timeout hands over a clean hold too.
    passed = go(state, ctx, second, "pass", now=T0 + 6_000)
    assert passed["hold"] == NO_HOLD


def test_a_room_without_a_timer_holds_and_resumes_without_a_deadline():
    state, ctx = to_card(3, kind="dare")
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 1_000)
    assert held["hold"] == {"until": T0 + 301_000, "remaining": None, "used": True}
    assert E.deadline(held) == T0 + 301_000
    back = go(held, ctx, cur, "resume", now=T0 + 2_000)
    assert back["deadline"] is None and E.deadline(back) is None
    assert E.view(back, frozenset(), at(ctx, T0 + 2_000))["progress"]["deadline"] is None
    again, _ = to_card(3, kind="dare")
    held = go(again, ctx, again["current"], "hold", now=T0 + 1_000)
    out = pure(E.tick, held, at(ctx, T0 + 301_000))  # the hold ends, the turn is not lost
    assert out["deadline"] is None and out["current"] == again["current"]
    assert out["stats"][again["current"]]["timed_out"] == 0


def test_a_state_without_a_hold_key_keeps_working():
    state, ctx = to_card(3, kind="dare", turn_seconds=30)
    old = {k: v for k, v in state.items() if k != "hold"}
    cur = old["current"]
    assert E.view(old, frozenset(), ctx)["hold"] == {"until": None, "used": False, "can_hold": True}
    assert pure(E.tick, old, at(ctx, T0 + 29_999)) == old
    held = go(old, ctx, cur, "hold", now=T0 + 10_000)
    assert held["hold"]["remaining"] == 20_000
    voting = go({k: v for k, v in state.items() if k != "hold"}, ctx, cur, "done")
    assert voting["phase"] == "vote"
    timed = pure(E.tick, old, at(ctx, T0 + 30_000))
    assert timed["stats"][cur]["timed_out"] == 1


def test_leave_of_the_current_player_during_a_hold_clears_it():
    state, ctx = to_card(3, kind="dare", turn_seconds=30, cards=30)
    cur = state["current"]
    held = go(state, ctx, cur, "hold", now=T0 + 1_000)
    out = E.leave(held, cur, at(ctx, T0 + 2_000))
    assert out["current"] != cur and out["hold"] == NO_HOLD


# --- stats, results and awards -------------------------------------------------------------


def turn(state, ctx, kind, how, vote=True):
    """A whole turn of two players: pass, or done and the one vote of the other player."""
    cur = state["current"]
    state = go(state, ctx, cur, "choose", {"kind": kind})
    if how == "pass":
        return go(state, ctx, cur, "pass")
    state = go(state, ctx, cur, "done")
    return go(state, ctx, others(state)[0], "vote", {"agree": vote})


def test_stats_results_and_awards_of_a_game():
    state, ctx = new(2, rounds=2, truth_points=3, dare_points=4)
    a = state["current"]
    b = others(state)[0]
    assert E.view(state, frozenset(), ctx)["results"] is None
    state = turn(state, ctx, "truth", "done")  # a: a truth, 3 points
    state = turn(state, ctx, "dare", "done", vote=False)  # b: not done
    state = turn(state, ctx, "dare", "done")  # a: a dare, 4 points
    state = turn(state, ctx, "truth", "pass")  # b: a pass
    assert E.finished(state)
    view = E.view(state, frozenset(), ctx)
    zero = {"truths": 0, "dares": 0, "passes": 0, "not_done": 0, "timed_out": 0, "votes_against": 0}
    assert view["results"] == [
        {
            "player_id": a,
            "score": 7,
            "rank": 1,
            "stats": zero | {"truths": 1, "dares": 1},
            "parts": [
                {"key": "truths", "count": 1, "points": 3},
                {"key": "dares", "count": 1, "points": 4},
                {"key": "passes", "count": 0, "points": 0},
                {"key": "not_done", "count": 0, "points": 0},
            ],
        },
        {
            "player_id": b,
            "score": 0,
            "rank": 2,
            "stats": zero | {"passes": 1, "not_done": 1, "votes_against": 1},
            "parts": [
                {"key": "truths", "count": 0, "points": 0},
                {"key": "dares", "count": 0, "points": 0},
                {"key": "passes", "count": 1, "points": 0},
                {"key": "not_done", "count": 1, "points": 0},
            ],
        },
    ]
    assert view["awards"] == [
        {"key": "bravest", "player_id": a, "value": 1},
        {"key": "most_honest", "player_id": a, "value": 1},
        {"key": "most_passes", "player_id": b, "value": 1},
    ]
    jsonable(state)
    # The points in the parts add up to the score.
    for r in view["results"]:
        assert sum(p["points"] for p in r["parts"]) == r["score"]


def test_a_tie_or_a_zero_gives_no_award_and_equal_scores_share_the_rank():
    state, ctx = new(2, rounds=1)
    state = turn(state, ctx, "dare", "done")
    state = turn(state, ctx, "dare", "done")
    view = E.view(state, frozenset(), ctx)
    assert view["awards"] == []  # both did one dare: a tie; nobody told a truth or passed
    assert [r["rank"] for r in view["results"]] == [1, 1]
    state, ctx = new(2, rounds=1)
    state = turn(state, ctx, "truth", "pass")
    state = turn(state, ctx, "truth", "pass", vote=True)
    view = E.view(state, frozenset(), ctx)
    assert view["awards"] == [] and [r["score"] for r in view["results"]] == [0, 0]


def test_a_player_who_left_is_in_the_results_and_the_votes_against_count():
    state, ctx = new(3, rounds=1, cards=None)
    cur = state["current"]
    state = go(state, ctx, cur, "choose", {"kind": "dare"})
    state = go(state, ctx, cur, "done")
    first, second = others(state)
    state = go(state, ctx, first, "vote", {"agree": False})
    state = go(state, ctx, second, "vote", {"agree": False})
    assert state["stats"][cur]["votes_against"] == 2 and state["stats"][cur]["not_done"] == 1
    state = E.leave(state, cur, ctx)
    for _ in range(2):
        state = go(state, ctx, state["current"], "choose", {"kind": "truth"})
        state = go(state, ctx, state["current"], "pass")
    view = E.view(state, frozenset(), ctx)
    assert E.finished(state) and len(view["results"]) == 3
