"""P22 container image, Cloudflare Worker, and runtime contract tests."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLOUDFLARE = ROOT / "deploy" / "cloudflare"


def test_cloudflare_dockerfile_is_frozen_non_root_and_prewarmed() -> None:
    content = (CLOUDFLARE / "Dockerfile").read_text(encoding="utf-8")
    assert "uv sync --frozen --no-dev --no-editable" in content
    assert "--no-install-workspace" in content
    assert "uv sync --locked --no-dev --no-editable --package cpdi-api" in content
    assert "uv sync --locked --no-dev --no-editable --inexact --package cpdi-source-web" in content
    assert "uv sync --locked --no-dev --no-editable --inexact --package cpdi-parsers" in content
    for extension in ("ducklake", "sqlite", "spatial", "fts"):
        assert f"INSTALL {extension} FROM core" in content
    assert "import ops.runtime.retained_tables" in content
    assert "import ops.runtime.geo_population" in content
    assert "LOAD fts" in content
    assert "COPY --chown=10001:10001 migrations /app/migrations" in content
    assert "COPY --chown=10001:10001 templates/reports /app/templates/reports" in content
    assert (
        "COPY --chown=10001:10001 releases/native_stack_r1/data /app/releases/native_stack_r1/data"
        in content
    )
    assert "COPY --from=api-build --chown=10001:10001 /app/.duckdb /app/.duckdb" in content
    assert "CPDI_REPORT_TEMPLATE_DIR=/app/templates/reports" in content
    assert "HOME=/app" in content
    assert "uv pip install" not in content
    assert "pip install" not in content
    assert "USER 10001:10001" in content
    assert "container_runtime.py prewarm --skip-secop-fixtures" in content
    assert "ops.runtime.company_directory refresh" in content
    assert 'ENTRYPOINT ["python", "/app/deploy/cloudflare/container_runtime.py", "serve"]' in (
        content
    )
    assert "--mount=type=cache" in content


def test_cloudflare_wrangler_config_binds_vpc_origins_assets_and_r2_state() -> None:
    config = json.loads((CLOUDFLARE / "wrangler.jsonc").read_text(encoding="utf-8"))
    assert config["name"] == "traza"
    assert config["main"] == "src/index.ts"
    assert config["r2_buckets"] == [{"binding": "TRAZA_STATE", "bucket_name": "traza-state"}]
    assert config["assets"]["binding"] == "ASSETS"
    vpc_bindings = {item["binding"] for item in config["vpc_services"]}
    assert vpc_bindings == {"TRAZA_ORIGIN", "TRAZA_STANDBY"}

    worker_ts = (CLOUDFLARE / "src" / "index.ts").read_text(encoding="utf-8")
    assert "isPublicEvidenceKey" in worker_ts
    assert "publicEvidence" in worker_ts
    assert '!rawPath.startsWith("/v1/decisions/")' in worker_ts
    assert "CPDI_OIDC_ISSUER" in worker_ts

    evidence_ts = (CLOUDFLARE / "src" / "public-evidence.ts").read_text(encoding="utf-8")
    assert "evidence\\/v1\\/(?:buyer|contract|decision|procurement)\\/blob" in evidence_ts
    assert "cache\\/v1\\/(?:buyer|decision|procurement)\\/head" in evidence_ts
    assert "release\\/v1\\/6cat" in evidence_ts
    assert "rollup\\/v1\\/" in evidence_ts
    # Raw-NIT organization lookup projections must never be allowlisted in shared R2.
    assert "organization-lookup" not in evidence_ts

    continuity_ts = (CLOUDFLARE / "src" / "continuity.ts").read_text(encoding="utf-8")
    assert "isStandbyReadableKey" in continuity_ts


def test_cloudflare_runtime_keeps_api_on_loopback_and_secrets_private() -> None:
    runtime = (CLOUDFLARE / "container_runtime.py").read_text(encoding="utf-8")
    assert '"API_BIND_HOST": "127.0.0.1"' in runtime
    assert "0o600" in runtime
    assert "0o700" in runtime
    assert "deploy.cloudflare.container_runtime:public_app" in runtime
    assert "TRAZA_EVIDENCE_TOKEN_FILE" in runtime
    assert "TRAZA_ACTIVE_GENERATION_FILE" in runtime
    assert "CPDI_SOCRATA_APP_TOKEN_FILE" in runtime
    assert "_hydrate_r2_releases" in runtime

    thinker_dir_unit = (ROOT / "deploy/thinker/traza-directory.service").read_text(encoding="utf-8")
    thinker_rollup_unit = (ROOT / "deploy/thinker/traza-rollups.service").read_text(
        encoding="utf-8"
    )
    pegasus_dir_unit = (ROOT / "deploy/pegasus/traza-directory.service").read_text(encoding="utf-8")
    assert "role.py run-job directory-publish" in thinker_dir_unit
    assert "role.py run-job rollups-publish" in thinker_rollup_unit
    assert "WorkingDirectory=%h/apps/traza-standby" in pegasus_dir_unit
    assert "role.py run-job directory-hydrate" in pegasus_dir_unit


def test_public_and_private_gateways_enforce_cache_and_timeout_contracts() -> None:
    public_js = (ROOT / "api" / "cpdi-public.js").read_text(encoding="utf-8")
    assert '!path.startsWith("/v1/decisions/")' in public_js
    private_js = (ROOT / "api" / "cpdi-private.js").read_text(encoding="utf-8")
    assert "upstreamTimeoutMs" in private_js
    assert "105_000" in private_js
    assert "55_000" in private_js


def test_runtime_apps_select_polars_legacy_cpu_compatibility() -> None:
    for path in (ROOT / "apps/api/pyproject.toml", ROOT / "apps/dagster/pyproject.toml"):
        project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        assert "polars[rtcompat]>=1,<2" in project["dependencies"]


def test_secure_entrypoint_enforces_mode_0600_and_execvpe() -> None:
    entrypoint = (ROOT / "ops/runtime/secure_entrypoint.py").read_text(encoding="utf-8")
    assert "0o600" in entrypoint
    assert "os.execvpe" in entrypoint
