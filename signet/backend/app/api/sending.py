"""Recipients, sending, progress, and the caller's own tasks."""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.core.context import Actor
from app.core.crypto import keyed_digest
from app.core.errors import AppError, conflict, forbidden, invalid, not_found
from app.models import (
    GONE,
    AuditEvent,
    Document,
    NodeExecution,
    Notification,
    Recipient,
    SignatureEvent,
    User,
    WorkflowInstance,
    WorkflowTask,
    WorkflowVersion,
)
from app.services import access, audit, documents, legal, notify, signing, storage, trust
from app.workflow.engine import day
from app.workflow.lifecycle import IN_PROGRESS, move

from .deps import CurrentActor, Db, scoped
from .documents import detail, recipient_out, summary
from .idempotency import IdempotentRoute

router = APIRouter(
    prefix="/api/v1",
    tags=["sending"],
    dependencies=[Depends(scoped("documents"))],
    route_class=IdempotentRoute,
)
EMAIL = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+$")


class RecipientBody(BaseModel):
    id: uuid.UUID | None = None
    role_key: str | None = Field(None, max_length=60, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=254)
    position: int = Field(1, ge=1, le=100)
    action: Literal["sign", "approve", "review", "acknowledge", "cc", "observe"] = "sign"
    auth_method: Literal["account", "link", "email_otp", "access_code"] = "email_otp"
    access_code: str | None = Field(None, min_length=6, max_length=64)
    due_days: int | None = Field(None, ge=0, le=3650)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL.match(value):
            raise ValueError("Enter a valid email address")
        return value


