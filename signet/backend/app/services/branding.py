"""How an organization looks in files and emails."""

from __future__ import annotations

import base64
import binascii
import io
from typing import Any

from reportlab.platypus import Image

from app.core.errors import AppError
from app.models import Organization

from . import scanning

DEFAULT_ACCENT = "#1d4ed8"


def ink_on(accent: str) -> str:
    """White or near-black, whichever stays readable on the accent colour."""
    parts = [int(accent[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    light = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#ffffff" if 1.05 / (light + 0.05) >= 4.5 else "#000000"


def heading_on_white(accent: str) -> str:
    """The accent as text on paper, or near-black when it is too light to read."""
    return accent if ink_on(accent) == "#ffffff" else "#000000"


def uploaded_logo(org: Organization) -> bytes | None:
    """The uploaded logo as a clean PNG. Web addresses are never fetched for a document."""
    logo = (org.settings.get("branding") or {}).get("logo_url") or ""
    if not logo.startswith(("data:image/png", "data:image/jpeg")):
        return None
    try:
        return scanning.signature_image(base64.b64decode(logo.split(",", 1)[1]))
    except (AppError, binascii.Error, IndexError):
        return None


def pdf_logo(org: Organization, max_width: float, max_height: float) -> Any | None:
    data = uploaded_logo(org)
    if data is None:
        return None
    image = Image(io.BytesIO(data))
    scale = min(max_width / image.imageWidth, max_height / image.imageHeight)
    image.drawWidth, image.drawHeight = image.imageWidth * scale, image.imageHeight * scale
    image.hAlign = "LEFT"
    return image
