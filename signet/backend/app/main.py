"""Application entry point: middleware, error format, routers and the built frontend."""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.api import (
    admin,
    auth,
    documents,
    legal,
    passkeys,
    platform,
    reports,
    scim,
    sending,
    signing,
    templates,
    verify,
    workflows,
)
from app.api.deps import has_valid_token
from app.core import metrics
from app.core.config import settings
from app.core.context import correlation_id
from app.core.crypto import same
from app.core.db import engine
from app.core.errors import AppError
from app.core.hardening import protect_process

log = logging.getLogger("signet")
_STANDARD = set(vars(logging.makeLogRecord({})))


class JsonFormatter(logging.Formatter):
    """Structured logs. Messages carry identifiers only, never document contents or tokens."""

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "time": datetime.now(UTC).isoformat(), "level": record.levelname,
            "logger": record.name, "message": record.getMessage(),
            "correlation_id": correlation_id.get(),
        }  # fmt: skip
        out |= {k: v for k, v in vars(record).items() if k not in _STANDARD}
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=settings.log_level, handlers=[handler], force=True)


configure_logging()
protect_process()
app = FastAPI(
    title="Signet API", version="1.0.0", openapi_url="/api/v1/openapi.json", docs_url=None,
    redoc_url=None,
)  # fmt: skip

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data: blob: https:; font-src 'self' data:; connect-src 'self'; "
    "worker-src 'self' blob:; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'; object-src 'none'"
)
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",  # signing links must not leak through Referer
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


ANONYMOUS_BYTES = 64 * 1024  # sign-in, links and codes are small
JSON_BYTES = 10 * 1024 * 1024  # two signature images and all values of a long form


async def _refuse_body(request: Request, size: int) -> JSONResponse | None:
    """Bodies are read before a route checks who is calling, so check that here for large ones."""
    if size <= ANONYMOUS_BYTES:
        return None
    if not await run_in_threadpool(has_valid_token, request.headers.get("authorization", "")):
        return _error(request, 413, "too_large", "Sign in before you send this much data.")
    upload = request.headers.get("content-type", "").startswith("multipart/form-data")
    if size > ((settings.max_upload_mb + 2) * 1024 * 1024 if upload else JSON_BYTES):
        message = f"Files can be at most {settings.max_upload_mb} MB."
        return _error(
            request, 413, "too_large", message if upload else "This request is too large."
        )
    return None


@app.middleware("http")
async def wrap(request: Request, call_next: Any) -> Response:
    cid = uuid.uuid4().hex
    correlation_id.set(cid)
    length = request.headers.get("content-length", "")
    started = time.monotonic()
    response: Response
    if length.isdigit() and (refusal := await _refuse_body(request, int(length))):
        response = refusal
    elif not length and "transfer-encoding" in request.headers:  # the size limit needs a length
        response = _error(request, 411, "length_required", "Send a Content-Length header.")
    else:
        response = await call_next(request)
    for key, value in HEADERS.items():
        response.headers.setdefault(key, value)
    if settings.secure_cookies:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["X-Correlation-Id"] = cid
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
        route = request.scope.get("route")
        path, seconds = getattr(route, "path", "unmatched"), time.monotonic() - started
        if settings.metrics_token:
            metrics.observe(request.method, path, response.status_code, seconds)
        log.info("request", extra={
            "method": request.method, "route": path, "status": response.status_code,
            "ms": round(seconds * 1000),
        })  # fmt: skip
    return response


def _error(
    request: Request, status: int, code: str, message: str, details: Any = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details,
                      "correlation_id": correlation_id.get()}}  # fmt: skip
    headers = {}
    if status == 429 and isinstance(details, dict):
        headers["Retry-After"] = str(details.get("retry_after", 60))
    if request.url.path.startswith(scim.ROOT):  # this protocol has its own error format
        response = scim.error_body(status, code, message)
        response.headers.update(headers)
        return response
    return JSONResponse(json.loads(json.dumps(body, default=str)), status, headers)


@app.exception_handler(AppError)
def on_app_error(request: Request, exc: AppError) -> JSONResponse:
    return _error(request, exc.status, exc.code, exc.message, exc.details)


@app.exception_handler(RequestValidationError)
def on_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Do not echo the input: it can contain passwords or document data.
    items = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]}
             for e in exc.errors()]  # fmt: skip
    return _error(request, 422, "validation", "Check the highlighted values.", items)


@app.exception_handler(HTTPException)
def on_http(request: Request, exc: HTTPException) -> JSONResponse:
    return _error(request, exc.status_code, "http_error", str(exc.detail))


@app.exception_handler(IntegrityError)
def on_integrity(request: Request, exc: IntegrityError) -> JSONResponse:
    log.warning("constraint", extra={"constraint": getattr(exc.orig, "diag", None)
                                     and exc.orig.diag.constraint_name})  # fmt: skip
    return _error(
        request, 409, "conflict", "This conflicts with existing data. Reload and try again."
    )


@app.exception_handler(OperationalError)
def on_database(request: Request, exc: OperationalError) -> JSONResponse:
    log.error("database unavailable", exc_info=exc)
    return _error(
        request, 503, "database", "The service is busy or unavailable. Try again shortly."
    )


@app.exception_handler(Exception)
def on_unexpected(request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled error", exc_info=exc)
    return _error(request, 500, "internal", "Something went wrong. Use the reference to report it.")


@app.get("/health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def prometheus(request: Request) -> Response:
    given = request.headers.get("authorization", "")
    if not settings.metrics_token or not same(given, f"Bearer {settings.metrics_token}"):
        raise AppError(404, "not_found", "This page does not exist.")  # do not reveal that it does
    return Response(metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8",
                    headers={"Cache-Control": "no-store"})  # fmt: skip


@app.get("/health/ready", include_in_schema=False)
def ready() -> JSONResponse:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM alembic_version"))
    except Exception:
        return JSONResponse({"status": "database unavailable"}, 503)
    return JSONResponse({"status": "ok"})


for module in (
    auth,
    passkeys,
    documents,
    sending,
    signing,
    workflows,
    templates,
    reports,
    verify,
    platform,
    admin,
    legal,
    scim,
):
    app.include_router(module.router)

if settings.static_dir:
    root = Path(settings.static_dir).resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise AppError(404, "not_found", "This API route does not exist.")
        target = (root / path).resolve()
        if path and target.is_file() and target.is_relative_to(root):
            hashed = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
            return FileResponse(target, headers={"Cache-Control": cache})
        if path.startswith("assets/"):  # a tab that is older than the last update
            raise AppError(404, "not_found", "This file does not exist.")
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
