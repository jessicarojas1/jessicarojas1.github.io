"""Passkeys (WebAuthn): sign in with a device's own key, which a false website cannot use.

A passkey is an addition to the authenticator app, which stays as the way back in when a device is
lost. It proves possession of the device and a fingerprint, face or PIN, so it needs no code.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import webauthn
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.core.config import settings
from app.core.crypto import digest, new_token, open_json, seal_json
from app.core.errors import AppError, conflict, invalid
from app.models import LoginState, Passkey, User

from . import mfa

log = logging.getLogger("signet.passkeys")
LIMIT = 10
MINUTES = 5


def _site() -> str:
    return urlsplit(settings.base_url).hostname or ""


def available() -> bool:
    """Browsers tie passkeys to a name and refuse them for a bare address."""
    try:
        ipaddress.ip_address(_site())
    except ValueError:
        return settings.local_login
    return False


def _require() -> None:
    if not available():
        raise AppError(404, "passkeys_off", "Passkeys are not available here.")


def _remember(db: Session, purpose: str, challenge: bytes, **data: Any) -> str:
    """Store a challenge that can be answered once. Returns the key to it."""
    now, token = datetime.now(UTC), new_token()
    db.execute(delete(LoginState).where(LoginState.expires_at < now))
    sealed = seal_json({"challenge": bytes_to_base64url(challenge), **data}, purpose)
    db.add(LoginState(state_hash=digest(token), secret=sealed,
                      expires_at=now + timedelta(minutes=MINUTES)))  # fmt: skip
    return token


def _recall(db: Session, purpose: str, token: str) -> dict[str, Any]:
    gone = AppError(410, "passkey_expired", "This took too long. Try again.")
    row = db.execute(
        delete(LoginState).where(LoginState.state_hash == digest(token))
        .returning(LoginState.secret, LoginState.expires_at)
    ).first()  # fmt: skip
    if row is None or row.expires_at < datetime.now(UTC):
        raise gone
    try:
        return open_json(row.secret, purpose)
    except Exception as exc:  # made for another purpose
        raise gone from exc


def _checked(check: Callable[..., Any], **given: Any) -> Any | None:
    """The library's result, or None. Hostile input can fail in many places inside it."""
    try:
        return check(**given, expected_rp_id=_site(), expected_origin=settings.base_url,
                     require_user_verification=True)  # fmt: skip
    except Exception as exc:
        log.warning("passkey refused", extra={"reason": type(exc).__name__})
        return None


def begin_adding(db: Session, user: User, issuer: str) -> dict[str, Any]:
    _require()
    if not user.totp_enabled_at:
        raise conflict("mfa_first", "Set up two-step sign-in first. It is your way back in when "
                       "you lose the device.")  # fmt: skip
    known = db.scalars(select(Passkey.credential_id).where(Passkey.user_id == user.id)).all()
    if len(known) >= LIMIT:
        raise conflict("too_many_passkeys", f"You can have up to {LIMIT} passkeys.")
    options = webauthn.generate_registration_options(
        rp_id=_site(), rp_name=issuer, user_id=user.id.bytes, user_name=user.email,
        user_display_name=user.full_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(k))
                             for k in known],
    )  # fmt: skip
    token = _remember(db, "passkey-add", options.challenge, user=str(user.id))
    return {"token": token, "options": json.loads(webauthn.options_to_json(options))}


def finish_adding(
    db: Session, user: User, token: str, name: str, credential: dict[str, Any]
) -> Passkey:
    _require()
    asked = _recall(db, "passkey-add", token)
    if asked["user"] != str(user.id) or not user.totp_enabled_at:
        raise conflict("passkey_expired", "Start again to add a passkey.")
    got = _checked(webauthn.verify_registration_response, credential=credential,
                   expected_challenge=base64url_to_bytes(asked["challenge"]))  # fmt: skip
    if got is None:
        raise invalid("passkey_refused", "This passkey could not be checked. Try again.")
    key = bytes_to_base64url(got.credential_id)
    if db.scalar(select(func.count()).where(Passkey.credential_id == key)):
        raise conflict("passkey_known", "This passkey is in use already.")
    row = Passkey(
        org_id=user.org_id, user_id=user.id, name=name, credential_id=key,
        public_key=bytes_to_base64url(got.credential_public_key), sign_count=got.sign_count,
        synced=got.credential_backed_up,
    )  # fmt: skip
    db.add(row)
    db.flush()
    return row


def begin_sign_in(db: Session) -> dict[str, Any]:
    """The same answer for everybody, so it tells nothing about who has an account."""
    _require()
    options = webauthn.generate_authentication_options(
        rp_id=_site(), user_verification=UserVerificationRequirement.REQUIRED
    )
    token = _remember(db, "passkey-use", options.challenge)
    return {"token": token, "options": json.loads(webauthn.options_to_json(options))}


def finish_sign_in(
    db: Session, token: str, credential: dict[str, Any]
) -> tuple[User | None, Passkey | None]:
    """The account and its passkey. Without a passkey the sign-in is refused."""
    _require()
    asked = _recall(db, "passkey-use", token)
    row = db.scalars(
        select(Passkey).where(Passkey.credential_id == str(credential.get("id", "")))
    ).first()
    if row is None:
        return None, None
    user = db.scalars(select(User).where(User.id == row.user_id).with_for_update()).one()
    db.refresh(row)  # the counter, now that no other sign-in of this person can change it
    got = _checked(
        webauthn.verify_authentication_response, credential=credential,
        expected_challenge=base64url_to_bytes(asked["challenge"]),
        credential_public_key=base64url_to_bytes(row.public_key),
        credential_current_sign_count=row.sign_count,
    )  # fmt: skip
    usable = user.status == "active" and mfa.applies(user) and user.totp_enabled_at
    if got is None or not usable or not _belongs(credential, user.id):
        return user, None
    row.sign_count, row.last_used_at = got.new_sign_count, datetime.now(UTC)
    return user, row


def _belongs(credential: dict[str, Any], user_id: uuid.UUID) -> bool:
    """The device names the account it was made for. It has to be this one."""
    handle = (credential.get("response") or {}).get("userHandle")
    return handle == bytes_to_base64url(user_id.bytes)
