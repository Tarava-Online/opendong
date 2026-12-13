"""The type of a shared file, its name and what a shared photo keeps (ADR-0009). No database."""

import io
import zipfile

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from app.events import filetypes
from app.events.filetypes import clean_name, sniff
from app.events.photos import process_photo
from app.me.images import UnsupportedImage

# MPEG 1 layer III, 128 kbit/s, 44.1 kHz: frames of 417 bytes.
FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413
SECRET = "do-not-keep-this"


def id3(size: int = 10) -> bytes:
    syncsafe = bytes((size >> shift) & 0x7F for shift in (21, 14, 7, 0))
    return b"ID3\x04\x00\x00" + syncsafe + b"\x01" * size


def box(kind: bytes, payload: bytes) -> bytes:
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def m4a(*handlers: bytes) -> bytes:
    traks = b"".join(
        box(b"trak", box(b"mdia", box(b"hdlr", b"\x00" * 8 + handler + b"\x00" * 13)))
        for handler in handlers
    )
    return box(b"ftyp", b"M4A \x00\x00\x00\x00") + box(b"moov", traks)


def ogg_page(payload: bytes, flags: int = 2, serial: int = 1) -> bytes:
    header = b"OggS\x00" + bytes([flags]) + b"\x00" * 8 + serial.to_bytes(4, "little")
    return header + b"\x00" * 8 + bytes([1, len(payload)]) + payload


def zipped(*names: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return out.getvalue()


OFFICE = ("[Content_Types].xml", "word/document.xml")


@pytest.mark.parametrize(
    ("data", "extension"),
    [
        (b"\xff\xd8\xff\xe0rest", "jpg"),
        (b"\x89PNG\r\n\x1a\nrest", "jpg"),
        (b"RIFF\x00\x00\x00\x00WEBPrest", "jpg"),
        (FRAME * 3, "mp3"),
        (id3() + b"\x00" * 50 + FRAME * 3, "mp3"),
        (m4a(b"soun"), "m4a"),
        (ogg_page(b"OpusHead....") + ogg_page(b"data", flags=0), "ogg"),
        (ogg_page(b"\x01vorbis...."), "ogg"),
        (b"%PDF-1.7\n\x00binary", "pdf"),
        (zipped(*OFFICE), "docx"),
        (zipped("[Content_Types].xml", "xl/workbook.xml"), "xlsx"),
        (zipped("[Content_Types].xml", "ppt/presentation.xml"), "pptx"),
        ("\ufeffسلام\r\n\tمتن".encode(), "txt"),
        (b"ID3 is a tag format", "txt"),
    ],
)
def test_accepted_content(data: bytes, extension: str) -> None:
    kind = sniff(data)
    assert kind is not None and kind.extension == extension


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x7fELF\x02\x01\x01\x00\x00",
        b"MZ\x90\x00\x03\x00\x00\x00",
        b"\xca\xfe\xba\xbe\x00\x00\x00\x41",
        b"dex\n035\x00",
        FRAME * 2,
        m4a(b"soun", b"vide"),
        m4a(b"vide"),
        m4a(),
        m4a(b"soun") + b"\x00\x00",
        ogg_page(b"\x80theora...."),
        ogg_page(b"OpusHead") + ogg_page(b"\x80theora", serial=2),
        ogg_page(b"OpusHead") + b"trailing\x00",
        zipped("a.txt"),
        zipped("[Content_Types].xml", "a.xml"),
        zipped(*OFFICE, "word/vbaProject.bin"),
        zipped(*OFFICE, "AndroidManifest.xml"),
        zipped(*OFFICE, "classes2.dex"),
        zipped(*OFFICE, "META-INF/MANIFEST.MF"),
        zipped(*OFFICE, "word/embeddings/tool.apk"),
        b"PK\x03\x04 broken",
        b"junk" + zipped(*OFFICE),
        b"text with a \x00 byte",
        b"escape \x1b[31m",
        "next line \u0085".encode(),
        b"latin-1 \xe9",
    ],
)
def test_refused_content(data: bytes) -> None:
    assert sniff(data) is None


