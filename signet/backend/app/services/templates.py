"""Templates, documents made from them, bulk sending and recurring documents."""

from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import Actor
from app.core.errors import AppError, conflict, invalid, not_found
from app.models import (
    GONE,
    ApiCredential,
    Classification,
    Document,
    DocumentField,
    Job,
    Organization,
    Recurrence,
    SendBatch,
    SendBatchRow,
    Template,
    TemplateVersion,
    User,
    WorkflowDefinition,
    WorkflowVersion,
)
from app.workflow.calendar import due as due_date

from . import access, audit, documents, jobs, notify, signing, storage
from .schedule import next_run

FIELD_COLUMNS = ("key", "label", "type", "page", "x", "y", "w", "h", "required", "config",
                 "source_name")  # fmt: skip
MAX_ROWS = 2000


class Role(BaseModel):
    key: str = Field(min_length=1, max_length=60, pattern=r"^[a-z0-9_]+$")
    label: str = Field(min_length=1, max_length=80)
    action: str = "sign"
    position: int = 1
    auth_method: str = "email_otp"
    due_days: int | None = None


def published(template: Template) -> TemplateVersion | None:
    return next((v for v in reversed(template.versions) if v.status == "published"), None)


def new_version(
    db: Session, template: Template, doc: Document, actor: Actor, labels: dict[uuid.UUID, str]
) -> TemplateVersion:
    """Copy the prepared layout of a draft. Recipients become roles without names."""
    documents.require_editable(doc)
    source = doc.current_version
    assert source is not None
    roles, keys = [], {}
    for r in doc.recipients:
        if r.status in GONE:
            continue
        label = labels.get(r.id) or r.name
        key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:50] or "role"
        while key in keys.values():
            key += "_2"
        keys[r.id] = key
        method = "email_otp" if r.auth_method == "account" else r.auth_method
        roles.append(Role(key=key, label=label, action=r.action, position=r.position,
                          auth_method=method, due_days=r.due_days).model_dump())  # fmt: skip
    fields = [{**{c: getattr(f, c) for c in FIELD_COLUMNS}, "role": keys.get(f.recipient_id)}
              for f in doc.fields]  # fmt: skip
    workflow = None
    if doc.workflow_version_id:
        workflow = str(db.get_one(WorkflowVersion, doc.workflow_version_id).definition_id)
    for old in template.versions:
        if old.status in ("draft", "submitted"):
            old.status = "retired"
    blob = storage.save(db, doc.org_id, storage.load(source.blob), "application/pdf")
    row = TemplateVersion(
        org_id=doc.org_id, template_id=template.id, blob_id=blob.id, sha256=blob.sha256,
        number=max((v.number for v in template.versions), default=0) + 1, status="draft",
        pages=source.pages, roles=roles, fields=fields, created_by=actor.user_id,
        defaults={
            "message": doc.message, "routing": doc.routing, "doc_type": doc.doc_type,
            "classification": doc.classification.key, "workflow_id": workflow,
            "retention_policy_id": str(doc.retention_policy_id or "") or None,
            "due_days": (doc.due_at.date() - datetime.now(UTC).date()).days if doc.due_at else None,
        },
    )  # fmt: skip
    db.add(row)
    db.flush()
    db.expire(template, ["versions"])
    return row


class Person(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=254)
    auth_method: str | None = None
    access_code: str | None = Field(None, min_length=6, max_length=64)


