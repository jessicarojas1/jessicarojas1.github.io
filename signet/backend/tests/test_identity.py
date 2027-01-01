"""Two-step sign-in, directory provisioning (SCIM), metrics and the reach of API credentials."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.core.config import settings
from app.core.crypto import open_bytes
from app.core.db import system_session
from app.main import app
from app.models import AuditEvent, GroupMember, Job, Recurrence, User
from app.services import jobs, mfa
from app.services.bootstrap import create_organization
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import PASSWORD

LOGIN = "/api/v1/auth/login"
ENT = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"


def app_code(user_id, offset: int = 0) -> str:
    """What the person's phone shows. ``offset`` is a number of 30-second steps."""
    with system_session() as db:
        secret = open_bytes(db.get_one(User, user_id).totp_secret, f"totp:{user_id}")
    now = int(datetime.now(UTC).timestamp()) // 30 + offset
    return TOTP(secret, 6, SHA1(), 30).generate(now * 30).decode()


def forget_steps(user_id) -> None:
    """As if time had passed, because a code works only once."""
    with system_session() as db:
        db.get_one(User, user_id).totp_step = 0


def enroll(client) -> list[str]:
    got = client.post("/me/mfa/setup", json={"password": PASSWORD})
    assert got.status_code == 200, got.text
    assert got.json()["qr"].startswith("data:image/png;base64,")
    got = client.post("/me/mfa/enable", json={"code": app_code(client.user.id)})
    assert got.status_code == 200, got.text
    forget_steps(client.user.id)
    return got.json()["recovery_codes"]


def first_step(user, password=PASSWORD):
    http = TestClient(app, raise_server_exceptions=False)
    return http, http.post(LOGIN, json={"email": user.email, "password": password})


def second_step(user, code):
    http, got = first_step(user)
    assert got.status_code == 200, got.text
    return http.post("/api/v1/auth/mfa", json={"token": got.json()["mfa_token"], "code": code})


# ------------------------------------------------------------------ two-step sign-in


def test_code_generator_matches_the_published_test_vector():
    user = User(id=uuid.uuid4(), email="a@example.com", totp_step=0, recovery_codes=[])
    mfa.begin(user, "Signet")
    assert len(open_bytes(user.totp_secret, f"totp:{user.id}")) == 20
    # RFC 6238, appendix B, SHA-1, at 59 seconds: 94287082. Six digits keep the end.
    assert TOTP(b"12345678901234567890", 6, SHA1(), 30).generate(59) == b"287082"


def test_password_alone_is_not_enough_once_two_step_is_on(org):
    who = org.user()
    enroll(who)
    http, got = first_step(who.user)
    body = got.json()
    assert body["access_token"] is None and body["mfa_token"]
    assert "set-cookie" not in got.headers
    bearer = {"Authorization": f"Bearer {body['mfa_token']}"}
    assert http.get("/api/v1/me", headers=bearer).status_code == 401
    assert second_step(who.user, "000000").status_code == 401
    done = second_step(who.user, app_code(who.user.id))
    assert done.status_code == 200 and done.json()["access_token"]


def test_a_code_works_only_once(org):
    who = org.user()
    enroll(who)
    code = app_code(who.user.id)
    assert second_step(who.user, code).status_code == 200
    assert second_step(who.user, code).status_code == 401


def test_codes_far_from_now_are_refused(org):
    who = org.user()
    enroll(who)
    assert second_step(who.user, app_code(who.user.id, 3)).status_code == 401
    assert second_step(who.user, app_code(who.user.id, -3)).status_code == 401


def test_wrong_codes_lock_the_account_even_between_correct_passwords(org):
    who = org.user()
    enroll(who)
    for _ in range(settings.login_max_failures):
        assert second_step(who.user, "000000").status_code == 401
    http, got = first_step(who.user)
    assert got.status_code == 401  # locked


