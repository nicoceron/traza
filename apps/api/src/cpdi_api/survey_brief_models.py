"""Closed published-context brief; never an unrestricted analytical answer."""

from typing import Literal

from pydantic import Field, model_validator

from cpdi_contracts import canonical_json_hash

from .survey_models import Closed, Digest, HouseholdIndicator, SurveyId, Text


class SurveyBriefSection(Closed):
    section_id: Text
    question: Text
    study_id: SurveyId
    family: Text
    period: Text
    population: Text
    unit: Literal["percent"]
    expected_count: int = Field(ge=0)
    available_count: int = Field(ge=0)
    missing_indicator_ids: list[str]
    indicator_ids: list[str]

    @model_validator(mode="after")
    def coherent(self):
        if self.available_count + len(self.missing_indicator_ids) != self.expected_count:
            raise ValueError("SURVEY_BRIEF_SECTION_COUNT")
        if len(self.indicator_ids) > self.available_count:
            raise ValueError("SURVEY_BRIEF_SECTION_PAGE")
        if len(set(self.missing_indicator_ids)) != len(self.missing_indicator_ids) or set(
            self.missing_indicator_ids
        ).intersection(self.indicator_ids):
            raise ValueError("SURVEY_BRIEF_MISSING_BINDING")
        return self


class SurveyBrief(Closed):
    version: Literal["survey-briefs/1"]
    brief_id: Literal["digital-access-ai-use/1"]
    title: Text
    question: Text
    query: str = Field(max_length=120)
    query_role: Literal["discovery_only"]
    family: str = Field(max_length=80)
    status: Literal["no_matching_brief", "not_materialized", "partial_context", "published_context"]
    items: list[HouseholdIndicator] = Field(max_length=20)
    total: int = Field(ge=0, le=12)
    truncated: bool
    limit: int = Field(ge=1, le=20)
    sections: list[SurveyBriefSection] = Field(max_length=2)
    comparisons: list[str] = Field(max_length=0)
    limitations: list[str]
    unanswered_questions: list[str]
    registry_revision: Digest
    source_revisions: dict[str, Digest]
    result_hash: Digest

    @model_validator(mode="after")
    def coherent(self):
        ids = {row.indicator_id for row in self.items}
        if len(ids) != len(self.items) or len(self.items) != min(self.total, self.limit):
            raise ValueError("SURVEY_BRIEF_PAGE")
        if self.truncated != (self.total > self.limit):
            raise ValueError("SURVEY_BRIEF_TRUNCATION")
        bound = [key for section in self.sections for key in section.indicator_ids]
        if set(bound) != ids or len(bound) != len(ids):
            raise ValueError("SURVEY_BRIEF_BINDING")
        if self.items and not self.source_revisions:
            raise ValueError("SURVEY_BRIEF_REVISION_MISSING")
        if sum(section.available_count for section in self.sections) != self.total:
            raise ValueError("SURVEY_BRIEF_TOTAL")
        expected_status = (
            "no_matching_brief"
            if not self.sections
            else "not_materialized"
            if not self.total
            else "partial_context"
            if any(section.missing_indicator_ids for section in self.sections)
            else "published_context"
        )
        if self.status != expected_status or len(
            {section.section_id for section in self.sections}
        ) != len(self.sections):
            raise ValueError("SURVEY_BRIEF_STATUS")
        for section in self.sections:
            for row in self.items:
                if row.indicator_id in section.indicator_ids and any(
                    getattr(row, field) != getattr(section, field)
                    for field in ("study_id", "family", "period", "population", "unit")
                ):
                    raise ValueError("SURVEY_BRIEF_SECTION_SCOPE")
        # Integrity consistency only, not publisher authentication. Source-specific
        # annex/cell interpretation remains owned by the evidence-replaying producer.
        if (
            canonical_json_hash(
                self.model_dump(mode="json", exclude_unset=True, exclude={"result_hash"})
            )
            != self.result_hash
        ):
            raise ValueError("SURVEY_BRIEF_HASH_MISMATCH")
        return self
