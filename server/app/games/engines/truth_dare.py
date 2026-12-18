"""Truth or dare: cards, one player at a time (contract/games.md, 4.2)."""

import copy
from collections.abc import Sequence

from app.games.engine import FREE_SKIP_LEVELS, Ctx, GameError, Player
from app.games.engines.common import (
    active,
    add_score,
    award,
    build_results,
    check_keys,
    draw,
    ensure_pool,
    find,
    int_option,
    need_bool,
    need_data,
    part,
    player_row,
    progress,
    require_player,
    snap,
    start_rows,
    tally,
    vote_view,
    zero_stats,
)

VOTE_MS = 20_000
HOLD_MS = 300_000  # a dare may be put on hold once per turn, for five minutes
PASSES = 2
KINDS = ("truth", "dare")
TURN_SECONDS = (0, 30, 60, 90)
COUNTERS = ("truths", "dares", "passes", "not_done", "timed_out", "votes_against")
OTHER = "{b}"  # the app puts the name of another player here
# Adults and teens skip the cards for children while there are others. The sharper cards (4) come in
# the second half of the game.
ORDERS = {"adult": ((3, 4, 2, 1), (4, 3, 2, 1)), "teen": ((3, 2, 1), (3, 2, 1))}
ACTIONS = ("choose", "done", "pass", "vote", "next", "hold", "resume")
# The rules the app shows before a room of the level starts.
LEVEL_RULES = {
    "ruthless": [
        "استوری‌ها نباید زودتر از زمان تعیین‌شده پاک بشن.",
        "نباید اعلام کنی که در حال بازی جرئت یا حقیقت هستی.",
        "جرئت‌ها باید با رضایت بازیکن، بدون آسیب و متناسب با توان بدنی انجام بشن.",
    ]
}


def _voters(s: dict) -> list[str]:
    return [p["id"] for p in active(s) if p["id"] != s["current"]]


def _others(s: dict, level: str) -> list[str]:
    """Who can be named on a card of this level: only adults on a card above `family`."""
    return [
        p["id"]
        for p in active(s)
        if p["id"] != s["current"] and (level == "family" or p["band"] == "adult")
    ]


def _deal(s: dict, p: dict, kind: str, ctx: Ctx) -> None:
    """A card for the player, with another player for its name."""
    items = [i for i in ctx.items if OTHER not in i.text or _others(s, i.level)]
    late = s["cards_left"] * 2 <= s["cards"]
    order = ORDERS[p["band"]][late] if p["band"] in ORDERS else None
    family = p["band"] != "adult"
    item, s["used"] = draw(items, s["used"], p["band"], family, ctx.rng, kind=kind, order=order)
    other = ctx.rng.choice(_others(s, item.level)) if OTHER in item.text else None
    s["card"] = {**snap(item), "other": other}


def _finish(s: dict) -> None:
    s.update(phase="finished", deadline=None, votes={}, card=None, current=None)


def _limit(s: dict, now: int) -> int | None:
    """The deadline of a turn phase that starts now, or None without a timer."""
    return now + s["turn_seconds"] * 1000 if s["turn_seconds"] else None


def _no_hold(used: bool = False) -> dict:
    return {"until": None, "remaining": None, "used": used}


def _hold(s: dict) -> dict:
    """The hold of the turn; a room saved before holds existed has none (not used)."""
    return s.get("hold") or _no_hold()


def _end_hold(s: dict, now: int) -> None:
    """The hold is over: the turn timer goes on with the time that was left (None: no timer)."""
    remaining = _hold(s)["remaining"]
    s["deadline"] = None if remaining is None else now + remaining
    s["hold"] = _no_hold(True)


def _next_turn(s: dict, now: int) -> None:
    """Hand over to the next player who is still here, or finish."""
    if s["cards_left"] <= 0 or len(active(s)) < TruthDare.min_players:
        _finish(s)
        return
    ids = [p["id"] for p in s["players"]]
    start = ids.index(s["current"]) if s["current"] in ids else -1
    for k in range(1, len(ids) + 1):
        pid = ids[(start + k) % len(ids)]
        if not find(s, pid)["left"]:
            s.update(current=pid, phase="choose", card=None, deadline=_limit(s, now), votes={})
            s["hold"] = _no_hold()
            return
    _finish(s)


def _resolve_vote(s: dict, now: int) -> None:
    yes, no = tally(s["votes"], _voters(s))
    stats = s["stats"][s["current"]]
    stats["votes_against"] += no
    if yes >= no:  # half or more agree, or nobody voted
        kind = s["card"]["kind"]
        add_score(s["scores"], s["current"], s[f"{kind}_points"])
        stats["truths" if kind == "truth" else "dares"] += 1
    else:
        stats["not_done"] += 1
    _next_turn(s, now)


