# syntax=docker/dockerfile:1.7
#
# Multi-stage build:
#   builder: resolves the locked dependencies with uv into /opt/venv (dependencies are cached in their
#            own layer, so a code-only change rebuilds in seconds)
#   runtime: slim Python plus the venv only; no compiler, no uv, no source tree, non-root user
#
# Build:  docker build -t api-ingest --build-arg VERSION=$(git describe --tags --always) .
# Run:    docker run --rm -p 8000:8000 --read-only --tmpfs /tmp api-ingest

ARG PYTHON_VERSION=3.15

# --------------------------------------------------------------------------------------------------- #
FROM python:${PYTHON_VERSION}-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# 1) Dependencies only: this layer is reused until pyproject.toml or uv.lock change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --locked --no-dev --no-install-project --extra redis

# 2) The application itself, installed as a regular (non-editable) package into the venv.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --extra redis

# --------------------------------------------------------------------------------------------------- #
FROM python:${PYTHON_VERSION}-slim AS runtime

ARG VERSION=dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="api-ingest" \
      org.opencontainers.image.description="Pluggable third-party API ingestion and processing service" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.licenses="MIT"

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000

# Fixed, non-root UID/GID so Kubernetes can enforce runAsNonRoot with a matching runAsUser.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

COPY --from=builder /opt/venv /opt/venv

USER 10001:10001
EXPOSE 8000

# For plain `docker run`. Orchestrators such as Kubernetes use /healthz and /readyz as probes instead.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]

ENTRYPOINT ["python", "-m", "api_ingest"]
