"""Build and validate the immutable native-stack R1 release evidence bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    HashRef,
    ObjectKey,
    ObjectRef,
    PackageVerificationRef,
    ReleaseEvidenceInputs,
    ReleaseEvidenceManifest,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_observability import ReleaseEvidenceBuilder, write_release_manifest

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ("catalog", "app", "ducklake")
VEX_FILENAME = "CVE-2026-22020.openvex.json"
VEX_VULNERABILITY_ID = "CVE-2026-22020"
VEX_PRODUCT_PURL = "pkg:rpm/redhat/libpng@1.6.37-15.el9_8.2?arch=x86_64&distro=redhat-9.8&epoch=2"
EXPECTED_SUPPLY_CHAIN_EVIDENCE = frozenset(
    {
        VEX_FILENAME,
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
)
EXPECTED_ACCEPTANCE_EVIDENCE = frozenset(
    {
        "acceptance-result.json",
        "catalog.json",
        "image-digests.json",
        "internal-blocked.txt",
        "query-failclosed.json",
        "ready.json",
    }
)
EXPECTED_ACCEPTANCE_PROBES = {
    "tls_readiness": ("ready.json", 200),
    "authenticated_catalog": ("catalog.json", 200),
    "analytical_query_fail_closed": ("query-failclosed.json", 503),
    "internal_route_blocked": ("internal-blocked.txt", 404),
}


class FixedClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def now_utc(self) -> datetime:
        return self.value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _git_commit() -> str:
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("GIT_EXECUTABLE_MISSING")
    status = subprocess.run(  # noqa: S603 - executable resolved from the trusted host PATH
        [git, "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    if status.stdout.strip():
        raise RuntimeError("RELEASE_WORKTREE_NOT_CLEAN")
    result = subprocess.run(  # noqa: S603 - executable resolved from the trusted host PATH
        [git, "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _hash_tree(path: Path) -> dict[str, HashRef]:
    return {
        item.relative_to(ROOT).as_posix(): HashRef(hex_digest=sha256_file(item))
        for item in sorted(path.rglob("*"))
        if item.is_file() and "__pycache__" not in item.parts
    }


def _migration_hashes() -> dict[str, HashRef]:
    hashes: dict[str, HashRef] = {}
    for family in MIGRATIONS:
        for path in sorted((ROOT / "migrations" / family).glob("*.sql")):
            hashes[path.relative_to(ROOT).as_posix()] = HashRef(hex_digest=sha256_file(path))
    return hashes


def _corpus_summary(registry: dict[str, Any]) -> dict[str, Any]:
    required = {
        "registry_sha256",
        "dataset_count",
        "row_count",
        "parquet_bytes",
    }
    missing = sorted(required - registry.keys())
    if missing:
        raise ValueError(f"RELEASE_CORPUS_REGISTRY_INVALID:{','.join(missing)}")
    return {
        "registry_sha256": registry["registry_sha256"],
        "dataset_count": registry["dataset_count"],
        "row_count": registry["row_count"],
        "parquet_bytes": registry["parquet_bytes"],
        "promotion_state": "external_bronze_only",
    }


def _package_verifications(
    destination: Path, release_id: str, commit: str
) -> list[PackageVerificationRef]:
    target = destination / "package-verifications"
    target.mkdir(parents=True, exist_ok=True)
    references: list[PackageVerificationRef] = []
    for index in range(26):
        package_id = f"P{index:02d}"
        source = ROOT / "artifacts/verification/packages" / f"{package_id}.json"
        if not source.is_file():
            raise ValueError(f"PACKAGE_EVIDENCE_MISSING:{package_id}")
        evidence = json.loads(source.read_text(encoding="utf-8"))
        if evidence.get("status") != "pass":
            raise ValueError(f"PACKAGE_EVIDENCE_NOT_PASS:{package_id}")
        if evidence.get("base_commit") != commit or evidence.get("result_commit") != commit:
            raise ValueError(f"PACKAGE_EVIDENCE_COMMIT_MISMATCH:{package_id}")
        copied = target / source.name
        shutil.copy2(source, copied)
        digest = HashRef(hex_digest=sha256_file(copied))
        object_ref = ObjectRef(
            bucket="cpdi-release-evidence",
            key=ObjectKey(f"release-evidence/{release_id}/package-verifications/{source.name}"),
            sha256=digest,
            size_bytes=copied.stat().st_size,
            content_type="application/json",
        )
        references.append(
            PackageVerificationRef(
                package_id=package_id,
                commit=commit,
                object_ref=object_ref,
                sha256=digest,
                passed=True,
            )
        )
    return references


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _evidence_files(source: Path) -> set[str]:
    if not source.is_dir() or source.is_symlink():
        return set()
    return {path.name for path in source.iterdir() if path.is_file() and not path.is_symlink()}


def _validate_supply_chain_manifest(source: Path, image_digests: dict[str, str]) -> None:
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("production_registry_digest_status") != "available":
        raise ValueError("RELEASE_REGISTRY_DIGESTS_UNAVAILABLE")
    images = manifest.get("images")
    if not isinstance(images, dict) or set(images) != set(image_digests):
        raise ValueError("RELEASE_SUPPLY_CHAIN_IMAGE_COVERAGE_MISMATCH")
    vex_path = source / VEX_FILENAME
    vex_payload = json.loads(vex_path.read_text(encoding="utf-8"))
    statements = vex_payload.get("statements")
    if not isinstance(statements, list) or len(statements) != 1:
        raise ValueError("RELEASE_SUPPLY_CHAIN_VEX_INVALID")
    statement = statements[0]
    vulnerability = statement.get("vulnerability") if isinstance(statement, dict) else None
    if (
        not isinstance(statement, dict)
        or not isinstance(vulnerability, dict)
        or vulnerability.get("name") != VEX_VULNERABILITY_ID
        or statement.get("products") != [{"@id": VEX_PRODUCT_PURL}]
        or statement.get("status") != "not_affected"
        or "rejected by the owning cna" not in str(statement.get("impact_statement", "")).casefold()
    ):
        raise ValueError("RELEASE_SUPPLY_CHAIN_VEX_INVALID")
    expected_vex = {
        "filename": VEX_FILENAME,
        "product_purl": VEX_PRODUCT_PURL,
        "sha256": sha256_file(vex_path),
        "status": "not_affected",
        "vulnerability_id": VEX_VULNERABILITY_ID,
    }
    if manifest.get("vex") != expected_vex:
        raise ValueError("RELEASE_SUPPLY_CHAIN_VEX_HASH_MISMATCH")
    for name, supplied_digest in sorted(image_digests.items()):
        evidence = images.get(name)
        if not isinstance(evidence, dict):
            raise ValueError(f"RELEASE_SUPPLY_CHAIN_IMAGE_INVALID:{name}")
        if evidence.get("registry_digest") != supplied_digest:
            raise ValueError(f"RELEASE_SUPPLY_CHAIN_IMAGE_DIGEST_MISMATCH:{name}")
        if evidence.get("critical") != 0 or evidence.get("high") != 0:
            raise ValueError(f"RELEASE_SUPPLY_CHAIN_FINDINGS_PRESENT:{name}")
        for field, filename in (
            ("sbom_sha256", f"{name}.sbom.cdx.json"),
            ("trivy_sha256", f"{name}.trivy.json"),
        ):
            if evidence.get(field) != sha256_file(source / filename):
                raise ValueError(f"RELEASE_SUPPLY_CHAIN_HASH_MISMATCH:{filename}")
        report = json.loads((source / f"{name}.trivy.json").read_text(encoding="utf-8"))
        findings = [
            vulnerability
            for result in report.get("Results", [])
            if isinstance(result, dict)
            for vulnerability in (result.get("Vulnerabilities") or [])
            if isinstance(vulnerability, dict)
            and vulnerability.get("Severity") in {"HIGH", "CRITICAL"}
        ]
        if findings:
            raise ValueError(f"RELEASE_SUPPLY_CHAIN_FINDINGS_PRESENT:{name}")

    secret_scan = manifest.get("repository_secret_scan")
    if not isinstance(secret_scan, dict) or secret_scan.get("findings") != 0:
        raise ValueError("RELEASE_SECRET_FINDINGS_PRESENT")
    for field, filename in (
        ("reviewed_report_sha256", "gitleaks-reviewed.json"),
        ("working_tree_report_sha256", "gitleaks-working-tree-reviewed.json"),
        ("config_sha256", "gitleaks.toml"),
    ):
        if secret_scan.get(field) != sha256_file(source / filename):
            raise ValueError(f"RELEASE_SUPPLY_CHAIN_HASH_MISMATCH:{filename}")
    for filename in ("gitleaks-reviewed.json", "gitleaks-working-tree-reviewed.json"):
        if json.loads((source / filename).read_text(encoding="utf-8")) != []:
            raise ValueError("RELEASE_SECRET_FINDINGS_PRESENT")


def _copy_supply_chain_evidence(
    source: Path,
    output: Path,
    *,
    image_digests: dict[str, str],
) -> None:
    available = _evidence_files(source)
    if not EXPECTED_SUPPLY_CHAIN_EVIDENCE <= available:
        raise ValueError("RELEASE_SUPPLY_CHAIN_EVIDENCE_MISSING")
    if available != set(EXPECTED_SUPPLY_CHAIN_EVIDENCE):
        raise ValueError("RELEASE_SUPPLY_CHAIN_EVIDENCE_UNEXPECTED")
    _validate_supply_chain_manifest(source, image_digests)
    shutil.copytree(source, output / "supply-chain")


def _copy_acceptance_evidence(
    source: Path,
    output: Path,
    *,
    commit: str,
    image_digests: dict[str, str],
) -> None:
    if not EXPECTED_ACCEPTANCE_EVIDENCE <= _evidence_files(source):
        raise ValueError("RELEASE_ACCEPTANCE_EVIDENCE_MISSING")
    receipt = json.loads((source / "acceptance-result.json").read_text(encoding="utf-8"))
    if receipt.get("git_commit") != commit:
        raise ValueError("RELEASE_ACCEPTANCE_COMMIT_MISMATCH")
    observed_digests = json.loads((source / "image-digests.json").read_text(encoding="utf-8"))
    if observed_digests != image_digests:
        raise ValueError("RELEASE_ACCEPTANCE_IMAGE_DIGEST_MISMATCH")
    probes = receipt.get("probes")
    if not isinstance(probes, dict) or set(probes) != set(EXPECTED_ACCEPTANCE_PROBES):
        raise ValueError("RELEASE_ACCEPTANCE_EVIDENCE_INVALID")
    for probe_name, (expected_filename, expected_status) in EXPECTED_ACCEPTANCE_PROBES.items():
        probe = probes[probe_name]
        if not isinstance(probe, dict):
            raise ValueError("RELEASE_ACCEPTANCE_EVIDENCE_INVALID")
        filename = probe.get("receipt")
        digest = probe.get("sha256")
        if (
            filename != expected_filename
            or probe.get("http_status") != expected_status
            or not isinstance(digest, str)
            or sha256_file(source / filename) != digest
        ):
            raise ValueError("RELEASE_ACCEPTANCE_HASH_MISMATCH")
    target = output / "acceptance"
    target.mkdir()
    for name in sorted(EXPECTED_ACCEPTANCE_EVIDENCE):
        shutil.copy2(source / name, target / name)


def _recovery_evidence_ref(
    source: Path | None,
    *,
    output: Path,
    release_id: str,
) -> ObjectRef | None:
    if source is None:
        return None
    document = json.loads(source.read_text(encoding="utf-8"))
    required_truths = (
        document.get("status") == "pass",
        document.get("off_host_restore_passed") is True,
        document.get("network_access_performed") is True,
        document.get("remote_evidence") is True,
        document.get("rpo_within_limit") is True,
        document.get("rto_within_limit") is True,
    )
    databases = document.get("databases")
    if not all(required_truths) or not isinstance(databases, list):
        raise ValueError("RELEASE_RECOVERY_EVIDENCE_NOT_PASS")
    restored = {
        str(item.get("database"))
        for item in databases
        if isinstance(item, dict)
        and item.get("integrity") == "ok"
        and item.get("sentinel_probe_present") is True
    }
    if not set(("catalog.sqlite", "app.sqlite", "ducklake_catalog.sqlite")) <= restored:
        raise ValueError("RELEASE_RECOVERY_DATABASE_COVERAGE_MISSING")
    if not any(item.startswith("dagster/") for item in restored):
        raise ValueError("RELEASE_RECOVERY_DAGSTER_COVERAGE_MISSING")
    target = output / "recovery" / "recovery-drill.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return ObjectRef(
        bucket="cpdi-release-evidence",
        key=ObjectKey(f"release-evidence/{release_id}/recovery/recovery-drill.json"),
        sha256=HashRef(hex_digest=sha256_file(target)),
        size_bytes=target.stat().st_size,
        content_type="application/json",
    )


def build_bundle(
    *,
    output: Path,
    release_id: str,
    build_id: str,
    generated_at: datetime,
    image_digests: dict[str, str],
    acceptance: dict[str, Any],
    acceptance_evidence: Path,
    supply_chain_evidence: Path,
    recovery_evidence: Path | None = None,
) -> None:
    output = output.resolve(strict=False)
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    commit = _git_commit()
    _copy_acceptance_evidence(
        acceptance_evidence,
        output,
        commit=commit,
        image_digests=image_digests,
    )
    _copy_supply_chain_evidence(
        supply_chain_evidence,
        output,
        image_digests=image_digests,
    )
    packages = _package_verifications(output, release_id, commit)
    registry_path = ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    recovery_ref = _recovery_evidence_ref(
        recovery_evidence,
        output=output,
        release_id=release_id,
    )
    off_host_recovery = recovery_ref is not None
    limitations = [
        (
            "The 213 materialized Socrata datasets are registered as external bronze only; "
            "every dataset remains review-required and is not exposed by a public query route."
        ),
        (
            "Source-supplied titles, publisher, category, and license labels remain untrusted "
            "until steward review."
        ),
        (
            "Analytical domains remain typed, fail-closed services until reviewed gold views, "
            "metrics, search snapshots, reports, and activation evidence are promoted."
        ),
        "The agent is disabled in the launch configuration.",
        (
            "Production legal, source-terms, representative-user UAT, Hetzner capability, and "
            "off-host restore sign-offs are external deployment gates, not code claims."
        ),
    ]
    if not off_host_recovery:
        limitations.append(
            "Litestream replication is configured, but no passing production off-host restore "
            "receipt was supplied to this release bundle."
        )
    inputs = ReleaseEvidenceInputs(
        release_id=release_id,
        git_commit=commit,
        build_id=build_id,
        spec_hashes=_hash_tree(ROOT / "spec/native-stack-r1"),
        contract_hashes={
            **_hash_tree(ROOT / "contracts/jsonschema"),
            **_hash_tree(ROOT / "contracts/arrow"),
        },
        package_verifications=packages,
        migration_hashes=_migration_hashes(),
        openapi_hash=HashRef(hex_digest=sha256_file(ROOT / "apps/api/openapi-current.json")),
        dagster_graph_hash=HashRef(
            hex_digest=sha256_file(ROOT / "apps/dagster/dagster-graph-v1.json")
        ),
        image_digests=image_digests,
        edge_mode="direct",
        litestream_enabled=True,
        off_host_mutable_state_recovery=off_host_recovery,
        recovery_evidence=recovery_ref,
        known_limitations=limitations,
        rollback_release_id=None,
    )
    (output / "release-evidence-inputs.json").write_text(
        canonical_json_dumps(inputs) + "\n", encoding="utf-8"
    )
    _write_json(output / "acceptance-summary.json", acceptance)
    counts = acceptance.get("counts", {})
    manifest = ReleaseEvidenceBuilder(
        FixedClock(generated_at),
        acceptance_summary={key: int(value) for key, value in counts.items()},
    ).build(release_id, inputs)
    write_release_manifest(output / "release-manifest.json", manifest)
    deployment = {
        "schema_version": "1.0",
        "release_id": release_id,
        "git_commit": commit,
        "build_id": build_id,
        "edge_mode": "direct",
        "litestream_enabled": True,
        "off_host_mutable_state_recovery": off_host_recovery,
        "compose_project": "cpdi",
        "compose_services": [
            "api",
            "dagster-web",
            "dagster-daemon",
            "dagster-code",
            "litestream",
        ],
        "native_host_services": ["nginx.service", "tailscaled.service", "cpdi-compose.service"],
        "image_digests": image_digests,
        "corpus": _corpus_summary(registry),
        "configuration_hashes": {
            path.relative_to(ROOT).as_posix(): sha256_file(path)
            for path in (
                ROOT / "compose.yaml",
                ROOT / "compose.production.yaml",
                ROOT / "ops/litestream/litestream.yml",
                ROOT / "ops/nginx/direct.conf",
                ROOT / "ops/nginx/cloudflare.conf",
                ROOT / "ops/systemd/cpdi-compose.service",
                ROOT / "ops/dagster/dagster.yaml",
                ROOT / "ops/dagster/workspace.yaml",
            )
        },
    }
    _write_json(output / "deployment-manifest.json", deployment)
    _write_json(
        output / "rollback-pointer.json",
        {
            "schema_version": "1.0",
            "release_id": release_id,
            "rollback_release_id": None,
            "database_policy": (
                "All R1 migrations are forward-only and additive. Restore the pre-deploy "
                "SQLite/DuckLake state snapshot before starting an older image."
            ),
            "immutable_evidence_policy": (
                "Never delete or rewrite raw, manifest, report, or release-evidence objects "
                "during rollback."
            ),
            "image_digests": image_digests,
        },
    )
    for name in ("DEPLOYMENT.md", "KNOWN_RISKS.md"):
        shutil.copy2(ROOT / "releases/native_stack_r1" / name, output / name)
    checksums = []
    for path in sorted(output.rglob("*")):
        if path.is_file() and path.name != "checksums.sha256":
            checksums.append(f"{sha256_file(path)}  {path.relative_to(output).as_posix()}")
    (output / "checksums.sha256").write_text("\n".join(checksums) + "\n", encoding="utf-8")


def validate_bundle(output: Path) -> None:
    output = output.resolve(strict=True)
    checksum_lines = (output / "checksums.sha256").read_text(encoding="utf-8").splitlines()
    listed = set()
    for line in checksum_lines:
        digest, relative = line.split("  ", 1)
        path = output / relative
        if not path.is_file() or sha256_file(path) != digest:
            raise ValueError(f"RELEASE_CHECKSUM_MISMATCH:{relative}")
        listed.add(relative)
    actual = {
        path.relative_to(output).as_posix()
        for path in output.rglob("*")
        if path.is_file() and path.name != "checksums.sha256"
    }
    if actual != listed:
        raise ValueError("RELEASE_CHECKSUM_COVERAGE_MISMATCH")
    manifest = ReleaseEvidenceManifest.model_validate_json(
        (output / "release-manifest.json").read_text(encoding="utf-8")
    )
    expected = canonical_json_hash(manifest.model_dump(mode="json", exclude={"manifest_hash"}))
    if manifest.manifest_hash.hex_digest != expected:
        raise ValueError("RELEASE_MANIFEST_HASH_MISMATCH")
    if [item.package_id for item in manifest.package_verifications] != [
        f"P{index:02d}" for index in range(26)
    ]:
        raise ValueError("RELEASE_PACKAGE_COVERAGE_MISMATCH")
    for item in manifest.package_verifications:
        path = output / "package-verifications" / f"{item.package_id}.json"
        if sha256_file(path) != item.sha256.hex_digest:
            raise ValueError(f"RELEASE_PACKAGE_HASH_MISMATCH:{item.package_id}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--release-id")
    parser.add_argument("--build-id")
    parser.add_argument("--generated-at", type=datetime.fromisoformat)
    parser.add_argument("--image-digests", type=Path)
    parser.add_argument("--acceptance", type=Path)
    parser.add_argument("--acceptance-evidence", type=Path)
    parser.add_argument("--supply-chain-evidence", type=Path)
    parser.add_argument("--recovery-evidence", type=Path)
    args = parser.parse_args()
    if args.check:
        validate_bundle(args.output)
        print("release bundle validation passed")
        return 0
    required = {
        "release_id": args.release_id,
        "build_id": args.build_id,
        "generated_at": args.generated_at,
        "image_digests": args.image_digests,
        "acceptance": args.acceptance,
        "acceptance_evidence": args.acceptance_evidence,
        "supply_chain_evidence": args.supply_chain_evidence,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing:
        parser.error(f"missing build arguments: {', '.join(missing)}")
    generated_at = args.generated_at
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    build_bundle(
        output=args.output,
        release_id=args.release_id,
        build_id=args.build_id,
        generated_at=generated_at,
        image_digests=json.loads(args.image_digests.read_text(encoding="utf-8")),
        acceptance=json.loads(args.acceptance.read_text(encoding="utf-8")),
        acceptance_evidence=args.acceptance_evidence,
        supply_chain_evidence=args.supply_chain_evidence,
        recovery_evidence=args.recovery_evidence,
    )
    validate_bundle(args.output)
    print("release bundle built and validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
