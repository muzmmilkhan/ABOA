# Builds Python services from the uv workspace: --build-arg SERVICE_PACKAGE=aboa-api
# (or a space-separated list). CMD/HEALTHCHECK default to the API; compose overrides them.
# Base images are build args so they can come from a registry mirror.
# Hardened further in Phase 5 (digest-pinned bases, SBOM, signing; LLD section 11).
ARG PYTHON_IMAGE=python:3.12-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
# The venv is built at its final path: console scripts (uvicorn, alembic) hard-code their
# interpreter path in the shebang, so a venv must not be moved after creation.
WORKDIR /src
COPY . .
# One or more workspace packages, space-separated (the runtime image bundles several services).
ARG SERVICE_PACKAGE=aboa-api
RUN --mount=type=cache,target=/root/.cache/uv \
    set -eu; args=""; for p in ${SERVICE_PACKAGE}; do args="$args --package $p"; done; \
    uv sync --frozen --no-dev --no-editable $args

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system app && useradd --system --gid app --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=2)"]
CMD ["python", "-m", "uvicorn", "--factory", "aboa_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
