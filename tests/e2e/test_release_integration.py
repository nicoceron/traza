from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from releases.native_stack_r1.release_bundle import (
    EXPECTED_ACCEPTANCE_EVIDENCE,
    EXPECTED_ACCEPTANCE_PROBES,
    EXPECTED_SUPPLY_CHAIN_EVIDENCE,
    VEX_FILENAME,
    VEX_PRODUCT_PURL,
    VEX_VULNERABILITY_ID,
    _copy_acceptance_evidence,
    _copy_supply_chain_evidence,
    _corpus_summary,
    _recovery_evidence_ref,
)

from cpdi_api import export_openapi, schema_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import RunContext
from cpdi_lakehouse import DuckLakeRuntime
from cpdi_orchestration import export_graph_snapshot, validate_definitions_loadable

ROOT = Path(__file__).resolve().parents[2]


class _ComposeLoader(yaml.SafeLoader):
    pass


_ComposeLoader.add_constructor("!reset", lambda loader, node: None)
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
IMAGE_DIGESTS = {
    "api": f"sha256:{'a' * 64}",
    "dagster": f"sha256:{'b' * 64}",
    "litestream": f"sha256:{'c' * 64}",
}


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
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    production = yaml.load(
        (ROOT / "compose.production.yaml").read_text(encoding="utf-8"),
        Loader=_ComposeLoader,  # noqa: S506 - SafeLoader subclass only adds Compose !reset
    )
    extension = json.loads(
        (ROOT / "ops/runtime-product-extension.json").read_text(encoding="utf-8")
    )
    assert extension["extends"] == "spec/native-stack-r1/RUNTIME_REGISTRY.json"
    assert extension["state_ownership_change"] is extension["scheduler_change"] is False
    frozen_names = {item["name"] for item in runtime["compose_services"]}
    additive_names = {item["name"] for item in extension["compose_services"]}
    assert frozen_names.isdisjoint(additive_names)
    assert set(compose["services"]) | set(production["services"]) == frozen_names | additive_names
    for service in extension["compose_services"]:
        actual = compose["services"][service["name"]]
        reference = compose["services"][service["same_configuration_as"]]
        assert service["public"] is False
        assert service["container_port"] == 8001
        assert set(service["configuration"]) == {
            "ports",
            "networks",
            "network_mode",
            "depends_on",
            "entrypoint",
        }
        assert {key: actual.get(key) for key in service["configuration"]} == service[
            "configuration"
        ]
        assert actual["ports"] == actual["networks"] == []
        assert actual["network_mode"] == "service:api" and reference["networks"] == ["backend"]
        for field in ("image", "build", "environment", "secrets", "volumes", "tmpfs"):
            assert actual[field] == reference[field]
        assert (
            production["services"][service["name"]]
            == production["services"][service["same_configuration_as"]]
        )
    for name, updates in extension["compose_service_updates"].items():
        assert name in frozen_names
        assert {key: compose["services"][name].get(key) for key in updates} == updates
    assert extension["internal_callback_url"] == "http://api:8001"
    assert f"INTERNAL_CALLBACK_URL={extension['internal_callback_url']}" in (
        ROOT / "ops/env/production.env"
    ).read_text(encoding="utf-8")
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


def test_release_builder_requires_checksums_packages_and_supply_chain_evidence() -> None:
    builder = (ROOT / "releases/native_stack_r1/release_bundle.py").read_text(encoding="utf-8")
    for required in (
        "range(26)",
        "checksums.sha256",
        "RELEASE_ACCEPTANCE_EVIDENCE_MISSING",
        "RELEASE_SUPPLY_CHAIN_EVIDENCE_MISSING",
        "RELEASE_ACCEPTANCE_IMAGE_DIGEST_MISMATCH",
        "RELEASE_SUPPLY_CHAIN_IMAGE_DIGEST_MISMATCH",
        "ReleaseEvidenceBuilder",
        "validate_bundle",
    ):
        assert required in builder
    assert EXPECTED_SUPPLY_CHAIN_EVIDENCE == {
        "CVE-2026-22020.openvex.json",
        "api.sbom.cdx.json",
        "dagster.sbom.cdx.json",
        "litestream.sbom.cdx.json",
        "api.trivy.json",
        "dagster.trivy.json",
        "litestream.trivy.json",
        "gitleaks-reviewed.json",
        "gitleaks-working-tree-reviewed.json",
        "gitleaks.toml",
        "manifest.json",
    }


