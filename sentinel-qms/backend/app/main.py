"""FastAPI application factory for the Sentinel QMS API."""

from __future__ import annotations

import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import FileResponse, Response

from app import __version__
from app.api import api_router
from app.core.config import settings
from app.core.database import engine
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import (
    RateLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from app.services import scheduler

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the background scheduler on boot; stop it on shutdown."""
    scheduler.start()
    try:
        yield
    finally:
        scheduler.stop()


OPENAPI_DESCRIPTION = """
Sentinel QMS — Enterprise Quality Management System API.

Standards-aligned (AS9100D / ISO 9001 / 21 CFR Part 11) quality management for
aerospace, manufacturing, and U.S. Department of Defense programs. Deployable to
AWS GovCloud and Azure Government.

Modules: Document Control, Nonconformance (NCR/MRB), CAPA (8D), Audits,
Supplier Quality (SCAR/ASL), Calibration, Training & Competency, Engineering
Change, Risk, Inspection & First Article (AS9102), Management Review, and
Customer Complaints (RMA).
"""


def create_app() -> FastAPI:
    configure_logging()

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=__version__,
        description=OPENAPI_DESCRIPTION,
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
        contact={"name": "Sentinel QMS Team"},
        license_info={"name": "Proprietary"},
        lifespan=lifespan,
    )

    # Middleware (executed bottom-up: security headers wrap, context is outermost).
    app.add_middleware(SecurityHeadersMiddleware)
    if settings.RATE_LIMIT_ENABLED:
        # Added after SecurityHeaders but before RequestContext so the limiter
        # runs with a request id already assigned (for the 429 problem body).
        # RATE_LIMIT_PER_MINUTE is a per-MINUTE budget; scale it to the actual
        # fixed window so the configured number always means "per minute"
        # regardless of RATE_LIMIT_WINDOW_SECONDS (otherwise a non-60s window
        # silently changes the effective rate).
        window_seconds = settings.RATE_LIMIT_WINDOW_SECONDS
        per_window_limit = max(1, round(settings.RATE_LIMIT_PER_MINUTE * window_seconds / 60))
        app.add_middleware(
            RateLimitMiddleware,
            limit=per_window_limit,
            window_seconds=window_seconds,
            redis_url=settings.REDIS_URL or None,
        )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    if settings.METRICS_ENABLED:
        # Outermost timing wrapper: captures total latency and final status for
        # every request (including 4xx/5xx from inner middleware).
        from app.core.metrics import MetricsMiddleware

        app.add_middleware(MetricsMiddleware, metrics_path=settings.METRICS_PATH)

    register_exception_handlers(app)

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/health", tags=["system"])
    def health() -> dict:
        """Liveness/readiness probe: reports DB connectivity and version."""
        db_ok = True
            try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001
            db_ok = False
            # Public endpoint: driver errors can name hosts and users, so log them only.
            logger.exception("Health check: database is unreachable")
        status_str = "ok" if db_ok else "degraded"
        return {
            "status": status_str,
            "version": __version__,
            "environment": settings.ENVIRONMENT,
            "database": {"connected": db_ok},
        }

    if settings.METRICS_ENABLED:
        _register_metrics(app)

    static_dir = os.path.abspath(settings.STATIC_DIR)
    if settings.SERVE_FRONTEND and os.path.isdir(static_dir):
        _mount_spa(app, static_dir)
    else:

        @app.get("/", tags=["system"])
        def root() -> dict:
            return {
                "name": settings.PROJECT_NAME,
                "version": __version__,
                "docs": "/docs",
                "api": settings.API_V1_PREFIX,
            }

    return app


def _register_metrics(app: FastAPI) -> None:
    """Expose a Prometheus text exposition at ``settings.METRICS_PATH``.

    Optionally gated by a bearer token (``METRICS_TOKEN``) so the endpoint can be
    reached only by the scraper. The path lives outside the API prefix, so it is
    exempt from the rate limiter.
    """
    from app.core.metrics import CONTENT_TYPE, REGISTRY

    @app.get(settings.METRICS_PATH, include_in_schema=False)
    def metrics(request: Request) -> Response:
        token = settings.METRICS_TOKEN
        if token:
            header = request.headers.get("Authorization", "")
            presented = header[7:] if header.startswith("Bearer ") else ""
            if not presented or not secrets.compare_digest(presented, token):
                return Response(status_code=401, content="unauthorized")
        return Response(content=REGISTRY.render(), media_type=CONTENT_TYPE)


def _mount_spa(app: FastAPI, static_dir: str) -> None:
    """Serve the built React SPA from this process (single-service mode).

    Hashed assets are served from ``/assets``; every other non-API path falls
    back to ``index.html`` so client-side routes work on hard refresh.
    """
    assets_dir = os.path.join(static_dir, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    index_file = os.path.join(static_dir, "index.html")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> FileResponse:
        # Let unmatched API routes return a normal JSON 404, not the SPA shell.
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = os.path.normpath(os.path.join(static_dir, full_path))
        if full_path and candidate.startswith(static_dir) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(index_file)


app = create_app()
