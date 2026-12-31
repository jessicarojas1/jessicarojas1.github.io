"""Microsoft Graph (SharePoint, mail), Microsoft Sentinel and generic SIEM export.

Each integration is configured and switched on by itself. National clouds use their own sign-in
and API hosts; an administrator picks the cloud and never types a host.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import outbound
from app.core.context import system_actor
from app.core.crypto import open_bytes
from app.core.errors import AppError, conflict, invalid
from app.models import AuditEvent, Document, Integration, Job

from . import audit, jobs, storage

# https://learn.microsoft.com/graph/deployments lists the endpoints of each national cloud.
CLOUDS: dict[str, dict[str, str]] = {
    "commercial": {"login": "https://login.microsoftonline.com",
                   "graph": "https://graph.microsoft.com",
                   "monitor": "https://monitor.azure.com", "files": ".sharepoint.com"},
    "gcc_high": {"login": "https://login.microsoftonline.us", "graph": "https://graph.microsoft.us",
                 "monitor": "https://monitor.azure.us", "files": ".sharepoint.us"},
    "dod": {"login": "https://login.microsoftonline.us",
            "graph": "https://dod-graph.microsoft.us",
            "monitor": "https://monitor.azure.us", "files": ".sharepoint-mil.us"},
}  # fmt: skip
KINDS: dict[str, dict[str, Any]] = {
    "teams": {"label": "Microsoft Teams", "required": [], "optional": ["include_title"],
              "secret": "Workflow webhook URL"},
    "sharepoint": {
        "label": "SharePoint", "secret": "Client secret",
        "required": ["cloud", "tenant_id", "client_id", "drive_id"],
        "optional": ["export_folder", "import_folder", "auto_export"]},
    "graph_mail": {"label": "Outlook mail", "secret": "Client secret",
                   "required": ["cloud", "tenant_id", "client_id", "sender"], "optional": []},
    "sentinel": {
        "label": "Microsoft Sentinel", "secret": "Client secret",
        "required": ["cloud", "tenant_id", "client_id", "endpoint", "rule_id", "stream"],
        "optional": []},
    "siem": {"label": "SIEM (HTTP collector)", "secret": "Authorization header value",
             "required": ["url"], "optional": []},
}  # fmt: skip
BATCH = 500


def find(db: Session, org_id: uuid.UUID, kind: str) -> Integration | None:
    row = db.scalars(
        select(Integration).where(Integration.org_id == org_id, Integration.kind == kind,
                                  Integration.enabled)
    ).first()  # fmt: skip
    return row


# A secret is only ever sent to the place it was entered for.
DESTINATION = ("cloud", "tenant_id", "client_id", "url", "endpoint", "sender")


def moved(old: dict[str, Any], new: dict[str, Any]) -> bool:
    return any(old.get(k) != new.get(k) for k in DESTINATION)


def check_config(kind: str, config: dict[str, Any]) -> None:
    spec = KINDS[kind]
    if unknown := set(config) - {*spec["required"], *spec["optional"]}:
        raise invalid("integration", f"Unknown setting: {', '.join(sorted(unknown))}.")
    if missing := [k for k in spec["required"] if not config.get(k)]:
        raise invalid("integration", f"Missing setting: {', '.join(missing)}.")
    if "cloud" in config and config["cloud"] not in CLOUDS:
        raise invalid("integration", "Choose a Microsoft cloud.")
    for key in ("tenant_id", "client_id", "rule_id", "stream", "drive_id"):
        if key in config and not all(c.isalnum() or c in "-_.!" for c in str(config[key])):
            raise invalid("integration", f"{key} contains characters that are not allowed.")
    for key in ("url", "endpoint"):
        if key in config:
            outbound.resolve(str(config[key]))


def _secret(row: Integration) -> str:
    if not row.secret:
        raise conflict("integration_secret", "This integration has no secret.")
    return open_bytes(row.secret, "integration").decode()


def _failed(name: str, got: httpx.Response) -> AppError:
    return AppError(502, "integration_failed", f"{name} answered {got.status_code}.")


def _token(row: Integration, resource: str) -> str:
    c = row.config
    cloud = CLOUDS[c["cloud"]]
    got = outbound.request(
        "POST", f"{cloud['login']}/{c['tenant_id']}/oauth2/v2.0/token",
        data={"client_id": c["client_id"], "client_secret": _secret(row),
              "grant_type": "client_credentials", "scope": f"{cloud[resource]}/.default"},
    )  # fmt: skip
    if got.status_code != 200:
        raise _failed("Microsoft sign-in", got)
    return got.json()["access_token"]


def _graph(row: Integration, method: str, path: str, **kw: Any) -> httpx.Response:
    headers = {"Authorization": f"Bearer {_token(row, 'graph')}", **kw.pop("headers", {})}
    url = f"{CLOUDS[row.config['cloud']]['graph']}/v1.0{path}"
    return outbound.request(method, url, headers=headers, timeout=120, max_bytes=150_000_000, **kw)


# ------------------------------------------------------------------ SharePoint


def _folder(value: str | None) -> str:
    parts = [p for p in (value or "").split("/") if p not in ("", ".", "..")]
    return "/".join(quote(p, safe="") for p in parts)


def list_import(row: Integration) -> list[dict[str, Any]]:
    """PDF files in the import folder only. Signet reads it with its own rights, not the user's."""
    folder = _folder(row.config.get("import_folder"))
    if not folder:
        raise conflict("import_off", "Set an import folder to use SharePoint import.")
    got = _graph(row, "GET", f"/drives/{row.config['drive_id']}/root:/{folder}:/children"
                             "?$select=id,name,size,lastModifiedDateTime,file&$top=200")  # fmt: skip
    if got.status_code != 200:
        raise _failed("SharePoint", got)
    return [{"id": i["id"], "name": i["name"], "size": i["size"],
             "modified_at": i["lastModifiedDateTime"]} for i in got.json()["value"]
            if "file" in i and i["name"].lower().endswith(".pdf")]  # fmt: skip


