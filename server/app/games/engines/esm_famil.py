"""Esm-famil: everybody writes a word per column for one letter (contract/games.md, 4.3)."""

import copy
from collections.abc import Sequence

from app.games.engine import Ctx, GameError, Player
from app.games.engines.common import (
    active,
    award,
    build_results,
    check_keys,
    draw,
    ensure_pool,
    family_only,
    find,
    fold,
    int_option,
    need_bool,
    need_data,
    part,
    progress,
    require_player,
    snap,
    start_rows,
    time_ms,
    weakest_band,
    zero_stats,
)

COLUMNS = (
    "name",
    "family",
    "city",
    "country",
    "food",
    "animal",
    "fruit",
    "color",
    "thing",
    "flower",
    "job",
    "car",
)
DEFAULT_COLUMNS = ("name", "family", "city", "food", "animal", "fruit", "color", "thing")
MAX_TEXT = 40
CUT_MS = 20_000  # after the first submit
GRACE_MS = 40_000  # the same, for the bands child and small
LOW_BANDS = ("child", "small")
ACTIONS = ("save", "submit", "reject", "confirm")
COUNTERS = ("unique", "unique_points", "shared", "shared_points", "rejected", "rounds_won")


def _book_round(s: dict, cells: dict[str, dict[str, dict]]) -> None:
    """Adds the points of the confirmed round to the scores and to the stats of every player."""
    totals: dict[str, int] = {}
    for pid, cols in cells.items():
        stats, total = s["stats"][pid], 0
        for cell in cols.values():
            points = cell["points"]
            total += points
            if cell["rejected"]:
                stats["rejected"] += 1
            if points == 5:
                stats["shared"] += 1
                stats["shared_points"] += points
            elif points > 0:
                stats["unique"] += 1
                stats["unique_points"] += points
        s["scores"][pid] += total
        totals[pid] = total
    best = max(totals.values(), default=0)
    for pid, total in totals.items():
        if best > 0 and total == best:
            s["stats"][pid]["rounds_won"] += 1
    s["rounds_done"] += 1


def _results(s: dict) -> list[dict]:
    def parts(own: dict[str, int]) -> list[dict]:
        return [
            part("unique", own["unique"], own["unique_points"]),
            part("shared", own["shared"], own["shared_points"]),
            part("rejected", own["rejected"], 0),
        ]

    return build_results(s["players"], s["scores"], s["stats"], parts)


def _clean(s: dict, data: dict) -> dict[str, str]:
    """The answers of one action: every column of the room, trimmed, at most 40 characters."""
    raw = data.get("answers")
    if not isinstance(raw, dict) or set(raw) - set(s["columns"]):
        raise GameError("invalid_action")
    out = {}
    for col in s["columns"]:
        text = raw.get(col, "")
        if not isinstance(text, str):
            raise GameError("invalid_action")
        text = text.strip()
        if len(text) > MAX_TEXT:
            raise GameError("invalid_action")
        out[col] = text
    return out


def _sheet(s: dict) -> dict[str, dict[str, dict]]:
    """Points per player and column from the answers and the rejections as they are now."""
    roster = [i for i in s["roster"] if not find(s, i)["left"]]
    others = len(roster) - 1
    letter = fold(s["letter"]["text"])[:1]
    cells: dict[str, dict[str, dict]] = {}
    norms: dict[str, dict[str, str | None]] = {}
    for pid in roster:
        cells[pid], norms[pid] = {}, {}
        for col in s["columns"]:
            text = s["answers"].get(pid, {}).get(col, "")
            norm = fold(text)
            against = [
                r for r in s["rejections"].get(pid, {}).get(col, []) if r in roster and r != pid
            ]
            rejected = bool(text) and len(against) * 2 > others
            valid = bool(norm) and norm[0] == letter and not rejected
            cells[pid][col] = {
                "text": text,
                "points": 0,
                "rejected": rejected,
                "votes_against": len(against),
            }
            norms[pid][col] = norm if valid else None
    for col in s["columns"]:
        valid_norms = [norms[pid][col] for pid in roster if norms[pid][col] is not None]
        for pid in roster:
            norm = norms[pid][col]
            if norm is None:
                continue
            if valid_norms.count(norm) > 1:
                cells[pid][col]["points"] = 5
            else:
                cells[pid][col]["points"] = 20 if len(valid_norms) == 1 else 10
    return cells


def _begin_round(s: dict, ctx: Ctx, at: int) -> None:
    rows = active(s)
    low = any(p["band"] in LOW_BANDS for p in rows)
    letter, s["used"] = draw(
        ctx.items,
        s["used"],
        weakest_band(rows),
        family_only(s),
        ctx.rng,
        max_difficulty=2 if low else None,
    )
    end = at + time_ms(s["seconds"], rows)
    s.update(
        phase="write",
        letter=snap(letter),
        roster=[p["id"] for p in rows],
        answers={p["id"]: {} for p in rows},
        submitted=[],
        deadline=end,
        grace=end,
        cut=False,
        rejections={},
        revealed=False,
    )


def _unsubmitted(s: dict) -> list[dict]:
    return [p for p in active(s) if p["id"] in s["roster"] and p["id"] not in s["submitted"]]


def _limit(s: dict, p: dict) -> int:
    return s["grace"] if p["band"] in LOW_BANDS else s["deadline"]


def _to_check(s: dict) -> None:
    s["phase"] = "check"
    s["revealed"] = True


def _finish(s: dict) -> None:
    s["phase"] = "finished"


