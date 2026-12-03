"""HTML alternative of the mail texts, in the app's theme (docs/design/tokens.md).

Mail clients drop stylesheets and web fonts, so the layout is tables with inline styles and
system fonts. No links and nothing loaded from outside: the only image is the logo, sent
inside the message (``cid:``).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from pathlib import Path

BRAND = "Open Dong"
LOGO_CID = "logo@opendong"
LOGO_PATH = Path(__file__).with_name("logo.png")

_FONT = "font-family:Vazirmatn,Tahoma,'Segoe UI',Arial,sans-serif;"

# Dark values of the same tokens, for clients that honour prefers-color-scheme.
_DARK = """
@media (prefers-color-scheme: dark) {
  .page { background:#161312 !important; }
  .card { background:#221f1e !important; border-color:#504440 !important; }
  .ink { color:#e9e1de !important; }
  .muted { color:#d4c3bd !important; }
  .brand { color:#e6bead !important; }
  .line { border-color:#504440 !important; }
  .code { background:#005f3f !important; color:#beffdb !important; }
  .warn { background:#93000a !important; color:#ffdad6 !important; }
}
"""


@dataclass(frozen=True)
class Section:
    """One language of a message."""

    title: str
    lines: Sequence[str]  # normal text
    notes: Sequence[str] = ()  # smaller, muted
    warning: str | None = None  # "if this was not you"


def _paragraph(text: str, css: str, size: int, colour: str) -> str:
    return (
        f'<p class="{css}" style="margin:0 0 8px;{_FONT}font-size:{size}px;line-height:1.8;'
        f'color:{colour};">{escape(text)}</p>'
    )


def _section(section: Section, *, rtl: bool, between: str = "") -> str:
    """``between`` (the code box) goes after the normal text and before the notes."""
    direction, align, lang = ("rtl", "right", "fa") if rtl else ("ltr", "left", "en")
    tag, size = ("h1", 20) if rtl else ("h2", 16)
    parts = [
        f'<{tag} class="ink" style="margin:0 0 8px;{_FONT}font-size:{size}px;line-height:1.6;'
        f'font-weight:700;color:#1e1b1a;">{escape(section.title)}</{tag}>'
    ]
    parts += [_paragraph(line, "ink", 14, "#1e1b1a") for line in section.lines]
    parts.append(between)
    parts += [_paragraph(note, "muted", 12, "#504440") for note in section.notes]
    if section.warning:
        parts.append(
            f'<div class="warn" style="margin:8px 0 0;padding:12px 16px;border-radius:12px;'
            f"background:#ffdad6;color:#410002;{_FONT}font-size:13px;line-height:1.8;"
            f'font-weight:600;">{escape(section.warning)}</div>'
        )
    return (
        f'<div dir="{direction}" lang="{lang}" style="direction:{direction};'
        f'text-align:{align};">{"".join(parts)}</div>'
    )


def _code_box(code: str) -> str:
    return (
        '<div dir="ltr" class="code" style="direction:ltr;text-align:center;margin:8px 0 16px;'
        "padding:16px 8px;border-radius:16px;background:#a9d3bc;color:#002a1a;"
        "font-family:'SFMono-Regular',Consolas,'Roboto Mono',monospace;font-size:32px;"
        'line-height:1.3;font-weight:700;letter-spacing:8px;">'
        f"{escape(code)}</div>"
    )


def render(fa: Section, en: Section, *, code: str | None = None) -> str:
    """A whole message: Persian, then English. The code (if any) appears once, in the
    Persian part, right under the sentence that introduces it."""
    preheader = escape(fa.lines[0].rstrip(":"))
    box = _code_box(code) if code else ""
    return f"""<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{BRAND}</title>
<style>{_DARK}</style>
</head>
<body class="page" style="margin:0;padding:0;background:#faf2ef;">
<div style="display:none;max-height:0;overflow:hidden;">{preheader}</div>
<table role="presentation" class="page" width="100%" cellpadding="0" cellspacing="0" border="0"
 style="background:#faf2ef;">
<tr><td align="center" style="padding:24px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
 style="max-width:440px;">
<tr><td align="center" style="padding:0 0 16px;">
<img src="cid:{LOGO_CID}" width="64" height="64" alt=""
 style="display:block;margin:0 auto 8px;border:0;">
<div class="brand" dir="ltr"
 style="{_FONT}font-size:20px;font-weight:700;color:#432a1e;">{BRAND}</div>
</td></tr>
<tr><td class="card" dir="rtl" style="padding:24px;background:#ffffff;border:1px solid #d4c3bd;
border-radius:20px;direction:rtl;text-align:right;">
{_section(fa, rtl=True, between=box)}
<div class="line" style="border-top:1px solid #d4c3bd;margin:16px 0;"></div>
{_section(en, rtl=False)}
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
