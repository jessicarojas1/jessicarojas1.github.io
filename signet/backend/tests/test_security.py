"""One regression test for each finding of the security and usability audits."""

from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import sys
import time
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pikepdf
import pytest
from app.core import outbound
from app.core.config import Settings, settings
from app.core.db import engine, system_session
from app.core.errors import AppError
from app.models import AuditEvent, AuditHead, Classification, Document, Organization, User
from app.pdf import sandbox
from app.services import audit, branding, trust, values
from app.workflow.expressions import CalcError, calculate, number
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding
from sqlalchemy import func, select, text
from tests.flow import Draft, Signer, code, field, mails, ok, person, png, work
from tests.flow import text as body_of
from tests.test_pdf_signing import certificate
from tests.test_platform import enable, remote, template  # noqa: F401
from tests.test_workflow import graph, node, publish


def events(org, action, target=None):
    with system_session() as db:
        query = select(func.count()).select_from(AuditEvent).where(
            AuditEvent.org_id == org.id, AuditEvent.action == action)  # fmt: skip
        if target:
            query = query.where(AuditEvent.target_id == str(target))
        return db.scalar(query)


# ------------------------------------------------------------------ approvals the workflow demands


@pytest.fixture
def managed(org):
    people = ({"key": "boss", "label": "Manager", "resolve": "requestor_manager"},)
    drawing = graph([node("ok", "approval", "boss")], ["start>ok", "ok>end"], people)
    _, version = publish(org, drawing)
    boss = org.user(name="Mia Manager")
    return version, boss, org.user(manager_id=boss.user.id)


def test_a_sender_cannot_replace_the_demanded_approver(org, pdf, managed):
    version, _boss, owner = managed
    friend = org.user(name="Fred Friend")
    draft = Draft(owner, pdf, [person(friend, action="approve", role_key="boss")])
    got = owner.post(f"/documents/{draft.id}/send", json={"workflow_version_id": version})
    assert code(got) == "participant_fixed" and "Fred Friend" in got.text


def test_a_sender_cannot_reassign_the_demanded_approver(org, pdf, managed):
    version, boss, owner = managed
    friend = org.user()
    draft = Draft(owner, pdf, [])
    draft.send(workflow_version_id=version)
    rid = draft.get()["recipients"][0]["id"]
    path, body = f"/documents/{draft.id}/recipients/{rid}/reassign", {
        "user_id": str(friend.user.id), "reason": "Quicker"}  # fmt: skip
    assert code(owner.post(path, json=body)) == "forbidden"
    ok(org.admin.post(path, json=body))  # a workflow administrator may
    # The approver may still delegate, in their own name and with a reason.
    second = Draft(owner, pdf, [])
    second.send(workflow_version_id=version)
    mine = Signer(second.get()["recipients"][0]["id"], boss.http)
    ok(mine.call("POST", "/delegate", json=body), 204)


def test_the_demanded_approver_stays_for_the_next_round(org, pdf, managed):
    version, _boss, owner = managed
    draft = Draft(owner, pdf, [])
    draft.send(workflow_version_id=version)
    ok(owner.post(f"/documents/{draft.id}/stop", json={"action": "recall", "reason": "Typo"}))
    kept = draft.get()["recipients"]
    saved = [{k: r[k] for k in ("id", "role_key", "name", "email", "position", "action")}
             for r in kept]  # fmt: skip
    ok(owner.put(f"/documents/{draft.id}/recipients", json=saved))
    draft.send()
    assert [r["name"] for r in draft.get()["recipients"]] == ["Mia Manager"]


# ------------------------------------------------------------------ administrators


def test_user_managers_cannot_take_over_stronger_accounts(org):
    security = org.user("security_administrator")
    victim = org.user("document_manager")
    path = f"/admin/users/{victim.user.id}"
    reset = {"temporary_password": "Another-long-one-77"}
    assert code(security.post(f"{path}/password", json=reset)) == "forbidden"
    same = {"email": victim.user.email, "full_name": "New Name"}
    ok(security.put(path, json=same))  # ordinary details are fine
    assert code(security.put(path, json={**same, "email": "mine@example.com"})) == "forbidden"
    assert code(security.put(path, json={**same, "allow_sso_link": True})) == "forbidden"
    ok(org.admin.post(f"{path}/password", json=reset), 204)


