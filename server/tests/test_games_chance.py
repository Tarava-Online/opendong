"""Chance engine (contract/games.md, 4.4). Pure tests, no database."""

from dataclasses import replace

import pytest

from app.games.engine import Ctx, GameError, Player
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

E = ENGINES["chance"]
ITEMS = make_items(family=3, friends=3)
T0 = 1_000_000
TYPES = ["roll", "swap", "rate", "next", "finish"]


def new(n=4, mode="chore", seed=1, bands=None, nokhodi=(), items=ITEMS):
    ctx = make_ctx(items, T0, seed)
    return E.start(make_players(n, bands, nokhodi), E.options({"mode": mode}), ctx), ctx


def go(state, ctx, pid, typ, data=None, now=T0, host=True):
    """One action. By default it comes from the phone of the host, which may roll and go on for
    anybody; ``host=False`` is the phone of an ordinary player (the turn rule applies)."""
    return E.apply(state, pid, typ, data or {}, replace(at(ctx, now), host=host))


def rolled(n=4, mode="chore", **kw):
    state, ctx = new(n, mode, **kw)
    return go(state, ctx, "p0", "roll"), ctx


def weights(state):
    return dict(state["weights"])


# --- options and start --------------------------------------------------------------------


def test_options():
    assert E.options({}) == {"mode": "wheel"}
    for mode in ("chore", "qahvechi", "dice", "wheel"):
        assert E.options({"mode": mode}) == {"mode": mode}
    for bad in ({"mode": "poker"}, {"mode": 1}, {"mode": None}, {"x": 1}):
        refused("invalid_action", E.options, bad)
    assert (E.min_players, E.max_players, E.teams, E.late_join) == (1, 30, False, True)


def test_start():
    state, ctx = new(3, "chore")
    jsonable(state)
    assert state["phase"] == "ready" and E.deadline(state) is None and not E.finished(state)
    assert weights(state) == {"p0": 100, "p1": 100, "p2": 100}
    assert E.scores(state) == {"p0": 0, "p1": 0, "p2": 0}
    assert E.view(state, frozenset(), ctx) == {
        "phase": "ready",
        "mode": "chore",
        "card": None,
        "weights": [{"player_id": f"p{i}", "weight": 100} for i in range(3)],
        "picked_id": None,
        "face": None,
        "sips": None,
        "ratings": {"yes": 0, "no": 0, "mine": {}},
        "history": [],
        "turn_id": "p0",
        "progress": {
            "round": 1,
            "rounds": None,
            "turns_done": 0,
            "turns_left": None,
            "deadline": None,
        },
        "results": None,
        "awards": None,
    }
    E.start(make_players(1), E.options({"mode": "wheel"}), make_ctx([]))
    refused("not_enough_players", E.start, [], E.options({}), make_ctx([]))
    refused("invalid_action", E.start, make_players(31), E.options({}), make_ctx([]))
    refused("invalid_action", E.start, make_players(2), E.options({"mode": "chore"}), make_ctx([]))
    only_friends = make_items(family=0, friends=2)
    refused(
        "invalid_action",
        E.start,
        make_players(2, bands={1: "child"}),
        E.options({"mode": "chore"}),
        make_ctx(only_friends),
    )
    E.start(make_players(2), E.options({"mode": "chore"}), make_ctx(only_friends))
    E.start(make_players(2, bands={1: "child"}), E.options({"mode": "dice"}), make_ctx([]))


# --- roll ---------------------------------------------------------------------------------


def test_only_an_adult_rolls_and_only_in_ready():
    state, ctx = new(4, "chore", bands={1: "teen", 2: "child", 3: "small"})
    for pid in ("p1", "p2", "p3"):
        refused("not_allowed", go, state, ctx, pid, "roll")
    refused("not_allowed", go, state, ctx, "ghost", "roll")
    refused("wrong_phase", go, state, ctx, "p0", "next")
    refused("wrong_phase", go, state, ctx, "p0", "rate", {"agree": True})
    refused("wrong_phase", go, state, ctx, "p0", "swap")
    refused("invalid_action", go, state, ctx, "p0", "spin")
    refused("invalid_action", E.apply, state, "p0", "roll", None, at(ctx, T0))
    out = pure(E.apply, state, "p0", "roll", {}, at(ctx, T0))
    assert out["phase"] == "shown"
    refused("wrong_phase", go, out, ctx, "p0", "roll")
    # A nokhodi player is an adult and may roll.
    nokhodi, nctx = new(2, "wheel", nokhodi=(0,))
    assert go(nokhodi, nctx, "p0", "roll")["phase"] == "shown"


