"""The word packs: ``packs/<game>.json`` as ``{"pack": "<game>", "version": 1, "items": [...]}``.

``Packs.validate`` reads every pack file that exists and raises ``PackError`` on a bad one; the
server calls it at startup. A pack file that is missing is no error until a game that needs it is
started (``Packs.items``), so the code can ship before the content.
"""

import json
from pathlib import Path

from app.games.engine import LEVELS, PackItem

PACK_DIR = Path(__file__).resolve().parent / "packs"
GAMES = ("pantomime", "truth_dare", "esm_famil", "chance")
KINDS = ("truth", "dare")
MAX_TEXT = 200
VERSION = 1


class PackError(Exception):
    """A pack file that is bad."""


class PackMissing(PackError):
    """The pack file of a game does not exist."""


def _item(game: str, raw: object, n: int) -> PackItem:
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
    if level not in LEVELS:
        raise PackError(f"{where}: level must be family or friends")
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


def parse_pack(game: str, raw: object) -> tuple[PackItem, ...]:
    """Validate a decoded pack and return its items."""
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
    items = tuple(_item(game, e, n) for n, e in enumerate(entries))
    seen: set[str] = set()
    for i in items:
        if i.id in seen:
            raise PackError(f"{game}: duplicate id {i.id}")
        seen.add(i.id)
    return items


def cut_level(items: tuple[PackItem, ...], level: str) -> tuple[PackItem, ...]:
    """The items of a room: `friends` includes the `family` items, `family` only its own."""
    if level not in LEVELS:
        raise PackError(f"unknown level {level}")
    return items if level == "friends" else tuple(i for i in items if i.level == "family")


class Packs:
    def __init__(self, directory: Path = PACK_DIR) -> None:
        self.directory = directory
        self._cache: dict[str, tuple[PackItem, ...]] = {}

    def _read(self, game: str) -> tuple[PackItem, ...]:
        path = self.directory / f"{game}.json"
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise PackMissing(f"{game}: no pack file") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise PackError(f"{game}: cannot read the pack: {exc}") from exc
        try:
            raw = json.loads(text)
        except ValueError as exc:
            raise PackError(f"{game}: not JSON: {exc}") from exc
        return parse_pack(game, raw)

    def validate(self) -> None:
        """Startup check: every pack file that exists must be valid; a missing one is skipped."""
        for game in GAMES:
            try:
                self._cache[game] = self._read(game)
            except PackMissing:
                self._cache.pop(game, None)

    def items(self, game: str, level: str) -> tuple[PackItem, ...]:
        """The pack of a game cut to the level of the room; PackMissing without a file."""
        if game not in GAMES:
            raise PackError(f"unknown game {game}")
        if game not in self._cache:
            self._cache[game] = self._read(game)
        return cut_level(self._cache[game], level)


PACKS = Packs()
