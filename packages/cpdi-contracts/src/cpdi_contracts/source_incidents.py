"""Typed SECOP metadata incidents; no transport or inferred meaning classification."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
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


class SourceSchemaIncident(IncidentModel):
    incident_id: Identifier
    first_observation: BuyerSchemaFailure
    recorded_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SCHEMA_INCIDENT_HASH_MISMATCH")
        return self


class ActiveSchemaIncident(IncidentModel):
    incident: SourceSchemaIncident
    latest_observation: BuyerSchemaFailure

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


class SchemaRestoreProof(IncidentModel):
    incident_ids: Annotated[list[Identifier], Field(min_length=1, max_length=20)]
    snapshot_sha256: Digest
    started_at: AwareDatetime
    completed_at: AwareDatetime
    sources: Annotated[list[BuyerSchemaProof], Field(min_length=1, max_length=3)]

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
        return self
