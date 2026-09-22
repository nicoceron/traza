"""Shared isolated vectors prove Python/browser/report replay compatibility."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from cpdi_contracts import IntegrityFailure, canonical_json_hash
from cpdi_reports.scenarios import scenario_report_section


def vectors():
    return json.loads(
        (Path(__file__).resolve().parents[3] / "apps/web/tests/scenarios.fixture.json").read_text()
    )


@pytest.mark.parametrize("kind", ["paint", "laundry", "delivered"])
def test_scenario_report_recomputes_and_preserves_each_input(kind):
    result = vectors()[kind]
    section = scenario_report_section(result)
    assert section["classification"] == "private_case_record"
    rendered = "\n".join(entry["text"] for entry in section["entries"])
    assert result["result"] in rendered
    assert result["formula"] in rendered
    assert result["sha256"] in rendered
    assert "no es demanda observada" in section["entries"][0]["label"]
    for key, item in result["request"]["inputs"].items():
        entry = next(item for item in section["entries"] if item["label"] == f"Entrada: {key}")
        assert entry["record"] == item
        assert item["locator"] in entry["text"]
        assert item["valid_until"] in entry["text"]
    for sensitivity in result["sensitivity"]:
        assert sensitivity["low_result"] in rendered
        assert "no es un intervalo de confianza" in rendered
    if kind == "delivered":
        assert "Costos gravados: product" in rendered


def test_scenario_report_rejects_rehashed_wrong_formula_output():
    result = deepcopy(vectors()["paint"])
    result["result"] = "999"
    result["sha256"] = canonical_json_hash({k: v for k, v in result.items() if k != "sha256"})
    with pytest.raises(IntegrityFailure) as caught:
        scenario_report_section(result)
    assert caught.value.to_error_detail().code == "SCENARIO_REPORT_RECOMPUTATION_MISMATCH"


def test_scenario_report_rejects_tampered_inputs_before_rendering():
    result = vectors()["paint"]
    result["request"]["inputs"]["area"]["value"] = "999"
    with pytest.raises(ValidationError, match="INPUT_HASH"):
        scenario_report_section(result)
