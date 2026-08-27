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


def build_bundle(
    *,
    output: Path,
    release_id: str,
    build_id: str,
    generated_at: datetime,
    image_digests: dict[str, str],
    acceptance: dict[str, Any],
) -> None:
    output = output.resolve(strict=False)
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    commit = _git_commit()
    packages = _package_verifications(output, release_id, commit)
    registry_path = ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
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
            "Six analytical domains remain typed, fail-closed 503 services until reviewed gold "
            "views, metrics, search snapshots, reports, and agent policy are promoted."
        ),
        "The agent is disabled in the launch configuration.",
        (
            "LITESTREAM_ENABLED=false; mutable SQLite and Dagster state has no automatic "
            "off-host recovery guarantee."
        ),
        (
            "Production legal, source-terms, representative-user UAT, Hetzner capability, and "
            "off-host restore sign-offs are external deployment gates, not code claims."
        ),
    ]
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
        openapi_hash=HashRef(hex_digest=sha256_file(ROOT / "apps/api/openapi-v1.json")),
        dagster_graph_hash=HashRef(
            hex_digest=sha256_file(ROOT / "apps/dagster/dagster-graph-v1.json")
        ),
        image_digests=image_digests,
        edge_mode="direct",
        litestream_enabled=False,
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
        "litestream_enabled": False,
        "compose_project": "cpdi",
        "compose_services": ["api", "dagster-web", "dagster-daemon", "dagster-code"],
        "native_host_services": ["nginx.service", "tailscaled.service", "cpdi-compose.service"],
        "image_digests": image_digests,
        "corpus": _corpus_summary(registry),
        "configuration_hashes": {
            path.relative_to(ROOT).as_posix(): sha256_file(path)
            for path in (
                ROOT / "compose.yaml",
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
    acceptance_source = ROOT / "artifacts/p25-compose"
    expected_acceptance_evidence = {
        "acceptance-result.json",
        "catalog.json",
        "image-digests.json",
        "internal-blocked.txt",
        "query-failclosed.json",
        "ready.json",
    }
    if not acceptance_source.is_dir() or not expected_acceptance_evidence <= {
        path.name for path in acceptance_source.iterdir() if path.is_file()
    }:
        raise ValueError("RELEASE_ACCEPTANCE_EVIDENCE_MISSING")
    acceptance_target = output / "acceptance"
    acceptance_target.mkdir()
    for name in sorted(expected_acceptance_evidence):
        shutil.copy2(acceptance_source / name, acceptance_target / name)
    supply_chain_source = ROOT / "artifacts/p25-compose/supply-chain"
    expected_supply_chain = {
        "api.spdx.json",
        "dagster.spdx.json",
        "api.trivy.json",
        "dagster.trivy.json",
    }
    if not supply_chain_source.is_dir() or not expected_supply_chain <= {
        path.name for path in supply_chain_source.iterdir() if path.is_file()
    }:
        raise ValueError("RELEASE_SUPPLY_CHAIN_EVIDENCE_MISSING")
    shutil.copytree(supply_chain_source, output / "supply-chain")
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
    )
    validate_bundle(args.output)
    print("release bundle built and validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
