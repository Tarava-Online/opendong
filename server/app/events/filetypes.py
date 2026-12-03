"""What a shared file is, judged from its content alone, and the name it gets (ADR-0009).

Everything here is CPU-bound: call it in a worker thread. Nothing is extracted, executed or
handed to an external program, and a parser error is a refusal. The checks narrow types; they
are not a malware scan.
"""

import io
import re
import unicodedata
import zipfile
from collections.abc import Iterator
from typing import NamedTuple


class FileType(NamedTuple):
    kind: str
    content_type: str
    extension: str


_OOXML = "application/vnd.openxmlformats-officedocument."
PHOTO = FileType("photo", "image/jpeg", "jpg")
MP3 = FileType("music", "audio/mpeg", "mp3")
M4A = FileType("music", "audio/mp4", "m4a")
OGG = FileType("music", "audio/ogg", "ogg")
PDF = FileType("file", "application/pdf", "pdf")
DOCX = FileType("file", f"{_OOXML}wordprocessingml.document", "docx")
XLSX = FileType("file", f"{_OOXML}spreadsheetml.sheet", "xlsx")
PPTX = FileType("file", f"{_OOXML}presentationml.presentation", "pptx")
TEXT = FileType("file", "text/plain; charset=utf-8", "txt")
# The table of accepted types, which migration 0018 repeats as a CHECK.
TYPES = (PHOTO, MP3, M4A, OGG, PDF, DOCX, XLSX, PPTX, TEXT)

# ---------------------------------------------------------------- photos