def test_a_password_link_goes_to_the_owner_and_works_once(org):
    helpdesk, who = org.user("security_administrator"), org.user("document_manager")
    ok(helpdesk.post(f"/admin/users/{who.user.id}/password-link"), 204)
    work()
    token = re.search(r"/password#(\S+)", body_of(mails(who.user.email)[-1])).group(1)
    use = {"token": token, "new": "A brand new sentence 5"}
    http = who.http
    assert code(http.post("/api/v1/auth/password", json={**use, "new": "aaaaaaaaaaaaaaaa"})) == (
        "weak_password")  # fmt: skip
    assert code(http.post("/api/v1/auth/password", json={**use, "token": "x"})) == "link_expired"
    ok(http.post("/api/v1/auth/password", json=use), 204)
    assert code(http.post("/api/v1/auth/password", json=use)) == "link_expired"
    assert who.get("/me").status_code == 401, "earlier sessions must end"
    ok(http.post("/api/v1/auth/login", json={"email": who.user.email, "password": use["new"]}))
    assert code(org.user().post(f"/admin/users/{who.user.id}/password-link")) == "forbidden"


def test_accounts_with_single_sign_on_get_no_local_password(org):
    who = org.user("signer", external_subject=f"idp|{uuid.uuid4()}")
    got = org.admin.post(f"/admin/users/{who.user.id}/password",
                         json={"temporary_password": "Another-long-one-77"})  # fmt: skip
    assert code(got) == "sso_account"


def test_administrators_cannot_open_documents_by_moving_themselves(org, pdf):
    system = org.user("system_administrator")
    me = str(system.user.id)
    assert code(system.post("/admin/groups", json={"name": "All", "member_ids": [me]})) == "self"
    team = ok(system.post("/admin/groups", json={"name": "Team"}), 201)["id"]
    body = {"name": "Team", "member_ids": [me]}
    assert code(system.put(f"/admin/groups/{team}", json=body)) == "self"
    head = {"name": "Legal", "head_user_id": me}
    assert code(system.post("/admin/departments", json=head)) == "self"
    # The super administrator does not see a department's documents by joining it.
    dept = ok(org.admin.post("/admin/departments", json={"name": "HR"}), 201)["id"]
    owner = org.user(department_id=uuid.UUID(dept))
    doc = owner.upload(pdf)["id"]
    ok(owner.patch(f"/documents/{doc}", json={"department_id": dept}))
    moved = {"email": org.admin.user.email, "full_name": "Ada Admin", "department_id": dept}
    ok(org.admin.put(f"/admin/users/{org.admin.user.id}", json=moved))
    assert ok(org.admin.get(f"/documents/{doc}"))["access"] == "metadata"
    local = org.user("department_administrator")
    mine = {"email": local.user.email, "full_name": "Lo Cal", "department_id": dept}
    with system_session() as db:  # a person who manages users and sees a department
        from app.models import UserPermission

        db.add(UserPermission(org_id=org.id, user_id=local.user.id, permission="user.manage",
                              effect="allow"))  # fmt: skip
    assert code(local.put(f"/admin/users/{local.user.id}", json=mine)) == "self"


def test_integration_secrets_stay_with_their_destination(org, remote):  # noqa: F811
    enable(org, "siem", {"url": "https://siem.example/in"}, secret="very-secret")
    moved = {"enabled": True, "config": {"url": "https://elsewhere.example/in"}}
    assert code(org.admin.put("/integrations/siem", json=moved)) == "integration"
    ok(org.admin.put("/integrations/siem", json={**moved, "secret": "another"}), 204)
    system = org.user("system_administrator")
    assert code(system.put("/integrations/siem", json=moved)) == "forbidden"


# ------------------------------------------------------------------ hostile input


@pytest.mark.parametrize("value", ["1e10000000", "1e-10000000", "0e99999999", "9" * 61, "nan"])
def test_numbers_that_expand_are_refused(value):
    assert number(value) is None


def test_formulas_cannot_overflow():
    with pytest.raises(CalcError):
        calculate("{a} * {a} * {a}", {"a": "1e20"})
    assert str(calculate("{a} * 2", {"a": "0"})) == "0"


def test_patterns_need_linear_time():
    started = time.monotonic()
    for pattern in ("(a|a)+", "((a+))+", "(a*)*b", "a*a*a*a*a*a*b"):
        assert not values.matches(pattern, "a" * 5000 + "!")
    assert time.monotonic() - started < 1
    assert values.matches(r"[A-Z]{2}\d{6}", "AB123456")


