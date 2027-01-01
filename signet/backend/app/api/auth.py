"""Sign-in, OpenID Connect single sign-on and the caller's own account."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlencode
from zoneinfo import available_timezones

import jwt
from fastapi import APIRouter, Cookie, Depends, Header, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import outbound
from app.core.config import settings
from app.core.context import Actor
from app.core.crypto import digest, hash_password, new_token, open_json, seal_json, verify_password
from app.core.errors import AppError, forbidden, invalid
from app.models import (
    AuthSession,
    Group,
    GroupMember,
    LoginState,
    Organization,
    Role,
    User,
    UserRole,
)
from app.services import audit, legal, mfa, notify, passkeys, sessions

from .deps import CurrentActor, Db, client_ip, people_only, rate_limit, recorded_ip

router = APIRouter(prefix="/api/v1", tags=["auth"])
COOKIE = "__Host-signet_refresh" if settings.secure_cookies else "signet_refresh"
PASSWORD_MIN = 14
SSO_ERRORS = {"sso_off", "sso_unavailable", "sso_mfa", "sso_link", "sso_no_account", "sso_disabled"}
log = logging.getLogger("signet.auth")


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE, token, max_age=settings.session_hours * 3600, httponly=True, path="/",
        secure=settings.secure_cookies, samesite="strict",
    )  # fmt: skip


def attempt_actor(db: Session, user: User, request: Request, method: str) -> Actor:
    ip, _ = legal.origin(db, user.org_id, recorded_ip(request), None)
    return Actor(org_id=user.org_id, type="user", id=str(user.id), label=user.email,
                 user_id=user.id, ip=ip, auth=method)  # fmt: skip


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class Token(BaseModel):
    access_token: str | None = None
    must_change_password: bool = False
    mfa_token: str | None = None  # present when a code is needed to finish


@router.get("/auth/options")
def options(db: Db) -> dict[str, Any]:
    """What the sign-in page needs before anyone is known."""
    orgs = db.scalars(select(Organization).limit(2)).all()
    brand = (orgs[0].settings.get("branding") or {}) if len(orgs) == 1 else {}
    return {
        "local": settings.local_login,
        "sso": bool(settings.oidc_issuer),
        "branding": brand,
        "passkeys": passkeys.available(),
    }


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response, db: Db) -> Token:
    if not settings.local_login:
        raise forbidden("Password sign-in is turned off. Use single sign-on.")
    rate_limit(f"login:{client_ip(request)}", settings.login_rate_per_minute)
    user = db.scalars(
        select(User).where(func.lower(User.email) == body.email.lower()).with_for_update()
    ).first()
    now = datetime.now(UTC)
    locked = bool(user and user.locked_until and user.locked_until > now)
    good = verify_password(body.password, user.password_hash if user else None)
    if user is None or not good or locked or user.status != "active" or user.kind == "service":
        if user is not None:
            reason = "locked" if locked else "disabled" if user.status != "active" else "password"
            if not good and not locked:
                _count_failure(user, now)
            audit.record(db, attempt_actor(db, user, request, "password"), "auth.failed", "user",
                         user.id, reason=reason)  # fmt: skip
            db.commit()  # the failure has to be kept although the request is refused
        raise sessions.unauthorized("The email or password is not correct.")
    method = "emergency" if user.kind == "emergency" else "password"
    if user.totp_enabled_at:
        # The failure count stays, or a known password would allow unlimited guesses at codes.
        return Token(mfa_token=sessions.encode(
            "mfa", str(user.id), 5, state=sessions.password_state(user)))  # fmt: skip
    return signed_in(db, user, method, request, response)


def signed_in(
    db: Session, user: User, method: str, request: Request, response: Response, **data: Any
) -> Token:
    user.failed_logins, user.locked_until = 0, None
    token, refresh = sessions.open_session(
        db, user, method, recorded_ip(request), request.headers.get("user-agent")
    )
    audit.record(db, attempt_actor(db, user, request, method), "auth.signed_in", "user", user.id,
                 **data)  # fmt: skip
    _set_cookie(response, refresh)
    return Token(access_token=token, must_change_password=user.must_change_password)


class SecondStep(BaseModel):
    token: str = Field(max_length=2000)
    code: str = Field(min_length=6, max_length=40)


@router.post("/auth/mfa")
def second_step(body: SecondStep, request: Request, response: Response, db: Db) -> Token:
    """Finish a password sign-in with a code from the app or a recovery code."""
    rate_limit(f"login:{client_ip(request)}", settings.login_rate_per_minute)
    claims = sessions.decode("mfa", body.token)
    user = db.scalars(
        select(User).where(User.id == uuid.UUID(claims["sub"])).with_for_update()
    ).first()
    now = datetime.now(UTC)
    if (user is None or user.status != "active" or not user.totp_enabled_at
            or not settings.local_login or claims.get("state") != sessions.password_state(user)):  # fmt: skip
        raise sessions.unauthorized("Start again with your email and password.")
    method = ("emergency" if user.kind == "emergency" else "password") + "+totp"
    locked = bool(user.locked_until and user.locked_until > now)
    used = None if locked else mfa.check(user, body.code)
    if used is None:
        if not locked:
            _count_failure(user, now)
        audit.record(db, attempt_actor(db, user, request, method), "auth.failed", "user", user.id,
                     reason="locked" if locked else "code")  # fmt: skip
        db.commit()  # kept although the request is refused
        raise sessions.unauthorized("The code is not correct, or it was used before.")
    if used == "recovery":
        notify.alert(db, user, "A recovery code was used to sign in",
                     f"{len(user.recovery_codes)} recovery codes are left. If this was not you, "
                     "tell your administrator at once.", "/profile",
                     dedupe=f"recovery:{uuid.uuid4()}")  # fmt: skip
    return signed_in(db, user, method, request, response, second_factor=used)


def _count_failure(user: User, now: datetime) -> None:
    user.failed_logins += 1
    if user.failed_logins >= settings.login_max_failures:
        user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
        user.failed_logins = 0


@router.post("/auth/refresh")
def refresh(
    response: Response, db: Db,
    token: Annotated[str | None, Cookie(alias=COOKIE)] = None,
    x_requested_with: Annotated[str | None, Header()] = None,
) -> Token:  # fmt: skip
    # The cookie is SameSite=Strict. The custom header is a second barrier against CSRF.
    if x_requested_with != "signet" or not token:
        raise sessions.unauthorized()
    user, fresh_access, fresh_refresh = sessions.rotate(db, token)
    _set_cookie(response, fresh_refresh)
    return Token(access_token=fresh_access, must_change_password=user.must_change_password)


@router.post("/auth/logout", status_code=204)
def logout(actor: CurrentActor, response: Response, db: Db) -> None:
    if actor.session_id:
        db.get_one(AuthSession, actor.session_id).revoked_at = datetime.now(UTC)
        audit.record(db, actor, "auth.signed_out", "user", actor.user_id)
    response.delete_cookie(COOKIE, path="/", secure=settings.secure_cookies, httponly=True,
                           samesite="strict")  # fmt: skip


# ------------------------------------------------------------------ OpenID Connect


def _discover() -> dict[str, Any]:
    if not settings.oidc_issuer:
        raise AppError(404, "sso_off", "Single sign-on is not configured.")
    url = settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
    got = outbound.request("GET", url, trusted=True)
    if got.status_code != 200:
        raise AppError(502, "sso_unavailable", "The identity provider did not respond.")
    return got.json()


def _sso_failed(exc: AppError) -> RedirectResponse:
    """People see these answers in the address bar's page, so show the sign-in page instead."""
    log.warning("single sign-on failed", extra={"code": exc.code})
    code = exc.code if exc.code in SSO_ERRORS else "sso_unavailable" if exc.status == 502 else "sso"
    return RedirectResponse(f"/login?error={code}", 303)


