"""Real pinned receipts plus adversarial financial-interpretation regressions."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from releases.native_stack_r1 import source_semantics_finance as finance


def source(dataset="prwj-nzxa"):
    c = next(
        c for c in finance.export_contracts()["contracts"] if c["source_identity"].endswith(dataset)
    )
    return {
        "source_identity": c["source_identity"],
        "source_revision": c["revision"],
        "source_fields": c["source_fields"],
    }


def unit(dataset="prwj-nzxa"):
    return {
        **source(dataset),
        "source_field": "ingresos_operacionales" if dataset == "6cat-2gcs" else "valor",
        "currency": "COP",
        "unit": "peso",
        "scale": 10**12 if dataset == "6cat-2gcs" else 1000,
    }


def context(dataset="pfdp-zks5", literal="2015-dic-31"):
    exported = finance.export_contracts()
    contract = next(c for c in exported["contracts"] if c["source_identity"].endswith(dataset))
    if dataset == "6cat-2gcs":
        return {
            **source(dataset),
            "source_context": {"a_o_de_corte": "2022"},
            "period": {"kind": "reporting_cutoff_year", "year": 2022},
            "consolidation": "unresolved",
            "accounting_framework": "unresolved",
            "universe": contract["universe"],
        }
    receipt = next(r for r in exported["observed_contexts"] if dataset in r["url"])
    row = next(r for r in receipt["observed_contexts"] if r["periodo"] == literal)
    entry = exported["resolved_rules"]["entry_point_literals"][row["punto_entrada"]]
    period = {"kind": "unresolved_source_period", "literal": literal}
    if (
        dataset == "pfdp-zks5"
        and literal in exported["resolved_rules"]["explicit_balance_period_dates"]
    ):
        period = {
            "kind": "instant",
            "date": exported["resolved_rules"]["explicit_balance_period_dates"][literal],
        }
    return {
        **source(dataset),
        "source_context": row,
        "period": period,
        "consolidation": entry["consolidation"],
        "accounting_framework": entry["accounting_framework"],
        "universe": contract["universe"],
    }


def fact(dataset="prwj-nzxa"):
    c = context(dataset, "Periodo Actual" if dataset == "prwj-nzxa" else "2015-dic-31")
    return {**c, **unit(dataset), "value": "123.45", "operation": "display"}


def test_export_pins_real_exact_sources_and_disposes_every_field():
    exported = finance.export_contracts()
    assert json.loads(json.dumps(exported)) == exported
    assert [len(c["source_fields"]) for c in exported["contracts"]] == [14, 11, 11]
    for c in exported["contracts"]:
        assert set(c["field_dispositions"]) == set(c["source_fields"])
        assert c["financial_display_allowed"] is False
        assert c["comparison_allowed"] is False
        assert c["join_allowed"] is False
        assert c["whole_resource_approval"] is False
    assert exported["contracts"][0]["revision"]["rows_updated_at"] == 1764351144
    assert exported["contracts"][2]["revision"]["rows_updated_at"] == 1783444705


@pytest.mark.parametrize("dataset", ["6cat-2gcs", "prwj-nzxa"])
def test_documented_unit_convention_is_accepted_only_as_a_claim(dataset):
    result = finance.validate_unit_claim(unit(dataset))
    assert result.accepted
    assert result.scope == "unit_claim_only"
    assert not result.financial_display_allowed
    assert not result.comparison_allowed


def test_generic_thousands_rule_cannot_promote_pfdp_unit():
    result = finance.validate_unit_claim(unit("pfdp-zks5"))
    assert result.issues == ("EXACT_SOURCE_UNIT_UNRESOLVED",)


@pytest.mark.parametrize(
    "dataset,key,value,code",
    [
        ("prwj-nzxa", "currency", "USD", "CURRENCY_MISMATCH"),
        ("prwj-nzxa", "unit", "percent", "UNIT_MISMATCH"),
        ("prwj-nzxa", "scale", 1, "SCALE_MISMATCH"),
        ("prwj-nzxa", "scale", 10**12, "SCALE_MISMATCH"),
        ("prwj-nzxa", "scale", "1000", "SCALE_MISMATCH"),
        ("prwj-nzxa", "scale", 1000.0, "SCALE_MISMATCH"),
        ("prwj-nzxa", "scale", True, "SCALE_MISMATCH"),
        ("6cat-2gcs", "scale", 1000, "SCALE_MISMATCH"),
        ("6cat-2gcs", "unit", "ratio", "UNIT_MISMATCH"),
        ("6cat-2gcs", "source_field", "revenue", "FINANCIAL_FIELD_NOT_BOUND"),
    ],
)
def test_wrong_units_currencies_scales_and_aliases_rejected(dataset, key, value, code):
    envelope = unit(dataset)
    envelope[key] = value
    assert code in finance.validate_unit_claim(envelope).issues
    monetary = fact(dataset)
    monetary[key] = value
    assert code in finance.validate_financial_fact(monetary).issues


@pytest.mark.parametrize(
    "literal,date",
    [
        ("2015-ene-01", "2015-01-01"),
        ("2015-dic-31", "2015-12-31"),
        ("2016-dic-31", "2016-12-31"),
        ("2017-dic-31", "2017-12-31"),
    ],
)
def test_explicit_balance_date_is_an_instant_not_the_filing_cutoff(literal, date):
    envelope = context(literal=literal)
    envelope["period"] = {"kind": "instant", "date": date}
    assert finance.validate_reporting_context(envelope).accepted
    envelope["period"] = {"kind": "calendar_year", "year": int(date[:4])}
    assert "PERIOD_SEMANTICS_MISMATCH" in finance.validate_reporting_context(envelope).issues


def test_comparative_2015_in_2016_filing_cannot_become_2016_observation():
    envelope = context()
    assert envelope["source_context"]["fecha_corte"] == "2016-12-31T00:00:00.000"
    envelope["period"] = {"kind": "instant", "date": "2016-12-31"}
    assert "PERIOD_SEMANTICS_MISMATCH" in finance.validate_reporting_context(envelope).issues


@pytest.mark.parametrize(
    "dataset,literal",
    [
        ("pfdp-zks5", "Periodo Anterior"),
        ("prwj-nzxa", "Periodo Actual"),
        ("prwj-nzxa", "Periodo Anterior"),
        ("prwj-nzxa", "2015"),
        ("prwj-nzxa", "2015-S1"),
    ],
)
def test_unresolved_period_literal_preserved_without_inventing_interval(dataset, literal):
    envelope = context(dataset, literal)
    assert finance.validate_reporting_context(envelope).accepted
    envelope["period"] = {"kind": "interval", "start": "2015-01-01", "end": "2015-12-31"}
    assert "PERIOD_SEMANTICS_MISMATCH" in finance.validate_reporting_context(envelope).issues


def test_6cat_year_does_not_approve_annual_flow_or_consolidated_accounts():
    envelope = context("6cat-2gcs")
    assert finance.validate_reporting_context(envelope).accepted
    envelope["period"] = {"kind": "interval", "start": "2022-01-01", "end": "2022-12-31"}
    envelope["consolidation"] = "consolidated"
    result = finance.validate_reporting_context(envelope)
    assert {"PERIOD_SEMANTICS_MISMATCH", "CONSOLIDATION_MISMATCH"} <= set(result.issues)


@pytest.mark.parametrize(
    "key,value,code",
    [
        ("consolidation", "consolidated", "CONSOLIDATION_MISMATCH"),
        ("accounting_framework", "NIIF_full_group_1", "ACCOUNTING_FRAMEWORK_MISMATCH"),
        ("universe", "all_colombian_companies", "UNIVERSE_MISMATCH"),
    ],
)
def test_wrong_reporting_boundary_rejected(key, value, code):
    envelope = context()
    envelope[key] = value
    assert code in finance.validate_reporting_context(envelope).issues


@pytest.mark.parametrize(
    "key,value",
    [
        ("id_punto_entrada", "40"),  # Manual code is not database ID 227.
        ("id_taxonomia", "238"),
        ("taxonomia", "01- States 2016"),
        ("fecha_corte", "2015-12-31T00:00:00.000"),
        ("periodo", "2015-dic-32"),
    ],
)
def test_crossed_or_invented_taxonomy_entry_period_tuple_rejected(key, value):
    envelope = context()
    envelope["source_context"][key] = value
    assert (
        "TAXONOMY_ENTRY_PERIOD_CONTEXT_NOT_OBSERVED"
        in finance.validate_reporting_context(envelope).issues
    )


@pytest.mark.parametrize(
    "identity", ["prwj-nzxa", "datos.gov.co:prwj-nzxa", "www.datos.gov.co:other-id", None, {}]
)
def test_exact_source_identity_required(identity):
    envelope = fact()
    envelope["source_identity"] = identity
    assert "SOURCE_IDENTITY_MISMATCH" in finance.validate_financial_fact(envelope).issues


@pytest.mark.parametrize(
    "key,value",
    [
        ("metadata_body_sha256", "0" * 64),
        ("rows_updated_at", 1783444706),
        ("view_last_modified", 1779123421),
        ("rows_updated_at", "1783444705"),
    ],
)
def test_revision_drift_even_with_same_fields_fails(key, value):
    envelope = fact()
    envelope["source_revision"][key] = value
    assert "SOURCE_REVISION_MISMATCH" in finance.validate_financial_fact(envelope).issues


def test_revision_cannot_be_transplanted_between_identically_shaped_niif_sources():
    envelope = fact()
    envelope["source_revision"] = source("pfdp-zks5")["source_revision"]
    assert "SOURCE_REVISION_MISMATCH" in finance.validate_financial_fact(envelope).issues


@pytest.mark.parametrize("change", ["missing", "duplicate", "new", "wrong_type"])
def test_exact_field_set_invalidation(change):
    envelope = fact()
    fields = envelope["source_fields"]
    if change == "missing":
        fields.pop()
    elif change == "duplicate":
        fields.append(fields[0])
    elif change == "new":
        fields.append("new_financial_field")
    else:
        envelope["source_fields"] = set(fields)
    assert "SOURCE_FIELD_SET_MISMATCH" in finance.validate_financial_fact(envelope).issues


@pytest.mark.parametrize(
    "value",
    [None, True, 1, 1.0, float("nan"), "NaN", "Infinity", "1e3", "$1.00", "1,000", "", " 0 "],
)
def test_null_locale_and_nonfinite_values_are_not_financial_numbers(value):
    envelope = fact()
    envelope["value"] = value
    assert "FINITE_CANONICAL_DECIMAL_REQUIRED" in finance.validate_financial_fact(envelope).issues


@pytest.mark.parametrize("dataset", ["6cat-2gcs", "pfdp-zks5", "prwj-nzxa"])
@pytest.mark.parametrize("operation", ["display", "compare"])
def test_good_numeric_syntax_and_context_never_launder_unresolved_finance(dataset, operation):
    envelope = fact(dataset)
    envelope["operation"] = operation
    for value in ("0", "-123.45", "123.45"):
        envelope["value"] = value
        result = finance.validate_financial_fact(envelope)
        assert not result.accepted
        assert "FINANCIAL_FIELD_EXCLUDED_UNRESOLVED_SEMANTICS" in result.issues
        assert "FINITE_CANONICAL_DECIMAL_REQUIRED" not in result.issues
        assert not result.financial_display_allowed
        if operation == "compare":
            assert "FINANCIAL_COMPARISON_NOT_APPROVED" in result.issues


def test_approval_flags_and_unit_facet_cannot_bypass_fact_gate_or_leak_content():
    envelope = fact()
    envelope["approved"] = True
    envelope["raw_rows"] = [{"name": "SYNTHETIC_PRIVATE_SENTINEL"}]
    result = finance.validate_financial_fact(envelope)
    assert "FACT_ENVELOPE_FIELDS_MISMATCH" in result.issues
    assert not result.accepted
    with pytest.raises(ValueError) as caught:
        result.require()
    assert "SYNTHETIC_PRIVATE_SENTINEL" not in str(caught.value)


def test_export_mutation_cannot_change_the_validator():
    exported = finance.export_contracts()
    exported["contracts"][2]["financial_display_allowed"] = True
    assert not finance.validate_financial_fact(fact()).accepted


def test_missing_or_tampered_release_evidence_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "finance-evidence.json"
    shutil.copyfile(finance._EVIDENCE_PATH, path)
    monkeypatch.setattr(finance, "_EVIDENCE_PATH", path)
    assert len(finance.export_contracts()["contracts"]) == 3
    path.write_bytes(b"{}")
    with pytest.raises(finance.FinanceEvidenceError, match="HASH_MISMATCH"):
        finance.export_contracts()
    with pytest.raises(finance.FinanceEvidenceError, match="HASH_MISMATCH"):
        finance.export_ui_mappings()
    path.write_bytes(b" " * (finance._MAX_EVIDENCE_BYTES + 1))
    with pytest.raises(finance.FinanceEvidenceError, match="TOO_LARGE"):
        finance.export_contracts()
    path.unlink()
    with pytest.raises(finance.FinanceEvidenceError, match="EVIDENCE_MISSING"):
        finance.export_contracts()


def test_release_evidence_is_small_pinned_and_contains_only_safe_projections():
    body = finance._EVIDENCE_PATH.read_bytes()
    assert len(body) < 50_000
    assert hashlib.sha256(body).hexdigest() == finance._EVIDENCE_SHA256
    evidence = json.loads(body)
    allowed_context = {
        "id_punto_entrada",
        "punto_entrada",
        "id_taxonomia",
        "taxonomia",
        "periodo",
        "fecha_corte",
    }
    for receipt in evidence["observed_contexts"]:
        for row in receipt["observed_contexts"]:
            assert set(row) == allowed_context
    for receipt in evidence["source_metadata"]:
        assert set(receipt["metadata"]) == {
            "id",
            "description",
            "rowsUpdatedAt",
            "viewLastModified",
            "licenseId",
            "columns",
        }
        for column in receipt["metadata"]["columns"]:
            assert set(column) == {"fieldName", "dataTypeName", "description"}
    for field, profile in evidence["profiles"][0]["profile"].items():
        if field == "a_o_de_corte":
            assert profile == {"observed_nonpersonal_literals": ["2022"]}
        else:
            assert all(type(v) is int for v in profile.values())
    assert "artifacts/" not in body.decode()


def test_primary_unit_claim_binding_uses_each_exact_source_not_generic_manual():
    exported = finance.export_contracts()
    for contract in exported["contracts"]:
        dataset = contract["source_identity"].split(":")[1]
        primary = contract["primary_document_binding"]
        assert primary["url"] == f"https://www.datos.gov.co/api/views/{dataset}.json"
        assert primary["body_sha256"] == contract["revision"]["metadata_body_sha256"]
        assert primary["financial_display_authority"] is False
    pfdp = exported["contracts"][1]
    assert pfdp["primary_document_binding"]["unit_claim_locator"] is None
    assert pfdp["unit_rule"]["scale"] is None
    for document in exported["documentation"]:
        assert document["binding_scope"] == "context_only_not_exact_dataset_unit_or_revision"
        assert document["financial_display_authority"] is False


@pytest.mark.parametrize("change", ["generic_manual", "other_source", "revision", "fields"])
def test_primary_document_binding_rejects_misassociation_even_with_new_file_pin(
    tmp_path, monkeypatch, change
):
    evidence = json.loads(finance._EVIDENCE_PATH.read_bytes())
    binding = evidence["decision"]["contracts"][2]["primary_document_binding"]
    if change == "generic_manual":
        binding["url"] = evidence["documentation"][0]["url"]
    elif change == "other_source":
        binding["source_identity"] = "www.datos.gov.co:pfdp-zks5"
    elif change == "revision":
        evidence["source_metadata"][2]["metadata"]["rowsUpdatedAt"] += 1
    else:
        evidence["source_metadata"][2]["metadata"]["columns"].pop()
    body = json.dumps(evidence).encode()
    path = tmp_path / "finance-evidence.json"
    path.write_bytes(body)
    monkeypatch.setattr(finance, "_EVIDENCE_PATH", path)
    monkeypatch.setattr(finance, "_EVIDENCE_SHA256", hashlib.sha256(body).hexdigest())
    with pytest.raises(finance.FinanceEvidenceError, match="PRIMARY_SOURCE_DOCUMENT_MISMATCH"):
        finance.export_contracts()


def test_ui_mappings_are_complete_json_ready_and_block_financial_display():
    mappings = finance.export_ui_mappings()
    assert json.loads(json.dumps(mappings, allow_nan=False)) == mappings
    assert mappings == finance.export_contracts()["ui_mappings"]
    assert len({m["mapping_id"] for m in mappings}) == 3
    for mapping, contract in zip(mappings, finance.export_contracts()["contracts"], strict=True):
        assert {"source_identity", "mapping_id", "grain", "fields", "warnings", "status"} <= set(
            mapping
        )
        assert mapping["status"] == "blocked"
        assert mapping["financial_display_allowed"] is False
        assert mapping["comparison_allowed"] is False
        assert mapping["whole_resource_approval"] is False
        assert mapping["warnings"]
        assert [f["source"] for f in mapping["fields"]] == contract["source_fields"]
        for field in mapping["fields"]:
            assert all(isinstance(field[k], str) and field[k] for k in ("source", "target", "rule"))
            if field["source"] in contract["financial_fields"]:
                assert field["status"] == "excluded_unresolved_financial_fact"
                assert field["target"] == "ReportedFinancialCell.unresolved_value"
                assert field["source_unit_claim"] == contract["unit_rule"]
                if contract["unit_rule"]["scale"] is None:
                    assert field["unit"] is None
                else:
                    assert isinstance(field["unit"], str)
                    assert "not approved cell unit" in field["unit"]
    mappings[0]["status"] = "approved"
    assert finance.export_ui_mappings()[0]["status"] == "blocked"


def test_ui_units_explicitly_state_source_meaning_and_scale_without_stringifying_claim():
    expected = {
        "www.datos.gov.co:6cat-2gcs": (
            "COP pesos \u00d7 1000000000000 (billones; source-declared report convention, "
            "not approved cell unit)"
        ),
        "www.datos.gov.co:prwj-nzxa": (
            "COP pesos \u00d7 1000 (miles; source-declared form convention, not approved cell unit)"
        ),
        "www.datos.gov.co:pfdp-zks5": None,
    }
    for mapping in finance.export_ui_mappings():
        for field in mapping["fields"]:
            if "source_unit_claim" in field:
                assert field["unit"] == expected[mapping["source_identity"]]
                assert isinstance(field["source_unit_claim"], dict)
                assert field["unit"] != str(field["source_unit_claim"])


def test_isolated_release_copy_works_without_artifacts_checkout_or_project_imports(tmp_path):
    release = tmp_path / "releases/native_stack_r1"
    evidence_dir = release / "data/source-semantics"
    evidence_dir.mkdir(parents=True)
    shutil.copyfile(Path(finance.__file__), release / "source_semantics_finance.py")
    shutil.copyfile(finance._EVIDENCE_PATH, evidence_dir / "finance-evidence.json")
    # -I removes working-directory/PYTHONPATH imports. Only the copied release is
    # added; the module uses stdlib and the single adjacent evidence file.
    script = """