def _supply_chain_fixture(path: Path, *, registry_status: str = "available") -> None:
    path.mkdir()
    vex = path / VEX_FILENAME
    shutil.copy2(ROOT / "ops/security/vex" / VEX_FILENAME, vex)
    images: dict[str, object] = {}
    for name, digest in IMAGE_DIGESTS.items():
        sbom = path / f"{name}.sbom.cdx.json"
        sbom.write_text('{"bomFormat":"CycloneDX"}\n', encoding="utf-8")
        scan = path / f"{name}.trivy.json"
        scan.write_text('{"Results":[]}\n', encoding="utf-8")
        images[name] = {
            "registry_digest": digest,
            "sbom_sha256": hashlib.sha256(sbom.read_bytes()).hexdigest(),
            "trivy_sha256": hashlib.sha256(scan.read_bytes()).hexdigest(),
            "critical": 0,
            "high": 0,
        }
    for name in ("gitleaks-reviewed.json", "gitleaks-working-tree-reviewed.json"):
        (path / name).write_text("[]\n", encoding="utf-8")
    (path / "gitleaks.toml").write_text('title = "fixture"\n', encoding="utf-8")
    secret_scan = {
        "reviewed_report_sha256": hashlib.sha256(
            (path / "gitleaks-reviewed.json").read_bytes()
        ).hexdigest(),
        "working_tree_report_sha256": hashlib.sha256(
            (path / "gitleaks-working-tree-reviewed.json").read_bytes()
        ).hexdigest(),
        "config_sha256": hashlib.sha256((path / "gitleaks.toml").read_bytes()).hexdigest(),
        "findings": 0,
    }
    (path / "manifest.json").write_text(
        json.dumps(
            {
                "production_registry_digest_status": registry_status,
                "images": images,
                "repository_secret_scan": secret_scan,
                "vex": {
                    "filename": VEX_FILENAME,
                    "product_purl": VEX_PRODUCT_PURL,
                    "sha256": hashlib.sha256(vex.read_bytes()).hexdigest(),
                    "status": "not_affected",
                    "vulnerability_id": VEX_VULNERABILITY_ID,
                },
            }
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize("missing", sorted(EXPECTED_SUPPLY_CHAIN_EVIDENCE))
def test_release_builder_fails_closed_when_supply_chain_evidence_is_missing(
    tmp_path: Path, missing: str
) -> None:
    source = tmp_path / "supply-chain"
    source.mkdir()
    for name in EXPECTED_SUPPLY_CHAIN_EVIDENCE - {missing}:
        (source / name).write_text("evidence\n", encoding="utf-8")

    with pytest.raises(ValueError, match="RELEASE_SUPPLY_CHAIN_EVIDENCE_MISSING"):
        _copy_supply_chain_evidence(
            source,
            tmp_path / "bundle",
            image_digests=IMAGE_DIGESTS,
        )


def test_release_builder_copies_complete_supply_chain_evidence(tmp_path: Path) -> None:
    source = tmp_path / "supply-chain"
    _supply_chain_fixture(source)

    output = tmp_path / "bundle"
    _copy_supply_chain_evidence(source, output, image_digests=IMAGE_DIGESTS)

    assert {path.name for path in (output / "supply-chain").iterdir()} == set(
        EXPECTED_SUPPLY_CHAIN_EVIDENCE
    )

    (source / "unreviewed-extra.txt").write_text("not accepted\n", encoding="utf-8")
    with pytest.raises(ValueError, match="RELEASE_SUPPLY_CHAIN_EVIDENCE_UNEXPECTED"):
        _copy_supply_chain_evidence(
            source,
            tmp_path / "bundle-extra",
            image_digests=IMAGE_DIGESTS,
        )


def test_release_builder_rejects_invalid_or_unlinked_vex(tmp_path: Path) -> None:
    invalid_source = tmp_path / "invalid-vex"
    _supply_chain_fixture(invalid_source)
    vex_path = invalid_source / VEX_FILENAME
    vex = json.loads(vex_path.read_text(encoding="utf-8"))
    vex["statements"][0]["status"] = "affected"
    vex_path.write_text(json.dumps(vex), encoding="utf-8")
    with pytest.raises(ValueError, match="RELEASE_SUPPLY_CHAIN_VEX_INVALID"):
        _copy_supply_chain_evidence(
            invalid_source,
            tmp_path / "invalid-vex-bundle",
            image_digests=IMAGE_DIGESTS,
        )

    unlinked_source = tmp_path / "unlinked-vex"
    _supply_chain_fixture(unlinked_source)
    manifest_path = unlinked_source / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["vex"]["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="RELEASE_SUPPLY_CHAIN_VEX_HASH_MISMATCH"):
        _copy_supply_chain_evidence(
            unlinked_source,
            tmp_path / "unlinked-vex-bundle",
            image_digests=IMAGE_DIGESTS,
        )


def test_release_builder_rejects_unavailable_or_mismatched_registry_digests(
    tmp_path: Path,
) -> None:
    unavailable = tmp_path / "unavailable"
    _supply_chain_fixture(unavailable, registry_status="not_available")
    with pytest.raises(ValueError, match="RELEASE_REGISTRY_DIGESTS_UNAVAILABLE"):
        _copy_supply_chain_evidence(
            unavailable,
            tmp_path / "bundle-unavailable",
            image_digests=IMAGE_DIGESTS,
        )

    mismatch = tmp_path / "mismatch"
    _supply_chain_fixture(mismatch)
    with pytest.raises(ValueError, match="RELEASE_SUPPLY_CHAIN_IMAGE_DIGEST_MISMATCH:api"):
        _copy_supply_chain_evidence(
            mismatch,
            tmp_path / "bundle-mismatch",
            image_digests={**IMAGE_DIGESTS, "api": f"sha256:{'d' * 64}"},
        )


def test_release_builder_rejects_runtime_evidence_from_another_commit_or_image(
    tmp_path: Path,
) -> None:
    source = tmp_path / "acceptance"
    source.mkdir()
    for name in EXPECTED_ACCEPTANCE_EVIDENCE:
        (source / name).write_text("receipt\n", encoding="utf-8")
    (source / "image-digests.json").write_text(json.dumps(IMAGE_DIGESTS), encoding="utf-8")
    (source / "acceptance-result.json").write_text(
        json.dumps({"git_commit": "wrong-commit", "probes": {}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="RELEASE_ACCEPTANCE_COMMIT_MISMATCH"):
        _copy_acceptance_evidence(
            source,
            tmp_path / "bundle-commit",
            commit="expected-commit",
            image_digests=IMAGE_DIGESTS,
        )

    (source / "acceptance-result.json").write_text(
        json.dumps({"git_commit": "expected-commit", "probes": {}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="RELEASE_ACCEPTANCE_IMAGE_DIGEST_MISMATCH"):
        _copy_acceptance_evidence(
            source,
            tmp_path / "bundle-image",
            commit="expected-commit",
            image_digests={**IMAGE_DIGESTS, "api": f"sha256:{'e' * 64}"},
        )

    with pytest.raises(ValueError, match="RELEASE_ACCEPTANCE_EVIDENCE_INVALID"):
        _copy_acceptance_evidence(
            source,
            tmp_path / "bundle-incomplete",
            commit="expected-commit",
            image_digests=IMAGE_DIGESTS,
        )


def test_release_builder_requires_all_exact_runtime_probes(tmp_path: Path) -> None:
    source = tmp_path / "acceptance"
    source.mkdir()
    for name in EXPECTED_ACCEPTANCE_EVIDENCE:
        (source / name).write_text(f"{name}\n", encoding="utf-8")
    (source / "image-digests.json").write_text(json.dumps(IMAGE_DIGESTS), encoding="utf-8")
    probes = {
        name: {
            "receipt": filename,
            "http_status": status,
            "sha256": hashlib.sha256((source / filename).read_bytes()).hexdigest(),
        }
        for name, (filename, status) in EXPECTED_ACCEPTANCE_PROBES.items()
    }
    (source / "acceptance-result.json").write_text(
        json.dumps({"git_commit": "expected-commit", "probes": probes}), encoding="utf-8"
    )
    output = tmp_path / "bundle"
    output.mkdir()
    _copy_acceptance_evidence(
        source,
        output,
        commit="expected-commit",
        image_digests=IMAGE_DIGESTS,
    )
    assert {path.name for path in (output / "acceptance").iterdir()} == set(
        EXPECTED_ACCEPTANCE_EVIDENCE
    )

    receipt = json.loads((source / "acceptance-result.json").read_text(encoding="utf-8"))
    receipt["probes"].pop("internal_route_blocked")
    (source / "acceptance-result.json").write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="RELEASE_ACCEPTANCE_EVIDENCE_INVALID"):
        _copy_acceptance_evidence(
            source,
            tmp_path / "bundle-missing-probe",
            commit="expected-commit",
            image_digests=IMAGE_DIGESTS,
        )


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


def test_release_recovery_claim_requires_real_receipts_and_full_database_coverage(
    tmp_path: Path,
) -> None:
    evidence = tmp_path / "recovery.json"
    evidence.write_text(
        json.dumps(
            {
                "status": "pass",
                "off_host_restore_passed": True,
                "network_access_performed": True,
                "remote_evidence": True,
                "rpo_within_limit": True,
                "rto_within_limit": True,
                "databases": [
                    {
                        "database": name,
                        "integrity": "ok",
                        "sentinel_probe_present": True,
                    }
                    for name in (
                        "catalog.sqlite",
                        "app.sqlite",
                        "ducklake_catalog.sqlite",
                        "dagster/runs.db",
                    )
                ],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "bundle"
    output.mkdir()
    reference = _recovery_evidence_ref(
        evidence,
        output=output,
        release_id="release-test",
    )
    assert reference is not None
    assert reference.key.root == "release-evidence/release-test/recovery/recovery-drill.json"
    assert (output / "recovery/recovery-drill.json").is_file()

    document = json.loads(evidence.read_text(encoding="utf-8"))
    document["databases"] = document["databases"][:-1]
    evidence.write_text(json.dumps(document), encoding="utf-8")
    try:
        _recovery_evidence_ref(evidence, output=output, release_id="release-test")
    except ValueError as error:
        assert str(error) == "RELEASE_RECOVERY_DAGSTER_COVERAGE_MISSING"
    else:
        raise AssertionError("missing Dagster recovery coverage was accepted")
