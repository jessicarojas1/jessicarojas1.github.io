"""Templates, bulk sending and recurring documents."""

from __future__ import annotations

import io
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.context import Actor
from app.core.errors import conflict, forbidden, invalid, not_found
from app.models import (
    Document,
    Organization,
    Recurrence,
    SendBatch,
    SendBatchRow,
    Template,
    TemplateVersion,
    WorkflowTask,
)
from app.services import access, audit, jobs, notify, samples, signing, storage, templates
from app.services.schedule import next_run
from app.workflow.engine import day

from .deps import CurrentActor, Db, requires, scoped
from .documents import detail
from .idempotency import IdempotentRoute
from .sending import send_mode

router = APIRouter(
    prefix="/api/v1", tags=["templates"], dependencies=[Depends(scoped("templates"))],
    route_class=IdempotentRoute,
)  # fmt: skip


def can(permission: str) -> Any:
    return Annotated[Actor, Depends(requires(permission))]


def version_out(v: TemplateVersion) -> dict[str, Any]:
    return {"id": v.id, "number": v.number, "status": v.status, "roles": v.roles,
            "fields": v.fields, "pages": len(v.pages), "page_sizes": v.pages, "created_at": v.created_at,
            "published_at": v.published_at, "submitted_by": v.submitted_by}  # fmt: skip


def out(t: Template) -> dict[str, Any]:
    live = templates.published(t)
    latest = t.versions[-1] if t.versions else None
    return {
        "id": t.id, "name": t.name, "description": t.description, "category": t.category,
        "shared": t.shared, "active": t.active, "owner_id": t.owner_id,
        "department_id": t.department_id, "updated_at": t.updated_at,
        "published": version_out(live) if live else None,
        "latest": {"id": latest.id, "number": latest.number, "status": latest.status}
        if latest else None,
    }  # fmt: skip


def _load(db: Db, actor: Actor, item_id: uuid.UUID, *, edit: bool = False) -> Template:
    row = db.get(Template, item_id)
    if row is None or not templates.visible(row, actor):
        raise not_found("Template")
    if edit:
        actor.require("template.manage")
    return row


@router.get("/templates")
def list_templates(actor: can("template.view"), db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(Template).where(Template.org_id == actor.org_id)
                      .order_by(Template.category, Template.name))  # fmt: skip
    items = [out(t) for t in rows if templates.visible(t, actor)]
    if not actor.can("template.manage") and not actor.can("template.publish"):
        items = [i for i in items if i["published"] and i["active"]]
    return items


class TemplateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=1000)
    category: str | None = Field(None, max_length=80)
    shared: bool = True
    active: bool = True
    department_id: uuid.UUID | None = None


class NewTemplate(TemplateBody):
    document_id: uuid.UUID
    labels: dict[uuid.UUID, str] = Field(default_factory=dict, max_length=100)


class VersionBody(BaseModel):
    document_id: uuid.UUID
    labels: dict[uuid.UUID, str] = Field(default_factory=dict, max_length=100)


@router.post("/templates", status_code=201)
def create(body: NewTemplate, actor: can("template.manage"), db: Db) -> dict[str, Any]:
    """Make a template from a prepared draft."""
    doc = access.document(db, actor, body.document_id, "manage")
    row = Template(org_id=actor.org_id, owner_id=actor.user_id,
                   **body.model_dump(exclude={"document_id", "labels"}))  # fmt: skip
    db.add(row)
    db.flush()
    templates.new_version(db, row, doc, actor, body.labels)
    audit.record(db, actor, "template.created", "template", row.id, name=row.name)
    return out(row)


@router.post("/templates/samples", status_code=201)
def install_samples(actor: can("template.manage"), db: Db) -> dict[str, int]:
    actor.require("template.publish")
    return {"added": samples.install(db, actor)}


@router.get("/templates/{item_id}")
def get(item_id: uuid.UUID, actor: can("template.view"), db: Db) -> dict[str, Any]:
    row = _load(db, actor, item_id)
    return out(row) | {"versions": [version_out(v) for v in row.versions]}