@router.get("/documents/{doc_id}/recipients")
def list_recipients(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    doc = access.document(db, actor, doc_id, "view")
    return [recipient_out(r) for r in doc.recipients if r.status != "removed"]


@router.put("/documents/{doc_id}/recipients")
def save_recipients(
    doc_id: uuid.UUID, body: Annotated[list[RecipientBody], Field(max_length=100)],
    actor: CurrentActor, db: Db,
) -> list[dict[str, Any]]:  # fmt: skip
    """Save the whole list. An email that belongs to a colleague always uses their account."""
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    documents.require_editable(doc)
    set_recipients(db, doc, body)
    audit.record(db, actor, "document.recipients_saved", "document", doc.id,
                 recipients=[r.email for r in doc.recipients if r.status not in GONE])  # fmt: skip
    return [recipient_out(r) for r in doc.recipients if r.status != "removed"]


def set_recipients(db: Db, doc: Document, body: list[RecipientBody]) -> None:
    current = {r.id: r for r in doc.recipients if r.status not in GONE}
    emails = [r.email for r in body]
    if len(set(emails)) != len(emails):
        raise invalid("duplicate_recipient", "Add each person only once.")
    known = {
        u.email.lower(): u
        for u in db.scalars(
            select(User).where(User.org_id == doc.org_id, func.lower(User.email).in_(emails),
                               User.status == "active", User.kind == "person")
        )
    }  # fmt: skip
    keep, keys = set(), set()
    for item in body:
        user = known.get(item.email)
        row = current.get(item.id) if item.id else None
        if row is None:
            row = Recipient(id=uuid.uuid4(), org_id=doc.org_id, document_id=doc.id,
                            status="waiting", session_epoch=0)  # fmt: skip
            db.add(row)
        key = item.role_key or row.role_key or f"r_{row.id.hex[:12]}"
        same_before = item.id in current and current[item.id].role_key == key
        if key in keys and not same_before:  # a group puts several people in one role
            raise invalid("duplicate_role", "Two recipients have the same role.")
        keys.add(key)
        if row.email and row.email != item.email:
            row.access_code_hash = None
        row.role_key, row.name = key, user.full_name if user else item.name.strip()
        row.email, row.user_id = item.email, user.id if user else None
        row.position, row.action, row.due_days = item.position, item.action, item.due_days
        method = item.auth_method
        row.auth_method = "account" if user else "email_otp" if method == "account" else method
        if item.access_code and not user:
            row.access_code_hash = keyed_digest(f"access:{row.id}", item.access_code)
        keep.add(row.id)
    used = select(WorkflowTask.recipient_id).where(WorkflowTask.document_id == doc.id)
    history = set(db.scalars(used))
    for rid, row in current.items():
        if rid in keep:
            continue
        for f in doc.fields:
            if f.recipient_id == rid:
                f.recipient_id = None
        db.flush()
        if rid in history:
            row.status = "removed"
        else:
            db.delete(row)
    db.flush()
    db.expire(doc, ["recipients", "fields"])


class SendBody(BaseModel):
    workflow_version_id: uuid.UUID | None = None
    confirm_legal: bool = Field(False, description="Electronic signing is allowed for this type")


def send_mode(actor: Actor, confirmed: bool) -> legal.Mode:
    """Nobody can answer a question on behalf of an API credential, so the warning is recorded."""
    if confirmed:
        return "confirmed"
    return "unattended" if actor.type == "api" else "ask"


@router.post("/documents/{doc_id}/send")
def send(
    doc_id: uuid.UUID, actor: CurrentActor, db: Db, body: SendBody | None = None
) -> dict[str, Any]:
    if actor.scopes is not None and "documents:send" not in actor.scopes:
        raise forbidden("This API credential needs the documents:send scope.")
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    if body and body.workflow_version_id:
        _set_workflow(db, doc, actor, body.workflow_version_id)
    signing.send(db, doc, actor, send_mode(actor, bool(body and body.confirm_legal)))
    return detail(doc, "manage")


class ReadyBody(BaseModel):
    status: Literal["draft", "preparing", "ready_to_send"]


@router.put("/documents/{doc_id}/preparation")
def preparation(doc_id: uuid.UUID, body: ReadyBody, actor: CurrentActor, db: Db) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    documents.require_editable(doc)
    move(db, doc, body.status, actor)
    return summary(doc)


class WorkflowBody(BaseModel):
    workflow_version_id: uuid.UUID | None


def _set_workflow(db: Db, doc: Document, actor: Actor, version_id: uuid.UUID | None) -> None:
    if version_id and version_id != doc.workflow_version_id:
        version = db.get(WorkflowVersion, version_id)
        if version is None or version.org_id != doc.org_id:
            raise not_found("Workflow")
        if version.status != "published":
            raise conflict(
                "workflow_inactive", "This workflow is no longer active. Choose another."
            )
        actor.require("workflow.view")
    doc.workflow_version_id = version_id


@router.put("/documents/{doc_id}/workflow")
def choose_workflow(
    doc_id: uuid.UUID, body: WorkflowBody, actor: CurrentActor, db: Db
) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    documents.require_editable(doc)
    _set_workflow(db, doc, actor, body.workflow_version_id)
    audit.record(db, actor, "document.workflow_chosen", "document", doc.id,
                 version=body.workflow_version_id)  # fmt: skip
    return detail(doc, "manage")


class StopBody(BaseModel):
    action: Literal["recall", "cancel", "void"]
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/documents/{doc_id}/stop")
def stop(doc_id: uuid.UUID, body: StopBody, actor: CurrentActor, db: Db) -> dict[str, Any]:
    need: access.Level = "metadata" if actor.can("workflow.administer") else "manage"
    doc = access.document(db, actor, doc_id, need, lock=True)
    status = {"recall": "recalled", "cancel": "cancelled", "void": "voided"}[body.action]
    signing.stop(db, doc, actor, status, body.reason)
    return detail(doc, access.level(db, actor, doc))


@router.post("/documents/{doc_id}/archive")
def archive(doc_id: uuid.UUID, actor: CurrentActor, db: Db, on: bool = True) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "manage", lock=True)
    if on:
        move(db, doc, "archived", actor)
        doc.archived_at = datetime.now(UTC)
    else:
        if doc.completed_at is None:
            raise conflict("invalid_transition", "Only completed documents can be restored.")
        move(db, doc, "completed", actor)
        doc.archived_at = None
    return detail(doc, "manage")


@router.post("/documents/{doc_id}/remind")
def remind(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> dict[str, int]:
    """Remind everyone whose turn it is, at most once an hour."""
    doc = access.document(db, actor, doc_id, "manage")
    tasks = db.scalars(
        select(WorkflowTask).where(
            WorkflowTask.document_id == doc.id, WorkflowTask.status == "open"
        )
    ).all()
    if not tasks:
        raise conflict("nobody_waiting", "Nobody has an open task on this document.")
    now = datetime.now(UTC)
    for t in tasks:
        notify.to_recipient(db, t.recipient, "reminder", doc, due=day(t.due_at),
                            dedupe=f"manual:{t.id}:{now:%Y%m%d%H}")  # fmt: skip
    audit.record(db, actor, "document.reminded", "document", doc.id,
                 recipients=[t.recipient.email for t in tasks])  # fmt: skip
    return {"reminded": len(tasks)}


class ReassignBody(BaseModel):
    user_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/documents/{doc_id}/recipients/{rid}/reassign")
def reassign(
    doc_id: uuid.UUID, rid: uuid.UUID, body: ReassignBody, actor: CurrentActor, db: Db
) -> dict[str, Any]:
    need: access.Level = "metadata" if actor.can("workflow.administer") else "manage"
    access.document(db, actor, doc_id, need)
    doc = signing.lock(db, doc_id)
    r, to = db.get(Recipient, rid), db.get(User, body.user_id)
    if r is None or r.document_id != doc.id or to is None:
        raise not_found("Recipient")
    if not actor.can("workflow.administer") and signing.is_mandated(db, doc, r):
        raise forbidden("The workflow decides who does this. Ask a workflow administrator.")
    signing.delegate(db, doc, r, to, actor, body.reason)
    return detail(doc, access.level(db, actor, doc))


class CorrectBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=254)

    _email = field_validator("email")(RecipientBody._email.__func__)  # type: ignore[attr-defined]


