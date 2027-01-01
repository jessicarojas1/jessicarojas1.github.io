"""Consent wording, withdrawal, document rules, limits on signer data and access requests."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from app.core.db import engine, system_session
from app.models import (
    AuditEvent,
    AuthSession,
    Disclosure,
    Organization,
    SignatureEvent,
    SignatureProfile,
)
from app.services import audit, legal
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from tests.flow import Draft, Signer, code, mails, ok, person, work
from tests.test_platform import bulk, template

URL = "/admin/legal"


def events(org, action):
    with system_session() as db:
        query = select(AuditEvent).where(AuditEvent.org_id == org.id, AuditEvent.action == action)
        rows = list(db.scalars(query.order_by(AuditEvent.seq)))
        db.expunge_all()
        return rows


def guest(org, pdf, **patch):
    owner = org.user(name="Olivia Owner")
    address = f"{org.tag}-guest@partner.example"
    draft = Draft(owner, pdf, [person(address, name="Gus Guest")], **patch)
    draft.send()
    return owner, draft, Signer.external(address), address


def test_only_compliance_may_change_legal_settings(org, other):
    for role in ("standard_user", "system_administrator", "security_administrator", "auditor"):
        who = org.user(role)
        assert who.get(URL).status_code == 403
        assert who.patch(URL, json={"ip": "none"}).status_code == 403
        assert who.get(f"{URL}/texts").status_code == 403
        assert who.post(f"{URL}/review", json={"version": "x", "reviewer": "Me"}).status_code == 403
        body = {"email": org.admin_user.email, "reason": "curious"}
        assert who.post(f"{URL}/person", json=body).status_code == 403
    boss = org.user("compliance_administrator")
    assert ok(boss.patch(URL, json={"contact": "legal@acme.example"}))["contact"]
    assert ok(other.admin.get(URL))["contact"] == ""
    [event] = events(org, "legal.updated")
    assert event.data["after"] == {"contact": "legal@acme.example"}


def test_the_accepted_wording_is_kept(org, pdf):
    ok(org.admin.patch(URL, json={
        "contact": "legal@acme.example", "privacy_notice": legal.DRAFT_PRIVACY}))  # fmt: skip
    _, _, signer, _ = guest(org, pdf)
    state = signer.state()
    assert "Acme asks you" in state["consent"]["text"]
    assert "legal@acme.example" in state["consent"]["text"] and "{" not in state["consent"]["text"]
    assert "Your name and email address" in state["privacy"] and "{" not in state["privacy"]
    signer.done()
    ok(org.admin.patch(URL, json={"consent_text": "A completely different wording for {contact}, "
                                                  "used from now on."}))  # fmt: skip
    with system_session() as db:
        event = db.scalars(select(SignatureEvent).where(SignatureEvent.org_id == org.id)).one()
        mine = select(Disclosure).where(Disclosure.org_id == org.id)
        kept = db.scalars(mine.where(Disclosure.sha256 == event.consent_hash)).one()
        assert kept.text == state["consent"]["text"]
    [agreed] = events(org, "signer.consented")
    assert agreed.data["privacy_sha256"] == legal.fingerprint(state["privacy"])
    assert {t["kind"] for t in ok(org.admin.get(f"{URL}/texts"))} == {"consent", "privacy"}


def test_kept_texts_cannot_be_changed(org):
    ok(org.admin.patch(URL, json={"contact": "Legal"}))
    for statement in ("UPDATE disclosures SET text = 'x'", "DELETE FROM disclosures"):
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as c:
            c.execute(text("SELECT set_config('app.system', 'on', true)"))
            c.execute(text(statement))


def test_names_are_not_treated_as_placeholders(org):
    with system_session() as db:
        row = db.get_one(Organization, org.id)
        row.name = "{contact} Ltd"
        assert legal.consent_text(row).startswith("{contact} Ltd asks")


def test_consent_can_be_withdrawn_before_signing(org, pdf):
    owner, draft, signer, address = guest(org, pdf)
    ask = {"kind": "withdraw_consent", "note": "I prefer paper"}
    assert code(signer.call("POST", "/legal-request", json=ask)) == "no_consent"
    signer.consent()
    ok(signer.call("POST", "/legal-request", json=ask), 204)
    assert not signer.state()["consent"]["given"]
    got = signer.call("POST", "/complete", json=signer.body())
    assert code(got) == "consent_required"
    work()
    assert any("withdrew their consent" in str(m) for m in mails(owner.user.email))
    assert events(org, "signer.consent_withdrawn")[0].actor_label == address
    signer.done()
    work()
    assert draft.get()["status"] == "completed"
    assert code(signer.call("POST", "/legal-request", json=ask)) == "not_running"


def test_paper_copy_can_be_requested_at_any_time_but_not_endlessly(org, pdf):
    owner, _, signer, _ = guest(org, pdf)
    ask = {"kind": "paper_copy", "note": "Main Street 1"}
    ok(signer.call("POST", "/legal-request", json=ask), 204)
    signer.done()
    work()
    ok(signer.call("POST", "/legal-request", json=ask), 204)
    work()
    assert sum("asks for a paper copy" in str(m) for m in mails(owner.user.email)) == 2
    codes = [signer.call("POST", "/legal-request", json=ask).status_code for _ in range(4)]
    assert codes == [204, 204, 204, 429]


def test_warned_documents_need_a_confirmation(org, pdf):
    owner, friend = org.user(), org.user()
    draft = Draft(owner, pdf, [person(friend)], title="Last  Will of Uma")
    got = owner.post(f"/documents/{draft.id}/send", json={})
    assert code(got) == "legal_warning"
    assert got.json()["error"]["details"][0]["name"] == "Wills and trusts"
    assert draft.get()["status"] in ("draft", "preparing") and not draft.get().get("sent_at")
    draft.send(confirm_legal=True)
    [event] = events(org, "document.legal_warning")
    assert event.data == {"rules": ["Wills and trusts"], "confirmed": True}


def test_blocked_documents_cannot_be_sent_in_any_way(org, pdf):
    rule = {"name": "Secret", "action": "block", "words": ["nda"], "note": "Use paper."}
    ok(org.admin.patch(URL, json={"rules": [rule]}))
    owner = org.user("document_manager")
    friend = org.user()
    draft = Draft(owner, pdf, [person(friend)], doc_type="NDA")
    got = owner.post(f"/documents/{draft.id}/send", json={"confirm_legal": True})
    assert code(got) == "legal_blocked" and "Use paper." in got.json()["error"]["message"]
    free = Draft(owner, pdf, [person(friend)], title="Agenda of Monday")  # only whole words count
    assert free.send()["status"] != "draft"


def test_bulk_sending_records_warnings_and_respects_blocks(org, pdf):
    rule = {"name": "Offers", "action": "warn", "words": ["special offer"], "note": ""}
    ok(org.admin.patch(URL, json={"rules": [rule]}))
    owner, lawyer = org.user("document_manager"), org.user().user.email
    tid = template(org, owner, pdf)
    head = "title,vendor_name,vendor_email,legal_team_name,legal_team_email,field:City"
    rows = [head, f"Special offer,Ann,{org.tag}-1@partner.example,L,{lawyer},Rome"]
    first = ok(bulk(owner, tid, rows), 201)
    work()
    assert ok(owner.get(f"/batches/{first['id']}"))["rows"][0]["status"] == "sent"
    assert events(org, "document.legal_warning")[0].data["confirmed"] is False

    ok(org.admin.patch(URL, json={"rules": [{**rule, "action": "block"}]}))
    second = ok(bulk(owner, tid, rows), 201)
    work()
    row = ok(owner.get(f"/batches/{second['id']}"))["rows"][0]
    assert row["status"] == "failed" and "Offers" in json.dumps(row)


def test_using_a_template_asks_too(org, pdf):
    rule = {"name": "Offers", "action": "warn", "words": ["special offer"], "note": ""}
    ok(org.admin.patch(URL, json={"rules": [rule]}))
    owner, other = org.user(), org.user().user.email
    tid = template(org, owner, pdf)
    roles = [r["key"] for r in ok(owner.get(f"/templates/{tid}"))["published"]["roles"]]
    people = {k: {"name": "Ann", "email": e}
              for k, e in zip(roles, (other, owner.user.email), strict=True)}  # fmt: skip
    body = {"title": "Special offer", "people": people, "values": {"City": "Rome"}, "send": True}
    assert code(owner.post(f"/templates/{tid}/use", json=body)) == "legal_warning"
    assert ok(owner.get("/documents"))["total"] == 0, "nothing may remain of the refused attempt"
    ok(owner.post(f"/templates/{tid}/use", json={**body, "confirm_legal": True}), 201)


@pytest.mark.parametrize(("ip", "short"), [
    ("203.0.113.77", "203.0.113.0/24"), ("2001:db8:abcd:12::1", "2001:db8:abcd::/48"),
    ("::ffff:203.0.113.77", "203.0.113.0/24"), ("unknown", None), (None, None),
])  # fmt: skip
def test_shortened_addresses(ip, short):
    assert legal.shorten(ip) == short


def test_signer_data_is_limited_before_it_is_stored(org, pdf):
    ok(org.admin.patch(URL, json={"ip": "none", "device": False}))
    start = datetime.now(UTC)
    owner, draft, signer, _ = guest(org, pdf)
    signer.done()
    work()
    assert draft.get()["status"] == "completed"
    with system_session() as db:
        signed = db.scalars(select(SignatureEvent).where(SignatureEvent.org_id == org.id)).one()
        assert signed.ip is None and signed.user_agent is None
        seen = db.scalars(select(AuditEvent).where(AuditEvent.org_id == org.id,
                                                   AuditEvent.occurred_at > start)).all()  # fmt: skip
        assert len(seen) > 5 and not any(e.ip for e in seen)
        session = db.scalars(select(AuthSession).where(AuthSession.user_id == owner.user.id)).one()
        assert session.ip is None and session.user_agent is None
        assert audit.verify(db, org.id)["ok"]


def test_null_restores_the_defaults(org):
    ok(org.admin.patch(URL, json={"ip": "none", "device": False, "contact": "x"}))
    got = ok(org.admin.patch(URL, json={"ip": None, "device": None, "contact": None}))
    assert (got["ip"], got["device"], got["contact"]) == ("full", True, "")


def test_ended_sessions_are_deleted_after_the_chosen_time(org, other):
    ok(org.admin.patch(URL, json={"session_days": 30}))
    ok(other.admin.patch(URL, json={"session_days": None}))
    gone, theirs = org.user(), other.user()
    now = datetime.now(UTC)
    with system_session() as db:
        for who in (gone, theirs):
            row = db.scalars(select(AuthSession).where(AuthSession.user_id == who.user.id)).one()
            row.expires_at = now - timedelta(days=31)
        db.flush()
        legal.purge_sessions(db, now)
        left = set(db.scalars(select(AuthSession.user_id)))
    assert gone.user.id not in left
    assert {theirs.user.id, org.admin_user.id} <= left


def test_review_belongs_to_the_texts_that_were_reviewed(org):
    version = ok(org.admin.get(URL))["version"]
    body = {"version": version, "reviewer": "Lee Lawyer", "note": "For the US"}
    assert ok(org.admin.post(f"{URL}/review", json=body))["review"]["current"]
    changed = ok(org.admin.patch(URL, json={"contact": "New contact"}))
    assert not changed["review"]["current"]
    assert code(org.admin.post(f"{URL}/review", json=body)) == "texts_changed"


def test_rules_are_validated_and_can_be_reset(org):
    bad = {"name": "X", "action": "warn", "words": ["a"], "note": ""}
    assert org.admin.patch(URL, json={"rules": [bad]}).status_code == 422
    assert ok(org.admin.patch(URL, json={"rules": []}))["rules"] == []
    assert len(ok(org.admin.patch(URL, json={"rules": None}))["rules"]) == len(legal.DEFAULT_RULES)


def test_data_about_a_person_stays_inside_the_organization(org, other, pdf):
    _, draft, signer, address = guest(org, pdf)
    signer.done()
    work()
    ask = {"email": f" {address.upper()} ", "reason": "Request 7"}
    got = ok(org.admin.post(f"{URL}/person", json=ask))
    assert [d["document_id"] for d in got["taken_part_in"]] == [draft.id]
    assert got["signatures_and_decisions"][0]["name"] == "Gus Guest"
    assert got["activity"] and got["account"] is None and not got["incomplete"]
    assert "values" not in json.dumps(got["taken_part_in"])
    [event] = events(org, "privacy.person_exported")
    assert event.data["reason"] == "Request 7" and event.data["email"] == address
    empty = ok(other.admin.post(f"{URL}/person", json=ask))
    assert not (empty["taken_part_in"] or empty["activity"] or empty["signatures_and_decisions"])
    mine = ok(org.admin.post(f"{URL}/person", json={
        "email": org.admin_user.email, "reason": "Own data"}))  # fmt: skip
    assert mine["account"] and mine["sign_in_sessions"]
    with system_session() as db:
        assert (
            db.scalar(select(SignatureProfile.id).where(SignatureProfile.org_id == org.id)) is None
        )
