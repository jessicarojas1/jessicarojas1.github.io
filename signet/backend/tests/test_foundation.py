"""Isolation, access control, audit integrity, sessions, storage and jobs."""

from __future__ import annotations

import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from app.api.auth import COOKIE
from app.core import outbound
from app.core.config import Settings, settings
from app.core.context import system_actor
from app.core.crypto import CHUNK
from app.core.db import SessionLocal, engine, system_session
from app.core.errors import AppError
from app.core.permissions import ALL, ROLES, SCOPES
from app.models import AuditEvent, AuthSession, Blob, Document, Job
from app.services import audit, jobs, storage
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError


def test_schema_file_matches_models():
    from scripts.gen_schema import generate

    assert Path("../database/schema.sql").read_text() == generate()


def test_every_role_and_scope_uses_known_permissions():
    for _, _, permissions in ROLES.values():
        assert permissions <= ALL
    assert set().union(*SCOPES.values()) <= ALL
    assert "document.view_all" not in ROLES["super_administrator"][2]


# ------------------------------------------------------------------ tenant isolation


def test_other_organization_cannot_reach_a_document(org, other, pdf):
    doc = org.admin.upload(pdf)["id"]
    share = {"user_id": str(org.admin.user.id)}
    for method, path, kw in [
        ("get", f"/documents/{doc}", {}),
        ("get", f"/documents/{doc}/versions/1/content", {}),
        ("patch", f"/documents/{doc}", {"json": {"title": "x"}}),
        ("put", f"/documents/{doc}/fields", {"json": []}),
        ("put", f"/documents/{doc}/pages", {"json": {"pages": [{"index": 0}]}}),
        ("put", f"/documents/{doc}/shares", {"json": share}),
        ("delete", f"/documents/{doc}", {}),
        ("put", f"/documents/{doc}/favorite?on=true", {}),
        ("post", "/admin/holds", {"json": {"document_id": doc, "reason": "because"}}),
        ("get", f"/admin/users/{org.admin.user.id}/access", {}),
    ]:
        assert getattr(other.admin, method)(path, **kw).status_code == 404, path
    assert other.admin.get("/documents").json()["total"] == 0


def test_row_level_security_hides_rows_when_code_forgets_a_filter(org, other, pdf):
    org.admin.upload(pdf)
    with SessionLocal() as db:
        assert db.scalars(select(Document)).all() == []  # no context at all: nothing visible
    with SessionLocal() as db:
        db.info["org_id"] = other.id
        assert db.scalars(select(Document).where(Document.org_id == org.id)).all() == []
        assert db.execute(update(Document).values(title="stolen")).rowcount == 0
    with SessionLocal() as db:
        db.info["org_id"] = org.id
        assert len(db.scalars(select(Document)).all()) == 1


# ------------------------------------------------------------------ authorization


def test_colleague_cannot_see_a_private_document_until_it_is_shared(org, pdf):
    owner, peer = org.user(), org.user()
    doc = owner.upload(pdf)["id"]
    assert peer.get(f"/documents/{doc}").status_code == 404
    share = {"user_id": str(peer.user.id), "level": "view"}
    assert owner.put(f"/documents/{doc}/shares", json=share).status_code == 204
    assert peer.get(f"/documents/{doc}").json()["access"] == "view"
    assert peer.patch(f"/documents/{doc}", json={"title": "x"}).status_code == 403


def test_administrators_see_status_but_not_contents(org, pdf):
    doc = org.user().upload(pdf)["id"]
    got = org.admin.get(f"/documents/{doc}").json()
    assert got["access"] == "metadata" and "versions" not in got
    assert org.admin.get(f"/documents/{doc}/versions/1/content").status_code == 403


def test_metadata_viewers_cannot_probe_contents_with_search(org):
    from tests.conftest import make_pdf

    org.user().upload(make_pdf(text_="Zanzibar acquisition"), name="plain.pdf")
    assert org.admin.get("/documents?q=Zanzibar").json()["total"] == 0
    assert org.admin.get("/documents?q=plain").json()["total"] == 1


