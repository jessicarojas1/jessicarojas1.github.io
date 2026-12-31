"""Reports, exports and scheduled reports."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.errors import not_found
from app.models import ReportFile, ReportSchedule
from app.services import audit, reports, storage
from app.services.schedule import next_run

from .deps import CurrentActor, Db, scoped

router = APIRouter(
    prefix="/api/v1/reports", tags=["reports"], dependencies=[Depends(scoped("reports"))]
)


@router.get("")
def catalog(actor: CurrentActor) -> list[dict[str, Any]]:
    actor.require("report.view")
    return [{"key": k, "name": r.name, "columns": r.columns}
            for k, r in reports.REPORTS.items() if actor.can(r.permission)]  # fmt: skip


class ScheduleBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    report: str
    format: Literal["csv", "xlsx", "pdf"] = "xlsx"
    filters: dict[str, Any] = Field(default_factory=dict, max_length=10)
    cron: str = Field(max_length=60)
    timezone: str = "UTC"


@router.get("/schedules")
def schedules(actor: CurrentActor, db: Db) -> dict[str, Any]:
    mine = db.scalars(select(ReportSchedule).where(ReportSchedule.user_id == actor.user_id)
                      .order_by(ReportSchedule.name))  # fmt: skip
    files = db.scalars(select(ReportFile).where(ReportFile.user_id == actor.user_id)
                       .order_by(ReportFile.created_at.desc()).limit(30))  # fmt: skip
    return {
        "schedules": [{"id": s.id, "name": s.name, "report": s.report, "format": s.format,
                       "cron": s.cron, "timezone": s.timezone, "next_run_at": s.next_run_at,
                       "active": s.active} for s in mine],
        "files": [{"id": f.id, "filename": f.filename, "created_at": f.created_at} for f in files],
    }  # fmt: skip


@router.post("/schedules", status_code=201)
def add_schedule(body: ScheduleBody, actor: CurrentActor, db: Db) -> dict[str, Any]:
    actor.require("report.export")
    checked = dict(body.filters)
    columns = checked.pop("columns", None)
    checked.pop("last_days", None)
    reports.run(db, actor, body.report, reports.Filters(**checked), columns, limit=1)
    row = ReportSchedule(org_id=actor.org_id, user_id=actor.user_id, **body.model_dump(),
                         next_run_at=next_run(body.cron, body.timezone))  # fmt: skip
    db.add(row)
    db.flush()
    audit.record(db, actor, "report.scheduled", "report_schedule", row.id, report=body.report)
    return {"id": row.id, "next_run_at": row.next_run_at}


@router.delete("/schedules/{item_id}", status_code=204)
def delete_schedule(item_id: uuid.UUID, actor: CurrentActor, db: Db) -> None:
    row = db.get(ReportSchedule, item_id)
    if row is None or row.user_id != actor.user_id:
        raise not_found("Schedule")
    db.delete(row)
    audit.record(db, actor, "report.unscheduled", "report_schedule", item_id, report=row.report)


@router.get("/files/{file_id}")
def report_file(file_id: uuid.UUID, actor: CurrentActor, db: Db) -> Response:
    row = db.get(ReportFile, file_id)
    if row is None or row.user_id != actor.user_id:
        raise not_found("File")
    audit.record(db, actor, "report.downloaded", "report_file", file_id, filename=row.filename)
    name = quote(row.filename, safe="")
    return Response(storage.load(row.blob), media_type=row.blob.content_type,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})  # fmt: skip


@router.get("/{key}")
def report(
    key: str, actor: CurrentActor, db: Db, filters: Annotated[reports.Filters, Depends()],
    format: Literal["json", "csv", "xlsx", "pdf"] = "json",
    columns: Annotated[list[str] | None, Query()] = None,
) -> Any:  # fmt: skip
    if format == "json":
        names, rows = reports.run(db, actor, key, filters, columns, limit=1000)
        return {"key": key, "name": reports.REPORTS[key].name, "columns": names, "rows": rows}
    data = reports.export(db, actor, key, filters, format, columns)
    audit.record(db, actor, "report.exported", "report", key, format=format)
    name = f"signet-{key}-{datetime.now(UTC):%Y%m%d}.{format}"
    return Response(data, media_type=reports.TYPES[format],
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})  # fmt: skip