@router.patch("/templates/{item_id}")
def update(
    item_id: uuid.UUID, body: TemplateBody, actor: can("template.manage"), db: Db
) -> dict[str, Any]:
    row = _load(db, actor, item_id, edit=True)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit.record(db, actor, "template.updated", "template", row.id, **body.model_dump())
    return out(row)


@router.post("/templates/{item_id}/versions", status_code=201)
def add_version(
    item_id: uuid.UUID, body: VersionBody, actor: can("template.manage"), db: Db
) -> dict[str, Any]:
    row = _load(db, actor, item_id, edit=True)
    doc = access.document(db, actor, body.document_id, "manage")
    v = templates.new_version(db, row, doc, actor, body.labels)
    audit.record(db, actor, "template.version_added", "template", row.id, version=v.number)
    return out(row)


@router.post("/templates/{item_id}/edit", status_code=201)
def edit(item_id: uuid.UUID, actor: can("template.manage"), db: Db) -> dict[str, Any]:
    """Open the newest version as a draft document, to change it in the editor."""
    row = _load(db, actor, item_id, edit=True)
    v = row.versions[-1]
    people = {r["key"]: templates.Person(name=r["label"], email=f"{r['key']}@role.example")
              for r in v.roles}  # fmt: skip
    doc = templates.instantiate(db, actor, v, title=f"{row.name} (template)", people=people)
    return detail(doc, "manage")


@router.post("/templates/{item_id}/submit")
def submit(item_id: uuid.UUID, actor: can("template.manage"), db: Db) -> dict[str, Any]:
    row = _load(db, actor, item_id, edit=True)
    v = row.versions[-1]
    if v.status != "draft":
        raise conflict("not_draft", "There is no draft version to submit.")
    v.status, v.submitted_by = "submitted", actor.user_id
    audit.record(db, actor, "template.submitted", "template", row.id, version=v.number)
    return out(row)


@router.post("/templates/{item_id}/publish")
def publish(item_id: uuid.UUID, actor: can("template.publish"), db: Db) -> dict[str, Any]:
    """Approve the submitted version. By default somebody else has to approve it."""
    row = _load(db, actor, item_id)
    v = row.versions[-1]
    if v.status != "submitted":
        raise conflict("not_submitted", "Submit the template for approval first.")
    org = db.get_one(Organization, actor.org_id)
    own = actor.user_id in (v.submitted_by, v.created_by)
    if own and org.settings.get("template_four_eyes", True):
        raise forbidden("Somebody else has to approve a template that you prepared.")
    for old in row.versions:
        if old.status == "published":
            old.status = "retired"
    v.status, v.published_by, v.published_at = "published", actor.user_id, datetime.now(UTC)
    db.flush()
    audit.record(db, actor, "template.published", "template", row.id, version=v.number)
    return out(row)


@router.get("/templates/{item_id}/content")
def content(item_id: uuid.UUID, actor: can("template.view"), db: Db) -> Response:
    row = _load(db, actor, item_id)
    v = templates.published(row) or row.versions[-1]
    return Response(storage.load(v.blob), media_type="application/pdf",
                    headers={"Content-Disposition": "inline"})  # fmt: skip


class UseBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    people: dict[str, templates.Person] = Field(default_factory=dict, max_length=100)
    values: dict[str, str] = Field(default_factory=dict, max_length=500)
    send: bool = False
    confirm_legal: bool = Field(False, description="Electronic signing is allowed for this type")


@router.post("/templates/{item_id}/use", status_code=201)
def use(item_id: uuid.UUID, body: UseBody, actor: can("template.view"), db: Db) -> dict[str, Any]:
    version = templates.usable(db, actor, item_id)
    with audit.gathered(db):
        doc = templates.instantiate(db, actor, version, title=body.title, people=body.people,
                                    data=body.values, partial=not body.send)  # fmt: skip
        if body.send:
            signing.send(db, doc, actor, send_mode(actor, body.confirm_legal))
    return detail(doc, "manage")


# ------------------------------------------------------------------ bulk


def _bulk(actor: can("document.bulk_send"), db: Db) -> Actor:
    if not db.get_one(Organization, actor.org_id).settings.get("allow_bulk_send", True):
        raise forbidden("Your organization has turned off bulk sending.")
    return actor


