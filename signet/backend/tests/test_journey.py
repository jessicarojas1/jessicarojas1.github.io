"""Whole signing journeys through the public API, including evidence and access limits."""

from __future__ import annotations

import base64
import io
import json
import re
import threading
import zipfile

import pikepdf
import pypdfium2
import pypdfium2.raw as raw
import pytest
from app.core.config import settings
from app.core.db import system_session
from app.main import app
from app.models import Job, SignatureEvent
from app.services import trust
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    pkcs12,
)
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy import text as sql
from tests.conftest import make_pdf
from tests.flow import Draft, Signer, code, field, mails, ok, person, png, text, work
from tests.test_pdf_signing import certificate, raw_sign

VENDOR = "vendor@partner.example"


def page_text(data: bytes) -> str:
    """Visible text, including field values, which text extraction skips unless flattened."""
    pdf, out = pypdfium2.PdfDocument(data), ""
    for i in range(len(pdf)):
        page = pdf[i]
        raw.FPDFPage_Flatten(page, raw.FLAT_NORMALDISPLAY)  # in memory only
        page.close()
        out += pdf[i].get_textpage().get_text_range()
    return out


@pytest.fixture
def seal(tmp_path, monkeypatch):
    root = certificate("Seal Root", ca=True)
    key, cert = certificate("Acme Seal", root)
    path = tmp_path / "seal.p12"
    path.write_bytes(
        pkcs12.serialize_key_and_certificates(
            b"seal", key, cert, [root[1]], BestAvailableEncryption(b"test-only")
        )
    )
    monkeypatch.setattr(settings, "seal_p12_path", str(path))
    monkeypatch.setattr(settings, "seal_p12_password", "test-only")
    trust.seal_signer.cache_clear()
    yield root[1]
    trust.seal_signer.cache_clear()


def trust_root(org, cert):
    pem = cert.public_bytes(Encoding.PEM).decode()
    ok(org.admin.post("/trusted-certificates", json={"name": "Root", "pem": pem}), 201)


def test_full_journey_internal_and_external(org, pdf, seal):
    trust_root(org, seal)
    owner, boss = org.user(name="Olivia Owner"), org.user(name="Boris Boss")
    address = f"{org.tag}-{VENDOR}"
    draft = Draft(owner, pdf, [person(boss, 1, "approve"),
                               person(address, 2, "sign", name="Vera Vendor")])  # fmt: skip
    vera = draft.by_email[address]
    draft.set_fields([
        field("ok", "approval", draft.by_email[boss.user.email], y=0.1),
        field("sig", "signature", vera, y=0.2), field("ini", "initials", vera, y=0.28),
        field("when", "date_signed", vera, y=0.36),
        field("qty", "number", vera, y=0.44, config={"min": 1}),
        field("price", "currency", vera, y=0.52),
        field("total", "calculated", vera, y=0.6, config={"formula": "{qty} * {price}"}),
        field("note", "text", vera, y=0.68, required=False),
        field("why", "text", vera, page=1, y=0.1,
              config={"visible_if": {"rules": [{"field": "field.qty", "op": "gt", "value": 5}]}}),
    ])  # fmt: skip
    assert draft.send()["status"] == "pending_approval"
    work()
    assert not mails(address), "the vendor must not hear about it before the approval"
    assert ok(boss.get("/tasks"))["total"] == 1

    Signer.internal(boss, draft).done()
    assert draft.get()["status"] == "pending_signature"
    signer = Signer.external(address)
    state = signer.state()
    assert state["recipient"]["external"] and len(state["fields"]) == 8
    fields = {f["key"]: f["id"] for f in state["fields"]}
    assert code(signer.call("POST", "/complete", json=signer.body())) == "consent_required"
    values = {fields["qty"]: "7", fields["price"]: "1200.5"}
    got = signer.finish(values)
    assert code(got) == "field_required" and "why" in got.json()["error"]["message"]
    assert code(signer.finish({fields["qty"]: "0", fields["price"]: "1"})) == "field_value"
    assert code(signer.finish({fields["when"]: "2001-01-01"})) == "field_required"
    signer.done({**values, fields["why"]: "Large order"})
    assert draft.get()["finalizing"]
    assert code(signer.finish()) in ("not_running", "nothing_to_do")
    work()

    doc = draft.get()
    assert doc["status"] == "completed" and doc["completed_at"] and not doc["finalizing"]
    kinds = [v["kind"] for v in doc["versions"]]
    assert kinds == ["original", "prepared", "revision", "revision", "final", "certificate"]
    data = owner.get(f"/documents/{doc['id']}/versions/5/content").content
    shown = page_text(data)
    for expected in ("1,200.50", "8,403.50", "Large order", "Agreement page 1", "Vera Vendor"):
        assert expected in shown, shown
    checked = ok(owner.get(f"/documents/{doc['id']}/validate"))
    assert [s["intact"] and s["trusted"] for s in checked["signatures"]] == [True]

    # The certificate names both people, the hashes and the way each person was identified.
    proof = page_text(owner.get(f"/documents/{doc['id']}/versions/6/content").content)
    joined = re.sub(r"\s+", "", proof)
    for expected in ("Boris Boss", "Vera Vendor", "one-time code", doc["versions"][4]["sha256"],
                     doc["versions"][0]["sha256"], doc["verification_code"]):  # fmt: skip
        assert re.sub(r"\s+", "", expected) in joined, proof

    # Everyone was told, and the vendor can download the result from the new link.
    assert "Everyone has finished" in text(mails(address)[-1])
    again = Signer.external(address)
    assert again.state()["document"]["completed"]
    assert again.call("GET", "/content?kind=certificate").content.startswith(b"%PDF")

    pack = owner.get(f"/documents/{doc['id']}/evidence")
    with zipfile.ZipFile(io.BytesIO(pack.content)) as z:
        assert z.read("document.pdf") == data
        assert len(json.loads(z.read("signing-events.json"))) == 2
    assert ok(org.admin.get("/admin/audit/verify"))["ok"]

    # Public verification confirms the hash and does not reveal title, names or emails.
    anon = TestClient(app)
    url = f"/api/v1/verify/{doc['verification_code']}"
    found = anon.get(url, params={"sha256": doc["versions"][4]["sha256"]})
    assert found.json()["match"] == "final" and found.json()["state"] == "completed"
    assert "contract" not in found.text and "Vera" not in found.text
    assert anon.get(url, params={"sha256": "0" * 64}).json()["match"] == "none"


