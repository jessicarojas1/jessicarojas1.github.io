"""Try what this installation depends on, for the administrator who has just set it up.

Every check does the real thing: it writes a file, runs a job, opens a PDF process, sends an email.
"""

from __future__ import annotations

import io
import ipaddress
import logging
import os
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlsplit

from cryptography import x509
from PIL import Image
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import system_session
from app.core.errors import AppError
from app.models import Job, Organization
from app.pdf import sandbox

from . import delivery, jobs, scanning, storage, trust

log = logging.getLogger("signet.selfcheck")
WORKER_SECONDS = 15
MAIL_SECONDS = 45
Result = tuple[str, str]  # ok, warn, fail or off, and a sentence


def database_role(db: Session) -> Result:
    role = db.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles "
                           "WHERE rolname = current_user")).scalar()  # fmt: skip
    if role:
        return "fail", (
            "The database account is a superuser or has BYPASSRLS. That switches off "
            "the second barrier between organizations. Use an ordinary account."
        )
    return "ok", "An ordinary account. Row-level security applies to it."


def _address(host: str | None, ip: str | None) -> Result:
    name = urlsplit(settings.base_url).netloc
    if host and host.lower() != name.lower():
        return "warn", f"You opened {host}, but links in emails use {name} (SIGNET_BASE_URL)."
    try:
        inside = ip is None or ipaddress.ip_address(ip).is_private
    except ValueError:
        inside = True
    if inside and not (settings.trusted_proxies or settings.client_ip_header):
        return "warn", (
            f"Your address looks like {ip}. If that is a proxy, set "
            "SIGNET_TRUSTED_PROXIES or SIGNET_CLIENT_IP_HEADER."
        )
    return "ok", f"Links use {name}. Your address is seen as {ip}. Compare it with your real one."


def _storage() -> Result:
    store, key, data = storage.backend(), f"selfcheck/{uuid.uuid4().hex}", os.urandom(64)
    store.put(key, data)
    try:
        same = store.get(key, 0, len(data)) == data
    finally:
        store.delete(key)
    if not same:
        return "fail", "A test file came back changed."
    return "ok", f"A test file was written, read and deleted ({settings.storage_backend})."


def _processing() -> Result:
    picture = io.BytesIO()
    drawing = Image.new("RGB", (40, 20), "white")
    drawing.paste("black", (10, 5, 30, 15))
    drawing.save(picture, format="PNG")
    sandbox.run("clean_image", picture.getvalue(), want_output=True)
    if not sandbox.confined:
        return "warn", (
            "The separate process works, but this kernel cannot lock it into its own "
            "folder (Landlock)."
        )
    return "ok", "The separate process for PDF files works and is locked into its own folder."


def _scanner() -> Result:
    if not settings.clamav_host:
        return "off", "Uploads are not scanned for malware (SIGNET_CLAMAV_HOST)."
    scanning.malware(b"Signet self-check")
    return "ok", "The malware scanner answered."


def _timestamps() -> Result:
    service = trust.timestamper()
    if service is None:
        return "off", "No timestamp service is set (SIGNET_TSA_URL)."
    service.dummy_response("sha256")
    return "ok", f"{urlsplit(settings.tsa_url).hostname} issued a test timestamp."


def _seal() -> Result:
    signer = trust.seal_signer()
    if signer is None:
        return "off", "Completed files carry no seal of your organization (SIGNET_SEAL_P12_PATH)."
    cert = x509.load_der_x509_certificate(signer.signing_cert.dump())
    left = (cert.not_valid_after_utc - datetime.now(UTC)).days
    if left < 0:
        return "fail", "The seal certificate has expired."
    if left < 60:
        return "warn", f"The seal certificate expires in {left} days."
    return "ok", f"The seal certificate is valid for {left} more days."


