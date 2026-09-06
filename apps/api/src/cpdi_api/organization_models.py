"""Current organization serving extension; frozen R1 stays unchanged."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import CaseFilters


class CaseListQuery(CaseFilters):
    """One documented query model: FastAPI flattens it, including pagination."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceProjectionEvidence(ClosedModel):
    source_url: str
    query: list[tuple[str, str]]
    retrieved_at: str
    source_body_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_bytes: int = Field(ge=0, le=16 * 1024 * 1024)
    projection_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    normalization_version: str
    retention: Literal["organization_projection_only"]


class OrganizationObservation(ClosedModel):
    nit: str = Field(pattern=r"^[1-9][0-9]{8}$")
    name: str = Field(min_length=1, max_length=500)
    department_label: str | None
    municipality_label: str | None
    ciiu_literal: str | None
    source_year: int | None
    identifier_scheme: Literal["NIT_CO_BASE"]
    identity_status: Literal["source_observation_not_canonical"]


class OrganizationLookup(ClosedModel):
    version: Literal["supersoc-organization-lookup/1"]
    observations: list[OrganizationObservation] = Field(max_length=100)
    source_rows: int = Field(ge=0, le=101)
    truncated: bool
    coverage: Literal["supersoc_publication_only_not_all_companies"]
    auto_merge: Literal[False]
    evidence: SourceProjectionEvidence
    cache_status: Literal["fetched", "reused"]
    scratch_removed: Literal[True]


class ScreeningCandidate(ClosedModel):
    listing_id: str = Field(pattern=r"^[0-9]+$")
    name: str
    programs: str
    matched_name: str
    method: Literal["normalized_primary_name", "normalized_strong_alias"]


class OrganizationScreening(ClosedModel):
    version: Literal["ofac-organization-names/1"]
    status: Literal[
        "unavailable", "candidates_require_review", "no_name_candidate_in_checked_scope"
    ]
    candidates: list[ScreeningCandidate] = Field(max_length=50)
    evidence: list[SourceProjectionEvidence] = Field(max_length=2)
    errors: list[str]
    clearance: Literal[False]
    auto_merge: Literal[False]
    not_checked: list[str]
    aliases_complete: bool
    primary_organizations_checked: int = Field(ge=0)
    strong_aliases_checked: int = Field(ge=0)
    truncated: bool

    @model_validator(mode="after")
    def coherent_coverage(self):
        if self.status == "unavailable":
            if (
                self.evidence
                or self.candidates
                or self.primary_organizations_checked
                or self.strong_aliases_checked
                or self.aliases_complete
                or not self.errors
            ):
                raise ValueError("SCREENING_COVERAGE_INCONSISTENT")
        else:
            if not self.evidence or self.primary_organizations_checked < 1:
                raise ValueError("SCREENING_EVIDENCE_REQUIRED")
            if (self.status == "candidates_require_review") != bool(self.candidates):
                raise ValueError("SCREENING_CANDIDATES_INCONSISTENT")
            expected = ["SDN.CSV", "ALT.CSV"] if self.aliases_complete else ["SDN.CSV"]
            if [e.source_url.rsplit("/", 1)[-1] for e in self.evidence] != expected:
                raise ValueError("SCREENING_SOURCES_INCONSISTENT")
            if not self.aliases_complete and (self.strong_aliases_checked or not self.errors):
                raise ValueError("SCREENING_ALIASES_INCONSISTENT")
        return self