def test_chore_picks_a_person_and_a_card_and_updates_the_weights():
    state, ctx = new(4, "chore")
    out = pure(E.apply, state, "p0", "roll", {}, at(ctx, T0))
    picked = out["picked"]
    assert picked in {"p0", "p1", "p2", "p3"}
    assert out["weights"][picked] == 33
    assert all(w == 120 for i, w in out["weights"].items() if i != picked)
    view = E.view(out, frozenset(), ctx)
    assert view["picked_id"] == picked and view["phase"] == "shown"
    assert set(view["card"]) == {"id", "text"} and view["card"]["text"].startswith("TEXT-")
    assert {w["player_id"]: w["weight"] for w in view["weights"]} == out["weights"]
    assert view["history"] == [{"player_id": picked, "text": view["card"]["text"], "face": None}]
    assert view["face"] is None and view["sips"] is None


def test_weights_stay_between_one_and_three_hundred():
    state, ctx = new(3, "chore", seed=5)
    seen = set()
    for _ in range(200):
        state = go(state, ctx, "p0", "roll")
        seen |= set(state["weights"].values())
        state = go(state, ctx, "p0", "next")
    assert min(seen) >= 1 and max(seen) <= 300
    # Growth stops at 300.
    state, ctx = new(3, "chore", seed=5)
    state["weights"] = {"p0": 290, "p1": 100, "p2": 100}
    for _ in range(20):
        out = go(state, ctx, "p0", "roll")
        if out["picked"] != "p0":
            assert out["weights"]["p0"] == 300
            break
    else:
        raise AssertionError("p0 was always picked")
    one, octx = new(1, "chore")
    for _ in range(5):
        one = go(go(one, octx, "p0", "roll"), octx, "p0", "next")
    assert one["weights"]["p0"] == 1  # 100 -> 33 -> 11 -> 3 -> 1 -> 1


def test_chore_never_picks_nokhodi_children_or_small_players():
    state, ctx = new(6, "chore", bands={2: "child", 3: "small", 4: "teen"}, nokhodi=(1,), seed=8)
    picked = set()
    for _ in range(300):
        state = go(state, ctx, "p0", "roll")
        picked.add(state["picked"])
        state = go(state, ctx, "p0", "next")
    assert picked == {"p0", "p4", "p5"}
    view = E.view(state, frozenset(), ctx)
    assert {w["player_id"] for w in view["weights"]} == {"p0", "p4", "p5"}


def test_chore_with_nobody_to_pick_is_refused():
    state, ctx = new(3, "chore", bands={1: "child", 2: "small"}, nokhodi=(0,))
    refused("not_enough_players", go, state, ctx, "p0", "roll")
    dice, dctx = new(3, "dice", bands={1: "child", 2: "small"}, nokhodi=(0, 1, 2))
    refused("not_enough_players", go, dice, dctx, "p0", "roll")
    wheel, wctx = new(3, "wheel", bands={1: "child", 2: "small"}, nokhodi=(0,))
    assert go(wheel, wctx, "p0", "roll")["picked"] in {"p0", "p1", "p2"}


def test_chore_picks_follow_the_weights_in_a_large_sample():
    state, ctx = new(3, "chore", seed=11)
    state["weights"] = {"p0": 100, "p1": 200, "p2": 300}
    counts = {"p0": 0, "p1": 0, "p2": 0}
    n = 6000
    for _ in range(n):
        counts[E.apply(state, "p0", "roll", {}, ctx)["picked"]] += 1
    for pid, expected in (("p0", 1 / 6), ("p1", 2 / 6), ("p2", 3 / 6)):
        assert abs(counts[pid] / n - expected) < 0.03, counts


def test_the_level_follows_the_picked_player_not_the_room():
    adult_levels, teen_levels = set(), set()
    for seed in range(30):
        state, ctx = new(4, "chore", bands={2: "teen", 3: "child"}, seed=seed)
        for _ in range(30):
            state = go(state, ctx, "p0", "roll")
            assert state["picked"] != "p3"  # a child is never picked
            levels = teen_levels if state["picked"] == "p2" else adult_levels
            levels.add(state["card"]["level"])
            state = go(state, ctx, "p0", "next")
    assert teen_levels == {"family"}
    assert adult_levels == {"family", "friends"}


