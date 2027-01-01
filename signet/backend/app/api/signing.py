"""The signing experience, for colleagues with an account and for external recipients."""

from __future__ import annotations

import base64
import binascii
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from cryptography import x509
from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.config import settings
from app.core.context import Actor
from app.core.crypto import keyed_digest, same
from app.core.db import scope_to_org
from app.core.errors import conflict, forbidden, invalid, not_found
from app.models import (
    GONE,
    Document,
    DocumentAttachment,
    Organization,
    Recipient,
    SignatureProfile,
    User,
    WorkflowTask,
)
from app.services import audit, legal, notify, scanning, sessions, signing, storage, values
from app.workflow.lifecycle import move

from .deps import Db, client_ip, current_actor, rate_limit, recorded_ip
from .documents import field_out, pdf_response

router = APIRouter(prefix="/api/v1/signing", tags=["signing"])
CODE_MINUTES = 10
SESSION_MINUTES = 60


# ------------------------------------------------------------------ external identity


class TokenBody(BaseModel):
    token: str = Field(max_length=200)


class CodeBody(TokenBody):
    code: str = Field(max_length=64)


def _by_token(db: Db, request: Request, token: str) -> Recipient:
    rate_limit(f"link:{client_ip(request)}", 30)
    r = signing.recipient_by_token(db, token)
    scope_to_org(db, r.org_id)
    return r


def _external(db: Db, r: Recipient, request: Request, method: str) -> Actor:
    device = request.headers.get("user-agent", "")[:300]
    ip, device_kept = legal.origin(db, r.org_id, recorded_ip(request), device)
    return Actor(org_id=r.org_id, type="external", id=str(r.id), label=r.email, auth=method,
                 ip=ip, user_agent=device_kept)  # fmt: skip


def _session(db: Db, r: Recipient, request: Request, method: str) -> dict[str, Any]:
    audit.record(db, _external(db, r, request, method), "signer.authenticated", "document",
                 r.document_id, recipient=r.email, method=method)  # fmt: skip
    token = sessions.encode("signer", str(r.id), SESSION_MINUTES, epoch=r.session_epoch,
                            method=method)  # fmt: skip
    return {"recipient_id": r.id, "session": token, "requires": None}


def branding(org: Organization) -> dict[str, Any]:
    brand = org.settings.get("branding") or {}
    return {"display_name": brand.get("display_name") or org.name, "accent": brand.get("accent"),
            "logo_url": brand.get("logo_url")}  # fmt: skip


@router.post("/open")
def open_link(body: TokenBody, request: Request, db: Db) -> dict[str, Any]:
    """Start from an emailed link. The link alone reveals nothing about the document."""
    r = _by_token(db, request, body.token)
    org = db.get_one(Organization, r.org_id)
    brand, privacy = branding(org), legal.privacy_text(org)
    if r.auth_method == "link":
        return _session(db, r, request, "link") | {"branding": brand, "privacy": privacy}
    name, _, domain = r.email.partition("@")
    return {"recipient_id": r.id, "session": None, "requires": r.auth_method, "branding": brand,
            "privacy": privacy,
            "email_hint": f"{name[:1]}***@{domain}"}  # fmt: skip


@router.post("/code", status_code=204)
def send_code(body: TokenBody, request: Request, db: Db) -> None:
    """Email a one-time code to the address on the document, never to one the caller enters."""
    r = _by_token(db, request, body.token)
    if r.auth_method != "email_otp":
        raise conflict("not_needed", "This document does not use one-time codes.")
    rate_limit(f"code:{r.id}", 5, 900)
    code = f"{secrets.randbelow(1_000_000):06d}"
    r.otp_hash = keyed_digest(f"otp:{r.id}", code)
    r.otp_expires_at = datetime.now(UTC) + timedelta(minutes=CODE_MINUTES)
    org, doc = db.get_one(Organization, r.org_id), db.get_one(Document, r.document_id)
    subject, text = notify.render(org, "otp", {"title": doc.title, "comment": code})
    notify.email(db, org, r.email, subject, text, dedupe=f"otp:{uuid.uuid4()}")
    audit.record(db, _external(db, r, request, "link"), "signer.code_sent", "document", doc.id,
                 recipient=r.email)  # fmt: skip