def _inside(path: str) -> str:
    """Only a path of this app. Anything a browser could read as another site becomes "/"."""
    return path if re.fullmatch(r"/(?![/\\\\])[\w\-./?=&%]*", path) else "/"


@router.get("/auth/sso/start")
def sso_start(
    request: Request, db: Db, then: Annotated[str, Query(max_length=500)] = "/"
) -> RedirectResponse:
    rate_limit(f"sso:{client_ip(request)}", 30)
    try:
        meta = _discover()
    except AppError as exc:
        return _sso_failed(exc)
    state, nonce, verifier = new_token(), new_token(), secrets.token_urlsafe(48)
    now = datetime.now(UTC)
    db.execute(delete(LoginState).where(LoginState.expires_at < now))
    db.add(
        LoginState(
            state_hash=digest(state), expires_at=now + timedelta(minutes=10),
            secret=seal_json(
                {"nonce": nonce, "verifier": verifier, "then": _inside(then)}, "oidc-state"
            ),
        )
    )  # fmt: skip
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    query = urlencode(
        {
            "client_id": settings.oidc_client_id, "response_type": "code",
            "redirect_uri": f"{settings.base_url}/api/v1/auth/sso/callback",
            "scope": settings.oidc_scopes, "state": state, "nonce": nonce,
            "code_challenge": challenge.decode(), "code_challenge_method": "S256",
        }
    )  # fmt: skip
    response = RedirectResponse(f"{meta['authorization_endpoint']}?{query}", 303)
    # Binds the state to this browser. Lax, because the provider redirects back cross-site.
    response.set_cookie("signet_sso", state, max_age=600, httponly=True, samesite="lax",
                        secure=settings.secure_cookies, path="/api/v1/auth/sso")  # fmt: skip
    return response


