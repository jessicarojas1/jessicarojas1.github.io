"""Documents, versions, fields, signature profiles."""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import selectinload

from app.core.errors import conflict, forbidden, invalid, not_found
from app.models import (
    Blob,
    Department,
    Document,
    DocumentShare,
    DocumentVersion,
    Favorite,
    Group,
    Recipient,
    SavedView,
    SignatureProfile,
    User,
)
from app.pdf import sandbox
from app.services import access, audit, documents, scanning, storage

from .deps import CurrentActor, Db, scoped
from .idempotency import IdempotentRoute

router = APIRouter(
    prefix="/api/v1",
    tags=["documents"],
    dependencies=[Depends(scoped("documents"))],
    route_class=IdempotentRoute,
)
SORTS = {
    "updated": Document.updated_at, "created": Document.created_at, "title": Document.title,
    "due": Document.due_at, "status": Document.status,
}  # fmt: skip
STREAM = 1024 * 1024


def version_out(v: DocumentVersion) -> dict[str, Any]:
    return {
        "id": v.id, "number": v.number, "kind": v.kind, "note": v.note, "sha256": v.sha256,
        "size": v.size, "pages": v.pages, "signatures": v.signatures, "created_at": v.created_at,
    }  # fmt: skip


def summary(doc: Document, favorites: set[uuid.UUID] | None = None) -> dict[str, Any]:
    return {
        "id": doc.id, "title": doc.title, "status": doc.status, "doc_type": doc.doc_type,
        "owner": {"id": doc.owner.id, "name": doc.owner.full_name},
        "department": doc.department.name if doc.department else None,
        "classification": {"key": doc.classification.key, "name": doc.classification.name},
        "due_at": doc.due_at, "expiration_date": doc.expiration_date, "sent_at": doc.sent_at,
        "completed_at": doc.completed_at, "created_at": doc.created_at,
        "updated_at": doc.updated_at, "finalizing": doc.finalizing,
        "favorite": doc.id in (favorites or set()),
    }  # fmt: skip


def detail(doc: Document, level: str) -> dict[str, Any]:
    out = {**summary(doc), "access": level}
    if level == "metadata":
        return out
    out |= {
        "description": doc.description, "message": doc.message, "amount": doc.amount,
        "currency": doc.currency, "metadata": doc.doc_metadata, "routing": doc.routing,
        "effective_date": doc.effective_date, "classification_id": doc.classification_id,
        "department_id": doc.department_id, "verification_code": doc.verification_code,
        "current_version": version_out(doc.current_version) if doc.current_version else None,
        "versions": [version_out(v) for v in doc.versions],
        "fields": [field_out(f) for f in doc.fields],
        "recipients": [recipient_out(r) for r in doc.recipients if r.status != "removed"],
        "workflow_version_id": doc.workflow_version_id,
        "certificate_version_id": doc.certificate_version_id, "round": doc.round,
        "closed_reason": doc.closed_reason, "retain_until": doc.retain_until,
        "block_download": bool(doc.classification.policy.get("block_download")),
    }  # fmt: skip
    return out


def recipient_out(r: Recipient) -> dict[str, Any]:
    return {
        "id": r.id, "role_key": r.role_key, "name": r.name, "email": r.email, "user_id": r.user_id,
        "position": r.position, "action": r.action, "status": r.status, "due_days": r.due_days,
        "auth_method": r.auth_method, "has_access_code": r.access_code_hash is not None,
        "viewed_at": r.viewed_at, "completed_at": r.completed_at,
        "delegated_from_id": r.delegated_from_id,
    }  # fmt: skip


def field_out(f: Any) -> dict[str, Any]:
    names = ("id", "key", "label", "type", "page", "x", "y", "w", "h", "required", "config",
             "recipient_id", "source_name")  # fmt: skip
    return {n: getattr(f, n) for n in names}


