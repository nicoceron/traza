"""Stable regular-file hashing; only a positive digest mismatch is typed drift."""

from pathlib import Path

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.geo_integrity import GeoArtifactEvidence
from cpdi_geography.city_durability import CODES
from cpdi_object_store import durable


class RetainedArtifactMismatch(IntegrityFailure):
    def __init__(self, evidence: GeoArtifactEvidence):
        super().__init__(
            "Retained geo layer file differs from its manifest.", code="GEO_LAYER_INTEGRITY"
        )
        self.evidence = evidence


def file_identity(path: Path):
    return durable.file_identity(path, codes=CODES)


def verified_digest(path: Path, expected_bytes: int, deadline: float | None = None):
    return durable.verified_digest(path, expected_bytes, deadline, codes=CODES)
