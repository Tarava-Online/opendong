"""Helpers shared by the engines. Pure: no I/O, no clock, no global random.

Player rows in a state are ``{"id", "band", "nokhodi", "team", "left"}``; a row stays when the
player leaves, so scores and the order of the room survive.
"""

import random
import unicodedata
from collections.abc import Callable, Iterable, Sequence

from app.games.engine import (
    BANDS,
    DIFFICULTIES,
    NOKHODI_TENTHS,
    TIME_TENTHS,
    GameError,
    PackItem,
    Player,
)


def check_keys(raw: object, allowed: Iterable[str]) -> dict:
    """The raw options must be a dict with known keys only."""
    if not isinstance(raw, dict) or set(raw) - set(allowed):
        raise GameError("invalid_action")
    return raw


def int_option(raw: dict, key: str, low: int, high: int, default: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise GameError("invalid_action")
    return value


def need_data(data: object) -> dict:
    if not isinstance(data, dict):
        raise GameError("invalid_action")
    return data


def need_bool(data: dict, key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise GameError("invalid_action")
    return value


def player_row(player: Player) -> dict:
    if player.band not in BANDS or player.team not in (None, 0, 1):
        raise GameError("invalid_action")
    return {
        "id": player.id,
        "band": player.band,
        "nokhodi": bool(player.nokhodi),
        "team": player.team,
        "left": False,
    }


def start_rows(players: Sequence[Player], minimum: int, maximum: int) -> list[dict]:
    ids = [p.id for p in players]
    if len(set(ids)) != len(ids) or not all(isinstance(i, str) and i for i in ids):
        raise GameError("invalid_action")
    rows = [player_row(p) for p in players]
    if len(rows) < minimum:
        raise GameError("not_enough_players")
    if len(rows) > maximum:
        raise GameError("invalid_action")
    return rows


def active(state: dict) -> list[dict]:
    return [p for p in state["players"] if not p["left"]]


def find(state: dict, player_id: str) -> dict | None:
    for p in state["players"]:
        if p["id"] == player_id:
            return p
    return None


def require_player(state: dict, player_id: str) -> dict:
    p = find(state, player_id)
    if p is None or p["left"]:
        raise GameError("not_allowed")
    return p


def time_tenths(player: dict) -> int:
    """The larger of the band factor and the nokhodi factor, in tenths."""
    tenths = TIME_TENTHS[player["band"]]
    return max(tenths, NOKHODI_TENTHS) if player["nokhodi"] else tenths


def time_ms(seconds: int, players: Sequence[dict]) -> int:
    """``seconds`` in milliseconds, times the largest factor among ``players``."""
    return seconds * 100 * max(time_tenths(p) for p in players)


def weakest_band(players: Sequence[dict]) -> str:
    return min((p["band"] for p in players), key=BANDS.index)


def family_only(state: dict) -> bool:
    """True when a player below `adult` plays. For content that the whole room plays with at once
    (the letter of `esm_famil`); where an item belongs to one turn, the engines look at the band
    of the player whose turn it is instead."""
    return any(p["band"] != "adult" for p in active(state))


def snap(item: PackItem) -> dict:
    return {
        "id": item.id,
        "text": item.text,
        "category": item.category,
        "level": item.level,
        "kind": item.kind,
    }


def allowed_items(
    items: Sequence[PackItem],
    family: bool,
    kind: str | None = None,
    max_difficulty: int | None = None,
) -> list[PackItem]:
    return [
        i
        for i in items
        if (not family or i.level == "family")
        and (kind is None or i.kind == kind)
        and (max_difficulty is None or i.difficulty <= max_difficulty)
    ]


def ensure_pool(
    items: Sequence[PackItem],
    family: bool,
    kinds: Sequence[str | None] = (None,),
    max_difficulty: int | None = None,
) -> None:
    """Refuse to start on a pack that cannot serve the room."""
    for kind in kinds:
        if not allowed_items(items, family, kind, max_difficulty):
            raise GameError("invalid_action")


def draw(
    items: Sequence[PackItem],
    used: list[str],
    band: str,
    family: bool,
    rng: random.Random,
    kind: str | None = None,
    max_difficulty: int | None = None,
    avoid: str | None = None,
    order: Sequence[int] | None = None,
) -> tuple[PackItem, list[str]]:
    """One item that has not been used; ``used`` is returned as a new list.

    The first difficulty of the band (or of ``order``) that still has an item wins; after the list
    any item that the level rule allows. When the pool is empty it starts again (only the items of
    this pool).
    """
    pool = allowed_items(items, family, kind, max_difficulty)
    if not pool:
        raise GameError("invalid_action")
    taken = set(used)
    left = [i for i in pool if i.id not in taken]
    if not left:
        pool_ids = {i.id for i in pool}
        used = [u for u in used if u not in pool_ids]
        left = list(pool)
    if avoid is not None and len(left) > 1:
        left = [i for i in left if i.id != avoid]
    chosen = None
    for difficulty in order or DIFFICULTIES[band]:
        same = [i for i in left if i.difficulty == difficulty]
        if same:
            chosen = rng.choice(same)
            break
    if chosen is None:
        chosen = rng.choice(left)
    return chosen, [*used, chosen.id]


def tally(votes: dict, voters: Iterable[str]) -> tuple[int, int]:
    """(yes, no) among the given voters."""
    yes = no = 0
    for v in voters:
        if votes.get(v) is True:
            yes += 1
        elif votes.get(v) is False:
            no += 1
    return yes, no


def vote_view(votes: dict, voters: Sequence[str], mine: frozenset[str]) -> dict:
    """Public counts. ``mine`` lists the votes of the viewer's own players that were cast."""
    yes, no = tally(votes, voters)
    return {
        "yes": yes,
        "no": no,
        "voters": len(voters),
        "mine": {v: votes[v] for v in voters if v in mine and v in votes},
    }


def add_score(scores: dict, player_id: str, delta: int) -> None:
    scores[player_id] = max(0, scores.get(player_id, 0) + delta)


def progress(
    round_: int, rounds: int | None, done: int, left: int | None, deadline: int | None
) -> dict:
    """The data of the status header, the same shape in every game (contract/games.md)."""
    return {
        "round": round_,
        "rounds": rounds,
        "turns_done": done,
        "turns_left": left,
        "deadline": deadline,
    }


def zero_stats(*counters: str) -> dict[str, int]:
    return dict.fromkeys(counters, 0)


def build_results(
    players: Sequence[dict],
    scores: dict[str, int],
    stats: dict[str, dict[str, int]],
    parts_of: Callable[[dict[str, int]], list[dict]],
) -> list[dict]:
    """One entry per player of the state (also who left), best first. Players with the same score
    share the rank (1, 1, 3)."""
    ids = [p["id"] for p in players]
    ordered = sorted(
        ids, key=lambda i: -scores.get(i, 0)
    )  # stable: ties keep the order of the room
    out: list[dict] = []
    rank, last = 0, None
    for n, pid in enumerate(ordered, 1):
        score = scores.get(pid, 0)
        if score != last:
            rank, last = n, score
        own = dict(stats.get(pid, {}))
        out.append(
            {
                "player_id": pid,
                "score": score,
                "rank": rank,
                "stats": own,
                "parts": parts_of(own),
            }
        )
    return out


def part(key: str, count: int, points: int) -> dict:
    return {"key": key, "count": count, "points": points}


def award(stats: dict[str, dict[str, int]], counter: str, key: str) -> list[dict]:
    """The player with the most of a counter, as a list of 0 or 1 awards: nothing when the best
    value is 0 or when two players share it."""
    values = {pid: s.get(counter, 0) for pid, s in stats.items()}
    best = max(values.values(), default=0)
    if best <= 0:
        return []
    top = [pid for pid, v in values.items() if v == best]
    return [{"key": key, "player_id": top[0], "value": best}] if len(top) == 1 else []


# Persian folding for esm_famil -------------------------------------------------------------

_FOLD = str.maketrans(
    {
        "ي": "ی",  # arabic yeh
        "ى": "ی",  # alef maksura
        "ئ": "ی",  # yeh with hamza
        "ك": "ک",  # arabic kaf
        "ة": "ه",  # teh marbuta
        "ۀ": "ه",  # heh with yeh above
        "أ": "ا",  # alef with hamza above
        "إ": "ا",  # alef with hamza below
        "ٱ": "ا",  # alef wasla
        "آ": "ا",  # alef with madda: counts as alef
        "ؤ": "و",  # waw with hamza
        "ـ": "",  # tatweel
        "\u200c": "",  # half space
        "\u200d": "",
        "\u200e": "",
        "\u200f": "",
    }
)


def fold(text: str) -> str:
    """Compare form of a word: Arabic forms to Persian, no diacritics, no half space, one case."""
    s = unicodedata.normalize("NFKC", text).translate(_FOLD)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return " ".join(s.casefold().split())
