"""Exact retained-file mismatch evidence and fresh filesystem verification proofs."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from cpdi_contracts.geo_capabilities import geo_capability_id
from cpdi_contracts.geo_city import Digest, GeoModel, LayerId, RevisionId

ArtifactName = Literal["features.parquet", "tiles.mbtiles"]
UnsignedIdentity = Annotated[int, Field(ge=0, le=2**64 - 1)]
FileBytes = Annotated[int, Field(ge=0, le=2**63 - 1)]
TimestampNs = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
FileIdentity = tuple[UnsignedIdentity, UnsignedIdentity, FileBytes, TimestampNs, TimestampNs]


class GeoArtifactEvidence(GeoModel):
    layer_id: LayerId
    revision_id: RevisionId
    spec_sha256: Digest
    manifest_sha256: Digest
    artifact: ArtifactName
    expected_sha256: Digest
    observed_sha256: Digest
    bytes: FileBytes

    @model_validator(mode="after")
    def mismatch(self) -> Self:
        geo_capability_id(self.layer_id)
        if self.expected_sha256 == self.observed_sha256:
            raise ValueError("GEO_DIGEST_MISMATCH_REQUIRED")
        return self


class GeoArtifactProof(GeoModel):
    artifact: ArtifactName
    sha256: Digest
    bytes: FileBytes
    identity: FileIdentity

    @model_validator(mode="after")
    def exact_size(self) -> Self:
        if self.bytes != self.identity[2]:
            raise ValueError("GEO_PROOF_SIZE_INVALID")
        return self


class GeoRevisionIntegrityProof(GeoModel):
    layer_id: LayerId
    revision_id: RevisionId
    spec_sha256: Digest
    manifest_sha256: Digest
    manifest_identity: FileIdentity
    files: Annotated[list[GeoArtifactProof], Field(min_length=2, max_length=2)]
    pointer_identity: FileIdentity | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def closed(self) -> Self:
        geo_capability_id(self.layer_id)
        if [item.artifact for item in self.files] != ["features.parquet", "tiles.mbtiles"]:
            raise ValueError("GEO_PROOF_FILES_INVALID")
        return self
