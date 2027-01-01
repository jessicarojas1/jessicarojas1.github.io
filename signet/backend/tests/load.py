# ruff: noqa: E501
"""Load test against a running server. Only for a throwaway database: `seed` writes into it directly.

python tests/load.py seed --documents 100000   SIGNET_DATABASE_URL (the app), ADMIN_URL (a superuser)
python tests/load.py run --url http://localhost:8767

`seed` needs an organization with at least one completed document, which it copies. The server needs
a high SIGNET_RATE_LIMIT_PER_MINUTE, because one machine plays everybody. `run` never thinks or
waits between requests, so each of its users is worth many real ones.
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import random
import statistics
import threading
import time
from collections import defaultdict

import httpx
import pikepdf
import psycopg
from app.core.db import system_session
from app.models import User
from app.services import sessions
from sqlalchemy import func, select

from flow import field, png

WORDS = [
    "agreement",
    "lease",
    "audit",
    "supplier",
    "payroll",
    "safety",
    "budget",
    "travel",
    "access",
    "merger",
]

# Triggers and foreign keys are off while copying, which needs a superuser.
SEED = """
SET session_replication_role = replica;
CREATE TEMP TABLE model AS SELECT * FROM documents WHERE status = 'completed' LIMIT 1;
CREATE TEMP TABLE people AS SELECT gen_random_uuid() AS id, n FROM generate_series(1, %(users)s) n;
CREATE TEMP TABLE copies AS SELECT gen_random_uuid() AS id, gen_random_uuid() AS version, n,
  1 + floor(random() * %(users)s)::int AS owner, 1 + floor(random() * %(users)s)::int AS signer,
  now() - random() * interval '700 days' AS at FROM generate_series(1, %(documents)s) n;
INSERT INTO users SELECT (jsonb_populate_record(null::users, to_jsonb(u) || jsonb_build_object('id', p.id, 'email',
  'load' || p.n || '@example.test', 'full_name', 'Load User ' || p.n, 'password_hash', null,
  'totp_secret', null, 'totp_enabled_at', null, 'recovery_codes', '[]'::jsonb,
  'external_id', null))).* FROM people p, (SELECT * FROM users ORDER BY created_at LIMIT 1) u;
INSERT INTO user_roles SELECT (jsonb_populate_record(null::user_roles, to_jsonb(r) || jsonb_build_object('user_id', p.id))).*
  FROM people p, (SELECT (jsonb_populate_record(null::user_roles, to_jsonb(x) || jsonb_build_object('role_id', d.id))).*
  FROM user_roles x, roles d WHERE d.key = 'standard_user' LIMIT 1) r;
INSERT INTO documents (id, title, status, owner_id, created_by, classification_id, org_id,
  current_version_id, verification_code, search_text, created_at, updated_at, sent_at, completed_at)
  SELECT c.id, initcap((%(words)s::text[])[1 + c.n %% 10]) || ' ' || c.n,
  (ARRAY['completed', 'completed', 'completed', 'pending_signature', 'draft'])[1 + c.n %% 5],
  o.id, o.id, m.classification_id, m.org_id, c.version, 'LOAD' || c.n,
  repeat((%(words)s::text[])[1 + c.n %% 10] || ' clause ' || c.n || ' ', 60), c.at, c.at, c.at, c.at
  FROM copies c JOIN people o ON o.n = c.owner, model m;
INSERT INTO document_versions SELECT (jsonb_populate_record(null::document_versions, to_jsonb(v) || jsonb_build_object('id', c.version,
  'document_id', c.id, 'created_by', null))).* FROM copies c, (SELECT v.* FROM document_versions v
  JOIN model m ON v.id = m.current_version_id) v;
INSERT INTO recipients SELECT (jsonb_populate_record(null::recipients, to_jsonb(r) || jsonb_build_object('id', gen_random_uuid(),
  'document_id', c.id, 'user_id', s.id, 'token_hash', null, 'email',
  'load' || s.n || '@example.test'))).* FROM copies c JOIN people s ON s.n = c.signer,
  (SELECT r.* FROM recipients r JOIN model m ON r.document_id = m.id LIMIT 1) r;
INSERT INTO audit_events SELECT (jsonb_populate_record(null::audit_events, to_jsonb(a) || jsonb_build_object('id',
  gen_random_uuid(), 'seq', 1000000000 + c.n, 'occurred_at', c.at, 'target_id', c.id))).*
  FROM copies c, (SELECT * FROM audit_events ORDER BY seq LIMIT 1) a;
