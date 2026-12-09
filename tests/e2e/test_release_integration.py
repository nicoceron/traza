from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from cpdi_api import export_openapi, schema_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import RunContext
from cpdi_lakehouse import DuckLakeRuntime
from cpdi_orchestration import export_graph_snapshot, validate_definitions_loadable

ROOT = Path(__file__).resolve().parents[2]
KUBERNETES = ROOT / "ops" / "kubernetes"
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


def _kubernetes(name: str) -> list[dict[str, Any]]:
    return [
        item
        for item in yaml.safe_load_all((KUBERNETES / name).read_text(encoding="utf-8"))
        if isinstance(item, dict)
    ]


@pytest.mark.release_evidence
def test_dependency_evidence_is_complete_current_and_topological() -> None:
    registry = json.loads(
        (ROOT / "spec/native-stack-r1/PACKAGE_REGISTRY.json").read_text(encoding="utf-8")
    )
    dependencies = registry["packages"][:-1]
    assert [item["id"] for item in dependencies] == [f"P{index:02d}" for index in range(25)]
    position = {item["id"]: index for index, item in enumerate(registry["packages"])}
    head = _head()
    evidence_root = ROOT / "artifacts/verification/packages"
    assert evidence_root.is_dir(), "RELEASE_PACKAGE_EVIDENCE_MISSING"
    for item in dependencies:
        package_id = item["id"]
        evidence_path = evidence_root / f"{package_id}.json"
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
    assert openapi.read_bytes() == (ROOT / "apps/api/openapi-current.json").read_bytes()
    assert openapi.read_bytes() == (ROOT / "apps/web-contract/openapi-current.json").read_bytes()
    assert graph.read_bytes() == (ROOT / "apps/dagster/dagster-graph-v1.json").read_bytes()
    assert openapi_hash == hashlib.sha256(openapi.read_bytes()).hexdigest()
    assert graph_hash == hashlib.sha256(graph.read_bytes()).hexdigest()
    validate_definitions_loadable()


def test_runtime_topology_matches_frozen_registry() -> None:
    runtime = json.loads(
        (ROOT / "spec/native-stack-r1/RUNTIME_REGISTRY.json").read_text(encoding="utf-8")
    )
    extension = json.loads(
        (ROOT / "ops/runtime-product-extension.json").read_text(encoding="utf-8")
    )
    assert extension["extends"] == "spec/native-stack-r1/RUNTIME_REGISTRY.json"
    assert extension["state_ownership_change"] is extension["scheduler_change"] is False
    frozen_names = {item["name"] for item in runtime["compose_services"]}
    additive_names = {item["name"] for item in extension["runtime_listeners"]}
    assert frozen_names.isdisjoint(additive_names)
    pods = {
        item["metadata"]["name"]: item["spec"]["template"]["spec"]
        for name in ("api.yaml", "dagster.yaml")
        for item in _kubernetes(name)
        if item["kind"] == "Deployment"
    }
    containers = {item["name"]: item for pod in pods.values() for item in pod["containers"]}
    assert set(containers) == (frozen_names | additive_names) - {"litestream"}
    for listener in extension["runtime_listeners"]:
        actual = containers[listener["name"]]
        reference = containers[listener["same_configuration_as"]]
        assert listener["public"] is False
        assert listener["container_port"] == 8001
        assert set(listener["configuration"]) == {
            "container",
            "deployment",
            "secret_storage",
            "entrypoint",
        }
        assert listener["configuration"]["container"] == listener["name"]
        assert listener["configuration"]["deployment"] == listener["same_configuration_as"]
        assert pods["cpdi-api"]["containers"] == [reference, actual]
        assert actual["ports"] == [
            {"name": "internal", "containerPort": listener["container_port"], "protocol": "TCP"}
        ]
        assert actual["command"] == listener["configuration"]["entrypoint"]
        for field in ("image", "env", "envFrom"):
            assert actual[field] == reference[field]
        mounts, reference_mounts = actual["volumeMounts"], reference["volumeMounts"]
        assert mounts[:-1] == reference_mounts[:-1]
        assert mounts[-1]["mountPath"] == reference_mounts[-1]["mountPath"]
        assert mounts[-1]["name"] != reference_mounts[-1]["name"]
    assert extension["internal_callback_url"] == "http://api:8001"
    configuration = next(
        item["data"]
        for item in _kubernetes("config.yaml")
        if item["metadata"]["name"] == "cpdi-runtime"
    )
    assert configuration["INTERNAL_CALLBACK_URL"] == extension["internal_callback_url"]
    services = [
        item
        for name in ("api.yaml", "dagster.yaml")
        for item in _kubernetes(name)
        if item["kind"] == "Service"
    ]
    assert all(item["spec"]["type"] == "ClusterIP" for item in services)
    k8s_service = extension["kubernetes_service"]
    api_service = next(
        item
        for item in services
        if item["metadata"]["namespace"] == k8s_service["namespace"]
        and item["metadata"]["name"] == k8s_service["name"]
    )
    assert api_service["spec"]["type"] == "ClusterIP"
    assert any(port["port"] == k8s_service["port"] for port in api_service["spec"]["ports"])
    assert all("hostNetwork" not in pod for pod in pods.values())