def _is_image(data: bytes) -> bool:
    """The magic numbers of the three decoders; whether it decodes is judged by the decoder."""
    return (
        data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


# ---------------------------------------------------------------- MP3
_MP3_FRAMES = 3  # consecutive frame headers that make a stream
# kbit/s by bitrate index 1..14, layer III.
_BITRATES_MPEG1 = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_BITRATES_MPEG2 = (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
# By the version bits: 3 is MPEG 1, 2 is MPEG 2, 0 is MPEG 2.5.
_SAMPLE_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_MAX_ID3_TAGS = 4
# Matched in place: nothing of the data is copied.
_PADDING = re.compile(rb"\x00{0,65536}")


def _after_id3(data: bytes) -> int:
    """Where the audio starts, past a few ID3v2 tags and the padding that follows them."""
    pos = 0
    for _ in range(_MAX_ID3_TAGS):
        if not data.startswith(b"ID3", pos):
            break
        header = data[pos : pos + 10]
        if len(header) < 10 or any(byte >= 0x80 for byte in header[6:10]):
            raise ValueError("bad ID3 header")
        size = header[6] << 21 | header[7] << 14 | header[8] << 7 | header[9]
        pos += 10 + size + (10 if header[5] & 0x10 else 0)  # 0x10: a footer follows
        pos = _PADDING.match(data, pos).end()
    return pos


def _mp3_frame(header: bytes) -> tuple[int, int, int] | None:
    """(version, sample rate, frame length) of a valid layer III header."""
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    version = header[1] >> 3 & 3
    layer = header[1] >> 1 & 3
    bitrate_index = header[2] >> 4
    rate_index = header[2] >> 2 & 3
    # Layer bits 01 are layer III. Index 0 is "free" and 15 is not used.
    if version == 1 or layer != 1 or bitrate_index in (0, 15) or rate_index == 3:
        return None
    rate = _SAMPLE_RATES[version][rate_index]
    table = _BITRATES_MPEG1 if version == 3 else _BITRATES_MPEG2
    samples = 144 if version == 3 else 72
    length = samples * table[bitrate_index - 1] * 1000 // rate + (header[2] >> 1 & 1)
    return version, rate, length


def _is_mp3(data: bytes) -> bool:
    pos = _after_id3(data)
    stream = None
    for _ in range(_MP3_FRAMES):
        frame = _mp3_frame(data[pos : pos + 4])
        if frame is None:
            return False
        version, rate, length = frame
        if stream not in (None, (version, rate)) or pos + length > len(data):
            return False
        stream = (version, rate)
        pos += length
    return True


# ---------------------------------------------------------------- M4A
_MAX_BOXES = 100_000


def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(type, start of the payload, end) of the ISO BMFF boxes between ``start`` and ``end``."""
    count = 0
    while start < end:
        count += 1
        if count > _MAX_BOXES or end - start < 8:
            raise ValueError("bad box")
        size = int.from_bytes(data[start : start + 4], "big")
        kind = data[start + 4 : start + 8]
        header = 8
        if size == 1:  # a 64-bit size follows
            if end - start < 16:
                raise ValueError("bad box")
            size = int.from_bytes(data[start + 8 : start + 16], "big")
            header = 16
        elif size == 0:  # to the end
            size = end - start
        if size < header or size > end - start:
            raise ValueError("bad box")
        yield kind, start + header, start + size
        start += size


def _children(data: bytes, start: int, end: int, wanted: bytes) -> Iterator[tuple[int, int]]:
    return ((first, last) for kind, first, last in _boxes(data, start, end) if kind == wanted)


def _is_m4a(data: bytes) -> bool:
    """Only audio tracks: every handler of a track is ``soun``, and there is a track."""
    if data[4:8] != b"ftyp":
        return False
    tracks = 0
    for moov in _children(data, 0, len(data), b"moov"):
        for trak in _children(data, *moov, b"trak"):
            handlers = [
                # version and flags (4 bytes), pre_defined (4), then the handler type.
                data[first + 8 : min(first + 12, last)]
                for mdia in _children(data, *trak, b"mdia")
                for first, last in _children(data, *mdia, b"hdlr")
            ]
            if not handlers or any(handler != b"soun" for handler in handlers):
                return False
            tracks += 1
    return tracks > 0


# ---------------------------------------------------------------- Ogg
def _is_ogg(data: bytes) -> bool:
    """Whole pages only, and every stream is Vorbis or Opus."""
    if data[:4] != b"OggS":
        return False
    streams: set[bytes] = set()
    pos = 0
    while pos < len(data):
        header = data[pos : pos + 27]
        if len(header) < 27 or header[:4] != b"OggS" or header[4] != 0:
            return False
        flags, serial, segments = header[5], header[14:18], header[26]
        table = data[pos + 27 : pos + 27 + segments]
        body = pos + 27 + segments
        end = body + sum(table)
        if len(table) != segments or end > len(data):
            return False
        if flags & 0x02:  # the first page of a stream names its codec
            if not data[body:end].startswith((b"OpusHead", b"\x01vorbis")):
                return False
            streams.add(serial)
        elif serial not in streams:
            return False
        pos = end
    return bool(streams)


# ---------------------------------------------------------------- office containers
_MAX_ENTRIES = 10_000
_MAIN_PARTS = (
    ("word/document.xml", DOCX),
    ("xl/workbook.xml", XLSX),
    ("ppt/presentation.xml", PPTX),
)
_DEX = re.compile(r"classes[0-9]*\.dex")


def _office(data: bytes) -> FileType | None:
    """Only the central directory is read. Every ZIP but a clean office document is refused."""
    # Each entry of the directory starts with this signature, so this bounds what is parsed.
    if data.count(b"PK\x01\x02") > _MAX_ENTRIES:
        return None
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
    if len(names) > _MAX_ENTRIES or "[Content_Types].xml" not in names:
        return None
    for name in names:
        lower = name.lower()
        if (
            lower.rsplit("/", 1)[-1] == "vbaproject.bin"  # macros
            or lower in ("androidmanifest.xml", "meta-inf/manifest.mf")
            or _DEX.fullmatch(lower)
            or lower.endswith(".apk")
        ):
            return None
    return next((kind for part, kind in _MAIN_PARTS if part in names), None)


# ---------------------------------------------------------------- text
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _is_text(data: bytes) -> bool:
    return _CONTROL.search(data.decode("utf-8-sig")) is None


def _sniff(data: bytes) -> FileType | None:
    if not data:
        return None
    if _is_image(data):
        return PHOTO
    # In the order of the table. A check that does not match leaves the file to the next one.
    for check, kind in ((_is_mp3, MP3), (_is_m4a, M4A), (_is_ogg, OGG)):
        try:
            if check(data):
                return kind
        except ValueError:
            pass
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"PK\x03\x04"):  # the local header at offset 0
        return _office(data)
    # Last, because it matches the most.
    return TEXT if _is_text(data) else None


def sniff(data: bytes) -> FileType | None:
    """The type of the content, or None when it is not accepted."""
    try:
        return _sniff(data)
    except Exception:  # noqa: BLE001 - parsers raise many types on hostile input
        return None


# ---------------------------------------------------------------- names
MAX_STEM_CHARS = 100
MAX_STEM_BYTES = 180
_DROPPED_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Cn")
_JOINERS = "‌‍"  # Persian and emoji need them
_FORBIDDEN = '<>:"|?*'


def _kept(char: str) -> bool:
    if char in _FORBIDDEN:
        return False
    return char in _JOINERS or unicodedata.category(char) not in _DROPPED_CATEGORIES


def clean_name(raw: str | None, extension: str) -> str:
    """The label of an upload as the file's name, with the extension of its content. Never a
    reason to refuse."""
    name = re.split(r"[/\\]", raw or "")[-1]
    name = unicodedata.normalize("NFC", name)
    name = "".join(char for char in name if _kept(char))
    name = " ".join(name.split()).strip(". ")
    if "." in name:
        name = name.rsplit(".", 1)[0]
    name = name[:MAX_STEM_CHARS]
    # Whole characters only: a cut inside one is dropped.
    name = name.encode("utf-8")[:MAX_STEM_BYTES].decode("utf-8", "ignore")
    return f"{name.strip('. ') or 'file'}.{extension}"
