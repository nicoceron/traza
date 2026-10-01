"""Offline assertions against retained real DANE annex receipts; no mock rows/transport."""

import gzip
import hashlib
import importlib.util
import json
import math
import shutil
from pathlib import Path

import pytest

from cpdi_source_web.household_indicators import egit_publication_id, load_household_indicators

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "household_builder", ROOT / "releases/native_stack_r1/build_household_indicators.py"
)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)
DATA = BUILDER.DEFAULT_OUTPUT


def published_rows():
    return BUILDER.load_household_indicators(DATA)["rows"]


def exact(family, sheet, cell):
    return next(
        r
        for r in published_rows()
        if r["family"] == family
        and r["source_locator"]["worksheet"] == sheet
        and r["source_locator"]["cell"] == cell
    )


@pytest.mark.retained_data("survey-discovery")
def test_real_receipt_replay_and_exact_56_value_cells():
    result = BUILDER.load_household_indicators(DATA)
    evidence = json.loads((DATA / "cell-evidence.json").read_text())
    by_hash = {s["source_sha256"]: s for s in evidence["sources"].values()}
    assert len(result["rows"]) == 56
    for row in result["rows"]:
        loc = row["source_locator"]
        assert row["value"] == by_hash[row["source_sha256"]]["cells"][loc["worksheet"]][loc["cell"]]
        assert type(row["value"]) in (int, float) and math.isfinite(row["value"])
        assert row["source_url"].startswith("https://www.dane.gov.co/")


def test_live_gzip_is_56_rows_with_six_matching_anda_waves_and_one_publication():
    with gzip.open(DATA / "indicators.jsonl.gz", "rt") as stream:
        rows = [json.loads(line) for line in stream]
    assert len(rows) == 56
    anda_rows = [r for r in rows if r["record_type"] == "anda_study"]
    publication_rows = [r for r in rows if r["record_type"] == "official_publication"]
    assert len(anda_rows) == 50 and len(publication_rows) == 6
    expected = {
        "566": "2016-2017",
        "909": "2024",
        "905": "2025",
        "914": "2025",
        "743": "2021",
        "864": "2024-Q1",
    }
    assert {r["study_id"] for r in anda_rows} == set(expected)
    assert all(r["period"] == expected[r["study_id"]] for r in anda_rows)
    assert len({r["indicator_id"] for r in rows}) == 56
    bindings = json.loads((DATA / "study-bindings.json").read_text())["bindings"]
    assert {r["study_id"] for r in bindings} == set(expected)
    assert next(r for r in bindings if r["study_id"] == "914")["idno"] == "DANE-DIMPE-EMICRON-2025"


@pytest.mark.retained_data("survey-discovery")
def test_enph_historical_acquirer_denominator_and_thousands_not_pesos():
    row = exact("ENPH", "Cuadro 13_División", "F17")
    assert row["value"] == 1909.13907352007
    assert row["historical"] is True and row["period"] == "2016-2017"
    assert row["unit"] == "thousand_COP_per_acquiring_household_month"
    assert "adquieren" in row["population"]
    assert row["confidence_interval"] is None


@pytest.mark.retained_data("survey-discovery")
def test_entic_ai_users_not_general_population_and_95_percent_margin():
    row = exact("ENTIC Hogares", "Mod.4-10", "J16")
    assert row["value"] == 90.4 and row["unit"] == "percent"
    assert "USARON HERRAMIENTAS DE INTELIGENCIA ARTIFICIAL" in row["population"]
    assert row["study_id"] == "909" and row["period"] == "2024"
    assert row["uncertainty"]["margin"] == 0.95
    assert row["confidence_interval"]["level"] == 0.95
    assert not any(r["source_locator"]["worksheet"] == "C.1" for r in published_rows())


@pytest.mark.retained_data("survey-discovery")
def test_ecv_current_internet_and_restricted_housing_denominator():
    internet = exact("ECV", "Cuadro 7", "BV16")
    deficit = exact("ECV", "Cuadro 9", "BD15")
    assert internet["value"] == 73.9154904558
    assert deficit["value"] == 25.603500822
    assert deficit["population"] == "Hogares en viviendas distintas de tradicional indígena"
    assert internet["study_id"] == deficit["study_id"] == "905"
    assert internet["period"] == deficit["period"] == "2025"


