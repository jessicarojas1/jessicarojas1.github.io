"""Signet against real programs instead of simulations. ``scripts/test_services.sh`` starts them.

python -m pytest tests/real_services.py

Not collected by a plain run of the tests, because it needs containers and, for the timestamp, the
internet. Only the hash of a made-up document leaves the computer.
"""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from app.core import outbound
from app.core.config import settings
from app.core.db import system_session
from app.main import app
from app.models import Blob, Document, Group, GroupMember, User
from app.services import jobs, storage
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import Org
from tests.flow import Draft, Signer, code, ok, person, work
from tests.test_journey import seal  # noqa: F401 - a fixture

storage_backend = storage.backend  # tests replace it
SERVICES = os.environ["SIGNET_TEST_SERVICES"]  # the folder that test_services.sh prepared


@pytest.fixture(autouse=True)
def authorities(monkeypatch):
    monkeypatch.setattr(settings, "ca_file", f"{SERVICES}/ca.pem")
    outbound.tls.cache_clear()
    yield
    outbound.tls.cache_clear()


def journey(org, pdf):
    """Upload, sign, seal and read back. Every byte passes through the storage backend."""
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    doc = draft.get()
    assert doc["status"] == "completed"
    path = f"/documents/{draft.id}/versions/{doc['current_version']['number']}/content"
    whole = owner.get(path)
    assert whole.status_code == 200 and whole.content.startswith(b"%PDF-")
    part = owner.get(path, headers={"Range": "bytes=10-99"})
    assert part.status_code == 206 and part.content == whole.content[10:100]
    return owner, draft


def stored_as_ciphertext_and_swept(draft):
    backend = storage.backend()
    with system_session() as db:
        doc = db.get_one(Document, draft.id)
        keys = {v.blob.key for v in doc.versions}
        size = doc.versions[0].blob.size
        raw = backend.get(doc.versions[0].blob.key, 0, size)
        assert db.scalar(select(Blob.id).where(Blob.key.in_(keys)).limit(1))
    assert b"%PDF" not in raw
    backend.put("left/over/object", b"x")
    listed = {k for k, _ in backend.list()}
    assert keys | {"left/over/object"} <= listed
    backend.delete("left/over/object")
    backend.delete("left/over/object")  # repeating it is harmless
    assert "left/over/object" not in {k for k, _ in backend.list()}


@pytest.fixture
def fresh_backend():
    storage_backend.cache_clear()
    yield
    storage_backend.cache_clear()


def test_s3(org, pdf, monkeypatch, fresh_backend):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "signet")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "only-for-tests")
    for name, value in {"storage_backend": "s3", "s3_bucket": "signet", "s3_region": "us-east-1",
                        "s3_endpoint": "http://127.0.0.1:8333"}.items():  # fmt: skip
        monkeypatch.setattr(settings, name, value)
    client = storage.backend().client
    client.create_bucket(Bucket="signet")
    _, draft = journey(org, pdf)
    stored_as_ciphertext_and_swept(draft)


def test_azure_blobs(org, pdf, monkeypatch, fresh_backend):
    """The storage calls are real. Signing in with Entra ID is not: the emulator has none."""
    from azure.storage.blob import ContainerClient

    backend = object.__new__(storage.AzureBackend)
    backend.client = ContainerClient.from_connection_string(
        "UseDevelopmentStorage=true", container_name="signet"
    )
    backend.client.create_container()
    monkeypatch.setattr(storage, "backend", lambda: backend)
    _, draft = journey(org, pdf)
    stored_as_ciphertext_and_swept(draft)


def test_malware_scanner(org, pdf, monkeypatch):
    monkeypatch.setattr(settings, "clamav_host", "127.0.0.1")
    owner = org.user()
    owner.upload(pdf)
    # The harmless standard test file, in two halves so that no scanner stops at this source.
    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-" + b"ANTIVIRUS-TEST-FILE!$H+H*"
    got = owner.post("/documents", files=[("files", ("a.pdf", eicar, "application/pdf"))], data={})
    assert code(got) == "malware"
    monkeypatch.setattr(settings, "clamav_port", 1)
    assert owner.upload(pdf, expect=503)["code"] == "scanner_unavailable"