def test_chore_cards_do_not_repeat_until_the_pool_is_empty():
    items = make_items(family=1, friends=0)
    state, ctx = new(3, "chore", items=items)
    ids = []
    for _ in range(8):
        state = go(state, ctx, "p0", "roll")
        ids.append(state["card"]["id"])
        state = go(state, ctx, "p0", "next")
    assert len(set(ids[:4])) == 4 and len(set(ids[4:])) == 4


# --- swap ---------------------------------------------------------------------------------


def test_the_picked_player_may_swap_once():
    state, ctx = rolled(4, "chore")
    first = state["picked"]
    card = state["card"]
    bystander = [p for p in ("p0", "p1", "p2", "p3") if p != first][0]
    refused("not_allowed", go, state, ctx, bystander, "swap")
    out = pure(E.apply, state, first, "swap", {}, at(ctx, T0))
    second = out["picked"]
    assert second != first and out["card"] == card and out["phase"] == "shown"
    assert out["swapped"] == [first]
    assert out["weights"][second] == 33
    assert out["weights"][first] == 120  # as after a roll that picked somebody else
    assert all(w == 120 for i, w in out["weights"].items() if i != second)
    view = E.view(out, frozenset(), ctx)
    assert view["history"] == [{"player_id": second, "text": card["text"], "face": None}]
    refused("not_allowed", go, out, ctx, first, "swap")  # not the picked one any more


def test_swap_is_once_per_player_and_room():
    state, ctx = new(3, "chore", seed=2)
    used = []
    for _ in range(60):
        state = go(state, ctx, "p0", "roll")
        who = state["picked"]
        if who in used:
            refused("wrong_phase", go, state, ctx, who, "swap")
        else:
            state = go(state, ctx, who, "swap")
            used.append(who)
        state = go(state, ctx, "p0", "next")
    assert sorted(used) == ["p0", "p1", "p2"] and sorted(state["swapped"]) == sorted(used)


def test_swap_needs_somebody_else_and_only_works_for_chore():
    state, ctx = new(1, "chore")
    state = go(state, ctx, "p0", "roll")
    refused("not_enough_players", go, state, ctx, "p0", "swap")
    state, ctx = new(3, "chore", bands={1: "child", 2: "small"})
    state = go(state, ctx, "p0", "roll")
    refused("not_enough_players", go, state, ctx, "p0", "swap")
    for mode in ("qahvechi", "dice", "wheel"):
        state, ctx = new(3, mode)
        state = go(state, ctx, "p0", "roll")
        refused("wrong_phase", go, state, ctx, state["picked"], "swap")


def test_swap_never_picks_a_player_who_cannot_be_picked():
    for seed in range(20):
        state, ctx = new(4, "chore", nokhodi=(1,), bands={2: "child"}, seed=seed)
        state = go(state, ctx, "p0", "roll")
        if state["picked"] == "p0":
            assert go(state, ctx, "p0", "swap")["picked"] == "p3"
        else:
            assert state["picked"] == "p3"
            assert go(state, ctx, "p3", "swap")["picked"] == "p0"


# --- qahvechi -----------------------------------------------------------------------------


def test_qahvechi_uses_the_weights_and_never_picks_the_last_one_again():
    state, ctx = new(3, "qahvechi", seed=4)
    last = None
    for _ in range(200):
        state = go(state, ctx, "p0", "roll")
        assert state["picked"] != last
        assert state["weights"][state["picked"]] <= 100 and state["card"] is None
        last = state["picked"]
        state = go(state, ctx, "p0", "next")
    one, octx = new(1, "qahvechi")
    for _ in range(3):
        one = go(go(one, octx, "p0", "roll"), octx, "p0", "next")
    assert one["last_picked"] == "p0"
    # A nokhodi player cannot be picked in `chore` and can be in qahvechi.
    seen = set()
    state, ctx = new(4, "qahvechi", nokhodi=(2,), seed=6)
    for _ in range(100):
        state = go(state, ctx, "p0", "roll")
        seen.add(state["picked"])
        state = go(state, ctx, "p0", "next")
    assert seen == {"p0", "p1", "p2", "p3"}


