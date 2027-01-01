"""Templates, bulk sending, schedules, reports, integrations, webhooks and disposition.

Microsoft and SIEM services are replaced by a recorder at the outbound boundary. These tests prove
what Signet sends, not that the real services accept it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.core import outbound
from app.core.db import system_session
from app.core.errors import AppError
from app.main import app
from app.models import Blob, Document, DocumentVersion, Recurrence, ReportSchedule, SendBatchRow
from app.services import reports, samples, scheduler, storage
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select, update
from sqlalchemy import text as sql
from tests.flow import Draft, Signer, code, field, mails, ok, person, png, work


class Remote:
    """Stands in for every outside service and records what it receives."""

    def __init__(self):
        self.calls, self.status, self.routes = [], 200, {}

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for part, answer in self.routes.items():
            if part in url:
                return answer(url) if callable(answer) else answer
        return httpx.Response(self.status, json={"access_token": "tok"})

    def to(self, part):
        return [c for c in self.calls if part in c[1]]


@pytest.fixture
def remote(monkeypatch):
    fake = Remote()
    monkeypatch.setattr(outbound, "request", fake)
    monkeypatch.setattr(outbound, "resolve", lambda url, **_: ["203.0.113.1"])
    return fake


def template(org, owner, pdf, *, name="NDA", publish=True):
    """Prepared by one person and approved by another."""
    maker = org.user("template_administrator")
    draft = Draft(maker, pdf, [person("a@role.example", 1), person("b@role.example", 2, "approve")])
    first, second = (r["id"] for r in draft.recipients)
    draft.set_fields([field("sig", "signature", first), field("City", "text", first, y=0.3),
                      field("note", "readonly", None, y=0.5)])  # fmt: skip
    body = {"name": f"{name} {uuid.uuid4().hex[:5]}", "document_id": draft.id,
            "labels": {first: "Vendor", second: "Legal team"}}  # fmt: skip
    item = ok(maker.post("/templates", json=body), 201)
    if publish:
        ok(maker.post(f"/templates/{item['id']}/submit"))
        assert code(maker.post(f"/templates/{item['id']}/publish")) == "forbidden"
        ok(org.admin.post(f"/templates/{item['id']}/publish"))
    return item["id"]


def test_template_to_document(org, other, pdf):
    owner = org.user()
    tid = template(org, owner, pdf)
    got = ok(owner.get(f"/templates/{tid}"))["published"]
    assert [r["key"] for r in got["roles"]] == ["vendor", "legal_team"]
    legal, address = org.user(), f"{org.tag}-v@partner.example"
    body = {"title": "Deal", "send": True, "values": {"note": "Ref 42", "City": "Bonn"}, "people": {
        "vendor": {"name": "Val", "email": address},
        "legal_team": {"name": "x", "email": legal.user.email}}}  # fmt: skip
    doc = ok(owner.post(f"/templates/{tid}/use", json=body), 201)
    assert doc["status"] == "pending_signature"
    signer = Signer.external(address)
    city = next(f for f in signer.state()["fields"] if f["key"] == "City")
    assert city["config"]["default"] == "Bonn"
    signer.done({city["id"]: "Bonn"})
    assert code(owner.post(f"/templates/{tid}/use", json={**body, "values": {"x": "1"}})) == (
        "unknown_field"
    )
    assert code(owner.post(f"/templates/{tid}/use", json={**body, "people": {}})) == "role_missing"
    assert other.admin.get(f"/templates/{tid}").status_code == 404


def test_samples_are_complete_and_can_be_signed(org):
    assert ok(org.admin.post("/templates/samples"), 201) == {"added": 14}
    assert ok(org.admin.post("/templates/samples"), 201) == {"added": 0}
    items = {t["name"]: t for t in ok(org.admin.get("/templates"))}
    assert len(items) == 14 and all(t["published"] for t in items.values())
    for sample in samples.SAMPLES:
        _, _, fields = samples.layout(sample)
        for f in fields:
            assert f["x"] >= 0 and f["x"] + f["w"] <= 1 and f["y"] >= 0 and f["y"] + f["h"] <= 1
    owner, boss, finance = org.user(), org.user(), org.user()
    keys = ("requestor", "budget_owner", "finance")
    people = {k: {"name": "x", "email": c.user.email}
              for k, c in zip(keys, (owner, boss, finance), strict=True)}  # fmt: skip
    doc = ok(owner.post(f"/templates/{items['Purchase request']['id']}/use",
                        json={"title": "Chairs", "people": people, "send": True}), 201)  # fmt: skip
    ids = {r["email"]: r["id"] for r in doc["recipients"]}
    me = Signer(ids[owner.user.email], owner.http)
    f = {x["key"]: x["id"] for x in me.state()["fields"]}
    me.done({f["Supplier"]: "Acme", f["Item"]: "Chairs", f["Quantity"]: "4",
             f["Unit price"]: "99.5"})  # fmt: skip
    Signer(ids[boss.user.email], boss.http).done()
    Signer(ids[finance.user.email], finance.http).done()
    work()
    assert ok(owner.get(f"/documents/{doc['id']}"))["status"] == "completed"


def bulk(client, tid, rows, **extra):
    data = {"template_id": tid, "name": "Vendors", **extra}
    return client.post("/batches", data=data, files={"file": ("r.csv", "\n".join(rows).encode())})


def test_bulk_send_isolates_recipients(org, pdf):
    owner, legal = org.user("document_manager"), org.user()
    tid = template(org, owner, pdf)
    head = "title,vendor_name,vendor_email,legal_team_name,legal_team_email,field:City"
    a, b = f"{org.tag}-1@partner.example", f"{org.tag}-2@partner.example"
    lawyer = legal.user.email
    bad = [head, f"One,,{a},L,{lawyer},Rome", f"Two,Bo,not-an-email,L,{lawyer},Oslo"]
    got = ok(bulk(owner, tid, bad, check_only="true"), 201)
    assert [p["row"] for p in got["problems"]] == [1, 2]
    assert code(bulk(owner, tid, bad)) == "csv_problems"
    assert code(bulk(owner, tid, ["x,y", "1,2"])) == "csv_columns"
    assert bulk(org.user(), tid, bad).status_code == 403

    good = [head, f"One,Ann,{a},L,{lawyer},Rome", f"Two,Bo,{b},L,{lawyer},Oslo"]
    batch = ok(bulk(owner, tid, good), 201)
    work()
    rows = ok(owner.get(f"/batches/{batch['id']}"))["rows"]
    assert [r["status"] for r in rows] == ["sent", "sent"]
    assert rows[0]["document_id"] != rows[1]["document_id"]
    first = Signer.external(a)
    assert first.state()["document"]["title"] == "One"
    second = Signer.external(b)
    crossed = Signer(second.id, first.http, first.headers)
    assert crossed.call("GET").status_code == 404, "a session opens one recipient only"
    assert ok(owner.post(f"/batches/{batch['id']}/remind"))["reminded"] == 2
    assert code(owner.get(f"/batches/{batch['id']}/export")) == "nothing_completed"
    with system_session() as db:  # running a finished row again must not send twice
        row = db.scalars(select(SendBatchRow).where(SendBatchRow.batch_id == batch["id"])).first()
        db.execute(sql("UPDATE jobs SET status = 'queued' WHERE dedupe_key = :k"),
                   {"k": f"bulk:{row.id}"})  # fmt: skip
    work()
    with system_session() as db:
        docs = db.scalars(select(Document).where(Document.batch_id == batch["id"])).all()
        assert len(docs) == 2


def test_bulk_row_failure_is_visible(org, pdf):
    owner = org.user("document_manager")
    tid = template(org, owner, pdf)
    address = f"{org.tag}-3@partner.example"
    ok(org.admin.patch("/admin/policy", json={"external_signing": False}))
    head = "vendor_name,vendor_email,legal_team_name,legal_team_email"
    batch = ok(bulk(owner, tid, [head, f"Ann,{address},L,{owner.user.email}"]), 201)
    work()
    row = ok(owner.get(f"/batches/{batch['id']}"))["rows"][0]
    assert row["status"] == "failed" and "external" in row["error"] and row["document_id"] is None
    assert not mails(address)


def test_recurrence_runs_once_per_occurrence(org, pdf):
    owner, a, b = org.user(), org.user(), org.user()
    tid = template(org, owner, pdf)
    people = {"vendor": {"name": "x", "email": a.user.email},
              "legal_team": {"name": "x", "email": b.user.email}}  # fmt: skip
    body = {"name": "Monthly", "template_id": tid, "cron": "0 9 1 * *", "people": people}
    assert code(owner.post("/recurrences", json={**body, "cron": "* * * * *"})) == "schedule"
    item = ok(owner.post("/recurrences", json=body), 201)
    with system_session() as db:
        db.execute(update(Recurrence).where(Recurrence.id == item["id"])
                   .values(next_run_at=datetime.now(UTC) - timedelta(days=70)))  # fmt: skip
    scheduler.tick()
    scheduler.tick()
    work()
    assert ok(a.get("/tasks"))["total"] == 1
    row = ok(owner.get("/recurrences"))[0]
    assert row["next_run_at"] > datetime.now(UTC).isoformat() and row["last_error"] is None


def test_every_report_in_every_format(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)], title="=HYPERLINK(1)")
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    admin = org.user("document_manager")
    listed = {r["key"] for r in ok(admin.get("/reports"))}
    assert "security" not in listed and code(admin.get("/reports/security")) == "forbidden"
    for key in reports.REPORTS:
        client = org.admin
        got = ok(client.get(f"/reports/{key}", params={"start": "2020-01-01"}))
        assert all(len(r) == len(got["columns"]) for r in got["rows"]), key
        assert client.get(f"/reports/{key}?format=pdf").content.startswith(b"%PDF")
        book = load_workbook(io.BytesIO(client.get(f"/reports/{key}?format=xlsx").content))
        assert [c.value for c in book.active[1]] == got["columns"]
    text = admin.get("/reports/documents?format=csv&columns=Title").content.decode("utf-8-sig")
    assert text.splitlines() == ["Title", "'=HYPERLINK(1)"], "no formula may run in a spreadsheet"


def test_reports_respect_document_access(org, other, pdf):
    owner = org.user()
    Draft(owner, pdf, [person(owner)], title="Secret plan")
    viewer = org.user("department_administrator")  # another department, sees none of these
    assert ok(viewer.get("/reports/documents"))["rows"] == []
    assert "Secret plan" not in org.user("department_administrator").get("/reports/status").text
    assert ok(other.admin.get("/reports/documents"))["rows"] == []
    assert owner.get("/reports").status_code == 403


def test_scheduled_report_is_private(org, pdf):
    manager = org.user("document_manager")
    body = {"name": "Weekly", "report": "status", "format": "csv", "cron": "0 7 * * 1",
            "filters": {"last_days": 7}}  # fmt: skip
    item = ok(manager.post("/reports/schedules", json=body), 201)
    with system_session() as db:
        db.execute(update(ReportSchedule).where(ReportSchedule.id == item["id"])
                   .values(next_run_at=datetime.now(UTC)))  # fmt: skip
    scheduler.tick()
    work()
    files = ok(manager.get("/reports/schedules"))["files"]
    assert len(files) == 1
    assert b"Status" in manager.get(f"/reports/files/{files[0]['id']}").content
    assert org.admin.get(f"/reports/files/{files[0]['id']}").status_code == 404


# ------------------------------------------------------------------ outside services


def test_webhook_is_signed_and_retried(org, pdf, remote):
    hook = ok(org.admin.post("/webhooks", json={"url": "https://hooks.example/x",
                                                "events": ["document.sent"]}), 201)  # fmt: skip
    owner = org.user()
    remote.status = 500
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    work()
    with system_session() as db:
        db.execute(sql("UPDATE jobs SET run_at = now() WHERE kind = 'webhook' AND org_id = :o"),
                   {"o": org.id})  # fmt: skip
    remote.status = 204
    work()
    one, two = remote.to("hooks.example")
    assert one[2]["content"] == two[2]["content"], "a retry carries the same event id"
    stamp, mac = (p.split("=")[1] for p in two[2]["headers"]["X-Signet-Signature"].split(","))
    signed = f"{stamp}.".encode() + two[2]["content"]
    assert hmac.new(hook["secret"].encode(), signed, hashlib.sha256).hexdigest() == mac
    assert abs(int(stamp) - datetime.now(UTC).timestamp()) < 60
    log = ok(org.admin.get(f"/webhooks/{hook['id']}/deliveries"))
    assert [d["status_code"] for d in log] == [204, 500]
    assert "secret" not in json.dumps(ok(org.admin.get("/webhooks")))


def test_webhook_address_must_be_public(org):
    for url in ("https://127.0.0.1/x", "http://example.com/x", "https://169.254.169.254/latest"):
        got = org.admin.post("/webhooks", json={"url": url, "events": ["*"]})
        assert got.status_code == 422, url


def enable(org, kind, config, secret="s3cret"):
    body = {"enabled": True, "config": config, "secret": secret}
    ok(org.admin.put(f"/integrations/{kind}", json=body), 204)


GCC = {"cloud": "gcc_high", "tenant_id": "tenant-1", "client_id": "client-1"}


def test_audit_events_reach_the_siem_in_order(org, remote):
    host = f"siem-{org.tag}.example"  # exports run for the organizations of other tests too
    enable(org, "siem", {"url": f"https://{host}/in"})
    org.user().get("/me")
    ok(org.admin.patch("/admin/settings", json={"name": "Renamed"}))
    scheduler.tick()
    work()
    calls = remote.to(host)
    events = [json.loads(line) for c in calls for line in c[2]["content"].splitlines()]
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs))) and events[-1]["hash"]
    assert calls[0][2]["headers"]["Authorization"] == "s3cret"
    remote.status = 503
    ok(org.admin.patch("/admin/settings", json={"name": "Again"}))
    scheduler.tick(datetime.now(UTC) + timedelta(minutes=1))
    work()
    remote.status, before = 200, len(remote.calls)
    scheduler.tick(datetime.now(UTC) + timedelta(minutes=2))
    work()
    again = [json.loads(line)["seq"] for c in remote.calls[before:] if host in c[1]
             for line in c[2]["content"].splitlines()]  # fmt: skip
    assert again[0] == seqs[-1] + 1, "events of the failed delivery are sent again"


def test_government_cloud_uses_only_government_hosts(org, remote):
    enable(org, "sentinel", {**GCC, "endpoint": "https://dce.example.us", "rule_id": "dcr-1",
                             "stream": "Custom-Signet"})  # fmt: skip
    enable(org, "sharepoint", {**GCC, "drive_id": "b!x", "import_folder": "In box"})
    remote.routes["/children"] = httpx.Response(200, json={"value": []})
    ok(org.admin.patch("/admin/settings", json={"name": "X"}))
    scheduler.tick()
    work()
    assert ok(org.user().get("/import/sharepoint")) == []
    hosts = {c[1].split("/")[2] for c in remote.calls}
    assert hosts == {"login.microsoftonline.us", "dce.example.us", "graph.microsoft.us"}
    scopes = {c[2]["data"]["scope"] for c in remote.to("/token")}
    assert scopes == {"https://monitor.azure.us/.default", "https://graph.microsoft.us/.default"}


def test_sharepoint_import_and_export(org, pdf, remote):
    enable(org, "sharepoint", {**GCC, "drive_id": "b!x", "import_folder": "Inbox",
                               "export_folder": "Signed/2026", "auto_export": True})  # fmt: skip
    item = {"id": "1", "name": "Lease.pdf", "size": 9, "lastModifiedDateTime": "2026-01-01",
            "file": {}}  # fmt: skip
    remote.routes |= {
        "/children": httpx.Response(200, json={"value": [item]}),
        "/items/1/content": httpx.Response(302, headers={"location": "https://evil.example/f"}),
        "tenant.sharepoint.us": httpx.Response(200, content=pdf),
    }  # fmt: skip
    owner = org.user()
    assert code(owner.post("/import/sharepoint", json={"item_id": "2"})) == "import_item"
    assert code(owner.post("/import/sharepoint", json={"item_id": "1"})) == "integration_failed"
    assert not remote.to("evil.example")
    remote.routes["/items/1/content"] = httpx.Response(
        302, headers={"location": "https://tenant.sharepoint.us/f"}
    )
    assert ok(owner.post("/import/sharepoint", json={"item_id": "1"}), 201)["title"] == "Lease"
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    puts = [c for c in remote.calls if c[0] == "PUT"]
    assert len(puts) == 2 and all("/root:/Signed/2026/contract" in c[1] for c in puts)
    assert puts[0][2]["content"].startswith(b"%PDF")


def test_outlook_and_teams(org, pdf, remote):
    enable(org, "graph_mail", {**GCC, "sender": "signet@agency.example"})
    enable(org, "teams", {}, secret="https://teams.example/hook")
    remote.routes["sendMail"] = httpx.Response(202)
    owner, a = org.user(), org.user()
    Draft(owner, pdf, [person(a)], title="Hidden title").send()
    work()
    mail = base64.b64decode(remote.to("sendMail")[0][2]["content"]).decode()
    assert f"To: {a.user.email}" in mail and not mails(a.user.email)
    card = json.dumps(remote.to("teams.example")[0][2]["json"])
    assert "Hidden title" not in card, "titles are left out unless an administrator allows them"


def test_integration_settings_are_protected(org, remote):
    enable(org, "siem", {"url": "https://siem.example/in"}, secret="very-secret")
    listed = org.admin.get("/integrations")
    assert "very-secret" not in listed.text and '"has_secret":true' in listed.text
    assert org.user().get("/integrations").status_code == 403
    bad = {"enabled": True, "config": {"cloud": "gcc_high", "tenant_id": "../x"}, "secret": "x"}
    assert org.admin.put("/integrations/sharepoint", json=bad).status_code == 422


# ------------------------------------------------------------------ API behaviour


def test_idempotency_key(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    url, key = f"/documents/{draft.id}/send", {"Idempotency-Key": "abc"}
    first = owner.post(url, headers=key, json={})
    again = owner.post(url, headers=key, json={})
    assert ok(first) == ok(again) and again.headers["idempotent-replayed"] == "true"
    other = owner.post(f"/documents/{draft.id}/remind", headers=key)
    assert code(other) == "idempotency_mismatch"
    assert code(owner.post(url, json={})) == "not_editable"
    # A failed request does not use up the key.
    fresh = {"Idempotency-Key": "later"}
    assert code(owner.post(url, headers=fresh, json={})) == "not_editable"
    assert code(owner.post(url, headers=fresh, json={})) == "not_editable"
    # The same key of another person is a different key.
    assert org.user().post(url, headers=key, json={}).status_code == 404


def test_idempotent_upload_creates_one_document(org, pdf):
    owner, results = org.user(), []

    def go():
        http = TestClient(app, raise_server_exceptions=False, headers=owner.http.headers)
        results.append(http.post("/api/v1/documents", headers={"Idempotency-Key": "up"},
                                 content=body, ).status_code)  # fmt: skip

    b = "xyz"
    body = (f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="a.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n").encode() + pdf + f"\r\n--{b}--\r\n".encode()  # fmt: skip
    owner.http.headers["Content-Type"] = f"multipart/form-data; boundary={b}"
    threads = [threading.Thread(target=go) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    go()
    assert set(results) <= {201, 409} and results[-1] == 201
    del owner.http.headers["Content-Type"]
    assert ok(owner.get("/documents"))["total"] == 1


def test_api_credentials_cannot_sign_and_need_scopes(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    body = {"name": "CI", "user_id": str(org.admin.user.id), "scopes": ["documents:read"]}
    token = ok(org.admin.post("/admin/api-credentials", json=body), 201)["token"]
    http = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert http.get("/api/v1/documents").status_code == 200
    for path in ("/webhooks", "/templates", "/reports", "/workflows", "/admin/users"):
        assert http.get(f"/api/v1{path}").status_code == 403, path
    assert http.post(f"/api/v1/documents/{draft.id}/send").status_code == 403
    assert http.get(f"/api/v1/signing/{draft.by_email[owner.user.email]}").status_code == 403


# ------------------------------------------------------------------ governance


def test_disposition_destroys_contents_after_retention(org, pdf):
    owner, compliance = org.user(), org.user("compliance_administrator")
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    url, body = "/admin/disposition", {"ids": [draft.id], "reason": "Retention ended"}
    assert code(compliance.post(url, json=body)) == "retention"
    with system_session() as db:
        db.execute(sql("UPDATE documents SET retain_until = "
                       "(now() at time zone 'utc')::date - 1 WHERE id = :i"),
                   {"i": draft.id})  # fmt: skip
        keys = db.scalars(select(Blob.key).join(DocumentVersion, DocumentVersion.blob_id == Blob.id)
                          .where(DocumentVersion.document_id == draft.id)).all()  # fmt: skip
    hold = ok(
        compliance.post("/admin/holds", json={"document_id": draft.id, "reason": "Case"}), 201
    )
    assert ok(compliance.get(url))[0]["on_hold"]
    assert code(compliance.post(url, json=body)) == "legal_hold"
    ok(compliance.post(f"/admin/holds/{hold['id']}/release"), 204)
    assert owner.post(url, json=body).status_code == 403
    assert ok(compliance.post(url, json=body)) == {"disposed": 1}
    assert code(owner.get(f"/documents/{draft.id}/versions/1/content")) == "content_disposed"
    old = datetime.now(UTC).timestamp() - 3 * 86400
    import os

    for key in keys:
        os.utime(storage.backend().root / key, (old, old))
    with system_session() as db:
        scheduler._sweep(db, None)
    assert not any((storage.backend().root / k).exists() for k in keys)
    assert ok(org.admin.get("/admin/audit/verify"))["ok"], "the audit history stays complete"


def test_policy_and_messages(org, pdf):
    assert org.user("system_administrator").get("/admin/policy").status_code == 403
    ok(org.admin.patch("/admin/policy", json={"public_verification": False,
                                              "consent_text": "I agree. " * 10}))  # fmt: skip
    bad = {"email_templates": {"otp": {"body": "No code here"}}}
    assert org.admin.patch("/admin/settings", json=bad).status_code == 422
    new = {"email_templates": {"sign_request": {"subject": "Bitte: {title}"}}}
    ok(org.admin.patch("/admin/settings", json=new))
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    doc = draft.send()
    work()
    assert mails(owner.user.email)[-1]["Subject"] == "Bitte: contract"
    assert Signer.internal(owner, draft).state()["consent"]["text"].startswith("I agree. ")
    assert owner.http.get(f"/api/v1/verify/{doc['verification_code']}").status_code == 404


def test_access_review(org):
    reviewer = org.user("auditor")
    got = ok(reviewer.get("/admin/access-review"))
    assert got["last_review"] is None and len(got["items"]) == 2
    ok(reviewer.post("/admin/access-review", json={"note": "Q4 checked"}), 204)
    assert ok(reviewer.get("/admin/access-review"))["last_review"]["note"] == "Q4 checked"


def test_signature_margins_are_trimmed():
    from app.services.scanning import signature_image
    from PIL import Image

    out = Image.open(io.BytesIO(signature_image(base64.b64decode(png()))))
    assert out.width < 60 and out.height < 30
    white = io.BytesIO()
    Image.new("RGB", (100, 50), "white").save(white, "PNG")
    with pytest.raises(AppError):
        signature_image(white.getvalue())


def test_pdf_work_does_not_hold_the_audit_chain(org, pdf, monkeypatch):
    """Everybody in an organization waits for that lock, so slow work has to come first."""
    from app.core.db import engine
    from app.pdf import sandbox
    from sqlalchemy import text

    real, seen = sandbox.run, []

    def run(op, *args, **kw):
        with engine.connect() as other:
            other.execute(text("SELECT set_config('app.system', 'on', true)"))
            other.execute(text("SELECT seq FROM audit_heads FOR UPDATE NOWAIT"))
        seen.append(op)
        return real(op, *args, **kw)

    monkeypatch.setattr(sandbox, "run", run)
    owner = org.user("document_manager")
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    assert draft.get()["status"] == "completed"
    assert {"inspect", "extract_text", "prepare", "fill"} <= set(seen)

    tid = template(org, owner, pdf)
    a, b = owner.user.email, org.user().user.email
    people = {"vendor": {"name": "x", "email": a}, "legal_team": {"name": "x", "email": b}}
    seen.clear()
    ok(
        owner.post(f"/templates/{tid}/use", json={"title": "T", "people": people, "send": True}),
        201,
    )
    head = "vendor_name,vendor_email,legal_team_name,legal_team_email"
    ok(bulk(owner, tid, [head, f"Ann,{a},L,{b}"]), 201)
    work()
    assert seen.count("prepare") == 2


def test_gathered_audit_events_follow_their_changes(org):
    """A failed block leaves nothing behind, and a good one keeps the order and the chain."""
    from app.core.context import system_actor
    from app.models import AuditEvent
    from app.services import audit

    actor = system_actor(org.id)
    with system_session() as db:
        with pytest.raises(ZeroDivisionError), db.begin_nested(), audit.gathered(db):
            audit.record(db, actor, "test.lost")
            raise ZeroDivisionError
        with audit.gathered(db), audit.gathered(db):
            audit.record(db, actor, "test.first")
            audit.record(db, actor, "test.second")
        audit.record(db, actor, "test.third")
    with system_session() as db:
        found = db.scalars(select(AuditEvent.action).where(AuditEvent.action.like("test.%"))
                           .where(AuditEvent.org_id == org.id).order_by(AuditEvent.seq))  # fmt: skip
        assert found.all() == ["test.first", "test.second", "test.third"]
        assert audit.verify(db, org.id)["ok"]
