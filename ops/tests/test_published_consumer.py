"""All retained source rows participate, without altering legacy captures."""

import hashlib
from copy import deepcopy
from pathlib import Path

import pytest
from ops.runtime.survey_briefs import SurveyBriefReads
from ops.runtime.survey_reads import SurveyReads

from cpdi_contracts import ContractViolation
from cpdi_contracts.published_consumer import FAMILIES, PublishedBriefRequest

pytestmark = pytest.mark.retained_data("survey-discovery")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def reader():
    return SurveyReads(ROOT / "releases/native_stack_r1/data")


def request(catalog):
    return PublishedBriefRequest(
        title="Celdas verificadas",
        question="Revisión del alcance publicado",
        registry_revision=catalog.registry_revision,
        cells=[catalog.items[0].selection],
    )


def test_registry_reconciles_all_5386_actual_rows_and_every_family(reader):
    expected = {
        "ECC": 1274,
        "ENUT": 3678,
        "ENLEC": 378,
        "ENPH": 13,
        "ENTIC Hogares": 9,
        "ECV": 6,
        "EGIT": 12,
        "EMICRON": 7,
        "Multipurpose": 9,
    }
    before = SurveyBriefReads(reader).build()
    expected_manifest = hashlib.sha256(
        (ROOT / "releases/native_stack_r1/data/survey-discovery/manifest.json").read_bytes()
    ).hexdigest()
    assert reader.published_questions.sources["survey-discovery"] == expected_manifest
    assert reader.discovery_revision == expected_manifest
    identities = set()
    for family in FAMILIES:
        first = reader.published_catalog({"family": family})
        assert first.total == expected[family]
        assert first.status == "published_estimates"
        assert {f.family: f.count for f in first.families} == expected
        for offset in range(0, first.total, 25):
            page = reader.published_catalog({"family": family, "offset": offset})
            for cell in page.items:
                assert cell.selection.indicator_id not in identities
                identities.add(cell.selection.indicator_id)
                # Every registry selection is accepted by the normal exact reader.
            for start in range(0, len(page.items), 20):
                cells = page.items[start : start + 20]
                selected = PublishedBriefRequest(
                    title="Page",
                    question="Retained page",
                    registry_revision=page.registry_revision,
                    cells=[c.selection for c in cells],
                )
                assert reader.published_snapshot(selected).cells == cells
    assert len(identities) == 5386
    assert identities == {
        row["indicator_id"] for rows in reader.indicator_rows.values() for row in rows
    }
    assert SurveyBriefReads(reader).build() == before


@pytest.mark.parametrize("family", list(FAMILIES))
def test_every_family_explicit_scope_and_unavailable_combination(reader, family):
    catalog = reader.published_catalog({"family": family})
    cell = catalog.items[0]
    exact = reader.published_catalog(
        {
            "family": family,
            **{
                key: getattr(cell.selection, key)
                for key in ["question_id", "period", "domain_id", "cohort_id"]
            },
        }
    )
    assert any(c.selection == cell.selection for c in exact.items)
    empty = reader.published_catalog({"family": family, "period": "not-published"})
    assert empty.status == "no_matching_estimates" and not empty.items
    assert reader.published_snapshot(request(catalog)).cells == [cell]


@pytest.mark.parametrize("mode", ["missing", "duplicate", "value", "denominator", "source"])
def test_preview_cannot_accept_changed_actual_projection(reader, monkeypatch, mode):
    catalog = reader.published_catalog({"family": "ENUT"})
    body = request(catalog)
    rows = deepcopy(reader.indicator_rows["910"])
    index = next(
        i for i, row in enumerate(rows) if row["indicator_id"] == body.cells[0].indicator_id
    )
    if mode == "missing":
        rows.pop(index)
    elif mode == "duplicate":
        rows.append(deepcopy(rows[index]))
    elif mode == "value":
        rows[index]["value"] += 1
    elif mode == "denominator":
        rows[index]["denominator"]["label"] = "Alterado"
    else:
        rows[index]["source_sha256"] = "0" * 64
    monkeypatch.setitem(reader.indicator_rows, "910", rows)
    with pytest.raises((ContractViolation, ValueError)):
        reader.published_snapshot(body)