def test_only_adults_are_picked_for_qahvechi():
    mode = "qahvechi"
    bands = {1: "teen", 2: "child", 3: "small"}
    state, ctx = new(6, mode, bands=bands, seed=21)
    picked = set()
    for _ in range(200):
        state = go(state, ctx, "p0", "roll")
        picked.add(state["picked"])
        state = go(state, ctx, "p0", "next")
    assert picked == {"p0", "p4", "p5"}
    shown = {w["player_id"] for w in E.view(state, frozenset(), ctx)["weights"]}
    assert shown == {"p0", "p4", "p5"}
    only, octx = new(2, mode, bands={0: "teen", 1: "teen"})
    assert E.view(only, frozenset(), octx)["weights"] == []


def test_a_swap_to_a_teen_replaces_a_friends_card():
    items = make_items(family=3, friends=3)
    friends = next(i for i in items if i.level == "friends")
    for seed in range(30):
        state, ctx = new(2, "chore", bands={1: "teen"}, seed=seed, items=items)
        state.update(phase="shown", picked="p0", last_picked="p0", before=weights(state))
        state["card"] = {
            "id": friends.id,
            "text": friends.text,
            "category": friends.category,
            "level": "friends",
            "kind": friends.kind,
        }
        state["history"] = [{"player_id": "p0", "text": friends.text, "face": None}]
        out = pure(E.apply, state, "p0", "swap", {}, at(ctx, T0))
        assert out["picked"] == "p1"
        assert out["card"]["level"] == "family" and out["card"]["id"] != friends.id
        assert out["card"]["id"] in out["used"]
        assert out["history"] == [{"player_id": "p1", "text": out["card"]["text"], "face": None}]


def test_a_swap_keeps_a_family_card_and_the_card_of_an_adult():
    for bands, level in (({1: "teen"}, "family"), ({}, "friends")):
        state, ctx = new(2, "chore", bands=bands)
        card = {"id": "c", "text": "t", "category": "x", "level": level, "kind": None}
        state.update(phase="shown", picked="p0", last_picked="p0", before=weights(state), card=card)
        state["history"] = [{"player_id": "p0", "text": "t", "face": None}]
        out = go(state, ctx, "p0", "swap")
        assert out["picked"] == "p1" and out["card"] == card


def test_ratings_give_the_picked_one_point_per_agree():
    state, ctx = rolled(5, "qahvechi")
    picked = state["picked"]
    voters = [p["id"] for p in state["players"] if p["id"] != picked]
    refused("not_allowed", go, state, ctx, picked, "rate", {"agree": True})
    refused("not_allowed", go, state, ctx, "ghost", "rate", {"agree": True})
    refused("invalid_action", go, state, ctx, voters[0], "rate", {"agree": "yes"})
    refused("invalid_action", go, state, ctx, voters[0], "rate", {})
    state = pure(E.apply, state, voters[0], "rate", {"agree": True}, at(ctx, T0))
    state = go(state, ctx, voters[1], "rate", {"agree": True})
    state = go(state, ctx, voters[2], "rate", {"agree": False})
    refused("wrong_phase", go, state, ctx, voters[0], "rate", {"agree": False})
    assert E.scores(state)[picked] == 2 and sum(E.scores(state).values()) == 2
    view = E.view(state, frozenset({voters[0], voters[3]}), ctx)
    assert view["ratings"] == {"yes": 2, "no": 1, "mine": {voters[0]: True}}
    assert E.view(state, frozenset(), ctx)["ratings"]["mine"] == {}
    # The next roll starts with clean ratings; the points stay.
    state = go(state, ctx, "p0", "next")
    assert E.view(state, frozenset(), ctx)["ratings"] == {"yes": 0, "no": 0, "mine": {}}
    assert E.scores(state)[picked] == 2


def test_ratings_in_other_modes_give_no_points():
    for mode in ("chore", "dice", "wheel"):
        state, ctx = rolled(3, mode)
        picked = state["picked"]
        other = [p for p in ("p0", "p1", "p2") if p != picked][0]
        state = go(state, ctx, other, "rate", {"agree": True})
        assert sum(E.scores(state).values()) == 0
        assert E.view(state, frozenset(), ctx)["ratings"]["yes"] == 1


def test_a_child_may_rate():
    state, ctx = rolled(3, "qahvechi", bands={1: "child", 2: "child"})
    voters = [p for p in ("p0", "p1", "p2") if p != state["picked"]]
    for pid in voters:
        state = go(state, ctx, pid, "rate", {"agree": True})
    assert E.scores(state)[state["picked"]] == 2


# --- dice ---------------------------------------------------------------------------------


