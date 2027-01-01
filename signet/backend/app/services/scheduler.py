"""Work that starts because time passed. Any number of workers may run ``tick`` together."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.context import system_actor
from app.core.db import system_session
from app.models import (
    Blob,
    DigitalSignSession,
    Document,
    IdempotencyKey,
    Job,
    LoginState,
    NodeExecution,
    Organization,
    RateCounter,
    WorkflowTask,
)
from app.workflow import engine
from app.workflow.calendar import org_zone
from app.workflow.lifecycle import IN_PROGRESS

from . import integrations, jobs, legal, reports, selfcheck, storage, templates

log = logging.getLogger("signet.scheduler")
DAY = timedelta(days=1)


def tick(now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    minute = f"{now:%Y%m%d%H%M}"
    with system_session() as db:
        waits = select(NodeExecution).where(
            NodeExecution.status == "active", NodeExecution.node_type == "wait",
            NodeExecution.due_at <= now,
        )  # fmt: skip
        for run in db.scalars(waits.limit(500)):
            jobs.enqueue(db, "finish_wait", run.org_id, dedupe=f"wait:{run.id}", run_id=str(run.id))
        # Every open task is looked at once an hour. The messages have their own dedupe keys.
        for task in db.execute(
            select(WorkflowTask.id, WorkflowTask.org_id).where(WorkflowTask.status == "open")
        ):
            jobs.enqueue(db, "task_deadline", task.org_id, task_id=str(task.id),
                         dedupe=f"deadline:{task.id}:{now:%Y%m%d%H}")  # fmt: skip
        late = select(Document.id, Document.org_id).where(
            Document.status.in_(IN_PROGRESS), Document.expiration_date < (now + DAY).date(),
            ~Document.finalizing,
        )  # fmt: skip
        for doc in db.execute(late.limit(500)):
            jobs.enqueue(db, "expire", doc.org_id, document_id=str(doc.id),
                         dedupe=f"expire:{doc.id}:{minute}")  # fmt: skip
        templates.due_recurrences(db, now)
        reports.due_schedules(db, now)
        integrations.enqueue_exports(db, now)
        jobs.enqueue(db, "cleanup", None, dedupe=f"cleanup:{now:%Y%m%d}")
        jobs.enqueue(db, "storage_sweep", None, dedupe=f"sweep:{now:%Y%m%d}")


@jobs.handler("finish_wait")
def _finish_wait(db: Session, job: Job) -> None:
    engine.finish_wait(db, uuid.UUID(job.payload["run_id"]), datetime.now(UTC))


@jobs.handler("task_deadline")
def _task_deadline(db: Session, job: Job) -> None:
    task = db.get(WorkflowTask, uuid.UUID(job.payload["task_id"]), with_for_update=True)
    if task is not None and task.status == "open":
        engine.check_deadline(db, task, datetime.now(UTC))


@jobs.handler("expire")
def _expire(db: Session, job: Job) -> None:
    expire(db, uuid.UUID(job.payload["document_id"]), datetime.now(UTC))


def expire(db: Session, doc_id: uuid.UUID, now: datetime) -> None:
    doc = db.get_one(Document, doc_id, with_for_update=True, populate_existing=True)
    today = now.astimezone(org_zone(db.get_one(Organization, doc.org_id))).date()
    if doc.status not in IN_PROGRESS or doc.finalizing or doc.expiration_date is None:
        return
    if doc.expiration_date < today:  # the last day still counts, in the organization's time zone
        engine.Engine.load(db, doc, system_actor(doc.org_id)).stop(
            "expired", "The expiration date passed.", kind="expired"
        )


@jobs.handler("cleanup")
def _cleanup(db: Session, _: Job) -> None:
    now = datetime.now(UTC)
    db.execute(delete(RateCounter).where(RateCounter.window < now - DAY))
    db.execute(delete(LoginState).where(LoginState.expires_at < now))
    db.execute(delete(IdempotencyKey).where(IdempotencyKey.created_at < now - DAY))
    legal.purge_sessions(db, now)
    selfcheck.remove_leftovers(db)
    db.execute(delete(Job).where(Job.status == "done", Job.updated_at < now - 60 * DAY))
    stale = select(DigitalSignSession).where(
        DigitalSignSession.expires_at < now - DAY, DigitalSignSession.blob_id == Blob.id
    )
    for row in db.scalars(stale.join(Blob).where(Blob.deleted_at.is_(None))):
        row.blob.deleted_at = now


@jobs.handler("storage_sweep")
def _sweep(db: Session, _: Job) -> None:
    """Delete objects that were disposed of, and objects whose transaction never committed."""
    now, store = datetime.now(UTC), storage.backend()
    removed = 0
    batch: list[str] = []

    def check(keys: list[str]) -> int:
        live = set(
            db.scalars(select(Blob.key).where(Blob.key.in_(keys), Blob.deleted_at.is_(None)))
        )
        gone = [k for k in keys if k not in live]
        for key in gone:
            store.delete(key)
        return len(gone)

    for key, changed in store.list():
        if changed < now - DAY:  # recent objects may belong to a transaction still running
            batch.append(key)
        if len(batch) >= 500:
            removed += check(batch)
            batch = []
    removed += check(batch) if batch else 0
    log.info("storage sweep", extra={"removed": removed})
