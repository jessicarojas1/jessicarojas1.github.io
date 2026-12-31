"""Upload checks: type sniffing and optional ClamAV scanning."""

from __future__ import annotations

import re
import socket
import struct

from app.core.config import settings
from app.core.errors import AppError, invalid
from app.pdf import sandbox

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
    """A clean PNG of an uploaded signature or logo. Decoding happens in the sandbox."""
    if len(data) > 2 * 1024 * 1024:
        raise invalid("image_size", "Images can be at most 2 MB.")
    _, out = sandbox.run("clean_image", data, want_output=True)
    assert out is not None
    return out
