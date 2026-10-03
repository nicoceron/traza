"""Bounded local refresh receipts; these grant no serving or source authority."""

from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_capabilities import geo_capability_id
from cpdi_contracts.geo_city import Digest, GeoRevisionRef, LayerId

RunId = Annotated[str, Field(pattern=r"^geo-[a-z0-9-]{1,80}-[a-f0-9]{12}$", max_length=97)]
SafeCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,119}$")]
FieldName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
Geometry = Literal[
    "esriGeometryPoint",
    "esriGeometryMultipoint",
    "esriGeometryPolyline",
    "esriGeometryPolygon",
    "esriGeometryEnvelope",
    "esriGeometryMultipatch",
]


class GeoRequiredStructure(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    required_fields: Annotated[list[FieldName], Field(min_length=1, max_length=64)]
    geometry_type: Literal["esriGeometryPoint", "esriGeometryPolygon"]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.required_fields != sorted(set(self.required_fields)):
            raise ValueError("GEO_REQUIRED_STRUCTURE_ORDER")
        return self


class GeoMetadataObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["city-geo-source-structure/1"] = "city-geo-source-structure/1"
    run_id: RunId
    layer_id: LayerId
    spec_sha256: Digest
    source_url: Annotated[str, Field(min_length=1, max_length=2048)]
    source_layer_id: Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
    expected: GeoRequiredStructure
    expected_schema_sha256: Digest
    observed_schema_sha256: Digest
    observed_geometry: Geometry
    missing_fields: Annotated[list[FieldName], Field(max_length=64)]
    response_sha256: Digest
    response_bytes: Annotated[int, Field(strict=True, ge=1, le=2_000_000)]
    observed_at: AwareDatetime
    code: Literal["GEO_SOURCE_SCHEMA_CHANGED", "GEO_SOURCE_GEOMETRY_CHANGED"]

    @model_validator(mode="after")
    def exact_structure(self) -> Self:
        geo_capability_id(self.layer_id)
        url = urlsplit(self.source_url)
        if (
            not self.run_id.startswith(f"geo-{self.layer_id}-")
            or url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path.rsplit("/", 1)[-1] != str(self.source_layer_id)
            or self.expected_schema_sha256 != canonical_json_hash(self.expected)
            or self.missing_fields != sorted(set(self.missing_fields))
            or not set(self.missing_fields).issubset(self.expected.required_fields)
            or (not self.missing_fields and self.observed_geometry == self.expected.geometry_type)
            or self.code
            != (
                "GEO_SOURCE_SCHEMA_CHANGED"
                if self.missing_fields
                else "GEO_SOURCE_GEOMETRY_CHANGED"
            )
        ):
            raise ValueError("GEO_METADATA_OBSERVATION_BINDING")
        return self


class GeoRefreshRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["city-geo-refresh/1"] = "city-geo-refresh/1"
    run_id: RunId
    layer_id: LayerId
    spec_sha256: Digest
    started_at: AwareDatetime
    recorded_at: AwareDatetime
    phase: Literal["admitted", "observed", "prepared", "published", "interrupted"]
    prior: GeoRevisionRef | None
    candidate: GeoRevisionRef | None
    previous_sha256: Digest | None
    code: SafeCode | None
    source_observation: GeoMetadataObservation | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    sha256: Digest

    @model_validator(mode="after")
    def valid(self, info: ValidationInfo) -> Self:
        geo_capability_id(self.layer_id)
        if not self.run_id.startswith(f"geo-{self.layer_id}-"):
            raise ValueError("GEO_REFRESH_RUN_BINDING")
        if any(ref.layer_id != self.layer_id for ref in (self.prior, self.candidate) if ref):
            raise ValueError("GEO_REFRESH_LAYER_BINDING")
        if self.recorded_at < self.started_at:
            raise ValueError("GEO_REFRESH_TIME_BINDING")
        if (self.phase == "admitted") != (self.previous_sha256 is None):
            raise ValueError("GEO_REFRESH_CHAIN_BINDING")
        if self.phase == "admitted" and (self.candidate is not None or self.code is not None):
            raise ValueError("GEO_REFRESH_ADMISSION_BINDING")
        if self.phase == "prepared" and self.code is not None:
            raise ValueError("GEO_REFRESH_PREPARED_BINDING")
        if self.phase in {"prepared", "published"} and self.candidate is None:
            raise ValueError("GEO_REFRESH_CANDIDATE_REQUIRED")
        if self.candidate is not None and self.prior == self.candidate:
            raise ValueError("GEO_REFRESH_CANDIDATE_REUSED")
        if self.phase == "interrupted" and self.code is None:
            raise ValueError("GEO_REFRESH_FAILURE_CODE_REQUIRED")
        observation = self.source_observation
        if self.phase == "observed" and observation is None:
            raise ValueError("GEO_REFRESH_OBSERVATION_REQUIRED")
        if observation is not None and (
            self.phase not in {"observed", "interrupted"}
            or self.candidate is not None
            or (observation.run_id, observation.layer_id, observation.spec_sha256, observation.code)
            != (self.run_id, self.layer_id, self.spec_sha256, self.code)
            or not self.started_at <= observation.observed_at <= self.recorded_at
        ):
            raise ValueError("GEO_REFRESH_OBSERVATION_BINDING")
        if (
            not (info.context or {}).get("signing")
            and canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("GEO_REFRESH_HASH_INVALID")
        return self

    @classmethod
    def sign(cls, **payload):
        unsigned = cls.model_validate({**payload, "sha256": "0" * 64}, context={"signing": True})
        body = unsigned.model_dump(mode="json", exclude={"sha256"})
        return cls.model_validate({**body, "sha256": canonical_json_hash(body)})


class GeoRefreshStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: GeoRevisionRef | None
    attempts: Annotated[list[GeoRefreshRecord], Field(max_length=20)]