def test_large_bodies_need_a_caller(org):
    big = b'{"email":"' + b"a" * 100_000 + b'"}'
    kind = {"Content-Type": "application/json"}
    http = org.admin.http
    got = http.post("/api/v1/auth/login", content=big, headers={**kind, "Authorization": ""})
    assert code(got) == "too_large"
    forged = {**kind, "Authorization": "Bearer not.a.token"}
    assert code(http.post("/api/v1/auth/login", content=big, headers=forged)) == "too_large"
    assert code(org.admin.patch("/admin/settings", content=b" " * 11_000_000)) == "too_large"
    assert org.admin.patch("/admin/settings", content=big, headers=kind).status_code == 200


def test_bodies_need_a_length(org):
    got = org.admin.post("/documents", content=iter([b"x"]))
    assert got.status_code == 411


def test_files_attached_anywhere_in_a_pdf_are_found(org, pdf):
    with pikepdf.open(io.BytesIO(pdf)) as p:
        stream = p.make_stream(b"payload")
        spec = pikepdf.Dictionary(Type=pikepdf.Name.Filespec, F="x.exe",
                                  EF=pikepdf.Dictionary(F=stream))  # fmt: skip
        p.Root.AF = pikepdf.Array([p.make_indirect(spec)])
        out = io.BytesIO()
        p.save(out)
    assert org.admin.upload(out.getvalue(), expect=422)["code"] == "pdf_active_content"
    doc = org.admin.upload(out.getvalue(), remove_active_content="true")
    data = org.admin.get(f"/documents/{doc['id']}/versions/1/content").content
    assert b"payload" not in data


@pytest.mark.skipif(sys.platform != "linux", reason="Landlock is a Linux feature")
def test_the_pdf_process_cannot_reach_other_files(tmp_path):
    """Runs the same confinement and then tries what an exploited parser would try."""
    (tmp_path / "secret").write_text("key")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    probe = f"""
import socket, sys
from pathlib import Path
sys.path.insert(0, {str(Path(sandbox.__file__).parents[2])!r})
from app.pdf.landlock import confine
scratch = Path({str(scratch)!r})
version = confine([Path("/usr"), Path("/lib"), Path("/lib64")], scratch)
(scratch / "own").write_text("fine")
found = []
for work in (lambda: open({str(tmp_path / "secret")!r}).read(),
             lambda: open("/etc/passwd").read(),
             lambda: Path({str(tmp_path / "new")!r}).write_text("x")):
    try: work(); found.append("open")
    except PermissionError: found.append("refused")
try: socket.create_connection(("127.0.0.1", 9), 1)
except OSError as e: found.append(type(e).__name__)
print(version, *found)
"""
    got = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    version, *answers = got.stdout.split()
    if version == "0":
        pytest.skip("this kernel has no Landlock")
    assert answers[:3] == ["refused"] * 3
    if int(version) >= 4:
        assert answers[3] == "PermissionError"
    result, _ = sandbox.run("clean_image", base64.b64decode(png()), want_output=True)
    assert result is None  # and real work still succeeds while confined


# ------------------------------------------------------------------ downloads and export


def classify(org, **policy):
    with system_session() as db:
        c = db.scalars(select(Classification).where(
            Classification.org_id == org.id, Classification.key == "confidential")).one()  # fmt: skip
        c.policy = {**c.policy, **policy}
        return str(c.id)


def test_blocked_downloads_cannot_be_copied_instead(org, pdf):
    owner, reader = org.user(), org.user("document_manager")
    doc = owner.upload(pdf, classification_id=classify(org, block_download=True))["id"]
    base = f"/documents/{doc}"
    assert code(reader.get(f"{base}/versions/1/content?download=true")) == "forbidden"
    assert code(reader.post(f"{base}/extract", json={"pages": [{"index": 0}]})) == "forbidden"
    ok(owner.post(f"{base}/extract", json={"pages": [{"index": 0}]}), 201)
    assert ok(reader.get(base))["block_download"] is True


def test_reading_is_recorded_once_and_not_for_every_refresh(org, pdf):
    owner, reader = org.user(), org.user("document_manager")
    doc = owner.upload(pdf)["id"]
    assert reader.get(f"/documents/{doc}/versions/1/content").status_code == 200
    for _ in range(4):
        reader.get(f"/documents/{doc}")
    assert events(org, "document.viewed", doc) == 1
    owner.get(f"/documents/{doc}")
    assert events(org, "document.viewed", doc) == 2


