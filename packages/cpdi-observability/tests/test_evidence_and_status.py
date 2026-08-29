"""Release evidence, operational status, and alert policy tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from cpdi_contracts import (
    ContractViolation,
    HashRef,
    ObjectKey,
    ObjectRef,
    PackageVerificationRef,
    ReleaseEvidenceInputs,
    canonical_json_hash,
)
from cpdi_observability import (
    OPERATIONAL_QUERIES,
    OperationalStatusService,
    ReleaseEvidenceBuilder,
    write_release_manifest,
)
from cpdi_observability.evidence import NO_OFF_HOST_RECOVERY

ROOT = Path(__file__).resolve().parents[3]


def _hash(value: str) -> HashRef:
    return HashRef(hex_digest=hashlib.sha256(value.encode()).hexdigest())


def _object(name: str) -> ObjectRef:
    return ObjectRef(
        bucket="cpdi-evidence",
        key=ObjectKey(f"release-evidence/{name}.json"),
        sha256=_hash(name),
        size_bytes=100,
        content_type="application/json",
    )


def _verification(package_id: str) -> PackageVerificationRef:
    obj = _object(package_id)
    return PackageVerificationRef(
        package_id=package_id,
        commit="a" * 40,
        object_ref=obj,
        sha256=obj.sha256,
        passed=True,
    )


def _inputs(**overrides: Any) -> ReleaseEvidenceInputs:
    payload: dict[str, Any] = {
        "release_id": "r1-20260827",
        "git_commit": "a" * 40,
        "build_id": "build-001",
        "spec_hashes": {"spec": _hash("spec")},
        "contract_hashes": {"contracts": _hash("contracts")},
        "package_verifications": [_verification("P01"), _verification("P00")],
        "migration_hashes": {"app": _hash("migration")},
        "openapi_hash": _hash("openapi"),
        "dagster_graph_hash": _hash("dagster"),
        "image_digests": {"api": f"sha256:{'b' * 64}"},
        "edge_mode": "direct",
        "litestream_enabled": False,
        "off_host_mutable_state_recovery": False,
        "recovery_evidence": None,
        "known_limitations": ["A bounded launch limitation."],
        "rollback_release_id": "r0",
    }
    payload.update(overrides)
    return ReleaseEvidenceInputs.model_validate(payload)


def test_release_manifest_is_deterministic_sorted_and_explicit(clock: Any) -> None:
    builder = ReleaseEvidenceBuilder(
        clock,
        acceptance_summary={"passed": 42, "failed": 0},
        artifacts=(_object("zeta"), _object("alpha")),
    )
    first = builder.build("r1-20260827", _inputs())
    second = builder.build("r1-20260827", _inputs())
    assert first == second
    assert [item.package_id for item in first.package_verifications] == ["P00", "P01"]
    assert [item.key.root for item in first.artifacts] == [
        "release-evidence/alpha.json",
        "release-evidence/zeta.json",
    ]
    assert first.acceptance_summary == {"failed": 0, "passed": 42}
    assert first.litestream_enabled is False
    assert first.off_host_mutable_state_recovery is False
    assert NO_OFF_HOST_RECOVERY in first.known_limitations


def test_manifest_hash_covers_every_field_except_itself(clock: Any) -> None:
    manifest = ReleaseEvidenceBuilder(clock).build("r1-20260827", _inputs())
    payload = manifest.model_dump(mode="json", exclude={"manifest_hash"})
    assert manifest.manifest_hash.hex_digest == canonical_json_hash(payload)
    assert manifest.inputs_hash.hex_digest == canonical_json_hash(_inputs())


def test_manifest_writer_is_canonical(clock: Any, tmp_path: Path) -> None:
    manifest = ReleaseEvidenceBuilder(clock).build("r1-20260827", _inputs())
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first_hash = write_release_manifest(first, manifest)
    second_hash = write_release_manifest(second, manifest)
    assert first.read_bytes() == second.read_bytes()
    assert first_hash == second_hash == hashlib.sha256(first.read_bytes()).hexdigest()
    assert first.read_bytes().endswith(b"\n")


def test_release_mismatch_duplicate_package_and_mutable_image_fail_closed(clock: Any) -> None:
    builder = ReleaseEvidenceBuilder(clock)
    with pytest.raises(ContractViolation, match="does not match"):
        builder.build("other", _inputs())
    with pytest.raises(ContractViolation, match="unique"):
        builder.build(
            "r1-20260827",
            _inputs(package_verifications=[_verification("P00"), _verification("P00")]),
        )
    with pytest.raises(ContractViolation, match="immutable"):
        builder.build("r1-20260827", _inputs(image_digests={"api": "cpdi-api:latest"}))


def test_recovery_claim_requires_enabled_replication_and_evidence(clock: Any) -> None:
    builder = ReleaseEvidenceBuilder(clock)
    with pytest.raises(ContractViolation, match="restore evidence"):
        builder.build(
            "r1-20260827",
            _inputs(off_host_mutable_state_recovery=True),
        )
    evidence = _object("restore-drill")
    manifest = builder.build(
        "r1-20260827",
        _inputs(
            litestream_enabled=True,
            off_host_mutable_state_recovery=True,
            recovery_evidence=evidence,
        ),
    )
    assert manifest.litestream_enabled is True
    assert manifest.off_host_mutable_state_recovery is True
    assert manifest.recovery_evidence == evidence
    assert NO_OFF_HOST_RECOVERY not in manifest.known_limitations


def test_operational_query_vocabulary_is_exact() -> None:
    assert OPERATIONAL_QUERIES == (
        "agent_usage",
        "anomalies",
        "coverage",
        "failures",
        "freshness",
        "reports",
        "search_snapshot",
        "writers",
    )


def test_operational_status_is_bounded_redacted_and_failure_safe() -> None:
    class Provider:
        def query(self, name: str) -> Any:
            if name == "failures":
                raise RuntimeError("database path and password")
            return {"name": name, "email": "person@example.com"}

    service = OperationalStatusService(Provider())
    assert service.get("coverage")["data"]["email"] == "[REDACTED]"
    assert service.get("failures") == {
        "name": "failures",
        "status": "unavailable",
        "safe_code": "STATUS_QUERY_FAILED",
    }
    with pytest.raises(ValueError, match="NOT_APPROVED"):
        service.get("select * from secrets")


def test_failure_routing_policy_is_complete_and_safe() -> None:
    policy = json.loads(
        (ROOT / "packages/cpdi-observability/policy/failure-routing.json").read_text(
            encoding="utf-8"
        )
    )
    assert policy["sources"] == ["journald", "dagster", "application_state"]
    assert policy["restricted_fields_forbidden"] is True
    assert {item["severity"] for item in policy["routes"]} == {
        "critical",
        "high",
        "warning",
    }
    assert all(item["dedupe_key"] and item["runbook"] for item in policy["routes"])
