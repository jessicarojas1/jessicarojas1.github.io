"""Integrations and webhooks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core import outbound
from app.core.context import Actor
from app.core.crypto import new_token, seal_bytes
from app.core.errors import conflict, forbidden, invalid, not_found
from app.models import AuditEvent, Integration, Webhook, WebhookDelivery
from app.services import audit, documents, integrations, jobs, scanning

from .deps import CurrentActor, Db, people_only, requires, scoped
from .documents import detail

router = APIRouter(prefix="/api/v1", tags=["platform"])
EVENTS = [
    "document.sent", "document.completed", "document.rejected", "document.declined",
    "document.changes_requested", "document.returned", "document.recalled", "document.cancelled",
    "document.voided", "document.expired", "recipient.viewed", "recipient.sign",
    "recipient.approve", "recipient.review", "recipient.acknowledge", "recipient.reject",
    "recipient.decline", "recipient.request_changes", "workflow.webhook",
]  # fmt: skip


def webhook_scope(actor: CurrentActor) -> None:
    if actor.scopes is not None and "webhooks:manage" not in actor.scopes:
        raise forbidden("This API credential needs the webhooks:manage scope.")


def can(permission: str) -> Any:
    return Annotated[Actor, Depends(requires(permission))]


# ------------------------------------------------------------------ integrations


@router.get("/integrations", dependencies=[Depends(people_only)])
def list_integrations(actor: can("system.integrations"), db: Db) -> list[dict[str, Any]]:
    rows = {r.kind: r for r in db.scalars(
        select(Integration).where(Integration.org_id == actor.org_id))}  # fmt: skip
    out = []
    for kind, spec in integrations.KINDS.items():
        r = rows.get(kind)
        out.append({
            "kind": kind, **spec, "clouds": list(integrations.CLOUDS),
            "enabled": bool(r and r.enabled), "config": r.config if r else {},
            "has_secret": bool(r and r.secret), "last_ok_at": r.last_ok_at if r else None,
            "last_error": r.last_error if r else None,
        })  # fmt: skip
    return out


class IntegrationBody(BaseModel):
    enabled: bool
    config: dict[str, Any] = Field(max_length=20)
    secret: str | None = Field(None, max_length=4000)


@router.put("/integrations/{kind}", status_code=204, dependencies=[Depends(people_only)])
def save_integration(
    kind: str, body: IntegrationBody, actor: can("system.integrations"), db: Db
) -> None:
    if kind not in integrations.KINDS:
        raise not_found("Integration")
    if kind in ("siem", "sentinel"):
        actor.require("compliance.audit_export")  # these receive the whole audit log
    row = db.scalars(select(Integration).where(
        Integration.org_id == actor.org_id, Integration.kind == kind)).first()  # fmt: skip
    if row is None:
        row = Integration(org_id=actor.org_id, kind=kind, cursor=0)
        db.add(row)
    if body.enabled:
        integrations.check_config(kind, body.config)
        if row.secret and not body.secret and integrations.moved(row.config or {}, body.config):
            raise invalid("integration", "Enter the secret again, because the destination changed.")
        if not body.secret and not row.secret:
            raise invalid("integration", "Enter the secret.")
        if kind == "teams" and body.secret:
            outbound.resolve(body.secret)
        if not row.enabled and kind in ("siem", "sentinel"):  # start with new events
            last = select(func.max(AuditEvent.seq)).where(AuditEvent.org_id == actor.org_id)
            row.cursor = row.cursor or db.scalar(last) or 0
    row.enabled, row.config, row.last_error = body.enabled, body.config, None
    if body.secret:
        row.secret = seal_bytes(body.secret.encode(), "integration")
    db.flush()
    audit.record(db, actor, "integration.updated", "integration", kind, enabled=body.enabled,
                 config=body.config, secret_changed=bool(body.secret))  # fmt: skip


def _sharepoint(db: Db, actor: Actor) -> Integration:
    row = integrations.find(db, actor.org_id, "sharepoint")
    if row is None:
        raise conflict("integration_off", "SharePoint is not switched on.")
    return row


@router.get("/import/sharepoint", dependencies=[Depends(scoped("documents"))])
def sharepoint_files(actor: can("document.create"), db: Db) -> list[dict[str, Any]]:
    return integrations.list_import(_sharepoint(db, actor))


class ImportBody(BaseModel):
    item_id: str = Field(max_length=200)


@router.post("/import/sharepoint", status_code=201, dependencies=[Depends(scoped("documents"))])
def import_sharepoint(body: ImportBody, actor: can("document.create"), db: Db) -> dict[str, Any]:
    name, raw = integrations.download(_sharepoint(db, actor), body.item_id)
    info, data = documents.ingest(raw)
    title = scanning.clean_filename(name).rsplit(".", 1)[0]
    doc = documents.create(db, actor, title=title, data=data, info=info)
    audit.record(db, actor, "document.imported", "document", doc.id, source="sharepoint")
    return detail(doc, "manage")


# ------------------------------------------------------------------ webhooks


class WebhookBody(BaseModel):
    url: str = Field(max_length=2000)
    events: list[str] = Field(min_length=1, max_length=50)
    active: bool = True


def _hook(db: Db, actor: Actor, item_id: uuid.UUID) -> Webhook:
    row = db.get(Webhook, item_id)
    if row is None or row.org_id != actor.org_id:
        raise not_found("Webhook")
    return row


def _check(body: WebhookBody) -> None:
    outbound.resolve(body.url)
    if unknown := set(body.events) - {*EVENTS, "*"}:
        raise invalid("events", f"Unknown event: {', '.join(sorted(unknown))}.")


@router.get("/webhooks", dependencies=[Depends(webhook_scope)])
def list_webhooks(actor: can("security.api"), db: Db) -> dict[str, Any]:
    rows = db.scalars(select(Webhook).where(Webhook.org_id == actor.org_id)
                      .order_by(Webhook.created_at))  # fmt: skip
    return {"events": EVENTS, "items": [{"id": w.id, "url": w.url, "events": w.events,
                                         "active": w.active} for w in rows]}  # fmt: skip


@router.post("/webhooks", status_code=201, dependencies=[Depends(webhook_scope)])
def add_webhook(body: WebhookBody, actor: can("security.api"), db: Db) -> dict[str, Any]:
    """The signing secret is shown once."""
    _check(body)
    secret = new_token("whsec_")
    row = Webhook(org_id=actor.org_id, created_by=actor.user_id, **body.model_dump(),
                  secret=seal_bytes(secret.encode(), "webhook"))  # fmt: skip
    db.add(row)
    db.flush()
    audit.record(db, actor, "webhook.created", "webhook", row.id, url=body.url, events=body.events)
    return {"id": row.id, "secret": secret}


@router.put("/webhooks/{item_id}", status_code=204, dependencies=[Depends(webhook_scope)])
def update_webhook(
    item_id: uuid.UUID, body: WebhookBody, actor: can("security.api"), db: Db
) -> None:
    row = _hook(db, actor, item_id)
    _check(body)
    row.url, row.events, row.active = body.url, body.events, body.active
    audit.record(db, actor, "webhook.updated", "webhook", row.id, **body.model_dump())


@router.post("/webhooks/{item_id}/rotate", dependencies=[Depends(webhook_scope)])
def rotate_secret(item_id: uuid.UUID, actor: can("security.api"), db: Db) -> dict[str, str]:
    row, secret = _hook(db, actor, item_id), new_token("whsec_")
    row.secret = seal_bytes(secret.encode(), "webhook")
    audit.record(db, actor, "webhook.secret_rotated", "webhook", row.id)
    return {"secret": secret}


@router.post("/webhooks/{item_id}/test", status_code=202, dependencies=[Depends(webhook_scope)])
def test_webhook(item_id: uuid.UUID, actor: can("security.api"), db: Db) -> None:
    row, event = _hook(db, actor, item_id), str(uuid.uuid4())
    jobs.enqueue(db, "webhook", row.org_id, max_attempts=1, webhook_id=str(row.id), body={
        "id": event, "event": "test", "occurred_at": datetime.now(UTC).isoformat(),
        "document": None, "data": {}})  # fmt: skip


@router.get("/webhooks/{item_id}/deliveries", dependencies=[Depends(webhook_scope)])
def deliveries(item_id: uuid.UUID, actor: can("security.api"), db: Db) -> list[dict[str, Any]]:
    row = _hook(db, actor, item_id)
    items = db.scalars(select(WebhookDelivery).where(WebhookDelivery.webhook_id == row.id)
                       .order_by(WebhookDelivery.created_at.desc()).limit(50))  # fmt: skip
    return [{"id": d.id, "event": d.event, "status_code": d.status_code, "error": d.error,
             "at": d.created_at} for d in items]  # fmt: skip


@router.delete("/webhooks/{item_id}", status_code=204, dependencies=[Depends(webhook_scope)])
def delete_webhook(item_id: uuid.UUID, actor: can("security.api"), db: Db) -> None:
    row = _hook(db, actor, item_id)
    db.delete(row)
    audit.record(db, actor, "webhook.deleted", "webhook", row.id, url=row.url)


@router.get("/integrations/available", dependencies=[Depends(people_only)])
def available(actor: CurrentActor, db: Db) -> dict[str, bool]:
    row = integrations.find(db, actor.org_id, "sharepoint")
    return {"sharepoint_import": bool(row and row.config.get("import_folder"))}