def test_restricted_documents_are_not_exported_automatically(org, pdf, remote):  # noqa: F811
    enable(org, "sharepoint", {"cloud": "gcc_high", "tenant_id": "t", "client_id": "c",
                               "drive_id": "d", "auto_export": True})  # fmt: skip
    owner = org.user()
    cid = classify(org, block_export=True)
    draft = Draft(owner, pdf, [person(owner)], classification_id=cid)
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    assert draft.get()["status"] == "completed" and not [c for c in remote.calls if c[0] == "PUT"]


def test_bulk_export_follows_document_access(org, pdf):
    """A document that moved to somebody else leaves the export of the person who sent it."""
    from app.models import SendBatch, TemplateVersion

    sender, signer = org.user("department_administrator"), org.user()
    template(org, sender, pdf)
    draft = Draft(sender, pdf, [person(signer)])
    draft.send()
    Signer.internal(signer, draft).done()
    work()
    with system_session() as db:
        version = db.scalars(select(TemplateVersion.id).where(
            TemplateVersion.org_id == org.id)).first()  # fmt: skip
        batch = SendBatch(org_id=org.id, name="b", template_version_id=version,
                          created_by=sender.user.id, total=1)  # fmt: skip
        db.add(batch)
        db.flush()
        db.get_one(Document, uuid.UUID(draft.id)).batch_id = batch.id
        path = f"/batches/{batch.id}/export"

    def count():
        got = sender.get(path)
        return len(zipfile.ZipFile(io.BytesIO(got.content)).namelist()) if got.is_success else 0

    assert count() == 1
    with system_session() as db:
        db.get_one(Document, uuid.UUID(draft.id)).owner_id = signer.user.id
    assert count() == 0


# ------------------------------------------------------------------ certificates


def test_a_certificate_has_to_belong_to_the_signer(org, pdf):
    root = certificate("People Root", ca=True)
    pem = root[1].public_bytes(Encoding.PEM).decode()
    ok(org.admin.post("/trusted-certificates", json={"name": "Root", "pem": pem}), 201)
    owner, alice = org.user(), org.user(name="Alice")
    draft = Draft(owner, pdf, [person(alice)])
    draft.set_fields([field("a", "digital_signature", draft.by_email[alice.user.email])])
    draft.send()
    signer = Signer.internal(alice, draft)
    signer.consent()

    def prepare(email):
        cert = certificate("Alice", root, email=email)[1]
        der = base64.b64encode(cert.public_bytes(Encoding.DER)).decode()
        body = signer.body(None, signature=None, initials=None, certificate=der)
        return signer.call("POST", "/certificate/prepare", json=body)

    assert code(prepare("bob@example.com")) == "certificate_other_person"
    ok(prepare(alice.user.email.upper()))
    ok(org.admin.patch("/admin/policy", json={"certificate_email_must_match": False}))
    ok(prepare("bob@example.com"))  # allowed by policy, and written into the evidence


def test_revocation_servers_with_private_addresses_need_consent(monkeypatch):
    asked = []
    monkeypatch.setattr(outbound, "request", lambda m, u, trusted=False, **_: asked.append(trusted)
                        or httpx.Response(404))  # fmt: skip
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes

    key, parent = certificate("Root", ca=True)
    now = datetime.now(UTC)
    point = x509.DistributionPoint(
        [x509.UniformResourceIdentifier("http://pki.corp.example/r.crl")], None, None, None
    )
    child = (
        x509.CertificateBuilder().subject_name(parent.subject).issuer_name(parent.subject)
        .public_key(key.public_key()).serial_number(5).not_valid_before(now)
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.CRLDistributionPoints([point]), False).sign(key, hashes.SHA256())
    )  # fmt: skip
    trust._collect(child, parent, trust.Evidence())
    monkeypatch.setattr(settings, "internal_pki_hosts", "other.example, PKI.corp.example")
    trust._collect(child, parent, trust.Evidence())
    assert asked == [False, True]


# ------------------------------------------------------------------ audit log