@router.post("/documents/{doc_id}/recipients/{rid}/correct")
def correct(
    doc_id: uuid.UUID, rid: uuid.UUID, body: CorrectBody, actor: CurrentActor, db: Db
) -> dict[str, Any]:
    """Fix the address of an external recipient who has not opened the document yet."""
    if actor.scopes is not None and "documents:send" not in actor.scopes:
        raise forbidden("This API credential needs the documents:send scope.")
    access.document(db, actor, doc_id, "manage")
    doc = signing.lock(db, doc_id)
    r = db.get(Recipient, rid)
    if r is None or r.document_id != doc.id or r.status in GONE:
        raise not_found("Recipient")
    if r.user_id or r.viewed_at or r.status not in ("waiting", "active"):
        raise conflict("already_opened", "This recipient can no longer be changed.")
    if db.scalar(select(User.id).where(func.lower(User.email) == body.email)):
        raise invalid("internal_email", "This person has an account. Reassign the task instead.")
    if any(o.email == body.email and o.id != r.id for o in doc.recipients):
        raise invalid("duplicate_recipient", "Add each person only once.")
    before = r.email
    r.name, r.email, r.token_hash, r.session_epoch = (
        body.name,
        body.email,
        None,
        r.session_epoch + 1,
    )
    db.flush()
    audit.record(db, actor, "document.recipient_corrected", "document", doc.id, before=before,
                 after=r.email)  # fmt: skip
    if r.status == "active":
        task = signing.open_task(db, r)
        notify.to_recipient(db, r, "reminder", doc, dedupe=f"correct:{uuid.uuid4()}",
                            due=day(task.due_at))  # fmt: skip
    return detail(doc, "manage")


# ------------------------------------------------------------------ progress and evidence