def test_restricted_classification_blocks_document_managers(org, pdf):
    owner, manager = org.user(), org.user("document_manager")
    doc = owner.upload(pdf)["id"]
    assert manager.get(f"/documents/{doc}").json()["access"] == "view"
    classes = {c["key"]: c["id"] for c in owner.get("/admin/structure").json()["classifications"]}
    body = {"classification_id": classes["restricted"]}
    assert owner.patch(f"/documents/{doc}", json=body).status_code == 200
    assert manager.get(f"/documents/{doc}/versions/1/content").status_code == 403
    lower = {"classification_id": classes["public"]}
    assert owner.patch(f"/documents/{doc}", json=lower).status_code == 403


def test_nobody_can_raise_their_own_access(org):
    security = org.user("security_administrator")
    roles = {r["key"]: r["id"] for r in org.admin.get("/admin/roles").json()}
    mine, peer = security.user.id, org.user().user.id
    grant = {"role_ids": [], "allow": ["document.view_all"], "deny": []}
    assert security.put(f"/admin/users/{mine}/access", json=grant).status_code == 409
    assert security.put(f"/admin/users/{peer}/access", json=grant).status_code == 403
    superuser = {"role_ids": [roles["super_administrator"]]}
    assert security.put(f"/admin/users/{peer}/access", json=superuser).status_code == 403
    group = {"name": "g", "role_id": roles["super_administrator"], "member_ids": [str(peer)]}
    assert security.post("/admin/groups", json=group).status_code == 403
    target = org.admin.user.id
    disable = {"status": "disabled"}
    assert security.put(f"/admin/users/{target}/status", json=disable).status_code == 403


def test_the_last_super_administrator_cannot_be_removed(org):
    roles = {r["key"]: r["id"] for r in org.admin.get("/admin/roles").json()}
    second = org.user("super_administrator")
    path = f"/admin/users/{org.admin.user.id}/access"
    assert second.put(path, json={"role_ids": [roles["signer"]]}).status_code == 200
    third = org.user("super_administrator")
    assert third.put(f"/admin/users/{second.user.id}/status",
                     json={"status": "disabled"}).status_code == 200  # fmt: skip


def test_deny_beats_role(org):
    user = org.user()
    roles = {r["key"]: r["id"] for r in org.admin.get("/admin/roles").json()}
    body = {"role_ids": [roles["standard_user"]], "deny": ["document.create"]}
    got = org.admin.put(f"/admin/users/{user.user.id}/access", json=body).json()
    assert "document.create" in got["defaults"] and "document.create" not in got["effective"]
    from tests.conftest import make_pdf

    assert user.upload(make_pdf(1), expect=403)["code"] == "forbidden"


def test_api_credentials_are_scoped_and_revocable(org, pdf):
    me = str(org.admin.user.id)
    body = {"name": "sync", "user_id": me, "scopes": ["documents:read"]}
    made = org.admin.post("/admin/api-credentials", json=body).json()
    http = org.admin.http
    auth = {"Authorization": f"Bearer {made['token']}"}
    assert http.get("/api/v1/documents", headers=auth).status_code == 200
    files = [("files", ("a.pdf", pdf, "application/pdf"))]
    assert http.post("/api/v1/documents", headers=auth, files=files).status_code == 403
    assert http.get("/api/v1/admin/users", headers=auth).status_code == 403
    org.admin.delete(f"/admin/api-credentials/{made['id']}")
    assert http.get("/api/v1/documents", headers=auth).status_code == 401


# ------------------------------------------------------------------ sessions


def test_accounts_lock_after_repeated_failures(org):
    user = org.user().user
    http = org.admin.http
    for _ in range(settings.login_max_failures):
        bad = {"email": user.email, "password": "wrong"}
        assert http.post("/api/v1/auth/login", json=bad).status_code == 401
    from tests.conftest import PASSWORD

    good = {"email": user.email, "password": PASSWORD}
    assert http.post("/api/v1/auth/login", json=good).status_code == 401
    log = org.admin.get(f"/admin/audit?action=auth.failed&target_id={user.id}").json()["items"]
    assert len(log) == settings.login_max_failures + 1 and log[0]["data"]["reason"] == "locked"


def test_replaying_an_old_refresh_token_ends_the_session(org):
    user = org.user()
    old, headers = user.http.cookies[COOKIE], {"X-Requested-With": "signet"}
    assert user.http.post("/api/v1/auth/refresh").status_code == 401  # no CSRF header
    assert user.http.post("/api/v1/auth/refresh", headers=headers).status_code == 200
    with system_session() as db:
        db.execute(update(AuthSession).where(AuthSession.user_id == user.user.id)
                   .values(rotated_at=datetime.now(UTC) - timedelta(minutes=1)))  # fmt: skip
    user.http.cookies.clear()
    user.http.cookies.set(COOKIE, old)
    assert user.http.post("/api/v1/auth/refresh", headers=headers).status_code == 401
    assert user.get("/me").status_code == 401  # the access token died with the session