class EsmFamil:
    game = "esm_famil"
    levels = ("family",)
    min_players = 2
    max_players = 20
    teams = False
    late_join = False

    def options(self, raw: dict) -> dict:
        raw = check_keys(raw, ("rounds", "seconds", "columns"))
        columns = raw.get("columns", list(DEFAULT_COLUMNS))
        if (
            not isinstance(columns, list | tuple)
            or not 3 <= len(columns) <= 10
            or len(set(columns)) != len(columns)
            or any(c not in COLUMNS for c in columns)
        ):
            raise GameError("invalid_action")
        return {
            "rounds": int_option(raw, "rounds", 1, 10, 3),
            "seconds": int_option(raw, "seconds", 60, 300, 120),
            "columns": list(columns),
        }

    def start(self, players: Sequence[Player], options: dict, ctx: Ctx) -> dict:
        opts = self.options(options)
        rows = start_rows(players, self.min_players, self.max_players)
        low = any(r["band"] in LOW_BANDS for r in rows)
        ensure_pool(
            ctx.items, any(r["band"] != "adult" for r in rows), max_difficulty=2 if low else None
        )
        s = {
            "game": self.game,
            "players": rows,
            "round": 1,
            "rounds": opts["rounds"],
            "seconds": opts["seconds"],
            "columns": opts["columns"],
            "scores": {r["id"]: 0 for r in rows},
            "stats": {r["id"]: zero_stats(*COUNTERS) for r in rows},
            "rounds_done": 0,
            "used": [],
        }
        _begin_round(s, ctx, ctx.now)
        return s

    def deadline(self, state: dict) -> int | None:
        if state["phase"] != "write":
            return None
        limits = [_limit(state, p) for p in _unsubmitted(state)]
        return max(limits) if limits else None

    def finished(self, state: dict) -> bool:
        return state["phase"] == "finished"

    def scores(self, state: dict) -> dict[str, int]:
        return {p["id"]: state["scores"].get(p["id"], 0) for p in state["players"]}

    def tick(self, state: dict, ctx: Ctx) -> dict:
        s = copy.deepcopy(state)
        dl = self.deadline(s)
        if s["phase"] == "write" and dl is not None and ctx.now >= dl:
            _to_check(s)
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
        if len(active(s)) < self.min_players:
            _finish(s)
        elif s["phase"] == "write" and not _unsubmitted(s):
            _to_check(s)
        return s

    def apply(self, state: dict, player_id: str, type: str, data: dict, ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        if type not in ACTIONS:
            raise GameError("invalid_action")
        data = need_data(data)
        p = require_player(s, player_id)
        phase = s["phase"]
        if type in ("save", "submit"):
            if phase != "write":
                raise GameError("wrong_phase")
            if player_id not in s["roster"] or player_id in s["submitted"]:
                raise GameError("wrong_phase")
            if ctx.now >= _limit(s, p):
                raise GameError("wrong_phase")
            s["answers"][player_id] = _clean(s, data)
            if type == "submit":
                s["submitted"].append(player_id)
                if p["band"] not in LOW_BANDS and not s["cut"]:
                    s["cut"] = True
                    s["deadline"] = min(s["deadline"], ctx.now + CUT_MS)
                    s["grace"] = min(s["grace"], ctx.now + GRACE_MS)
                if not _unsubmitted(s):
                    _to_check(s)
        elif type == "reject":
            self._reject(s, p, phase, data)
        else:  # confirm; the route lets the host send it
            if phase != "check":
                raise GameError("wrong_phase")
            _book_round(s, _sheet(s))
            if s["round"] >= s["rounds"]:
                _finish(s)
            else:
                s["round"] += 1
                _begin_round(s, ctx, ctx.now)
        return s

    def _reject(self, s: dict, p: dict, phase: str, data: dict) -> None:
        if phase != "check":
            raise GameError("wrong_phase")
        target, column = data.get("player_id"), data.get("column")
        on = need_bool(data, "on")
        if column not in s["columns"] or not isinstance(target, str):
            raise GameError("invalid_action")
        owner = find(s, target)
        if owner is None or owner["left"] or target not in s["roster"]:
            raise GameError("invalid_action")
        if target == p["id"]:
            raise GameError("not_allowed")
        marks = s["rejections"].setdefault(target, {}).setdefault(column, [])
        if on and p["id"] not in marks:
            marks.append(p["id"])
        elif not on and p["id"] in marks:
            marks.remove(p["id"])

    def view(self, state: dict, mine: frozenset[str], ctx: Ctx) -> dict:
        s = self.tick(state, ctx)
        roster = [i for i in s["roster"] if not find(s, i)["left"]]
        sheet = None
        if s["revealed"]:
            cells = _sheet(s)
            sheet = [{"player_id": pid, "answers": cells[pid]} for pid in roster]
        return {
            "phase": s["phase"],
            "round": s["round"],
            "rounds": s["rounds"],
            "letter": s["letter"]["text"],
            "columns": list(s["columns"]),
            "submitted": [i for i in roster if i in s["submitted"]],
            "my_answers": {i: dict(s["answers"].get(i, {})) for i in roster if i in mine},
            "sheet": sheet,
            "progress": progress(
                s["round"],
                s["rounds"],
                s["rounds_done"],
                0 if s["phase"] == "finished" else s["rounds"] - s["rounds_done"],
                self.deadline(s),
            ),
            "results": _results(s) if s["phase"] == "finished" else None,
            "awards": award(s["stats"], "unique", "most_unique")
            if s["phase"] == "finished"
            else None,
        }