@router.get("/documents/{doc_id}/progress")
def progress(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> dict[str, Any]:
    doc = access.document(db, actor, doc_id, "metadata")
    instance = db.scalars(
        select(WorkflowInstance).where(WorkflowInstance.document_id == doc.id)
        .order_by(WorkflowInstance.round.desc())
    ).first()  # fmt: skip
    base = {"status": doc.status, "finalizing": doc.finalizing, "round": doc.round,
            "closed_reason": doc.closed_reason, "graph": None, "steps": [], "tasks": []}  # fmt: skip
    if instance is None:
        return base
    steps = db.scalars(
        select(NodeExecution).where(NodeExecution.instance_id == instance.id)
        .order_by(NodeExecution.created_at)
    ).all()  # fmt: skip
    tasks = db.scalars(
        select(WorkflowTask).where(WorkflowTask.execution_id.in_([s.id for s in steps]))
        .options(selectinload(WorkflowTask.recipient))
        .order_by(WorkflowTask.created_at, WorkflowTask.position)
    )  # fmt: skip
    return base | {
        "graph": instance.graph,
        "steps": [{"id": s.id, "node_id": s.node_id, "type": s.node_type, "label": s.label,
                   "status": s.status, "outcome": s.outcome, "started_at": s.created_at,
                   "ended_at": s.ended_at, "due_at": s.due_at} for s in steps],
        "tasks": [{"id": t.id, "step_id": t.execution_id, "kind": t.kind, "status": t.status,
                   "outcome": t.outcome, "recipient_id": t.recipient_id,
                   "recipient": t.recipient.name, "opened_at": t.opened_at, "due_at": t.due_at,
                   "decided_at": t.decided_at} for t in tasks],
    }  # fmt: skip


def _events(db: Db, doc: Document) -> list[AuditEvent]:
    query = select(AuditEvent).where(
        AuditEvent.org_id == doc.org_id, AuditEvent.target_type == "document",
        AuditEvent.target_id == str(doc.id),
    )  # fmt: skip
    return list(db.scalars(query.order_by(AuditEvent.seq)))


@router.get("/documents/{doc_id}/timeline")
def timeline(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    doc = access.document(db, actor, doc_id, "view")
    return [{"id": e.id, "at": e.occurred_at, "action": e.action, "actor": e.actor_label,
             "actor_type": e.actor_type, "data": e.data} for e in _events(db, doc)]  # fmt: skip


@router.get("/documents/{doc_id}/validate")
def validate(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> dict[str, Any]:
    """Check stored bytes and every cryptographic signature of the current version."""
    doc = access.document(db, actor, doc_id, "view")
    assert doc.current_version is not None
    data = storage.load(doc.current_version.blob)  # fails when the bytes do not match the hash
    if hashlib.sha256(data).hexdigest() != doc.current_version.sha256:
        raise AppError(500, "integrity", "The stored file is not the one that was recorded.")
    result = trust.validate_pdf(db, doc.org_id, data)
    audit.record(db, actor, "document.validated", "document", doc.id)
    return {"sha256": doc.current_version.sha256, "stored_file_intact": True, **result}


@router.get("/documents/{doc_id}/evidence")
def evidence(doc_id: uuid.UUID, actor: CurrentActor, db: Db) -> Response:
    """ZIP with the final PDF, the certificate, signing events and the document's audit log."""
    doc = access.document(db, actor, doc_id, "view")
    if doc.completed_at is None:
        raise conflict("not_completed", "Evidence is available once the document is completed.")
    access.may_download(actor, doc)
    signed = db.scalars(select(SignatureEvent).where(SignatureEvent.document_id == doc.id)
                        .order_by(SignatureEvent.occurred_at))  # fmt: skip
    events = [{c.name: getattr(e, c.name) for c in SignatureEvent.__table__.columns}
              for e in signed]  # fmt: skip
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for v in doc.versions:
            if v.id in (doc.current_version_id, doc.certificate_version_id):
                name = "document.pdf" if v.id == doc.current_version_id else "certificate.pdf"
                z.writestr(name, storage.load(v.blob))
        z.writestr("signing-events.json", json.dumps(events, indent=2, default=str))
        log = [audit.event_dict(e) | {"hash": e.hash} for e in _events(db, doc)]
        z.writestr("audit-log.json", json.dumps(log, indent=2))
    audit.record(db, actor, "document.evidence_exported", "document", doc.id)
    name = quote(f"{doc.title} evidence.zip", safe="")
    return Response(out.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})  # fmt: skip


class TransferBody(BaseModel):
    user_id: uuid.UUID


@router.post("/documents/{doc_id}/transfer", status_code=204)
def transfer(doc_id: uuid.UUID, body: TransferBody, actor: CurrentActor, db: Db) -> None:
    need: access.Level = "view" if actor.can("document.transfer") else "manage"
    doc = access.document(db, actor, doc_id, need, lock=True)
    to = db.get(User, body.user_id)
    if to is None or to.org_id != doc.org_id or to.status != "active":
        raise not_found("Person")
    before, doc.owner_id = doc.owner_id, to.id
    audit.record(db, actor, "document.transferred", "document", doc.id, before=before, after=to.id)


# ------------------------------------------------------------------ my work


def _my_tasks(actor: CurrentActor, *status: str) -> Any:
    return (
        select(WorkflowTask, Document)
        .join(Recipient, Recipient.id == WorkflowTask.recipient_id)
        .join(Document, Document.id == WorkflowTask.document_id)
        .where(Recipient.user_id == actor.user_id, WorkflowTask.org_id == actor.org_id,
               WorkflowTask.status.in_(status))
    )  # fmt: skip


def task_out(t: WorkflowTask, doc: Document) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "id": t.id, "recipient_id": t.recipient_id, "kind": t.kind, "status": t.status,
        "outcome": t.outcome, "opened_at": t.opened_at, "due_at": t.due_at,
        "decided_at": t.decided_at, "overdue": t.status == "open" and bool(t.due_at)
        and t.due_at < now,
        "document": {"id": doc.id, "title": doc.title, "status": doc.status,
                     "owner": doc.owner.full_name, "classification": doc.classification.name},
    }  # fmt: skip


@router.get("/tasks")
def tasks(
    actor: CurrentActor, db: Db, status: Literal["open", "done"] = "open",
    page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:  # fmt: skip
    query = _my_tasks(actor, status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    order = (
        WorkflowTask.due_at.asc().nulls_last()
        if status == "open"
        else WorkflowTask.decided_at.desc()
    )
    rows = db.execute(query.order_by(order, WorkflowTask.id).offset((page - 1) * size).limit(size))
    return {"items": [task_out(t, d) for t, d in rows], "total": total, "page": page, "size": size}


@router.get("/dashboard")
def dashboard(actor: CurrentActor, db: Db) -> dict[str, Any]:
    now = datetime.now(UTC)
    soon = now + timedelta(days=7)
    mine = [Document.org_id == actor.org_id, Document.owner_id == actor.user_id]
    kinds = dict(
        db.execute(
            select(WorkflowTask.kind, func.count())
            .join(Recipient, Recipient.id == WorkflowTask.recipient_id)
            .where(Recipient.user_id == actor.user_id, WorkflowTask.status == "open")
            .group_by(WorkflowTask.kind)
        ).all()
    )

    def count(*where: Any) -> int:
        return db.scalar(select(func.count()).select_from(Document).where(*mine, *where)) or 0

    running = Document.status.in_(IN_PROGRESS)
    late = select(WorkflowTask.document_id).where(
        WorkflowTask.status == "open", WorkflowTask.due_at < now
    )
    ending = [Document.expiration_date >= now.date(), Document.expiration_date <= soon.date()]
    todo = db.execute(
        _my_tasks(actor, "open").order_by(WorkflowTask.due_at.asc().nulls_last()).limit(8)
    )
    recent = db.scalars(
        select(Document).where(access.visible(actor), Document.status != "disposed")
        .order_by(Document.updated_at.desc()).limit(8)
    )  # fmt: skip
    notes = db.scalars(
        select(Notification).where(Notification.user_id == actor.user_id)
        .order_by(Notification.created_at.desc()).limit(8)
    )  # fmt: skip
    return {
        "awaiting": {"signature": kinds.get("signature", 0), "approval": kinds.get("approval", 0),
                     "review": kinds.get("review", 0) + kinds.get("acknowledge", 0)},
        "sent": count(Document.sent_at.is_not(None)), "in_progress": count(running),
        "completed": count(Document.status == "completed"),
        "drafts": count(Document.status.in_(documents.EDITABLE)),
        "overdue": count(running, Document.id.in_(late)), "expiring": count(running, *ending),
        "tasks": [task_out(t, d) for t, d in todo], "recent": [summary(d) for d in recent],
        "activity": [note_out(n) for n in notes],
    }  # fmt: skip


def note_out(n: Notification) -> dict[str, Any]:
    return {"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link,
            "read": n.read_at is not None, "at": n.created_at}  # fmt: skip


@router.get("/notifications")
def notifications(
    actor: CurrentActor, db: Db, unread: bool = False,
    page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=100)] = 30,
) -> dict[str, Any]:  # fmt: skip
    where = [Notification.user_id == actor.user_id]
    waiting = select(func.count()).select_from(Notification).where(
        *where, Notification.read_at.is_(None)
    )  # fmt: skip
    if unread:
        where.append(Notification.read_at.is_(None))
    rows = db.scalars(select(Notification).where(*where).order_by(Notification.created_at.desc())
                      .offset((page - 1) * size).limit(size))  # fmt: skip
    return {"items": [note_out(n) for n in rows], "unread": db.scalar(waiting)}


class ReadBody(BaseModel):
    ids: list[uuid.UUID] | None = Field(None, max_length=200)


@router.post("/notifications/read", status_code=204)
def mark_read(body: ReadBody, actor: CurrentActor, db: Db) -> None:
    """Mark the given notifications as read, or all of them."""
    query = select(Notification).where(
        Notification.user_id == actor.user_id, Notification.read_at.is_(None)
    )
    if body.ids is not None:
        query = query.where(Notification.id.in_(body.ids))
    for n in db.scalars(query):
        n.read_at = datetime.now(UTC)


@router.get("/people")
def people(
    actor: CurrentActor, db: Db, q: Annotated[str, Query(min_length=2, max_length=100)]
) -> list[dict[str, Any]]:
    """Find colleagues for a recipient picker or a report filter. Only what these need."""
    if not actor.can("report.view"):
        actor.require("signing.act")
    pattern = "%" + q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    rows = db.scalars(
        select(User).where(User.org_id == actor.org_id, User.status == "active",
                           User.kind == "person",
                           User.full_name.ilike(pattern) | User.email.ilike(pattern))
        .options(selectinload(User.department)).order_by(User.full_name).limit(10)
    )  # fmt: skip
    return [{"id": u.id, "name": u.full_name, "email": u.email, "job_title": u.job_title,
             "department": u.department.name if u.department else None} for u in rows]  # fmt: skip
