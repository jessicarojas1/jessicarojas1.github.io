"""Documents, versions and fields before sending."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

import re2
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import Actor
from app.core.errors import conflict, invalid
from app.models import (
    Blob,
    Classification,
    DigitalSignSession,
    Document,
    DocumentAttachment,
    DocumentField,
    DocumentVersion,
    LegalHold,
    RetentionPolicy,
    User,
)
from app.pdf import sandbox

from . import audit, scanning, storage, values

EDITABLE = {"draft", "preparing", "ready_to_send", "changes_requested", "returned", "recalled"}

AUTO_TYPES = {
    "full_name", "first_name", "last_name", "email", "job_title", "department", "company",
    "employee_number", "date_signed", "current_date", "time", "approval", "rejection", "stamp",
}  # fmt: skip
INPUT_TYPES = {
    "text", "multiline", "number", "currency", "checkbox", "radio", "dropdown", "date",
    "custom_date", "comments", "attachment", "custom",
}  # fmt: skip
SIGN_TYPES = {"signature", "initials", "digital_signature"}
FIELD_TYPES = AUTO_TYPES | INPUT_TYPES | SIGN_TYPES | {"calculated", "readonly"}


def verification_code() -> str:
    """100 bits, in groups that are easy to read aloud."""
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    raw = "".join(secrets.choice(alphabet) for _ in range(20))
    return "-".join(raw[i : i + 5] for i in range(0, 20, 5))


def classification(db: Session, actor: Actor, class_id: uuid.UUID | None) -> Classification:
    query = select(Classification).where(
        Classification.org_id == actor.org_id, Classification.enabled
    )
    if class_id:
        found = db.scalars(query.where(Classification.id == class_id)).first()
    else:
        found = db.scalars(query.where(Classification.key == "internal")).first()
        found = found or db.scalars(query.order_by(Classification.rank.desc())).first()
    if found is None:
        raise invalid("classification", "Choose an available classification.")
    allowed = found.policy.get("allowed_departments") or []
    if allowed and str(actor.department_id) not in allowed:
        raise invalid("classification", f"Your department cannot use “{found.name}”.")
    return found


def ingest(
    data: bytes, *, password: str = "", remove_active: bool = False
) -> tuple[dict[str, Any], bytes]:
    """Check an uploaded PDF. Returns its description and the bytes to keep."""
    scanning.check_size(data)
    scanning.malware(data)
    info, changed = sandbox.run("inspect", data, password=password, remove_active=remove_active)
    data = changed if changed is not None else data
    return {**info, "text": _text(data)}, data


def _text(data: bytes) -> str:
    return sandbox.run("extract_text", data)[0]["text"][:200_000]


def add_version(
    db: Session, doc: Document, data: bytes, kind: str, actor: Actor, *,
    pages: list[Any], signatures: list[Any] | None = None, note: str | None = None,
    current: bool = True, record: bool = True,
) -> DocumentVersion:  # fmt: skip
    """With ``record=False`` the caller calls ``record_version`` after its slow work, because the
    audit chain of the organization stays locked from the first record to the commit."""
    blob = storage.save(db, doc.org_id, data, "application/pdf")
    number = (
        db.scalar(
            select(func.max(DocumentVersion.number)).where(DocumentVersion.document_id == doc.id)
        )
        or 0
    ) + 1
    version = DocumentVersion(
        org_id=doc.org_id, document_id=doc.id, number=number, kind=kind, note=note,
        blob_id=blob.id, sha256=blob.sha256, size=blob.size, pages=pages,
        signatures=signatures or [], created_by=actor.user_id,
    )  # fmt: skip
    db.add(version)
    db.flush()
    if current:
        doc.current_version_id = version.id
        db.flush()
        db.expire(doc, ["current_version", "versions"])
    if record:
        record_version(db, actor, version)
    return version


def record_version(db: Session, actor: Actor, v: DocumentVersion) -> None:
    audit.record(db, actor, "document.version_added", "document", v.document_id, version=v.number,
                 kind=v.kind, sha256=v.sha256)  # fmt: skip


def create(
    db: Session, actor: Actor, *, title: str, data: bytes, info: dict[str, Any],
    class_id: uuid.UUID | None = None, department_id: uuid.UUID | None = None, **extra: Any,
) -> Document:  # fmt: skip
    # Before the first audit record: that one locks the organization's audit chain until the commit.
    text = info["text"] if "text" in info else _text(data)
    user = db.get_one(User, actor.user_id)
    retention = db.scalar(
        select(RetentionPolicy.id).where(
            RetentionPolicy.org_id == actor.org_id, RetentionPolicy.is_default
        )
    )
    doc = Document(
        org_id=actor.org_id, title=title[:300], owner_id=user.id, created_by=user.id,
        department_id=department_id or user.department_id,
        classification_id=classification(db, actor, class_id).id,
        retention_policy_id=retention, verification_code=verification_code(), search_text=text, **extra,
    )  # fmt: skip
    db.add(doc)
    db.flush()
    audit.record(db, actor, "document.created", "document", doc.id, title=doc.title,
                 changes=info["changes"])  # fmt: skip
    note = None
    if info["changes"]:
        names = {"active_content_removed": f"Removed {', '.join(info['active_removed'])}",
                 "encryption_removed": "Removed password protection"}  # fmt: skip
        note = "; ".join(names[c] for c in info["changes"])
    add_version(db, doc, data, "original", actor, pages=info["pages"],
                signatures=info["signatures"], note=note)  # fmt: skip
    return doc


def require_editable(doc: Document) -> None:
    if doc.status not in EDITABLE or doc.finalizing:
        raise conflict("not_editable", "This document was sent and can no longer be changed.")


def edit_pages(db: Session, doc: Document, actor: Actor, pages: list[dict[str, int]]) -> None:
    """Reorder, rotate or remove pages, and keep each field on the page it was placed on."""
    require_editable(doc)
    assert doc.current_version is not None
    before = doc.current_version
    data, moved = storage.load(before.blob), {p["index"]: i for i, p in enumerate(pages)}
    _, out = sandbox.run("edit_pages", data, pages=pages, want_output=True)
    assert out is not None
    info, _ = sandbox.run("inspect", out)
    add_version(db, doc, out, "edited", actor, pages=info["pages"], note="Pages changed")
    turned = {p["index"] for p in pages if p.get("rotate", 0) % 360}
    for f in list(doc.fields):
        if f.page not in moved or f.page in turned:
            db.delete(f)  # a rotated page has a new shape, so its fields have to be placed again
        else:
            f.page = moved[f.page]
    db.flush()
    db.expire(doc, ["fields"])


def on_hold(db: Session, doc: Document) -> bool:
    return bool(
        db.scalar(
            select(func.count()).select_from(LegalHold)
            .where(LegalHold.document_id == doc.id, LegalHold.released_at.is_(None))
        )
    )  # fmt: skip


def dispose(db: Session, doc: Document, actor: Actor, reason: str) -> None:
    """Destroy the contents. Without its wrapped key an object cannot be decrypted any more."""
    if on_hold(db, doc):
        raise conflict("legal_hold", f"“{doc.title}” is under a legal hold.")
    if doc.retain_until is None or doc.retain_until >= datetime.now(UTC).date():
        raise conflict("retention", f"“{doc.title}” has not reached the end of its retention.")
    from app.workflow.lifecycle import move

    versions = select(DocumentVersion.blob_id).where(DocumentVersion.document_id == doc.id)
    files = select(DocumentAttachment.blob_id).where(DocumentAttachment.document_id == doc.id)
    drafts = select(DigitalSignSession.blob_id).where(DigitalSignSession.document_id == doc.id)
    for blob in db.scalars(select(Blob).where(Blob.id.in_(versions.union(files, drafts)))):
        blob.deleted_at, blob.wrapped_key = datetime.now(UTC), ""
    for f in doc.fields:
        f.value = None
    doc.search_text = None
    move(db, doc, "disposed", actor, reason)


def check_field(field: dict[str, Any], pages: list[Any]) -> None:
    label = field.get("label") or field["key"]
    if field["type"] not in FIELD_TYPES:
        raise invalid("field_type", f"“{label}” has an unknown type.")
    if not 0 <= field["page"] < len(pages):
        raise invalid("field_page", f"“{label}” is on a page that does not exist.")
    inside = field["x"] + field["w"] <= 1.0001 and field["y"] + field["h"] <= 1.0001
    if min(field["x"], field["y"]) < 0 or min(field["w"], field["h"]) <= 0 or not inside:
        raise invalid("field_bounds", f"“{label}” does not fit on the page.")
    config = field["config"]
    if pattern := config.get("pattern"):
        check_pattern(pattern, label)
    if field["type"] == "dropdown" and not config.get("options"):
        raise invalid("field_options", f"“{label}” needs at least one option.")


def check_pattern(pattern: str, label: str) -> None:
    try:
        values.matches(pattern, "")
    except re2.error as exc:
        raise invalid("field_pattern", f"The pattern of “{label}” is not valid.") from exc
    if len(pattern) > 200:
        raise invalid("field_pattern", f"The pattern of “{label}” is too long.")


def replace_fields(
    db: Session, doc: Document, actor: Actor, items: list[dict[str, Any]]
) -> list[DocumentField]:
    """Save the whole field layout. Field ids sent by the editor are kept across saves."""
    require_editable(doc)
    assert doc.current_version is not None
    recipients = {r.id for r in doc.recipients}
    existing = {f.id: f for f in doc.fields}
    keep: set[uuid.UUID] = set()
    keys: set[str] = set()
    for item in items:
        check_field(item, doc.current_version.pages)
        if item["key"] in keys:
            raise invalid("field_key", f"Two fields are named “{item['key']}”.")
        keys.add(item["key"])
        if item["recipient_id"] and item["recipient_id"] not in recipients:
            raise invalid("field_recipient", f"“{item['key']}” has an unknown recipient.")
        row = existing.get(item["id"])
        if row is None:
            row = DocumentField(id=uuid.uuid4(), org_id=doc.org_id, document_id=doc.id)
            db.add(row)
        for name in ("key", "label", "type", "page", "x", "y", "w", "h", "required", "config",
                     "recipient_id", "source_name"):  # fmt: skip
            setattr(row, name, item[name])
        keep.add(row.id)
    for fid, row in existing.items():
        if fid not in keep:
            db.delete(row)
    db.flush()
    db.expire(doc, ["fields"])
    audit.record(db, actor, "document.fields_saved", "document", doc.id, count=len(items))
    return doc.fields
