from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import yaml
from releases.native_stack_r1.release_bundle import _corpus_summary

from cpdi_api import export_openapi, schema_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import RunContext
from cpdi_lakehouse import DuckLakeRuntime
from cpdi_orchestration import export_graph_snapshot, validate_definitions_loadable

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class Clock:
    def now_utc(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def _canonical_evidence(payload: dict[str, object]) -> bytes:
    body = {key: value for key, value in payload.items() if key != "content_hash"}
    return (json.dumps(body, indent=2, sort_keys=True) + "\n").encode()


def _head() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def test_dependency_evidence_is_complete_current_and_topological() -> None:
    registry = json.loads(
        (ROOT / "spec/native-stack-r1/PACKAGE_REGISTRY.json").read_text(encoding="utf-8")
    )
    dependencies = registry["packages"][:-1]
    assert [item["id"] for item in dependencies] == [f"P{index:02d}" for index in range(25)]
    position = {item["id"]: index for index, item in enumerate(registry["packages"])}
    head = _head()
    for item in dependencies:
        package_id = item["id"]
        evidence_path = ROOT / "artifacts/verification/packages" / f"{package_id}.json"
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        assert evidence["package_id"] == package_id
        assert evidence["status"] == "pass"
        assert evidence["base_commit"] == evidence["result_commit"] == head
        assert all(command["exit_code"] == 0 for command in evidence["commands"])
        assert evidence["test_count"]["failed"] == 0
        assert evidence["content_hash"] == hashlib.sha256(_canonical_evidence(evidence)).hexdigest()
        assert all(position[dependency] < position[package_id] for dependency in item["depends_on"])


def test_openapi_and_dagster_producer_outputs_are_exact(tmp_path: Path) -> None:
    openapi = tmp_path / "openapi.json"
    graph = tmp_path / "dagster.json"
    openapi_hash = export_openapi(schema_app(), openapi)
    graph_hash = export_graph_snapshot(graph)
    assert openapi.read_bytes() == (ROOT / "apps/api/openapi-v1.json").read_bytes()
    assert openapi.read_bytes() == (ROOT / "apps/web-contract/openapi-v1.json").read_bytes()
    assert graph.read_bytes() == (ROOT / "apps/dagster/dagster-graph-v1.json").read_bytes()
    assert openapi_hash == hashlib.sha256(openapi.read_bytes()).hexdigest()
    assert graph_hash == hashlib.sha256(graph.read_bytes()).hexdigest()
    validate_definitions_loadable()


def test_runtime_topology_matches_frozen_registry() -> None:
    runtime = json.loads(
        (ROOT / "spec/native-stack-r1/RUNTIME_REGISTRY.json").read_text(encoding="utf-8")
    )
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    expected = [item["name"] for item in runtime["compose_services"]]
    assert set(compose["services"]) == set(expected)
    assert "nginx.service" in runtime["native_host_services"]
    assert "nginx" not in compose["services"]
    assert compose["services"]["api"]["ports"] == [
        "${CPDI_API_BIND_IP:-127.0.0.1}:${CPDI_API_HOST_PORT:-8000}:8000"
    ]
    assert compose["services"]["dagster-web"]["ports"] == ["127.0.0.1:3000:3000"]
    assert compose["services"]["dagster-code"].get("ports", []) == []
    assert compose["services"]["dagster-daemon"].get("ports", []) == []


def test_acceptance_overrides_only_logging_and_keeps_nginx_outside_compose() -> None:
    override = yaml.safe_load(
        (ROOT / "releases/native_stack_r1/compose.acceptance.yaml").read_text(encoding="utf-8")
    )
    assert set(override["services"]) == {
        "api",
        "dagster-code",
        "dagster-web",
        "dagster-daemon",
    }
    assert all(
        service == {"logging": {"driver": "local"}} for service in override["services"].values()
    )
    nginx = (ROOT / "releases/native_stack_r1/nginx.acceptance.conf").read_text(encoding="utf-8")
    assert "proxy_pass http://api:8000" in nginx
    assert "location ~ ^/(internal|admin|srv|state|cache|work)/ { return 404; }" in nginx


def test_catalog_and_app_migrations_from_empty_and_previous_state(tmp_path: Path) -> None:
    catalog = SQLiteCatalogState(
        tmp_path / "catalog.sqlite",
        clock=Clock(),
        id_factory=Ids(),
        migrations_dir=ROOT / "migrations/catalog",
        production=True,
    )
    assert [item.migration_id for item in catalog.initialize().applied] == ["p04_0001"]
    assert catalog.initialize().applied == []
    assert catalog.integrity_check().status == "pass"

    pepper = tmp_path / "pepper"
    pepper.write_text("p" * 64, encoding="utf-8")
    previous = tmp_path / "previous-app-migrations"
    previous.mkdir()
    shutil.copy2(
        ROOT / "migrations/app/p05_0001__identity_cases_reports_agent_audit.sql",
        previous,
    )
    previous_app = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=Clock(),
        id_factory=Ids(),
        pepper_file=pepper,
        migrations_dir=previous,
        production=True,
    )
    assert [item.migration_id for item in previous_app.initialize().applied] == ["p05_0001"]
    current_app = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=Clock(),
        id_factory=Ids(),
        pepper_file=pepper,
        migrations_dir=ROOT / "migrations/app",
        production=True,
    )
    assert [item.migration_id for item in current_app.initialize().applied] == ["p05_0002"]
    assert current_app.initialize().applied == []
    assert current_app.integrity_check().status == "pass"


