# syntax=docker/dockerfile:1.7
ARG DIRECTORY_IMAGE=live-directory
FROM docker.io/library/node:22-bookworm-slim AS web-build
WORKDIR /workspace
COPY apps/web/package.json apps/web/package-lock.json apps/web/
RUN npm --prefix apps/web ci --no-audit --no-fund
COPY apps/web apps/web
COPY apps/web-contract apps/web-contract
COPY releases/native_stack_r1/data/geography releases/native_stack_r1/data/geography
ENV NEXT_PUBLIC_CPDI_API_BASE_URL=https://api.cpdi.internal
ENV NEXT_PUBLIC_CPDI_RELEASE_ID=traza-cloudflare-worker
RUN npm --prefix apps/web run build

FROM ghcr.io/astral-sh/uv:0.8.14 AS uv

FROM docker.io/library/python:3.12-slim-bookworm AS api-build
COPY --from=uv /uv /uvx /bin/
WORKDIR /app
ENV UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120 UV_CONCURRENT_DOWNLOADS=8 UV_CACHE_DIR=/root/.cache/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --no-install-workspace --package cpdi-api
COPY packages ./packages
COPY apps/api ./apps/api
COPY apps/dagster ./apps/dagster
COPY apps/web-contract ./apps/web-contract
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package cpdi-api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --inexact --package cpdi-source-web
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --inexact --package cpdi-parsers
RUN HOME=/app /app/.venv/bin/python -c \
    "import duckdb; c = duckdb.connect(); [c.execute(s) for s in ('INSTALL ducklake FROM core', 'INSTALL sqlite FROM core', 'INSTALL spatial FROM core', 'INSTALL fts FROM core')]; c.close()"

FROM docker.io/library/python:3.12-slim-bookworm AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates libgomp1 libstdc++6 libpango-1.0-0 libpangoft2-1.0-0 \
      libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 libffi8 shared-mime-info \
      fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 traza \
    && useradd -u 10001 -g 10001 -d /app -s /usr/sbin/nologin traza

WORKDIR /app
COPY --from=web-build /usr/local/bin/node /usr/local/bin/node
COPY --from=api-build --chown=10001:10001 /app/.venv /app/.venv
COPY --from=api-build --chown=10001:10001 /app/.duckdb /app/.duckdb
COPY --chown=10001:10001 templates/reports /app/templates/reports
COPY --chown=10001:10001 ops/__init__.py /app/ops/__init__.py
COPY --chown=10001:10001 ops/runtime /app/ops/runtime
COPY --chown=10001:10001 migrations /app/migrations
COPY --chown=10001:10001 scripts/run_local_demo.py /app/scripts/run_local_demo.py
COPY --chown=10001:10001 releases/native_stack_r1/data /app/releases/native_stack_r1/data
COPY --chown=10001:10001 deploy/cloudflare/container_runtime.py deploy/cloudflare/private_files.py /app/deploy/cloudflare/

ENV PATH=/app/.venv/bin:$PATH \
    HOME=/app \
    LANG=C.UTF-8 \
    CPDI_REPORT_TEMPLATE_DIR=/app/templates/reports \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=3000

RUN install -d -o 10001 -g 10001 -m 0700 /run/traza-jobs && mkdir -p /app/runtime && chown -R 10001:10001 /app/runtime && chown 10001:10001 /app
USER 10001:10001

# Keep compiled modules in the image instead of parsing on every cold boot.
RUN python -m compileall -q -j 2 /app/.venv/lib/python3.12/site-packages /app/ops /app/scripts /app/deploy
RUN python -c "import ops.runtime.organization_reads; import ops.runtime.ontology_coverage; import ops.runtime.company_directory; import ops.runtime.survey_reads; import ops.runtime.geo_population; import ops.runtime.retained_tables; import duckdb; duckdb.connect().execute('LOAD fts')" \
    && node --version \
    && python /app/deploy/cloudflare/container_runtime.py prewarm --skip-secop-fixtures

# Supply an accepted release image to reuse only the public company projection.
# Never copy runtime secrets, private state or a running host's data directory.
FROM runtime AS live-directory
RUN python -m ops.runtime.company_directory refresh --root /app/runtime/state/company-directory
FROM ${DIRECTORY_IMAGE} AS company-source

FROM runtime AS release
RUN mkdir -p -m 0700 /app/runtime/work/object-store /app/runtime/work/tenant-documents
COPY --from=company-source --chown=10001:10001 /app/runtime/state/company-directory/ /app/runtime/state/company-directory/
RUN chmod 700 /app/runtime/state/company-directory && \
    python -m ops.runtime.company_directory status --root /app/runtime/state/company-directory | \
    python -c "import json,sys,datetime as dt; v=json.load(sys.stdin); print(v); age=dt.datetime.now(dt.UTC)-dt.datetime.fromisoformat(v['observed_at']); sys.exit(0 if v['status']=='complete' and v['source_id']=='www.datos.gov.co:6cat-2gcs' and v['candidate_count'] > 0 and dt.timedelta(0) <= age <= dt.timedelta(days=2) else 1)"

COPY --from=web-build --chown=10001:10001 /workspace/apps/web/dist /app/apps/web/dist
COPY --chown=10001:10001 apps/web/server.mjs /app/apps/web/server.mjs
COPY --chown=10001:10001 api/cpdi-public.js /app/api/cpdi-public.js
COPY --chown=10001:10001 api/checkpoint.js /app/api/checkpoint.js
COPY --chown=10001:10001 api/cpdi-private.js /app/api/cpdi-private.js
COPY --chown=10001:10001 api/cpdi-geo.js /app/api/cpdi-geo.js
COPY --chown=10001:10001 api/cpdi-counterparty.js /app/api/cpdi-counterparty.js
EXPOSE 3000
ENTRYPOINT ["python", "/app/deploy/cloudflare/container_runtime.py", "serve"]