def test_dice_goes_round_every_band_and_skips_nokhodi_players():
    state, ctx = new(5, "dice", bands={2: "child", 3: "teen", 4: "small"}, nokhodi=(1,), seed=9)
    order = []
    for _ in range(8):
        state = go(state, ctx, "p0", "roll")
        order.append(state["picked"])
        state = go(state, ctx, "p0", "next")
    assert order == ["p0", "p2", "p3", "p4", "p0", "p2", "p3", "p4"]
    shown = {w["player_id"] for w in E.view(state, frozenset(), ctx)["weights"]}
    assert shown == {"p0", "p2", "p3", "p4"}


def test_dice_faces_follow_the_weights_in_a_large_sample():
    state, ctx = new(2, "dice", seed=13)
    n = 20_000
    counts = dict.fromkeys(range(1, 7), 0)
    for _ in range(n):
        counts[E.apply(state, "p0", "roll", {}, ctx)["face"]] += 1
    for face, pct in zip(range(1, 7), (28, 23, 17, 10, 13, 9), strict=True):
        assert abs(counts[face] / n - pct / 100) < 0.012, counts


def test_dice_sips():
    state, ctx = new(2, "dice", seed=14)
    seen = {}
    for _ in range(400):
        out = E.apply(state, "p0", "roll", {}, ctx)
        view = E.view(out, frozenset(), ctx)
        assert view["face"] == out["face"] and view["sips"] == out["sips"]
        seen[view["face"]] = view["sips"]
        assert view["history"][-1]["face"] == view["face"]
    assert seen == {1: 1, 2: 2, 3: 3, 4: 4, 5: None, 6: None}
    assert E.view(out, frozenset(), ctx)["face_weights"] == [28, 23, 17, 10, 13, 9]
    assert "face_weights" not in E.view(new(2, "wheel")[0], frozenset(), ctx)
    # The weights of the people are all the same and the card is empty.
    assert {w["weight"] for w in E.view(out, frozenset(), ctx)["weights"]} == {100}
    assert E.view(out, frozenset(), ctx)["card"] is None


def faces(state, ctx):
    return E.view(state, frozenset(), ctx)["face_weights"]


def test_face_five_is_likelier_for_a_driver():
    players = make_players(2)
    ctx = make_ctx(ITEMS, T0, 1)
    drives = Player("p0", "adult", False, None, True)
    state = E.start([drives, players[1]], E.options({"mode": "dice"}), ctx)
    view = E.view(state, frozenset(), ctx)
    assert view["next_id"] == "p0" and view["face_weights"] == [28, 23, 17, 10, 38, 9]
    state = go(state, ctx, "p0", "roll")
    view = E.view(state, frozenset(), ctx)  # the result shows the chances it was rolled with
    assert view["picked_id"] == "p0" and view["face_weights"][4] == 38
    assert view["next_id"] == "p1"


def test_face_five_is_likelier_for_who_had_more_sips():
    state, ctx = new(3, "dice")
    assert faces(state, ctx)[4] == 13
    state["had"] = {"p0": 6, "p1": 0, "p2": 0}  # p0 is 4 above the average of 2
    assert faces(state, ctx) == [28, 23, 17, 10, 29, 9]
    state["dice_at"] = 0  # p1 is below the average: nothing changes
    assert faces(state, ctx)[4] == 13
    state["dice_at"], state["had"] = -1, {"p0": 90, "p1": 0, "p2": 0}
    assert faces(state, ctx)[4] == 50  # never more than this


def test_the_sips_of_the_dice_are_counted():
    state, ctx = new(3, "dice", nokhodi=(2,), seed=3)
    want = {"p0": 0, "p1": 0, "p2": 0}
    for _ in range(60):
        state = go(state, ctx, "p0", "roll")
        if state["face"] <= 4:
            want[state["picked"]] += state["face"]
        elif state["face"] == 6:
            want = {k: v + (k != "p2") for k, v in want.items()}
        assert state["had"] == want
        state = go(state, ctx, "p0", "next")
    assert want["p0"] and want["p1"]


# --- wheel --------------------------------------------------------------------------------