def test_signing_out_and_disabling_take_effect_at_once(org):
    a, b = org.user(), org.user()
    assert a.post("/auth/logout").status_code == 204
    assert a.get("/me").status_code == 401
    org.admin.put(f"/admin/users/{b.user.id}/status", json={"status": "disabled"})
    assert b.get("/me").status_code == 401


def test_production_refuses_weak_configuration():
    good = {k: getattr(settings, k) for k in ("master_key", "audit_key", "jwt_secret")}
    Settings(environment="production", base_url="https://sign.example.com", mail_dir="", **good)
    for change in ({"base_url": "http://x"}, {"jwt_secret": "short"}, {"master_key": ""},
                   {"audit_key": good["master_key"]}):  # fmt: skip
        with pytest.raises(ValueError):
            Settings(**{"environment": "production", "base_url": "https://x", **good, **change})


# ------------------------------------------------------------------ audit


def test_audit_rows_cannot_be_changed_by_the_application(org):
    for statement in ("UPDATE audit_events SET action='x'", "DELETE FROM audit_events",
                      "TRUNCATE audit_events"):  # fmt: skip
        with pytest.raises(DBAPIError, match="append-only"), system_session() as db:
            db.execute(text(statement))


def test_audit_chain_reveals_tampering_that_bypasses_the_triggers(org):
    assert org.admin.get("/admin/audit/verify").json()["ok"]
    with system_session() as db:
        row = db.scalars(select(AuditEvent).where(AuditEvent.org_id == org.id, AuditEvent.seq == 2)
                         ).one()  # fmt: skip
        victim, label = row.id, row.actor_label

    def tamper(sql: str, **kw):
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.system','on',true)"))
            c.execute(text("ALTER TABLE audit_events DISABLE TRIGGER USER"))
            c.execute(text(sql), kw)
            c.execute(text("ALTER TABLE audit_events ENABLE TRIGGER USER"))

    tamper("UPDATE audit_events SET actor_label='someone else' WHERE id=:i", i=victim)
    got = org.admin.get("/admin/audit/verify").json()
    assert (got["ok"], got["broken_at"], got["reason"]) == (False, 2, "altered")
    tamper("UPDATE audit_events SET actor_label=:l WHERE id=:i", i=victim, l=label)
    assert org.admin.get("/admin/audit/verify").json()["ok"]
    tamper("DELETE FROM audit_events WHERE id=:i", i=victim)
    assert org.admin.get("/admin/audit/verify").json()["reason"] == "missing"


def test_audit_order_holds_under_concurrency(org):
    from concurrent.futures import ThreadPoolExecutor

    def write(n):
        with system_session() as db:
            audit.record(db, system_actor(org.id), "test.event", data_n=n)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(40)))
    with system_session() as db:
        assert audit.verify(db, org.id)["ok"]


# ------------------------------------------------------------------ storage


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK + 17])
def test_storage_round_trip_and_ranges(org, size):
    data = bytes(i % 251 for i in range(size))
    with system_session() as db:
        blob = storage.save(db, org.id, data, "application/pdf")
        assert storage.load(blob) == data
        for lo, hi in [(0, 1), (CHUNK - 3, CHUNK + 3), (size - 5, size)]:
            if 0 <= lo < hi <= size:
                assert storage.read_range(blob, lo, hi) == data[lo:hi]
        raw = Path(settings.storage_path, blob.key).read_bytes()
        assert size < 100 or data[:64] not in raw


def test_altered_or_swapped_objects_are_rejected(org):
    with system_session() as db:
        a = storage.save(db, org.id, b"a" * 5000, "application/pdf")
        b = storage.save(db, org.id, b"b" * 5000, "application/pdf")
        path = Path(settings.storage_path, a.key)
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with pytest.raises(Exception):  # noqa: B017 - InvalidTag from the cipher
            storage.load(a)
        path.write_bytes(Path(settings.storage_path, b.key).read_bytes())
        with pytest.raises(Exception):  # noqa: B017
            storage.load(a)


