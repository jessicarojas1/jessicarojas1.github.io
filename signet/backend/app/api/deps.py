"""Request dependencies: database session, caller identity, rate limits."""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.context import Actor
from app.core.crypto import digest
from app.core.db import get_db, scope_to_org, system_session
from app.core.errors import AppError, forbidden
from app.models import ApiCredential, RateCounter, User
from app.services import access, legal, mfa, sessions

Db = Annotated[Session, Depends(get_db, scope="function")]


def client_ip(request: Request) -> str | None:
    """Take the address our own proxies saw. Values further left are set by the client."""
    peer = request.client.host if request.client else None
    if settings.client_ip_header:
        try:
            return str(ipaddress.ip_address(request.headers.get(settings.client_ip_header, "")))
        except ValueError:
            return peer  # not X-Forwarded-For: a client could have chosen that
    if settings.trusted_proxies:
        chain = [
            p.strip()
            for p in ",".join(request.headers.getlist("x-forwarded-for")).split(",")
            if p.strip()
        ]
        if len(chain) >= settings.trusted_proxies:
            return chain[-settings.trusted_proxies]
    return peer


def recorded_ip(request: Request) -> str | None:
    return client_ip(request) if settings.record_ip else None


def rate_limit(key: str, limit: int, seconds: int = 60) -> None:
    """Shared fixed-window limit in PostgreSQL, so it holds across workers and replicas."""
    now = int(datetime.now(UTC).timestamp())
    window = datetime.fromtimestamp(now - now % seconds, UTC)
    with system_session() as db:
        hits = db.execute(
            insert(RateCounter)
            .values(key=key[:200], window=window, hits=1)
            .on_conflict_do_update(
                index_elements=[RateCounter.key, RateCounter.window],
                set_={"hits": RateCounter.hits + 1},
            )
            .returning(RateCounter.hits)
        ).scalar_one()
    if hits > limit:
        raise AppError(429, "rate_limited", "Too many requests. Wait a moment and try again.",
                       {"retry_after": seconds - now % seconds})  # fmt: skip


def current_actor(request: Request, db: Db) -> Actor:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise sessions.unauthorized()
    info = {"ip": recorded_ip(request), "user_agent": request.headers.get("user-agent", "")[:300]}
    if token.startswith("sgn_"):
        actor = _api_actor(db, token, info)
        rate_limit(f"api:{digest(token)[:32]}", settings.rate_limit_per_minute)
    else:
        claims = sessions.decode("access", token)
        row = sessions.check(db, uuid.UUID(claims["sid"]))
        user = db.get(User, uuid.UUID(claims["sub"]))
        if user is None or user.status != "active" or row.user_id != user.id:
            raise sessions.unauthorized()
        open_paths = ("/api/v1/auth/", "/api/v1/me")
        if user.must_change_password and not request.url.path.startswith(open_paths):
            raise AppError(403, "password_change_required", "Choose a new password to continue.")
        own = request.url.path == "/api/v1/me" or request.url.path.startswith(
            ("/api/v1/auth/", "/api/v1/me/mfa/", "/api/v1/me/password"))  # fmt: skip
        if not own and mfa.setup_required(db, user, row.auth_method):
            raise AppError(403, "mfa_setup_required", "Set up two-step sign-in to continue.")
        actor = access.actor_for(db, user, auth=row.auth_method, session_id=row.id, **info)
        rate_limit(f"user:{user.id}", settings.rate_limit_per_minute)
    scope_to_org(db, actor.org_id)
    actor.ip, actor.user_agent = legal.origin(db, actor.org_id, actor.ip, actor.user_agent)
    return actor


def has_valid_token(authorization: str) -> bool:
    """A cheap check before a large body is read. The route still authorizes the request."""
    scheme, _, token = authorization.partition(" ")
    if token.startswith("sgn_"):
        with system_session() as db:
            row = db.query(ApiCredential).filter_by(token_hash=digest(token)).one_or_none()
            return row is not None and not row.revoked_at and row.expires_at > datetime.now(UTC)
    try:
        sessions.decode("signer" if scheme.lower() == "signer" else "access", token)
    except AppError:
        return False
    return True


def _api_actor(db: Session, token: str, info: dict[str, str | None]) -> Actor:
    now = datetime.now(UTC)
    row = db.query(ApiCredential).filter_by(token_hash=digest(token)).one_or_none()
    if row is None or row.revoked_at or row.expires_at <= now or row.user.status != "active":
        raise sessions.unauthorized("This API credential is not valid.")
    row.last_used_at = now
    return access.actor_for(db, row.user, type="api", auth=f"api:{row.prefix}",
                            scopes=list(row.scopes), credential_id=row.id, **info)  # fmt: skip


CurrentActor = Annotated[Actor, Depends(current_actor)]


def scoped(module: str) -> Callable[..., None]:
    """API credentials need ``module:read`` or ``module:write``. People are not affected."""

    def dependency(request: Request, actor: CurrentActor) -> None:
        if actor.scopes is None:
            return
        need = f"{module}:{'read' if request.method in ('GET', 'HEAD') else 'write'}"
        if need not in actor.scopes:
            raise forbidden(f"This API credential needs the {need} scope.")

    return dependency


def needs_scope(scope: str) -> Callable[..., None]:
    """One fixed scope, for routes where the HTTP method does not tell reading from writing."""

    def dependency(actor: CurrentActor) -> None:
        if actor.scopes is not None and scope not in actor.scopes:
            raise forbidden(f"This API credential needs the {scope} scope.")

    return dependency


def people_only(actor: CurrentActor) -> None:
    if actor.type != "user":
        raise forbidden("API credentials cannot be used here.")


def requires(permission: str) -> Callable[..., Actor]:
    def dependency(actor: CurrentActor) -> Actor:
        actor.require(permission)
        return actor

    return dependency
