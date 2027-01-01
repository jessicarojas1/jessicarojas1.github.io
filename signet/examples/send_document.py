"""Send a PDF for signature, wait for the result and download it. Standard library and httpx only.

    SIGNET_URL=https://sign.example.com SIGNET_TOKEN=sgn_… \
        python send_document.py contract.pdf "Lee Park" lee@example.com

The credential needs the scopes documents:read, documents:write and documents:send.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

import httpx


def main() -> None:
    path, name, email = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    wait = float(os.environ.get("WAIT_SECONDS", "0"))
    api = httpx.Client(
        base_url=f"{os.environ['SIGNET_URL'].rstrip('/')}/api/v1", timeout=60,
        headers={"Authorization": f"Bearer {os.environ['SIGNET_TOKEN']}"},
    )  # fmt: skip

    def call(method: str, url: str, **kw: object) -> httpx.Response:
        got = api.request(method, url, **kw)
        if got.is_error:
            raise SystemExit(f"{method} {url}: {got.status_code} {got.text}")
        return got

    # Repeat with the same key after a lost answer: the document is created only once.
    created = call(
        "POST", "/documents", files={"files": (path.name, path.read_bytes(), "application/pdf")},
        data={"title": path.stem}, headers={"Idempotency-Key": str(uuid.uuid4())},
    ).json()  # fmt: skip
    doc = created["items"][0]["id"]
    people = [{"name": name, "email": email, "action": "sign", "auth_method": "email_otp"}]
    signer = call("PUT", f"/documents/{doc}/recipients", json=people).json()[0]["id"]
    # Places are fractions of the page as it is displayed, measured from the top left.
    place = {"page": 0, "x": 0.1, "y": 0.8, "h": 0.06}
    fields = [
        {"key": "Signature", "type": "signature", "w": 0.35, "recipient_id": signer, **place},
        {"key": "Date", "type": "date_signed", "w": 0.2, "recipient_id": signer, **place, "x": 0.6},
    ]
    call("PUT", f"/documents/{doc}/fields", json=fields)
    sent = call("POST", f"/documents/{doc}/send", headers={"Idempotency-Key": str(uuid.uuid4())})
    print(f"Sent {doc}: {sent.json()['status']}")

    # A webhook for document.completed is better than asking again and again.
    end = time.monotonic() + wait
    while time.monotonic() < end:
        state = call("GET", f"/documents/{doc}").json()
        if state["status"] == "completed":
            version = state["current_version"]["number"]
            done = call("GET", f"/documents/{doc}/versions/{version}/content").content
            path.with_suffix(".signed.pdf").write_bytes(done)
            print(f"Saved {path.with_suffix('.signed.pdf')}")
            return
        time.sleep(5)


if __name__ == "__main__":
    main()