@router.get("/auth/sso/callback")
def sso_callback(
    request: Request, db: Db, state: str = "", code: str = "",
    signet_sso: Annotated[str | None, Cookie()] = None,
) -> RedirectResponse:  # fmt: skip
    row = db.scalars(
        select(LoginState).where(LoginState.state_hash == digest(state)).with_for_update()
    ).first()
    expired = row is None or row.expires_at < datetime.now(UTC)
    if expired or not code or not signet_sso or not secrets.compare_digest(signet_sso, state):
        return RedirectResponse("/login?error=sso", 303)
    assert row is not None
    saved = open_json(row.secret, "oidc-state")
    db.delete(row)  # used once, also when the rest fails
    try:
        with db.begin_nested():
            return _finish_sso(request, db, saved, code)
    except AppError as exc:
        return _sso_failed(exc)


def _finish_sso(
    request: Request, db: Session, saved: dict[str, Any], code: str
) -> RedirectResponse:
    meta = _discover()
    got = outbound.request(
        "POST", meta["token_endpoint"], trusted=True,
        data={
            "grant_type": "authorization_code", "code": code, "client_id": settings.oidc_client_id,
            "client_secret": settings.oidc_client_secret, "code_verifier": saved["verifier"],
            "redirect_uri": f"{settings.base_url}/api/v1/auth/sso/callback",
        },
    )  # fmt: skip
    if got.status_code != 200:
        raise AppError(502, "sso_unavailable", "The identity provider refused the sign-in.")
    keys = outbound.request("GET", meta["jwks_uri"], trusted=True).json()
    claims = verify_id_token(got.json().get("id_token", ""), keys, meta["issuer"], saved["nonce"])
    user = _sso_user(db, claims, request)
    token, refresh_token = sessions.open_session(
        db, user, "sso", recorded_ip(request), request.headers.get("user-agent")
    )
    del token  # the page exchanges the refresh cookie, so no token is placed in a URL
    audit.record(db, attempt_actor(db, user, request, "sso"), "auth.signed_in", "user", user.id,
                 amr=claims.get("amr"))  # fmt: skip
    response = RedirectResponse(_inside(saved.get("then", "/")), 303)
    _set_cookie(response, refresh_token)
    response.delete_cookie("signet_sso", path="/api/v1/auth/sso")
    return response


def verify_id_token(token: str, jwks: dict[str, Any], issuer: str, nonce: str) -> dict[str, Any]:
    try:
        kid = jwt.get_unverified_header(token).get("kid")
        key = next(k for k in jwt.PyJWKSet.from_dict(jwks).keys if k.key_id == kid)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256", "PS256", "ES256"], issuer=issuer,
            audience=settings.oidc_client_id, leeway=60,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )  # fmt: skip
    except (jwt.PyJWTError, StopIteration) as exc:
        raise sessions.unauthorized("Single sign-on could not be verified.") from exc
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise sessions.unauthorized("Single sign-on could not be verified.")
    need = settings.oidc_required_amr
    if need and need not in (claims.get("amr") or []):
        raise AppError(401, "sso_mfa", "Your organization requires multifactor authentication.")
    return claims


