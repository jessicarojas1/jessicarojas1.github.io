"""Cron expressions for recurring documents and reports."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, available_timezones

from croniter import croniter

from app.core.errors import invalid


def next_run(cron: str, zone: str, after: datetime | None = None) -> datetime:
    if len(cron.split()) != 5 or not croniter.is_valid(cron) or zone not in available_timezones():
        raise invalid("schedule", "This schedule is not valid.")
    if not cron.split()[0].isdigit():
        raise invalid("schedule", "A schedule can run at most once an hour.")
    start = (after or datetime.now(UTC)).astimezone(ZoneInfo(zone))
    return croniter(cron, start).get_next(datetime).astimezone(UTC)