"""


class Tally:
    def __init__(self) -> None:
        self.times: dict[str, list[float]] = defaultdict(list)
        self.errors: dict[str, int] = defaultdict(int)

    def call(self, http: httpx.Client, name: str, method: str, path: str, **kw):
        start = time.perf_counter()
        try:
            got = http.request(method, "/api/v1" + path, **kw)
        except httpx.HTTPError as exc:
            self.errors[f"{name}: {type(exc).__name__}"] += 1
            return None
        self.times[name].append((time.perf_counter() - start) * 1000)
        if got.status_code >= 400:
            self.errors[f"{name}: {got.status_code} {got.text[:120]}"] += 1
            return None
        return got.json() if got.content else {}

    def report(self, title: str, seconds: float) -> None:
        total = sum(map(len, self.times.values()))
        print(f"\n{title}: {total / seconds:.0f} requests per second")
        for name, t in sorted(self.times.items()):
            cut = statistics.quantiles(t, n=100) if len(t) > 1 else t * 99
            print(f"  {name:22}{len(t):6}   p50 {cut[49]:6.0f} ms   p95 {cut[94]:6.0f} ms   p99 {cut[98]:6.0f} ms")  # fmt: skip
        for name, n in self.errors.items():
            print(f"  ERROR {n} x {name}")


def browse(http: httpx.Client, me: str, tally: Tally) -> None:
    tally.call(http, "home", "GET", "/dashboard")
    tally.call(http, "tasks", "GET", "/tasks?size=1")
    tally.call(http, "notifications", "GET", "/notifications")
    got = tally.call(http, "documents", "GET", "/documents?size=25")
    word = random.choice(WORDS)
    tally.call(http, "search", "GET", f"/documents?q={word}")
    if got and got["items"]:
        tally.call(http, "one document", "GET", f"/documents/{random.choice(got['items'])['id']}")


def make_pdf() -> bytes:
    pdf, out = pikepdf.new(), io.BytesIO()
    for _ in range(3):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.save(out)
    return out.getvalue()


PDF = make_pdf()


def sign(http: httpx.Client, me: str, tally: Tally) -> None:
    """Upload, prepare, send, sign and wait until the sealed file is ready."""
    start = time.perf_counter()
    got = tally.call(http, "upload", "POST", "/documents", files={"files": ("Load.pdf", PDF)})
    if not got:
        return
    doc = f"/documents/{got['items'][0]['id']}"
    person = {"name": "Load", "email": me, "position": 1, "action": "sign"}
    people = tally.call(http, "recipients", "PUT", doc + "/recipients", json=[person])
    if not people:
        return
    mine = f"/signing/{people[0]['id']}"
    tally.call(http, "fields", "PUT", doc + "/fields", json=[field("s", "signature", people[0]["id"])])  # fmt: skip
    if tally.call(http, "send", "POST", doc + "/send", json={}) is None:
        return
    state = tally.call(http, "open to sign", "GET", mine)
    if not state:
        return
    tally.call(http, "consent", "POST", mine + "/consent", json={"hash": state["consent"]["hash"]})
    body = {"version_sha256": state["document"]["sha256"], "values": {}, "intent": True,
            "signature": {"method": "drawn", "image": png()}, "timezone": "UTC"}  # fmt: skip
    if tally.call(http, "sign", "POST", mine + "/complete", json=body) is None:
        return
    while time.perf_counter() - start < 60:
        now = http.get("/api/v1" + doc).json()
        if now.get("status") == "completed":
            tally.times["ALL, until completed"].append((time.perf_counter() - start) * 1000)
            return
        time.sleep(0.1)
    tally.errors["not completed after 60 seconds"] += 1


def crowd(url: str, tokens: list[tuple[str, str]], users: int, seconds: int, title: str, work):
    tally, end = Tally(), time.perf_counter() + seconds

    def one(me: str, token: str) -> None:
        with httpx.Client(base_url=url, timeout=60, headers={"Authorization": f"Bearer {token}"}) as http:  # fmt: skip
            while time.perf_counter() < end:
                work(http, me, tally)

    start = time.perf_counter()
    threads = [threading.Thread(target=one, args=t) for t in tokens[:users]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    tally.report(f"{title}, {users} at a time", time.perf_counter() - start)
    return tally


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=["seed", "run"])
    parser.add_argument("--documents", type=int, default=100_000)
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--url", default="http://localhost:8767")
    parser.add_argument("--seconds", type=int, default=12)
    args = parser.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.what == "seed":
        with psycopg.connect(os.environ["ADMIN_URL"], autocommit=False) as db:
            db.cursor().execute("SET client_min_messages = warning")
            with psycopg.ClientCursor(db) as cursor:
                cursor.execute(SEED, {"users": args.users, "documents": args.documents, "words": WORDS})  # fmt: skip
        with psycopg.connect(os.environ["ADMIN_URL"], autocommit=True) as db:
            db.execute("ANALYZE")
        return
    with system_session() as db:
        people = db.scalars(select(User).where(User.email.like("load%")).order_by(func.random()).limit(64))  # fmt: skip
        tokens = [(u.email, sessions.open_session(db, u, "password", None, "load")[0]) for u in people]  # fmt: skip
    with system_session() as db:
        admin = db.scalars(select(User).where(User.email.not_like("load%")).limit(1)).one()
        boss = [(admin.email, sessions.open_session(db, admin, "password", None, "load")[0])] * 4
    crowd(
        args.url, boss, 4, args.seconds, "Reading as an administrator who sees everything", browse
    )
    for users in (8, 32):
        crowd(args.url, tokens, users, args.seconds, "Reading", browse)
    for users in (1, 8):
        crowd(args.url, tokens, users, args.seconds, "Signing", sign)


if __name__ == "__main__":
    main()