def test_cutting_the_end_off_the_audit_log_is_noticed(org):
    for i in range(3):
        ok(org.admin.post("/admin/business-units", json={"name": f"Unit {i}"}), 201)
    with system_session() as db:
        assert audit.verify(db, org.id)["ok"]
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.system', 'on', true)"))
        c.execute(text("ALTER TABLE audit_events DISABLE TRIGGER append_only"))
        c.execute(text("DELETE FROM audit_events WHERE org_id = :o AND seq = "
                       "(SELECT max(seq) FROM audit_events WHERE org_id = :o)"), {"o": org.id})  # fmt: skip
        c.execute(text("UPDATE audit_heads SET (seq, hash) = (SELECT seq, hash FROM audit_events "
                       "WHERE org_id = :o ORDER BY seq DESC LIMIT 1) WHERE org_id = :o"),
                  {"o": org.id})  # fmt: skip
        c.execute(text("ALTER TABLE audit_events ENABLE TRIGGER append_only"))
    with system_session() as db:
        assert audit.verify(db, org.id)["reason"] == "truncated"
        db.delete(db.get_one(AuditHead, org.id))
        db.flush()
        assert audit.verify(db, org.id)["reason"] == "truncated"
        db.rollback()


def test_a_stolen_refresh_token_is_recorded(org):
    from app.models import AuthSession
    from app.services import sessions

    with system_session() as db:
        user = db.get_one(User, org.admin.user.id)
        _, first = sessions.open_session(db, user, "password", None, None)
        sessions.rotate(db, first)
        row = db.scalars(select(AuthSession).order_by(AuthSession.created_at.desc())).first()
        row.rotated_at -= timedelta(hours=1)
        db.flush()
        with pytest.raises(AppError):
            sessions.rotate(db, first)
    assert events(org, "auth.stolen_token_refused") == 1


def test_database_errors_hide_values():
    with system_session() as db, pytest.raises(Exception) as caught:
        db.execute(text("SELECT cast(:v AS integer)"), {"v": "private-title"})
    assert "[SQL parameters hidden" in str(caught.value)


def test_client_address_reads_every_forwarding_header(monkeypatch):
    from app.api.deps import client_ip
    from starlette.requests import Request

    monkeypatch.setattr(settings, "trusted_proxies", 1)
    headers = [(b"x-forwarded-for", b"6.6.6.6"), (b"x-forwarded-for", b"203.0.113.9")]
    request = Request({"type": "http", "headers": headers, "client": ("10.0.0.1", 1)})
    assert client_ip(request) == "203.0.113.9"


# ------------------------------------------------------------------ single sign-on