@pytest.mark.retained_data("survey-discovery")
def test_egit_2026_has_publication_identity_not_anda_and_never_fabricates_2025():
    rows = [r for r in published_rows() if r["family"] == "EGIT"]
    assert len(rows) == 12
    current = [r for r in rows if r["period"] == "2026-Q1"]
    assert all(r["study_id"] == egit_publication_id() for r in current)
    assert all(r["anda_study_id"] is None and r["unbound_anda"] is True for r in current)
    assert all(r["record_type"] == "official_publication" for r in current)
    assert all(r["study_id"] == "864" for r in rows if r["period"] == "2024-Q1")
    assert not any(r["period"].startswith("2025") for r in rows)
    visitor = exact("EGIT", "1. Visitante interno", "BW11")
    spend = exact("EGIT", "8. Gasto promedio día turismo", "BW10")
    assert visitor["value"] == 18.716 and "24" in visitor["geography"]["label"]
    assert spend["value"] == 138297.55872 and spend["unit"] == "COP_per_person_day"
    assert spend["confidence_interval"] is None and spend["uncertainty"]["level"] is None


@pytest.mark.retained_data("survey-discovery")
def test_emicron_914_actual_2025_regional_units_and_published_intervals():
    count = exact("EMICRON", "A1.10_24C", "B15")
    sales = exact("EMICRON", "I.1_24C", "H15")
    devices = exact("EMICRON", "G.1_24C", "B28")
    assert count["value"] == 2434942.02705697
    assert count["confidence_interval"]["lower"] == 2392670.076668882
    assert count["confidence_interval"]["level"] is None
    assert sales["value"] == 106558930972.5165
    assert sales["unit"] == "thousand_COP_nominal_annual"
    assert sales["study_id"] == "914" and sales["period"] == "2025"
    assert sales["geography"]["level"] == "survey_domain"
    assert devices["value"] == 17.35046696991006


@pytest.mark.retained_data("survey-discovery")
def test_multipurpose_is_regional_historical_and_areas_not_whole_municipalities():
    pets = exact("Multipurpose", "Cuadro 204A", "I16")
    chia = exact("Multipurpose", "Cuadro 205D", "J18")
    assert pets["value"] == 40.24434699 and pets["historical"] is True
    assert pets["geography"]["level"] == "city_urban_area"
    assert chia["geography"] == {
        "code": None,
        "level": "municipality_area",
        "label": "Chía — Cabecera",
    }
    assert chia["study_id"] == "743" and chia["period"] == "2021"


@pytest.mark.retained_data("survey-discovery")
def test_no_unapproved_geographic_or_identity_joins():
    for row in published_rows():
        assert row["geography"]["code"] is None
        assert any(
            "no person, household, company identity or social-profile joins" in text
            for text in row["limitations"]
        )
        assert row["status"] == "verified_published_aggregate_scoped"


def test_bounded_real_acquisition_and_workbook_reopen_receipt():
    receipts = json.loads((DATA / "acquisition.json").read_text())
    verification = json.loads((DATA / "verification.json").read_text())
    assert len(receipts) == 6
    assert all(
        r["status_code"] == 200 and r["attempts"] == 1 and r["bytes"] <= 8_000_000 for r in receipts
    )
    assert sum(r["bytes"] for r in receipts) == 10916520
    assert verification["actual_workbook_value_cells_reopened_and_checked"] == 56
    assert verification["source_errors"] == []


@pytest.mark.retained_data("survey-discovery")
def test_percent_values_are_published_percentage_points_not_fractions():
    percentages = [r for r in published_rows() if r["unit"] == "percent"]
    assert percentages and all(0 <= r["value"] <= 100 for r in percentages)
    assert all(r["uncertainty"]["method"] == "published_annex" for r in percentages)