def instantiate(
    db: Session, actor: Actor, version: TemplateVersion, *, title: str,
    people: dict[str, Person], data: dict[str, str] | None = None,
    batch_id: uuid.UUID | None = None, partial: bool = False,
) -> Document:  # fmt: skip
    """Create one independent document from a published template."""
    from app.api.sending import RecipientBody, set_recipients  # shares its validation

    actor.require("document.create")
    d = version.defaults
    class_id = db.scalar(select(Classification.id).where(
        Classification.org_id == version.org_id, Classification.key == d.get("classification")
    ))  # fmt: skip
    info = {"changes": [], "pages": version.pages, "signatures": []}
    doc = documents.create(
        db, actor, title=title, data=storage.load(version.blob), info=info, class_id=class_id,
        message=d.get("message"), routing=d.get("routing") or "sequential",
        doc_type=d.get("doc_type"), template_version_id=version.id, batch_id=batch_id,
    )  # fmt: skip
    if d.get("retention_policy_id"):
        doc.retention_policy_id = uuid.UUID(d["retention_policy_id"])
    if d.get("due_days") is not None:
        doc.due_at = due_date(db, doc.org_id, datetime.now(UTC), max(1, d["due_days"]), False)
    if d.get("workflow_id"):
        flow = db.get(WorkflowDefinition, uuid.UUID(d["workflow_id"]))
        live = next((v for v in reversed(flow.versions) if v.status == "published"), None) if flow \
            else None  # fmt: skip
        if flow is None or not flow.active or live is None:
            raise conflict("workflow_inactive", "The workflow of this template is not active.")
        doc.workflow_version_id = live.id
    bodies = []
    for role in version.roles:
        who = people.get(role["key"])
        if who is None:
            if partial or doc.workflow_version_id:
                continue
            raise invalid("role_missing", f"Choose who “{role['label']}” is.")
        try:
            bodies.append(RecipientBody(
                role_key=role["key"], name=who.name, email=who.email, position=role["position"],
                action=role["action"], due_days=role["due_days"], access_code=who.access_code,
                auth_method=who.auth_method or role["auth_method"],
            ))  # fmt: skip
        except ValidationError as exc:
            raise invalid("recipient", f"“{who.email}” is not a valid recipient.") from exc
    set_recipients(db, doc, bodies)
    by_role = {r.role_key: r.id for r in doc.recipients}
    data = dict(data or {})
    for f in version.fields:
        config = dict(f["config"])
        if f["key"] in data:
            config["default"] = data.pop(f["key"])
        db.add(DocumentField(
            org_id=doc.org_id, document_id=doc.id, recipient_id=by_role.get(f["role"]),
            **{c: f[c] for c in FIELD_COLUMNS if c != "config"}, config=config,
        ))  # fmt: skip
    if data:
        raise invalid("unknown_field", f"The template has no field named “{next(iter(data))}”.")
    db.flush()
    db.expire(doc, ["fields"])
    return doc


def usable(db: Session, actor: Actor, template_id: uuid.UUID) -> TemplateVersion:
    row = db.get(Template, template_id)
    if row is None or not visible(row, actor):
        raise not_found("Template")
    version = published(row)
    if version is None or not row.active:
        raise conflict("not_published", "This template is not published.")
    return version


def visible(t: Template, actor: Actor) -> bool:
    if t.org_id != actor.org_id or not actor.can("template.view"):
        return False
    return (
        t.shared or t.owner_id == actor.user_id or actor.can("template.manage")
        or (t.department_id is not None and t.department_id == actor.department_id)
    )  # fmt: skip


# ------------------------------------------------------------------ bulk


def columns(version: TemplateVersion) -> list[dict[str, str]]:
    out = [{"name": "title", "about": "Document title (optional)"}]
    for r in version.roles:
        out += [{"name": f"{r['key']}_name", "about": f"Name of {r['label']}"},
                {"name": f"{r['key']}_email", "about": f"Email of {r['label']}"}]  # fmt: skip
    out += [{"name": f"field:{f['key']}", "about": f"Value for “{f['label'] or f['key']}”"}
            for f in version.fields if f["type"] in documents.INPUT_TYPES | {"readonly"}
            and f["type"] != "attachment"]  # fmt: skip
    return out


def read_rows(version: TemplateVersion, data: bytes) -> tuple[list[dict[str, Any]], list[Any]]:
    """Parse a CSV file. Returns the rows, and every problem with its row number."""
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise invalid("csv_encoding", "Save the file as CSV UTF-8.") from exc
    try:
        reader = csv.DictReader(io.StringIO(content), strict=True)
        names = [n.strip() for n in reader.fieldnames or []]
        reader.fieldnames = names
        raw = [r for r in reader if any((v or "") for k, v in r.items() if k)]
    except csv.Error as exc:
        raise invalid("csv_format", f"The CSV file is damaged: {exc}.") from exc
    known = {c["name"] for c in columns(version)}
    if unknown := [n for n in names if n not in known]:
        raise invalid("csv_columns", f"Unknown column: {', '.join(unknown[:5])}.")
    need = [f"{r['key']}_{x}" for r in version.roles for x in ("name", "email")]
    if missing := [n for n in need if n not in names]:
        raise invalid("csv_columns", f"Missing column: {', '.join(missing[:5])}.")
    if not raw or len(raw) > MAX_ROWS:
        raise invalid("csv_rows", f"The file needs 1 to {MAX_ROWS} rows.")
    from app.api.sending import EMAIL

    rows, problems, seen = [], [], {}
    for i, r in enumerate(raw, 1):
        if None in r:
            problems.append({"row": i, "message": "This row has more cells than the header."})
            continue
        item = {k: (v or "").strip() for k, v in r.items()}
        for role in version.roles:
            who = role["label"]
            if not item[f"{role['key']}_name"]:
                problems.append({"row": i, "message": f"The name of {who} is missing."})
            if not EMAIL.match(item[f"{role['key']}_email"]):
                problems.append({"row": i, "message": f"The email of {who} is not valid."})
        same = tuple(sorted(item.items()))
        if same in seen:
            problems.append({"row": i, "message": f"This row repeats row {seen[same]}."})
        seen.setdefault(same, i)
        rows.append(item)
    return rows, problems


