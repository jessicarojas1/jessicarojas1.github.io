"""Administration of legal texts, document-type rules and personal data."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.core.errors import conflict
from app.models import Disclosure, Organization
from app.services import audit, legal

from .admin import can
from .deps import Db, people_only, rate_limit

router = APIRouter(
    prefix="/api/v1/admin/legal", tags=["admin"], dependencies=[Depends(people_only)]
)


class Rule(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    action: Literal["warn", "block"]
    words: list[str] = Field(min_length=1, max_length=30)
    note: str = Field("", max_length=300)

    @field_validator("words")
    @classmethod
    def _words(cls, value: list[str]) -> list[str]:
        words = list(dict.fromkeys(" ".join(w.split()) for w in value))
        if any(not 3 <= len(w) <= 80 for w in words):
            raise ValueError("Use words or phrases of 3 to 80 characters.")
        return words


class LegalBody(BaseModel):
    consent_text: str | None = Field(None, min_length=40, max_length=10_000)
    privacy_notice: str | None = Field(None, max_length=20_000)
    contact: str | None = Field(None, max_length=200)
    ip: Literal["full", "short", "none"] | None = None
    device: bool | None = None
    session_days: int | None = Field(None, ge=1, le=3650)
    rules: list[Rule] | None = Field(None, max_length=50)


def _out(org: Organization) -> dict[str, Any]:
    o = legal.options(org)
    review = o.pop("review")
    return o | {
        "consent_text": org.settings.get("consent_text") or legal.DEFAULT_CONSENT,
        "consent_shown": legal.consent_text(org), "privacy_shown": legal.privacy_text(org),
        "consent_default": legal.DEFAULT_CONSENT, "privacy_draft": legal.DRAFT_PRIVACY,
        "default_rules": legal.DEFAULT_RULES, "version": legal.texts_hash(org),
        "review": review and {**review, "current": review["version"] == legal.texts_hash(org)},
    }  # fmt: skip


@router.get("")
def get_legal(actor: can("compliance.legal"), db: Db) -> dict[str, Any]:
    return _out(db.get_one(Organization, actor.org_id))


@router.patch("")
def patch_legal(body: LegalBody, actor: can("compliance.legal"), db: Db) -> dict[str, Any]:
    """Leave a value out to keep it. Null puts the default back."""
    org = db.get_one(Organization, actor.org_id, with_for_update=True)
    changes = body.model_dump(exclude_unset=True)
    stored = org.settings.get("legal") or {}
    before = {
        k: org.settings.get(k) if k == "consent_text" else stored.get(k) for k in changes
    }  # fmt: skip
    new = dict(org.settings)
    if "consent_text" in changes:
        new["consent_text"] = changes["consent_text"]
    new["legal"] = {**stored, **{k: v for k, v in changes.items() if k != "consent_text"}}
    for key in ("contact", "privacy_notice"):
        if isinstance(new["legal"].get(key), str):
            new["legal"][key] = new["legal"][key].strip()
    org.settings = new
    db.flush()
    legal.keep(db, org, "consent", legal.consent_text(org))
    if notice := legal.privacy_text(org):
        legal.keep(db, org, "privacy", notice)
    audit.record(db, actor, "legal.updated", "organization", org.id, before=before, after=changes)
    return _out(org)


class ReviewBody(BaseModel):
    version: str = Field(max_length=64, description="The version that was reviewed")
    reviewer: str = Field(min_length=2, max_length=200)
    note: str = Field("", max_length=1000)


@router.post("/review")
def review(body: ReviewBody, actor: can("compliance.legal"), db: Db) -> dict[str, Any]:
    """Record that somebody qualified reviewed the present texts and rules."""
    org = db.get_one(Organization, actor.org_id, with_for_update=True)
    if body.version != legal.texts_hash(org):
        raise conflict("texts_changed", "The texts changed meanwhile. Reload the page.")
    entry = {"version": body.version, "reviewer": body.reviewer, "note": body.note,
             "recorded_by": actor.label, "at": datetime.now(UTC).isoformat()}  # fmt: skip
    org.settings = {
        **org.settings, "legal": {**(org.settings.get("legal") or {}), "review": entry},
    }  # fmt: skip
    audit.record(db, actor, "legal.reviewed", "organization", org.id, **entry)
    return _out(org)


@router.get("/texts")
def texts(actor: can("compliance.legal"), db: Db) -> list[dict[str, Any]]:
    """Every wording that was published or accepted. Evidence names them by hash."""
    rows = db.scalars(
        select(Disclosure).where(Disclosure.org_id == actor.org_id)
        .order_by(Disclosure.created_at.desc()).limit(500)
    )  # fmt: skip
    return [{"kind": d.kind, "sha256": d.sha256, "text": d.text, "created_at": d.created_at}
            for d in rows]  # fmt: skip


class PersonBody(BaseModel):
    # Not checked strictly: every address that was ever stored has to be findable.
    email: str = Field(min_length=3, max_length=320)
    reason: str = Field(min_length=3, max_length=500)


@router.post("/person")
def person(body: PersonBody, actor: can("compliance.privacy"), db: Db) -> dict[str, Any]:
    """Collect what is stored about one person, for example to answer an access request."""
    rate_limit(f"person:{actor.user_id}", 30, 3600)
    found = legal.person(db, actor.org_id, body.email)
    audit.record(db, actor, "privacy.person_exported", "person", None, email=found["email"],
                 reason=body.reason, documents=len(found["taken_part_in"]))  # fmt: skip
    return found