def test_wheel_is_fair_among_everybody():
    state, ctx = new(4, "wheel", bands={1: "child"}, nokhodi=(2,), seed=15)
    n = 8000
    counts = dict.fromkeys(("p0", "p1", "p2", "p3"), 0)
    for _ in range(n):
        counts[E.apply(state, "p0", "roll", {}, ctx)["picked"]] += 1
    for c in counts.values():
        assert abs(c / n - 0.25) < 0.03, counts
    out = E.apply(state, "p0", "roll", {}, ctx)
    assert out["weights"] == state["weights"]  # a fair wheel changes nothing
    assert {w["weight"] for w in E.view(out, frozenset(), ctx)["weights"]} == {100}


def test_one_player_alone_can_use_every_mode():
    for mode in ("chore", "qahvechi", "dice", "wheel"):
        state, ctx = new(1, mode)
        for _ in range(3):
            state = go(go(state, ctx, "p0", "roll"), ctx, "p0", "next")
            assert state["last_picked"] == "p0"


# --- next, finish, history ----------------------------------------------------------------


def test_next_is_for_an_adult_and_clears_the_round():
    state, ctx = rolled(3, "dice", bands={1: "teen", 2: "child"})
    refused("not_allowed", go, state, ctx, "p1", "next")
    refused("not_allowed", go, state, ctx, "p2", "next")
    out = pure(E.apply, state, "p0", "next", {}, at(ctx, T0))
    assert out["phase"] == "ready" and out["picked"] is None and out["face"] is None
    view = E.view(out, frozenset(), ctx)
    assert view["picked_id"] is None and view["sips"] is None and view["card"] is None
    assert len(view["history"]) == 1
    refused("wrong_phase", go, out, ctx, "p0", "next")


def test_history_keeps_the_last_ten():
    state, ctx = new(3, "wheel")
    picks = []
    for _ in range(14):
        state = go(state, ctx, "p0", "roll")
        picks.append(state["picked"])
        state = go(state, ctx, "p0", "next")
    history = E.view(state, frozenset(), ctx)["history"]
    assert [h["player_id"] for h in history] == picks[-10:]
    assert all(h["text"] is None and h["face"] is None for h in history)


def test_finish_ends_the_game_in_every_phase_and_for_any_player():
    for steps, who in ((0, "p0"), (1, "p1"), (1, "p2")):
        state, ctx = new(3, "wheel", bands={2: "child"})
        if steps:
            state = go(state, ctx, "p0", "roll")
        out = pure(E.apply, state, who, "finish", {}, at(ctx, T0))
        assert E.finished(out) and E.deadline(out) is None
        assert E.view(out, frozenset(), ctx)["phase"] == "finished"
        for typ in TYPES:
            refused("wrong_phase", go, out, ctx, "p0", typ, {"agree": True})
        refused("wrong_phase", E.join, out, Player("p9", "adult", False, None), ctx)
    refused("not_allowed", go, state, ctx, "ghost", "finish")


# --- leave and join -----------------------------------------------------------------------


def test_join_adds_a_player_with_the_start_weight_in_every_phase():
    for steps in range(2):
        state, ctx = new(3, "chore")
        if steps:
            state = go(state, ctx, "p0", "roll")
        out = pure(E.join, state, Player("p9", "adult", False, None), at(ctx, T0))
        jsonable(out)
        assert out["weights"]["p9"] == 100 and E.scores(out)["p9"] == 0
        assert out["phase"] == state["phase"] and out["picked"] == state["picked"]
        assert "p9" in {w["player_id"] for w in E.view(out, frozenset(), ctx)["weights"]}
        assert E.join(out, Player("p9", "adult", False, None), ctx) == out
        go(out, ctx, "p9", "roll" if steps == 0 else "next")  # and can play at once


def test_a_new_player_can_be_picked_and_a_new_child_cannot_in_chore():
    state, ctx = new(1, "chore")
    state = E.join(state, Player("a", "adult", False, None), ctx)
    state = E.join(state, Player("k", "child", False, None), ctx)
    seen = set()
    for _ in range(60):
        state = go(state, ctx, "p0", "roll")
        seen.add(state["picked"])
        state = go(state, ctx, "p0", "next")
    assert seen == {"p0", "a"}


def test_a_dependent_cannot_join_without_family_cards():
    state, ctx = rolled(2, "chore")
    kid = Player("k", "child", False, None)
    state["card"]["level"] = "friends"
    E.join(state, kid, ctx)  # a friends card on the table does not matter
    friends_only = make_items(family=0, friends=2)
    state, ctx = new(2, "chore", items=friends_only)
    refused("not_allowed", E.join, state, kid, make_ctx(friends_only))
    E.join(state, Player("a", "adult", False, None), make_ctx(friends_only))
    wheel, wctx = new(2, "wheel", items=[])
    E.join(wheel, kid, wctx)  # no cards in this mode