def _time_out(s: dict, now: int) -> None:
    """The player did not choose or did not finish in time: the turn is lost, no pass is used."""
    s["stats"][s["current"]]["timed_out"] += 1
    if s["phase"] == "choose":  # no card was dealt, but the turn counts
        s["cards_left"] -= 1
    _next_turn(s, now)


def _progress(s: dict) -> dict:
    total, per_round = s["cards"], s["per_round"]
    rounds = -(-total // per_round)
    if s["phase"] == "finished":
        return progress(rounds, rounds, total - s["cards_left"], 0, None)
    busy = 1 if s["phase"] in ("card", "vote") else 0  # the turn of the card is not done yet
    done = total - s["cards_left"] - busy
    return progress(
        min(rounds, done // per_round + 1), rounds, done, s["cards_left"] + busy, s["deadline"]
    )


def _results(s: dict) -> list[dict]:
    def parts(own: dict[str, int]) -> list[dict]:
        return [
            part("truths", own["truths"], own["truths"] * s["truth_points"]),
            part("dares", own["dares"], own["dares"] * s["dare_points"]),
            part("passes", own["passes"], 0),
            part("not_done", own["not_done"], 0),
        ]

    return build_results(s["players"], s["scores"], s["stats"], parts)


def _awards(s: dict) -> list[dict]:
    return [
        *award(s["stats"], "dares", "bravest"),
        *award(s["stats"], "truths", "most_honest"),
        *award(s["stats"], "passes", "most_passes"),
    ]


class TruthDare:
    game = "truth_dare"
    levels = ("family", "friends", "ruthless", "adult")
    level_rules = LEVEL_RULES
    min_players = 2
    max_players = 20
    teams = False
    late_join = True

    def options(self, raw: dict) -> dict:
        raw = check_keys(
            raw, ("cards", "rounds", "turn_seconds", "passes", "truth_points", "dare_points")
        )
        raw = {k: v for k, v in raw.items() if v is not None}  # validated options come back here
        # `rounds` is the new way to set the length; `cards` (a total number of turns) is only
        # for old clients and counts when `rounds` is not given.
        cards = int_option(raw, "cards", 5, 60, 20)
        rounds = None
        if "rounds" in raw or "cards" not in raw:
            rounds, cards = int_option(raw, "rounds", 1, 10, 3), None
        seconds = raw.get("turn_seconds", 0)
        if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds not in TURN_SECONDS:
            raise GameError("invalid_action")
        return {
            "rounds": rounds,
            "cards": cards,
            "turn_seconds": seconds,
            "passes": int_option(raw, "passes", 0, 5, PASSES),
            "truth_points": int_option(raw, "truth_points", 1, 5, 1),
            "dare_points": int_option(raw, "dare_points", 1, 5, 2),
        }

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict:
        opts = self.options(options)
        rows = start_rows(players, self.min_players, self.max_players)
        ensure_pool(ctx.items, any(r["band"] != "adult" for r in rows), KINDS)
        total = opts["cards"] if opts["rounds"] is None else opts["rounds"] * len(rows)
        s = {
            "game": self.game,
            "phase": "choose",
            "level": ctx.level,
            "players": rows,
            "per_round": len(rows),
            "current": rows[ctx.rng.randrange(len(rows))]["id"],
            "cards": total,
            "cards_left": total,
            "turn_seconds": opts["turn_seconds"],
            "truth_points": opts["truth_points"],
            "dare_points": opts["dare_points"],
            "passes_start": opts["passes"],
            "free_skip": ctx.level in FREE_SKIP_LEVELS,
            "card": None,
            "deadline": None,
            "hold": _no_hold(),
            "votes": {},
            "scores": {r["id"]: 0 for r in rows},
            "passes": {r["id"]: opts["passes"] for r in rows},
            "stats": {r["id"]: zero_stats(*COUNTERS) for r in rows},
            "used": [],
        }
        s["deadline"] = _limit(s, ctx.now)
        return s

    def deadline(self, state: dict) -> int | None:
        return state["deadline"] if state["phase"] in ("choose", "card", "vote") else None

    def finished(self, state: dict) -> bool:
        return state["phase"] == "finished"

    def scores(self, state: dict) -> dict[str, int]:
        return {p["id"]: state["scores"].get(p["id"], 0) for p in state["players"]}

    def tick(self, state: dict, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        dl = self.deadline(s)
        hold = _hold(s)
        if s["phase"] == "card" and hold["until"] is not None:
            if ctx.now >= hold["until"]:  # the hold ends by itself, the turn is not lost
                # The time left counts from the end of the hold, not from a late tick.
                _end_hold(s, hold["until"])
        elif dl is not None and ctx.now >= dl:
            if s["phase"] == "vote":
                _resolve_vote(s, ctx.now)
            else:
                _time_out(s, ctx.now)
        return s

    def join(self, state: dict, player: Player, ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        if s["phase"] == "finished":
            raise GameError("wrong_phase")
        row = player_row(player)
        old = find(s, player.id)
        if old is not None and not old["left"]:
            return s
        if row["band"] != "adult":
            try:
                ensure_pool(ctx.items, True, KINDS)
            except GameError:
                raise GameError("not_allowed") from None
        if old is None:
            s["players"].append(row)
            s["scores"][row["id"]] = 0
            s["passes"][row["id"]] = s["passes_start"]
            s["stats"][row["id"]] = zero_stats(*COUNTERS)
        else:
            old.update(band=row["band"], nokhodi=row["nokhodi"], team=row["team"], left=False)
        return s

    def leave(self, state: dict, player_id: str, ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        p = find(s, player_id)
        if p is None or p["left"]:
            return s
        p["left"] = True
        if s["phase"] == "finished":
            return s
        if len(active(s)) < self.min_players:
            _finish(s)
        elif player_id == s["current"]:
            _next_turn(s, ctx.now)
        elif s["phase"] == "vote" and all(v in s["votes"] for v in _voters(s)):
            _resolve_vote(s, ctx.now)
        return s

    def apply(self, state: dict, player_id: str, type: str, data: dict, ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        if type not in ACTIONS:
            raise GameError("invalid_action")
        data = need_data(data)
        p = require_player(s, player_id)
        phase = s["phase"]
        if phase == "finished":
            raise GameError("wrong_phase")
        if type == "next":
            # The route lets the host send this; the engine cannot know who the host is.
            _next_turn(s, ctx.now)
        elif type in ("hold", "resume"):
            # The current player or the host: the route checks that, as for `next`.
            self._hold(s, type, ctx)
        elif type == "vote":
            self._vote(s, p, data, ctx)
        elif phase != ("choose" if type == "choose" else "card"):
            raise GameError("wrong_phase")
        elif player_id != s["current"]:
            raise GameError("not_allowed")
        elif type == "choose":
            kind = data.get("kind")
            if kind not in KINDS:
                raise GameError("invalid_action")
            _deal(s, p, kind, ctx)
            s["cards_left"] -= 1
            s.update(phase="card", deadline=_limit(s, ctx.now))
        elif type == "done":
            s.update(phase="vote", deadline=ctx.now + VOTE_MS, votes={})
            s["hold"] = _no_hold(_hold(s)["used"])
        else:  # pass
            s["stats"][player_id]["passes"] += 1
            if not s["free_skip"]:  # at the sharp levels a skip costs nothing
                if s["passes"][player_id] > 0:
                    s["passes"][player_id] -= 1
                elif not p["nokhodi"]:
                    add_score(s["scores"], player_id, -1)
            _next_turn(s, ctx.now)
        return s

    def _hold(self, s: dict, type: str, ctx: Ctx) -> None:
        hold = _hold(s)
        if s["phase"] != "card":
            raise GameError("wrong_phase")
        if type == "resume":
            if hold["until"] is None:
                raise GameError("wrong_phase")
            _end_hold(s, ctx.now)
            return
        if s["card"]["kind"] != "dare":
            raise GameError("wrong_phase")
        if hold["used"]:
            raise GameError("hold_used")
        dl = s["deadline"]
        remaining = None if dl is None else max(0, dl - ctx.now)
        until = ctx.now + HOLD_MS
        s["hold"] = {"until": until, "remaining": remaining, "used": True}
        s["deadline"] = until

    def _vote(self, s: dict, p: dict, data: dict, ctx: Ctx) -> None:
        if s["phase"] != "vote":
            raise GameError("wrong_phase")
        if p["id"] not in _voters(s):
            raise GameError("not_allowed")
        agree = need_bool(data, "agree")
        if p["id"] in s["votes"]:
            raise GameError("wrong_phase")
        s["votes"][p["id"]] = agree
        if all(v in s["votes"] for v in _voters(s)):
            _resolve_vote(s, ctx.now)

    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        card = None
        if s["card"] is not None:
            card = {k: s["card"][k] for k in ("id", "kind", "text")}
            card["other_id"] = s["card"]["other"]
        cur = s["current"]
        done = s["phase"] == "finished"
        hold = _hold(s)
        can_hold = s["phase"] == "card" and s["card"]["kind"] == "dare" and not hold["used"]
        return {
            "phase": s["phase"],
            "player_id": cur,
            "card": card,
            "cards_left": s["cards_left"],
            "passes_left": s["passes"].get(cur, 0) if cur else 0,
            "passes_by_player": {p["id"]: s["passes"].get(p["id"], 0) for p in active(s)},
            "free_skip": s["free_skip"],
            "vote": vote_view(s["votes"], _voters(s), mine) if s["phase"] == "vote" else None,
            "hold": {"until": hold["until"], "used": hold["used"], "can_hold": can_hold},
            "progress": _progress(s),
            "results": _results(s) if done else None,
            "awards": _awards(s) if done else None,
        }