def test_recovery_code_works_once_and_tells_the_person(org):
    who = org.user()
    codes = enroll(who)
    assert len(set(codes)) == 10
    assert second_step(who.user, codes[0].lower()).status_code == 200
    assert second_step(who.user, codes[0]).status_code == 401
    assert who.get("/me").json()["mfa"]["recovery_codes_left"] == 9
    with system_session() as db:
        user = db.get_one(User, who.user.id)
        assert codes[1] not in str(user.recovery_codes)


def test_second_step_dies_with_the_password(org):
    who = org.user()
    enroll(who)
    http, got = first_step(who.user)
    with system_session() as db:
        db.get_one(User, who.user.id).password_hash = None
    body = {"token": got.json()["mfa_token"], "code": app_code(who.user.id)}
    assert http.post("/api/v1/auth/mfa", json=body).status_code == 401


def test_changing_the_second_factor_needs_the_password(org):
    who = org.user()
    assert who.post("/me/mfa/setup", json={"password": "wrong"}).status_code == 422
    enroll(who)
    assert who.post("/me/mfa/setup", json={"password": PASSWORD}).status_code == 409
    body = {"password": "wrong", "code": app_code(who.user.id)}
    assert who.post("/me/mfa/disable", json=body).status_code == 422
    assert who.post("/me/mfa/disable", json={"password": PASSWORD, "code": "000000"}
                    ).status_code == 422  # fmt: skip
    body["password"] = PASSWORD
    assert who.post("/me/mfa/disable", json=body).status_code == 204
    assert first_step(who.user)[1].json()["access_token"]


def test_enabling_ends_other_sessions(org):
    who = org.user()
    other = first_step(who.user)[1].json()["access_token"]
    enroll(who)
    http = TestClient(app, headers={"Authorization": f"Bearer {other}"})
    assert http.get("/api/v1/me").status_code == 401
    assert who.get("/me").status_code == 200


def test_new_organizations_require_two_step_sign_in():
    with system_session() as db:
        new, _ = create_organization(db, "New", f"{uuid.uuid4().hex}@example.com", "N", None)
        assert new.settings["require_mfa"] is True


def test_policy_blocks_everything_until_two_step_is_set_up(org):
    who = org.user()
    assert org.admin.patch("/admin/policy", json={"require_mfa": True}).status_code == 200
    got = who.get("/documents")
    assert got.status_code == 403 and got.json()["error"]["code"] == "mfa_setup_required"
    assert who.get("/me/signatures").status_code == 403
    assert who.get("/me").json()["mfa"]["setup_required"]
    enroll(who)
    assert who.get("/documents").status_code == 200
    body = {"password": PASSWORD, "code": app_code(who.user.id)}
    assert who.post("/me/mfa/disable", json=body).status_code == 409


def test_administrator_resets_a_lost_second_factor_within_limits(org):
    who, peer = org.user(), org.user()
    enroll(who)
    assert peer.delete(f"/admin/users/{who.user.id}/mfa").status_code == 403
    security = org.user("security_administrator")
    enroll(org.admin)
    assert security.delete(f"/admin/users/{org.admin.user.id}/mfa").status_code == 403
    assert org.admin.delete(f"/admin/users/{org.admin.user.id}/mfa").status_code == 409
    assert org.admin.delete(f"/admin/users/{who.user.id}/mfa").status_code == 204
    assert who.get("/me").status_code == 401  # signed out
    assert first_step(who.user)[1].json()["access_token"]


# ------------------------------------------------------------------ SCIM


class Scim:
    def __init__(self, org, scopes=("scim:manage",), role="security_administrator"):
        service = org.user(role, name="Directory")
        with system_session() as db:
            db.get_one(User, service.user.id).kind = "service"
        body = {"name": "SCIM", "user_id": str(service.user.id), "scopes": list(scopes)}
        got = org.admin.post("/admin/api-credentials", json=body)
        assert got.status_code == 201, got.text
        self.id = got.json()["id"]
        self.http = TestClient(app, raise_server_exceptions=False, headers={
            "Authorization": f"Bearer {got.json()['token']}",
            "Content-Type": "application/scim+json"})  # fmt: skip

    def __call__(self, method, path, body=None, expect=200):
        got = self.http.request(method, f"/api/v1/scim/v2{path}", json=body)
        assert got.status_code == expect, got.text
        if got.content:
            assert got.headers["content-type"].startswith("application/scim+json")
        return got.json() if got.content else None