def test_catalog_and_app_migrations_from_empty_and_previous_state(tmp_path: Path) -> None:
    catalog = SQLiteCatalogState(
        tmp_path / "catalog.sqlite",
        clock=Clock(),
        id_factory=Ids(),
        migrations_dir=ROOT / "migrations/catalog",
        production=True,
    )
    assert [item.migration_id for item in catalog.initialize().applied] == [
        "p04_0001",
        "p04_0002",
        "p04_0003",
    ]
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
    upgraded = current_app.initialize()
    assert [item.migration_id for item in upgraded.applied] == [
        "p05_0002",
        "p05_0003",
        "p05_0004",
        "p05_0005",
        "p05_0006",
        "p05_0007",
        "p05_0008",
        "p05_0009",
        "p05_0010",
        "p05_0011",
        "p05_0012",
        "p05_0013",
        "p05_0014",
        "p05_0015",
        "p05_0016",
        "p05_0017",
        "p05_0018",
        "p05_0019",
        "p05_0020",
        "p05_0021",
        "p05_0022",
        "p05_0023",
        "p05_0024",
        "p05_0025",
        "p05_0026",
        "p05_0027",
        "p05_0028",
        "p05_0029",
        "p05_0030",
        "p05_0031",
        "p05_0032",
        "p05_0033",
        "p05_0034",
        "p05_0035",
        "p05_0036",
        "p05_0037",
        "p05_0038",
    ]
    assert upgraded.prior_version == "p05_0001"
    assert upgraded.current_version == "p05_0038"
    assert upgraded.checksum_verified is True
    assert current_app.initialize().applied == []
    assert current_app.integrity_check().status == "pass"
    with current_app._database.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM cases_active_quarantine").fetchone()[0] == 0
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name = 'cases_quarantine_event'"
            ).fetchone()[0]
            == "cases_quarantine_event"
        )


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
    generated_or_vendor_parts = {"__pycache__", "dist", "node_modules"}
    for base in roots:
        for path in base.rglob("*"):
            relative_parts = path.relative_to(ROOT).parts
            if (
                not path.is_file()
                or generated_or_vendor_parts.intersection(relative_parts)
                or "tests" in relative_parts
            ):
                continue
            payload = path.read_bytes()
            assert not any(marker in payload for marker in forbidden), path


def test_current_local_supply_chain_is_hash_linked_and_explicitly_not_releasable() -> None:
    source = ROOT / "artifacts/production-acceptance-20260827/supply-chain"
    manifest_path = source / "manifest.json"
    if not manifest_path.is_file():
        pytest.skip("operator-generated local supply-chain evidence is absent")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["production_registry_digest_status"] == "not_available"
    assert manifest["result"] == "local_supply_chain_acceptance_passed_registry_release_pending"
    assert manifest["repository_secret_scan"]["findings"] == 0
    for name, evidence in manifest["images"].items():
        assert evidence["critical"] == evidence["high"] == 0
        assert (
            evidence["sbom_sha256"]
            == hashlib.sha256((source / f"{name}.sbom.cdx.json").read_bytes()).hexdigest()
        )
        assert (
            evidence["trivy_sha256"]
            == hashlib.sha256((source / f"{name}.trivy.json").read_bytes()).hexdigest()
        )


def test_release_corpus_registry_matches_the_verified_contract() -> None:
    registry = json.loads(
        (ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json").read_text(
            encoding="utf-8"
        )
    )
    summary = {
        key: registry[key]
        for key in ("registry_sha256", "dataset_count", "row_count", "parquet_bytes")
    }
    assert summary == {
        "registry_sha256": "69c40a2cec2e04bd25fec9802a3d46bbf6b19af6a322f60f7dd9b4daca22f0c6",
        "dataset_count": 213,
        "row_count": 32_305_529,
        "parquet_bytes": 2_549_978_772,
    }