def _sso_user(db: Session, claims: dict[str, Any], request: Request) -> User:
    subject = f"{claims['iss']}|{claims.get('oid') or claims['sub']}"
    user = db.scalars(select(User).where(User.external_subject == subject)).first()
    email = str(claims.get("email") or claims.get("preferred_username") or "").lower()
    if user is None and email:
        user = db.scalars(select(User).where(func.lower(User.email) == email)).first()
        if user is not None:
            if claims.get("email_verified") is False:
                raise AppError(403, "sso_link", "The identity provider did not verify this email.")
            # An existing local account is linked only when an administrator allowed it.
            if user.external_subject or not user.prefs.get("sso_link_allowed"):
                raise AppError(
                    403, "sso_link",
                    "This email already has an account. Ask an administrator to link it.",
                )  # fmt: skip
            user.external_subject = subject
            audit.record(
                db, attempt_actor(db, user, request, "sso"), "user.sso_linked", "user", user.id
            )
    if user is None:
        orgs = db.scalars(select(Organization).limit(2)).all()
        if not settings.oidc_auto_provision or not email or len(orgs) != 1:
            raise AppError(
                403, "sso_no_account",
                "You do not have an account here. Ask an administrator for access.",
            )  # fmt: skip
        user = User(org_id=orgs[0].id, email=email, full_name=claims.get("name") or email,
                    first_name=claims.get("given_name"), last_name=claims.get("family_name"),
                    job_title=claims.get("jobTitle"), external_subject=subject)  # fmt: skip
        db.add(user)
        db.flush()
        role = db.scalar(select(Role.id).where(Role.org_id == user.org_id, Role.key == "signer"))
        if role:
            db.add(UserRole(org_id=user.org_id, user_id=user.id, role_id=role))
        audit.record(
            db, attempt_actor(db, user, request, "sso"), "user.provisioned", "user", user.id
        )
    if user.status != "active":
        raise AppError(403, "sso_disabled", "This account is disabled.")
    if changed := _sync_groups(db, user, claims.get(settings.oidc_groups_claim)):
        audit.record(db, attempt_actor(db, user, request, "sso"), "user.groups_synced", "user",
                     user.id, **changed)  # fmt: skip
    return user


def _sync_groups(db: Session, user: User, names: Any) -> dict[str, list[str]] | None:
    if not isinstance(names, list):
        return None  # the claim is missing or too large to be included: keep what we have
    linked = {
        g.id: g.external_id
        for g in db.scalars(
            select(Group).where(Group.org_id == user.org_id, Group.external_id.is_not(None))
        )
    }
    current = set(db.scalars(select(GroupMember.group_id).where(GroupMember.user_id == user.id)))
    wanted = {gid for gid, ext in linked.items() if ext in names}
    for gid in wanted - current:
        db.add(GroupMember(org_id=user.org_id, group_id=gid, user_id=user.id))
    gone = (current & set(linked)) - wanted
    if gone:
        db.execute(
            delete(GroupMember).where(
                GroupMember.user_id == user.id, GroupMember.group_id.in_(gone)
            )
        )
    joined = wanted - current
    if not joined and not gone:
        return None
    return {"joined": sorted(map(str, joined)), "left": sorted(map(str, gone))}


# ------------------------------------------------------------------ own account


