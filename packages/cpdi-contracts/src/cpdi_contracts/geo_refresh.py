"""Bounded local refresh receipts; these grant no serving or source authority."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_capabilities import geo_capability_id
from cpdi_contracts.geo_city import Digest, GeoRevisionRef, LayerId

RunId = Annotated[str, Field(pattern=r"^geo-[a-z0-9-]{1,80}-[a-f0-9]{12}$", max_length=97)]
SafeCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,119}$")]


class GeoRefreshRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["city-geo-refresh/1"] = "city-geo-refresh/1"
    run_id: RunId
    layer_id: LayerId
    spec_sha256: Digest
    started_at: AwareDatetime
    recorded_at: AwareDatetime
    phase: Literal["admitted", "prepared", "published", "interrupted"]
    prior: GeoRevisionRef | None
    candidate: GeoRevisionRef | None
    previous_sha256: Digest | None
    code: SafeCode | None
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
