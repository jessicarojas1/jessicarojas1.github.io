"""Check what a signer entered, and fill the fields the server is responsible for."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import re2
from pydantic import ValidationError

from app.core.errors import invalid
from app.models import DocumentField, Organization, Recipient
from app.workflow.expressions import CalcError, Logic, calculate, evaluate, number

DATE_FORMATS = {
    "iso": "%Y-%m-%d", "us": "%m/%d/%Y", "eu": "%d/%m/%Y", "medium": "%d %b %Y",
    "long": "%d %B %Y",
}  # fmt: skip


QUIET = re2.Options()
QUIET.log_errors = False  # patterns may contain customer data


def matches(pattern: str, text: str) -> bool:
    """RE2 needs time in proportion to the text, whatever the pattern is."""
    return re2.compile(pattern, QUIET).fullmatch(text) is not None


def logic_of(config: dict[str, Any], name: str) -> Logic | None:
    raw = config.get(name)
    if not raw:
        return None
    try:
        return Logic.model_validate(raw)
    except ValidationError as exc:
        raise invalid("field_logic", "A field condition is not valid.") from exc


def applies(field: DocumentField, values: dict[str, Any], name: str, default: bool) -> bool:
    logic = logic_of(field.config, name)
    return evaluate(logic, {"field": values}) if logic else default


def format_date(value: date | datetime, field: DocumentField) -> str:
    return value.strftime(DATE_FORMATS.get(str(field.config.get("date_format")), "%Y-%m-%d"))


def automatic(field: DocumentField, r: Recipient, org: Organization, now: datetime) -> str:
    """Values taken from the directory and the server clock. The signer cannot change them."""
    user = r.user
    names = r.name.split()
    first = user.first_name if user and user.first_name else (names[0] if names else "")
    last = user.last_name if user and user.last_name else (names[-1] if len(names) > 1 else "")
    match field.type:
        case "full_name":
            return r.name
        case "first_name":
            return first
        case "last_name":
            return last
        case "email":
            return r.email
        case "job_title":
            return (user.job_title if user else None) or ""
        case "department":
            return user.department.name if user and user.department else ""
        case "employee_number":
            return (user.employee_number if user else None) or ""
        case "company":
            return org.name if user else ""
        case "date_signed" | "current_date":
            return format_date(now, field)
        case "time":
            return f"{now:%H:%M:%S} UTC"
        case "approval":
            return f"Approved by {r.name}, {now:%Y-%m-%d %H:%M} UTC"
        case "rejection":
            return f"Rejected by {r.name}, {now:%Y-%m-%d %H:%M} UTC"
        case "stamp":
            return f"{org.name} {now:%Y-%m-%d}"
    return ""


def clean(field: DocumentField, raw: Any) -> str | None:
    """Return the stored text for one entered value, or None when it is empty."""
    label, config = field.label or field.key, field.config

    def bad(message: str) -> Exception:
        return invalid("field_value", f"“{label}”: {message}", {"field_id": str(field.id)})

    if field.type in ("checkbox", "radio"):
        if raw not in (True, False, None, "true", "false", ""):
            raise bad("choose on or off.")
        return "true" if raw in (True, "true") else None
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).replace("\x00", "")
    limit = min(int(config.get("max_length") or 5000), 5000)
    if len(text) > limit:
        raise bad(f"use at most {limit} characters.")
    if field.type in ("number", "currency"):
        value = number(text)
        if value is None:
            raise bad("enter a number.")
        low, high = number(config.get("min")), number(config.get("max"))
        if (low is not None and value < low) or (high is not None and value > high):
            raise bad(f"enter a number from {low if low is not None else 'any'} "
                      f"to {high if high is not None else 'any'}.")  # fmt: skip
        if field.type == "currency":
            return f"{value.quantize(Decimal('0.01')):,}"
        return format(value, "f")
    if field.type in ("date", "custom_date"):
        try:
            return format_date(date.fromisoformat(text[:10]), field)
        except ValueError as exc:
            raise bad("enter a valid date.") from exc
    if field.type == "dropdown" and text not in config.get("options", []):
        raise bad("choose one of the options.")
    if (pattern := config.get("pattern")) and not matches(pattern, text):
        raise bad(config.get("pattern_message") or "this is not in the expected format.")
    return text


def collect(
    fields: list[DocumentField], known: dict[str, Any], entered: dict[str, Any], r: Recipient,
    org: Organization, now: datetime, *, signed: set[str], attached: dict[str, str],
) -> dict[str, str | None]:  # fmt: skip
    """All values this person contributes, by field id. Raises on the first problem."""
    values: dict[str, Any] = dict(known)
    result: dict[str, str | None] = {}
    by_id = {str(f.id): f for f in fields}
    if set(entered) - set(by_id):
        raise invalid("field_unknown", "A value was sent for a field that is not yours.")
    for f in fields:
        fid = str(f.id)
        if f.type in ("signature", "initials", "digital_signature"):
            value = "Signed" if f.type in signed else None
        elif f.type == "attachment":
            value = attached.get(fid)
        elif f.type == "readonly" or f.config.get("read_only"):
            value = f.config.get("default")
        elif f.type == "calculated" or f.type == "rejection":
            value = None
        elif f.type in ("text", "multiline", "number", "currency", "checkbox", "radio", "dropdown",
                        "date", "custom_date", "comments", "custom"):  # fmt: skip
            value = clean(f, entered.get(fid))
        else:
            value = automatic(f, r, org, now)
        result[fid] = value
        values[f.key] = value
    for f in fields:  # later formulas may use earlier ones
        if f.type == "calculated":
            try:
                total = calculate(str(f.config.get("formula") or ""), values)
            except CalcError as exc:
                raise invalid("field_formula", f"“{f.label or f.key}”: {exc}") from exc
            places = f.config.get("decimals", 2)
            places = min(max(places, 0), 10) if isinstance(places, int) else 2
            result[str(f.id)] = values[f.key] = None if total is None else f"{total:,.{places}f}"
    for f in fields:
        fid = str(f.id)
        if not applies(f, values, "visible_if", True):
            result[fid] = None
            continue
        need = applies(f, values, "required_if", f.required)
        group = f.config.get("group") if f.type == "radio" else None
        if group:
            peers = [g for g in fields if g.type == "radio" and g.config.get("group") == group]
            chosen = [g for g in peers if result[str(g.id)]]
            if len(chosen) > 1:
                raise invalid("field_value", f"Choose only one option in “{group}”.")
            missing = not chosen
        else:
            missing = not result[fid]
        if need and missing and f.type not in ("calculated", "rejection", "readonly"):
            automatic_type = f.type in ("job_title", "department", "employee_number", "company")
            if not automatic_type:  # nobody can type these, so an empty directory must not block
                raise invalid("field_required", f"“{f.label or f.key}” is required.",
                              {"field_id": fid})  # fmt: skip
    return result


def utcnow() -> datetime:
    return datetime.now(UTC)
