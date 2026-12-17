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
    assert "python -m ops.runtime.company_directory refresh" in content
    assert 'ENTRYPOINT ["python", "/app/deploy/cloudflare/container_runtime.py", "serve"]' in (
        content
    )
    assert "--mount=type=cache" in content


def test_cloudflare_wrangler_config_binds_vpc_origins_and_r2_state() -> None:
    config = json.loads((CLOUDFLARE / "wrangler.jsonc").read_text(encoding="utf-8"))
    assert config["name"] == "traza"
    assert config["main"] == "src/index.ts"
    assert config["r2_buckets"] == [{"binding": "TRAZA_STATE", "bucket_name": "traza-state"}]
    vpc_bindings = {item["binding"] for item in config["vpc_services"]}
    assert vpc_bindings == {"TRAZA_ORIGIN", "TRAZA_STANDBY"}
    assert config["assets"]["binding"] == "ASSETS"
    worker_ts = (CLOUDFLARE / "src" / "index.ts").read_text(encoding="utf-8")
    assert 'const CHECKPOINT = "state/checkpoint-v2.zip"' in worker_ts
    assert "authorizedSupervisor" in worker_ts
    assert "CPDI_OIDC_ISSUER" in worker_ts
    assert "R2_BRIDGE_UNAVAILABLE" in worker_ts


def test_cloudflare_runtime_keeps_api_on_loopback_and_secrets_private() -> None:
    runtime = (CLOUDFLARE / "container_runtime.py").read_text(encoding="utf-8")
    assert '"API_BIND_HOST": "127.0.0.1"' in runtime
    assert "0o600" in runtime
    assert "0o700" in runtime
    assert "from ops.runtime.api_entrypoint import app" in runtime
    assert '"--host",\n                            "127.0.0.1",' in runtime


def test_runtime_apps_select_polars_legacy_cpu_compatibility() -> None:
    for path in (ROOT / "apps/api/pyproject.toml", ROOT / "apps/dagster/pyproject.toml"):
        project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        assert "polars[rtcompat]>=1,<2" in project["dependencies"]


def test_secure_entrypoint_enforces_mode_0600_and_execvpe() -> None:
    entrypoint = (ROOT / "ops/runtime/secure_entrypoint.py").read_text(encoding="utf-8")
    assert "0o600" in entrypoint
    assert "os.execvpe" in entrypoint
