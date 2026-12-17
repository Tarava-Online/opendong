"""Pantomime: two teams, one word per turn (contract/games.md, 4.1)."""

import copy
from collections.abc import Sequence

from app.games.engine import DIFFICULTIES, Ctx, GameError, Player
from app.games.engines.common import (
    active,
    allowed_items,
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
    progress,
    require_player,
    snap,
    start_rows,
    tally,
    time_ms,
    vote_view,
    zero_stats,
)

RESULT_MS = 10_000
VOTE_MS = 15_000
BALANCES = ("random", "keep")
# How often a turn gets a word of each difficulty. Children keep the fixed order of their band.
MIX = {"adult": {2: 35, 3: 40, 4: 25}, "teen": {2: 60, 3: 40}}
# What each level means for a band: a child gets the same points for an easier word.
LEVELS = {
    "adult": {"easy": 2, "medium": 3, "hard": 4},
    "teen": {"easy": 2, "medium": 3, "hard": 4},
    "child": {"easy": 1, "medium": 2, "hard": 3},
    "small": {"easy": 1, "medium": 2},
}
POINTS = {"easy": 10, "medium": 20, "hard": 30}
OBJECTION_COST = 10
COUNTERS = ("guessed", "failed", "swapped", "easy", "medium", "hard")
ACTIONS = ("begin", "skip", "correct", "foul", "object", "vote")


def _order(band: str, rng) -> tuple[int, ...] | None:
    """The difficulties to try for one word, a mix for adults and teens."""
    if band not in MIX:
        return None
    mix = MIX[band]
    first = rng.choices(list(mix), weights=list(mix.values()))[0]
    return (first, *(d for d in DIFFICULTIES[band] if d != first))


def _level_of(band: str, difficulty: int) -> str:
    """The level of a drawn word: the nearest one of the band."""
    levels = LEVELS[band]
    return min(levels, key=lambda name: abs(levels[name] - difficulty))


def _choices(s: dict, actor: dict, items: Sequence) -> list[dict]:
    """What the actor may pick: categories with their levels, without the last pick of the team."""
    family = actor["band"] != "adult"
    found: dict[str, set[int]] = {}
    for i in allowed_items(items, family):
        if i.category:
            found.setdefault(i.category, set()).add(i.difficulty)
    last = s["picked"][s["team"]]
    out = []
    for category, difficulties in found.items():
        levels = [
            name
            for name, d in LEVELS[actor["band"]].items()
            if d in difficulties and [category, name] != last
        ]
        if levels:
            out.append({"category": category, "levels": levels})
    return out


def _alive(s: dict) -> bool:
    """Enough players, and somebody in each team."""
    if len(active(s)) < Pantomime.min_players:
        return False
    return all(any(not find(s, i)["left"] for i in team) for team in s["teams"])


def _split(rows: list[dict], balance: str, rng) -> list[list[str]]:
    teams: list[list[str]] = [[], []]
    if balance == "keep":
        for r in rows:
            if r["team"] is not None:
                teams[r["team"]].append(r["id"])
        rest = [r["id"] for r in rows if r["team"] is None]
        rng.shuffle(rest)
        for pid in rest:
            if len(teams[0]) == len(teams[1]):
                teams[rng.randrange(2)].append(pid)
            else:
                teams[0 if len(teams[0]) < len(teams[1]) else 1].append(pid)
    else:
        ids = [r["id"] for r in rows]
        rng.shuffle(ids)
        half = len(ids) // 2
        first = half + (len(ids) % 2) * rng.randrange(2)
        teams = [ids[:first], ids[first:]]
    return teams


def _add(s: dict, team: int, delta: int) -> None:
    s["scores"][team] = max(0, s["scores"][team] + delta)


def _finish(s: dict) -> None:
    s["phase"] = "finished"
    s["deadline"] = None
    s["objection"] = None
    s["votes"] = {}


def _next_actor(s: dict) -> bool:
    members = s["teams"][s["team"]]
    start = s["pointer"][s["team"]]
    for k in range(len(members)):
        idx = (start + k) % len(members)
        if not find(s, members[idx])["left"]:
            s["pointer"][s["team"]] = (idx + 1) % len(members)
            s["actor_id"] = members[idx]
            return True
    return False


def _begin_turn(s: dict) -> None:
    if s["turn"] >= 2 * s["rounds"] or not _alive(s):
        _finish(s)
        return
    s["team"] = s["turn"] % 2
    if s["team"] == 0:
        s["objections_left"] = [1, 1]
    s.update(
        phase="ready", word=None, pick=None, skipped=False, deadline=None, objection=None, votes={}
    )
    if not _next_actor(s):
        _finish(s)


