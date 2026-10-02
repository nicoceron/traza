"""Real retained-publication acceptance plus isolated fail-closed mutations."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from ops.runtime.survey_briefs import BRIEF_ID, SurveyBriefReads
from ops.runtime.survey_reads import SurveyReads

from cpdi_contracts import ContractViolation, canonical_json_hash

pytestmark = pytest.mark.retained_data("survey-discovery")

DATA = Path(__file__).resolve().parents[2] / "releases/native_stack_r1/data"


@pytest.fixture(scope="module")
def reader():
    # Actual shipped source replays and study/hash bindings; no mocked acceptance data.
    return SurveyReads(DATA)


def test_real_publications_exact_twelve_cells_and_universes(reader):
    service = SurveyBriefReads(reader)
    result = service.build("internet")
    assert result["status"] == "published_context"
    assert result["brief_id"] == BRIEF_ID
    assert result["total"] == len(result["items"]) == 12
    assert not result["truncated"]
    assert result["comparisons"] == []
    assert [s["available_count"] for s in result["sections"]] == [3, 9]
    assert [s["period"] for s in result["sections"]] == ["2025", "2024"]
    for row in result["items"]:
        original = next(
            r
            for r in reader.indicators(row["study_id"])["items"]
            if r["indicator_id"] == row["indicator_id"]
        )
        assert row == original  # Every citation, null, interval and caveat survives unchanged.
        assert row["unit"] == "percent"
        assert row["geography"]["code"] is None
        assert len(row["source_sha256"]) == 64
        assert row["source_locator"]["context_cells"]
    ecv = result["items"][0]
    assert ecv["value"] == 73.9154904558
    assert ecv["population"] == "Hogares"
    assert ecv["confidence_interval"] is None
    assert result["items"][3]["value"] == 90.4
    assert "QUE USARON" in result["items"][3]["population"]
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert service.build("internet") == result
    digest = result.pop("result_hash")
    assert digest == canonical_json_hash(result)


def test_limits_family_and_independent_return_values(reader):
    service = SurveyBriefReads(reader)
    result = service.build(limit=1)
    assert result["total"] == 12 and result["truncated"]
    assert len(result["items"]) == 1
    assert result["sections"][1]["indicator_ids"] == []
    assert result["sections"][1]["available_count"] == 9
    result["items"][0]["population"] = "isolated caller mutation"
    assert service.build()["items"][0]["population"] == "Hogares"
    assert service.build(family="ECV")["total"] == 3
    assert service.build(family="ENTIC Hogares")["total"] == 9


@pytest.mark.parametrize(
    "args",
    [
        {"limit": 0},
        {"limit": 21},
        {"limit": True},
        {"query": "x" * 121},
        {"query": "ia " * 17},
        {"family": "x" * 81},
        {"query": None},
    ],
)
def test_input_bounds(reader, args):
    with pytest.raises(ContractViolation):
        SurveyBriefReads(reader).build(**args)


@pytest.mark.parametrize(
    "args", [{"query": "videojuegos"}, {"family": "ECC"}, {"query": "SELECT * FROM people"}]
)
def test_unavailable_recipe_is_not_a_fabricated_answer(reader, args):
    result = SurveyBriefReads(reader).build(**args)
    assert result["status"] == "no_matching_brief"
    assert result["items"] == [] and result["total"] == 0
    assert result["unanswered_questions"]


def test_query_only_discovers_fixed_question_not_a_demand_answer(reader):
    result = SurveyBriefReads(reader).build("internet demanda compradores")
    assert result["query_role"] == "discovery_only"
    assert result["question"] == SurveyBriefReads(reader).build()["question"]
    assert result["comparisons"] == []
    assert any("demand" in text for text in result["limitations"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("unit", "count"),
        ("period", "2024"),
        ("population", "All people"),
        ("source_sha256", "0" * 64),
        ("source_url", "https://example.org/no-evidence"),
        ("value", None),
        ("value", True),
        ("value", float("nan")),
        ("value", 101),
        ("geography", {"level": "department", "code": "05", "label": "Antioquia"}),
        ("source_locator", {"worksheet": "Cuadro 9", "cell": "BV16", "context_cells": ["A1"]}),
    ],
)
def test_changed_selected_contract_fails_closed(reader, monkeypatch, field, value):
    original = reader.indicators

    def altered(study_id, **kwargs):
        page = deepcopy(original(study_id, **kwargs))
        if study_id == "905":
            page["items"][0][field] = value
        return page

    monkeypatch.setattr(reader, "indicators", altered)
    with pytest.raises(ContractViolation):
        SurveyBriefReads(reader).build()


def test_missing_cells_partial_not_zero_and_duplicate_rejected(reader, monkeypatch):
    original = reader.indicators

    def missing(study_id, **kwargs):
        page = deepcopy(original(study_id, **kwargs))
        if study_id == "905":
            page["items"] = page["items"][1:]
            page["total"] -= 1
        return page

    monkeypatch.setattr(reader, "indicators", missing)
    result = SurveyBriefReads(reader).build()
    assert result["status"] == "partial_context" and result["total"] == 11
    assert result["sections"][0]["missing_indicator_ids"] == ["dane-ecv-2025-internet-bv16"]

    def duplicate(study_id, **kwargs):
        page = deepcopy(original(study_id, **kwargs))
        page["items"].append(page["items"][0])
        page["total"] += 1
        return page

    monkeypatch.setattr(reader, "indicators", duplicate)
    with pytest.raises(ContractViolation):
        SurveyBriefReads(reader).build()


def test_no_materialization_and_no_silent_page_truncation(reader, monkeypatch):
    original = reader.indicators

    def empty(study_id, **kwargs):
        page = deepcopy(original(study_id, **kwargs))
        return {**page, "status": "not_materialized", "items": [], "total": 0}

    monkeypatch.setattr(reader, "indicators", empty)
    result = SurveyBriefReads(reader).build()
    assert result["status"] == "not_materialized"
    assert result["total"] == 0 and result["items"] == []
    assert sum(len(s["missing_indicator_ids"]) for s in result["sections"]) == 12

    def truncated(study_id, **kwargs):
        page = deepcopy(original(study_id, **kwargs))
        page["items"] = page["items"][:1]
        return page

    monkeypatch.setattr(reader, "indicators", truncated)
    with pytest.raises(ContractViolation):
        SurveyBriefReads(reader).build()


def test_zero_preserved_without_missing_value_substitution(reader, monkeypatch):
    # Isolated boundary check, not a claim that the official estimate equals zero.
    original = reader.indicators

    def zero(study_id, **kwargs):
        page = deepcopy(original(study_id, **kwargs))
        page["items"][0]["value"] = 0
        return page

    monkeypatch.setattr(reader, "indicators", zero)
    assert SurveyBriefReads(reader).build()["items"][0]["value"] == 0


def test_release_change_between_sections_fails_closed(reader, monkeypatch):
    original = reader.indicators
    monkeypatch.setattr(reader, "revision", reader.revision)

    def changed(study_id, **kwargs):
        page = original(study_id, **kwargs)
        reader.revision = "0" * 64
        return page

    monkeypatch.setattr(reader, "indicators", changed)
    with pytest.raises(ContractViolation):
        SurveyBriefReads(reader).build()
