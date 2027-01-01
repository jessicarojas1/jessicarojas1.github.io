"""Durable background jobs in PostgreSQL.

A job is inserted in the same transaction as the change that needs it, so neither can exist
without the other. Workers claim with SKIP LOCKED and a lease; a job whose worker dies becomes
claimable again when the lease ends. Handlers must therefore be safe to repeat.
"""

from __future__ import annotations

import logging
import random
import signal
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.context import correlation_id
from app.core.db import system_session
from app.core.errors import AppError
from app.models import Job

log = logging.getLogger("signet.jobs")
Handler = Callable[[Session, Job], None]
HANDLERS: dict[str, Handler] = {}
LEASE = timedelta(minutes=10)


def handler(kind: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return register


def enqueue(
    db: Session, kind: str, org_id: uuid.UUID | None, *, dedupe: str | None = None,
    run_at: datetime | None = None, max_attempts: int = 6, **payload: Any,
) -> bool:  # fmt: skip
    """Add a job. Returns False when a job with the same dedupe key already exists."""
    done = db.execute(
        insert(Job)
        .values(
            id=uuid.uuid4(), kind=kind, org_id=org_id, payload=payload, dedupe_key=dedupe,
            run_at=run_at or datetime.now(UTC), max_attempts=max_attempts,
        )
        .on_conflict_do_nothing(index_elements=[Job.dedupe_key])
        .returning(Job.id)
    ).scalar()  # fmt: skip
    return done is not None


def load_handlers() -> None:
    """Import every module that registers a handler."""
    from app.services import (  # noqa: F401
        delivery,
        integrations,
        reports,
        scheduler,
        signing,
        templates,
    )


def _claim() -> uuid.UUID | None:
    now = datetime.now(UTC)
    with system_session() as db:
        job = db.scalars(
            select(Job)
            .where(
                Job.run_at <= now,
                or_(
                    Job.status == "queued",
                    and_(Job.status == "running", Job.lease_until < now),
                ),
            )
            .order_by(Job.run_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if job is None:
            return None
        job.status, job.lease_until = "running", now + LEASE
        job.attempts += 1
        return job.id


def _execute(job_id: uuid.UUID) -> None:
    correlation_id.set(f"job:{job_id}")
    try:
        with system_session() as db:
            job = db.get_one(Job, job_id, with_for_update=True)
            if job.status != "running":
                return
            HANDLERS[job.kind](db, job)
            job.status, job.lease_until, job.last_error = "done", None, None
    except Exception as exc:
        message = exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"
        log.exception("job failed", extra={"job_id": str(job_id)})
        with system_session() as db:
            job = db.get_one(Job, job_id, with_for_update=True)
            job.last_error, job.lease_until = message[:1000], None
            if job.attempts >= job.max_attempts:
                job.status = "dead"
            else:
                job.status = "queued"
                delay = min(3600, 15 * 4 ** (job.attempts - 1)) * random.uniform(0.8, 1.2)
                job.run_at = datetime.now(UTC) + timedelta(seconds=delay)


def run_pending(limit: int = 1000) -> int:
    """Run due jobs until none are left. Used by the worker loop, tests and the CLI."""
    load_handlers()
    count = 0
    while count < limit and (job_id := _claim()) is not None:
        _execute(job_id)
        count += 1
    return count


def work_forever(poll_seconds: float = 1.0) -> None:
    from app.services import scheduler

    stop = False

    def _stop(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    next_tick = 0.0
    log.info("worker started")
    while not stop:
        try:
            if time.monotonic() >= next_tick:
                scheduler.tick()
                next_tick = time.monotonic() + 30
            busy = run_pending(limit=20)
        except Exception:
            log.exception("worker loop error")
            busy = 0
            time.sleep(5)
        if not busy:
            time.sleep(poll_seconds)
    log.info("worker stopped")
