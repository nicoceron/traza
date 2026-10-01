"""Offline regression/rejection tests against the real aggregate release.

Set SURVEY_RAW_SCRATCH only during a source build for all-cell workbook checks.
No tests download data and no synthetic observations are shipped in the release.
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from cpdi_source_web.survey_indicators import (
    enut_table,
    load_registry,
    minutes,
    number,
    percent_table,
    validate_row,
)

ROOT = Path(__file__).resolve().parents[3]
RELEASE = ROOT / "releases/native_stack_r1/data/survey-indicators"


@pytest.fixture(scope="module")
def registry():
    return load_registry(RELEASE)


@pytest.fixture(scope="module")
def builder():
    spec = importlib.util.spec_from_file_location(
        "survey_builder_test", ROOT / "releases/native_stack_r1/build_survey_indicators.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def select(rows, filename, sheet, cell):
    matches = [
        r
        for r in rows
        if r["source_url"].endswith(filename)
        and r["source_locator"]["sheet"] == sheet
        and r["source_locator"]["cell"] == cell
    ]
    assert len(matches) == 1
    return matches[0]


def test_real_registry_coverage_and_no_raw_payloads(registry):
    assert {r["study_id"] for r in registry["rows"]} == {"691", "910", "550"}
    manifest = json.loads((RELEASE / "manifest.json").read_text())
    assert manifest["complete"] is False
    assert len(registry["rows"]) == manifest["files"]["indicators.jsonl.gz"]["records"]
    assert all(c["materialized_tables"] for c in manifest["coverage"])
    assert all(p.suffix not in {".xls", ".xlsx", ".csv"} for p in RELEASE.rglob("*"))
    assert any(
        e.get("status_code") == 404 and "Departamental" in e["url"] for e in manifest["errors"]
    )


def test_official_headline_controls_match_real_rows(registry):
    controls = json.loads((RELEASE / "headline-controls.json").read_text())["controls"]
    rows = {r["indicator_id"]: r for r in registry["rows"]}
    assert len(controls) == 10
    for control in controls:
        row = rows[control["indicator_id"]]
        assert control["published_token"] in control["page_excerpt"]
        assert round(row["value"], 1) == float(control["published_token"].replace(",", "."))
        assert row["source_sha256"] == control["source_sha256"]


def test_video_game_and_creative_practice_are_real_rates(registry):
    row = select(registry["rows"], "12_mas_2020-videos-videojuegos.xls", "Cuadro_1", "D22")
    assert row["value"] == 19.8
    assert row["reference_period"] == "en el último mes"
    assert row["denominator"]["published_value"] == 31629.9
    assert row["confidence_interval"]["half_width"] == 0.8
    assert row["geography"]["level"] == "national_urban"
    creative = select(
        registry["rows"], "12_mas_2020-formacion-practica-cultural.xls", "Cuadro_4", "D23"
    )
    assert creative["value"] == 25.6
    assert creative["denominator"]["published_value"] == 2128.6
    assert "hicieron alguna práctica" in creative["population"]


def test_enut_domains_are_not_interchangeable(registry):
    old = select(registry["rows"], "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "I13")
    expanded = select(
        registry["rows"], "anex-OchoRegiones-ENUT-2024-2025-2.xlsx", "Cuadro_2", "I13"
    )
    assert old["value"] == 55.9
    assert expanded["value"] == 56.1
    assert old["geographic_scope"] != expanded["geographic_scope"]
    assert old["denominator"]["published_value"] != expanded["denominator"]["published_value"]
    assert all(r["period"] == "2024-2025" for r in registry["rows"] if r["family"] == "ENUT")


def test_enut_time_is_not_decimal_hours_or_population_mean(registry):
    row = select(registry["rows"], "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "AW13")
    assert row["published_value"] == "7:35"
    assert row["value"] == 455
    assert row["unit"] == "minutes_per_participant_day"
    assert row["denominator"]["kind"] == "participants"
    assert row["denominator"]["published_value"] is None
    assert row["confidence_interval"]["level"] == 0.95


def test_enlec_readers_and_residents_are_separate_denominators(registry):
    readers = select(registry["rows"], "lectura-enlec-2017.xlsx", "Cuadro_7", "B21")
    everyone = select(registry["rows"], "lectura-enlec-2017.xlsx", "Cuadro_9", "B21")
    assert round(readers["value"], 1) == 5.1
    assert everyone["value"] == 2.7
    assert readers["denominator"]["kind"] == "book_readers"
    assert everyone["denominator"]["kind"] == "population"
    print_readers = select(registry["rows"], "lectura-enlec-2017.xlsx", "Cuadro_3", "D37")
    assert "excluyen" in print_readers["population"].lower()


@pytest.mark.parametrize("bad", ["", None, True, "NaN", "Infinity", "-", "..", "17,5", "10%"])
def test_missing_suppressed_and_ambiguous_numbers_rejected(bad):
    with pytest.raises(ValueError):
        number(bad)


@pytest.mark.parametrize("bad", [0.5, "7.35", "7:60", "1899-12-31 07:35:00", "-", None])
def test_unproven_time_encodings_rejected(bad):
    with pytest.raises(ValueError):
        minutes(bad)


@pytest.mark.parametrize(
    "key,value",
    [
        ("study_id", "910"),
        ("source_sha256", "f" * 63),
        ("value", float("nan")),
        ("value", 101),
        ("value", True),
        ("method", "sample_mean"),
        ("unit", "people"),
        ("source_url", "https://www.dane.gov.co.evil.example/file.xlsx"),
    ],
)
def test_row_contract_rejects_forgery(registry, key, value):
    row = copy.deepcopy(registry["rows"][0])
    row[key] = value
    with pytest.raises(ValueError):
        validate_row(row)


def rewrite_hash(directory, filename):
    path = directory / "manifest.json"
    m = json.loads(path.read_text())
    m["files"][filename]["sha256"] = hashlib.sha256((directory / filename).read_bytes()).hexdigest()
    path.write_text(json.dumps(m))


@pytest.mark.parametrize("rehash", [False, True])
def test_tampered_value_rejected_even_with_rehashed_payload(tmp_path, rehash):
    shutil.copytree(RELEASE, tmp_path / "release")
    p = tmp_path / "release"
    rows = [
        json.loads(line)
        for line in gzip.decompress((p / "indicators.jsonl.gz").read_bytes()).splitlines()
    ]
    rows[0]["value"] += 0.1
    (p / "indicators.jsonl.gz").write_bytes(
        gzip.compress("\n".join(json.dumps(r) for r in rows).encode(), mtime=0)
    )
    if rehash:
        rewrite_hash(p, "indicators.jsonl.gz")
    with pytest.raises(ValueError, match=r"SURVEY_(ARTIFACT_HASH|EVIDENCE_VALUE_TRANSFORMATION)"):
        load_registry(p)


def test_tampered_evidence_rejected(tmp_path):
    shutil.copytree(RELEASE, tmp_path / "release")
    p = tmp_path / "release"
    evidence = json.loads(gzip.decompress((p / "evidence.json.gz").read_bytes()))
    evidence["tables"][0]["cells"]["D16"] = "99"
    (p / "evidence.json.gz").write_bytes(gzip.compress(json.dumps(evidence).encode(), mtime=0))
    rewrite_hash(p, "evidence.json.gz")
    with pytest.raises(ValueError, match="SURVEY_EVIDENCE_CELL_VALUE"):
        load_registry(p)


def test_annex_discovery_rejects_foreign_or_signed_unapproved_origins(builder):
    with pytest.raises(ValueError, match="ANNEX_DISCOVERY_BOUND"):
        builder.annex_links(
            "ECC",
            '<a href="https://evil.example/2020.xls">x</a><a href="https://www.dane.gov.co/2020.xls?token=x">x</a>',
        )


@pytest.fixture(scope="module")
def source_grids(builder):
    scratch = os.environ.get("SURVEY_RAW_SCRATCH")
    if not scratch:
        pytest.skip(
            "Operator-supplied temporary official workbooks required; never downloaded by tests"
        )
    root = Path(scratch)
    receipts = json.loads((root / "retrieval.json").read_text())
    return {
        s["file"]: (s, builder.read_grids(root / s["file"]))
        for s in receipts["sources"]
        if s["observation"]["status_code"] == 200
    }


def test_every_indicator_matches_actual_workbook_cell(registry, source_grids):
    for row in registry["rows"]:
        filename = row["source_url"].rsplit("/", 1)[-1]
        receipt, grids = source_grids[filename]
        assert receipt["sha256"] == row["source_sha256"]
        grid = grids[row["source_locator"]["sheet"]]
        assert grid.cells[row["source_locator"]["cell"]] == row["published_value"]


def test_wrong_denominator_rejected(source_grids):
    source, grids = source_grids["anexos_ecc_12_mas_2020-videos-videojuegos.xls"]
    grid = copy.deepcopy(grids["Cuadro_1"])
    grid.cells["C13"] = "10000"
    with pytest.raises(ValueError, match="SURVEY_DENOMINATOR_RATIO"):
        percent_table(source, grid, "videojuegos")


def test_foreign_cohort_layout_rejected(source_grids):
    source, grids = source_grids["anexos_ecc_12_mas_2020-videos-videojuegos.xls"]
    grid = copy.deepcopy(grids["Cuadro_1"])
    grid.cells["E11"] = "Bogotá"
    with pytest.raises(ValueError, match="SURVEY_ECC_COHORT_LAYOUT"):
        percent_table(source, grid, "videojuegos")


def test_old_wave_cannot_be_relabelled_current(source_grids):
    source, grids = source_grids["anex-ENUT-2024-2025-2.xlsx"]
    grid = copy.deepcopy(grids["Cuadro_2"])
    grid.cells["A7"] = "Período septiembre 2020 - agosto 2021"
    with pytest.raises(ValueError, match="SURVEY_ENUT_PERIOD"):
        enut_table(source, grid, "trabajo")


def test_historical_block_tamper_does_not_enter_current_rows(source_grids):
    source, grids = source_grids["anex-ENUT-2024-2025-2.xlsx"]
    grid = copy.deepcopy(grids["Cuadro_2"])
    before = enut_table(source, grid, "trabajo")
    grid.cells["I41"] = 999999
    after = enut_table(source, grid, "trabajo")
    assert before == after


def test_official_headline_tamper_is_rejected(builder, registry):
    scratch = os.environ.get("SURVEY_RAW_SCRATCH")
    if not scratch:
        pytest.skip("Temporary official page receipts required")
    rows = copy.deepcopy(registry["rows"])
    select(rows, "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "I13")["value"] = 56.1
    with pytest.raises(ValueError, match="SURVEY_OFFICIAL_HEADLINE_MISMATCH"):
        builder.verify_headlines(
            rows, json.loads((Path(scratch) / "retrieval.json").read_text()), Path(scratch)
        )


@pytest.mark.retained_data("survey-discovery")
def test_exact_study_bindings_and_ordinal_replay(builder):
    result = builder.study_bindings()
    raw = builder.DEFAULT_REGISTRY.read_bytes()
    records = [json.loads(line) for line in gzip.decompress(raw).splitlines()]
    assert result["registry_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["unbound"] == []
    assert {b["study_id"] for b in result["bindings"]} == {"691", "910", "550"}
    for binding in result["bindings"]:
        record = records[binding["registry_record_ordinal"] - 1]
        assert str(record["study_id"]) == binding["study_id"]
        assert record["idno_untrusted"] == binding["idno"]
        assert record["title_untrusted"] == binding["title"]
        assert record["provenance"] == binding["registry_provenance"]
        assert record["metadata_url"] == binding["metadata_url"]
    assert json.loads((RELEASE / "study-bindings.json").read_text()) == result


@pytest.mark.retained_data("survey-discovery")
def test_binding_only_replay_preserves_all_existing_payload_bytes(builder, tmp_path):
    output = tmp_path / "release"
    shutil.copytree(RELEASE, output)
    before = {p.name: p.read_bytes() for p in output.iterdir() if p.is_file()}
    manifest = builder.bind_existing_release(output)
    for name, blob in before.items():
        assert (output / name).read_bytes() == blob
    assert manifest["files"]["study-bindings.json"]["records"] == 3


@pytest.mark.retained_data("survey-discovery")
@pytest.mark.parametrize(
    "mutation", ["idno", "title", "wave", "url", "missing", "duplicate", "hash"]
)
def test_binding_rejects_wrong_wave_owner_or_registry(builder, tmp_path, mutation):
    records = [
        json.loads(line)
        for line in gzip.decompress(builder.DEFAULT_REGISTRY.read_bytes()).splitlines()
    ]
    target = next(r for r in records if str(r["study_id"]) == "691")
    if mutation == "idno":
        target["idno_untrusted"] = "DANE-DIMPE-ECC-2018"
    elif mutation == "title":
        target["title_untrusted"] = "Encuesta de Consumo Cultural - ECC - 2018"
    elif mutation == "wave":
        target["wave_claims"]["idno"] = "DANE-DIMPE-ECC-2018"
    elif mutation == "url":
        target["metadata_url"] = target["metadata_url"].replace("691", "910")
    elif mutation == "missing":
        records.remove(target)
    elif mutation == "duplicate":
        records.append(target)
    path = tmp_path / "studies.jsonl.gz"
    path.write_bytes(gzip.compress("\n".join(json.dumps(r) for r in records).encode(), mtime=0))
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "survey-discovery/1",
                "artifacts": {
                    path.name: {
                        "sha256": "0" * 64
                        if mutation == "hash"
                        else hashlib.sha256(path.read_bytes()).hexdigest(),
                        "records": len(records),
                    }
                },
            }
        )
    )
    with pytest.raises(ValueError, match="SURVEY_BINDING_"):
        builder.study_bindings(path)


@pytest.mark.retained_data("survey-discovery")
def test_binding_rejects_annex_period_reassignment(builder, registry):
    rows = copy.deepcopy(registry["rows"])
    rows[0]["period"] = "2018"
    with pytest.raises(ValueError, match="SURVEY_BINDING_INDICATOR_PERIOD"):
        builder.binding_blob(rows)
