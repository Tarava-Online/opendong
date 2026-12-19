"""Chance: pickers for chores, coffee, a loaded dice and a wheel (contract/games.md, 4.4)."""

import copy
from collections.abc import Sequence

from app.games.engine import Ctx, GameError, Player
from app.games.engines.common import (
    active,
    add_score,
    build_results,
    check_keys,
    draw,
    ensure_pool,
    find,
    need_bool,
    need_data,
    part,
    player_row,
    progress,
    require_player,
    snap,
    start_rows,
    zero_stats,
)

MODES = ("chore", "qahvechi", "dice", "wheel")
START_WEIGHT = 100
MAX_WEIGHT = 300
GROW = 20
FACE_WEIGHTS = (28, 23, 17, 10, 13, 9)  # faces 1 to 6
# Face 5 ("you choose someone") gets likelier for a driver, and by this much for every sip that a
# player has above the average of the players who roll.
FIVE_PER_SIP = 4
FIVE_FOR_DRIVER = 25
MAX_FIVE = 50
HISTORY = 10
ACTIONS = ("roll", "swap", "rate", "next", "finish")


def _eligible(s: dict) -> list[dict]:
    """Who can be picked. `qahvechi` is for adults only, `chore` also takes teens, `dice` and
    `wheel` take every band. Nokhodi players are never picked in `chore` and `dice`."""
    rows = active(s)
    mode = s["mode"]
    if mode == "chore":
        return [p for p in rows if not p["nokhodi"] and p["band"] in ("adult", "teen")]
    if mode == "dice":
        return [p for p in rows if not p["nokhodi"]]
    if mode == "qahvechi":
        return [p for p in rows if p["band"] == "adult"]
    return rows


def _next_roller(s: dict) -> int | None:
    """The index of the player whose dice come next, or None when nobody can roll."""
    rows = s["players"]
    ok = {p["id"] for p in _eligible(s)}
    for k in range(1, len(rows) + 1):
        idx = (s["dice_at"] + k) % len(rows)
        if rows[idx]["id"] in ok:
            return idx
    return None


def _turn_id(s: dict) -> str | None:
    """Whose turn it is, in every mode: in `ready` the player who rolls next, in `shown` the one
    who rolled (None when that player has left: the turn is then free for anyone)."""
    if s["phase"] == "ready":
        idx = _next_roller(s)
        return None if idx is None else s["players"][idx]["id"]
    if s["phase"] == "shown" and 0 <= s["dice_at"] < len(s["players"]):
        owner = s["players"][s["dice_at"]]
        return None if owner["left"] else owner["id"]
    return None


def _may_turn(s: dict, player_id: str, ctx: Ctx) -> bool:
    """`roll` and `next` are for the player whose turn it is, or for the phone of the host."""
    if ctx.host:
        return True
    if s["phase"] == "shown" and _turn_id(s) is None:
        return True  # the player who rolled has left
    return _turn_id(s) == player_id


def _face_weights(s: dict, player: dict) -> list[int]:
    """The six weights for this player."""
    had = [s["had"].get(p["id"], 0) for p in _eligible(s)]
    above = max(0, s["had"].get(player["id"], 0) * len(had) - sum(had))
    five = FACE_WEIGHTS[4] + FIVE_PER_SIP * above // max(1, len(had))
    if player["driver"]:
        five += FIVE_FOR_DRIVER
    return [*FACE_WEIGHTS[:4], min(MAX_FIVE, five), FACE_WEIGHTS[5]]


def _pick_weighted(s: dict, ctx: Ctx, exclude: set[str]) -> str:
    ids = [p["id"] for p in _eligible(s) if p["id"] not in exclude]
    if not ids:
        raise GameError("not_enough_players")
    return ctx.rng.choices(ids, weights=[s["weights"][i] for i in ids])[0]


