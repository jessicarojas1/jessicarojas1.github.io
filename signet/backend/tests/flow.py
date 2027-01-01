"""Helpers that act like the people in a signing journey, only through the public API."""

from __future__ import annotations

import base64
import email
import email.policy
import io
import re
from pathlib import Path
from random import randrange

from app.core.config import settings
from app.main import app
from app.services import jobs
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw


def png(text="Sig") -> str:
    image = Image.new("RGBA", (300, 90), (0, 0, 0, 0))
    ImageDraw.Draw(image).text((20, 30), text, fill=(10, 20, 120, 255))
    out = io.BytesIO()
    image.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def work():
    """Run every due job, like the worker does."""
    return jobs.run_pending()


def mails(to: str) -> list[email.message.EmailMessage]:
    out = []
    for path in sorted(Path(settings.mail_dir).glob("*.eml")):
        m = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        if m["To"] == to:
            out.append(m)
    return out


def text(message) -> str:
    return message.get_body(("plain",)).get_content()


def field(key, type_, recipient_id=None, page=0, y=0.1, **extra):
    return {"key": key, "type": type_, "page": page, "x": 0.1, "y": y, "w": 0.35, "h": 0.05,
            "recipient_id": recipient_id, "config": {}, **extra}  # fmt: skip


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json() if response.content else None


def code(response) -> str:
    assert response.status_code >= 400, response.text
    return response.json()["error"]["code"]


class Draft:
    """Upload, add recipients and give each acting person a signature field when they sign."""

    def __init__(self, owner, data, people, **patch):
        self.owner = owner
        self.id = owner.upload(data)["id"]
        if patch:
            ok(owner.patch(f"/documents/{self.id}", json=patch))
        self.recipients = ok(owner.put(f"/documents/{self.id}/recipients", json=people))
        self.by_email = {r["email"]: r["id"] for r in self.recipients}
        self.set_fields(
            [field(f"sig{i}", "signature", r["id"], y=0.1 + i * 0.08)
             for i, r in enumerate(self.recipients) if r["action"] == "sign"]
        )  # fmt: skip

    def set_fields(self, fields):
        self.fields = ok(self.owner.put(f"/documents/{self.id}/fields", json=fields))

    def send(self, **body):
        return ok(self.owner.post(f"/documents/{self.id}/send", json=body))

    def get(self):
        return ok(self.owner.get(f"/documents/{self.id}"))

    def progress(self):
        return ok(self.owner.get(f"/documents/{self.id}/progress"))


def person(who, position=1, action="sign", **extra):
    return {"name": "Someone", "email": who if isinstance(who, str) else who.user.email,
            "position": position, "action": action, **extra}  # fmt: skip


class Signer:
    """One recipient's signing page."""

    def __init__(self, recipient_id, http, headers=None):
        self.id, self.http, self.headers = recipient_id, http, headers or {}

    @classmethod
    def internal(cls, client, draft):
        return cls(draft.by_email[client.user.email], client.http)

    @classmethod
    def external(cls, address):
        """Follow the newest emailed link and enter the emailed code."""
        work()
        # Everybody has an own address, as in reality. Otherwise the limit for links counts all tests.
        peer = (f"198.18.{randrange(256)}.{randrange(256)}", 50000)
        http = TestClient(app, raise_server_exceptions=False, client=peer)
        link = next(m for m in reversed(mails(address)) if "/s#" in text(m))
        token = re.search(r"/s#(\S+)", text(link)).group(1)
        got = ok(http.post("/api/v1/signing/open", json={"token": token}))
        if got["requires"] == "email_otp":
            ok(http.post("/api/v1/signing/code", json={"token": token}), 204)
            work()
            otp = re.search(r"\b\d{6}\b", text(mails(address)[-1])).group()
            got = ok(http.post("/api/v1/signing/verify", json={"token": token, "code": otp}))
        return cls(got["recipient_id"], http, {"Authorization": f"Signer {got['session']}"})

    def call(self, method, path="", **kw):
        url = f"/api/v1/signing/{self.id}{path}"
        return self.http.request(method, url, headers=self.headers, **kw)

    def state(self):
        return ok(self.call("GET"))

    def consent(self):
        ok(self.call("POST", "/consent", json={"hash": self.state()["consent"]["hash"]}), 204)

    def body(self, values=None, **extra):
        state = self.state()
        return {"version_sha256": state["document"]["sha256"], "values": values or {},
                "signature": {"method": "drawn", "image": png()}, "intent": True,
                "initials": {"method": "typed", "image": png("AB")},
                "timezone": "Europe/Berlin", **extra}  # fmt: skip

    def finish(self, values=None, **extra):
        self.consent()
        return self.call("POST", "/complete", json=self.body(values, **extra))

    def done(self, values=None, **extra):
        return ok(self.finish(values, **extra), 204)

    def refuse(self, action, comment="Because"):
        return self.call("POST", "/refuse", json={"action": action, "comment": comment})
