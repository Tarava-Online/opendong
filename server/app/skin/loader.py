"""The seasonal skin the operator offers to the apps (DONG-124).

A directory holds ``skin.json`` and, optionally, a banner picture and a default cover for new
events. They are read together and served only when all are valid, so a half-copied season is never shown. The app checks the same
rules again. The colours that mean credit and debt cannot be set here.
"""

import hashlib
import io
import logging
import re
import stat
import threading
from datetime import date
from pathlib import Path
from typing import Annotated, NamedTuple

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

logger = logging.getLogger("opendong.skin")

SKIN_FILE = "skin.json"
MAX_JSON_BYTES = 16 * 1024
MAX_IMAGE_BYTES = 512 * 1024
MAX_IMAGE_SIDE = 1024
MAX_DAYS = 45
MIN_CONTRAST = 4.5

ROLES = frozenset(
    {
        "primary",
        "onPrimary",
        "primaryContainer",
        "onPrimaryContainer",
        "tertiary",
        "onTertiary",
        "tertiaryContainer",
        "onTertiaryContainer",
        "surface",
        "surfaceDim",
        "surfaceBright",
        "surfaceContainerLowest",
        "surfaceContainerLow",
        "surfaceContainer",
        "surfaceContainerHigh",
        "surfaceContainerHighest",
        "onSurface",
        "onSurfaceVariant",
        "outline",
        "outlineVariant",
        "inverseSurface",
        "onInverseSurface",
        "inversePrimary",
    }
)

SURFACES = sorted(role for role in ROLES if role.startswith("surface"))

# (text, background) pairs of the palette that must stay readable.
PAIRS = (
    ("onPrimary", "primary"),
    ("onPrimaryContainer", "primaryContainer"),
    ("onTertiary", "tertiary"),
    ("onTertiaryContainer", "tertiaryContainer"),
    ("onSurface", "surface"),
    ("onSurface", "surfaceContainerLowest"),
    ("onSurfaceVariant", "surfaceContainer"),
    ("onInverseSurface", "inverseSurface"),
    ("primary", "surfaceContainerLowest"),
)
# The app's own credit and debt colours (docs/design/tokens.md): they are drawn as text on the
# surfaces a skin brings.
FIXED = {"light": ("#0F5238", "#BA1A1A"), "dark": ("#88D6AF", "#FFB4AB")}

Colour = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
_IMAGE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,59}\.(png|webp)")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Text(_Strict):
    fa: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    en: Annotated[str, StringConstraints(min_length=1, max_length=60)]


class Banner(_Strict):
    background: Colour
    text: Colour
    title: Text
    subtitle: Text
    image: str | None = None


class SkinFile(_Strict):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,40}$")]
    start: date = Field(alias="from", strict=False)
    end: date = Field(alias="to", strict=False)
    light: dict[str, Colour]
    dark: dict[str, Colour]
    banner: Banner
    cover: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "SkinFile":
        if not 0 <= (self.end - self.start).days < MAX_DAYS:
            raise ValueError(f"'to' must be 0 to {MAX_DAYS - 1} days after 'from'")
        for name, palette in (("light", self.light), ("dark", self.dark)):
            if set(palette) != ROLES:
                odd = sorted(set(palette) ^ ROLES)
                raise ValueError(f"{name}: missing or unknown roles: {', '.join(odd)}")
            pairs = [(palette[a], palette[b], f"{a} on {b}") for a, b in PAIRS]
            for fixed in FIXED[name]:
                for back in SURFACES:
                    pairs.append((fixed, palette[back], f"{fixed} on {back}"))
            for back in SURFACES:
                pairs.append((palette["onSurface"], palette[back], f"onSurface on {back}"))
            for text, back, label in pairs:
                if contrast(text, back) < MIN_CONTRAST:
                    raise ValueError(f"{name}: not readable: {label}")
        if contrast(self.banner.text, self.banner.background) < MIN_CONTRAST:
            raise ValueError("banner: not readable: text on background")
        for name, image in (("banner.image", self.banner.image), ("cover", self.cover)):
            if image is not None and not _IMAGE_NAME.fullmatch(image):
                raise ValueError(f"{name}: a plain .png or .webp file name")
        return self