Bulk = Annotated[Actor, Depends(_bulk)]


@router.get("/templates/{item_id}/bulk-columns")
def bulk_columns(item_id: uuid.UUID, actor: Bulk, db: Db) -> list[dict[str, str]]:
    return templates.columns(templates.usable(db, actor, item_id))


@router.post("/batches", status_code=201)
def create_batch(
    actor: Bulk, db: Db, template_id: Annotated[uuid.UUID, Form()],
    name: Annotated[str, Form(min_length=1, max_length=120)],
    file: Annotated[UploadFile, File()], check_only: Annotated[bool, Form()] = False,
) -> dict[str, Any]:  # fmt: skip
    """Each row becomes its own document. Nothing is sent while any row has a problem."""
    version = templates.usable(db, actor, template_id)
    data = file.file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise invalid("csv_size", "The CSV file can be at most 5 MB.")
    rows, problems = templates.read_rows(version, data)
    if check_only or problems:
        if problems and not check_only:
            raise invalid("csv_problems", "Fix the listed rows and try again.", problems[:200])
        return {"id": None, "total": len(rows), "problems": problems[:200], "preview": rows[:5]}
    batch = SendBatch(org_id=actor.org_id, name=name, template_version_id=version.id,
                      created_by=actor.user_id, credential_id=actor.credential_id,
                      total=len(rows))  # fmt: skip
    db.add(batch)
    db.flush()
    for i, r in enumerate(rows, 1):
        row = SendBatchRow(id=uuid.uuid4(), org_id=actor.org_id, batch_id=batch.id, row_number=i,
                           data=r)  # fmt: skip
        db.add(row)
        jobs.enqueue(db, "bulk_row", actor.org_id, dedupe=f"bulk:{row.id}", row_id=str(row.id))
    audit.record(db, actor, "batch.created", "batch", batch.id, name=name, rows=len(rows))
    return {"id": batch.id, "total": len(rows), "problems": [], "preview": []}


def _batch(db: Db, actor: Actor, item_id: uuid.UUID) -> SendBatch:
    row = db.get(SendBatch, item_id)
    if row is None or row.created_by != actor.user_id:
        raise not_found("Batch")
    return row


@router.get("/batches")
def batches(actor: Bulk, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(SendBatch).where(SendBatch.created_by == actor.user_id)
                      .order_by(SendBatch.created_at.desc()).limit(100)).all()  # fmt: skip
    counts: dict[uuid.UUID, dict[str, int]] = {}
    query = (
        select(SendBatchRow.batch_id, SendBatchRow.status, func.count())
        .where(SendBatchRow.batch_id.in_([b.id for b in rows]))
        .group_by(SendBatchRow.batch_id, SendBatchRow.status)
    )
    for batch_id, status, n in db.execute(query):
        counts.setdefault(batch_id, {})[status] = n
    done = dict(db.execute(
        select(Document.batch_id, func.count()).where(
            Document.batch_id.in_([b.id for b in rows]), Document.completed_at.is_not(None))
        .group_by(Document.batch_id)
    ).all())  # fmt: skip
    return [{"id": b.id, "name": b.name, "total": b.total, "created_at": b.created_at,
             "completed": done.get(b.id, 0), **{k: counts.get(b.id, {}).get(k, 0)
                                                for k in ("queued", "sent", "failed")}}
            for b in rows]  # fmt: skip


@router.get("/batches/{item_id}")
def batch(item_id: uuid.UUID, actor: Bulk, db: Db) -> dict[str, Any]:
    b = _batch(db, actor, item_id)
    rows = db.execute(
        select(SendBatchRow, Document.title, Document.status)
        .outerjoin(Document, Document.id == SendBatchRow.document_id)
        .where(SendBatchRow.batch_id == b.id).order_by(SendBatchRow.row_number)
    )  # fmt: skip
    return {"id": b.id, "name": b.name, "total": b.total, "rows": [
        {"row": r.row_number, "status": r.status, "error": r.error, "document_id": r.document_id,
         "title": title, "document_status": status} for r, title, status in rows]}  # fmt: skip