@pytest.fixture
def scim(org):
    return Scim(org)


def person(**more):
    tag = uuid.uuid4().hex[:8]
    return {"userName": f"{tag}@example.com", "externalId": tag, "active": True,
            "name": {"givenName": "Lee", "familyName": "Ng"}, **more}  # fmt: skip


def patch(*ops):
    return {"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [dict(zip(("op", "path", "value"), o, strict=False)) for o in ops]}  # fmt: skip


def test_directory_creates_finds_and_updates_a_person(org, scim):
    boss = scim("POST", "/Users", person(displayName="Bo Boss"), 201)
    new = person(title="Buyer", **{ENT: {"department": "Purchasing", "employeeNumber": "7",
                                         "manager": {"value": boss["id"]}}})  # fmt: skip
    got = scim("POST", "/Users", new, 201)
    assert got["displayName"] == "Lee Ng" and got[ENT]["manager"]["value"] == boss["id"]
    assert scim("POST", "/Users", new, 409)["scimType"] == "uniqueness"
    found = scim("GET", f'/Users?filter=userName eq "{new["userName"].upper()}"')
    assert [r["id"] for r in found["Resources"]] == [got["id"]]
    got = scim("PATCH", f"/Users/{got['id']}", patch(
        ("Replace", "title", "Lead"), ("Add", f"{ENT}:department", "Finance"),
        ("Replace", "name.familyName", "Ngo"), ("Remove", f"{ENT}:manager"),
        ("Replace", 'phoneNumbers[type eq "work"].value', "1")))  # fmt: skip
    assert got["title"] == "Lead" and got[ENT] == {"employeeNumber": "7", "department": "Finance"}
    got = scim("PUT", f"/Users/{got['id']}", person(userName=new["userName"]))
    assert "title" not in got and ENT in got["schemas"] and got[ENT] == {}
    with system_session() as db:
        user = db.get_one(User, uuid.UUID(got["id"]))
        assert user.password_hash is None and [r.key for r in user.roles] == ["signer"]


def test_deactivation_ends_the_session_at_once(org, scim):
    who = org.user()
    assert who.get("/me").status_code == 200
    got = scim("PATCH", f"/Users/{who.user.id}", patch(("Replace", "active", "False")))
    assert got["active"] is False
    assert who.get("/me").status_code == 401
    got = scim("PATCH", f"/Users/{who.user.id}", patch(("replace", None, {"active": True})))
    assert got["active"] is True


def test_deleted_people_lose_all_access_and_return_without_it(org, scim):
    who = org.user("document_manager")
    enroll(who)
    scim("DELETE", f"/Users/{who.user.id}", expect=204)
    scim("GET", f"/Users/{who.user.id}", expect=404)
    scim("DELETE", f"/Users/{who.user.id}", expect=404)
    back = scim("POST", "/Users", person(userName=who.user.email), 201)
    assert back["id"] == str(who.user.id)
    with system_session() as db:
        user = db.get_one(User, who.user.id)
        assert [r.key for r in user.roles] == ["signer"]
        assert user.password_hash is None and user.totp_secret is None


def test_provisioning_cannot_touch_super_administrators_or_other_organizations(org, other, scim):
    admin = f"/Users/{org.admin.user.id}"
    for body in (patch(("replace", "active", False)), patch(("replace", "userName", "x@y.com"))):
        scim("PATCH", admin, body, 403)
    scim("DELETE", admin, expect=403)
    stranger = f"/Users/{other.admin.user.id}"
    scim("GET", stranger, expect=404)
    scim("PATCH", stranger, patch(("replace", "active", False)), 404)
    emails = [u["userName"] for u in scim("GET", "/Users")["Resources"]]
    assert other.admin.user.email not in emails and org.admin.user.email in emails
    scim("POST", "/Users", person(userName=other.admin.user.email), 409)


def test_provisioning_cannot_redirect_an_administrators_account(org, scim):
    rename = patch(("replace", "userName", f"{uuid.uuid4().hex}@example.com"))
    for role in ("security_administrator", "system_administrator", "auditor"):
        path = f"/Users/{org.user(role).user.id}"
        assert scim("PATCH", path, patch(("replace", "title", "Lead")))["title"] == "Lead"
        scim("PATCH", path, rename, 403)
    colleague = org.user("standard_user").user.id
    assert scim("PATCH", f"/Users/{colleague}", rename)["id"] == str(colleague)


def test_groups_follow_the_directory(org, scim):
    a, b = (scim("POST", "/Users", person(), 201)["id"] for _ in range(2))
    made = scim("POST", "/Groups", {"displayName": "Buyers", "members": [{"value": a}]}, 201)
    path = f"/Groups/{made['id']}"
    got = scim("PATCH", path, patch(("Add", "members", [{"value": b}])))
    assert {m["value"] for m in got["members"]} == {a, b}
    got = scim("PATCH", path, patch(("Remove", f'members[value eq "{a}"]')))
    assert [m["value"] for m in got["members"]] == [b]
    scim("PATCH", path, patch(("Add", "members", [{"value": str(uuid.uuid4())}])), 400)
    assert "members" not in scim("GET", path + "?excludedAttributes=members")
    assert scim("GET", '/Groups?filter=displayName eq "buyers"')["totalResults"] == 1
    scim("POST", "/Groups", {"displayName": "Buyers"}, 409)
    assert scim("PATCH", path, patch(("replace", None, {"displayName": "Team"})))[
        "displayName"] == "Team"  # fmt: skip
    scim("DELETE", path, expect=204)
    scim("GET", path, expect=404)


def test_local_groups_are_out_of_reach(org, scim):
    got = org.admin.post("/admin/groups", json={"name": "Board", "member_ids": []})
    scim("GET", f"/Groups/{got.json()['id']}", expect=404)
    scim("POST", "/Groups", {"displayName": "Board"}, 409)


def test_provisioning_cannot_make_a_super_administrator(org, scim):
    who = scim("POST", "/Users", person(), 201)["id"]
    group = scim("POST", "/Groups", {"displayName": "Root"}, 201)["id"]
    roles = {r["key"]: r["id"] for r in org.admin.get("/admin/roles").json()}
    body = {"name": "Root", "role_id": roles["super_administrator"], "member_ids": []}
    assert org.admin.put(f"/admin/groups/{group}", json=body).status_code == 200
    scim("PATCH", f"/Groups/{group}", patch(("add", "members", [{"value": who}])), 403)
    with system_session() as db:
        found = select(GroupMember).where(GroupMember.group_id == uuid.UUID(group))
        assert db.scalars(found).all() == []


def test_scim_needs_its_scope_and_an_api_credential(org):
    assert org.admin.get("/scim/v2/Users").status_code == 403
    Scim(org, scopes=["documents:read"])("GET", "/Users", expect=403)
    weak = org.user("standard_user")
    with system_session() as db:
        db.get_one(User, weak.user.id).kind = "service"
    body = {"name": "weak", "user_id": str(weak.user.id), "scopes": ["scim:manage"]}
    token = org.admin.post("/admin/api-credentials", json=body).json()["token"]
    got = TestClient(app).get("/api/v1/scim/v2/Users", headers={"Authorization": f"Bearer {token}"})
    assert got.status_code == 403
    assert got.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]


