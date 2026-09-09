from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_supplemental import build


def _write_jsonl_gz(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
            for row in rows:
                stream.write((json.dumps(row, sort_keys=True) + "\n").encode())


def _read_jsonl_gz(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _fixture_tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    data = tmp_path / "data"
    audit = tmp_path / "audit"
    output = tmp_path / "output"
    data.mkdir()
    audit.mkdir()

    _write_jsonl_gz(
        data / "socrata-public-metadata-registry.jsonl.gz",
        [
            {
                "external_id": "abcd-1234",
                "canonical_url": "https://www.datos.gov.co/d/abcd-1234",
                "resource_kind": "dataset",
                "title_untrusted": "Current title",
                "source_system_id": "source-socrata-materialized",
                "fingerprint_sha256": "a" * 64,
                "review_required": True,
                "auto_queryable": False,
                "materialization_tier": 0,
                "source_metadata": {"raw_rows_retained": False, "raw_pii_retained": False},
            }
        ],
    )
    _write_jsonl_gz(
        data / "external-metadata-registry.jsonl.gz",
        [
            {
                "external_id": "seed-a",
                "canonical_url": "https://example.com/global",
                "resource_kind": "seed",
                "title_untrusted": "Global seed",
                "source_system_id": "priority-public-source-seeds",
                "fingerprint_sha256": "b" * 64,
                "review_required": True,
                "auto_queryable": False,
                "materialization_tier": 0,
                "source_metadata": {"raw_rows_retained": False, "raw_pii_retained": False},
            }
        ],
    )
    _write_jsonl_gz(
        audit / "datos-gov-co-datasets.jsonl.gz",
        [
            {
                "dataset_id": "5up9-w2bx",
                "metadata_endpoint": "https://datos.gov.co/api/views/5up9-w2bx",
                "rows_endpoint": "https://datos.gov.co/resource/5up9-w2bx.json?%24limit=3",
                "metadata": {"columns": ["OBSERVED_ID"]},
                "rows": [{"OBSERVED_ID": "RAW_SENTINEL"}],
                "ok": True,
            }
        ],
    )

    anda_record = {
        "study_id": 42,
        "study_url": "https://microdatos.example/study/42",
        "metadata_url": "https://microdatos.example/study/42/metadata",
        "ok": True,
        "metadata": {"variables": [{"id": "NADA_VAR_1"}]},
        "data_files": [
            {
                "file_id": "NADA_FILE_1",
                "download_url": "https://microdatos.example/download/1",
                "members": [
                    {
                        "name": "public.tab",
                        "headers": ["VAR_A", "VAR_B"],
                        "column_labels": {"VAR_A": "Public label", "VAR_B": "Untrusted label"},
                        "rows": [
                            {"VAR_A": 1, "VAR_B": "RAW_SENTINEL"},
                            {"VAR_A": None, "VAR_B": "another"},
                        ],
                    }
                ],
            }
        ],
    }
    _write_jsonl_gz(audit / "dane-anda-studies-final.jsonl.gz", [anda_record])
    _write_jsonl_gz(audit / "dane-anda-studies-repaired.jsonl.gz", [anda_record | {"ok": False}])
    _write_jsonl_gz(
        audit / "dane-anda-studies.jsonl.gz",
        [anda_record | {"study_url": "https://old.example/study/42"}],
    )

    _write_jsonl_gz(
        audit / "colombia-global-source-candidates.jsonl.gz",
        [
            {
                "source_id": "seed-a",
                "source_name": "Global source",
                "provider": "Provider",
                "data_url": "https://example.com/global",
                "documentation_url": "https://example.com/docs",
                "verification_status": "verified",
                "http_status": 200,
                "metadata": {"columns": ["OBSERVED_ID", "AMOUNT"], "rows_scanned_for_sample": 2},
                "sample_rows": [
                    {"OBSERVED_ID": "RAW_SENTINEL", "AMOUNT": 1},
                    {"OBSERVED_ID": None, "AMOUNT": 2},
                ],
            }
        ],
    )
    _write_jsonl_gz(
        audit / "colombia-priority-gap-verification.jsonl.gz",
        [
            {
                "id": 7,
                "source_system": "same-locator-different-record",
                "url": "https://example.com/global",
                "reachable": True,
                "http_status": 200,
                "sample_rows": ["RAW_SENTINEL"],
            }
        ],
    )
    _write_jsonl_gz(
        audit / "colombia-granular-registry-direct-endpoint-verification.jsonl.gz",
        [
            {
                "endpoint_id": "endpoint-secret",
                "url": "https://example.com/data?api_key=RAW_SECRET",
                "final_url": "https://example.com/data?api_key=RAW_SECRET",
                "verified": False,
                "http_status": 403,
                "sample_rows": ["RAW_SENTINEL"],
                "errors": ["not retained"],
            }
        ],
    )
    _write_jsonl_gz(
        audit / "colombia-granular-registry-socrata-verification.jsonl.gz",
        [
            {
                "id": "abcd-1234",
                "metadata_url": "https://www.datos.gov.co/api/views/abcd-1234",
                "metadata_status": "present",
                "sample_rows": [{"secret_field": "RAW_SENTINEL"}],
            },
            {
                "id": "abcd-1234",
                "metadata_url": "https://www.datos.gov.co/api/views/abcd-1234",
                "metadata_status": "present",
                "sample_rows": [{"secret_field": "RAW_SENTINEL_2"}],
            },
        ],
    )

    structure_ref = "DANE:DSD_TEST:1.0"
    sdmx_catalog = {
        "record_type": "catalog",
        "source": "https://siep.example/dataflow",
        "structures": {
            structure_ref: {
                "url": "https://siep.example/structure",
                "metadata": {
                    "data": {
                        "dataStructures": [
                            {
                                "id": "DSD_TEST",
                                "agencyID": "DANE",
                                "version": "1.0",
                                "dataStructureComponents": {
                                    "dimensionList": {
                                        "dimensions": [
                                            {
                                                "id": "DIMENSION_A",
                                                "position": 1,
                                                "type": "Dimension",
                                                "conceptIdentity": (
                                                    "urn:sdmx:concept:DANE:TEST:DIMENSION_A:1.0"
                                                ),
                                                "localRepresentation": {
                                                    "enumeration": (
                                                        "urn:sdmx:codelist:DANE:CL_TEST:1.0"
                                                    )
                                                },
                                            }
                                        ],
                                        "timeDimensions": [
                                            {
                                                "id": "TIME_A",
                                                "position": 2,
                                                "type": "TimeDimension",
                                                "conceptIdentity": (
                                                    "urn:sdmx:concept:DANE:TEST:TIME_A:1.0"
                                                ),
                                                "localRepresentation": {
                                                    "textFormat": {
                                                        "textType": "ObservationalTimePeriod"
                                                    }
                                                },
                                            }
                                        ],
                                    },
                                    "attributeList": {
                                        "attributes": [
                                            {
                                                "id": "ATTRIBUTE_A",
                                                "type": "Attribute",
                                                "conceptIdentity": (
                                                    "urn:sdmx:concept:DANE:TEST:ATTRIBUTE_A:1.0"
                                                ),
                                            }
                                        ]
                                    },
                                    "measureList": {
                                        "primaryMeasure": {
                                            "id": "MEASURE_A",
                                            "type": "PrimaryMeasure",
                                            "conceptIdentity": (
                                                "urn:sdmx:concept:DANE:TEST:MEASURE_A:1.0"
                                            ),
                                        }
                                    },
                                },
                            }
                        ]
                    }
                },
            }
        },
    }
    sdmx_flows = [
        {
            "dataset_id": f"DANE:FLOW:{index}:1.0",
            "structure_ref": structure_ref,
            "data_url": "https://siep.example/data",
            "query_url": "https://siep.example/query",
            "metadata": {"id": f"FLOW_{index}", "structure": structure_ref},
            "headers": ["DIMENSION_A", "TIME_A", "ATTRIBUTE_A", "MEASURE_A"],
            "rows": [
                {"DIMENSION_A": "RAW_SENTINEL", "TIME_A": None, "ATTRIBUTE_A": "A", "MEASURE_A": 1}
            ],
            "ok": True,
        }
        for index in range(230)
    ]
    _write_jsonl_gz(
        audit / "dane-siep-sdmx-dataflows.jsonl.gz",
        [sdmx_catalog, *sdmx_flows],
    )
    _write_jsonl_gz(
        audit / "dane-geoportal-services.jsonl.gz",
        [
            {
                "service_url": "https://geo.example/rest/service",
                "ok": True,
                "metadata": {"layers": [{"id": 7, "name": "Child layer"}]},
                "layers": [
                    {
                        "id": 7,
                        "name": "Child layer",
                        "metadata": {
                            "fields": [
                                {
                                    "name": "FIELD_A",
                                    "alias": "Public field",
                                    "type": "esriFieldTypeString",
                                }
                            ]
                        },
                        "metadata_url": "https://geo.example/rest/service/7",
                        "rows_endpoint": "https://geo.example/rest/service/7/query",
                        "rows": [{"attributes": {"FIELD_A": "RAW_SENTINEL"}}],
                    }
                ],
            }
        ],
    )
    _write_jsonl_gz(
        audit / "dane-sen-catalogs.jsonl.gz",
        [
            {
                "dataset_id": "sen:sheet",
                "asset_url": "https://sen.example/book.xlsx",
                "ok": True,
                "sheets": [
                    {
                        "name": "Sheet A",
                        "headers": ["HEADER_A", "HEADER_B"],
                        "rows": [{"HEADER_A": "RAW_SENTINEL", "HEADER_B": None}],
                    }
                ],
            }
        ],
    )
    return data, audit, output


def _artifact_rows(output: Path, manifest: dict) -> dict[str, list[dict]]:
    result = {}
    for name, receipt in manifest["artifacts"].items():
        path = output / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["sha256"]
        rows = _read_jsonl_gz(path)
        assert len(rows) == receipt["records"]
        result[name] = rows
    return result


def test_manifest_artifact_contract_and_all_known_fixture_families(tmp_path: Path) -> None:
    data, audit, output = _fixture_tree(tmp_path)
    manifest = build(data, audit, output)
    assert manifest["version"] == "source-foundation-supplemental/1"
    assert manifest["resource_ledger"] == {
        "filename": "resource-ledger.jsonl.gz",
        "source_identity_key": "source_identity",
    }
    assert manifest["raw_rows_retained"] is False
    assert manifest["semantic_auto_promoted"] is False
    assert manifest["counts"]["ledger_node_records"] == manifest["counts"]["resource_records"]
    assert manifest["counts"]["node_kind_counts"]["locator"] > 0
    assert manifest["counts"]["node_kind_counts"]["distribution"] > 0
    assert manifest["counts"]["unique_field_records"] > 0
    assert set(manifest["artifacts"]) == {
        "canonical-workbook-metadata.jsonl.gz",
        "resource-ledger.jsonl.gz",
        "relation-ledger.jsonl.gz",
        "supplemental-fields.jsonl.gz",
        "coverage-ledger.jsonl.gz",
        "input-dispositions.jsonl.gz",
    }
    artifacts = _artifact_rows(output, manifest)
    resource_rows = artifacts["resource-ledger.jsonl.gz"]
    assert len({row["source_identity"] for row in resource_rows}) == len(resource_rows)
    coverage = {row["source_family"]: row for row in artifacts["coverage-ledger.jsonl.gz"]}
    for family in (
        "dane_anda",
        "dane_siep_sdmx",
        "dane_geoportal",
        "colombia_global_source_candidates",
    ):
        assert coverage[family]["resource_records"] > 0
    assert coverage["dane_sieat_historical"]["status"] == "blocked_missing_input"


def test_field_bindings_are_exact_and_values_are_not_retained(tmp_path: Path) -> None:
    data, audit, output = _fixture_tree(tmp_path)
    manifest = build(data, audit, output)
    fields = _read_jsonl_gz(output / "supplemental-fields.jsonl.gz")
    text = (output / "supplemental-fields.jsonl.gz").read_bytes()
    assert b"RAW_SENTINEL" not in text
    nada = next(row for row in fields if row["binding_kind"] == "nada_member_fields")
    assert nada["source_binding"]["file_id"] == "NADA_FILE_1"
    assert nada["source_binding"]["variable_ids"] == ["NADA_VAR_1"]
    assert {field["source_field_key"] for field in nada["fields"]} == {"VAR_A", "VAR_B"}
    assert nada["fields"][0]["observed_sample_profile"]["rows_considered"] == 2
    sdmx = next(row for row in fields if row["binding_kind"] == "sdmx_dataflow_structure")
    assert sdmx["source_binding"]["structure_ref"] == "DANE:DSD_TEST:1.0"
    assert {field["sdmx_component_role"] for field in sdmx["fields"]} == {
        "dimension",
        "time_dimension",
        "attribute",
        "primary_measure",
    }
    assert any(
        item["dictionary_kind"] == "sdmx_codelist_reference" for item in sdmx["dictionaries"]
    )
    assert any(
        row["binding_kind"] == "arcgis_child_layer_fields"
        and row["source_binding"]["child_layer_id"] == 7
        for row in fields
    )
    assert any(
        row["binding_kind"] == "tabular_sheet_schema"
        and row["source_binding"].get("sheet_name_untrusted") == "Sheet A"
        for row in fields
    )
    assert manifest["counts"]["supplemental_field_records"] == len(fields)


def test_identity_overlap_locator_only_and_hostile_url_fail_closed(tmp_path: Path) -> None:
    data, audit, output = _fixture_tree(tmp_path)
    build(data, audit, output)
    resources = _read_jsonl_gz(output / "resource-ledger.jsonl.gz")
    by_identity = {row["source_identity"]: row for row in resources}
    assert "www.datos.gov.co:abcd-1234" in by_identity
    assert by_identity["www.datos.gov.co:abcd-1234"]["observation_count"] >= 3
    assert (
        "exact_identity_overlap"
        in by_identity["www.datos.gov.co:abcd-1234"]["overlap_classifications"]
    )
    assert "www.datos.gov.co:5up9-w2bx" in by_identity
    assert not any(
        row["source_identity"].startswith("datos_gov_co_global_inventory:") for row in resources
    )
    priority = by_identity["priority-gap:7"]
    assert "locator_overlap_only" in priority["overlap_classifications"]
    direct = by_identity["registry-direct:endpoint:endpoint-secret"]
    assert direct["status"] == "blocked"
    serialized = json.dumps(resources, sort_keys=True)
    assert "RAW_SECRET" not in serialized
    assert "RAW_SENTINEL" not in serialized
    assert all(
        row["same_locator_distinct_identity"] is True
        for row in resources
        if "locator_overlap_only" in row["overlap_classifications"]
    )

    relations = _read_jsonl_gz(output / "relation-ledger.jsonl.gz")
    assert any(row["relation_type"] == "SOURCE_LOCATOR_OF" for row in relations)
    assert any(row["relation_type"] == "DISTRIBUTION_OF" for row in relations)
    study_locators = [
        row
        for row in resources
        if row["record_role"] == "locator"
        and row["source_identity"].startswith("dane-anda:study:42:")
    ]
    assert study_locators
    assert all(":locator:" in row["source_identity"] for row in study_locators)
    assert all(
        relation["relation_type"] == "SOURCE_LOCATOR_OF"
        for relation in relations
        if relation["to_source_identity"] in {row["source_identity"] for row in study_locators}
    )


def test_final_variant_is_selected_and_old_variants_are_explicit(tmp_path: Path) -> None:
    data, audit, output = _fixture_tree(tmp_path)
    manifest = build(data, audit, output)
    dispositions = {
        Path(row["path"]).name: row
        for row in _read_jsonl_gz(output / "input-dispositions.jsonl.gz")
    }
    assert dispositions["dane-anda-studies-final.jsonl.gz"]["selected"] is True
    assert (
        dispositions["dane-anda-studies-repaired.jsonl.gz"]["disposition"] == "superseded_variant"
    )
    assert dispositions["dane-anda-studies.jsonl.gz"]["disposition"] == "superseded_variant"
    assert len(manifest["supersession"]) == 2
    assert all(item["record_hashes_retained"] is False for item in manifest["supersession"])


def test_cli_entrypoint_binds_all_230_siep_flows_to_shared_dsd(tmp_path: Path) -> None:
    data, audit, output = _fixture_tree(tmp_path)
    script = (
        Path(__file__).resolve().parents[2]
        / "releases/native_stack_r1/source_foundation_supplemental.py"
    )
    subprocess.run(
        [
            sys.executable,
            str(script),
            "--data",
            str(data),
            "--audit-root",
            str(audit),
            "--output",
            str(output),
        ],
        cwd=script.parents[2],
        check=True,
        capture_output=True,
        text=True,
    )
    manifest = json.loads((output / "manifest.json").read_text())
    fields = _read_jsonl_gz(output / "supplemental-fields.jsonl.gz")
    flow_bindings = [row for row in fields if row["binding_kind"] == "sdmx_dataflow_structure"]
    assert len(flow_bindings) == 230
    assert len({row["source_identity"] for row in flow_bindings}) == 230
    assert {row["source_binding"]["structure_ref"] for row in flow_bindings} == {
        "DANE:DSD_TEST:1.0"
    }
    assert all(
        all(isinstance(field["position"], int) for field in row["fields"]) for row in flow_bindings
    )
    assert all(
        all(field["sdmx_component_role"] for field in row["fields"]) for row in flow_bindings
    )
    assert all(row["dictionaries"] for row in flow_bindings)
    assert manifest["counts"]["supplemental_field_records"] == len(fields)


def test_safe_workbook_intermediate_is_consumed_with_blank_positions(tmp_path: Path) -> None:
    data, audit, output = _fixture_tree(tmp_path)
    _write_jsonl_gz(
        output / "canonical-workbook-input.jsonl.gz",
        [
            {
                "record_type": "canonical_workbook_row",
                "source_workbook_sha256": "c" * 64,
                "source_workbook_path": "audit_root/outputs/registry.xlsx",
                "source_row_sha256": "d" * 64,
                "sheet_name_untrusted": "Active Socrata Assets",
                "sheet_row_number": 2,
                "dataset_id": "zzzz-1111",
                "metadata_headers": ["Dataset ID", None, "Metadata URL"],
                "metadata_url": "https://www.datos.gov.co/api/views/zzzz-1111.json",
                "url_witnesses": [
                    {
                        "locator_field": "metadata_url",
                        "column_untrusted": "Metadata URL",
                        "canonical_url": "https://www.datos.gov.co/api/views/zzzz-1111.json",
                    }
                ],
            }
        ],
    )
    original_input = (output / "canonical-workbook-input.jsonl.gz").read_bytes()
    manifest = build(data, audit, output)
    assert (output / "canonical-workbook-input.jsonl.gz").read_bytes() == original_input
    actual_hash = hashlib.sha256(original_input).hexdigest()
    assert manifest["input_sha256"]["generated/canonical-workbook-input.jsonl.gz"] == actual_hash
    assert manifest["artifacts"]["canonical-workbook-input.jsonl.gz"]["sha256"] == actual_hash
    assert "canonical-workbook-metadata.jsonl.gz" in manifest["artifacts"]
    resources = _read_jsonl_gz(output / "resource-ledger.jsonl.gz")
    fields = _read_jsonl_gz(output / "supplemental-fields.jsonl.gz")
    assert "www.datos.gov.co:zzzz-1111" in {row["source_identity"] for row in resources}
    workbook_fields = [
        row for row in fields if row["binding_kind"] == "canonical_workbook_metadata"
    ]
    assert workbook_fields
    assert [field["position"] for field in workbook_fields[0]["fields"]] == [0, 1, 2]
    assert workbook_fields[0]["fields"][1]["field_status"] == "anonymous_position_preserved"
    assert manifest["artifacts"]["canonical-workbook-input.jsonl.gz"]["records"] == 1
    assert b"RAW_SENTINEL" not in (output / "canonical-workbook-input.jsonl.gz").read_bytes()


@pytest.mark.parametrize(
    "metadata", [False, None, [], {"study_desc": False}, {"study_desc": {"title_statement": []}}]
)
def test_anda_malformed_nested_title_is_explicitly_absent(metadata):
    from releases.native_stack_r1.source_foundation_supplemental import _claim_for

    claim = _claim_for({"study_id": 1, "metadata": metadata}, "dane_anda", "input", 1)
    assert "title_untrusted" not in claim


def test_anda_nested_title_preserves_claims_and_top_level_priority(tmp_path: Path):
    from releases.native_stack_r1.source_foundation_supplemental import _claim_for

    record = {
        "metadata": {
            "study_desc": {
                "title_statement": {
                    "title": "Encuesta de Consumo Cultural - ECC - 2020",
                    "alt_title": "ECC",
                    "idno": "DANE-DIMPE-ECC-2020",
                    "translated_title": "private@example.org",
                }
            }
        }
    }
    claim = _claim_for(record, "dane_anda", "historical", 404)
    assert claim["title_untrusted"] == "Encuesta de Consumo Cultural - ECC - 2020"
    assert len(claim["study_title_claims"]) == 3
    assert claim["study_title_claims"][0]["path"] == "metadata.study_desc.title_statement.title"
    assert "private@example.org" not in json.dumps(claim)
    assert (
        _claim_for(record | {"title": "Explicit title"}, "dane_anda", "input", 1)["title_untrusted"]
        == "Explicit title"
    )
    assert "title_untrusted" not in _claim_for(record, "unrelated", "input", 1)
    data, audit, output = _fixture_tree(tmp_path)
    original = _read_jsonl_gz(audit / "dane-anda-studies-final.jsonl.gz")[0]
    _write_jsonl_gz(audit / "dane-anda-studies-final.jsonl.gz", [original | record])
    build(data, audit, output)
    study = next(
        r
        for r in _read_jsonl_gz(output / "resource-ledger.jsonl.gz")
        if r["source_identity"] == "dane-anda:study:42"
    )
    assert study["source_claims"][0]["title_untrusted"] == claim["title_untrusted"]
    assert study["semantic_auto_promoted"] is False


def test_anda_supplement_is_additive_and_rejects_overwrite(tmp_path: Path):
    data, audit, output = _fixture_tree(tmp_path)
    path = data / "survey-discovery" / "anda-study-supplements.jsonl.gz"
    record = {
        "study_id": 914,
        "metadata": {"study_desc": {"title_statement": {"title": "Additive study"}}},
        "data_files": [],
    }
    _write_jsonl_gz(path, [record])
    before = (audit / "dane-anda-studies-final.jsonl.gz").read_bytes()
    build(data, audit, output)
    studies = [
        r
        for r in _read_jsonl_gz(output / "resource-ledger.jsonl.gz")
        if "nada_study" in r["normalized_resource_kinds"]
    ]
    assert {r["source_identity"] for r in studies} == {"dane-anda:study:42", "dane-anda:study:914"}
    assert (audit / "dane-anda-studies-final.jsonl.gz").read_bytes() == before
    for invalid in ([record, record], [record | {"study_id": 42}], [record | {"study_id": True}]):
        _write_jsonl_gz(path, invalid)
        with pytest.raises(ValueError, match="ANDA_SUPPLEMENT_NOT_APPEND_ONLY"):
            build(data, audit, output)


def test_sensitive_metadata_literals_and_encoded_email_locators_are_rejected():
    from releases.native_stack_r1.source_foundation_supplemental import _canonical_url, _safe_text

    for value in ("tester@example.org", "Bearer not-a-real-secret", "api_key = fake-value"):
        assert _safe_text(value) is None
    assert _safe_text("registry-direct:endpoint:endpoint-secret:locator") is not None
    assert (
        _canonical_url("https://example.gov.co/users/tester%40example.org")["status"] == "blocked"
    )
    assert (
        _canonical_url("https://example.gov.co/data?contact=tester%40example.org")["status"]
        == "blocked"
    )
