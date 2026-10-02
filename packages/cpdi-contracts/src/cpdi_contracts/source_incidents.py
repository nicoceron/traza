"""Code-bound metadata incidents; no transport or inferred meaning classification."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_capabilities import GeoCapabilityId, geo_layer_id
from cpdi_contracts.geo_city import RevisionId
from cpdi_contracts.geo_integrity import GeoArtifactEvidence, GeoRevisionIntegrityProof
from cpdi_contracts.opportunities import SOURCES

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Identifier = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")]


class IncidentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BuyerSchemaBinding(IncidentModel):
    capability_id: Literal["buyer_discovery"] = "buyer_discovery"
    source_id: str
    producer_version: Annotated[str, Field(min_length=1, max_length=100)]
    expected_schema_sha256: Digest

    @model_validator(mode="after")
    def bound_source(self) -> Self:
        if self.source_id not in SOURCES.values():
            raise ValueError("SCHEMA_INCIDENT_SOURCE_INVALID")
        return self


class BuyerSchemaFailure(BuyerSchemaBinding):
    category: Literal["required_metadata_schema"] = "required_metadata_schema"
    code: Literal["BUYER_SCHEMA_CHANGED"] = "BUYER_SCHEMA_CHANGED"
    observation_id: Identifier
    observed_schema_sha256: Digest
    response_sha256: Digest
    observed_at: AwareDatetime

    @property
    def fingerprint(self) -> str:
        return canonical_json_hash(
            self.model_dump(
                mode="json", exclude={"observation_id", "response_sha256", "observed_at"}
            )
        )


class DirectorySchemaBinding(IncidentModel):
    capability_id: Literal["company_directory"] = "company_directory"
    source_id: Literal["www.datos.gov.co:6cat-2gcs"] = "www.datos.gov.co:6cat-2gcs"
    producer_version: Literal["supersoc-company-directory/1"] = "supersoc-company-directory/1"
    expected_schema_sha256: Digest


class DirectorySchemaFailure(DirectorySchemaBinding):
    category: Literal["required_metadata_schema"] = "required_metadata_schema"
    code: Literal["DIRECTORY_SCHEMA_DRIFT"] = "DIRECTORY_SCHEMA_DRIFT"
    observation_id: Identifier
    observed_schema_sha256: Digest
    response_sha256: Digest
    observed_at: AwareDatetime

    @property
    def fingerprint(self) -> str:
        return canonical_json_hash(
            self.model_dump(
                mode="json", exclude={"observation_id", "response_sha256", "observed_at"}
            )
        )


class GeoIntegrityBinding(IncidentModel):
    capability_id: GeoCapabilityId
    source_id: Identifier
    producer_version: Literal["retained-city-geo/1"] = "retained-city-geo/1"
    expected_schema_sha256: Digest
    revision_id: RevisionId
    manifest_sha256: Digest

    @model_validator(mode="after")
    def exact_source(self) -> Self:
        if self.source_id != f"{self.capability_id}:{self.revision_id}":
            raise ValueError("GEO_INCIDENT_SOURCE_INVALID")
        return self


class GeoIntegrityFailure(GeoIntegrityBinding):
    category: Literal["retained_artifact_integrity"] = "retained_artifact_integrity"
    code: Literal["GEO_ARTIFACT_DIGEST_MISMATCH"] = "GEO_ARTIFACT_DIGEST_MISMATCH"
    observation_id: Identifier
    observed_at: AwareDatetime
    evidence: GeoArtifactEvidence

    @model_validator(mode="after")
    def exact_evidence(self) -> Self:
        if (
            self.evidence.layer_id,
            self.evidence.revision_id,
            self.evidence.spec_sha256,
            self.evidence.manifest_sha256,
        ) != (
            geo_layer_id(self.capability_id),
            self.revision_id,
            self.expected_schema_sha256,
            self.manifest_sha256,
        ):
            raise ValueError("GEO_INCIDENT_EVIDENCE_INVALID")
        return self

    @property
    def fingerprint(self) -> str:
        return canonical_json_hash(
            self.model_dump(mode="json", exclude={"observation_id", "observed_at"})
        )


SchemaFailure = Annotated[
    BuyerSchemaFailure | DirectorySchemaFailure | GeoIntegrityFailure,
    Field(discriminator="capability_id"),
]


class SourceSchemaIncident(IncidentModel):
    incident_id: Identifier
    first_observation: SchemaFailure
    recorded_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SCHEMA_INCIDENT_HASH_MISMATCH")
        return self


class ActiveSchemaIncident(IncidentModel):
    incident: SourceSchemaIncident
    latest_observation: SchemaFailure

    @model_validator(mode="after")
    def same_failure(self) -> Self:
        if self.incident.first_observation.fingerprint != self.latest_observation.fingerprint:
            raise ValueError("SCHEMA_INCIDENT_OBSERVATION_MISMATCH")
        return self


def incident_snapshot(items: list[ActiveSchemaIncident]) -> str:
    return canonical_json_hash([item.model_dump(mode="json") for item in items])


class BuyerSchemaProof(BuyerSchemaBinding):
    response_sha256: Digest
    observed_at: AwareDatetime


class DirectorySchemaProof(DirectorySchemaBinding):
    response_sha256: Digest
    observed_at: AwareDatetime


class GeoIntegrityProof(GeoIntegrityBinding):
    observed_at: AwareDatetime
    verified: GeoRevisionIntegrityProof

    @model_validator(mode="after")
    def exact_proof(self) -> Self:
        if (
            self.verified.layer_id,
            self.verified.revision_id,
            self.verified.spec_sha256,
            self.verified.manifest_sha256,
        ) != (
            geo_layer_id(self.capability_id),
            self.revision_id,
            self.expected_schema_sha256,
            self.manifest_sha256,
        ):
            raise ValueError("GEO_INCIDENT_PROOF_INVALID")
        return self


class DirectoryProbeCommand(IncidentModel):
    """The server alone selects the source, URL, schema and execution identity."""


class DirectoryProbeAdmission(DirectorySchemaBinding):
    schema_version: Literal["directory-schema-probe-admission/1"] = (
        "directory-schema-probe-admission/1"
    )
    operation_key_sha256: Digest
    request_sha256: Digest
    tenant_id: Identifier
    principal_id: Identifier
    incident_snapshot_sha256: Digest | None
    admitted_at: AwareDatetime
    lease_expires_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            self.lease_expires_at <= self.admitted_at
            or self.request_sha256
            != canonical_json_hash(
                {
                    "binding": {
                        "capability_id": self.capability_id,
                        "source_id": self.source_id,
                        "producer_version": self.producer_version,
                        "expected_schema_sha256": self.expected_schema_sha256,
                    },
                    "incident_snapshot_sha256": self.incident_snapshot_sha256,
                }
            )
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("DIRECTORY_PROBE_ADMISSION_INVALID")
        return self


class DirectoryProbeResult(IncidentModel):
    schema_version: Literal["directory-schema-probe-result/1"] = "directory-schema-probe-result/1"
    admission_sha256: Digest
    state: Literal["verified", "drift", "failed", "interrupted"]
    proof: DirectorySchemaProof | None = None
    incident: SourceSchemaIncident | None = None
    error_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,100}$")] | None = None
    completed_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            (self.state == "verified") != (self.proof is not None)
            or (self.state == "drift") != (self.incident is not None)
            or (self.state in {"failed", "interrupted"}) != (self.error_code is not None)
            or (
                self.incident
                and self.incident.first_observation.capability_id != "company_directory"
            )
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("DIRECTORY_PROBE_RESULT_INVALID")
        return self


class DirectorySchemaProbe(IncidentModel):
    admission: DirectoryProbeAdmission
    result: DirectoryProbeResult | None
    lease_expired: bool

    @model_validator(mode="after")
    def binding(self) -> Self:
        if self.result and (
            self.result.admission_sha256 != self.admission.sha256
            or self.result.completed_at < self.admission.admitted_at
            or (
                self.result.incident
                and (
                    self.result.incident.first_observation.expected_schema_sha256
                    != self.admission.expected_schema_sha256
                    or self.result.incident.first_observation.observed_at > self.result.completed_at
                )
            )
            or (
                self.result.proof
                and (
                    self.result.proof.expected_schema_sha256
                    != self.admission.expected_schema_sha256
                    or not self.admission.admitted_at
                    <= self.result.proof.observed_at
                    <= self.result.completed_at
                )
            )
        ):
            raise ValueError("DIRECTORY_PROBE_RESULT_BINDING_INVALID")
        return self


SchemaProof = Annotated[
    BuyerSchemaProof | DirectorySchemaProof | GeoIntegrityProof,
    Field(discriminator="capability_id"),
]


class SchemaRestoreProof(IncidentModel):
    incident_ids: Annotated[list[Identifier], Field(min_length=1, max_length=20)]
    snapshot_sha256: Digest
    started_at: AwareDatetime
    completed_at: AwareDatetime
    sources: Annotated[list[SchemaProof], Field(min_length=1, max_length=20)]
    geo_current: GeoRevisionIntegrityProof | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def unique(self) -> Self:
        if (
            len(set(self.incident_ids)) != len(self.incident_ids)
            or len({item.source_id for item in self.sources}) != len(self.sources)
            or self.completed_at < self.started_at
            or any(
                not self.started_at <= item.observed_at <= self.completed_at
                for item in self.sources
            )
        ):
            raise ValueError("SCHEMA_RESTORE_PROOF_INVALID")
        geo = [item for item in self.sources if isinstance(item, GeoIntegrityProof)]
        if geo:
            if (
                len(geo) != len(self.sources)
                or self.geo_current is None
                or self.geo_current.pointer_identity is None
                or any(
                    item.verified.layer_id != self.geo_current.layer_id
                    or item.verified.spec_sha256 != self.geo_current.spec_sha256
                    for item in geo
                )
            ):
                raise ValueError("GEO_RESTORE_CURRENT_PROOF_INVALID")
        elif self.geo_current is not None:
            raise ValueError("GEO_RESTORE_CURRENT_PROOF_INVALID")
        elif len(self.sources) > 3:
            raise ValueError("SCHEMA_RESTORE_PROOF_INVALID")
        return self
