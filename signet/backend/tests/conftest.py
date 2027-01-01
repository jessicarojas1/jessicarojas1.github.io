"""Tests run against real PostgreSQL as a non-superuser, so row-level security is exercised.

Set SIGNET_TEST_DATABASE_URL to an empty database owned by that role.
"""

from __future__ import annotations

import base64
import io
import os
import tempfile
import uuid
from types import SimpleNamespace

# With pytest-xdist every worker uses its own database: <name>_gw0, <name>_gw1 and so on.
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "")
DATABASE = os.environ.get(
    "SIGNET_TEST_DATABASE_URL", "postgresql+psycopg://signet_app@127.0.0.1:5432/signet_test"
)

os.environ |= {
    "SIGNET_ENVIRONMENT": "test",
    "SIGNET_DATABASE_URL": f"{DATABASE}_{WORKER}" if WORKER else DATABASE,
    "SIGNET_MASTER_KEY": base64.b64encode(bytes(range(32))).decode(),
    "SIGNET_AUDIT_KEY": base64.b64encode(bytes(range(32, 64))).decode(),
    "SIGNET_JWT_SECRET": "test-only-jwt-secret-not-for-any-deployment",
    "SIGNET_STORAGE_PATH": tempfile.mkdtemp(prefix="signet-test-"),
    "SIGNET_MAIL_DIR": tempfile.mkdtemp(prefix="signet-mail-"),
    "SIGNET_LOG_LEVEL": "CRITICAL",
    "SIGNET_LOGIN_RATE_PER_MINUTE": "100000",
    "SIGNET_RATE_LIMIT_PER_MINUTE": "100000",
}

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from app.core.crypto import hash_password  # noqa: E402
from app.core.db import engine, system_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Role, User, UserRole  # noqa: E402
from app.services.bootstrap import create_organization  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from reportlab.pdfgen.canvas import Canvas  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

PASSWORD = "correct-Horse-battery-9"
HASH = hash_password(PASSWORD)


@pytest.fixture(scope="session", autouse=True)
def schema():
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(Config("alembic.ini"), "head")


def make_pdf(pages: int = 2, text_: str = "Agreement", size=(612, 792), rotate: int = 0) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=size)
    for i in range(pages):
        c.setPageRotation(rotate)
        c.drawString(72, size[1] - 72, f"{text_} page {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture
def pdf():
    return make_pdf()


class Client:
    def __init__(self, user: SimpleNamespace):
        self.http = TestClient(app, raise_server_exceptions=False)
        self.user = user
        got = self.http.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})
        assert got.status_code == 200, got.text
        self.http.headers["Authorization"] = f"Bearer {got.json()['access_token']}"

    def __getattr__(self, name):
        method = getattr(self.http, name)
        return lambda path, **kw: method(f"/api/v1{path}", **kw)

    def upload(self, data: bytes, name="contract.pdf", expect=201, **form):
        got = self.post("/documents", files=[("files", (name, data, "application/pdf"))], data=form)
        assert got.status_code == expect, got.text
        return got.json()["items"][0] if expect == 201 else got.json()["error"]


class Org:
    """An organization with helpers to add people."""

    def __init__(self, name: str):
        tag = uuid.uuid4().hex[:8]
        with system_session() as db:
            org, admin = create_organization(
                db, name, f"admin-{tag}@example.com", "Ada Admin", None
            )
            admin.password_hash = HASH
            org.settings = {**org.settings, "require_mfa": False}  # has its own tests
            self.id, self.tag = org.id, tag
            self.admin_user = SimpleNamespace(id=admin.id, email=admin.email)
        self.admin = Client(self.admin_user)

    def user(self, role: str | None = "standard_user", name="Uma User", **extra) -> Client:
        with system_session() as db:
            u = User(org_id=self.id, email=f"{uuid.uuid4().hex[:10]}@example.com", full_name=name,
                     password_hash=HASH, **extra)  # fmt: skip
            db.add(u)
            db.flush()
            if role:
                rid = db.scalar(select(Role.id).where(Role.org_id == self.id, Role.key == role))
                db.add(UserRole(org_id=self.id, user_id=u.id, role_id=rid))
            who = SimpleNamespace(id=u.id, email=u.email)
        return Client(who)


@pytest.fixture
def org():
    return Org("Acme")


@pytest.fixture
def other():
    return Org("Globex")