def _give_word(s: dict, actor: dict, ctx: Ctx, avoid: str | None = None) -> None:
    """A word for the pick of the actor, or any word when nothing was picked."""
    band, pick = actor["band"], s["pick"]
    items, order = ctx.items, _order(band, ctx.rng)
    if pick is not None:
        wanted = LEVELS[band][pick[1]]
        items = [i for i in items if i.category == pick[0] and i.difficulty == wanted]
        order = (wanted,)
    item, s["used"] = draw(
        items, s["used"], band, band != "adult", ctx.rng, avoid=avoid, order=order
    )
    level = pick[1] if pick is not None else _level_of(band, item.difficulty)
    s["word"] = {**snap(item), "points": POINTS[level], "tier": level}
    s["picked"][s["team"]] = [item.category, level]


def _book(s: dict, last: dict, outcome: str, sign: int) -> None:
    """Counts (sign 1) or takes back (sign -1) a turn in the stats of its actor."""
    stats = s["stats"][last["actor_id"]]
    if outcome == "correct":
        stats["guessed"] += sign
        stats[s["last_tier"]] += sign
    elif outcome in ("foul", "timeout"):
        stats["failed"] += sign


def _end_turn(s: dict, outcome: str, at: int) -> None:
    s["last"] = {
        "team": s["team"],
        "actor_id": s["actor_id"],
        "word": s["word"]["text"],
        "points": s["word"]["points"],
        "outcome": outcome,
    }
    s["last_tier"] = s["word"]["tier"]  # easy, medium or hard; only for the stats
    _book(s, s["last"], outcome, 1)
    if outcome == "correct":
        _add(s, s["team"], s["word"]["points"])
    s.update(phase="result", deadline=at + RESULT_MS, done=s["done"] + 1, objection=None, votes={})


def _voters(s: dict) -> list[str]:
    return [p["id"] for p in active(s) if p["id"] != s["actor_id"]]


def _resolve_vote(s: dict) -> None:
    yes, no = tally(s["votes"], _voters(s))
    ob, last = s["objection"], s["last"]
    before = last["outcome"]
    if yes > no:
        last["outcome"] = "foul" if ob["from"] == "correct" else "correct"
        _add(s, last["team"], -last["points"] if ob["from"] == "correct" else last["points"])
    elif yes < no:
        if not ob["nokhodi"]:
            _add(s, ob["team"], -OBJECTION_COST)
    else:
        last["outcome"] = "cancelled"
        if ob["from"] == "correct":
            _add(s, last["team"], -last["points"])
    _book(s, last, before, -1)  # the stats follow the final outcome of the turn
    _book(s, last, last["outcome"], 1)
    s["turn"] += 1
    _begin_turn(s)


def _deadline(s: dict) -> int | None:
    return s["deadline"] if s["phase"] in ("acting", "result", "vote") else None


