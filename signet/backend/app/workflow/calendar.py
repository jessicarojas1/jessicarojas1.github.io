"""Deadlines in calendar or business days, in the organization's time zone."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Holiday, Organization


def org_zone(org: Organization) -> ZoneInfo:
    try:
        return ZoneInfo(org.settings.get("timezone") or "UTC")
    except (KeyError, ValueError):
        return ZoneInfo("UTC")


def add_days(start: date, days: int, *, business: bool, holidays: set[date]) -> date:
    if not business:
        return start + timedelta(days=days)
    day, left = start, days
    while left > 0:
        day += timedelta(days=1)
        if day.weekday() < 5 and day not in holidays:
            left -= 1
    while day.weekday() >= 5 or day in holidays:  # zero days on a weekend moves to a work day
        day += timedelta(days=1)
    return day


def due(db: Session, org_id: uuid.UUID, start: datetime, days: int, business: bool) -> datetime:
    """End of the due day (23:59:59 local time), returned in UTC."""
    zone = org_zone(db.get_one(Organization, org_id))
    holidays = set(db.scalars(select(Holiday.day).where(Holiday.org_id == org_id)))
    day = add_days(start.astimezone(zone).date(), days, business=business, holidays=holidays)
    return datetime.combine(day, time(23, 59, 59), zone).astimezone(UTC)
