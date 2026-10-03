"""Actual retained reader acceptance, distinct from isolated API fixtures."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from ops.runtime.survey_briefs import SurveyBriefReads
from ops.runtime.survey_reads import SurveyReads

from cpdi_contracts import ContractViolation
from cpdi_contracts.consumer_briefs import ConsumerCarePreview, ConsumerCareRequest

pytestmark = pytest.mark.retained_data("survey-discovery")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def reader():
    return SurveyReads(ROOT / "releases/native_stack_r1/data")


@pytest.mark.parametrize("name", ["comparable", "eight-regions"])
def test_real_source_replay_exact_selected_cells_and_legacy_digital_unchanged(reader, name):
    raw = json.loads((ROOT / f"fixtures/surveys/enut-care-{name}.json").read_text())
    request = ConsumerCareRequest.model_validate(raw["request"])
    digital_before = SurveyBriefReads(reader).build()
    snapshot = reader.consumer_snapshot(request)
    assert snapshot.model_dump(mode="json") == raw["snapshot"]
    result = ConsumerCarePreview.build(request, snapshot, "test-tenant", "test-actor")
    assert result.model_dump(mode="json") == raw
    assert SurveyBriefReads(reader).build() == digital_before


@pytest.mark.parametrize("mode", ["missing", "duplicate", "denominator", "wrong-source"])
def test_reader_refuses_incomplete_or_altered_selected_source_rows(reader, monkeypatch, mode):
    request = ConsumerCareRequest.model_validate(
        json.loads((ROOT / "fixtures/surveys/enut-care-comparable.json").read_text())["request"]
    )
    rows = deepcopy(reader.indicator_rows["910"])
    index = next(
        i
        for i, row in enumerate(rows)
        if row["geographic_scope"] == request.annex
        and row["source_locator"]["sheet"] == "Cuadro_11"
        and row["source_locator"]["cell"] == "E13"
    )
    if mode == "missing":
        rows.pop(index)
    elif mode == "duplicate":
        rows.append(deepcopy(rows[index]))
    elif mode == "denominator":
        rows[index]["denominator"]["kind"] = "participants"
    else:
        rows[index]["source_sha256"] = "0" * 64
    monkeypatch.setitem(reader.indicator_rows, "910", rows)
    with pytest.raises(ContractViolation):
        reader.consumer_snapshot(request)