def _safely(check: Callable[[], Result]) -> Result:
    try:
        return check()
    except Exception as exc:
        log.warning("self-check failed", exc_info=exc)
        said = exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"
        return "fail", said[:300]


@jobs.handler("selfcheck")
def _job(db: Session, job: Job) -> None:
    """Running at all proves the worker. With an address it also sends an email."""
    if to := job.payload.get("to"):
        org = db.get_one(Organization, job.org_id)
        mail = EmailMessage()
        mail["Subject"], mail["From"], mail["To"] = "Signet test email", settings.mail_from, to
        mail["Message-ID"], mail["Auto-Submitted"] = f"<{job.id}@signet>", "auto-generated"
        mail.set_content("This message shows that Signet can send email.\n")
        delivery.transmit(db, org, mail)


def _run_job(org_id: uuid.UUID, seconds: float, **payload: Any) -> tuple[str, str | None]:
    """Queue a job, wait for the worker and remove the job again."""
    key = f"selfcheck:{uuid.uuid4()}"
    with system_session() as db:
        jobs.enqueue(db, "selfcheck", org_id, dedupe=key, max_attempts=1, **payload)
    status, error, end = "queued", None, time.monotonic() + seconds
    while status in ("queued", "running") and time.monotonic() < end:
        time.sleep(0.25)
        with system_session() as db:
            status, error = db.execute(
                select(Job.status, Job.last_error).where(Job.dedupe_key == key)
            ).one()
    with system_session() as db:  # a running one finishes by itself and is cleaned up later
        db.execute(delete(Job).where(Job.dedupe_key == key, Job.status != "running"))
    return status, error


def _worker(org_id: uuid.UUID) -> Result:
    status, error = _run_job(org_id, WORKER_SECONDS)
    if status == "done":
        return "ok", "The background worker ran a test job."
    if error:
        return "fail", error[:300]
    return "fail", f"No worker took a test job within {WORKER_SECONDS} seconds. Is it running?"


def _email(org_id: uuid.UUID, to: str | None, graph: bool) -> Result:
    if not (settings.smtp_host or settings.mail_dir or graph):
        return "fail", (
            "Email is not set up (SIGNET_SMTP_HOST), so people outside get no link and no code."
        )
    sender = settings.mail_from
    if not graph and ("@" not in sender or sender.endswith("@localhost")):
        return "fail", "Set a sender address of your own domain (SIGNET_MAIL_FROM)."
    if not to:
        return "warn", "Email is set up. It was not tried."
    status, error = _run_job(org_id, MAIL_SECONDS, to=to)
    if status == "done":
        return "ok", f"The mail service accepted a message to {to}. Check that it arrived."
    return "fail", (error or "The message was not sent in time. Check the worker first.")[:300]


def run(
    db: Session, org_id: uuid.UUID, *, host: str | None, ip: str | None, mail_to: str | None,
    graph: bool,
) -> list[dict[str, str]]:  # fmt: skip
    role = _safely(lambda: database_role(db))
    db.rollback()  # the rest can take a minute: do not keep a transaction open
    worker = _safely(lambda: _worker(org_id))
    running = worker[0] == "ok"
    found: list[tuple[str, Result]] = [
        ("Database account", role),
        ("Background worker", worker),
        ("Email", _safely(lambda: _email(org_id, mail_to if running else None, graph))),
        ("Document storage", _safely(_storage)),
        ("PDF processing", _safely(_processing)),
        ("Web address", _safely(lambda: _address(host, ip))),
        ("Organization seal", _safely(_seal)),
        ("Trusted timestamps", _safely(_timestamps)),
        ("Malware scanning", _safely(_scanner)),
    ]
    return [{"name": name, "status": status, "detail": detail} for name, (status, detail) in found]


def remove_leftovers(db: Session) -> None:
    db.execute(delete(Job).where(Job.kind == "selfcheck",
                                 Job.updated_at < datetime.now(UTC) - timedelta(days=1)))  # fmt: skip