@router.post("/verify")
def verify_code(body: CodeBody, request: Request, db: Db) -> dict[str, Any]:
    r = _by_token(db, request, body.token)
    # Counted in its own transaction, so a wrong guess stays counted when this one rolls back.
    rate_limit(f"guess:{r.id}", 5, 900)
    if r.auth_method == "email_otp":
        now = datetime.now(UTC)
        live = r.otp_hash is not None and r.otp_expires_at is not None and r.otp_expires_at > now
        good = live and same(r.otp_hash or "", keyed_digest(f"otp:{r.id}", body.code.strip()))
    else:
        good = r.auth_method == "access_code" and same(
            r.access_code_hash or "", keyed_digest(f"access:{r.id}", body.code)
        )
    if not good:
        audit.record(db, _external(db, r, request, "link"), "signer.code_rejected", "document",
                     r.document_id, recipient=r.email)  # fmt: skip
        db.commit()
        raise invalid("code_invalid", "This code is wrong or has expired.")
    r.otp_hash = r.otp_expires_at = None
    return _session(db, r, request, r.auth_method)


# ------------------------------------------------------------------ signer of this request


def current_signer(recipient_id: uuid.UUID, request: Request, db: Db) -> signing.Signer:
    """Accept the account the task is assigned to, or a session opened from the personal link."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    external = scheme.lower() == "signer"
    if external:
        claims = sessions.decode("signer", token)
        if claims["sub"] != str(recipient_id):
            raise not_found("Task")
        r = db.get(Recipient, recipient_id)
        if r is None or r.session_epoch != claims["epoch"] or r.user_id is not None:
            raise sessions.unauthorized("This signing session has ended. Open the link again.")
        scope_to_org(db, r.org_id)
        rate_limit(f"signer:{r.id}", 240)
        actor, method = _external(db, r, request, claims["method"]), claims["method"]
    else:
        actor = current_actor(request, db)
        if actor.type != "user":
            raise forbidden("API credentials cannot sign.")
        r = db.get(Recipient, recipient_id)
        if r is None or r.user_id != actor.user_id:
            raise not_found("Task")
        actor.require("signing.act")
        method = actor.auth or "account"
    if r.status == "waiting":
        raise conflict("not_your_turn", "It is not your turn yet. You will get a message.")
    if r.status in GONE:
        raise conflict("reassigned", "This task was given to somebody else.")
    return signing.Signer(r, actor, method)


CurrentSigner = Annotated[signing.Signer, Depends(current_signer)]


@router.get("/{recipient_id}")
def state(s: CurrentSigner, db: Db) -> dict[str, Any]:
    r = s.recipient
    doc = db.get_one(Document, r.document_id)
    org = db.get_one(Organization, doc.org_id)
    task = db.scalars(
        select(WorkflowTask).where(WorkflowTask.recipient_id == r.id, WorkflowTask.status == "open")
    ).first()  # fmt: skip
    if r.viewed_at is None:
        r.viewed_at = datetime.now(UTC)
        if r.status == "active":
            r.status = "viewed"
        if doc.status == "sent":
            move(db, doc, "viewed", s.actor)
        audit.record(db, s.actor, "document.viewed", "document", doc.id, recipient=r.email)
        notify.emit(db, doc.org_id, "recipient.viewed", doc, recipient=r.email)
    text = legal.consent_text(org)
    assert doc.current_version is not None
    mine = [f for f in doc.fields if f.recipient_id == r.id and f.filled_at is None]
    now = values.utcnow()
    filled = {
        str(f.id): values.automatic(f, r, org, now) for f in mine if f.type not in ("rejection",)
    }
    files = db.scalars(select(DocumentAttachment).where(DocumentAttachment.recipient_id == r.id))
    return {
        "recipient": {"id": r.id, "name": r.name, "email": r.email, "action": r.action,
                      "status": r.status, "external": r.user_id is None},
        "document": {"id": doc.id, "title": doc.title, "message": doc.message,
                     "status": doc.status, "sender": doc.owner.full_name,
                     "pages": doc.current_version.pages, "sha256": doc.current_version.sha256,
                     "completed": doc.completed_at is not None, "finalizing": doc.finalizing,
                     "can_download": not doc.classification.policy.get("block_download")},
        "task": {"id": task.id, "kind": task.kind, "due_at": task.due_at} if task else None,
        "fields": [field_out(f) | {"automatic": filled.get(str(f.id)) or None} for f in mine]
                  if task else [],
        "known_values": {f.key: f.value for f in doc.fields if f.value is not None
                         and f.recipient_id == r.id},
        "attachments": [{"field_id": a.field_id, "filename": a.filename} for a in files],
        "consent": {"text": text, "hash": legal.fingerprint(text),
                    "given": r.consent_at is not None},
        "privacy": legal.privacy_text(org),
        "can_delegate": r.user_id is not None and s.actor.can("signing.delegate"),
        "auth_method": s.auth_method, "branding": branding(org),
        "max_upload_mb": settings.max_upload_mb,
    }  # fmt: skip


@router.get("/{recipient_id}/content")
def content(
    s: CurrentSigner, db: Db, kind: Literal["current", "certificate"] = "current",
    download: bool = False, range_header: Annotated[str | None, Header(alias="Range")] = None,
) -> Response:  # fmt: skip
    doc = db.get_one(Document, s.recipient.document_id)
    wanted = doc.current_version_id if kind == "current" else doc.certificate_version_id
    version = next((v for v in doc.versions if v.id == wanted), None)
    if version is None:
        raise not_found("File")
    if download:
        if doc.classification.policy.get("block_download"):
            raise forbidden(f"“{doc.classification.name}” documents cannot be downloaded.")
        audit.record(db, s.actor, "document.downloaded", "document", doc.id, sha256=version.sha256)
    name = doc.title if kind == "current" else f"{doc.title} certificate"
    return pdf_response(version.blob, f"{name}.pdf", range_header=range_header, inline=not download)


class ConsentBody(BaseModel):
    hash: str = Field(max_length=64)


@router.post("/{recipient_id}/consent", status_code=204)
def consent(body: ConsentBody, s: CurrentSigner, db: Db) -> None:
    """Record agreement to the exact disclosure text that was shown."""
    doc = signing.lock(db, s.recipient.document_id)
    org = db.get_one(Organization, doc.org_id)
    text, notice = legal.consent_text(org), legal.privacy_text(org)
    if body.hash != legal.fingerprint(text):
        raise conflict("disclosure_changed", "The disclosure changed. Read it again.")
    legal.keep(db, org, "consent", text)
    privacy = legal.keep(db, org, "privacy", notice) if notice else None
    s.recipient.consent_at, s.recipient.consent_hash = datetime.now(UTC), body.hash
    audit.record(db, s.actor, "signer.consented", "document", doc.id, disclosure_sha256=body.hash,
                 privacy_sha256=privacy, recipient=s.recipient.email)  # fmt: skip


class LegalRequest(BaseModel):
    kind: Literal["withdraw_consent", "paper_copy"]
    note: str = Field("", max_length=1000)


@router.post("/{recipient_id}/legal-request", status_code=204)
def legal_request(body: LegalRequest, s: CurrentSigner, db: Db) -> None:
    """Withdraw the agreement before signing, or ask the sender for a paper copy."""
    rate_limit(f"legal:{s.recipient.id}", 5, 3600)
    doc = (signing.lock(db, s.recipient.document_id) if body.kind == "withdraw_consent"
           else db.get_one(Document, s.recipient.document_id))  # fmt: skip
    signing.legal_request(db, doc, s, body.kind, body.note.strip())


@router.post("/{recipient_id}/attachments", status_code=201)
def attach(
    s: CurrentSigner, db: Db, field_id: Annotated[uuid.UUID, Form()],
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:  # fmt: skip
    doc = signing.lock(db, s.recipient.document_id)
    signing.open_task(db, s.recipient)
    f = next((f for f in doc.fields if f.id == field_id), None)
    if f is None or f.type != "attachment" or f.recipient_id != s.recipient.id or f.filled_at:
        raise not_found("Field")
    data = file.file.read()
    scanning.check_size(data)
    name = scanning.clean_filename(file.filename, "attachment")
    kind = scanning.attachment_type(name, data)
    scanning.malware(data)
    old = select(DocumentAttachment).where(DocumentAttachment.field_id == f.id)
    for row in db.scalars(old):
        row.blob.deleted_at = datetime.now(UTC)
        db.delete(row)
    blob = storage.save(db, doc.org_id, data, kind)
    db.add(DocumentAttachment(org_id=doc.org_id, document_id=doc.id, recipient_id=s.recipient.id,
                              field_id=f.id, blob_id=blob.id, filename=name,
                              uploaded_by=s.actor.user_id))  # fmt: skip
    audit.record(db, s.actor, "document.attachment_added", "document", doc.id, filename=name,
                 sha256=blob.sha256)  # fmt: skip
    return {"field_id": f.id, "filename": name}


class Mark(BaseModel):
    method: Literal["typed", "drawn", "uploaded", "saved"]
    image: str | None = Field(None, max_length=3_000_000, description="PNG or JPEG, base64")
    profile_id: uuid.UUID | None = None


class SubmitBody(BaseModel):
    version_sha256: str = Field(max_length=64)
    values: dict[str, str | bool | None] = Field(default_factory=dict, max_length=2000)
    signature: Mark | None = None
    initials: Mark | None = None
    timezone: str | None = Field(None, max_length=64)
    comment: str | None = Field(None, max_length=2000)
    intent: Literal[True] = Field(description="The person confirmed that they want to sign")


def _submission(db: Db, s: signing.Signer, body: SubmitBody) -> signing.Submission:
    images = {}
    for kind in ("signature", "initials"):
        mark: Mark | None = getattr(body, kind)
        if mark is None:
            continue
        if mark.method == "saved":
            if mark.profile_id is None:
                raise invalid("signature", "Choose a saved signature.")
            images[kind] = ("saved", signing.profile_image(db, s.actor, mark.profile_id, kind))
        else:
            images[kind] = (mark.method, scanning.signature_image(_b64(mark.image or "")))
    return signing.Submission(dict(body.values), images, body.timezone, body.version_sha256,
                              body.comment)  # fmt: skip


def _b64(value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise invalid("encoding", "This value is not valid base64.") from exc


@router.post("/{recipient_id}/complete", status_code=204)
def complete(body: SubmitBody, s: CurrentSigner, db: Db) -> None:
    """Sign, approve, review or acknowledge."""
    doc = signing.lock(db, s.recipient.document_id)
    signing.act(db, doc, s, _submission(db, s, body))


class RefuseBody(BaseModel):
    action: Literal["reject", "decline", "request_changes", "return"]
    comment: str = Field(min_length=1, max_length=2000)
    timezone: str | None = Field(None, max_length=64)


@router.post("/{recipient_id}/refuse", status_code=204)
def refuse(body: RefuseBody, s: CurrentSigner, db: Db) -> None:
    doc = signing.lock(db, s.recipient.document_id)
    signing.refuse(db, doc, s, body.action, body.comment, body.timezone)


class DelegateBody(BaseModel):
    user_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/{recipient_id}/delegate", status_code=204)
def delegate(body: DelegateBody, s: CurrentSigner, db: Db) -> None:
    if s.recipient.user_id is None:
        raise forbidden("Ask the sender to add the other person instead.")
    s.actor.require("signing.delegate")
    doc = signing.lock(db, s.recipient.document_id)
    to = db.get(User, body.user_id)
    if to is None or to.id == s.actor.user_id:
        raise invalid("delegate_target", "Choose an active colleague.")
    signing.delegate(db, doc, s.recipient, to, s.actor, body.reason)


@router.get("/{recipient_id}/saved")
def saved(s: CurrentSigner, db: Db) -> list[dict[str, Any]]:
    if s.actor.user_id is None:
        return []
    rows = db.scalars(select(SignatureProfile).where(SignatureProfile.user_id == s.actor.user_id))
    return [{"id": p.id, "kind": p.kind, "is_default": p.is_default,
             "image": base64.b64encode(storage.load(p.blob)).decode()} for p in rows]  # fmt: skip


# ------------------------------------------------------------------ certificate signatures


class PrepareBody(SubmitBody):
    certificate: str = Field(max_length=20_000, description="Signing certificate, DER, base64")
    chain: list[str] = Field(default_factory=list, max_length=8)


class FinishBody(BaseModel):
    session_id: uuid.UUID
    signature: str = Field(max_length=10_000, description="Raw signature, base64")


def _digital(s: signing.Signer) -> None:
    if s.actor.type == "user":
        s.actor.require("signing.digital")


@router.post("/{recipient_id}/certificate/prepare")
def certificate_prepare(body: PrepareBody, s: CurrentSigner, db: Db) -> dict[str, Any]:
    """Return the bytes to sign. The private key stays with the signer and is never sent here."""
    _digital(s)
    doc = signing.lock(db, s.recipient.document_id)
    try:
        cert = x509.load_der_x509_certificate(_b64(body.certificate))
        chain = [x509.load_der_x509_certificate(_b64(c)) for c in body.chain]
    except ValueError as exc:
        raise invalid("certificate", "This is not a valid X.509 certificate.") from exc
    out = signing.digital_prepare(db, doc, s, _submission(db, s, body), cert, chain)
    audit.record(db, s.actor, "signer.certificate_presented", "document", doc.id,
                 subject=cert.subject.rfc4514_string())  # fmt: skip
    return out


@router.post("/{recipient_id}/certificate/complete", status_code=204)
def certificate_complete(body: FinishBody, s: CurrentSigner, db: Db) -> None:
    _digital(s)
    doc = signing.lock(db, s.recipient.document_id)
    signing.digital_complete(db, doc, s, body.session_id, _b64(body.signature))
