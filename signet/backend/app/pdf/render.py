"""Render field values to small single-page PDFs that become widget appearance streams.

Coordinates here are display coordinates: the caller applies page rotation through the
appearance matrix, so text is always upright as the reader sees the page.
"""

from __future__ import annotations

import base64
import io
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
FONT, FONT_BOLD = "SignetSans", "SignetSans-Bold"
CHECK_TYPES = {"checkbox", "radio"}
IMAGE_TYPES = {"signature", "initials", "stamp"}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class UnsupportedCharacters(ValueError):
    pass


@lru_cache(maxsize=1)
def register_fonts() -> None:
    pdfmetrics.registerFont(TTFont(FONT, str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(FONT_DIR / "DejaVuSans-Bold.ttf")))


def check_glyphs(text: str) -> None:
    """Refuse text the embedded font cannot draw instead of printing empty boxes."""
    register_fonts()
    glyphs = pdfmetrics.getFont(FONT).face.charToGlyph
    missing = sorted({c for c in text if c not in "\r\n\t" and ord(c) not in glyphs})
    if missing:
        raise UnsupportedCharacters(f"The document font has no glyph for: {' '.join(missing[:10])}")


def _color(value: str | None) -> tuple[float, float, float]:
    v = value if value and _HEX.match(value) else "#111827"
    return tuple(int(v[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def wrap_text(text: str, font: str, size: float, width: float) -> list[str]:
    lines: list[str] = []
    for para in text.replace("\r\n", "\n").split("\n"):
        current = ""
        for word in para.split(" "):
            trial = f"{current} {word}" if current else word
            if pdfmetrics.stringWidth(trial, font, size) <= width:
                current = trial
                continue
            if current:
                lines.append(current)
            current = word
            while pdfmetrics.stringWidth(current, font, size) > width and len(current) > 1:
                cut = len(current) - 1
                while cut > 1 and pdfmetrics.stringWidth(current[:cut], font, size) > width:
                    cut -= 1
                lines.append(current[:cut])
                current = current[cut:]
        lines.append(current)
    return lines


def _draw_text(c: Canvas, field: dict[str, Any], text: str, w: float, h: float) -> None:
    check_glyphs(text)
    size = float(field.get("font_size") or 11)
    pad = 2.0
    multiline = field["type"] in {"multiline", "comments"}
    if multiline:
        lines = wrap_text(text, FONT, size, w - 2 * pad)
        while size > 4 and len(lines) * size * 1.2 > h - pad:
            size -= 0.5
            lines = wrap_text(text, FONT, size, w - 2 * pad)
    else:
        lines = [text.replace("\n", " ")]
        while size > 4 and (
            pdfmetrics.stringWidth(lines[0], FONT, size) > w - 2 * pad or size * 1.15 > h
        ):
            size -= 0.5
    c.setFillColorRGB(*_color(field.get("color")))
    c.setFont(FONT, size)
    y = h - size - pad if multiline else (h - size) / 2 + size * 0.2
    align = field.get("align") or "left"
    for line in lines:
        if align == "right":
            c.drawRightString(w - pad, y, line)
        elif align == "center":
            c.drawCentredString(w / 2, y, line)
        else:
            c.drawString(pad, y, line)
        y -= size * 1.2


def _draw_check(c: Canvas, field: dict[str, Any], checked: bool, w: float, h: float) -> None:
    side = min(w, h) - 2
    x, y = (w - side) / 2, (h - side) / 2
    c.setLineWidth(0.8)
    c.setStrokeColorRGB(*_color(field.get("color")))
    c.setFillColorRGB(*_color(field.get("color")))
    if field["type"] == "radio":
        c.circle(w / 2, h / 2, side / 2)
        if checked:
            c.circle(w / 2, h / 2, side / 4, fill=1)
        return
    c.rect(x, y, side, side)
    if checked:
        c.setLineWidth(max(1.2, side / 9))
        c.lines(
            [
                (x + side * 0.2, y + side * 0.5, x + side * 0.42, y + side * 0.26),
                (x + side * 0.42, y + side * 0.26, x + side * 0.8, y + side * 0.76),
            ]
        )


def _draw_image(c: Canvas, field: dict[str, Any], w: float, h: float) -> None:
    caption: list[str] = field.get("caption") or []
    size = min(5.5, max(3.2, h / 9))
    strip = len(caption) * size * 1.2 + (1 if caption else 0)
    if strip > h * 0.45:
        caption, strip = [], 0
    if field.get("image"):
        img = ImageReader(io.BytesIO(base64.b64decode(field["image"])))
        c.drawImage(
            img, 1, strip + 0.5, width=w - 2, height=max(1, h - strip - 1),
            preserveAspectRatio=True, anchor="w", mask="auto",
        )  # fmt: skip
    if caption:
        c.setFillColorRGB(0.29, 0.33, 0.39)
        y = strip - size
        for line in caption:
            check_glyphs(line)
            fit = size
            while fit > 2.5 and pdfmetrics.stringWidth(line, FONT, fit) > w - 2:
                fit -= 0.2
            c.setFont(FONT, fit)
            c.drawString(1, y, line)
            y -= size * 1.2


def appearance_pdf(field: dict[str, Any], w: float, h: float) -> bytes:
    """One page of exactly ``w`` by ``h`` points holding the drawn value."""
    register_fonts()
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(w, h), invariant=1)
    kind, value = field["type"], field.get("value")
    if kind in IMAGE_TYPES or field.get("image"):
        _draw_image(c, field, w, h)
    elif kind in CHECK_TYPES:
        _draw_check(c, field, bool(value) and value != "false", w, h)
    elif value not in (None, ""):
        _draw_text(c, field, str(value), w, h)
    c.showPage()
    c.save()
    return buf.getvalue()
