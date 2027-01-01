"""Receive Signet webhooks and check their signature. Standard library only.

    SIGNET_WEBHOOK_SECRET=whsec_… python webhook_receiver.py

Put it behind a proxy with TLS. Signet only calls https:// addresses.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

MAX_AGE = 300  # seconds; older deliveries could be replays


def verified(secret: str, header: str, body: bytes, now: float) -> bool:
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        sent = int(parts["t"])
        expected = hmac.new(secret.encode(), f"{sent}.".encode() + body, hashlib.sha256)
        return abs(now - sent) <= MAX_AGE and hmac.compare_digest(expected.hexdigest(), parts["v1"])
    except (KeyError, ValueError):
        return False


class Handler(BaseHTTPRequestHandler):
    seen: set[str] = set()  # use a database: deliveries can arrive more than once

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length <= 1_000_000 else b""
        header = self.headers.get("X-Signet-Signature", "")
        if not verified(os.environ["SIGNET_WEBHOOK_SECRET"], header, body, time.time()):
            self.send_response(401)
            self.end_headers()
            return
        event = json.loads(body)
        if event["id"] not in self.seen:
            self.seen.add(event["id"])
            print(event["event"], event)
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 9000), Handler).serve_forever()
