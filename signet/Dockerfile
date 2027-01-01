# syntax=docker/dockerfile:1
# Signet: one image for the web process, the worker and the migrations.
#   docker build -t signet .
FROM node:24-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4 AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS packages
WORKDIR /src
COPY backend/requirements.lock ./
RUN python -m venv /venv \
    && /venv/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements.lock

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS runtime
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin signet \
    && install -d -o signet -g signet /data
WORKDIR /app
COPY --from=packages /venv /venv
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY --from=frontend /src/dist ./static
COPY --chmod=0755 deploy/entrypoint.sh /entrypoint.sh
ENV PATH=/venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LC_ALL=C.UTF-8 \
    SIGNET_STATIC_DIR=/app/static \
    SIGNET_STORAGE_PATH=/data \
    PORT=8000
# Only for hosts that mount a disk owned by root, such as Render: with 0, the entrypoint prepares
# the disk and then gives up root for good, before any code of the application runs.
ARG SIGNET_IMAGE_USER=10001
USER ${SIGNET_IMAGE_USER}
EXPOSE 8000
# The worker has no port. Its orchestrator restarts it when the process ends.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health/ready',timeout=4)"]
ENTRYPOINT ["/entrypoint.sh"]
CMD ["web"]
