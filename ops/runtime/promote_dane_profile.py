"""Atomically add the tracked DANE profile to an existing activation manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from cpdi_api import ActivationConfig
from cpdi_contracts import ContractViolation, canonical_json_dumps
from cpdi_geography import DaneMarketProfileProvider, DivipolaReferenceLoader

DEFAULT_EVIDENCE = Path("/app/releases/native_stack_r1/data/dane-market-profile-evidence.json")
DEFAULT_PROFILE = Path(
    "/app/releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
)
DEFAULT_GEOGRAPHY = Path(
    "/app/releases/native_stack_r1/data/geography/divipola-observed-2024-12-30.json"
)


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_object(path: Path, code: str) -> dict[str, Any]:
    candidate = Path(path)
    try:
        descriptor = candidate.stat()
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ContractViolation("Activation input is unreadable.", code=code) from error
    if candidate.is_symlink() or not candidate.is_file() or descriptor.st_size > 64 * 1024 * 1024:
        raise ContractViolation("Activation input is invalid.", code=code)
    if not isinstance(payload, dict):
        raise ContractViolation("Activation input must be an object.", code=code)
    return payload


def _atomic_json(path: Path, payload: dict[str, Any]) -> str:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    encoded = canonical_json_dumps(payload).encode("utf-8")
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=destination.parent, prefix=f".{destination.name}.", delete=False
    ) as stream:
        temporary = Path(stream.name)
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return hashlib.sha256(encoded).hexdigest()


def promote(
    *,
    existing_manifest: Path,
    evidence_path: Path,
    profile_path: Path,
    geography_reference: Path,
    output: Path,
    release_id: str,
) -> dict[str, str]:
    existing = _read_object(existing_manifest, "DANE_PROMOTION_MANIFEST_INVALID")
    if existing.get("release_id") != release_id:
        raise ContractViolation(
            "Existing activation release does not match the running release.",
            code="DANE_PROMOTION_RELEASE_MISMATCH",
        )
    # This validates every existing evidence path and hash before it is carried
    # forward, so Company 360 cannot be preserved from an untrusted manifest.
    ActivationConfig.from_path(existing_manifest)

    evidence = _read_object(evidence_path, "DANE_PROMOTION_EVIDENCE_INVALID")
    provider = DaneMarketProfileProvider(profile_path)
    geography = DivipolaReferenceLoader().load_json(geography_reference)
    expected_revisions = tuple(
        sorted({*provider.source_revision_ids, str(geography.version.source_revision_id)})
    )
    if (
        evidence.get("schema_version") != "1.0"
        or evidence.get("kind") != "geography_profile_provider"
        or evidence.get("access_class") != "PUBLIC"
        or evidence.get("raw_or_bronze") is not False
        or evidence.get("provider_version") != provider.provider_version
        or evidence.get("provider_artifact_sha256") != provider.artifact_sha256
        or evidence.get("geography_version_id") != provider.geography_version_id
        or provider.geography_version_id != geography.version.geography_version_id
        or tuple(sorted(str(item) for item in evidence.get("source_revision_ids", ())))
        != expected_revisions
    ):
        raise ContractViolation(
            "DANE profile evidence does not match the tracked provider.",
            code="DANE_PROMOTION_EVIDENCE_MISMATCH",
        )

    domains = dict(existing.get("domains") or {})
    domains["geography_profiles"] = {
        "status": "promoted",
        "evidence": [
            {
                "evidence_id": f"dane-profile-{provider.artifact_sha256[:32]}",
                "kind": "geography_profile_provider",
                "path": str(evidence_path.resolve()),
                "sha256": _hash(evidence_path),
            }
        ],
    }
    combined = {
        "schema_version": "1.0",
        "release_id": release_id,
        "domains": domains,
    }
    # Validate the exact runtime manifest before replacing the destination.
    with tempfile.TemporaryDirectory(prefix="cpdi-dane-activation-") as workspace:
        validation_path = Path(workspace) / "activation.json"
        validation_path.write_text(canonical_json_dumps(combined), encoding="utf-8")
        ActivationConfig.from_path(validation_path)
    digest = _atomic_json(output, combined)
    return {
        "status": "promoted",
        "release_id": release_id,
        "manifest_path": str(output.resolve()),
        "manifest_sha256": digest,
        "provider_version": provider.provider_version,
        "provider_artifact_sha256": provider.artifact_sha256,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--existing-manifest", required=True, type=Path)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    parser.add_argument("--geography-reference", type=Path, default=DEFAULT_GEOGRAPHY)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--release-id", required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = promote(
        existing_manifest=args.existing_manifest,
        evidence_path=args.evidence,
        profile_path=args.profile,
        geography_reference=args.geography_reference,
        output=args.output,
        release_id=args.release_id,
    )
    print("CPDI_DANE_PROMOTION_RESULT:" + canonical_json_dumps(result))


if __name__ == "__main__":
    main()