@pytest.fixture
def provider(monkeypatch):
    """An identity provider with a real signing key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())) | {"kid": "k"}
    claims: dict = {}
    issuer = "https://idp.example"

    def answer(method, url, **kw):
        if url.endswith("openid-configuration"):
            return httpx.Response(200, json={
                "issuer": issuer, "authorization_endpoint": f"{issuer}/a",
                "token_endpoint": f"{issuer}/t", "jwks_uri": f"{issuer}/k"})  # fmt: skip
        if url.endswith("/k"):
            return httpx.Response(200, json={"keys": [jwk]})
        now = datetime.now(UTC)
        body = {"iss": issuer, "aud": "app", "iat": now, "exp": now + timedelta(minutes=5),
                "sub": "s1", **claims}  # fmt: skip
        return httpx.Response(200, json={
            "id_token": jwt.encode(body, key, "RS256", headers={"kid": "k"})})  # fmt: skip

    monkeypatch.setattr(outbound, "request", answer)
    monkeypatch.setattr(settings, "oidc_issuer", issuer)
    monkeypatch.setattr(settings, "oidc_client_id", "app")
    return claims


def sign_in(claims, then="/", **extra):
    from app.main import app
    from fastapi.testclient import TestClient

    browser = TestClient(app, follow_redirects=False)
    started = browser.get("/api/v1/auth/sso/start", params={"then": then})
    query = parse_qs(urlsplit(started.headers["location"]).query)
    claims |= {"nonce": query["nonce"][0], **extra}
    return browser.get("/api/v1/auth/sso/callback",
                       params={"state": query["state"][0], "code": "c"})  # fmt: skip


def test_single_sign_on_without_an_answer_from_the_provider(org, provider, monkeypatch):
    from app.main import app
    from fastapi.testclient import TestClient

    def down(*_, **__):
        raise AppError(502, "outbound_failed", "No answer.")

    monkeypatch.setattr(outbound, "request", down)
    got = TestClient(app, follow_redirects=False).get("/api/v1/auth/sso/start")
    assert got.status_code == 303 and got.headers["location"] == "/login?error=sso_unavailable"


def test_single_sign_on_returns_to_the_page_and_explains_failures(org, provider):
    who = org.user("signer")
    email = who.user.email
    link = f"/sign/{uuid.uuid4()}?a=1"
    got = sign_in(provider, link, email=email, sub=email)
    assert got.headers["location"] == "/login?error=sso_link"
    with system_session() as db:
        db.get_one(User, who.user.id).prefs = {"sso_link_allowed": True}
    refused = sign_in(provider, link, email=email, sub=email, email_verified=False)
    assert refused.headers["location"] == "/login?error=sso_link"
    got = sign_in(provider, link, email=email, sub=email, email_verified=True)
    assert got.headers["location"] == link and "signet_refresh" in got.headers["set-cookie"]
    assert events(org, "user.sso_linked", who.user.id) == 1
    for bad in ("//evil.example", "/\\evil.example", "https://evil.example", "/\t/evil.example"):
        assert sign_in(provider, bad, email=email).headers["location"] == "/"
    with system_session() as db:
        db.get_one(User, who.user.id).status = "disabled"
    assert sign_in(provider, email=email).headers["location"] == "/login?error=sso_disabled"


def test_single_sign_on_records_group_changes(org, provider):
    who = org.user("signer", external_subject="https://idp.example|g1")
    body = {"name": "Legal", "external_id": "legal"}
    ok(org.admin.post("/admin/groups", json=body), 201)
    for groups, count in ((["legal"], 1), (["legal"], 1), ([], 2)):
        assert sign_in(provider, sub="g1", groups=groups).headers["location"] == "/"
        assert events(org, "user.groups_synced", who.user.id) == count


# ------------------------------------------------------------------ configuration and branding


def test_configuration_reads_secret_files_and_hosted_addresses(tmp_path, monkeypatch):
    monkeypatch.delenv("SIGNET_JWT_SECRET")
    monkeypatch.setenv("SIGNET_DATABASE_URL", "postgres://a:b@db/x")
    (tmp_path / "signet_jwt_secret").write_text("from-a-file-with-enough-characters-1")
    got = Settings(_secrets_dir=tmp_path)
    assert got.jwt_secret == "from-a-file-with-enough-characters-1"
    assert got.database_url == "postgresql+psycopg://a:b@db/x"
    monkeypatch.setenv("SIGNET_JWT_SECRET", "the-environment-wins-over-the-file-2")
    assert Settings(_secrets_dir=tmp_path).jwt_secret.startswith("the-environment")


def test_internal_authorities_are_added_to_the_public_ones(tmp_path, monkeypatch):
    path = tmp_path / "ca.pem"
    path.write_bytes(certificate("Corp Root", ca=True)[1].public_bytes(Encoding.PEM))
    outbound.tls.cache_clear()
    before = outbound.tls().cert_store_stats()["x509_ca"]
    monkeypatch.setattr(settings, "ca_file", str(path))
    outbound.tls.cache_clear()
    assert outbound.tls().cert_store_stats()["x509_ca"] == before + 1
    outbound.tls.cache_clear()


def test_an_uploaded_logo_appears_in_generated_files(org):
    logo = f"data:image/png;base64,{png('ACME')}"
    row = Organization(name="Acme", settings={"branding": {"logo_url": logo}})
    assert branding.pdf_logo(row, 100, 20).drawHeight <= 20
    for other in ("https://example.com/logo.png", "data:image/png;base64,AAAA", None):
        row.settings = {"branding": {"logo_url": other}}
        assert branding.pdf_logo(row, 100, 20) is None
    assert branding.ink_on("#ffee00") == "#000000" and branding.ink_on("#1d4ed8") == "#ffffff"


def test_workflow_administrators_see_people_but_no_contents(org, pdf):
    owner, helper = org.user(), org.user("workflow_administrator")
    doc = owner.upload(pdf)["id"]
    ok(owner.put(f"/documents/{doc}/recipients", json=[
        {"name": "Guest", "email": "guest@partner.example", "action": "sign"}]))  # fmt: skip
    seen = ok(helper.get(f"/documents/{doc}"))
    assert seen["access"] == "metadata" and seen["recipients"][0]["name"] == "Guest"
    assert "versions" not in seen and "fields" not in seen
    assert code(helper.get(f"/documents/{doc}/versions/1/content")) == "forbidden"
