"""Deterministic release evidence construction and serialization."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    HashRef,
    ObjectRef,
    ReleaseEvidenceInputs,
    ReleaseEvidenceManifest,
    canonical_json_dumps,
    canonical_json_hash,
)

NO_OFF_HOST_RECOVERY = (
    "Mutable local state has no automatic off-host recovery guarantee in R1 because "
    "LITESTREAM_ENABLED=false."
)


class ReleaseEvidenceBuilder:
    def __init__(
        self,
        clock: Any,
        *,
        acceptance_summary: dict[str, int] | None = None,
        artifacts: tuple[ObjectRef, ...] = (),
    ) -> None:
        self._clock = clock
        self._acceptance = dict(sorted((acceptance_summary or {}).items()))
        self._artifacts = tuple(sorted(artifacts, key=lambda item: str(item.key.root)))

    def build(self, release_id: str, inputs: ReleaseEvidenceInputs) -> ReleaseEvidenceManifest:
        if release_id != inputs.release_id:
            raise ContractViolation(
                "Release identifier does not match evidence inputs.",
                code="RELEASE_ID_MISMATCH",
            )
        packages = sorted(inputs.package_verifications, key=lambda item: item.package_id)
        if len({item.package_id for item in packages}) != len(packages):
            raise ContractViolation(
                "Package verification identifiers must be unique.",
                code="PACKAGE_VERIFICATION_DUPLICATE",
            )
        if any(not digest.startswith("sha256:") for digest in inputs.image_digests.values()):
            raise ContractViolation(
                "Image digests must be immutable SHA-256 references.",
                code="IMAGE_DIGEST_INVALID",
            )
        limitations = sorted({*inputs.known_limitations, NO_OFF_HOST_RECOVERY})
        generated_at = self._clock.now_utc() if hasattr(self._clock, "now_utc") else self._clock()
        base = {
            "contract_version": "1.0",
            "release_id": release_id,
            "git_commit": inputs.git_commit,
            "build_id": inputs.build_id,
            "generated_at": generated_at,
            "inputs_hash": HashRef(hex_digest=canonical_json_hash(inputs)),
            "package_verifications": packages,
            "acceptance_summary": self._acceptance,
            "artifacts": list(self._artifacts),
            "edge_mode": inputs.edge_mode,
            "litestream_enabled": False,
            "off_host_mutable_state_recovery": False,
            "known_limitations": limitations,
            "rollback_release_id": inputs.rollback_release_id,
        }
        draft = ReleaseEvidenceManifest(
            **base,
            manifest_hash=HashRef(hex_digest="0" * 64),
        )
        manifest_hash = canonical_json_hash(
            draft.model_dump(mode="json", exclude={"manifest_hash"})
        )
        return draft.model_copy(update={"manifest_hash": HashRef(hex_digest=manifest_hash)})


def write_release_manifest(path: Path, manifest: ReleaseEvidenceManifest) -> str:
    payload = (canonical_json_dumps(manifest) + "\n").encode("utf-8")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()
