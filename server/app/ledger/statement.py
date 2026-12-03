"""Statement PDFs (ADR-0007, "Statements"): a pure renderer, no database and no clock.

The callers (``app/ledger/statements.py``) pick what a caller may see; this module only draws
it. Persian text is shaped (joined letters) and put in visual order here, because the PDF
format has no shaping of its own. Numbers use Persian digits when the language is ``fa``.
Nothing here logs amounts, names or notes.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

Lang = Literal["fa", "en"]

_FONTS = Path(__file__).parent / "fonts"
_REGULAR, _BOLD = "Vazirmatn", "Vazirmatn-Bold"
_MARGIN = 40.0
_ROW = 17.0
_PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

# Rows a statement may hold: a sheet is 40 rows, so this is about 75 sheets in all.
MAX_ROWS = 3_000


@dataclass(frozen=True)
class Column:
    """``weight`` is the share of the table width; the first column sits at the right in fa."""

    title: str
    weight: float
    align: Literal["start", "end"] = "start"


@dataclass(frozen=True)
class Section:
    title: str
    columns: list[Column]
    rows: list[list[str]]
    empty: str


@dataclass(frozen=True)
class Page:
    """One person's statement: a heading, key lines, then tables. It may take several sheets."""

    heading: str
    lines: list[tuple[str, str]] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    pdfmetrics.registerFont(TTFont(_REGULAR, str(_FONTS / "Vazirmatn-Regular.ttf")))
    pdfmetrics.registerFont(TTFont(_BOLD, str(_FONTS / "Vazirmatn-Bold.ttf")))


def digits(text: str, lang: Lang) -> str:
    return text.translate(_PERSIAN_DIGITS) if lang == "fa" else text


def money(amount: int, lang: Lang) -> str:
    """``1,234,567`` (Persian digits in fa); a minus sign stays in front."""
    return digits(f"{amount:,}", lang)


