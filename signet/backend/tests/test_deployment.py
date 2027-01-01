"""Passkeys, the self-check, and what a hosting service such as Render needs."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading

import cbor2
import pytest
from app.api.deps import client_ip
from app.core.config import Settings, settings
from app.core.db import system_session
from app.main import app
from app.models import AuditEvent, AuthSession, Job, Passkey, User
from app.services import jobs, selfcheck, storage
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.requests import Request
from tests.conftest import PASSWORD
from tests.test_identity import enroll, first_step


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class Device:
    """What a phone or security key does, so the server meets real signatures."""

    def __init__(self, origin: str | None = None, verified: bool = True):
        self.key, self.id, self.count = ec.generate_private_key(ec.SECP256R1()), os.urandom(32), 0
        self.origin, self.flags = origin or settings.base_url, 0x05 if verified else 0x01

    def _client(self, kind: str, options: dict) -> bytes:
        return json.dumps({"type": kind, "challenge": options["challenge"], "origin": self.origin,
                           "crossOrigin": False}).encode()  # fmt: skip

    def _data(self, rp: str, extra: int = 0) -> bytes:
        self.count += 1
        head = hashlib.sha256(rp.encode()).digest() + bytes([self.flags | extra])
        return head + self.count.to_bytes(4, "big")

    def create(self, options: dict) -> dict:
        self.user, self.rp = options["user"]["id"], options["rp"]["id"]
        n = self.key.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        data = (self._data(self.rp, 0x40) + bytes(16) + len(self.id).to_bytes(2, "big") + self.id
                + cbor2.dumps(cose))  # fmt: skip
        made = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data})
        return self._answer(attestationObject=b64(made),
                            clientDataJSON=b64(self._client("webauthn.create", options)))  # fmt: skip

    def get(self, options: dict, **changes) -> dict:
        client, data = self._client("webauthn.get", options), self._data(self.rp)
        signed = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(SHA256()))
        return self._answer(**{"authenticatorData": b64(data), "clientDataJSON": b64(client),
                               "signature": b64(signed), "userHandle": self.user, **changes})  # fmt: skip

    def _answer(self, **response) -> dict:
        return {"id": b64(self.id), "rawId": b64(self.id), "type": "public-key",
                "response": response}  # fmt: skip


def add(client, device: Device, name="Phone"):
    got = client.post("/me/passkeys/options", json={"password": PASSWORD})
    assert got.status_code == 200, got.text
    asked = got.json()
    return client.post("/me/passkeys", json={"token": asked["token"], "name": name,
                                             "credential": device.create(asked["options"])})  # fmt: skip


def ask():
    http = TestClient(app, raise_server_exceptions=False)
    return http, http.post("/api/v1/auth/passkey/options").json()


def use(device: Device, **changes):
    http, asked = ask()
    answer = {"token": asked["token"], "credential": device.get(asked["options"], **changes)}
    return http, http.post("/api/v1/auth/passkey", json=answer), answer


@pytest.fixture
def person(org):
    client, device = org.user(), Device()
    enroll(client)
    assert add(client, device).status_code == 201
    return client, device


def test_passkey_signs_in_without_password_or_code(person):
    client, device = person
    http, got, _ = use(device)
    assert got.status_code == 200, got.text
    me = http.get("/api/v1/me", headers={"Authorization": f"Bearer {got.json()['access_token']}"})
    assert me.json()["email"] == client.user.email
    assert me.json()["mfa"]["setup_required"] is False
    with system_session() as db:
        methods = db.scalars(select(AuthSession.auth_method).where(
            AuthSession.user_id == client.user.id)).all()  # fmt: skip
        assert "passkey" in methods
        row = db.scalars(select(Passkey).where(Passkey.user_id == client.user.id)).one()
        assert row.sign_count == device.count and row.last_used_at


def test_an_answer_works_once(person):
    _, device = person
    http, got, answer = use(device)
    assert got.status_code == 200
    assert http.post("/api/v1/auth/passkey", json=answer).status_code == 410


def test_wrong_answers_are_refused_and_recorded(person, org):
    client, device = person
    device.origin = "https://signet.example.evil"
    assert use(device)[1].status_code == 401  # a copied sign-in page
    device.origin = settings.base_url
    device.flags = 0x01
    assert use(device)[1].status_code == 401  # no fingerprint, face or PIN
    device.flags = 0x05
    assert use(device, signature=b64(b"wrong"))[1].status_code == 401
    assert use(device, userHandle=b64(b"somebody else"))[1].status_code == 401
    assert use(device, userHandle=None)[1].status_code == 401
    good = use(device)
    assert good[1].status_code == 200
    device.count = 0  # a copy of the key that was used less often
    assert use(device)[1].status_code == 401
    with system_session() as db:
        reasons = [e.data.get("reason") for e in db.scalars(select(AuditEvent).where(
            AuditEvent.org_id == org.id, AuditEvent.action == "auth.failed"))]  # fmt: skip
    assert reasons.count("passkey") == 6


@pytest.mark.parametrize("credential", [
    {}, {"id": None}, {"id": "x", "response": None}, {"id": [1], "response": "a"},
])  # fmt: skip
def test_hostile_answers_are_refused_not_an_error(credential):
    http, asked = ask()
    got = http.post(
        "/api/v1/auth/passkey", json={"token": asked["token"], "credential": credential}
    )
    assert got.status_code == 401, got.text


def test_malformed_response_for_a_known_passkey(person):
    _, device = person
    for response in (None, [], "text", {"userHandle": 5}):
        http, asked = ask()
        got = http.post("/api/v1/auth/passkey", json={"token": asked["token"],
                        "credential": {"id": b64(device.id), "response": response}})  # fmt: skip
        assert got.status_code == 401, got.text


def test_passkeys_need_two_step_sign_in_and_the_password(org):
    client = org.user()
    got = client.post("/me/passkeys/options", json={"password": PASSWORD})
    assert got.status_code == 409 and got.json()["error"]["code"] == "mfa_first"
    enroll(client)
    assert client.post("/me/passkeys/options", json={"password": "wrong"}).status_code == 422


def test_challenges_cannot_be_swapped(org):
    """One made for somebody else, or for signing in, does not add a passkey."""
    a, b, device = org.user(), org.user(), Device()
    enroll(a)
    enroll(b)
    asked = a.post("/me/passkeys/options", json={"password": PASSWORD}).json()
    body = {"token": asked["token"], "name": "x", "credential": device.create(asked["options"])}
    assert b.post("/me/passkeys", json=body).status_code == 409
    _, other = ask()
    assert a.post("/me/passkeys", json={**body, "token": other["token"]}).status_code == 410


def test_passkeys_end_with_two_step_sign_in(org, person):
    client, device = person
    assert org.admin.delete(f"/admin/users/{client.user.id}/mfa").status_code == 204
    assert use(device)[1].status_code == 401
    with system_session() as db:
        assert not db.scalars(select(Passkey).where(Passkey.user_id == client.user.id)).all()


def test_the_export_about_a_person_names_their_passkeys(org, person):
    got = org.admin.post("/admin/legal/person", json={"email": person[0].user.email,
                                                      "reason": "Request"})  # fmt: skip
    assert got.status_code == 200, got.text
    assert [k["name"] for k in got.json()["passkeys"]] == ["Phone"]
    assert person[1].id.hex() not in got.text and b64(person[1].id) not in got.text


def test_disabled_people_cannot_use_their_passkey(person):
    client, device = person
    with system_session() as db:
        db.get_one(User, client.user.id).status = "disabled"
    assert use(device)[1].status_code == 401


def test_removing_a_passkey_is_up_to_its_owner(org, person):
    client, device = person
    item = client.get("/me/passkeys").json()[0]
    assert item["name"] == "Phone" and "public_key" not in item
    stranger = org.user()
    assert stranger.get("/me/passkeys").json() == []
    assert stranger.delete(f"/me/passkeys/{item['id']}").status_code == 404
    assert client.delete(f"/me/passkeys/{item['id']}").status_code == 204
    assert use(device)[1].status_code == 401
    assert first_step(client.user)[1].json()["mfa_token"]


def test_no_passkeys_without_local_sign_in_or_a_name(person, monkeypatch):
    _, device = person
    http, asked = ask()
    monkeypatch.setattr(settings, "local_login", False)
    answer = {"token": asked["token"], "credential": device.get(asked["options"])}
    assert http.post("/api/v1/auth/passkey", json=answer).status_code == 404
    monkeypatch.setattr(settings, "local_login", True)
    monkeypatch.setattr(settings, "base_url", "https://192.0.2.7")
    assert http.get("/api/v1/auth/options").json()["passkeys"] is False


# ------------------------------------------------------------------ self-check


@pytest.fixture
def worker():
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            jobs.run_pending(limit=5)
            stop.wait(0.1)

    thread = threading.Thread(target=loop)
    thread.start()
    yield
    stop.set()
    thread.join()


def check(client, **body) -> dict[str, dict]:
    got = client.post("/admin/health/check", json=body)
    assert got.status_code == 200, got.text
    return {i["name"]: i for i in got.json()}


def test_self_check_does_the_real_thing(org, worker, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "mail_dir", str(tmp_path))
    monkeypatch.setattr(settings, "mail_from", "signet@example.com")
    found = check(org.admin, email=True)
    for name in ("Database account", "Background worker", "Email", "Document storage"):
        assert found[name]["status"] == "ok", found[name]
    assert found["PDF processing"]["status"] in ("ok", "warn"), found["PDF processing"]
    assert found["Malware scanning"]["status"] == "off"
    sent = [
        f.read_text() for f in tmp_path.glob("*.eml")
    ]  # the worker also sends other tests' mail
    (mail,) = [m for m in sent if "Subject: Signet test email" in m]
    assert f"To: {org.admin.user.email}" in mail
    with system_session() as db:
        assert not db.scalars(select(Job).where(Job.kind == "selfcheck",
                                                Job.org_id == org.id)).all()  # fmt: skip


def test_self_check_names_what_is_broken(org, worker, monkeypatch):
    def full(*_):
        raise OSError("No space left on device")

    monkeypatch.setattr(storage.backend(), "put", full)
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", 9)
    monkeypatch.setattr(settings, "mail_dir", "")
    monkeypatch.setattr(settings, "mail_from", "signet@example.com")
    found = check(org.admin, email=True)
    assert found["Document storage"]["status"] == "fail"
    assert "No space left" in found["Document storage"]["detail"]
    assert found["Email"]["status"] == "fail" and "refused" in found["Email"]["detail"].lower()
    monkeypatch.setattr(settings, "mail_from", "signet@localhost")
    assert "SIGNET_MAIL_FROM" in check(org.admin)["Email"]["detail"]


def test_self_check_notices_a_missing_worker(org, monkeypatch):
    monkeypatch.setattr(selfcheck, "WORKER_SECONDS", 1)
    monkeypatch.setattr(selfcheck, "_run_job", lambda *a, **k: ("queued", None))
    assert check(org.admin)["Background worker"]["status"] == "fail"


def test_self_check_is_for_administrators(org):
    assert org.user().post("/admin/health/check", json={}).status_code == 403


# ------------------------------------------------------------------ hosting


def request(peer="10.0.0.9", **headers) -> Request:
    raw = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (peer, 1)})


def test_client_address_from_the_edge_header(monkeypatch):
    monkeypatch.setattr(settings, "client_ip_header", "CF-Connecting-IP")
    monkeypatch.setattr(settings, "trusted_proxies", 1)
    forged = {"x_forwarded_for": "198.51.100.1"}
    assert client_ip(request(cf_connecting_ip="203.0.113.5", **forged)) == "203.0.113.5"
    assert client_ip(request(cf_connecting_ip="2001:db8::1", **forged)) == "2001:db8::1"
    assert client_ip(request(cf_connecting_ip="not an address", **forged)) == "10.0.0.9"
    assert client_ip(request(**forged)) == "10.0.0.9"


def test_address_falls_back_to_the_one_from_render(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://signet-abc.onrender.com")
    monkeypatch.setenv("SIGNET_BASE_URL", "")
    assert Settings().base_url == "https://signet-abc.onrender.com"
    monkeypatch.setenv("SIGNET_BASE_URL", "https://sign.example.com/")
    assert Settings().base_url == "https://sign.example.com"
    monkeypatch.delenv("SIGNET_BASE_URL")
    monkeypatch.delenv("RENDER_EXTERNAL_URL")
    assert Settings().base_url == "http://localhost:8000"


def cli(**env):
    return subprocess.run(
        [sys.executable, "-m", "app.cli", "bootstrap", "--if-empty"], check=False,
        capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, **env},
    )  # fmt: skip


def test_bootstrap_from_the_environment_runs_once(org):
    email = "second@example.com"
    got = cli(SIGNET_BOOTSTRAP_ORGANIZATION="Again", SIGNET_BOOTSTRAP_NAME="A",
              SIGNET_BOOTSTRAP_EMAIL=email, SIGNET_BOOTSTRAP_PASSWORD="x" * 20)  # fmt: skip
    assert got.returncode == 0 and "exists already" in got.stdout, got.stderr
    with system_session() as db:
        assert db.scalars(select(User).where(User.email == email)).first() is None
