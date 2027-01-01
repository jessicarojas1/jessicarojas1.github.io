"""Second factor for password sign-in: authenticator app codes (RFC 6238) and recovery codes."""

from __future__ import annotations

import base64
import io
import os
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import qrcode
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.crypto import digest, open_bytes, same, seal_bytes
from app.models import Organization, Passkey, User

STEP = 30
RECOVERY_CODES = 10
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # without I, O, 0 and 1
SINGLE_FACTOR = {"password", "emergency"}


def applies(user: User) -> bool:
    return bool(user.password_hash) and settings.local_login and user.kind != "service"


def setup_required(db: Session, user: User, auth_method: str) -> bool:
    """Single sign-on is not affected: there the identity provider asks for the second factor."""
    if auth_method not in SINGLE_FACTOR or user.totp_enabled_at:
        return False
    return bool(db.get_one(Organization, user.org_id).settings.get("require_mfa"))


def begin(user: User, issuer: str) -> dict[str, str]:
    """Store a new secret that counts only after the person proved that their app has it."""
    secret = os.urandom(20)
    user.totp_secret, user.totp_step = seal_bytes(secret, f"totp:{user.id}"), 0
    key = base64.b32encode(secret).decode()
    label = quote(f"{issuer}:{user.email}", safe="")
    uri = f"otpauth://totp/{label}?{urlencode({'secret': key, 'issuer': issuer})}"
    buffer = io.BytesIO()
    qrcode.make(uri, box_size=6, border=3).save(buffer, format="PNG")
    picture = base64.b64encode(buffer.getvalue()).decode()
    return {"key": key, "uri": uri, "qr": f"data:image/png;base64,{picture}"}


def check_app_code(user: User, code: str) -> bool:
    """Accept the current code and one step around it for clocks that differ. Each works once."""
    if not user.totp_secret or not (len(code) == 6 and code.isascii() and code.isdigit()):
        return False
    totp = TOTP(open_bytes(user.totp_secret, f"totp:{user.id}"), 6, SHA1(), STEP)
    now = int(datetime.now(UTC).timestamp()) // STEP
    for step in (now, now - 1, now + 1):
        if step > user.totp_step and same(totp.generate(step * STEP).decode(), code):
            user.totp_step = step
            return True
    return False


def _clean(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def check(user: User, code: str) -> str | None:
    """Which kind of code this is, or None when it is wrong. The caller holds the user's lock."""
    if check_app_code(user, "".join(code.split())):
        return "app"
    hashed = digest(f"recovery:{user.id}:{_clean(code)}")
    if hashed in user.recovery_codes:
        user.recovery_codes = [h for h in user.recovery_codes if h != hashed]
        return "recovery"
    return None


def new_recovery_codes(user: User) -> list[str]:
    """80 random bits each, so a plain hash is enough. Shown once."""
    codes = ["".join(secrets.choice(ALPHABET) for _ in range(16)) for _ in range(RECOVERY_CODES)]
    user.recovery_codes = [digest(f"recovery:{user.id}:{c}") for c in codes]
    return ["-".join(c[i : i + 4] for i in range(0, 16, 4)) for c in codes]


def clear(db: Session, user: User) -> None:
    """Passkeys go too: they may be on the lost device, and depend on two-step sign-in."""
    db.execute(delete(Passkey).where(Passkey.user_id == user.id))
    user.totp_secret, user.totp_enabled_at, user.totp_step = None, None, 0
    user.recovery_codes = []