@pytest.mark.parametrize("body", [
    {}, {"userName": "not an email"}, person(active="perhaps"), person(title=["x"]),
    person(**{ENT: {"manager": {"value": "nobody"}}}),
])  # fmt: skip
def test_bad_people_are_refused(scim, body):
    got = scim.http.post("/api/v1/scim/v2/Users", json=body)
    assert got.status_code in (400, 404), got.text


def test_bad_filters_and_operations_are_refused(scim):
    for query in ('userName co "a"', 'password eq "a"', 'userName eq "a" or 1 eq 1'):
        assert scim("GET", f"/Users?filter={query}", expect=400)["scimType"] == "invalidFilter"
    who = scim("POST", "/Users", person(), 201)["id"]
    for body in ({}, {"Operations": []}, {"Operations": ["x"]}, patch(("move", "title", "x")),
                 patch(("remove", "userName")), patch(("remove", None))):  # fmt: skip
        scim("PATCH", f"/Users/{who}", body, 400)


def test_hostile_provisioning_input_is_refused_not_an_error(scim):
    assert scim("GET", "/Users?startIndex=" + "9" * 30)["Resources"] == []
    scim("GET", '/Users?filter=userName eq "a%5Cu0000"', expect=400)
    scim("POST", "/Users", person(userName="a\x00@example.com"), 400)
    scim("POST", "/Groups", {"displayName": "a\x00"}, 400)