@router.post("/batches/{item_id}/remind")
def remind(item_id: uuid.UUID, actor: Bulk, db: Db) -> dict[str, int]:
    b = _batch(db, actor, item_id)
    found = db.execute(
        select(WorkflowTask, Document).join(Document, Document.id == WorkflowTask.document_id)
        .where(Document.batch_id == b.id, WorkflowTask.status == "open",
               access.visible(actor))
    ).all()  # fmt: skip
    for t, doc in found:
        notify.to_recipient(db, t.recipient, "reminder", doc, due=day(t.due_at),
                            dedupe=f"manual:{t.id}:{datetime.now(UTC):%Y%m%d%H}")  # fmt: skip
    audit.record(db, actor, "batch.reminded", "batch", b.id, count=len(found))
    return {"reminded": len(found)}


@router.get("/batches/{item_id}/export")
def export(item_id: uuid.UUID, actor: Bulk, db: Db) -> Response:
    b = _batch(db, actor, item_id)
    docs = db.scalars(select(Document).where(
        Document.batch_id == b.id, Document.completed_at.is_not(None),
        access.visible(actor, contents=True),  # a document may have a new owner by now
        Document.status != "disposed").order_by(Document.title).limit(500)).all()  # fmt: skip
    if not docs:
        raise conflict("nothing_completed", "No document of this batch is completed yet.")
    if sum(d.current_version.size for d in docs if d.current_version) > 500 * 1024 * 1024:
        raise conflict("too_large", "This batch is too large for one file. Use the API instead.")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:
        for d in docs:
            access.may_download(actor, d)
            assert d.current_version is not None
            safe = "".join(c for c in d.title if c.isalnum() or c in " -_.()")[:100]
            z.writestr(f"{safe} {str(d.id)[:8]}.pdf", storage.load(d.current_version.blob))
            audit.record(db, actor, "document.downloaded", "document", d.id, batch=b.id)
    name = quote(f"{b.name}.zip", safe="")
    return Response(buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})  # fmt: skip


# ------------------------------------------------------------------ recurring


class RecurrenceBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    template_id: uuid.UUID
    cron: str = Field(max_length=60)
    timezone: str | None = None
    people: dict[str, templates.Person] = Field(min_length=1, max_length=100)


@router.get("/recurrences")
def recurrences(actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(Recurrence).where(Recurrence.created_by == actor.user_id)
                      .order_by(Recurrence.name))  # fmt: skip
    return [{"id": r.id, "name": r.name, "template_id": r.template_id, "cron": r.cron,
             "timezone": r.timezone, "active": r.active, "next_run_at": r.next_run_at,
             "last_error": r.last_error} for r in rows]  # fmt: skip


@router.post("/recurrences", status_code=201)
def add_recurrence(body: RecurrenceBody, actor: can("document.send"), db: Db) -> dict[str, Any]:
    version = templates.usable(db, actor, body.template_id)
    if missing := {r["key"] for r in version.roles} - set(body.people):
        raise invalid("role_missing", f"Choose a person for: {', '.join(sorted(missing))}.")
    if any(p.access_code for p in body.people.values()):
        raise invalid("access_code", "Recurring documents use one-time codes, not access codes.")
    zone = body.timezone or templates.zone_of(db, actor.org_id)
    row = Recurrence(
        org_id=actor.org_id, name=body.name, template_id=body.template_id, cron=body.cron,
        timezone=zone, created_by=actor.user_id, credential_id=actor.credential_id,
        next_run_at=next_run(body.cron, zone),
        recipients={k: p.model_dump(exclude_none=True) for k, p in body.people.items()},
    )  # fmt: skip
    db.add(row)
    db.flush()
    audit.record(db, actor, "recurrence.created", "recurrence", row.id, name=row.name)
    return {"id": row.id, "next_run_at": row.next_run_at}


@router.delete("/recurrences/{item_id}", status_code=204)
def delete_recurrence(item_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    row = db.get(Recurrence, item_id)
    if row is None or row.created_by != actor.user_id:
        raise not_found("Recurrence")
    db.delete(row)
    audit.record(db, actor, "recurrence.deleted", "recurrence", row.id, name=row.name)
