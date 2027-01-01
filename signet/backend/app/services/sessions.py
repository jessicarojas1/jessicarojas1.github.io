"""Sign-in sessions: short access tokens, rotating refresh tokens, immediate revocation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.context import Actor
from app.core.crypto import digest, new_token
from app.core.errors import AppError
from app.models import AuthSession, User

from . import audit, legal

ALGORITHM = "HS256"
ROTATION_GRACE = timedelta(seconds=10)


def unauthorized(message: str = "Sign in to continue.") -> AppError:
    return AppError(401, "unauthenticated", message)


def encode(kind: str, subject: str, minutes: int, **claims: Any) -> str:
    now = datetime.now(UTC)
    body = {
        "typ": kind, "sub": subject, "jti": uuid.uuid4().hex, "iat": now, "nbf": now,
        "exp": now + timedelta(minutes=minutes), "iss": "signet", "aud": f"signet:{kind}", **claims,
    }  # fmt: skip
    return jwt.encode(body, settings.jwt_secret, ALGORITHM)


def decode(kind: str, token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token, settings.jwt_secret, algorithms=[ALGORITHM], audience=f"signet:{kind}",
            issuer="signet", options={"require": ["exp", "sub", "jti", "aud", "iss"]},
        )  # fmt: skip
    except jwt.InvalidTokenError as exc:
        raise unauthorized() from exc


def password_state(user: User) -> str:
    """Changes with the password and the address, which ends every link sent before."""
    return digest(f"{user.id}|{user.email}|{user.password_hash or ''}")[:32]


def open_session(
    db: Session, user: User, method: str, ip: str | None, user_agent: str | None
) -> tuple[str, str]:
    """Return (access token, refresh token)."""
    refresh, now = new_token("rt_"), datetime.now(UTC)
    ip, user_agent = legal.origin(db, user.org_id, ip, (user_agent or "")[:300])
    row = AuthSession(
        org_id=user.org_id, user_id=user.id, refresh_hash=digest(refresh), auth_method=method,
        ip=ip, user_agent=user_agent, last_seen_at=now,
        expires_at=now + timedelta(hours=settings.session_hours),
    )  # fmt: skip
    db.add(row)
    db.flush()
    user.last_login_at = now
    return encode("access", str(user.id), settings.access_minutes, sid=str(row.id)), refresh


def check(db: Session, session_id: uuid.UUID) -> AuthSession:
    row = db.get(AuthSession, session_id)
    now = datetime.now(UTC)
    idle = timedelta(minutes=settings.session_idle_minutes)
    if row is None or row.revoked_at or row.expires_at <= now or row.last_seen_at + idle <= now:
        raise unauthorized("Your session has ended. Sign in again.")
    if now - row.last_seen_at > timedelta(minutes=1):
        row.last_seen_at = now
    return row


def rotate(db: Session, refresh: str) -> tuple[User, str, str]:
    """Exchange a refresh token. Replaying an old one ends the session for everybody."""
    hashed, now = digest(refresh), datetime.now(UTC)
    row = db.scalars(
        select(AuthSession)
        .where((AuthSession.refresh_hash == hashed) | (AuthSession.previous_hash == hashed))
        .with_for_update()
    ).first()
    if row is None:
        raise unauthorized()
    if row.refresh_hash != hashed:
        # Two tabs refreshing together are normal; the same token much later is theft.
        if row.rotated_at is None or now - row.rotated_at > ROTATION_GRACE:
            row.revoked_at = row.revoked_at or now
            owner = db.get_one(User, row.user_id)
            audit.record(db, Actor(org_id=owner.org_id, type="user", id=str(owner.id),
                                   label=owner.email, user_id=owner.id, ip=row.ip, auth="refresh"),
                         "auth.stolen_token_refused", "user", owner.id, session=row.id)  # fmt: skip
            db.commit()
            raise unauthorized("Your session has ended. Sign in again.")
        raise AppError(409, "refresh_race", "Another tab refreshed this session. Retry.")
    check(db, row.id)
    user = db.get_one(User, row.user_id)
    if user.status != "active":
        raise unauthorized()
    fresh = new_token("rt_")
    row.previous_hash, row.refresh_hash, row.rotated_at = hashed, digest(fresh), now
    row.last_seen_at = now
    return user, encode("access", str(user.id), settings.access_minutes, sid=str(row.id)), fresh


def revoke_all(db: Session, user_id: uuid.UUID, *, keep: uuid.UUID | None = None) -> None:
    query = update(AuthSession).where(
        AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
    )
    if keep:
        query = query.where(AuthSession.id != keep)
    db.execute(query.values(revoked_at=datetime.now(UTC)))
