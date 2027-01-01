"""Reports. Every query is limited to documents the caller may see."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer
from sqlalchemy import Select, case, extract, func, select
from sqlalchemy.orm import Session

from app.core.context import Actor
from app.core.errors import invalid, not_found
from app.models import (
    AuditEvent,
    Department,
    Document,
    Job,
    NodeExecution,
    Organization,
    Recipient,
    ReportFile,
    ReportSchedule,
    SignatureEvent,
    Template,
    TemplateVersion,
    User,
    WorkflowDefinition,
    WorkflowInstance,
    WorkflowTask,
    WorkflowVersion,
)
from app.pdf.render import FONT, FONT_BOLD, register_fonts
from app.workflow.lifecycle import IN_PROGRESS

from . import access, jobs, notify, storage
from .branding import DEFAULT_ACCENT, ink_on, pdf_logo
from .schedule import next_run

LIMIT = 10_000


class Filters(BaseModel):
    start: date | None = None
    end: date | None = None
    department_id: uuid.UUID | None = None
    workflow_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    doc_type: str | None = None


def _where(actor: Actor, f: Filters, when: Any = Document.created_at) -> list[Any]:
    where = [access.visible(actor), Document.status != "disposed"]
    if f.start:
        where.append(when >= datetime.combine(f.start, datetime.min.time(), UTC))
    if f.end:
        end = datetime.combine(f.end + timedelta(days=1), datetime.min.time(), UTC)
        where.append(when < end)
    if f.department_id:
        where.append(Document.department_id == f.department_id)
    if f.user_id:
        where.append(Document.owner_id == f.user_id)
    if f.doc_type:
        where.append(Document.doc_type == f.doc_type)
    if f.workflow_id:
        versions = select(WorkflowVersion.id).where(WorkflowVersion.definition_id == f.workflow_id)
        where.append(Document.workflow_version_id.in_(versions))
    return where


def _hours(end: Any, start: Any) -> Any:
    return func.round(func.avg(extract("epoch", end - start)) / 3600, 1)


def _documents(actor: Actor, f: Filters) -> Select[Any]:
    return (
        select(Document.title, Document.status, Document.doc_type, User.full_name, Department.name,
               Document.created_at, Document.sent_at, Document.completed_at, Document.due_at,
               Document.expiration_date)
        .join(User, User.id == Document.owner_id)
        .outerjoin(Department, Department.id == Document.department_id)
        .where(*_where(actor, f)).order_by(Document.created_at.desc())
    )  # fmt: skip


def _status(actor: Actor, f: Filters) -> Select[Any]:
    return (
        select(Document.status, func.count()).where(*_where(actor, f)).group_by(Document.status)
        .order_by(func.count().desc())
    )  # fmt: skip


def _pending(actor: Actor, f: Filters) -> Select[Any]:
    late = case((WorkflowTask.due_at < func.now(), "Yes"), else_="No")
    return (
        select(Document.title, WorkflowTask.kind, Recipient.name, Recipient.email,
               WorkflowTask.opened_at, WorkflowTask.due_at, late)
        .join(Document, Document.id == WorkflowTask.document_id)
        .join(Recipient, Recipient.id == WorkflowTask.recipient_id)
        .where(WorkflowTask.status == "open", *_where(actor, f, WorkflowTask.opened_at))
        .order_by(WorkflowTask.due_at.asc().nulls_last())
    )  # fmt: skip


def _overdue(actor: Actor, f: Filters) -> Select[Any]:
    return _pending(actor, f).where(WorkflowTask.due_at < func.now())


def _times(actor: Actor, f: Filters) -> Select[Any]:
    done = WorkflowTask.decided_at
    return (
        select(WorkflowTask.kind, func.count(), _hours(done, WorkflowTask.opened_at),
               func.sum(case((WorkflowTask.outcome != "done", 1), else_=0)))
        .join(Document, Document.id == WorkflowTask.document_id)
        .where(WorkflowTask.status == "done", *_where(actor, f, done))
        .group_by(WorkflowTask.kind).order_by(WorkflowTask.kind)
    )  # fmt: skip


def _workflows(actor: Actor, f: Filters) -> Select[Any]:
    name = func.coalesce(WorkflowDefinition.name, "Without a workflow")
    ended = case((WorkflowInstance.status == "completed", WorkflowInstance.ended_at))
    return (
        select(name, func.count(), func.count(ended), _hours(ended, WorkflowInstance.created_at))
        .select_from(WorkflowInstance)
        .join(Document, Document.id == WorkflowInstance.document_id)
        .outerjoin(WorkflowVersion, WorkflowVersion.id == WorkflowInstance.version_id)
        .outerjoin(WorkflowDefinition, WorkflowDefinition.id == WorkflowVersion.definition_id)
        .where(*_where(actor, f, WorkflowInstance.created_at)).group_by(name)
        .order_by(func.count().desc())
    )  # fmt: skip


def _bottlenecks(actor: Actor, f: Filters) -> Select[Any]:
    name = func.coalesce(WorkflowDefinition.name, "Without a workflow")
    step = func.coalesce(NodeExecution.label, NodeExecution.node_type)
    took = _hours(NodeExecution.ended_at, NodeExecution.created_at)
    return (
        select(name, step, func.count(), took)
        .select_from(NodeExecution)
        .join(WorkflowInstance, WorkflowInstance.id == NodeExecution.instance_id)
        .join(Document, Document.id == WorkflowInstance.document_id)
        .outerjoin(WorkflowVersion, WorkflowVersion.id == WorkflowInstance.version_id)
        .outerjoin(WorkflowDefinition, WorkflowDefinition.id == WorkflowVersion.definition_id)
        .where(NodeExecution.status == "completed",
               NodeExecution.node_type.in_(["approval", "signature", "review", "acknowledge"]),
               *_where(actor, f, NodeExecution.created_at))
        .group_by(name, step).order_by(took.desc().nulls_last())
    )  # fmt: skip


def _expiring(actor: Actor, f: Filters) -> Select[Any]:
    return (
        select(Document.title, Document.status, User.full_name, Document.expiration_date)
        .join(User, User.id == Document.owner_id)
        .where(Document.expiration_date.is_not(None), *_where(actor, f))
        .order_by(Document.expiration_date)
    )  # fmt: skip


def _by(name: Any, join: Any) -> Callable[[Actor, Filters], Select[Any]]:
    def query(actor: Actor, f: Filters) -> Select[Any]:
        done = case((Document.completed_at.is_not(None), 1))
        running = case((Document.status.in_(IN_PROGRESS), 1))
        return (
            select(func.coalesce(name, "None"), func.count(), func.count(running), func.count(done))
            .select_from(Document).outerjoin(*join).where(*_where(actor, f)).group_by(name)
            .order_by(func.count().desc())
        )  # fmt: skip

    return query


def _external(actor: Actor, f: Filters) -> Select[Any]:
    return (
        select(Document.title, SignatureEvent.signer_name, SignatureEvent.signer_email,
               SignatureEvent.action, SignatureEvent.auth_method, SignatureEvent.occurred_at)
        .join(Document, Document.id == SignatureEvent.document_id)
        .where(SignatureEvent.user_id.is_(None), *_where(actor, f, SignatureEvent.occurred_at))
        .order_by(SignatureEvent.occurred_at.desc())
    )  # fmt: skip


def _templates(actor: Actor, f: Filters) -> Select[Any]:
    done = case((Document.completed_at.is_not(None), 1))
    return (
        select(Template.name, func.count(), func.count(done))
        .select_from(Document)
        .join(TemplateVersion, TemplateVersion.id == Document.template_version_id)
        .join(Template, Template.id == TemplateVersion.template_id)
        .where(*_where(actor, f)).group_by(Template.name).order_by(func.count().desc())
    )  # fmt: skip


SECURITY = ("auth.", "session.", "signer.code_rejected", "permission.", "policy.", "trust.",
            "api_credential.", "user.")  # fmt: skip
ADMIN = ("settings.", "policy.", "user.", "role.", "department", "group", "classification",
         "retention", "workflow.", "template", "integration", "webhook", "trust.")  # fmt: skip


def _events(prefixes: tuple[str, ...]) -> Callable[[Actor, Filters], Select[Any]]:
    from sqlalchemy import or_

    def query(actor: Actor, f: Filters) -> Select[Any]:
        where: list[Any] = [
            AuditEvent.org_id == actor.org_id, AuditEvent.actor_type != "system",
            or_(*(AuditEvent.action.startswith(p, autoescape=True) for p in prefixes)),
        ]  # fmt: skip
        if f.start:
            where.append(func.date(AuditEvent.occurred_at) >= f.start)
        if f.end:
            where.append(func.date(AuditEvent.occurred_at) <= f.end)
        if f.user_id:
            where.append(AuditEvent.actor_id == str(f.user_id))
        return (
            select(AuditEvent.occurred_at, AuditEvent.action, AuditEvent.actor_label, AuditEvent.ip)
            .where(*where).order_by(AuditEvent.seq.desc())
        )  # fmt: skip

    return query


@dataclass(frozen=True)
class Report:
    name: str
    columns: tuple[str, ...]
    query: Callable[[Actor, Filters], Select[Any]]
    permission: str = "report.view"


REPORTS: dict[str, Report] = {
    "status": Report("Documents by status", ("Status", "Documents"), _status),
    "documents": Report(
        "All documents",
        ("Title", "Status", "Type", "Owner", "Department", "Created", "Sent", "Completed", "Due",
         "Expires"), _documents),
    "pending": Report(
        "Pending approvals and signatures",
        ("Document", "Task", "Person", "Email", "Asked", "Due", "Overdue"), _pending),
    "overdue": Report(
        "Overdue tasks", ("Document", "Task", "Person", "Email", "Asked", "Due", "Overdue"),
        _overdue),
    "times": Report(
        "Approval and signing time", ("Task", "Completed", "Average hours", "Refused"), _times),
    "workflows": Report(
        "Workflow completion time", ("Workflow", "Started", "Completed", "Average hours"),
        _workflows),
    "bottlenecks": Report(
        "Workflow bottlenecks", ("Workflow", "Step", "Completed", "Average hours"), _bottlenecks),
    "expiring": Report("Document expiration", ("Title", "Status", "Owner", "Expires"), _expiring),
    "departments": Report(
        "Use by department", ("Department", "Documents", "In progress", "Completed"),
        _by(Department.name, (Department, Department.id == Document.department_id))),
    "users": Report(
        "Use by person", ("Person", "Documents", "In progress", "Completed"),
        _by(User.full_name, (User, User.id == Document.owner_id))),
    "external": Report(
        "External signing", ("Document", "Name", "Email", "Action", "Identity check", "When"),
        _external),
    "templates": Report("Use of templates", ("Template", "Documents", "Completed"), _templates),
    "security": Report("Security events", ("When", "Event", "Who", "Address"), _events(SECURITY),
                       "compliance.audit_view"),
    "administration": Report("Administrative activity", ("When", "Event", "Who", "Address"),
                             _events(ADMIN), "compliance.audit_view"),
}  # fmt: skip


def run(db: Session, actor: Actor, key: str, f: Filters, columns: list[str] | None = None,
        limit: int = LIMIT) -> tuple[list[str], list[list[Any]]]:  # fmt: skip
    report = REPORTS.get(key)
    if report is None:
        raise not_found("Report")
    actor.require("report.view")
    actor.require(report.permission)
    rows = [list(r) for r in db.execute(report.query(actor, f).limit(limit))]
    names = list(report.columns)
    if columns:
        if set(columns) - set(names):
            raise invalid("columns", "Choose columns of this report.")
        picked = [names.index(c) for c in columns]
        names, rows = columns, [[r[i] for i in picked] for r in rows]
    return names, rows


def _cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if value is None or isinstance(value, int | float):
        return "" if value is None else value
    if hasattr(value, "as_tuple"):
        return float(value)
    text = str(value)
    # A leading formula character would run as a formula when the file opens in a spreadsheet.
    return "'" + text if text[:1] in "=+-@\t\r" else text


TYPES = {
    "csv": "text/csv; charset=utf-8", "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}  # fmt: skip


def export(db: Session, actor: Actor, key: str, f: Filters, fmt: str,
           columns: list[str] | None = None) -> bytes:  # fmt: skip
    actor.require("report.export")
    names, rows = run(db, actor, key, f, columns)
    cells = [[_cell(v) for v in r] for r in rows]
    title = REPORTS[key].name
    if fmt == "csv":
        text = io.StringIO()
        writer = csv.writer(text)
        writer.writerows([names, *cells])
        return text.getvalue().encode("utf-8-sig")
    if fmt == "xlsx":
        book = Workbook()
        sheet = book.active
        sheet.title = title[:31]
        sheet.append(names)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for r in cells:
            sheet.append(r)
        sheet.freeze_panes, out = "A2", io.BytesIO()
        book.save(out)
        return out.getvalue()
    if fmt == "pdf":
        return _pdf(db, actor, title, names, cells)
    raise invalid("format", "Choose CSV, Excel or PDF.")


def _pdf(db: Session, actor: Actor, title: str, names: list[str], cells: list[Any]) -> bytes:
    from xml.sax.saxutils import escape

    register_fonts()
    org = db.get_one(Organization, actor.org_id)
    brand = org.settings.get("branding") or {}
    base = ParagraphStyle("b", fontName=FONT, fontSize=7.5, leading=10)
    accent = brand.get("accent") or DEFAULT_ACCENT
    head = ParagraphStyle("h", parent=base, fontName=FONT_BOLD,
                          textColor=colors.HexColor(ink_on(accent)))  # fmt: skip
    big = ParagraphStyle("t", parent=base, fontName=FONT_BOLD, fontSize=15, leading=20)
    body = [[Paragraph(escape(n), head) for n in names]]
    body += [[Paragraph(escape(str(v)[:300]), base) for v in r] for r in cells[:3000]]
    table = LongTable(body, repeatRows=1, colWidths=[257 * mm / len(names)] * len(names))
    table.setStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(accent)),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ])  # fmt: skip
    note = f"{brand.get('display_name') or org.name}. {datetime.now(UTC):%Y-%m-%d %H:%M} UTC."
    if len(cells) > 3000:
        note += f" First 3,000 of {len(cells):,} rows. Export as Excel for all rows."
    logo = pdf_logo(org, 60 * mm, 12 * mm)
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=15 * mm, bottomMargin=15 * mm, title=title).build(
        [*([logo, Spacer(1, 6)] if logo else []), Paragraph(escape(title), big),
         Paragraph(escape(note), base), Spacer(1, 8), table]
    )  # fmt: skip
    return out.getvalue()


# ------------------------------------------------------------------ scheduled reports


def due_schedules(db: Session, now: datetime) -> None:
    rows = select(ReportSchedule).where(ReportSchedule.active, ReportSchedule.next_run_at <= now)
    for r in db.scalars(rows.limit(200).with_for_update(skip_locked=True)):
        jobs.enqueue(db, "report", r.org_id, schedule_id=str(r.id),
                     dedupe=f"report:{r.id}:{r.next_run_at.isoformat()}")  # fmt: skip
        r.next_run_at = next_run(r.cron, r.timezone, now)


@jobs.handler("report")
def make_report(db: Session, job: Job) -> None:
    """Build the file with the permissions its owner has today, and send a link to it."""
    s = db.get(ReportSchedule, uuid.UUID(job.payload["schedule_id"]))
    if s is None or not s.active:
        return
    user = db.get_one(User, s.user_id)
    if user.status != "active":
        s.active = False
        return
    actor = access.actor_for(db, user, auth=f"report:{s.id}")
    filters = dict(s.filters)
    columns = filters.pop("columns", None)
    if days := filters.pop("last_days", None):
        filters["start"] = datetime.now(UTC).date() - timedelta(days=int(days))
    data = export(db, actor, s.report, Filters(**filters), s.format, columns)
    blob = storage.save(db, s.org_id, data, TYPES[s.format])
    file = ReportFile(org_id=s.org_id, user_id=user.id, schedule_id=s.id, blob_id=blob.id,
                      filename=f"{s.name} {datetime.now(UTC):%Y-%m-%d}.{s.format}")  # fmt: skip
    db.add(file)
    db.flush()
    notify.alert(db, user, f"Your report “{s.name}” is ready", "Open Signet to download it.",
                 "/reports", dedupe=f"report:{file.id}")  # fmt: skip
