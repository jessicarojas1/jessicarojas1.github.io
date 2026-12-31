"""Upload checks: type sniffing and optional ClamAV scanning."""

from __future__ import annotations

import io
import re
import socket
import struct

from PIL import Image

from app.core.config import settings
from app.core.errors import AppError, invalid

ATTACHMENT_TYPES: dict[str, tuple[str, tuple[bytes, ...]]] = {
    "pdf": ("application/pdf", (b"%PDF-",)),
    "png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    "jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    "jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        (b"PK\x03\x04",),
    ),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", (b"PK\x03\x04",)),
}


def clean_filename(name: str | None, default: str = "document") -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", base).strip(" .")
    return base[:180] or default


def check_size(data: bytes) -> None:
    if not data:
        raise invalid("empty_file", "This file is empty.")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise AppError(413, "too_large", f"Files can be at most {settings.max_upload_mb} MB.")


def attachment_type(filename: str, data: bytes) -> str:
    extension = filename.rsplit(".", 1)[-1].lower()
    known = ATTACHMENT_TYPES.get(extension)
    if known is None or not data.startswith(known[1]):
        raise invalid("file_type", "Attach a PDF, PNG, JPEG, Word or Excel file.")
    return known[0]


def malware(data: bytes) -> None:
    """Scan with ClamAV when configured. Fails closed: an unreachable scanner blocks uploads."""
    if not settings.clamav_host:
        return
    try:
        address = (settings.clamav_host, settings.clamav_port)
        with socket.create_connection(address, timeout=60) as s:
            s.sendall(b"zINSTREAM\0")
            view = memoryview(data)
            for i in range(0, len(data), 65536):
                piece = view[i : i + 65536]
                s.sendall(struct.pack("!I", len(piece)))
                s.sendall(piece)
            s.sendall(struct.pack("!I", 0))
            reply = b""
            while not reply.endswith(b"\0"):
                got = s.recv(4096)
                if not got:
                    break
                reply += got
    except OSError as exc:
        raise AppError(
            503, "scanner_unavailable", "The malware scanner is unavailable. Try again later."
        ) from exc
    text = reply.rstrip(b"\0").decode(errors="replace")
    if text.endswith("FOUND"):
        raise invalid("malware", "This file was refused because it contains malware.")
    if not text.endswith("OK"):
        raise AppError(503, "scanner_error", "The malware scanner could not check this file.")


def signature_image(data: bytes) -> bytes:
    """Decode and re-encode an image, which drops metadata and anything hidden in the file."""
    if len(data) > 2 * 1024 * 1024:
        raise invalid("image_size", "Signature images can be at most 2 MB.")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as img:
            if img.width > 4000 or img.height > 4000 or img.width < 10 or img.height < 5:
                raise invalid("image_size", "Use an image between 10 and 4000 pixels wide.")
            rgba = img.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise invalid("image_type", "Use a PNG or JPEG image.") from exc
    colors = rgba.convert("RGB").getextrema()
    if rgba.getchannel("A").getextrema()[1] == 0 or (
        rgba.getchannel("A").getextrema()[0] == 255 and all(lo == hi for lo, hi in colors)
    ):
        raise invalid("image_blank", "The signature is blank.")
    # Cut the empty margin, so the mark fills its field instead of printing tiny.
    ink = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    ink.alpha_composite(rgba)
    box = ink.convert("L").point(lambda v: 255 if v < 245 else 0).getbbox()
    if box is None:
        raise invalid("image_blank", "The signature is blank.")
    rgba = rgba.crop(box)
    rgba.thumbnail((1200, 600))
    out = io.BytesIO()
    rgba.save(out, "PNG")
    return out.getvalue()