def _update_weights(s: dict, picked: str) -> None:
    """The picked one drops to a third, everybody else grows."""
    for i, w in s["weights"].items():
        s["weights"][i] = max(1, w // 3) if i == picked else min(MAX_WEIGHT, w + GROW)


def _counters(mode: str) -> tuple[str, ...]:
    """The stats of a player in a room of this mode: picks per mode, and what only the mode has."""
    extra = {"chore": ("swaps",), "qahvechi": ("agrees",), "dice": ("sips",)}.get(mode, ())
    return ("rolls", f"picks_{mode}", *extra)


def _results(s: dict) -> list[dict]:
    mode = s["mode"]

    def parts(own: dict[str, int]) -> list[dict]:
        out = [part(f"picks_{mode}", own[f"picks_{mode}"], 0)]
        if mode == "qahvechi":
            out.append(part("agrees", own["agrees"], own["agrees"]))
        if mode == "dice":
            out.append(part("sips", own["sips"], 0))
        return out

    return build_results(s["players"], s["scores"], s["stats"], parts)


def _remember(s: dict, player_id: str, face: int | None, replace: bool = False) -> None:
    entry = {"player_id": player_id, "text": s["card"]["text"] if s["card"] else None, "face": face}
    if replace:
        s["history"][-1] = entry
    else:
        s["history"] = [*s["history"], entry][-HISTORY:]


class Chance:
    game = "chance"
    levels = ("family", "friends")
    min_players = 1
    max_players = 30
    teams = False
    late_join = True

    def options(self, raw: dict) -> dict:
        raw = check_keys(raw, ("mode",))
        mode = raw.get("mode", "wheel")
        if mode not in MODES:
            raise GameError("invalid_action")
        return {"mode": mode}

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict:
        opts = self.options(options)
        rows = start_rows(players, self.min_players, self.max_players)
        if opts["mode"] == "chore":
            ensure_pool(ctx.items, any(r["band"] != "adult" for r in rows))
        for row, player in zip(rows, players, strict=True):
            row["driver"] = bool(player.driver)
        return {
            "game": self.game,
            "phase": "ready",
            "mode": opts["mode"],
            "players": rows,
            "weights": {r["id"]: START_WEIGHT for r in rows},
            "scores": {r["id"]: 0 for r in rows},
            "stats": {r["id"]: zero_stats(*_counters(opts["mode"])) for r in rows},
            "rolled": 0,
            "picked": None,
            "last_picked": None,
            "card": None,
            "face": None,
            "sips": None,
            "ratings": {},
            "swapped": [],
            "before": None,
            "dice_at": -1,
            "had": {r["id"]: 0 for r in rows},  # sips so far, for the chance of face 5
            "faces": None,
            "history": [],
            "used": [],
        }

    def deadline(self, state: dict) -> int | None:
        return None

    def finished(self, state: dict) -> bool:
        return state["phase"] == "finished"

    def scores(self, state: dict) -> dict[str, int]:
        return {p["id"]: state["scores"].get(p["id"], 0) for p in state["players"]}

    def tick(self, state: dict, ctx: Ctx) -> dict:
        return copy.deepcopy(state)

    def join(self, state: dict, player: Player, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        if s["phase"] == "finished":
            raise GameError("wrong_phase")
        row = {**player_row(player), "driver": bool(player.driver)}
        old = find(s, player.id)
        if old is not None and not old["left"]:
            return s
        if row["band"] != "adult":
            if s["mode"] == "chore":
                try:
                    ensure_pool(ctx.items, True)
                except GameError:
                    raise GameError("not_allowed") from None
        if old is None:
            s["players"].append(row)
            s["scores"][row["id"]] = 0
            s["stats"][row["id"]] = zero_stats(*_counters(s["mode"]))
        else:
            old.update(row)
        s["weights"][row["id"]] = START_WEIGHT
        s["had"].setdefault(row["id"], 0)
        return s

    def leave(self, state: dict, player_id: str, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        p = find(s, player_id)
        if p is None or p["left"]:
            return s
        p["left"] = True
        if s["phase"] != "finished" and not active(s):
            s["phase"] = "finished"
        return s

    def apply(self, state: dict, player_id: str, type: str, data: dict, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        if type not in ACTIONS:
            raise GameError("invalid_action")
        data = need_data(data)
        p = require_player(s, player_id)
        phase = s["phase"]
        if phase == "finished":
            raise GameError("wrong_phase")
        if type == "finish":  # the route lets the host send it
            s["phase"] = "finished"
        elif type == "roll":
            if phase != "ready":
                raise GameError("wrong_phase")
            if p["band"] != "adult" or not _may_turn(s, player_id, ctx):
                raise GameError("not_allowed")
            s["stats"][player_id]["rolls"] += 1
            self._roll(s, ctx)
        elif type == "next":
            if phase != "shown":
                raise GameError("wrong_phase")
            if p["band"] != "adult" or not _may_turn(s, player_id, ctx):
                raise GameError("not_allowed")
            s.update(phase="ready", picked=None, card=None, face=None, sips=None, ratings={})
        elif type == "rate":
            if phase != "shown":
                raise GameError("wrong_phase")
            if player_id == s["picked"]:
                raise GameError("not_allowed")
            agree = need_bool(data, "agree")
            if player_id in s["ratings"]:
                raise GameError("wrong_phase")
            s["ratings"][player_id] = agree
            if agree and s["mode"] == "qahvechi":
                add_score(s["scores"], s["picked"], 1)
                s["stats"][s["picked"]]["agrees"] += 1
        else:
            self._swap(s, p, ctx)
        return s

    def _roll(self, s: dict, ctx: Ctx) -> None:
        mode = s["mode"]
        face = None
        # One cursor for every mode: the player whose turn it is moves it, whoever is picked.
        idx = _next_roller(s)
        if idx is None:
            raise GameError("not_enough_players")
        s["dice_at"] = idx
        if mode in ("chore", "qahvechi"):
            exclude = set()
            if mode == "qahvechi" and s["last_picked"] and len(_eligible(s)) > 1:
                exclude.add(s["last_picked"])
            picked = _pick_weighted(s, ctx, exclude)
            s["before"] = dict(s["weights"])
            _update_weights(s, picked)
            if mode == "chore":
                band = find(s, picked)["band"]
                item, s["used"] = draw(ctx.items, s["used"], band, band != "adult", ctx.rng)
                s["card"] = snap(item)
        elif mode == "dice":
            roller = s["players"][idx]
            picked = roller["id"]
            s["faces"] = _face_weights(s, roller)
            face = ctx.rng.choices(range(1, 7), weights=s["faces"])[0]
            s["face"] = face
            s["sips"] = face if face <= 4 else None
            if face <= 4:
                s["had"][picked] += face
                s["stats"][picked]["sips"] += face
            elif face == 6:
                for p in _eligible(s):
                    s["had"][p["id"]] += 1
                    s["stats"][p["id"]]["sips"] += 1
        else:
            picked = ctx.rng.choice([p["id"] for p in active(s)])
        s["stats"][picked][f"picks_{mode}"] += 1
        s["rolled"] += 1
        s.update(phase="shown", picked=picked, last_picked=picked, ratings={})
        _remember(s, picked, face)

    def _swap(self, s: dict, p: dict, ctx: Ctx) -> None:
        if s["phase"] != "shown" or s["mode"] != "chore":
            raise GameError("wrong_phase")
        if p["id"] != s["picked"]:
            raise GameError("not_allowed")
        if p["id"] in s["swapped"]:
            raise GameError("wrong_phase")
        for i, w in s["before"].items():
            if i in s["weights"]:
                s["weights"][i] = w
        picked = _pick_weighted(s, ctx, {p["id"]})
        _update_weights(s, picked)
        band = find(s, picked)["band"]
        if band != "adult" and s["card"]["level"] != "family":
            item, s["used"] = draw(ctx.items, s["used"], band, True, ctx.rng)
            s["card"] = snap(item)
        s["swapped"].append(p["id"])
        s["stats"][p["id"]]["swaps"] += 1
        s["stats"][p["id"]]["picks_chore"] -= 1
        s["stats"][picked]["picks_chore"] += 1
        s.update(picked=picked, last_picked=picked, ratings={})
        _remember(s, picked, None, replace=True)

    def _progress(self, s: dict) -> dict:
        """No fixed end: a turn is one pick, and the game ends when the host says so."""
        shown = 1 if s["phase"] == "shown" else 0
        done = s["rolled"] - shown
        if s["phase"] == "finished":
            return progress(max(1, s["rolled"]), None, s["rolled"], None, None)
        return progress(done + 1, None, done, None, None)

    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict:
        s = state
        card = None
        if s["card"] is not None:
            card = {"id": s["card"]["id"], "text": s["card"]["text"]}
        if s["mode"] in ("dice", "wheel"):
            shown = {p["id"]: START_WEIGHT for p in _eligible(s)}
        else:
            shown = {p["id"]: s["weights"][p["id"]] for p in _eligible(s)}
        raters = [p["id"] for p in active(s) if p["id"] != s["picked"]]
        votes = [s["ratings"][i] for i in raters if i in s["ratings"]]
        view = {
            "phase": s["phase"],
            "mode": s["mode"],
            "card": card,
            "weights": [{"player_id": i, "weight": w} for i, w in shown.items()],
            "picked_id": s["picked"],
            "face": s["face"],
            "sips": s["sips"],
            "ratings": {
                "yes": votes.count(True),
                "no": votes.count(False),
                "mine": {i: s["ratings"][i] for i in raters if i in mine and i in s["ratings"]},
            },
            "history": copy.deepcopy(s["history"]),
            "turn_id": _turn_id(s),
            "progress": self._progress(s),
            "results": _results(s) if s["phase"] == "finished" else None,
            "awards": [] if s["phase"] == "finished" else None,
        }
        if s["mode"] == "dice":
            idx = _next_roller(s)
            view["next_id"] = None if idx is None else s["players"][idx]["id"]
            if s["phase"] == "shown":
                view["face_weights"] = list(s["faces"])
            elif idx is not None:
                view["face_weights"] = _face_weights(s, s["players"][idx])
            else:
                view["face_weights"] = list(FACE_WEIGHTS)
        return view