def _progress(s: dict) -> dict:
    total, finished = 2 * s["rounds"], s["phase"] == "finished"
    return progress(
        min(s["turn"] // 2 + 1, s["rounds"]),
        s["rounds"],
        s["done"],
        0 if finished else max(0, total - s["done"]),
        _deadline(s),
    )


def _results(s: dict, scores: dict[str, int]) -> list[dict]:
    def parts(own: dict[str, int]) -> list[dict]:
        return [part(level, own[level], own[level] * POINTS[level]) for level in POINTS]

    return build_results(s["players"], scores, s["stats"], parts)


class Pantomime:
    game = "pantomime"
    levels = ("family", "friends")
    min_players = 4
    max_players = 20
    teams = True
    late_join = False

    def options(self, raw: dict) -> dict:
        raw = check_keys(raw, ("rounds", "seconds", "balance"))
        balance = raw.get("balance", "keep")
        if balance not in BALANCES:
            raise GameError("invalid_action")
        return {
            "rounds": int_option(raw, "rounds", 1, 5, 2),
            "seconds": int_option(raw, "seconds", 30, 180, 60),
            "balance": balance,
        }

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict:
        opts = self.options(options)
        rows = start_rows(players, self.min_players, self.max_players)
        teams = _split(rows, opts["balance"], ctx.rng)
        if min(len(t) for t in teams) < 2:
            raise GameError("not_enough_players")
        for r in rows:
            r["team"] = 0 if r["id"] in teams[0] else 1
        ensure_pool(ctx.items, any(r["band"] != "adult" for r in rows))
        s = {
            "game": self.game,
            "phase": "ready",
            "players": rows,
            "rounds": opts["rounds"],
            "seconds": opts["seconds"],
            "teams": teams,
            "pointer": [0, 0],
            "turn": 0,
            "team": 0,
            "actor_id": None,
            "word": None,
            "pick": None,
            "picked": [None, None],
            "skipped": False,
            "deadline": None,
            "scores": [0, 0],
            "stats": {r["id"]: zero_stats(*COUNTERS) for r in rows},
            "done": 0,
            "objections_left": [1, 1],
            "objection": None,
            "votes": {},
            "last": None,
            "last_tier": None,
            "used": [],
        }
        _begin_turn(s)
        return s

    def deadline(self, state: dict) -> int | None:
        return _deadline(state)

    def finished(self, state: dict) -> bool:
        return state["phase"] == "finished"

    def scores(self, state: dict) -> dict[str, int]:
        return {p["id"]: state["scores"][p["team"]] for p in state["players"]}

    def tick(self, state: dict, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        while (dl := self.deadline(s)) is not None and ctx.now >= dl:
            if s["phase"] == "acting":
                _end_turn(s, "timeout", dl)
            elif s["phase"] == "result":
                s["turn"] += 1
                _begin_turn(s)
            else:
                _resolve_vote(s)
        return s

    def join(self, state: dict, player: Player, ctx: Ctx) -> dict:
        raise GameError("wrong_phase")

    def leave(self, state: dict, player_id: str, ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        p = find(s, player_id)
        if p is None or p["left"]:
            return s
        p["left"] = True
        if s["phase"] == "finished":
            return s
        if not _alive(s):
            _finish(s)
        elif s["phase"] == "ready" and player_id == s["actor_id"]:
            if not _next_actor(s):
                _finish(s)
        elif s["phase"] == "acting" and player_id == s["actor_id"]:
            _end_turn(s, "cancelled", ctx.now)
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
        actor = find(s, s["actor_id"]) if s["actor_id"] else None
        if type == "begin":
            if phase != "ready":
                raise GameError("wrong_phase")
            if player_id != s["actor_id"]:
                raise GameError("not_allowed")
            category, level = data.get("category"), data.get("level")
            if category is not None or level is not None:
                offered = _choices(s, actor, ctx.items)
                if not any(c["category"] == category and level in c["levels"] for c in offered):
                    raise GameError("invalid_action")
                s["pick"] = [category, level]
            _give_word(s, actor, ctx)
            s["phase"] = "acting"
            s["deadline"] = ctx.now + time_ms(s["seconds"], [actor])
        elif type == "skip":
            if phase != "acting":
                raise GameError("wrong_phase")
            if player_id != s["actor_id"]:
                raise GameError("not_allowed")
            if s["skipped"]:
                raise GameError("wrong_phase")
            _give_word(s, actor, ctx, avoid=s["word"]["id"])
            s["skipped"] = True
            s["stats"][player_id]["swapped"] += 1
        elif type in ("correct", "foul"):
            if phase != "acting":
                raise GameError("wrong_phase")
            if p["team"] == s["team"]:
                raise GameError("not_allowed")
            _end_turn(s, type, ctx.now)
        elif type == "object":
            self._object(s, p, phase, ctx)
        else:
            self._vote(s, p, phase, data, ctx)
        return s

    def _object(self, s: dict, p: dict, phase: str, ctx: Ctx) -> None:
        if phase != "result":
            raise GameError("wrong_phase")
        last = s["last"]
        if last["outcome"] not in ("correct", "foul"):
            raise GameError("wrong_phase")
        # The team that lost the point: the judges after `correct`, the actors after `foul`.
        team = 1 - last["team"] if last["outcome"] == "correct" else last["team"]
        if p["team"] != team:
            raise GameError("not_allowed")
        if s["objections_left"][team] < 1:
            raise GameError("wrong_phase")
        s["objections_left"][team] -= 1
        s["objection"] = {
            "team": team,
            "player_id": p["id"],
            "nokhodi": p["nokhodi"],
            "from": last["outcome"],
        }
        s["phase"] = "vote"
        s["deadline"] = ctx.now + VOTE_MS
        s["votes"] = {}

    def _vote(self, s: dict, p: dict, phase: str, data: dict, ctx: Ctx) -> None:
        if phase != "vote":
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
        phase = s["phase"]
        secret = None
        if phase == "acting" and s["actor_id"] in mine:
            secret = {
                "player_id": s["actor_id"],
                "text": s["word"]["text"],
                "category": s["word"]["category"],
            }
        choices = None
        if phase == "ready" and s["actor_id"] in mine:
            choices = _choices(s, find(s, s["actor_id"]), ctx.items)
        playing = s["word"] if phase in ("acting", "result", "vote") else None
        vote = vote_view(s["votes"], _voters(s), mine) if phase == "vote" else None
        objection = None
        if s["objection"] is not None:
            ob = s["objection"]
            objection = {"team": ob["team"], "player_id": ob["player_id"], "from": ob["from"]}
        return {
            "phase": phase,
            "round": min(s["turn"] // 2 + 1, s["rounds"]),
            "rounds": s["rounds"],
            "team": None if phase == "finished" else s["team"],
            "actor_id": None if phase == "finished" else s["actor_id"],
            "choices": choices,
            "category": playing["category"] if playing else None,
            "points": playing["points"] if playing else None,
            "secret": secret,
            "team_scores": list(s["scores"]),
            "words_done": s["done"],
            "word": s["word"]["text"] if phase in ("result", "vote") else None,
            "objection": objection,
            "objections_left": list(s["objections_left"]),
            "vote": vote,
            "last": copy.deepcopy(s["last"]),
            "progress": _progress(s),
            "results": _results(s, self.scores(s)) if phase == "finished" else None,
            "awards": award(s["stats"], "guessed", "best_actor") if phase == "finished" else None,
        }
