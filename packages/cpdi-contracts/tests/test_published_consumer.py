"""Exact source excerpts and closed selection semantics; no synthetic statistics."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.published_consumer import (
    FAMILIES,
    PublishedBrief,
    PublishedBriefRequest,
    PublishedCell,
    PublishedSnapshot,
)

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/surveys/published-consumer-cells.json"
ROWS = [json.loads(text) for text in json.loads(FIXTURE.read_text())["cells_json"]]


def brief(rows=ROWS):
    cells = [PublishedCell.from_record(row) for row in rows]
    request = PublishedBriefRequest(
        title="Celdas publicadas",
        question="Pregunta de revisión",
        registry_revision="a" * 64,
        cells=[c.selection for c in cells],
    )
    snapshot = PublishedSnapshot(
        registry_revision=request.registry_revision,
        source_revisions={
            "survey-discovery": "b" * 64,
            "survey-indicators": "c" * 64,
            "household-indicators": "d" * 64,
        },
        cells=cells,
    )
    return PublishedBrief.build(request, snapshot, "tenant-a", "actor-a")


def test_all_reviewed_families_retain_original_bytes_and_unknowns():
    result = brief()
    assert {c.record()["family"] for c in result.snapshot.cells} == set(FAMILIES)
    assert [c.record() for c in result.snapshot.cells] == ROWS
    duration = [
        c.record()
        for c in result.snapshot.cells
        if c.record()["unit"] == "minutes_per_participant_day"
    ]
    assert duration and all(row["denominator"]["published_value"] is None for row in duration)
    publication = next(c.record() for c in result.snapshot.cells if c.record().get("unbound_anda"))
    assert publication["anda_study_id"] is None and publication["study_id"].startswith(
        "publication-"
    )
    assert any(c.record()["confidence_interval"] is None for c in result.snapshot.cells)


@pytest.mark.parametrize("field", ["row_sha256", "question_id", "period", "domain_id", "cohort_id"])
def test_rehashed_outer_cannot_change_an_explicit_selection(field):
    raw = brief().model_dump(mode="json")
    raw["request"]["cells"][0][field] = "wrong" if field == "period" else "0" * 64
    raw["sha256"] = canonical_json_hash({k: v for k, v in raw.items() if k != "sha256"})
    with pytest.raises(ValueError):
        PublishedBrief.model_validate(raw)


def test_duplicate_and_twenty_cell_bound():
    cell = PublishedCell.from_record(ROWS[0]).selection
    for cells in ([cell, cell], [cell] * 21, []):
        with pytest.raises(ValueError):
            PublishedBriefRequest(
                title="Test", question="Test", registry_revision="a" * 64, cells=cells
            )


@pytest.mark.parametrize(
    "mode", ["family", "source", "study", "unit", "publication", "missing-value"]
)
def test_unreviewed_owner_and_shape_refused(mode):
    raw = deepcopy(next(row for row in ROWS if row["family"] == "EGIT"))
    if mode == "family":
        raw["family"] = "invented"
    elif mode == "source":
        raw["source_url"] = "https://example.com/annex.xlsx"
    elif mode == "study":
        raw["study_id"] = "910"
    elif mode == "unit":
        raw["unit"] = "potential_customers"
    elif mode == "missing-value":
        raw["value"] = None
    else:
        raw["unbound_anda"] = True
    with pytest.raises(ValueError):
        PublishedCell.from_record(raw)


def test_different_annex_or_denominator_never_shares_a_question_scope():
    result = brief()
    enut = [c for c in result.snapshot.cells if c.record()["family"] == "ENUT"]
    assert len({c.selection.domain_id for c in enut}) == 2
    assert len({c.selection.cohort_id for c in enut}) >= 2