def test_discovery(scim):
    assert scim("GET", "/ServiceProviderConfig")["patch"]["supported"]
    assert scim("GET", "/ResourceTypes")["totalResults"] == 2
    assert scim("GET", "/Schemas")["totalResults"] == 3


# ------------------------------------------------------------------ metrics


def test_metrics_need_the_token_and_name_nobody(org, monkeypatch):
    http = TestClient(app)
    assert http.get("/metrics").status_code == 404
    monkeypatch.setattr(settings, "metrics_token", "m" * 32)
    assert http.get("/metrics").status_code == 404
    org.admin.get(f"/admin/users/{org.admin.user.id}/access")
    http.request("INVENTED", "/api/v1/me")
    got = http.get("/metrics", headers={"Authorization": "Bearer " + "m" * 32})
    assert got.status_code == 200
    assert 'signet_jobs{status="dead"}' in got.text and "signet_open_tasks" in got.text
    assert 'route="/api/v1/admin/users/{user_id}/access"' in got.text
    assert "INVENTED" not in got.text and 'method="other"' in got.text
    assert str(org.admin.user.id) not in got.text and org.admin.user.email not in got.text


# ------------------------------------------------------------------ API credentials


def test_revoking_a_credential_stops_its_schedules(org):
    scim = Scim(org)
    with system_session() as db:
        from app.models import Template

        template = Template(org_id=org.id, name="T", owner_id=org.admin.user.id)
        db.add(template)
        db.flush()
        rows = [Recurrence(org_id=org.id, name=n, template_id=template.id, cron="0 8 * * *",
                           created_by=org.admin.user.id, timezone="UTC", credential_id=c,
                           next_run_at=datetime.now(UTC) - timedelta(minutes=1))
                for n, c in (("api", uuid.UUID(scim.id)), ("person", None))]  # fmt: skip
        db.add_all(rows)
        db.flush()
        mine, theirs = (r.id for r in rows)
    assert org.admin.delete(f"/admin/api-credentials/{scim.id}").status_code == 204
    with system_session() as db:
        assert not db.get_one(Recurrence, mine).active
        assert db.get_one(Recurrence, theirs).active
        event = db.scalars(select(AuditEvent).where(
            AuditEvent.org_id == org.id, AuditEvent.action == "api_credential.revoked")).one()  # fmt: skip
        assert event.data["stopped_schedules"] == [str(mine)]
        # A job that was queued before the revocation has to notice it too.
        row = db.get_one(Recurrence, mine)
        row.active = True
        job = Job(org_id=org.id, kind="recurrence", payload={"recurrence_id": str(mine)})
        db.add(job)
        db.flush()
        jobs.load_handlers()
        jobs.HANDLERS["recurrence"](db, job)
        assert "revoked" in row.last_error


def test_verifying_files_needs_a_scope(org, pdf):
    files = {"file": ("a.pdf", pdf, "application/pdf")}
    for scopes, expect in ((["scim:manage"], 403), (["documents:read"], 200)):
        scim = Scim(org, scopes=scopes)
        del scim.http.headers["content-type"]
        assert scim.http.post("/api/v1/verify-file", files=files).status_code == expect
