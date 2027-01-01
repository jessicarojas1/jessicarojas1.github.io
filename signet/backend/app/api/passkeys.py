"""Sign in with a passkey, and the caller's own passkeys."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.errors import not_found
from app.models import Organization, Passkey
from app.services import audit, passkeys, sessions

from .auth import (
    Password,
    Token,
    attempt_actor,
    mfa_notice,
    own_account,
    signed_in,
)
from .deps import CurrentActor, Db, client_ip, people_only, rate_limit

router = APIRouter(prefix="/api/v1", tags=["auth"])


class Answer(BaseModel):
    token: str = Field(max_length=200)
    credential: dict[str, Any]


class NewPasskey(Answer):
    name: str = Field(min_length=1, max_length=80)


class PasskeyOut(BaseModel):
    id: uuid.UUID
    name: str
    synced: bool
    created_at: datetime
    last_used_at: datetime | None


@router.post("/auth/passkey/options")
def sign_in_options(request: Request, db: Db) -> dict[str, Any]:
    rate_limit(f"passkey:{client_ip(request)}", 60)
    return passkeys.begin_sign_in(db)


@router.post("/auth/passkey")
def sign_in(body: Answer, request: Request, response: Response, db: Db) -> Token:
    rate_limit(f"passkey:{client_ip(request)}", 60)
    user, key = passkeys.finish_sign_in(db, body.token, body.credential)
    if user is not None and key is not None:
        method = ("emergency+" if user.kind == "emergency" else "") + "passkey"
        return signed_in(db, user, method, request, response, passkey=str(key.id))
    if user is not None:
        audit.record(db, attempt_actor(db, user, request, "passkey"), "auth.failed", "user",
                     user.id, reason="passkey")  # fmt: skip
    db.commit()  # the challenge is used up and the failure is kept
    raise sessions.unauthorized("This passkey does not work here. Sign in with your password.")


@router.get("/me/passkeys", dependencies=[Depends(people_only)])
def mine(actor: CurrentActor, db: Db) -> list[PasskeyOut]:
    rows = db.scalars(
        select(Passkey).where(Passkey.user_id == actor.user_id).order_by(Passkey.created_at)
    )
    return [PasskeyOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/me/passkeys/options", dependencies=[Depends(people_only)])
def add_options(body: Password, actor: CurrentActor, db: Db) -> dict[str, Any]:
    user = own_account(db, actor, body.password)
    org = db.get_one(Organization, actor.org_id)
    name = (org.settings.get("branding") or {}).get("display_name") or org.name
    return passkeys.begin_adding(db, user, name)


@router.post("/me/passkeys", status_code=201, dependencies=[Depends(people_only)])
def add(body: NewPasskey, actor: CurrentActor, db: Db) -> PasskeyOut:
    user = own_account(db, actor)
    row = passkeys.finish_adding(db, user, body.token, body.name.strip() or "Passkey",
                                 body.credential)  # fmt: skip
    audit.record(db, actor, "user.passkey_added", "user", user.id, passkey=str(row.id),
                 name=row.name)  # fmt: skip
    mfa_notice(db, user, "A passkey was added to your account")
    return PasskeyOut.model_validate(row, from_attributes=True)


@router.delete("/me/passkeys/{passkey_id}", status_code=204, dependencies=[Depends(people_only)])
def remove(passkey_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    row = db.get(Passkey, passkey_id)
    if row is None or row.user_id != actor.user_id:
        raise not_found("Passkey")
    user = own_account(db, actor)
    db.delete(row)
    audit.record(db, actor, "user.passkey_removed", "user", user.id, passkey=str(row.id),
                 name=row.name)  # fmt: skip
    mfa_notice(db, user, "A passkey was removed from your account")
