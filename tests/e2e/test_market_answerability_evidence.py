"""Offline checks that the answerability matrix and crosswalk match tracked retained evidence.

No transport and no synthetic rows: the tracked DANE annex indicators, decision backbone and
source metadata are the inputs. The official CIIU PDF is not retained in Git; its full
rebuild runs only where ``CPDI_CIIU_PDF`` points at the pinned document.
"""

import gzip
import importlib.util
import json
import os
from collections import defaultdict
from pathlib import Path

import pytest

from cpdi_contracts.industry_crosswalk import RESOURCE, load_industry_crosswalk
from cpdi_contracts.market_answerability import answerability_cell

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "industry_crosswalk_builder", ROOT / "releases/native_stack_r1/build_industry_crosswalk.py"
)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)
INDICATORS = (
    ROOT / "releases/native_stack_r1/data/household-indicators/indicators.jsonl.gz",
    ROOT / "releases/native_stack_r1/data/survey-indicators/indicators.jsonl.gz",
)
MONEY = {"thousand_COP_per_acquiring_household_month", "COP_per_person_day"}


def units_by_family():
    units = defaultdict(set)
    for path in INDICATORS:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                units[row["family"]].add(row["unit"])
    return units


def test_routed_survey_families_publish_the_evidence_class_they_are_routed_for():
    units = units_by_family()
    expenditure = answerability_cell("households", "published_expenditure").survey_families
    assert expenditure == ["ENPH", "EGIT"]
    assert all(units[family] & MONEY for family in expenditure)
    for channel in ("households", "private_businesses"):
        incidence = answerability_cell(channel, "published_incidence").survey_families
        assert incidence and all("percent" in units[family] for family in incidence)
    # Acquisition-only cells never claim a monetary field.
    assert "ENPH" not in answerability_cell("households", "published_incidence").survey_families
    assert not units["ENPH"] - MONEY


def test_crosswalk_targets_and_quotes_reproduce_from_tracked_evidence():
    crosswalk = load_industry_crosswalk()
    groups = BUILDER._gdp_groups()
    assert {
        item.code: item.label for item in crosswalk.targets if item.scheme == "DANE-PIB-ACTIVIDAD"
    } == groups
    evidence = {item.evidence_id: item for item in crosswalk.evidence}
    assert evidence["rnt-metadata"].quotes == BUILDER._rnt_quotes()
    assert evidence["eva-metadata"].quotes == [BUILDER._eva_quote()]
    assert list(BUILDER.GDP_GROUPS) == [
        "A",
        "B",
        "C",
        "D+E",
        "F",
        "G+H+I",
        "J",
        "K",
        "L",
        "M+N",
        "O+P+Q",
        "R+S+T",
    ]


def test_structure_parser_fails_closed_on_partial_or_orphaned_text():
    partial = (
        "10. Estructura detallada\n Sección A\n Agricultura, ganadería, caza, silvicultura y "
        "pesca\n\n División 01   Agricultura\n\n   011   Cultivos\n\n   0111   Cereales\n"
    )
    with pytest.raises(ValueError, match="CIIU_STRUCTURE_COUNT_CHANGED"):
        BUILDER.parse_structure(partial)
    with pytest.raises(ValueError, match="CIIU_STRUCTURE_ORPHAN_TEXT"):
        BUILDER.parse_structure(partial + "\n   texto sin código\n")


@pytest.mark.skipif(
    not os.environ.get("CPDI_CIIU_PDF"), reason="pinned DANE CIIU PDF is not retained in Git"
)
def test_full_rebuild_from_the_pinned_official_document_is_byte_identical():
    rebuilt = BUILDER.render(BUILDER.build(Path(os.environ["CPDI_CIIU_PDF"])))
    assert rebuilt == (ROOT / "packages/cpdi-contracts/src/cpdi_contracts" / RESOURCE).read_text(
        encoding="utf-8"
    )