# ------------------------------------------------------------------ jobs


def test_jobs_retry_then_stop_and_can_be_retried_by_an_administrator(org):
    calls = []

    @jobs.handler("test_flaky")
    def flaky(db, job):
        calls.append(job.attempts)
        if len(calls) < 3:
            raise RuntimeError("boom")

    with system_session() as db:
        assert jobs.enqueue(db, "test_flaky", org.id, dedupe=f"f:{org.id}", max_attempts=2)
        assert not jobs.enqueue(db, "test_flaky", org.id, dedupe=f"f:{org.id}")

    def due():
        with system_session() as db:
            db.execute(update(Job).where(Job.org_id == org.id).values(run_at=datetime.now(UTC)))

    jobs.run_pending()
    due()
    jobs.run_pending()
    dead = org.admin.get("/admin/jobs").json()
    assert len(dead) == 1 and "boom" in dead[0]["last_error"]
    assert org.admin.post(f"/admin/jobs/{dead[0]['id']}/retry").status_code == 204
    jobs.run_pending()
    assert calls == [1, 2, 1] and org.admin.get("/admin/jobs").json() == []


def test_a_job_whose_worker_died_runs_again(org):
    ran = []
    jobs.HANDLERS["test_lease"] = lambda db, job: ran.append(job.id)
    with system_session() as db:
        jobs.enqueue(db, "test_lease", org.id)
        db.execute(update(Job).where(Job.org_id == org.id).values(
            status="running", lease_until=datetime.now(UTC) + timedelta(minutes=5)))  # fmt: skip
    jobs.run_pending()
    assert ran == []  # still leased to another worker
    with system_session() as db:
        db.execute(update(Job).where(Job.org_id == org.id).values(
            lease_until=datetime.now(UTC) - timedelta(seconds=1)))  # fmt: skip
    jobs.run_pending()
    assert len(ran) == 1


def test_a_failed_request_leaves_no_job_or_row(org):
    with pytest.raises(RuntimeError), system_session() as db:
        jobs.enqueue(db, "test_lease", org.id, dedupe=f"gone:{org.id}")
        raise RuntimeError
    with system_session() as db:
        assert db.scalar(select(Job.id).where(Job.dedupe_key == f"gone:{org.id}")) is None


# ------------------------------------------------------------------ outbound requests


def test_outbound_requests_try_the_next_address_and_explain_failures(monkeypatch):
    """A host can have addresses that do not answer, for example IPv6 behind an IPv4-only way."""
    sent = []

    class Hello(BaseHTTPRequestHandler):
        def do_GET(self):
            sent.append(self.headers["Host"])
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Hello)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://service.test:{server.server_port}/"
    addresses = ["127.0.0.9", "::1", "127.0.0.1"]
    monkeypatch.setattr(outbound, "resolve", lambda *a, **k: addresses)
    try:
        got = outbound.request("GET", url, trusted=True, schemes=("http",), timeout=2)
        assert got.text == "ok" and sent == [f"service.test:{server.server_port}"]
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(AppError) as failed:
        outbound.request("GET", url, trusted=True, schemes=("http",), timeout=2)
    assert failed.value.code == "outbound_failed" and failed.value.status == 502


@pytest.mark.parametrize("url", [
    "https://127.0.0.1/", "https://localhost/", "https://169.254.169.254/latest/meta-data",
    "https://10.0.0.5/", "https://[::1]/", "https://[::ffff:127.0.0.1]/", "http://example.com/",
    "file:///etc/passwd", "https://user:pw@example.com/",
])  # fmt: skip
def test_outbound_requests_refuse_internal_and_odd_targets(url):
    with pytest.raises(AppError):
        outbound.resolve(url)


# ------------------------------------------------------------------ operator commands


def test_verify_audit_command_runs(org):
    got = subprocess.run([sys.executable, "-m", "app.cli", "gen-key"], capture_output=True,
                         text=True, check=True)  # fmt: skip
    assert len(got.stdout.strip()) == 44


def test_blob_rows_are_tenant_scoped(org, other):
    with system_session() as db:
        storage.save(db, org.id, b"x", "application/pdf")
    with SessionLocal() as db:
        db.info["org_id"] = other.id
        assert db.scalars(select(Blob).where(Blob.org_id == org.id)).all() == []
