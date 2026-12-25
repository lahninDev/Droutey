# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build \
    && find dist -type f \( -name "*.js" -o -name "*.css" -o -name "*.html" -o -name "*.svg" -o -name "*.json" \) -size +1k \
       -exec gzip -9 -k {} \;

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.17 /uv /uvx /usr/local/bin/
ENV UV_COMPILE_BYTECODE=0 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    PATH="/app/backend/.venv/bin:$PATH"
RUN groupadd --gid 10001 droutey \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /home/droutey --shell /usr/sbin/nologin droutey
WORKDIR /app/backend
COPY --from=builder /app/backend/.venv /app/backend/.venv
COPY backend/alembic.ini /app/backend/alembic.ini
COPY backend/migrations /app/backend/migrations
COPY --from=frontend /src/frontend/dist /app/static
COPY docker/entrypoint.sh /usr/local/bin/droutey-entrypoint
RUN chmod 0755 /usr/local/bin/droutey-entrypoint

# SQLite data directory (ADR-034). A new named volume mounted here inherits this owner and mode.
RUN install -d -o 10001 -g 10001 -m 0700 /data

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

ENTRYPOINT ["/usr/local/bin/droutey-entrypoint"]
# Streams still open 10 s after SIGTERM are cut (and recorded as aborted) so the usage drain (≤ 5 s) finishes
# within the compose stop_grace_period (20 s) instead of being SIGKILLed mid-stream.
CMD ["uvicorn", "droutey.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers", "--timeout-graceful-shutdown", "10"]