import json, sys
sys.path.insert(0, sys.argv[1])
from releases.native_stack_r1 import source_semantics_finance as f
bundle = f.export_contracts()
for c in bundle['contracts']:
    envelope = {
        'source_identity': c['source_identity'], 'source_revision': c['revision'],
        'source_fields': c['source_fields'], 'source_field': c['financial_fields'][0],
        'currency': c['unit_rule']['currency'], 'unit': c['unit_rule']['unit'],
        'scale': c['unit_rule']['scale'],
    }
    if not c['source_identity'].endswith('pfdp-zks5'):
        assert f.validate_unit_claim(envelope).accepted
    assert not f.validate_financial_fact({**envelope, 'value':'1', 'operation':'display'}).accepted
print(json.dumps(bundle, sort_keys=True))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == finance.export_contracts()
    assert not (tmp_path / "artifacts").exists()


def test_malformed_envelopes_return_safe_rejections():
    for check in (
        finance.validate_unit_claim,
        finance.validate_reporting_context,
        finance.validate_financial_fact,
    ):
        assert not check(None).accepted
        assert not check([]).accepted
        assert not check({}).accepted


def test_all_observed_contexts_have_supported_statement_types():
    exported = finance.export_contracts()
    rules = exported["resolved_rules"]["entry_point_literals"]
    for receipt in exported["observed_contexts"]:
        for observed in receipt["observed_contexts"]:
            assert observed["punto_entrada"] in rules
            assert (
                observed["id_punto_entrada"] != rules[observed["punto_entrada"]]["statement_code"]
            )
    # Distinct contexts, not 128 unique companies or proof of a global join key.
    assert [r["sample_row_count"] for r in exported["observed_contexts"]] == [64, 64]