def download(row: Integration, item_id: str) -> tuple[str, bytes]:
    item = next((i for i in list_import(row) if i["id"] == item_id), None)
    if item is None:  # ids from other folders are refused
        raise invalid("import_item", "This file is not in the import folder.")
    got = _graph(row, "GET", f"/drives/{row.config['drive_id']}/items/{quote(item_id)}/content")
    if got.status_code == 302:
        target = got.headers["location"]
        host = urlsplit(target).hostname or ""
        if not host.endswith(CLOUDS[row.config["cloud"]]["files"]):
            raise AppError(502, "integration_failed", "SharePoint sent an unexpected address.")
        got = outbound.request("GET", target, timeout=120, max_bytes=150_000_000)
    if got.status_code != 200:
        raise _failed("SharePoint", got)
    return item["name"], got.content


def after_completion(db: Session, doc: Document) -> None:
    row = find(db, doc.org_id, "sharepoint")
    policy = doc.classification.policy
    kept = any(
        policy.get(k) for k in ("block_export", "block_download", "restrict_to_participants")
    )
    if row and row.config.get("auto_export") and not kept:
        jobs.enqueue(db, "sharepoint_export", doc.org_id, document_id=str(doc.id), max_attempts=8,
                     dedupe=f"sharepoint:{doc.id}")  # fmt: skip


