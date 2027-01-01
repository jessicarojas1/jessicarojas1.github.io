"""Use a new, empty installation like a person would, over HTTP only.

SIGNET_BOOTSTRAP_PASSWORD=... python tests/smoke.py http://localhost:8000 admin@example.com

First sign-in, new password, two-step sign-in, upload, signing, sealing by the worker, download.
It changes the administrator's password, so only run it on an installation made for testing.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import secrets
import sys
import time

import httpx
import pikepdf
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from PIL import Image, ImageDraw


def blank_pdf() -> bytes:
    pdf, out = pikepdf.new(), io.BytesIO()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.save(out)
    return out.getvalue()


def drawing() -> str:
    image, out = Image.new("RGBA", (300, 90)), io.BytesIO()
    ImageDraw.Draw(image).line([(20, 60), (120, 20), (280, 70)], fill=(10, 20, 120, 255), width=4)
    image.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def main(url: str, email: str) -> None:
    http = httpx.Client(base_url=url + "/api/v1", timeout=60)

    def call(method: str, path: str, **kw):
        got = http.request(method, path, **kw)
        assert got.status_code < 400, f"{method} {path}: {got.status_code} {got.text[:300]}"
        return got

    def sign_in(password: str) -> dict:
        got = call("POST", "/auth/login", json={"email": email, "password": password}).json()
        if got.get("access_token"):
            http.headers["Authorization"] = f"Bearer {got['access_token']}"
        return got

    first, password = os.environ["SIGNET_BOOTSTRAP_PASSWORD"], secrets.token_urlsafe(24)
    assert sign_in(first)["must_change_password"]
    call("POST", "/me/password", json={"current": first, "new": password})
    sign_in(password)
    assert http.get("/documents").status_code == 403, "two-step sign-in has to come first"
    key = base64.b32decode(call("POST", "/me/mfa/setup", json={"password": password}).json()["key"])
    code = TOTP(key, 6, SHA1(), 30).generate(int(time.time())).decode()
    call("POST", "/me/mfa/enable", json={"code": code})

    files = {"files": ("Smoke.pdf", blank_pdf())}
    doc = f"/documents/{call('POST', '/documents', files=files).json()['items'][0]['id']}"
    person = {"name": "Smoke", "email": email, "position": 1, "action": "sign"}
    me = call("PUT", doc + "/recipients", json=[person]).json()[0]["id"]
    call(
        "PUT",
        doc + "/fields",
        json=[
            {
                "key": "s",
                "type": "signature",
                "recipient_id": me,
                "config": {},
                "page": 0,
                "x": 0.1,
                "y": 0.1,
                "w": 0.35,
                "h": 0.05,
            }
        ],
    )
    call("POST", doc + "/send", json={})
    state = call("GET", f"/signing/{me}").json()
    call("POST", f"/signing/{me}/consent", json={"hash": state["consent"]["hash"]})
    call("POST", f"/signing/{me}/complete", json={
        "version_sha256": state["document"]["sha256"], "values": {}, "intent": True,
        "signature": {"method": "drawn", "image": drawing()}, "timezone": "UTC"})  # fmt: skip
    for _ in range(120):
        now = call("GET", doc).json()
        if now["status"] == "completed":
            break
        time.sleep(1)
    assert now["status"] == "completed", f"still {now['status']}: does the worker run?"
    path = f"{doc}/versions/{now['current_version']['number']}/content"
    data = call("GET", path).content
    assert data.startswith(b"%PDF-")
    print(f"Completed and downloaded, SHA-256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main(*sys.argv[1:])
