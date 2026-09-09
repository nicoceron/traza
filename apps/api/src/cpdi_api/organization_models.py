"""Current organization serving extension; frozen R1 stays unchanged."""

import hashlib
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import CaseFilters, canonical_json_dumps

OFAC_SDN_URL = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV"
OFAC_ALT_URL = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/ALT.CSV"
UN_URL = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"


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


class SourceScreeningCandidate(ScreeningCandidate):
    """A source listing and name agreement; never a shared canonical identity."""

    source_key: str | None = Field(pattern=r"^[A-Za-z0-9._-]{1,80}$")
    # A literal upstream token, not an asserted valid calendar date.
    listed_on: str | None = Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f]+$")
    version_num: str | None = Field(pattern=r"^[0-9]{1,32}$")
    alias_quality: str | None
    alias_type: str | None


class ScreeningSourceCheck(ClosedModel):
    source_id: Literal["OFAC_SDN", "UN_SECURITY_COUNCIL"]
    normalization_version: Literal[
        "ofac-organization-names/1", "unsc-organization-names/3:primary-strong/1"
    ]
    status: Literal["matched", "no_name_candidate", "partial", "unavailable"]
    candidates: list[SourceScreeningCandidate] = Field(max_length=50)
    evidence: list[SourceProjectionEvidence] = Field(max_length=2)
    errors: list[str] = Field(max_length=20)
    list_version: str | None = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    source_updated_at: str | None
    checked_at: AwareDatetime
    cache_status: Literal["fetched", "reused", "partial", "unavailable"]
    aliases_complete: bool
    primary_organizations_checked: int = Field(ge=0)
    strong_aliases_checked: int = Field(ge=0)
    truncated: bool
    clearance: Literal[False]
    auto_merge: Literal[False]
    not_checked: list[str]

    @model_validator(mode="after")
    def coherent_source(self):
        is_ofac = self.source_id == "OFAC_SDN"
        expected_version = (
            "ofac-organization-names/1"
            if is_ofac
            else ("unsc-organization-names/3:primary-strong/1")
        )
        if self.normalization_version != expected_version:
            raise ValueError("SCREENING_SOURCE_VERSION_INCONSISTENT")
        if self.status == "unavailable":
            if (
                self.evidence
                or self.candidates
                or self.list_version
                or self.source_updated_at
                or self.primary_organizations_checked
                or self.strong_aliases_checked
                or self.aliases_complete
                or self.truncated
                or not self.errors
                or self.cache_status != "unavailable"
            ):
                raise ValueError("SCREENING_UNAVAILABLE_INCONSISTENT")
            return self
        if not self.evidence or not self.primary_organizations_checked:
            raise ValueError("SCREENING_EVIDENCE_REQUIRED")
        expected_urls = (
            ([OFAC_SDN_URL, OFAC_ALT_URL] if self.aliases_complete else [OFAC_SDN_URL])
            if is_ofac
            else [UN_URL]
        )
        if [item.source_url for item in self.evidence] != expected_urls:
            raise ValueError("SCREENING_SOURCES_INCONSISTENT")
        if any(item.query for item in self.evidence):
            raise ValueError("SCREENING_PRIVATE_QUERY_FORBIDDEN")
        if self.evidence[0].normalization_version != expected_version:
            raise ValueError("SCREENING_EVIDENCE_VERSION_INCONSISTENT")
        if (
            is_ofac
            and self.aliases_complete
            and self.evidence[1].normalization_version
            != (f"{expected_version}:{self.evidence[0].projection_sha256}")
        ):
            raise ValueError("SCREENING_ALIAS_REVISION_INCONSISTENT")
        version_body = canonical_json_dumps(
            [(item.source_url, item.source_body_sha256) for item in self.evidence]
        ).encode()
        if self.list_version != f"sha256:{hashlib.sha256(version_body).hexdigest()}":
            raise ValueError("SCREENING_LIST_VERSION_INCONSISTENT")
        partial = not self.aliases_complete or bool(self.errors)
        if (self.status == "partial") != partial:
            raise ValueError("SCREENING_PARTIAL_INCONSISTENT")
        if not partial and (
            (self.status == "matched") != bool(self.candidates)
            or self.cache_status not in {"fetched", "reused"}
        ):
            raise ValueError("SCREENING_CANDIDATES_INCONSISTENT")
        if partial and (not self.errors or self.cache_status != "partial"):
            raise ValueError("SCREENING_PARTIAL_ERRORS_REQUIRED")
        if is_ofac and not self.aliases_complete and self.strong_aliases_checked:
            raise ValueError("SCREENING_ALIASES_INCONSISTENT")
        if self.truncated and len(self.candidates) != 50:
            raise ValueError("SCREENING_TRUNCATION_INCONSISTENT")
        for candidate in self.candidates:
            un_fields = (
                candidate.source_key,
                candidate.listed_on,
                candidate.version_num,
                candidate.alias_quality,
                candidate.alias_type,
            )
            if (is_ofac and any(value is not None for value in un_fields)) or (
                not is_ofac and (candidate.source_key is None or candidate.version_num is None)
            ):
                raise ValueError("SCREENING_CANDIDATE_SOURCE_INCONSISTENT")
            if candidate.method == "normalized_strong_alias" and (
                (is_ofac and not self.aliases_complete)
                or not self.strong_aliases_checked
                or (
                    not is_ofac
                    and (candidate.alias_quality or "").strip().casefold()
                    not in {"good", "good quality", "strong"}
                )
            ):
                raise ValueError("SCREENING_ALIAS_QUALITY_INCONSISTENT")
        return self


class OrganizationScreening(ClosedModel):
    """Legacy fields describe OFAC only; checks describe each independent source."""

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
    # Legacy producers can omit this additive field. Current runtime emits both checks.
    checks: list[ScreeningSourceCheck] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def coherent_coverage(self):
        if self.checks:
            if [check.source_id for check in self.checks] != ["OFAC_SDN", "UN_SECURITY_COUNCIL"]:
                raise ValueError("SCREENING_CHECKS_INCONSISTENT")
            ofac = self.checks[0]
            for field in (
                "evidence",
                "errors",
                "aliases_complete",
                "primary_organizations_checked",
                "strong_aliases_checked",
                "truncated",
                "not_checked",
            ):
                if getattr(self, field) != getattr(ofac, field):
                    raise ValueError("SCREENING_LEGACY_VIEW_INCONSISTENT")
            if [row.model_dump() for row in self.candidates] != [
                row.model_dump(include=set(ScreeningCandidate.model_fields))
                for row in ofac.candidates
            ] or (self.status == "unavailable") != (ofac.status == "unavailable"):
                raise ValueError("SCREENING_LEGACY_VIEW_INCONSISTENT")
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