@jobs.handler("bulk_row")
def send_row(db: Session, job: Job) -> None:
    """Create and send one document of a batch, as the person who started the batch."""
    row = db.get_one(SendBatchRow, uuid.UUID(job.payload["row_id"]), with_for_update=True)
    if row.status != "queued":
        return
    batch = db.get_one(SendBatch, row.batch_id)
    version = db.get_one(TemplateVersion, batch.template_version_id)
    actor = access.actor_for(db, db.get_one(User, batch.created_by), auth=f"bulk:{batch.id}")
    try:
        with db.begin_nested(), audit.gathered(db):
            if db.get_one(User, batch.created_by).status != "active":
                raise conflict("sender_disabled", "The sender's account was disabled.")
            _credential_valid(db, batch.credential_id)
            actor.require("document.bulk_send")
            row.document_id = _from_row(db, actor, version, batch, row).id
        row.status = "sent"
    except AppError as exc:  # a problem with the data: repeating would not help
        row.document_id, row.status, row.error = None, "failed", exc.message


def _credential_valid(db: Session, credential_id: uuid.UUID | None) -> None:
    """Work that an API credential started ends with its revocation, but not when it expires."""
    if credential_id and db.get_one(ApiCredential, credential_id).revoked_at:
        raise conflict("credential_revoked", "The API credential that started this was revoked.")


def _from_row(db: Session, actor: Actor, version: TemplateVersion, batch: SendBatch,
              row: SendBatchRow) -> Document:  # fmt: skip
    d = row.data
    people = {r["key"]: Person(name=d[f"{r['key']}_name"], email=d[f"{r['key']}_email"])
              for r in version.roles}  # fmt: skip
    first = next(iter(people.values())).name
    given = {k[6:]: v for k, v in d.items() if k.startswith("field:") and v}
    doc = instantiate(db, actor, version, title=d.get("title") or f"{batch.name}: {first}",
                      people=people, data=given, batch_id=batch.id)  # fmt: skip
    signing.send(db, doc, actor, "unattended")
    return doc


# ------------------------------------------------------------------ recurring


def due_recurrences(db: Session, now: datetime) -> None:
    rows = select(Recurrence).where(Recurrence.active, Recurrence.next_run_at <= now)
    for r in db.scalars(rows.limit(200).with_for_update(skip_locked=True)):
        jobs.enqueue(db, "recurrence", r.org_id, recurrence_id=str(r.id),
                     dedupe=f"recurrence:{r.id}:{r.next_run_at.isoformat()}")  # fmt: skip
        r.next_run_at = next_run(r.cron, r.timezone, now)  # missed runs are not caught up


@jobs.handler("recurrence")
def run_recurrence(db: Session, job: Job) -> None:
    r = db.get_one(Recurrence, uuid.UUID(job.payload["recurrence_id"]), with_for_update=True)
    if not r.active:
        return
    owner = db.get_one(User, r.created_by)
    actor = access.actor_for(db, owner, auth=f"recurrence:{r.id}")
    try:
        with db.begin_nested(), audit.gathered(db):
            if owner.status != "active":
                raise conflict("sender_disabled", "The sender's account was disabled.")
            _credential_valid(db, r.credential_id)
            version = usable(db, actor, r.template_id)
            people = {k: Person.model_validate(v) for k, v in r.recipients.items()}
            doc = instantiate(db, actor, version, people=people,
                              title=f"{r.name} {datetime.now(UTC):%Y-%m-%d}")  # fmt: skip
            signing.send(db, doc, actor, "unattended")
        r.last_error = None
    except AppError as exc:
        r.last_error = exc.message
        audit.record(db, actor, "recurrence.failed", "recurrence", r.id, error=exc.message)
        notify.alert(db, owner, f"“{r.name}” was not sent", exc.message, "/templates",
                     dedupe=f"recurrence:{job.id}")  # fmt: skip


def zone_of(db: Session, org_id: uuid.UUID) -> str:
    return db.get_one(Organization, org_id).settings.get("timezone") or "UTC"
