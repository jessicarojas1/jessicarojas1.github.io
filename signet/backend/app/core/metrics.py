"""Prometheus metrics. Labels hold route patterns and states, never identifiers or names."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
    multiprocess,
)
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select

from app.core.db import system_session
from app.models import AuthSession, Job, WorkflowTask

# With several web processes, the files in PROMETHEUS_MULTIPROC_DIR are added up (entrypoint.sh).
SHARED = bool(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))
_own = CollectorRegistry()
REQUESTS = Counter("signet_http_requests", "API requests", ["method", "route", "status"],
                   registry=_own)  # fmt: skip
SECONDS = Histogram(
    "signet_http_request_seconds", "Time to answer API requests", ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30), registry=_own,
)  # fmt: skip


METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}


def observe(method: str, route: str, status: int, seconds: float) -> None:
    method = method if method in METHODS else "other"  # callers can invent any number of them
    REQUESTS.labels(method, route, str(status)).inc()
    SECONDS.labels(method, route).observe(seconds)


class _State:
    """Read from the database, so every replica reports the same. Aggregate with max, not sum."""

    def collect(self) -> Iterator[GaugeMetricFamily]:
        now = datetime.now(UTC)
        with system_session() as db:
            jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
            oldest = db.scalar(
                select(func.min(Job.run_at)).where(Job.status == "queued", Job.run_at < now)
            )
            open_tasks, late = db.execute(
                select(func.count(), func.count().filter(WorkflowTask.due_at < now))
                .where(WorkflowTask.status == "open")
            ).one()  # fmt: skip
            online = db.scalar(select(func.count()).select_from(AuthSession).where(
                AuthSession.revoked_at.is_(None), AuthSession.expires_at > now))  # fmt: skip
        by_state = GaugeMetricFamily("signet_jobs", "Background jobs", labels=["status"])
        for status in ("queued", "running", "dead"):
            by_state.add_metric([status], jobs.get(status, 0))
        yield by_state
        for name, about, value in (
            ("signet_job_delay_seconds", "How long the oldest due job has been waiting",
             (now - oldest).total_seconds() if oldest else 0),
            ("signet_open_tasks", "Tasks that wait for somebody", open_tasks),
            ("signet_overdue_tasks", "Open tasks past their due date", late),
            ("signet_active_sessions", "Signed-in sessions", online or 0),
        ):  # fmt: skip
            yield GaugeMetricFamily(name, about, value=value)


def render() -> bytes:
    state = CollectorRegistry()
    state.register(_State())
    counters = _own
    if SHARED:
        counters = CollectorRegistry()
        multiprocess.MultiProcessCollector(counters)
    return generate_latest(counters) + generate_latest(state)