def test_mail_server(org, pdf, monkeypatch):
    """STARTTLS with a checked certificate, a password, and a message that arrives whole."""
    for name, value in {"mail_dir": "", "smtp_host": "localhost", "smtp_port": 1025,
                        "smtp_username": "signet", "smtp_password": "only-for-tests"}.items():  # fmt: skip
        monkeypatch.setattr(settings, name, value)
    to = f"{org.tag}@partner.example"
    draft = Draft(org.user(), pdf, [person(to, name="Zoë Öztürk")], title="Vertrag für Zoë")
    draft.send()
    work()
    found = httpx.get("http://127.0.0.1:8025/api/v1/search", params={"query": f"to:{to}"}).json()
    assert len(found["messages"]) == 1 and "Vertrag für Zoë" in found["messages"][0]["Subject"]
    message = httpx.get(f"http://127.0.0.1:8025/api/v1/message/{found['messages'][0]['ID']}").json()
    assert "/s#" in message["Text"] and "/s#" in message["HTML"]

    monkeypatch.setattr(settings, "smtp_password", "wrong")
    Draft(org.user(), pdf, [person(f"{org.tag}-2@partner.example")]).send()
    work()
    with system_session() as db:
        job = db.scalars(select(jobs.Job).where(jobs.Job.org_id == org.id, jobs.Job.kind == "email",
                                                jobs.Job.last_error.is_not(None))).one()  # fmt: skip
        assert "wrong" not in job.last_error


def sso_sign_in(name: str, password: str) -> TestClient:
    """What a browser does, with the provider's own sign-in page."""
    browser = TestClient(app, raise_server_exceptions=False, follow_redirects=False)
    started = browser.get("/api/v1/auth/sso/start")
    with httpx.Client(verify=outbound.tls(), follow_redirects=True) as http:
        page = http.get(started.headers["location"])
        action = html.unescape(re.search(r'action="([^"]+)"', page.text).group(1))
        got = http.post(
            action, data={"username": name, "password": password}, follow_redirects=False
        )
    assert got.status_code == 302, got.text[:500]
    back = urlsplit(got.headers["location"])
    query = {k: v[0] for k, v in parse_qs(back.query).items()}
    done = browser.get(back.path, params=query)
    assert done.status_code == 303
    browser.headers["X-Landed"] = done.headers["location"]
    return browser


def test_openid_connect(monkeypatch):
    """Keycloak: discovery, PKCE, signed tokens, a linked account, groups, and a disabled account."""
    org = Org("Acme")
    monkeypatch.setattr(settings, "oidc_issuer", "https://localhost:8443/realms/signet")
    monkeypatch.setattr(settings, "oidc_client_id", "signet")
    monkeypatch.setattr(settings, "oidc_client_secret", "only-for-tests")
    with system_session() as db:
        uma = User(org_id=org.id, email="uma@example.com", full_name="Uma")
        uma.prefs = {"sso_link_allowed": True}
        db.add(uma)
        db.add(Group(org_id=org.id, name="Legal", external_id="legal"))
        db.flush()
        uid = uma.id
    browser = sso_sign_in("uma", "only-for-tests")
    assert browser.headers["X-Landed"] == "/"
    token = ok(browser.post("/api/v1/auth/refresh", headers={"X-Requested-With": "signet"}))
    me = ok(browser.get("/api/v1/me", headers={"Authorization": f"Bearer {token['access_token']}"}))
    assert me["email"] == "uma@example.com"
    with system_session() as db:
        assert db.scalar(select(GroupMember.user_id).where(GroupMember.user_id == uid))
        db.get_one(User, uid).status = "disabled"
    assert sso_sign_in("uma", "only-for-tests").headers["X-Landed"] == "/login?error=sso_disabled"
    monkeypatch.setattr(settings, "oidc_client_secret", "wrong")
    assert (
        sso_sign_in("uma", "only-for-tests").headers["X-Landed"] == "/login?error=sso_unavailable"
    )


def test_trusted_timestamp(org, pdf, monkeypatch, seal):  # noqa: F811
    """A public RFC 3161 service timestamps the seal, and its signature checks out."""
    service = os.environ.get("SIGNET_TEST_TSA", "http://timestamp.digicert.com")
    monkeypatch.setattr(settings, "tsa_url", service)
    monkeypatch.setattr(settings, "revocation_mode", "off")
    before = time.time()
    owner, draft = journey(org, pdf)
    report = ok(owner.get(f"/documents/{draft.id}/validate"))
    stamps = [s["timestamp"] for s in report["signatures"] if s.get("timestamp")]
    assert stamps and all(s["valid"] for s in stamps), report
    assert abs(datetime.fromisoformat(stamps[0]["time"]).timestamp() - before) < 120