def test_at_most_four_id3_tags() -> None:
    assert sniff(id3() * 4 + FRAME * 3) == filetypes.MP3
    assert sniff(id3() * 5 + FRAME * 3) is None


def test_too_many_zip_entries_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(filetypes, "_MAX_ENTRIES", 3)
    assert sniff(zipped(*OFFICE, "a")) is not None
    assert sniff(zipped(*OFFICE, "a", "b")) is None


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("invoice.apk", "invoice.pdf"),
        ("../../etc/passwd", "passwd.pdf"),
        ("C:\\Users\\me\\a.txt", "a.pdf"),
        (None, "file.pdf"),
        (" ... ", "file.pdf"),
        (".hidden", "hidden.pdf"),
        ("a\u202ecod.exe", "acod.pdf"),
        ('a<b>:"|?*c.txt', "abc.pdf"),
        ("  my   trip  .txt", "my trip.pdf"),
        ("می\u200cروم.doc", "می\u200cروم.pdf"),
        ("a\x00b\nc", "abc.pdf"),
        ("x" * 300, "x" * 100 + ".pdf"),
        ("ع" * 300, "ع" * 90 + ".pdf"),
        ("cafe\u0301", "café.pdf"),
    ],
)
def test_clean_name(raw: str | None, name: str) -> None:
    assert clean_name(raw, "pdf") == name


def photo_with_metadata() -> bytes:
    exif = Image.Exif()
    exif[0x010F] = SECRET  # camera make
    exif[0x0112] = 6  # turned by 90 degrees
    exif[0x0132] = "2026:01:02 03:04:05"
    exif[0x8769] = {
        0x9003: "2026:01:02 03:04:00",
        0x9011: "+03:30",
        0xA430: SECRET,  # camera owner
        0x9286: SECRET.encode(),  # user comment
    }
    exif[0x8825] = {
        1: "N",
        2: (IFDRational(35, 1), IFDRational(41, 1), IFDRational(2150, 100)),
    }
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (1, 2, 3)).save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue() + b"trailing " + SECRET.encode()


def test_a_photo_keeps_only_where_and_when() -> None:
    photo = process_photo(photo_with_metadata())
    assert SECRET.encode() not in photo.data
    image = Image.open(io.BytesIO(photo.data))
    assert image.size == (30, 40)  # the orientation is applied
    exif = image.getexif()
    assert set(exif) == {0x0112, 0x0132, 0x8769, 0x8825}
    assert exif[0x0112] == 1 and exif[0x0132] == "2026:01:02 03:04:05"
    assert exif.get_ifd(0x8769) == {0x9003: "2026:01:02 03:04:00", 0x9011: "+03:30"}
    gps = exif.get_ifd(0x8825)
    assert gps[1] == "N" and [float(v) for v in gps[2]] == [35.0, 41.0, 21.5]
    assert b"Exif" not in photo.preview and len(photo.preview) <= 3072


def test_a_photo_without_metadata_gets_only_the_orientation() -> None:
    out = io.BytesIO()
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(out, "PNG")
    photo = process_photo(out.getvalue())
    image = Image.open(io.BytesIO(photo.data))
    assert dict(image.getexif()) == {0x0112: 1}
    assert image.getpixel((5, 5)) == (255, 255, 255)  # transparency turns white


def test_unreadable_metadata_is_dropped_not_refused() -> None:
    out = io.BytesIO()
    Image.new("RGB", (10, 10)).save(out, "JPEG", exif=b"Exif\x00\x00garbage")
    image = Image.open(io.BytesIO(process_photo(out.getvalue()).data))
    assert dict(image.getexif()) == {0x0112: 1}


def test_a_broken_photo_is_refused() -> None:
    with pytest.raises(UnsupportedImage):
        process_photo(b"\xff\xd8\xff" + b"\x00" * 50)