def test_leave_marks_the_player_and_the_picked_one_can_leave():
    state, ctx = rolled(3, "qahvechi")
    picked = state["picked"]
    out = pure(E.leave, state, picked, at(ctx, T0))
    assert out["picked"] == picked and out["phase"] == "shown"
    refused("not_allowed", go, out, ctx, picked, "rate", {"agree": True})
    other = [p for p in ("p0", "p1", "p2") if p != picked][0]
    go(out, ctx, other, "rate", {"agree": True})
    assert E.leave(out, picked, ctx) == out and E.leave(out, "ghost", ctx) == out
    nxt = go(out, ctx, other, "next")
    assert nxt["phase"] == "ready"
    # The one who left is not picked any more.
    for _ in range(40):
        nxt = go(go(nxt, ctx, other, "roll"), ctx, other, "next")
        assert nxt["last_picked"] != picked


def test_a_rating_of_a_player_who_left_no_longer_counts():
    state, ctx = rolled(4, "chore")
    picked = state["picked"]
    voters = [p for p in ("p0", "p1", "p2", "p3") if p != picked]
    state = go(state, ctx, voters[0], "rate", {"agree": True})
    state = go(state, ctx, voters[1], "rate", {"agree": False})
    out = E.leave(state, voters[0], ctx)
    assert E.view(out, frozenset(), ctx)["ratings"] == {"yes": 0, "no": 1, "mine": {}}


def test_the_game_finishes_when_nobody_is_left():
    state, ctx = new(2, "wheel")
    state = E.leave(state, "p0", ctx)
    assert not E.finished(state)
    state = go(state, ctx, "p1", "roll")
    state = E.leave(state, "p1", ctx)
    assert E.finished(state)
    refused("wrong_phase", E.join, state, Player("p5", "adult", False, None), ctx)


def test_a_player_who_left_can_join_again_with_the_score():
    state, ctx = rolled(3, "qahvechi")
    picked = state["picked"]
    voters = [p for p in ("p0", "p1", "p2") if p != picked]
    state = go(state, ctx, voters[0], "rate", {"agree": True})
    state = E.leave(state, picked, ctx)
    state = E.join(state, Player(picked, "adult", False, None), ctx)
    assert not [p for p in state["players"] if p["id"] == picked][0]["left"]
    assert E.scores(state)[picked] == 1 and state["weights"][picked] == 100


# --- the turn: one rotating cursor for every mode ------------------------------------------


@pytest.mark.parametrize("mode", ["chore", "qahvechi", "dice", "wheel"])
def test_roll_and_next_are_for_the_turn_owner_or_the_host_in_every_mode(mode):
    state, ctx = new(3, mode)
    assert E.view(state, frozenset(), ctx)["turn_id"] == "p0"
    for pid in ("p1", "p2"):
        refused("not_allowed", go, state, ctx, pid, "roll", None, T0, False)
    shown = go(state, ctx, "p0", "roll", host=False)  # the owner
    assert shown["phase"] == "shown" and shown["dice_at"] == 0
    # While the result shows, the turn is still the one of who rolled.
    assert E.view(shown, frozenset(), ctx)["turn_id"] == "p0"
    for pid in ("p1", "p2"):
        refused("not_allowed", go, shown, ctx, pid, "next", None, T0, False)
    ready = go(shown, ctx, "p0", "next", host=False)
    assert ready["phase"] == "ready" and E.view(ready, frozenset(), ctx)["turn_id"] == "p1"
    refused("not_allowed", go, ready, ctx, "p0", "roll", None, T0, False)
    refused("not_allowed", go, ready, ctx, "p2", "roll", None, T0, False)
    # The phone of the host rolls and goes on for the owner of the turn, and the cursor moves.
    again = go(ready, ctx, "p2", "roll", host=True)
    assert again["dice_at"] == 1
    assert go(again, ctx, "p2", "next", host=True)["phase"] == "ready"
    # Rotation goes round.
    cursor = ready
    seen = []
    for _ in range(4):
        seen.append(E.view(cursor, frozenset(), ctx)["turn_id"])
        owner = seen[-1]
        cursor = go(go(cursor, ctx, owner, "roll", host=False), ctx, owner, "next", host=False)
    assert seen == ["p1", "p2", "p0", "p1"]