@router.get("/me")
def me(actor: CurrentActor, db: Db) -> dict[str, Any]:
    user = db.get_one(User, actor.user_id)
    org = db.get_one(Organization, actor.org_id)
    return {
        "id": user.id, "email": user.email, "full_name": user.full_name,
        "job_title": user.job_title, "timezone": user.timezone, "prefs": user.prefs,
        "department": user.department.name if user.department else None,
        "must_change_password": user.must_change_password,
        "max_upload_mb": settings.max_upload_mb,
        "has_password": user.password_hash is not None,
        "mfa": {"available": mfa.applies(user), "enabled": user.totp_enabled_at is not None,
                "required": bool(org.settings.get("require_mfa")),
                "setup_required": mfa.setup_required(db, user, actor.auth or ""),
                "recovery_codes_left": len(user.recovery_codes),
                "passkeys": mfa.applies(user) and passkeys.available()},
        "permissions": sorted(actor.permissions), "roles": sorted(actor.role_keys),
        "organization": {
            "id": org.id, "name": org.name, "branding": org.settings.get("branding") or {},
            "timezone": org.settings.get("timezone") or "UTC",
        },
    }  # fmt: skip


class Profile(BaseModel):
    timezone: str | None = None
    theme: str | None = Field(None, pattern="^(light|dark|system)$")
    date_format: str | None = Field(None, pattern="^(medium|iso|us|eu)$")
    email_muted: list[str] | None = Field(None, max_length=50)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError("Unknown time zone")
        return value


@router.patch("/me")
def update_me(body: Profile, actor: CurrentActor, db: Db) -> dict[str, Any]:
    user = db.get_one(User, actor.user_id)
    changes = body.model_dump(exclude_none=True, exclude={"timezone"})
    if "timezone" in body.model_fields_set:
        user.timezone = body.timezone  # none means the organization's time zone
    user.prefs = {**user.prefs, **changes}
    db.flush()
    return me(actor, db)


