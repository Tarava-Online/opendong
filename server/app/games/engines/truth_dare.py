"""Truth or dare: cards, one player at a time (contract/games.md, 4.2)."""

import copy
from collections.abc import Sequence

from app.games.engine import Ctx, GameError, Player
from app.games.engines.common import (
    active,
    add_score,
    check_keys,
    draw,
    ensure_pool,
    find,
    int_option,
    need_bool,
    need_data,
    player_row,
    require_player,
    snap,
    start_rows,
    tally,
    vote_view,
)

VOTE_MS = 20_000
PASSES = 2
KINDS = ("truth", "dare")
OTHER = "{b}"  # the app puts the name of another player here
# Adults and teens skip the cards for children while there are others. The sharper cards (4) come in
# the second half of the game.
ORDERS = {"adult": ((3, 4, 2, 1), (4, 3, 2, 1)), "teen": ((3, 2, 1), (3, 2, 1))}
ACTIONS = ("choose", "done", "pass", "vote", "next")


def _voters(s: dict) -> list[str]:
    return [p["id"] for p in active(s) if p["id"] != s["current"]]


def _others(s: dict, level: str) -> list[str]:
    """Who can be named on a card of this level: only adults on a card for friends."""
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


def _next_turn(s: dict) -> None:
    """Hand over to the next player who is still here, or finish."""
    if s["cards_left"] <= 0 or len(active(s)) < TruthDare.min_players:
        _finish(s)
        return
    ids = [p["id"] for p in s["players"]]
    start = ids.index(s["current"]) if s["current"] in ids else -1
    for k in range(1, len(ids) + 1):
        pid = ids[(start + k) % len(ids)]
        if not find(s, pid)["left"]:
            s.update(current=pid, phase="choose", card=None, deadline=None, votes={})
            return
    _finish(s)


def _resolve_vote(s: dict) -> None:
    yes, no = tally(s["votes"], _voters(s))
    if yes >= no:  # half or more agree, or nobody voted
        add_score(s["scores"], s["current"], 1)
    _next_turn(s)


class TruthDare:
    game = "truth_dare"
    levels = ("family", "friends")
    min_players = 2
    max_players = 20
    teams = False
    late_join = True

    def options(self, raw: dict) -> dict:
        raw = check_keys(raw, ("cards",))
        return {"cards": int_option(raw, "cards", 5, 60, 20)}

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict:
        opts = self.options(options)
        rows = start_rows(players, self.min_players, self.max_players)
        ensure_pool(ctx.items, any(r["band"] != "adult" for r in rows), KINDS)
        return {
            "game": self.game,
            "phase": "choose",
            "players": rows,
            "current": rows[ctx.rng.randrange(len(rows))]["id"],
            "cards": opts["cards"],
            "cards_left": opts["cards"],
            "card": None,
            "deadline": None,
            "votes": {},
            "scores": {r["id"]: 0 for r in rows},
            "passes": {r["id"]: PASSES for r in rows},
            "used": [],
        }

    def deadline(self, state: dict) -> int | None:
        return state["deadline"] if state["phase"] == "vote" else None

    def finished(self, state: dict) -> bool:
        return state["phase"] == "finished"

    def scores(self, state: dict) -> dict[str, int]:
        return {p["id"]: state["scores"].get(p["id"], 0) for p in state["players"]}

    def tick(self, state: dict, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        if s["phase"] == "vote" and ctx.now >= s["deadline"]:
            _resolve_vote(s)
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
            s["passes"][row["id"]] = PASSES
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
            _next_turn(s)
        elif s["phase"] == "vote" and all(v in s["votes"] for v in _voters(s)):
            _resolve_vote(s)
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
            _next_turn(s)
        elif type == "vote":
            self._vote(s, p, data)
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
            s["phase"] = "card"
        elif type == "done":
            s.update(phase="vote", deadline=ctx.now + VOTE_MS, votes={})
        else:  # pass
            if s["passes"][player_id] > 0:
                s["passes"][player_id] -= 1
            elif not p["nokhodi"]:
                add_score(s["scores"], player_id, -1)
            _next_turn(s)
        return s

    def _vote(self, s: dict, p: dict, data: dict) -> None:
        if s["phase"] != "vote":
            raise GameError("wrong_phase")
        if p["id"] not in _voters(s):
            raise GameError("not_allowed")
        agree = need_bool(data, "agree")
        if p["id"] in s["votes"]:
            raise GameError("wrong_phase")
        s["votes"][p["id"]] = agree
        if all(v in s["votes"] for v in _voters(s)):
            _resolve_vote(s)

    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        card = None
        if s["card"] is not None:
            card = {k: s["card"][k] for k in ("id", "kind", "text")}
            card["other_id"] = s["card"]["other"]
        cur = s["current"]
        return {
            "phase": s["phase"],
            "player_id": cur,
            "card": card,
            "cards_left": s["cards_left"],
            "passes_left": s["passes"].get(cur, 0) if cur else 0,
            "vote": vote_view(s["votes"], _voters(s), mine) if s["phase"] == "vote" else None,
        }
