"""Shared published-row grammar; retained original JSON is never normalized on capture."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.r1 import JsonValue

SurveyId = Annotated[str, Field(pattern=r"^(?:[0-9]{1,8}|publication-[a-f0-9]{24})$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Finite = Annotated[float, Field(allow_inf_nan=False, strict=True)]
Text = Annotated[str, Field(min_length=1)]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SurveyGeography(Closed):
    level: Text
    code: str | None
    label: Text


class SurveyInterval(Closed):
    lower: Finite | None
    upper: Finite | None
    level: Annotated[Finite, Field(gt=0, le=1)] | None
    half_width: Annotated[Finite, Field(ge=0)] | None = None
    unit: str | None = None
    method: str | None = None
    source_cells: list[str] | dict[str, str] | None = None

    @model_validator(mode="after")
    def coherent(self):
        if (self.lower is None) != (self.upper is None):
            raise ValueError("SURVEY_INTERVAL_INCOMPLETE")
        if self.lower is not None and self.lower > self.upper:
            raise ValueError("SURVEY_INTERVAL_REVERSED")
        return self


class CulturalLocator(Closed):
    sheet: Text
    cell: Annotated[str, Field(pattern=r"^[A-Z]+[1-9][0-9]*$")]
    supporting_cells: list[str]
    notes: list[str]


class HouseholdLocator(Closed):
    worksheet: Text
    cell: Annotated[str, Field(pattern=r"^[A-Z]+[1-9][0-9]*$")]
    context_cells: list[str]


class SurveyIndicatorBase(Closed):
    indicator_id: Text
    study_id: SurveyId
    family: Text
    label: Text
    period: Text
    geography: SurveyGeography
    population: Text
    unit: Text
    value: Finite
    source_url: Annotated[str, Field(pattern=r"^https://www\.dane\.gov\.co/[^\s]+$")]
    source_sha256: Digest
    confidence_interval: SurveyInterval | None
    cohort: dict[str, JsonValue] | None

    @model_validator(mode="after")
    def measure_bounds(self):
        if self.unit == "percent" and not 0 <= self.value <= 100:
            raise ValueError("SURVEY_PERCENT_RANGE")
        if self.confidence_interval and self.confidence_interval.unit not in (None, self.unit):
            raise ValueError("SURVEY_INTERVAL_UNIT")
        return self


class CulturalDenominator(Closed):
    kind: Text
    label: Text
    published_value: Finite | None
    source_cell: str | None
    unit: str | None


class CulturalIndicator(SurveyIndicatorBase):
    method: Literal["official_published_estimate"]
    topic: Text
    question: Text
    reference_period: str | None
    geographic_scope: Text
    published_value: str | Finite
    source_locator: CulturalLocator
    denominator: CulturalDenominator
    coefficient_of_variation_percent: Annotated[Finite, Field(ge=0)] | None
    caveats: list[str]
    transformation: str | None = None


class HouseholdUncertainty(Closed):
    method: Literal["published_annex"]
    level: Annotated[Finite, Field(gt=0, le=1)] | None
    margin: Annotated[Finite, Field(ge=0)] | None
    coefficient_of_variation_as_published: Finite | str | None
    source_cells: dict[str, str]


class HouseholdIndicator(SurveyIndicatorBase):
    record_type: Literal["anda_study", "official_publication"] | None = None
    anda_study_id: str | None = None
    unbound_anda: bool = False
    status: Literal["verified_published_aggregate_scoped"]
    source_locator: HouseholdLocator
    uncertainty: HouseholdUncertainty
    vintage: str
    historical: bool
    limitations: list[str]