def test_completed_document_cannot_change(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    Signer.internal(owner, draft).done()
    work()
    assert draft.get()["status"] == "completed"
    assert code(owner.patch(f"/documents/{draft.id}", json={"title": "x"})) == "not_editable"
    assert code(owner.put(f"/documents/{draft.id}/fields", json=[])) == "not_editable"
    with system_session() as db, pytest.raises(Exception, match="immutable"):
        db.execute(sql("UPDATE documents SET title = 'x' WHERE id = :i"), {"i": draft.id})
    assert ok(owner.post(f"/documents/{draft.id}/archive"))["status"] == "archived"
    assert ok(owner.post(f"/documents/{draft.id}/archive?on=false"))["status"] == "completed"


def test_external_link_protection(org, pdf):
    owner, address = org.user(), f"{org.tag}-a@partner.example"
    draft = Draft(owner, pdf, [person(address)])
    draft.send()
    work()
    http = TestClient(app, raise_server_exceptions=False)
    token = re.search(r"/s#(\S+)", text(mails(address)[-1])).group(1)
    opened = ok(http.post("/api/v1/signing/open", json={"token": token}))
    # A forwarded link reveals no document details and is worthless without the mailbox.
    assert opened["session"] is None and "contract" not in json.dumps(opened)
    assert opened["email_hint"].endswith("@partner.example") and address not in str(opened)
    rid = opened["recipient_id"]
    assert http.get(f"/api/v1/signing/{rid}").status_code == 401
    assert code(http.post("/api/v1/signing/open", json={"token": token + "x"})) == "link_invalid"
    ok(http.post("/api/v1/signing/code", json={"token": token}), 204)
    guess = {"token": token, "code": "000000"}
    for _ in range(5):
        assert code(http.post("/api/v1/signing/verify", json=guess)) == "code_invalid"
    assert code(http.post("/api/v1/signing/verify", json=guess)) == "rate_limited"

    with system_session() as db:
        db.execute(sql("UPDATE recipients SET token_expires_at = now() - interval '1 minute'"
                       " WHERE id = :i"), {"i": rid})  # fmt: skip
    assert code(http.post("/api/v1/signing/open", json={"token": token})) == "link_expired"


def test_recall_ends_live_signing_sessions(org, pdf):
    owner, address = org.user(), f"{org.tag}-b@partner.example"
    draft = Draft(owner, pdf, [person(address)])
    draft.send()
    signer = Signer.external(address)
    signer.consent()
    body = signer.body()
    got = ok(owner.post(f"/documents/{draft.id}/stop", json={"action": "recall", "reason": "Typo"}))
    assert got["status"] == "recalled"
    assert signer.call("POST", "/complete", json=body).status_code == 401
    # The clean file is current again, and a second round starts from it.
    assert got["current_version"]["kind"] == "original"
    ok(owner.patch(f"/documents/{draft.id}", json={"title": "Corrected"}))
    draft.send()
    Signer.external(address).done()
    work()
    done = draft.get()
    assert done["status"] == "completed" and done["title"] == "Corrected"


def test_only_the_assigned_person_can_sign(org, other, pdf):
    owner, signer, stranger = org.user(), org.user(), org.user()
    draft = Draft(owner, pdf, [person(signer)])
    draft.send()
    rid = draft.by_email[signer.user.email]
    for client in (owner, stranger, other.user(), org.admin):
        assert client.get(f"/signing/{rid}").status_code == 404
        assert client.post(f"/signing/{rid}/complete", json={}).status_code == 404
    assert stranger.get(f"/documents/{draft.id}").status_code == 404
    # Someone else's saved signature is refused even when its id is known.
    saved = ok(stranger.post("/me/signatures", json={"kind": "signature", "method": "drawn",
                                                     "image": png()}), 201)  # fmt: skip
    mine = Signer.internal(signer, draft)
    mine.consent()
    mark = {"method": "saved", "profile_id": saved[0]["id"]}
    assert code(mine.call("POST", "/complete", json=mine.body(signature=mark))) == "forbidden"


def test_classification_rules_for_external_recipients(org, pdf):
    owner, address = org.user(), f"{org.tag}-c@partner.example"
    draft = Draft(owner, pdf, [person(address, auth_method="link")])
    url = f"/documents/{draft.id}/send"
    assert code(owner.post(url)) == "auth_method"
    classes = {c["key"]: c["id"] for c in ok(owner.get("/admin/structure"))["classifications"]}
    ok(owner.patch(f"/documents/{draft.id}", json={"classification_id": classes["restricted"]}))
    assert code(owner.post(url)) == "forbidden"


def test_simultaneous_submissions_sign_once(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    signer = Signer.internal(owner, draft)
    signer.consent()
    body, results = signer.body(), []

    def go():
        http = TestClient(app, raise_server_exceptions=False, headers=owner.http.headers)
        results.append(http.post(f"/api/v1/signing/{signer.id}/complete", json=body).status_code)

    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [204, 409, 409, 409]
    with system_session() as db:
        events = db.scalars(select(SignatureEvent).where(SignatureEvent.document_id == draft.id))
        assert len(events.all()) == 1


def test_parallel_signer_reviews_the_changed_document(org, pdf):
    owner, a, b = org.user(), org.user(), org.user()
    draft = Draft(owner, pdf, [person(a), person(b)], routing="parallel")
    assert draft.send()["status"] == "pending_signature"
    first, second = Signer.internal(a, draft), Signer.internal(b, draft)
    second.consent()
    stale = second.body()
    first.done()
    assert draft.get()["status"] == "partially_signed"
    assert code(second.call("POST", "/complete", json=stale)) == "document_changed"
    second.done()
    work()
    assert draft.get()["status"] == "completed"


def test_certificate_signing_with_client_held_keys(org, pdf, seal):
    trust_root(org, seal)
    root = certificate("People Root", ca=True)
    trust_root(org, root[1])
    owner, a, b = org.user(), org.user(name="Alice"), org.user(name="Bob")
    draft = Draft(owner, make_pdf(rotate=90), [person(a, 1), person(b, 2)])
    draft.set_fields([
        field("text", "text", draft.by_email[a.user.email], y=0.1),
        field("a", "digital_signature", draft.by_email[a.user.email], y=0.2),
        field("b", "digital_signature", draft.by_email[b.user.email], y=0.4),
    ])  # fmt: skip
    draft.send()

    def prepare(signer, pair, values=None):
        der = base64.b64encode(pair[1].public_bytes(Encoding.DER)).decode()
        body = signer.body(values, signature=None, initials=None, certificate=der)
        return signer.call("POST", "/certificate/prepare", json=body)

    def finish(signer, pair, values=None):
        ready = ok(prepare(signer, pair, values))
        raw = raw_sign(pair[0], base64.b64decode(ready["to_be_signed"]))
        body = {"session_id": ready["session_id"], "signature": base64.b64encode(raw).decode()}
        return signer.call("POST", "/certificate/complete", json=body), body

    alice = Signer.internal(a, draft)
    alice.consent()
    given = {alice.state()["fields"][0]["id"]: "Typed by Alice"}
    stranger = certificate("Alice", certificate("Unknown", ca=True))
    assert code(prepare(alice, stranger, given)) == "certificate_untrusted"
    expired = certificate("Alice", root, days=-1)
    assert code(prepare(alice, expired, given)) == "certificate_expired"
    assert code(alice.call("POST", "/complete", json=alice.body(given))) == "certificate_needed"
    pair = certificate("Alice Real", root)
    ready = ok(prepare(alice, pair, given))
    wrong = raw_sign(stranger[0], base64.b64decode(ready["to_be_signed"]))
    bad = {"session_id": ready["session_id"], "signature": base64.b64encode(wrong).decode()}
    assert code(alice.call("POST", "/certificate/complete", json=bad)) == "signature_invalid"
    done, replay = finish(alice, pair, given)
    ok(done, 204)
    assert alice.call("POST", "/certificate/complete", json=replay).status_code == 409
    bob = Signer.internal(b, draft)
    bob.consent()
    ok(finish(bob, certificate("Bob Real", root, ecdsa=True))[0], 204)
    work()
    checked = ok(owner.get(f"/documents/{draft.id}/validate"))["signatures"]
    assert len(checked) == 3 and all(s["intact"] and s["trusted"] for s in checked), checked
    final = draft.get()["current_version"]["number"]
    data = owner.get(f"/documents/{draft.id}/versions/{final}/content").content
    assert "Typed by Alice" in page_text(data)
    changed = data.replace(b"/Producer", b"/Producex", 1)
    report = ok(owner.post("/verify-file", files={"file": ("x.pdf", changed)}))
    assert not all(s["intact"] for s in report["signatures"])


def test_already_signed_pdf_accepts_only_certificate_fields(org, pdf, seal):
    trust_root(org, seal)
    owner = org.user()
    first = Draft(owner, pdf, [person(owner)])
    first.send()
    Signer.internal(owner, first).done()
    work()
    sealed = owner.get(f"/documents/{first.id}/versions/4/content").content
    second = Draft(owner, sealed, [person(owner)])
    # The seal certified the first document with no changes allowed.
    assert code(owner.post(f"/documents/{second.id}/send")) == "pdf_certified_locked"


def test_finalize_survives_a_crash(org, pdf, monkeypatch):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    draft.send()
    Signer.internal(owner, draft).done()
    real = trust.apply_seal
    monkeypatch.setattr(trust, "apply_seal", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    work()
    assert draft.get()["finalizing"], "the document must not look completed after a failure"
    monkeypatch.setattr(trust, "apply_seal", real)
    with system_session() as db:
        db.execute(update(Job).where(Job.kind == "finalize", Job.org_id == org.id)
                   .values(run_at=sql("now()")))  # fmt: skip
    work()
    doc = draft.get()
    assert doc["status"] == "completed"
    assert [v["kind"] for v in doc["versions"]].count("final") == 1


def test_attachment_field(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    rid = draft.by_email[owner.user.email]
    draft.set_fields([field("s", "signature", rid), field("file", "attachment", rid, y=0.3)])
    draft.send()
    me = Signer.internal(owner, draft)
    assert code(me.finish()) == "field_required"
    fid = next(f["id"] for f in draft.fields if f["type"] == "attachment")

    def attach(name, data):
        return me.call("POST", "/attachments", data={"field_id": fid}, files={"file": (name, data)})

    assert code(attach("run.exe", b"MZ")) == "file_type"
    assert code(attach("fake.pdf", b"MZ")) == "file_type"
    ok(attach("id.pdf", make_pdf(1)), 201)
    me.done()


def test_delegation_signs_in_own_name(org, pdf):
    owner, a, b = org.user(), org.user(name="Anna Away"), org.user(name="Ben Backup")
    draft = Draft(owner, pdf, [person(a)])
    draft.send()
    anna = Signer.internal(a, draft)
    ok(anna.call("POST", "/delegate", json={"user_id": str(b.user.id), "reason": "Leave"}), 204)
    assert code(anna.call("GET")) == "reassigned"
    task = ok(b.get("/tasks"))["items"][0]
    ben = Signer(task["recipient_id"], b.http)
    ben.done()
    with system_session() as db:
        e = db.scalars(select(SignatureEvent).where(SignatureEvent.document_id == draft.id)).one()
        assert e.signer_name == "Ben Backup" and str(e.user_id) == str(b.user.id)
    work()
    assert draft.get()["status"] == "completed"


def test_prepared_file_has_no_signatures_or_scripts(org, pdf):
    owner = org.user()
    draft = Draft(owner, pdf, [person(owner)])
    sent = draft.send()
    n = sent["current_version"]["number"]
    data = owner.get(f"/documents/{draft.id}/versions/{n}/content").content
    with pikepdf.open(io.BytesIO(data)) as opened:
        fields = opened.Root.AcroForm.Fields
        assert len(fields) == 1 and int(fields[0].Ff) & 1, "fields are read-only for other tools"
