"""TypeScript client, browser environment, fixtures, and CORS tests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from web_contract import validate_browser_environment

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "apps/web-contract"


def test_typescript_client_compiles_strictly() -> None:
    result = subprocess.run(
        ["npm", "run", "typecheck"],
        cwd=WEB,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_client_exposes_exact_frozen_method_vocabulary() -> None:
    source = (WEB / "client/client.ts").read_text(encoding="utf-8")
    methods = (
        "catalogSearch",
        "catalogGetAsset",
        "documentSearch",
        "geographyList",
        "geographyProfile",
        "entitySearch",
        "entityGet",
        "metricList",
        "metricRun",
        "queryExecute",
        "reportCreate",
        "reportGet",
        "caseList",
        "caseCreate",
        "caseAddNote",
        "anomalyList",
        "anomalyReview",
        "agentRun",
        "agentGet",
    )
    assert all(f"{name} =" in source for name in methods)
    assert "reportArtifact(" in source
    assert "agentStream(" in source


def test_browser_client_never_uses_persistent_or_cookie_credentials() -> None:
    source = "\n".join(path.read_text(encoding="utf-8") for path in (WEB / "client").glob("*.ts"))
    for forbidden in (
        "localStorage",
        "sessionStorage",
        "indexedDB",
        'credentials: "include"',
        "document.cookie",
        "OPENAI_API_KEY",
        "S3_",
        "INTERNAL_CALLBACK_SECRET",
    ):
        assert forbidden not in source
    assert 'credentials: "omit"' in source
    assert "MemoryBearerToken" in source


def test_browser_client_does_not_send_headers_outside_the_cors_contract() -> None:
    source = (WEB / "client/client.ts").read_text(encoding="utf-8")
    assert "X-CPDI-Release-ID" not in source


def test_production_browser_environment_is_exact() -> None:
    result = validate_browser_environment(
        {
            "NEXT_PUBLIC_CPDI_API_BASE_URL": "https://api.example.invalid/",
            "NEXT_PUBLIC_CPDI_RELEASE_ID": "r1",
        },
        production=True,
    )
    assert result.api_base_url == "https://api.example.invalid"
    assert result.release_id == "r1"


@pytest.mark.parametrize(
    "environment",
    [
        {
            "NEXT_PUBLIC_CPDI_API_BASE_URL": "https://api.example.invalid",
            "NEXT_PUBLIC_CPDI_RELEASE_ID": "r1",
            "NEXT_PUBLIC_OPENAI_API_KEY": "forbidden",
        },
        {
            "NEXT_PUBLIC_CPDI_API_BASE_URL": "http://api.example.invalid",
            "NEXT_PUBLIC_CPDI_RELEASE_ID": "r1",
        },
        {
            "NEXT_PUBLIC_CPDI_API_BASE_URL": "https://user:password@api.example.invalid",
            "NEXT_PUBLIC_CPDI_RELEASE_ID": "r1",
        },
    ],
)
def test_browser_environment_rejects_secrets_insecure_and_credentialed_urls(
    environment: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        validate_browser_environment(environment, production=True)


def test_cors_matrix_matches_p20_boundary() -> None:
    matrix = json.loads((WEB / "fixtures/cors-matrix.json").read_text(encoding="utf-8"))
    assert matrix["allow_credentials"] is False
    assert matrix["allowed_methods"] == ["GET", "POST", "OPTIONS"]
    assert matrix["allowed_headers"] == [
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "If-None-Match",
        "X-Purpose-Code",
        "X-Request-ID",
        "X-Trace-ID",
    ]
    cases = {(item["origin"], item["api"]): item for item in matrix["cases"]}
    assert cases[("https://app.example.invalid", "production")]["allowed"] is True
    assert cases[("https://preview.example.invalid", "production")]["allowed"] is False
    assert cases[("https://attacker.example.invalid", "production")]["allowed"] is False


def test_contract_fixtures_cover_required_frontend_flows() -> None:
    fixtures = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in (WEB / "fixtures").glob("*.json")
    }
    assert set(fixtures) == {
        "agent-stream",
        "cors-matrix",
        "cursor-page",
        "decision-result-v3",
        "error-envelope",
        "evidence-link",
        "report-download",
    }
    assert fixtures["cursor-page"]["next_cursor"]
    assert fixtures["error-envelope"]["error"]["safe_message"]
    assert fixtures["evidence-link"]["source_revision_id"]
    assert fixtures["report-download"]["content_type"] == "application/pdf"
    assert fixtures["agent-stream"]["invented_sse_route"] is False


def test_cutover_preserves_client_code_path() -> None:
    cutover = (ROOT / "docs/web-integration/CUTOVER.md").read_text(encoding="utf-8")
    readme = (ROOT / "docs/web-integration/README.md").read_text(encoding="utf-8")
    assert "does not change" in cutover
    assert "Full (strict)" in cutover
    assert "localStorage" in readme and "bearer" in readme.casefold()
    assert "instead of inventing an API" in readme