def _luminance(colour: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(int(colour[i : i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class Picture(NamedTuple):
    sha256: str
    media_type: str
    data: bytes


class Skin(NamedTuple):
    body: dict
    picture: Picture | None
    cover: Picture | None


class SkinError(Exception):
    """Why a skin directory is not served."""


def _read(path: Path, limit: int) -> bytes:
    # A pipe or a device would hold the reading thread for ever.
    if not stat.S_ISREG(path.stat().st_mode):
        raise SkinError(f"{path.name}: not a regular file")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise SkinError(f"{path.name}: larger than {limit} bytes")
    return data


def _picture(path: Path) -> Picture:
    data = _read(path, MAX_IMAGE_BYTES)
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "WEBP")) as image:
            # The size is in the header: refuse it before any pixel is decoded.
            if max(image.size) > MAX_IMAGE_SIDE:
                raise SkinError(f"{path.name}: more than {MAX_IMAGE_SIDE} pixels on a side")
            if getattr(image, "is_animated", False):
                raise SkinError(f"{path.name}: animated pictures are not served")
            media_type = Image.MIME[image.format or ""]
            image.verify()
    except SkinError:
        raise
    except Exception as exc:  # Pillow raises many types for a broken file
        raise SkinError(f"{path.name}: not a PNG or WebP picture") from exc
    return Picture(hashlib.sha256(data).hexdigest(), media_type, data)


def _named_picture(directory: Path, name: str | None) -> Picture | None:
    if name is None:
        return None
    try:
        return _picture(directory / name)
    except OSError as exc:
        raise SkinError(f"{name}: {type(exc).__name__}") from exc


def load_skin(directory: Path) -> Skin | None:
    """None when there is no ``skin.json``; raises SkinError when the directory is wrong."""
    try:
        raw = _read(directory / SKIN_FILE, MAX_JSON_BYTES)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SkinError(f"{SKIN_FILE}: {type(exc).__name__}") from exc
    try:
        skin = SkinFile.model_validate_json(raw)
    except ValueError as exc:
        raise SkinError(f"{SKIN_FILE}: {exc}") from exc
    picture = _named_picture(directory, skin.banner.image)
    cover = _named_picture(directory, skin.cover)
    body = skin.model_dump(mode="json", by_alias=True)
    body["banner"]["image"] = picture.sha256 if picture else None
    body["cover"] = cover.sha256 if cover else None
    return Skin(body, picture, cover)


def _stamp(entry: Path) -> tuple[str, int, int]:
    """What shows that a file changed. One broken link must not hide the others."""
    for follow in (True, False):
        try:
            info = entry.stat(follow_symlinks=follow)
        except OSError:
            continue
        return (entry.name, info.st_mtime_ns, info.st_size)
    return (entry.name, -1, -1)


class SkinSource:
    """Reads the directory again only when a file in it changed, so a new season needs no
    restart."""

    def __init__(self, directory: Path | None) -> None:
        self.directory = directory
        self._stamp: tuple = ()
        self._skin: Skin | None = None
        self._lock = threading.Lock()

    def _stamps(self, directory: Path) -> tuple:
        try:
            entries = list(directory.iterdir())
        except OSError:
            return ()
        return tuple(sorted(_stamp(entry) for entry in entries))

    def current(self) -> Skin | None:
        """Blocking file access: call it in a thread."""
        if self.directory is None:
            return None
        # One reader after a change, and an older read can never overwrite a newer one.
        with self._lock:
            stamp = self._stamps(self.directory)
            if stamp != self._stamp:
                try:
                    self._skin = load_skin(self.directory)
                except SkinError as exc:
                    # Which rule failed; never the file's content.
                    logger.warning("skin not served: %s", str(exc).split("\n")[0])
                    self._skin = None
                self._stamp = stamp
            return self._skin
