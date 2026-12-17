# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.8.14 AS uv
FROM docker.io/library/python:3.12-slim-bookworm AS build
COPY --from=uv /uv /bin/
WORKDIR /app
ENV UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120 UV_CONCURRENT_DOWNLOADS=6
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY apps/api ./apps/api
COPY apps/dagster ./apps/dagster
COPY apps/web-contract ./apps/web-contract
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package cpdi-orchestration

FROM docker.io/library/python:3.12-slim-bookworm
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libgomp1 libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 \
    && rm -rf /var/lib/apt/lists/* && mkdir -p /app/history && chown 10001:10001 /app/history
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH HOME=/app/history DAGSTER_HOME=/app/history \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DAGSTER_DISABLE_TELEMETRY=1
USER 10001:10001
COPY deploy/thinker/jobs.py deploy/thinker/dagster.yaml /app/
CMD ["sh","-ec","umask 077; cp /app/dagster.yaml /app/history/dagster.yaml; dagster sensor start --start-all -f /app/jobs.py; exec dagster-daemon run -f /app/jobs.py"]