@jobs.handler("sharepoint_export")
def sharepoint_export(db: Session, job: Job) -> None:
    doc = db.get_one(Document, uuid.UUID(job.payload["document_id"]))
    row = find(db, doc.org_id, "sharepoint")
    if row is None or doc.completed_at is None:
        return
    folder = _folder(row.config.get("export_folder"))
    names = {doc.current_version_id: "", doc.certificate_version_id: " certificate"}
    for v in doc.versions:
        if v.id not in names:
            continue
        clean = "".join(c for c in doc.title if c.isalnum() or c in " -_()")[:100].strip()
        # The id keeps documents with the same title apart, and makes a retry replace its own file.
        name = quote(f"{clean or 'document'} {str(doc.id)[:8]}{names[v.id]}.pdf")
        path = f"{folder}/{name}" if folder else name
        got = _graph(row, "PUT", f"/drives/{row.config['drive_id']}/root:/{path}:/content",
                     content=storage.load(v.blob), headers={"Content-Type": "application/pdf"})  # fmt: skip
        if got.status_code not in (200, 201):
            row.last_error = f"SharePoint answered {got.status_code}."
            db.commit()
            raise _failed("SharePoint", got)
    row.last_ok_at, row.last_error = datetime.now(UTC), None
    audit.record(db, system_actor(doc.org_id), "document.exported", "document", doc.id,
                 to="sharepoint")  # fmt: skip


# ------------------------------------------------------------------ Outlook mail


def send_mail(row: Integration, mime: bytes) -> None:
    import base64

    got = _graph(row, "POST", f"/users/{quote(row.config['sender'])}/sendMail",
                 content=base64.b64encode(mime), headers={"Content-Type": "text/plain"})  # fmt: skip
    if got.status_code != 202:
        raise _failed("Outlook", got)


# ------------------------------------------------------------------ audit export


def enqueue_exports(db: Session, now: datetime) -> None:
    rows = select(Integration).where(
        Integration.kind.in_(["siem", "sentinel"]), Integration.enabled
    )
    for row in db.scalars(rows):
        jobs.enqueue(db, "audit_export", row.org_id, integration_id=str(row.id), max_attempts=1,
                     dedupe=f"audit_export:{row.id}:{now:%Y%m%d%H%M}")  # fmt: skip


@jobs.handler("audit_export")
def audit_export(db: Session, job: Job) -> None:
    """Send new audit events in order. A failure keeps the position, so events may repeat but are
    never skipped; receivers can use the event id to drop repeats."""
    row = db.get(Integration, uuid.UUID(job.payload["integration_id"]), with_for_update=True)
    while row is not None and row.enabled:
        events = db.scalars(
            select(AuditEvent)
            .where(AuditEvent.org_id == row.org_id, AuditEvent.seq > row.cursor)
            .order_by(AuditEvent.seq).limit(BATCH)
        ).all()  # fmt: skip
        if not events:
            return
        body = [audit.event_dict(e) | {"hash": e.hash, "product": "Signet"} for e in events]
        try:
            _post_events(row, body)
        except Exception as exc:
            row.last_error = exc.message if isinstance(exc, AppError) else type(exc).__name__
            db.commit()
            raise
        row.cursor, row.last_ok_at, row.last_error = events[-1].seq, datetime.now(UTC), None
        db.commit()
        row = db.get(Integration, row.id, with_for_update=True, populate_existing=True)


def _post_events(row: Integration, body: list[dict[str, Any]]) -> None:
    if row.kind == "siem":
        got = outbound.request(
            "POST", row.config["url"], content="\n".join(json.dumps(e) for e in body).encode(),
            headers={"Authorization": _secret(row), "Content-Type": "application/x-ndjson"},
        )  # fmt: skip
    else:  # Azure Monitor Logs Ingestion API
        c = row.config
        rows = [{**e, "TimeGenerated": e["occurred_at"]} for e in body]
        got = outbound.request(
            "POST", f"{c['endpoint'].rstrip('/')}/dataCollectionRules/{c['rule_id']}/streams/"
                    f"{c['stream']}?api-version=2023-01-01",
            json=rows, headers={"Authorization": f"Bearer {_token(row, 'monitor')}"},
        )  # fmt: skip
    if not 200 <= got.status_code < 300:
        raise _failed(KINDS[row.kind]["label"], got)
