"""Additive public survey contracts; population estimates are not microdata previews."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import JsonValue
from cpdi_contracts.published_indicators import CulturalIndicator, HouseholdIndicator

SurveyId = Annotated[str, Field(pattern=r"^(?:[0-9]{1,8}|publication-[a-f0-9]{24})$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1)]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SurveyStudySummary(Closed):
    study_id: SurveyId
    title: Text
    family: str | None
    study_url: str
    variable_count: int = Field(ge=0)
    indicator_count: int = Field(ge=0)
    record_type: Literal["anda_study", "official_publication"]
    semantic_approved: Literal[False]
    access_status: str
    source_observed_at: str | None


class SurveyStudyClaims(SurveyStudySummary):
    # Descriptive source claims are versioned discovery metadata, not analytical
    # approval. Builders remove sample values before this artifact can be served.
    model_config = ConfigDict(extra="allow")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)


class SurveyPage(Closed):
    version: Literal["survey-discovery/1"]
    registry_revision: Digest
    items: list[SurveyStudySummary] = Field(max_length=100)
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    families: list[str]
    anda_study_count: int = Field(ge=0)


class SurveyVariable(Closed):
    module_id: Text
    module: str | None
    definition_id: Text
    code: str | None
    label: str | None
    position: int = Field(ge=0)


class SurveyDetail(Closed):
    version: Literal["survey-discovery/1"]
    registry_revision: Digest
    study: SurveyStudyClaims
    variables: list[SurveyVariable] = Field(max_length=100)
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)


class SurveyIndicators(Closed):
    version: Literal["survey-indicators/1"]
    study_id: SurveyId
    items: list[CulturalIndicator | HouseholdIndicator] = Field(max_length=100)
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    status: Literal["published_estimates", "not_materialized", "no_matching_estimates"]
    source_revisions: dict[str, Digest]
    limitations: list[str]

    @model_validator(mode="after")
    def coherent(self):
        if any(row.study_id != self.study_id for row in self.items):
            raise ValueError("SURVEY_STUDY_MISMATCH")
        if len(self.items) > min(self.limit, max(0, self.total - self.offset)):
            raise ValueError("SURVEY_PAGE_INCONSISTENT")
        if self.status in {"not_materialized", "no_matching_estimates"} and (
            self.total or self.items
        ):
            raise ValueError("SURVEY_AVAILABILITY_INCONSISTENT")
        return self