def test_ducklake_migrations_from_empty_and_previous_state(tmp_path: Path) -> None:
    lake = DuckLakeRuntime(
        tmp_path / "ducklake.sqlite",
        tmp_path / "lake-data",
        table_contracts=[],
        approved_views=[],
        clock=Clock(),
        id_factory=Ids(),
        migrations_dir=ROOT / "migrations/ducklake",
        memory_limit_mb=256,
        threads=1,
        temporary_directory=tmp_path / "duckdb-tmp",
    )
    context = RunContext(
        trace_id="trace-p25-migration",
        pipeline_run_id="pipeline-p25-migration",
        package_id="P25",
        idempotency_key="p25-migration-v1",
        requested_by="release-integration",
    )
    first = lake.initialize(context)
    second = lake.initialize(context)
    assert [(item.migration_id, item.applied) for item in first] == [("p06_0001", True)]
    assert [(item.migration_id, item.applied) for item in second] == [("p06_0001", False)]
    assert lake.migration_runner.integrity_check().status == "pass"


def test_release_tree_contains_no_embedded_private_keys_or_tokens() -> None:
    forbidden = (
        b"-----BEGIN PRIVATE KEY-----",
        b"-----BEGIN OPENSSH PRIVATE KEY-----",
        b"Authorization: Bearer ",
        b"AKIA",
    )
    roots = [ROOT / "releases", ROOT / "ops", ROOT / "apps", ROOT / "packages"]
    for base in roots:
        for path in base.rglob("*"):
            if (
                not path.is_file()
                or "__pycache__" in path.parts
                or "tests" in path.relative_to(ROOT).parts
            ):
                continue
            payload = path.read_bytes()
            assert not any(marker in payload for marker in forbidden), path


def test_release_builder_requires_checksums_packages_and_supply_chain_evidence() -> None:
    builder = (ROOT / "releases/native_stack_r1/release_bundle.py").read_text(encoding="utf-8")
    for required in (
        "range(26)",
        "checksums.sha256",
        "RELEASE_ACCEPTANCE_EVIDENCE_MISSING",
        "RELEASE_SUPPLY_CHAIN_EVIDENCE_MISSING",
        "ReleaseEvidenceBuilder",
        "validate_bundle",
    ):
        assert required in builder


def test_live_acceptance_receipt_is_current_complete_and_hash_linked() -> None:
    acceptance = ROOT / "artifacts/p25-compose"
    receipt = json.loads((acceptance / "acceptance-result.json").read_text(encoding="utf-8"))
    assert receipt["git_commit"] == _head()
    assert receipt["release_id"] == "native-stack-r1-final"
    assert receipt["result"] == "technical_acceptance_passed_release_approval_blocked"
    assert receipt["runtime"]["compose_service_count"] == 4
    assert set(receipt["runtime"]["compose_services"].values()) == {"healthy"}
    expected = {
        "tls_readiness": ("ready.json", 200),
        "authenticated_catalog": ("catalog.json", 200),
        "analytical_query_fail_closed": ("query-failclosed.json", 503),
        "internal_route_blocked": ("internal-blocked.txt", 404),
    }
    for key, (filename, status) in expected.items():
        probe = receipt["probes"][key]
        assert probe["receipt"] == filename
        assert probe["http_status"] == status
        assert probe["sha256"] == hashlib.sha256((acceptance / filename).read_bytes()).hexdigest()
    assert receipt["supply_chain"]["repository_secret_findings"] == 0
    assert receipt["supply_chain"]["sec_023"] == "passed_zero_critical_high"


def test_release_corpus_summary_uses_the_verified_registry_contract() -> None:
    registry = json.loads(
        (ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json").read_text(
            encoding="utf-8"
        )
    )
    assert _corpus_summary(registry) == {
        "registry_sha256": "69c40a2cec2e04bd25fec9802a3d46bbf6b19af6a322f60f7dd9b4daca22f0c6",
        "dataset_count": 213,
        "row_count": 32_305_529,
        "parquet_bytes": 2_549_978_772,
        "promotion_state": "external_bronze_only",
    }