class PasswordChange(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(min_length=PASSWORD_MIN, max_length=256)


def check_password_strength(password: str, user: User) -> None:
    lowered = password.lower()
    if len(set(password)) < 6 or user.email.split("@")[0].lower() in lowered:
        raise invalid("weak_password", "Choose a password that is harder to guess.")


class PasswordLink(BaseModel):
    token: str = Field(max_length=2000)
    new: str = Field(min_length=PASSWORD_MIN, max_length=256)


@router.post("/auth/password", status_code=204)
def choose_password(body: PasswordLink, request: Request, db: Db) -> None:
    """Set a password with an emailed link."""
    rate_limit(f"password-link:{client_ip(request)}", 10)
    expired = AppError(410, "link_expired", "This link was used or has expired. Ask for a new one.")
    try:
        claims = sessions.decode("password", body.token)
    except AppError as exc:
        raise expired from exc
    user = db.scalars(
        select(User).where(User.id == uuid.UUID(claims["sub"])).with_for_update()
    ).first()
    if (user is None or user.status != "active" or user.external_subject
            or not settings.local_login or claims.get("state") != sessions.password_state(user)):  # fmt: skip
        raise expired
    check_password_strength(body.new, user)
    user.password_hash, user.must_change_password = hash_password(body.new), False
    user.failed_logins, user.locked_until = 0, None
    sessions.revoke_all(db, user.id)
    audit.record(db, attempt_actor(db, user, request, "password_link"), "user.password_changed",
                 "user", user.id)  # fmt: skip


@router.post("/me/password", status_code=204)
def change_password(body: PasswordChange, actor: CurrentActor, db: Db) -> None:
    rate_limit(f"password:{actor.user_id}", 5)
    user = db.get_one(User, actor.user_id)
    if not verify_password(body.current, user.password_hash):
        raise invalid("wrong_password", "Your current password is not correct.")
    check_password_strength(body.new, user)
    user.password_hash, user.must_change_password = hash_password(body.new), False
    sessions.revoke_all(db, user.id, keep=actor.session_id)
    audit.record(db, actor, "user.password_changed", "user", user.id)


# ------------------------------------------------------------------ own second factor


class Password(BaseModel):
    password: str = Field(max_length=256)


class Code(BaseModel):
    code: str = Field(min_length=6, max_length=40)


class PasswordAndCode(Password, Code):
    pass


def own_account(db: Session, actor: Actor, password: str | None = None) -> User:
    """The caller's account, locked. A stolen session alone must not change the second factor."""
    rate_limit(f"mfa:{actor.user_id}", 10)
    user = db.scalars(select(User).where(User.id == actor.user_id).with_for_update()).one()
    if not mfa.applies(user):
        raise AppError(409, "mfa_not_used", "Your account does not sign in with a password here.")
    if password is not None and not verify_password(password, user.password_hash):
        raise invalid("wrong_password", "Your current password is not correct.")
    return user


@router.post("/me/mfa/setup", dependencies=[Depends(people_only)])
def mfa_setup(body: Password, actor: CurrentActor, db: Db) -> dict[str, str]:
    user = own_account(db, actor, body.password)
    if user.totp_enabled_at:
        raise AppError(409, "mfa_on", "Two-step sign-in is already on. Turn it off first.")
    org = db.get_one(Organization, actor.org_id)
    return mfa.begin(user, (org.settings.get("branding") or {}).get("display_name") or org.name)


@router.post("/me/mfa/enable", dependencies=[Depends(people_only)])
def mfa_enable(body: Code, actor: CurrentActor, db: Db) -> dict[str, list[str]]:
    user = own_account(db, actor)
    if user.totp_enabled_at:
        raise AppError(409, "mfa_on", "Two-step sign-in is already on.")
    if not mfa.check_app_code(user, "".join(body.code.split())):
        raise invalid("wrong_code", "This code is not correct. Check the time on your phone.")
    user.totp_enabled_at = datetime.now(UTC)
    codes = mfa.new_recovery_codes(user)
    sessions.revoke_all(db, user.id, keep=actor.session_id)  # they used only the password
    if actor.session_id and actor.auth in mfa.SINGLE_FACTOR:
        db.get_one(AuthSession, actor.session_id).auth_method = f"{actor.auth}+totp"
    audit.record(db, actor, "user.mfa_enabled", "user", user.id)
    mfa_notice(db, user, "Two-step sign-in was turned on")
    return {"recovery_codes": codes}


@router.post("/me/mfa/recovery-codes", dependencies=[Depends(people_only)])
def mfa_recovery(body: PasswordAndCode, actor: CurrentActor, db: Db) -> dict[str, list[str]]:
    user = _confirmed(db, actor, body)
    codes = mfa.new_recovery_codes(user)
    audit.record(db, actor, "user.mfa_recovery_codes", "user", user.id)
    return {"recovery_codes": codes}


@router.post("/me/mfa/disable", status_code=204, dependencies=[Depends(people_only)])
def mfa_disable(body: PasswordAndCode, actor: CurrentActor, db: Db) -> None:
    if db.get_one(Organization, actor.org_id).settings.get("require_mfa"):
        raise AppError(409, "mfa_policy", "Your organization requires two-step sign-in.")
    user = _confirmed(db, actor, body)
    mfa.clear(db, user)
    audit.record(db, actor, "user.mfa_disabled", "user", user.id)
    mfa_notice(db, user, "Two-step sign-in was turned off")


def _confirmed(db: Session, actor: Actor, body: PasswordAndCode) -> User:
    user = own_account(db, actor, body.password)
    if not user.totp_enabled_at or mfa.check(user, body.code) is None:
        raise invalid("wrong_code", "The code is not correct, or it was used before.")
    return user


def mfa_notice(db: Session, user: User, what: str) -> None:
    notify.alert(db, user, what, "If this was not you, tell your administrator at once.",
                 "/profile", dedupe=f"mfa:{uuid.uuid4()}")  # fmt: skip


@router.get("/me/sessions")
def my_sessions(actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(AuthSession)
        .where(AuthSession.user_id == actor.user_id, AuthSession.revoked_at.is_(None),
               AuthSession.expires_at > datetime.now(UTC))
        .order_by(AuthSession.last_seen_at.desc())
    )  # fmt: skip
    return [
        {"id": s.id, "ip": s.ip, "user_agent": s.user_agent, "last_seen_at": s.last_seen_at,
         "created_at": s.created_at, "current": s.id == actor.session_id}
        for s in rows
    ]  # fmt: skip


@router.delete("/me/sessions/{session_id}", status_code=204)
def end_session(session_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    row = db.get(AuthSession, session_id)
    if row is None or row.user_id != actor.user_id:
        raise AppError(404, "not_found", "Session was not found.")
    row.revoked_at = datetime.now(UTC)
    audit.record(db, actor, "auth.session_revoked", "user", actor.user_id, session=row.id)