@pytest.mark.retained_data("survey-discovery")
def test_publication_exact_header_hash_recipe_and_scoped_approval():
    result = load_household_indicators(DATA)
    publication = result["publications"][0]
    expected_id = (
        "publication-"
        + hashlib.sha256(
            json.dumps(
                [publication["publication_url"], "2026-Q1"],
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
        ).hexdigest()[:24]
    )
    assert publication["study_id"] == expected_id == "publication-98cf2f8ab1e3a58eb34e2aaf"
    evidence = json.loads((DATA / "cell-evidence.json").read_text())["sources"]["egit"]
    assert publication["title"] == evidence["cells"]["1. Visitante interno"]["A5"]
    assert publication["source_sha256"] == evidence["source_sha256"]
    assert publication["publication_url"] == evidence["url"]
    assert publication["semantic_approved"] is False
    assert publication["semantic_approval"]["scope"] == "selected_published_aggregate_cells_only"
    assert publication["semantic_approval"]["whole_publication_approved"] is False
    assert publication["anda_study_id"] is None and publication["unbound_anda"] is True
    declarations = json.loads((DATA / "manifest.json").read_text())["files"]
    assert declarations["publications.json"]["records"] == 1
    assert declarations["indicators.jsonl.gz"]["records"] == 56


def copy_real_release(tmp_path):
    """Copy only actual retained evidence for corruption-rejection checks, never mock estimates."""
    destination = tmp_path / "household-indicators"
    shutil.copytree(DATA, destination)
    registry = tmp_path / "survey-discovery"
    registry.mkdir()
    shutil.copyfile(
        DATA.parent / "survey-discovery/studies.jsonl.gz", registry / "studies.jsonl.gz"
    )
    return destination


def repin_changed_file(destination, filename):
    manifest_path = destination / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"][filename]["sha256"] = hashlib.sha256(
        (destination / filename).read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest))


@pytest.mark.retained_data("survey-discovery")
@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("unit", "COP"),
        ("population", "All people"),
        ("study_id", "909"),
        ("source_sha256", "0" * 64),
        ("value", float("nan")),
        ("value", float("inf")),
        ("value", True),
    ],
)
def test_rehashed_actual_indicator_corruption_is_rejected(tmp_path, field, invalid):
    destination = copy_real_release(tmp_path)
    path = destination / "indicators.jsonl.gz"
    with gzip.open(path, "rt") as stream:
        rows = [json.loads(line) for line in stream]
    rows[0][field] = invalid
    path.write_bytes(gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode(), mtime=0))
    repin_changed_file(destination, path.name)
    with pytest.raises(ValueError, match=r"LIVE_ROWS_REPLAY_MISMATCH|NON_NUMERIC_PUBLISHED_CELL"):
        load_household_indicators(destination)


@pytest.mark.retained_data("survey-discovery")
@pytest.mark.parametrize(
    "field", ["title", "period", "publication_url", "source_sha256", "study_id"]
)
def test_rehashed_publication_metadata_corruption_is_rejected(tmp_path, field):
    destination = copy_real_release(tmp_path)
    path = destination / "publications.json"
    publication = json.loads(path.read_text())
    publication["items"][0][field] = "invalid-receipt-value"
    path.write_text(json.dumps(publication))
    repin_changed_file(destination, path.name)
    with pytest.raises(ValueError, match="PUBLICATION_CELL_REPLAY_MISMATCH"):
        load_household_indicators(destination)


@pytest.mark.retained_data("survey-discovery")
def test_rehashed_cell_receipt_cannot_claim_unchanged_workbook_provenance(tmp_path):
    destination = copy_real_release(tmp_path)
    path = destination / "cell-evidence.json"
    evidence = json.loads(path.read_text())
    evidence["sources"]["egit"]["cells"]["1. Visitante interno"]["BW11"] += 1
    path.write_text(json.dumps(evidence))
    repin_changed_file(destination, path.name)
    with pytest.raises(ValueError, match="HOUSEHOLD_CELL_EVIDENCE_PIN_MISMATCH"):
        load_household_indicators(destination)


@pytest.mark.retained_data("survey-discovery")
def test_current_registry_hash_and_exact_binding_content_are_required(tmp_path):
    destination = copy_real_release(tmp_path)
    registry = destination.parent / "survey-discovery/studies.jsonl.gz"
    registry.write_bytes(registry.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="HOUSEHOLD_CURRENT_ANDA_REGISTRY_HASH_MISMATCH"):
        load_household_indicators(destination)


@pytest.mark.retained_data("survey-discovery")
def test_rehashed_anda_binding_wave_corruption_is_rejected(tmp_path):
    destination = copy_real_release(tmp_path)
    path = destination / "study-bindings.json"
    bindings = json.loads(path.read_text())
    bindings["bindings"][0]["idno"] = "DANE-DIMPE-ENPH-2025"
    path.write_text(json.dumps(bindings))
    repin_changed_file(destination, path.name)
    with pytest.raises(ValueError, match="HOUSEHOLD_ANDA_BINDINGS_MISMATCH"):
        load_household_indicators(destination)