def to_jalali(day: date) -> tuple[int, int, int]:
    """The Solar Hijri date of a Gregorian day (the common 33-year arithmetic algorithm)."""
    gy = day.year - 1600
    gm = day.month - 1
    gd = day.day - 1
    g_days = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    g_day_no = 365 * gy + (gy + 3) // 4 - (gy + 99) // 100 + (gy + 399) // 400
    g_day_no += g_days[gm] + gd
    if gm > 1 and ((day.year % 4 == 0 and day.year % 100 != 0) or day.year % 400 == 0):
        g_day_no += 1
    j_day_no = g_day_no - 79
    j_np = j_day_no // 12053
    j_day_no %= 12053
    jy = 979 + 33 * j_np + 4 * (j_day_no // 1461)
    j_day_no %= 1461
    if j_day_no >= 366:
        jy += (j_day_no - 1) // 365
        j_day_no = (j_day_no - 1) % 365
    month_lengths = [31] * 6 + [30] * 5 + [29]
    jm = 0
    while jm < 11 and j_day_no >= month_lengths[jm]:
        j_day_no -= month_lengths[jm]
        jm += 1
    return jy, jm + 1, j_day_no + 1


def day_text(moment: datetime | date, lang: Lang) -> str:
    """``1405/09/11`` in fa, ``2026-12-02`` otherwise. Dates are shown in UTC."""
    day = moment.date() if isinstance(moment, datetime) else moment
    if lang == "fa":
        jy, jm, jd = to_jalali(day)
        return digits(f"{jy:04d}/{jm:02d}/{jd:02d}", lang)
    return day.isoformat()


@lru_cache(maxsize=8192)
def _shape(text: str, lang: Lang) -> str:
    """Logical text to what is drawn left to right."""
    if lang != "fa":
        return text
    return get_display(arabic_reshaper.reshape(text), base_dir="R")


def _fit(text: str, font: str, size: float, width: float, lang: Lang) -> str:
    """The shaped text, cut with an ellipsis when it is wider than ``width``."""
    return _shape(_cut(text, font, size, width, lang), lang)


def _cut(text: str, font: str, size: float, width: float, lang: Lang) -> str:
    """Logical text cut with an ellipsis to ``width``.

    Shaping is the slow part, so the text is first cut to what could fit at all (no glyph is
    narrower than 0.15 em), then the cut is found by bisection: a few passes per long cell.
    """
    most = int(width / (size * 0.15)) + 1
    clipped = len(text) > most
    text = text[:most]
    if not clipped and pdfmetrics.stringWidth(_shape(text, lang), font, size) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if pdfmetrics.stringWidth(_shape(text[:middle] + "…", lang), font, size) <= width:
            low = middle
        else:
            high = middle - 1
    return text[:low] + "…"


class _Drawer:
    def __init__(self, title: str, footer: str, lang: Lang) -> None:
        _register_fonts()
        self.buffer = BytesIO()
        self.canvas = Canvas(self.buffer, pagesize=A4, pageCompression=1)
        self.canvas.setTitle(title)
        self.canvas.setAuthor("Dongino")
        self.footer = footer
        self.lang = lang
        self.width, self.height = A4
        self.y = 0.0
        self.sheets = 0

    def _text(self, x: float, text: str, font: str, size: float, align: str) -> None:
        self.canvas.setFont(font, size)
        shaped = _shape(text, self.lang)
        if align == "right":
            self.canvas.drawRightString(x, self.y, shaped)
        else:
            self.canvas.drawString(x, self.y, shaped)

    def _start_end(self) -> tuple[float, float]:
        """x of the start and of the end of a line: right then left in fa."""
        left, right = _MARGIN, self.width - _MARGIN
        return (right, left) if self.lang == "fa" else (left, right)

    def new_sheet(self, heading: str) -> None:
        if self.sheets:
            self._finish_sheet()
            self.canvas.showPage()
        self.sheets += 1
        self.y = self.height - _MARGIN - 6
        start, _ = self._start_end()
        self._text(
            start,
            _cut(heading, _BOLD, 15, self.width - 2 * _MARGIN, self.lang),
            _BOLD,
            15,
            "right" if self.lang == "fa" else "left",
        )
        self.y -= 26

    def _finish_sheet(self) -> None:
        self.canvas.setFont(_REGULAR, 8)
        self.canvas.setFillGray(0.45)
        shaped = _shape(self.footer, self.lang)
        self.canvas.drawCentredString(self.width / 2, _MARGIN - 18, shaped)
        number = digits(str(self.sheets), self.lang)
        self.canvas.drawCentredString(self.width / 2, _MARGIN - 29, number)
        self.canvas.setFillGray(0)

    def room(self, rows: int, heading: str) -> None:
        if self.y - rows * _ROW < _MARGIN + 10:
            self.new_sheet(heading)

    def line(self, label: str, value: str) -> None:
        start, _ = self._start_end()
        right = self.lang == "fa"
        sign = -1 if right else 1
        self.canvas.setFont(_REGULAR, 10)
        shaped = _fit(label, _REGULAR, 10, 300, self.lang)
        if right:
            self.canvas.drawRightString(start, self.y, shaped)
        else:
            self.canvas.drawString(start, self.y, shaped)
        self.canvas.setFont(_BOLD, 10)
        value_shaped = _fit(value, _BOLD, 10, self.width - 2 * _MARGIN - 310, self.lang)
        if right:
            self.canvas.drawRightString(start + sign * 310, self.y, value_shaped)
        else:
            self.canvas.drawString(start + sign * 310, self.y, value_shaped)
        self.y -= _ROW

    def section(self, heading: str, section: Section) -> None:
        self.y -= 8
        self.room(3, heading)
        start, end = self._start_end()
        align = "right" if self.lang == "fa" else "left"
        self._text(start, section.title, _BOLD, 11, align)
        self.y -= _ROW
        if not section.rows:
            self._text(start, section.empty, _REGULAR, 9, align)
            self.y -= _ROW
            return
        total = sum(c.weight for c in section.columns)
        span = abs(end - start)
        edges = []
        used = 0.0
        for column in section.columns:
            cell = span * column.weight / total
            # The column's own area runs from its start edge, measured in the reading direction.
            edges.append((used, cell, column))
            used += cell

        def draw_row(cells: list[str], font: str) -> None:
            for (offset, cell_width, column), text in zip(edges, cells, strict=True):
                inner = cell_width - 6
                fitted = _fit(text, font, 8.5, inner, self.lang)
                self.canvas.setFont(font, 8.5)
                if self.lang == "fa":
                    right = start - offset - 3
                    if column.align == "start":
                        self.canvas.drawRightString(right, self.y, fitted)
                    else:
                        self.canvas.drawString(right - inner, self.y, fitted)
                else:
                    left = start + offset + 3
                    if column.align == "start":
                        self.canvas.drawString(left, self.y, fitted)
                    else:
                        self.canvas.drawRightString(left + inner, self.y, fitted)
            self.y -= _ROW

        def header() -> None:
            self.canvas.setFillGray(0.92)
            self.canvas.rect(_MARGIN, self.y - 4, self.width - 2 * _MARGIN, _ROW, stroke=0, fill=1)
            self.canvas.setFillGray(0)
            draw_row([c.title for c in section.columns], _BOLD)

        header()
        for row in section.rows:
            if self.y < _MARGIN + 14:
                self.new_sheet(heading)
                header()
            draw_row(row, _REGULAR)
            self.canvas.setStrokeGray(0.85)
            self.canvas.line(_MARGIN, self.y + _ROW - 5, self.width - _MARGIN, self.y + _ROW - 5)

    def finish(self) -> bytes:
        if not self.sheets:
            self.new_sheet("")
        self._finish_sheet()
        self.canvas.save()
        return self.buffer.getvalue()


def render_pdf(title: str, footer: str, pages: list[Page], lang: Lang = "fa") -> bytes:
    """One document: every ``Page`` starts on a new sheet and may continue on more."""
    if sum(len(s.rows) for p in pages for s in p.sections) > MAX_ROWS:
        raise ValueError("too many rows for one statement")
    drawer = _Drawer(title, footer, lang)
    for page in pages:
        drawer.new_sheet(page.heading)
        for label, value in page.lines:
            drawer.room(1, page.heading)
            drawer.line(label, value)
        for section in page.sections:
            drawer.section(page.heading, section)
    return drawer.finish()