def test_the_turn_skips_who_cannot_be_picked_and_a_left_owner_frees_next():
    state, ctx = new(4, "qahvechi", bands={1: "child", 2: "teen"})
    assert E.view(state, frozenset(), ctx)["turn_id"] == "p0"
    state = go(go(state, ctx, "p0", "roll", host=False), ctx, "p0", "next", host=False)
    assert E.view(state, frozenset(), ctx)["turn_id"] == "p3"  # only adults take a turn
    shown = go(state, ctx, "p3", "roll", host=False)
    gone = E.leave(shown, "p3", at(ctx, T0))
    assert E.view(gone, frozenset(), ctx)["turn_id"] is None
    assert go(gone, ctx, "p0", "next", host=False)["phase"] == "ready"
    finished = go(state, ctx, "p0", "finish")
    assert E.view(finished, frozenset(), ctx)["turn_id"] is None


def test_dice_keeps_next_id_beside_turn_id():
    state, ctx = new(3, "dice")
    view = E.view(state, frozenset(), ctx)
    assert view["next_id"] == view["turn_id"] == "p0"
    shown = go(state, ctx, "p0", "roll", host=False)
    view = E.view(shown, frozenset(), ctx)
    assert view["turn_id"] == "p0" and view["next_id"] == "p1"
    assert "next_id" not in E.view(new(3, "wheel")[0], frozenset(), ctx)


# --- no leak, purity ----------------------------------------------------------------------


def test_the_view_has_only_public_fields():
    state, ctx = rolled(3, "chore")
    keys = {"phase", "mode", "card", "weights", "picked_id", "face", "sips", "ratings", "history"}
    keys |= {"progress", "results", "awards", "turn_id"}
    for mine in viewers(["p0", "p1", "p2"]):
        view = E.view(state, mine, ctx)
        assert set(view) == keys
        assert set(view["card"]) == {"id", "text"}
        text = dump(view)
        assert "level" not in text and "before" not in text and "used" not in text


def test_nothing_changes_its_input_and_state_is_json():
    for mode in ("chore", "qahvechi", "dice", "wheel"):
        state, ctx = new(4, mode)
        moves = [("p0", "roll", {}), ("p1", "rate", {"agree": True}), ("p0", "next", {})]
        if mode == "chore":
            moves.insert(1, ("p0", "swap", {}))
        now = T0
        for pid, typ, data in moves:
            now += 10
            try:
                nxt = pure(E.apply, state, pid, typ, data, at(ctx, now))
            except GameError:  # e.g. the picked player may not rate
                continue
            state = nxt
            jsonable(state)
            pure(E.view, state, frozenset({pid}), at(ctx, now))
            pure(E.tick, state, at(ctx, now))
            pure(E.leave, state, "p3", at(ctx, now))
            pure(E.join, state, Player("zz", "adult", False, None), at(ctx, now))


# --- random play --------------------------------------------------------------------------


def finish(state, items, seed):
    rng = make_rng(seed)
    ctx = Ctx(10**9, rng, items)
    who = next((p["id"] for p in state["players"] if not p["left"]), None)
    if who is None or E.finished(state):
        return state
    return E.apply(state, who, "finish", {}, ctx)


@pytest.mark.parametrize("batch", range(6))
def test_random_games_only_raise_game_errors_and_can_finish(batch):
    for k in range(50):
        seed = batch * 50 + k
        rng = make_rng(seed)
        n = rng.randint(1, 6)
        bands = {i: rng.choice(["adult", "adult", "teen", "child", "small"]) for i in range(n)}
        nokhodi = tuple(i for i in range(n) if rng.random() < 0.25)
        mode = ("chore", "qahvechi", "dice", "wheel")[seed % 4]
        items = ITEMS if seed % 5 else make_items(family=1, friends=1)
        ctx = make_ctx(items, T0, seed)
        state = E.start(make_players(n, bands, nokhodi), E.options({"mode": mode}), ctx)
        ids = [f"p{i}" for i in range(n)] + ["j0", "j1"]
        joiners = [Player("j0", "adult", False, None), Player("j1", "child", False, None)]
        state, _ = random_play(E, state, items, ids, TYPES, seed, joiners=joiners)
        state = finish(state, items, seed)
        assert E.finished(state) or not [p for p in state["players"] if not p["left"]]
        assert all(v >= 0 for v in E.scores(state).values())
