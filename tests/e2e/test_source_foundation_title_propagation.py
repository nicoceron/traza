"""Literal title propagation is metadata provenance, never semantic approval."""

import copy
import json
from pathlib import Path

import pytest
from releases.native_stack_r1.build_source_foundation import _attach_title_claims, build
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, rows, write_rows
from tests.e2e.test_build_source_foundation import fixture_inputs


def resource():
    return {"title_untrusted": "", "current_inventory_present": False}


def attach(target, record):
    _attach_title_claims(target, record, "supplemental", "resource-ledger.jsonl.gz")


def test_exact_literal_and_all_claim_provenance_preserved():
    target = resource()
    literal = " Encuesta de Micronegocios - EMICRON - 2025 "
    record = {"source_claims": [{"title_untrusted": literal}, {"title_untrusted": literal}]}
    before = copy.deepcopy(record)
    attach(target, record)
    assert record == before
    assert target["title_untrusted"] == literal
    assert target["title_claims_ambiguous"] is False
    assert len(target["title_source_claims"]) == 2
    assert target["title_source_claims"][0]["pointer"] == "source_claims/0/title_untrusted"


def test_conflicting_titles_never_choose_first_or_normalize_together():
    target = resource()
    attach(
        target, {"source_claims": [{"title_untrusted": "Survey"}, {"title_untrusted": " Survey "}]}
    )
    assert target["title_untrusted"] == ""
    assert target["title_resolution"] == "ambiguous_source_claims"
    assert target["title_claims_ambiguous"] is True
    assert {r["value_untrusted"] for r in target["title_source_claims"]} == {"Survey", " Survey "}


def test_cross_component_conflicts_and_current_catalog_authority():
    target = resource()
    attach(target, {"title_untrusted": "First"})
    _attach_title_claims(target, {"title_untrusted": "Second"}, "geospatial", "ledger.jsonl.gz")
    assert target["title_untrusted"] == ""
    target = {"title_untrusted": "Current title", "current_inventory_present": True}
    attach(target, {"title_untrusted": "Historic title"})
    assert target["title_untrusted"] == "Current title"
    assert target["title_claims_ambiguous"] is True
    assert target["title_resolution"] == "current_catalog_title_preserved"


@pytest.mark.parametrize(
    "value",
    [None, False, [], {}, "", " ", "private@example.org", "Bearer secret-value", "a" * 4097],
)
def test_missing_or_unsafe_title_not_fabricated(value):
    target = resource()
    attach(target, {"source_claims": [None, {"title_untrusted": value}]})
    assert target == resource()


def test_only_title_statement_title_is_fallback_not_idno_or_alt_title():
    target = resource()
    statements = [
        {"path": "metadata.study_desc.title_statement." + key, "value_untrusted": value}
        for key, value in [
            ("alt_title", "ECC"),
            ("idno", "DANE-ID"),
            ("translated_title", "Translated"),
            ("title", "Actual title"),
        ]
    ]
    attach(target, {"source_claims": [{"study_title_claims": statements}]})
    assert target["title_untrusted"] == "Actual title"
    assert len(target["title_source_claims"]) == 1


@pytest.mark.retained_data("source-foundation")
def test_real_914_claim_propagates_through_actual_builder(tmp_path):
    data, output = fixture_inputs(tmp_path)
    real = Path(__file__).resolve().parents[2] / (
        "releases/native_stack_r1/data/source-foundation/supplemental/resource-ledger.jsonl.gz"
    )
    selected = next(row for row in rows(real) if row["source_identity"] == "dane-anda:study:914")
    ledger = output / "supplemental/resources.jsonl.gz"
    write_rows(ledger, [selected])
    path = output / "supplemental/manifest.json"
    manifest = json.loads(path.read_text())
    manifest["artifacts"][ledger.name] = artifact_record(ledger)
    path.write_text(json.dumps(manifest))
    build(data, output, live_assignment_ids=["abcd-1234"])
    result = next(
        row
        for row in rows(output / "resources.jsonl.gz")
        if row["source_identity"] == "dane-anda:study:914"
    )
    assert result["title_untrusted"] == "Encuesta de Micronegocios - EMICRON - 2025"
    assert result["title_resolution"] == "unambiguous_source_claim"
    assert result["whole_resource_usable"] is False
    assert result["current_inventory_present"] is False