@router.get("/documents")
def list_documents(
    actor: CurrentActor, db: Db,
    view: Literal["all", "mine", "drafts", "completed", "favorites", "shared"] = "all",
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[list[str] | None, Query()] = None,
    department_id: uuid.UUID | None = None, doc_type: str | None = None,
    created_from: date | None = None, created_to: date | None = None,
    sort: str = "updated", order: Literal["asc", "desc"] = "desc",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:  # fmt: skip
    where = [access.visible(actor), Document.status != "disposed"]
    if view == "mine":
        where.append(Document.owner_id == actor.user_id)
    elif view == "drafts":
        where += [Document.owner_id == actor.user_id, Document.status.in_(documents.EDITABLE)]
    elif view == "completed":
        where.append(Document.status == "completed")
    elif view == "shared":
        where.append(Document.owner_id != actor.user_id)
    elif view == "favorites":
        mine = select(Favorite.document_id).where(Favorite.user_id == actor.user_id)
        where.append(Document.id.in_(mine))
    if q:
        words = func.websearch_to_tsquery("simple", q)
        pattern = "%" + q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
        inside = Document.search_vector.op("@@")(words)
        if actor.can("document.view_metadata"):
            # They see that documents exist, but a match inside one would reveal its contents.
            inside = inside & access.visible(actor, contents=True)
        where.append(or_(Document.title.ilike(pattern), inside))
    if status:
        where.append(Document.status.in_(status))
    if department_id:
        where.append(Document.department_id == department_id)
    if doc_type:
        where.append(Document.doc_type == doc_type)
    if created_from:
        where.append(Document.created_at >= created_from)
    if created_to:
        where.append(func.date(Document.created_at) <= created_to)
    column = SORTS.get(sort, Document.updated_at)
    total = db.scalar(select(func.count()).select_from(Document).where(*where)) or 0
    rows = db.scalars(
        select(Document).where(*where)
        .options(selectinload(Document.owner), selectinload(Document.department),
                 selectinload(Document.classification))
        .order_by(column.asc().nulls_last() if order == "asc" else column.desc().nulls_last(),
                  Document.id)
        .offset((page - 1) * size).limit(size)
    ).all()  # fmt: skip
    marked = set(db.scalars(select(Favorite.document_id).where(Favorite.user_id == actor.user_id)))
    return {"items": [summary(d, marked) for d in rows], "total": total, "page": page, "size": size}


@router.post("/documents", status_code=201)
def upload(
    actor: CurrentActor, db: Db, files: Annotated[list[UploadFile], File()],
    title: Annotated[str | None, Form(max_length=300)] = None,
    password: Annotated[str, Form(max_length=256)] = "",
    remove_active_content: Annotated[bool, Form()] = False,
    classification_id: Annotated[uuid.UUID | None, Form()] = None,
    merge: Annotated[bool, Form()] = False,
) -> dict[str, Any]:  # fmt: skip
    """Upload one or more PDFs. With ``merge`` they become one document."""
    actor.require("document.create")
    if len(files) > 20:
        raise invalid("too_many_files", "Upload at most 20 files at a time.")
    ready = []
    for f in files:
        name = scanning.clean_filename(f.filename)
        info, data = documents.ingest(
            f.file.read(), password=password, remove_active=remove_active_content
        )
        ready.append((name.rsplit(".", 1)[0] or name, info, data))
    if merge and len(ready) > 1:
        _, merged = sandbox.run("merge", *(r[2] for r in ready), count=len(ready), want_output=True)
        assert merged is not None
        info, _ = sandbox.run("inspect", merged)
        ready = [(ready[0][0], info, merged)]
    out = []
    for name, info, data in ready:
        doc = documents.create(db, actor, title=title if title and len(ready) == 1 else name,
                               data=data, info=info, class_id=classification_id)  # fmt: skip
        out.append({**detail(doc, "manage"), "form_fields": info["form_fields"]})
    return {"items": out}


@router.get("/documents/{doc_id}")
def get_document(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "metadata")
    level = access.level(db, actor, doc)
    if level != "metadata":
        audit.record_view(db, actor, doc.id)
    out = detail(doc, level)
    if level == "metadata" and actor.can("workflow.administer"):
        # They keep documents moving, so they see who has to act, but no contents.
        out["recipients"] = [recipient_out(r) for r in doc.recipients if r.status != "removed"]
        out["closed_reason"] = doc.closed_reason
    return out


class DocumentPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    description: str | None = Field(None, max_length=4000)
    message: str | None = Field(None, max_length=4000)
    doc_type: str | None = Field(None, max_length=80)
    classification_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    amount: Decimal | None = Field(None, max_digits=18, decimal_places=2)
    currency: str | None = Field(None, pattern="^[A-Z]{3}$")
    metadata: dict[str, str | int | float | bool | None] | None = Field(None, max_length=50)
    effective_date: date | None = None
    expiration_date: date | None = None
    due_at: datetime | None = None
    routing: Literal["sequential", "parallel"] | None = None


@router.patch("/documents/{doc_id}")
def patch_document(
    doc_id: uuid.UUID, body: DocumentPatch, actor: CurrentActor, db: Db
) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    documents.require_editable(doc)
    changes = body.model_dump(exclude_unset=True)
    if "classification_id" in changes:
        found = documents.classification(db, actor, changes["classification_id"])
        if found.rank < doc.classification.rank:
            actor.require("compliance.classifications")
        changes["classification_id"] = found.id
    if "metadata" in changes:
        changes["doc_metadata"] = changes.pop("metadata") or {}
    if changes.get("department_id"):
        dept = db.get(Department, changes["department_id"])
        if dept is None or dept.org_id != doc.org_id:
            raise not_found("Department")
    if changes.get("due_at") and changes["due_at"].tzinfo is None:
        raise invalid("due_at", "The deadline needs a time zone.")
    before = {k: getattr(doc, k) for k in changes}
    for key, value in changes.items():
        setattr(doc, key, value)
    db.flush()
    db.refresh(doc)
    audit.record(db, actor, "document.updated", "document", doc.id, before=before, after=changes)
    return detail(doc, "manage")


class PageSpec(BaseModel):
    index: int = Field(ge=0)
    rotate: Literal[0, 90, 180, 270] = 0


class PagesBody(BaseModel):
    pages: list[PageSpec] = Field(min_length=1, max_length=5000)


@router.put("/documents/{doc_id}/pages")
def edit_pages(doc_id: uuid.UUID, body: PagesBody, actor: CurrentActor, db: Db) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    documents.edit_pages(db, doc, actor, [p.model_dump() for p in body.pages])
    return detail(doc, "manage")


@router.post("/documents/{doc_id}/extract", status_code=201)
def extract(doc_id: uuid.UUID, body: PagesBody, actor: CurrentActor, db: Db) -> dict[str, Any]:
    """Copy selected pages to a new draft. The source document does not change."""
    actor.require("document.create")
    doc = access.document(db, actor, doc_id, "view")
    access.may_download(actor, doc)  # the copy would belong to the caller
    assert doc.current_version is not None
    data = storage.load(doc.current_version.blob)
    _, out = sandbox.run("edit_pages", data, pages=[p.model_dump() for p in body.pages],
                         want_output=True)  # fmt: skip
    assert out is not None
    info, _ = sandbox.run("inspect", out)
    new = documents.create(db, actor, title=f"{doc.title} (extract)", data=out, info=info,
                           class_id=doc.classification_id)  # fmt: skip
    audit.record(db, actor, "document.pages_extracted", "document", doc.id, new_document=new.id)
    return detail(new, "manage")


@router.get("/documents/{doc_id}/form-fields")
def form_fields(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    """Fillable fields that the PDF already contains, for the editor."""
    doc = access.document(db, actor, doc_id, "manage")
    assert doc.current_version is not None
    info, _ = sandbox.run("inspect", storage.load(doc.current_version.blob))
    return info["form_fields"]


class FieldBody(BaseModel):
    id: uuid.UUID | None = None
    key: str = Field(min_length=1, max_length=80, pattern=r"^[^{}]+$")
    label: str | None = Field(None, max_length=200)
    type: str = Field(max_length=40)
    page: int = Field(ge=0)
    x: float
    y: float
    w: float
    h: float
    required: bool = True
    recipient_id: uuid.UUID | None = None
    source_name: str | None = Field(None, max_length=500)
    config: dict[str, Any] = Field(default_factory=dict, max_length=40)


@router.put("/documents/{doc_id}/fields")
def save_fields(
    doc_id: uuid.UUID, body: Annotated[list[FieldBody], Field(max_length=2000)],
    actor: CurrentActor, db: Db,
) -> list[dict[str, Any]]:  # fmt: skip
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    rows = documents.replace_fields(db, doc, actor, [f.model_dump() for f in body])
    return [field_out(f) for f in rows]


@router.delete("/documents/{doc_id}", status_code=204)
def delete_draft(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    """Dispose of a draft that was never sent. The audit history stays."""
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    if doc.sent_at is not None or doc.status not in documents.EDITABLE:
        raise conflict("not_draft", "Only drafts that were never sent can be deleted.")
    if documents.on_hold(db, doc):
        raise conflict("legal_hold", "This document is under a legal hold.")
    blobs = select(DocumentVersion.blob_id).where(DocumentVersion.document_id == doc.id)
    for blob in db.scalars(select(Blob).where(Blob.id.in_(blobs))):
        blob.deleted_at = func.now()
    doc.status, doc.search_text = "disposed", None
    audit.record(db, actor, "document.deleted", "document", doc.id, title=doc.title)


# ------------------------------------------------------------------ content


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first, _, last = header[6:].partition("-")
    try:
        if first:
            start, end = int(first), int(last) + 1 if last else size
        else:
            start, end = max(0, size - int(last)), size
    except ValueError:
        return None
    return (start, min(end, size)) if 0 <= start < min(end, size) else None


def pdf_response(blob: Blob, filename: str, *, range_header: str | None, inline: bool) -> Response:
    """Stream a file, decrypting chunk by chunk, with byte ranges for the viewer."""
    span = _parse_range(range_header, blob.size)
    start, end = span or (0, blob.size)

    def body() -> Any:
        for pos in range(start, end, STREAM):
            yield storage.read_range(blob, pos, min(pos + STREAM, end))

    storage.read_range(blob, start, min(start + 1, end))  # fail before the headers are sent
    headers = {
        "Accept-Ranges": "bytes", "Content-Length": str(end - start),
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; "
                               f"filename*=UTF-8''{quote(filename, safe='')}",
    }  # fmt: skip
    if span:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{blob.size}"
    return StreamingResponse(body(), 206 if span else 200, headers, blob.content_type)


@router.get("/documents/{doc_id}/versions/{number}/content")
def content(
    doc_id: uuid.UUID, number: int, actor: CurrentActor, db: Db, download: bool = False,
    range_header: Annotated[str | None, Header(alias="Range")] = None,
) -> Response:  # fmt: skip
    doc = access.document(db, actor, doc_id, "view")
    version = next((v for v in doc.versions if v.number == number), None)
    if version is None:
        raise not_found("Version")
    if download:
        access.may_download(actor, doc)
        audit.record(db, actor, "document.downloaded", "document", doc.id, version=number,
                     sha256=version.sha256)  # fmt: skip
    else:
        audit.record_view(db, actor, doc.id)
    suffix = " certificate" if version.id == doc.certificate_version_id else ""
    return pdf_response(version.blob, f"{doc.title}{suffix}.pdf", range_header=range_header,
                        inline=not download)  # fmt: skip


# ------------------------------------------------------------------ sharing and views


class ShareBody(BaseModel):
    user_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    level: Literal["view", "manage"] = "view"


@router.get("/documents/{doc_id}/shares")
def list_shares(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    access.document(db, actor, doc_id, "manage")
    rows = db.execute(
        select(DocumentShare, User.full_name, Group.name)
        .outerjoin(User, User.id == DocumentShare.user_id)
        .outerjoin(Group, Group.id == DocumentShare.group_id)
        .where(DocumentShare.document_id == doc_id)
    ).all()
    return [{"id": s.id, "level": s.level, "user_id": s.user_id, "group_id": s.group_id,
             "name": person or group} for s, person, group in rows]  # fmt: skip


@router.put("/documents/{doc_id}/shares", status_code=204)
def share(doc_id: uuid.UUID, body: ShareBody, actor: CurrentActor, db: Db) -> None:
    actor.require("document.share")
    doc = access.document(db, actor, doc_id, "manage")
    if (body.user_id is None) == (body.group_id is None):
        raise invalid("share_target", "Choose one person or one group.")
    target = db.get(User, body.user_id) if body.user_id else db.get(Group, body.group_id)
    if target is None or target.org_id != actor.org_id:
        raise not_found("Person or group")
    db.execute(
        delete(DocumentShare).where(
            DocumentShare.document_id == doc.id,
            DocumentShare.user_id.is_not_distinct_from(body.user_id),
            DocumentShare.group_id.is_not_distinct_from(body.group_id),
        )
    )
    db.add(DocumentShare(org_id=doc.org_id, document_id=doc.id, **body.model_dump()))
    audit.record(db, actor, "document.shared", "document", doc.id, **body.model_dump())


@router.delete("/documents/{doc_id}/shares/{share_id}", status_code=204)
def unshare(doc_id: uuid.UUID, share_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    doc = access.document(db, actor, doc_id, "manage")
    row = db.get(DocumentShare, share_id)
    if row is None or row.document_id != doc.id:
        raise not_found("Share")
    db.delete(row)
    audit.record(db, actor, "document.unshared", "document", doc.id, user_id=row.user_id,
                 group_id=row.group_id)  # fmt: skip


@router.put("/documents/{doc_id}/favorite", status_code=204)
def favorite(doc_id: uuid.UUID, on: bool, actor: CurrentActor, db: Db) -> None:
    doc = access.document(db, actor, doc_id, "metadata")
    row = db.get(Favorite, (actor.user_id, doc.id))
    if on and row is None:
        db.add(Favorite(org_id=doc.org_id, user_id=actor.user_id, document_id=doc.id))
    elif not on and row is not None:
        db.delete(row)


class ViewBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    query: dict[str, Any] = Field(max_length=20)


@router.get("/saved-views")
def saved_views(actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(SavedView).where(SavedView.user_id == actor.user_id)
                      .order_by(SavedView.name))  # fmt: skip
    return [{"id": v.id, "name": v.name, "query": v.query} for v in rows]


@router.post("/saved-views", status_code=201)
def save_view(body: ViewBody, actor: CurrentActor, db: Db) -> dict[str, Any]:
    row = SavedView(org_id=actor.org_id, user_id=actor.user_id, name=body.name, query=body.query)
    db.add(row)
    db.flush()
    return {"id": row.id, "name": row.name, "query": row.query}


@router.delete("/saved-views/{view_id}", status_code=204)
def delete_view(view_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    row = db.get(SavedView, view_id)
    if row is None or row.user_id != actor.user_id:
        raise not_found("Saved view")
    db.delete(row)


# ------------------------------------------------------------------ signature profiles


class ProfileBody(BaseModel):
    kind: Literal["signature", "initials"]
    method: Literal["typed", "drawn", "uploaded"]
    style: str | None = Field(None, max_length=60)
    image: str = Field(max_length=3_000_000, description="PNG or JPEG, base64")


@router.get("/me/signatures")
def my_signatures(actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SignatureProfile).where(SignatureProfile.user_id == actor.user_id)
        .order_by(SignatureProfile.created_at)
    )  # fmt: skip
    return [
        {"id": p.id, "kind": p.kind, "method": p.method, "style": p.style,
         "is_default": p.is_default, "image": base64.b64encode(storage.load(p.blob)).decode()}
        for p in rows
    ]  # fmt: skip


@router.post("/me/signatures", status_code=201)
def add_signature(
    body: ProfileBody, request: Request, actor: CurrentActor, db: Db
) -> list[dict[str, Any]]:
    if actor.type != "user":  # a signature belongs to a signed-in person, never to a credential
        raise forbidden()
    try:
        image = scanning.signature_image(base64.b64decode(body.image, validate=True))
    except binascii.Error as exc:
        raise invalid("image_type", "Use a PNG or JPEG image.") from exc
    mine = db.scalars(
        select(SignatureProfile).where(
            SignatureProfile.user_id == actor.user_id, SignatureProfile.kind == body.kind
        )
    ).all()
    if len(mine) >= 10:
        raise invalid("too_many", "Delete a saved signature before adding another.")
    for p in mine:
        p.is_default = False
    blob = storage.save(db, actor.org_id, image, "image/png")
    db.add(SignatureProfile(org_id=actor.org_id, user_id=actor.user_id, kind=body.kind,
                            method=body.method, style=body.style, blob_id=blob.id,
                            is_default=True))  # fmt: skip
    audit.record(db, actor, "signature_profile.created", "user", actor.user_id, kind=body.kind,
                 method=body.method)  # fmt: skip
    return my_signatures(actor, db)


@router.delete("/me/signatures/{profile_id}", status_code=204)
def delete_signature(profile_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    row = db.get(SignatureProfile, profile_id)
    if row is None or row.user_id != actor.user_id:
        raise not_found("Signature")
    row.blob.deleted_at = func.now()
    db.delete(row)
    audit.record(db, actor, "signature_profile.deleted", "user", actor.user_id, kind=row.kind)
