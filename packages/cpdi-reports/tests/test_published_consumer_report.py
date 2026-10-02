"""Complete family evidence and unknowns in the fetch-free appendix."""

import json
from pathlib import Path

import pytest

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.published_consumer import (
    PublishedBrief,
    PublishedBriefRequest,
    PublishedCell,
    PublishedSnapshot,
)
from cpdi_reports.published_consumer import published_consumer_section


def retained():
    path = Path(__file__).resolve().parents[3] / "fixtures/surveys/published-consumer-cells.json"
    cells = [
        PublishedCell.from_record(json.loads(raw))
        for raw in json.loads(path.read_text())["cells_json"]
    ]
    request = PublishedBriefRequest(
        title="Publicado",
        question="Revisión",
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


def test_all_cells_have_inseparable_meaning_and_exact_original_bytes():
    brief = retained()
    section = published_consumer_section(brief.model_dump(mode="json"))
    assert [entry["record"] for entry in section["entries"][1:]] == [
        cell.model_dump(mode="json") for cell in brief.snapshot.cells
    ]
    text = "\n".join(entry["text"] for entry in section["entries"])
    assert "cantidad no publicada; no calculada" in text
    assert "No verificado; no se supone 95%" in text
    assert "511 minutos por participante" in text
    assert "miles de COP por hogar adquirente" in text
    assert "No se infiere demanda" in text


def test_changed_retained_cell_is_refused_before_appendix_render():
    raw = retained().model_dump(mode="json")
    raw["snapshot"]["cells"][0]["row_json"] = "{}"
    with pytest.raises(IntegrityFailure):
        published_consumer_section(raw)
