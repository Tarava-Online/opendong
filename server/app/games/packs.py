"""The word packs: ``packs/<game>.json`` as ``{"pack": "<game>", "version": 1, "items": [...]}``.

``Packs.validate`` reads every pack file that exists and raises ``PackError`` on a bad one; the
server calls it at startup. A pack file that is missing is no error until a game that needs it is
started (``Packs.items``), so the code can ship before the content.

The files of the repository hold the levels ``family``, ``friends`` and ``ruthless``. The level
``adult`` is never in the repository: when ``adult_dir`` is set and ``<adult_dir>/<game>.json``
exists (same format, every item of the level ``adult``), its items join the pack of that game.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from app.games.engine import LEVELS, REPO_LEVELS, PackItem

PACK_DIR = Path(__file__).resolve().parent / "packs"
GAMES = ("pantomime", "truth_dare", "esm_famil", "chance")
KINDS = ("truth", "dare")
MAX_TEXT = 200
VERSION = 1
FAL = "fal_iraj"
FAL_SHORT = 40  # longest id and form of a poem
FAL_MAX_LINES = 200
FAL_MAX_LINE = 400
FAL_MAX_SUMMARY = 2000
POSITIONS = (-1, 0, 1, 2, 3)  # Ganjoor verse positions: right, left, centred band, paragraph


class PackError(Exception):
    """A pack file that is bad."""


class PackMissing(PackError):
    """The pack file of a game does not exist."""


def _item(game: str, raw: object, n: int, adult: bool = False) -> PackItem:
    where = f"{game} item {n}"
    if not isinstance(raw, dict):
        raise PackError(f"{where}: not an object")
    item_id, text = raw.get("id"), raw.get("text")
    if not isinstance(item_id, str) or not item_id:
        raise PackError(f"{where}: bad id")
    where = f"{game} item {item_id}"
    if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT or not text.strip():
        raise PackError(f"{where}: text must have 1 to {MAX_TEXT} characters")
    level, difficulty = raw.get("level"), raw.get("difficulty")
    if adult:
        if level != "adult":
            raise PackError(f"{where}: every item of an adult pack must have the level adult")
    elif level not in REPO_LEVELS:
        raise PackError(f"{where}: level must be one of {', '.join(REPO_LEVELS)}")
    if isinstance(difficulty, bool) or not isinstance(difficulty, int) or not 1 <= difficulty <= 4:
        raise PackError(f"{where}: difficulty must be 1 to 4")
    category = raw.get("category")
    if category is not None and not isinstance(category, str):
        raise PackError(f"{where}: bad category")
    kind = raw.get("kind")
    if game == "truth_dare":
        if kind not in KINDS:
            raise PackError(f"{where}: kind must be truth or dare")
    elif kind is not None:
        raise PackError(f"{where}: kind is only for truth_dare")
    return PackItem(item_id, text, level, difficulty, category, kind)


def parse_pack(game: str, raw: object, adult: bool = False) -> tuple[PackItem, ...]:
    """Validate a decoded pack and return its items. ``adult``: the pack of the directory outside
    the repository, where every item has the level ``adult`` and no other level is allowed."""
    if not isinstance(raw, dict):
        raise PackError(f"{game}: not an object")
    if raw.get("pack") != game:
        raise PackError(f"{game}: field pack must be {game}")
    version = raw.get("version")
    if isinstance(version, bool) or version != VERSION:
        raise PackError(f"{game}: version must be {VERSION}")
    entries = raw.get("items")
    if not isinstance(entries, list):
        raise PackError(f"{game}: items must be a list")
    items = tuple(_item(game, e, n, adult) for n, e in enumerate(entries))
    seen: set[str] = set()
    for i in items:
        if i.id in seen:
            raise PackError(f"{game}: duplicate id {i.id}")
        seen.add(i.id)
    return items


@dataclass(frozen=True)
class FalPoem:
    """A poem of the fal: ``lines`` and ``positions`` have the same length."""

    id: str
    title: str
    form: str
    source_url: str
    lines: tuple[str, ...]
    positions: tuple[int, ...]
    summary: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "form": self.form,
            "source_url": self.source_url,
            "lines": list(self.lines),
            "positions": list(self.positions),
            "summary": self.summary,
        }


def _text(where: str, raw: dict, key: str, limit: int) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise PackError(f"{where}: {key} must be text of 1 to {limit} characters")
    return value


def _poem(raw: object, n: int) -> FalPoem:
    where = f"{FAL} poem {n}"
    if not isinstance(raw, dict):
        raise PackError(f"{where}: not an object")
    poem_id = _text(where, raw, "id", FAL_SHORT)
    where = f"{FAL} poem {poem_id}"
    lines, positions = raw.get("lines"), raw.get("positions")
    if not isinstance(lines, list) or not 1 <= len(lines) <= FAL_MAX_LINES:
        raise PackError(f"{where}: lines must be a list of 1 to {FAL_MAX_LINES}")
    if not all(isinstance(x, str) and x.strip() and len(x) <= FAL_MAX_LINE for x in lines):
        raise PackError(f"{where}: every line must be text of 1 to {FAL_MAX_LINE} characters")
    if not isinstance(positions, list) or len(positions) != len(lines):
        raise PackError(f"{where}: positions must have one entry per line")
    if not all(type(x) is int and x in POSITIONS for x in positions):
        raise PackError(f"{where}: a position must be one of {', '.join(map(str, POSITIONS))}")
    summary = raw.get("summary")
    if summary is not None and (
        not isinstance(summary, str) or not summary.strip() or len(summary) > FAL_MAX_SUMMARY
    ):
        raise PackError(f"{where}: summary must be null or text")
    return FalPoem(
        poem_id,
        _text(where, raw, "title", MAX_TEXT),
        _text(where, raw, "form", FAL_SHORT),
        _text(where, raw, "source_url", MAX_TEXT),
        tuple(lines),
        tuple(positions),
        summary,
    )


def parse_fal(raw: object) -> tuple[FalPoem, ...]:
    """Validate the decoded fal pack ``{"pack": "fal_iraj", "version": 1, "poems": [...]}``."""
    if not isinstance(raw, dict):
        raise PackError(f"{FAL}: not an object")
    if raw.get("pack") != FAL:
        raise PackError(f"{FAL}: field pack must be {FAL}")
    version = raw.get("version")
    if isinstance(version, bool) or version != VERSION:
        raise PackError(f"{FAL}: version must be {VERSION}")
    entries = raw.get("poems")
    if not isinstance(entries, list) or not entries:
        raise PackError(f"{FAL}: poems must be a non-empty list")
    poems = tuple(_poem(e, n) for n, e in enumerate(entries))
    if len({p.id for p in poems}) != len(poems):
        raise PackError(f"{FAL}: duplicate id")
    return poems


# An adult room deals only the sharp cards: ruthless and adult (owner, 2026-12-18). With every
# lower level in the pool only about 3 % of the dealt cards were adult ones.
ADULT_MIX = ("ruthless", "adult")


def cut_level(items: tuple[PackItem, ...], level: str) -> tuple[PackItem, ...]:
    """The items of a room: its own level and every one before it (family < friends < ruthless).
    An adult room whose pack has adult items gets the ruthless and adult items only; a pack
    without adult items keeps every level, so a game with no adult cards still has a pool."""
    if level not in LEVELS:
        raise PackError(f"unknown level {level}")
    if level == "adult" and any(i.level == "adult" for i in items):
        return tuple(i for i in items if i.level in ADULT_MIX)
    rank = LEVELS.index(level)
    return tuple(i for i in items if LEVELS.index(i.level) <= rank)


def _read_json(game: str, path: Path) -> object:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise PackMissing(f"{game}: no pack file") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise PackError(f"{game}: cannot read the pack: {exc}") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise PackError(f"{game}: not JSON: {exc}") from exc


class Packs:
    def __init__(self, directory: Path = PACK_DIR, adult_dir: Path | None = None) -> None:
        self.directory = directory
        self.adult_dir = adult_dir
        self._cache: dict[str, tuple[PackItem, ...]] = {}
        self._fal: tuple[FalPoem, ...] | None = None

    def configure(self, adult_dir: Path | None) -> None:
        """Sets the directory of the adult packs (outside git) and forgets what was read."""
        self.adult_dir = adult_dir
        self._cache.clear()
        self._fal = None

    def _read(self, game: str) -> tuple[PackItem, ...]:
        items = parse_pack(game, _read_json(game, self.directory / f"{game}.json"))
        if self.adult_dir is None:
            return items
        try:
            raw = _read_json(game, self.adult_dir / f"{game}.json")
        except PackMissing:
            return items
        extra = parse_pack(game, raw, adult=True)
        taken = {i.id for i in items}
        for i in extra:
            if i.id in taken:
                raise PackError(
                    f"{game}: adult item {i.id} has the id of an item of the repository"
                )
        return (*items, *extra)

    def validate(self) -> None:
        """Startup check: every pack file that exists must be valid; a missing one is skipped."""
        self._cache.clear()
        for game in GAMES:
            try:
                self._cache[game] = self._read(game)
            except PackMissing:
                self._cache.pop(game, None)
        self._fal = self._read_fal()

    def _read_fal(self) -> tuple[FalPoem, ...]:
        """The poems of ``<adult_dir>/fal_iraj.json``; empty without a directory or a file."""
        if self.adult_dir is None:
            return ()
        try:
            return parse_fal(_read_json(FAL, self.adult_dir / f"{FAL}.json"))
        except PackMissing:
            return ()

    def fal(self) -> tuple[FalPoem, ...]:
        """The poems of the fal (outside git); empty when the pack is not loaded or bad."""
        if self._fal is None:
            try:
                self._fal = self._read_fal()
            except PackError:
                return ()
        return self._fal

    def _all(self, game: str) -> tuple[PackItem, ...]:
        if game not in GAMES:
            raise PackError(f"unknown game {game}")
        if game not in self._cache:
            self._cache[game] = self._read(game)
        return self._cache[game]

    def items(self, game: str, level: str) -> tuple[PackItem, ...]:
        """The pack of a game cut to the level of the room; PackMissing without a file."""
        return cut_level(self._all(game), level)

    def has_adult(self, game: str) -> bool:
        """True when the adult pack of the game is loaded (there is at least one adult item)."""
        try:
            return any(i.level == "adult" for i in self._all(game))
        except PackError:
            return False


PACKS = Packs()
