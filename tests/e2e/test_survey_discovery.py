from __future__ import annotations

import asyncio
import gzip
import json
import sqlite3
from pathlib import Path

import pytest
from releases.native_stack_r1.build_survey_discovery import (
    ANDA_SUPPLEMENT_NAME,
    BASE,
    ListingTitles,
    build,
    capture_current,
    file_hash,
    module_schema,
    official_url,
    records,
    search,
    write_json,
    write_rows,
)


def setup_inputs(tmp_path: Path) -> tuple[Path, Path]:
    output = tmp_path / "discovery"
    output.mkdir()
    history = tmp_path / "history.jsonl.gz"
    study = {
        "study_id": 691,
        "ok": True,
        "metadata": {
            "study_desc": {
                "title_statement": {
                    "title": "Encuesta de Consumo Cultural",
                    "alt_title": "ECC",
                    "idno": "DANE-ECC-2020",
                },
                "study_info": {
                    "analysis_unit": "Personas",
                    "coll_dates": [{"start": "2019-01-01"}],
                },
                "authoring_entity": [
                    {"name": "PRIVATE_AUTHOR"},
                    {"name": "Ministerio de Cultura", "affiliation": "private@example.org"},
                ],
            }
        },
        "data_files": [
            {
                "file_id": "1",
                "name": "Archivo.zip",
                "download_url": BASE + "/catalog/691/download/1",
                "members": [
                    {
                        "name": "Audiovisuales.sav",
                        "headers": ["P5421", "CODE_ONLY"],
                        "column_labels": {
                            "P5421": "¿Practicó videojuegos?",
                            "CODE_ONLY": "CODE_ONLY",
                        },
                        "rows": [{"P5421": "PRIVATE_VALUE", "CODE_ONLY": "private@example.org"}],
                    },
                    {"name": "Audiovisuales.csv", "headers": ["P5421"], "rows": []},
                    {
                        "name": "nested.zip",
                        "members": [
                            {
                                "name": "extra.csv",
                                "headers": [None, "B"],
                                "column_labels": {
                                    "B": "Bearer PRIVATE_SECRET",
                                    "ORPHAN": "Etiqueta sin columna",
                                },
                            }
                        ],
                    },
                ],
            }
        ],
    }
    addition = {"study_id": 914, "metadata": False, "data_files": []}
    write_rows(history, [study])
    write_rows(output / ANDA_SUPPLEMENT_NAME, [addition])
    write_json(
        output / "catalog-reconciliation.json",
        {
            "historical_sha256": file_hash(history),
            "supplement_sha256": file_hash(output / ANDA_SUPPLEMENT_NAME),
            "current_ids": [691, 914],
            "listing_titles": {"914": "Encuesta de Micronegocios"},
        },
    )
    return history, output


def read_rows(path):
    with gzip.open(path, "rt") as stream:
        return [json.loads(line) for line in stream]


def test_metadata_only_registry_real_bindings_and_fts(tmp_path):
    history, output = setup_inputs(tmp_path)
    manifest = build(history, output)
    assert manifest["counts"]["studies"] == 2
    assert manifest["counts"]["modules"] == 4
    assert manifest["counts"]["sample_row_occurrences"] == 1
    studies = read_rows(output / "studies.jsonl.gz")
    assert studies[0]["wave_claims"]["collection_dates"][0]["start"] == "2019-01-01"
    assert studies[0]["wave_claims"]["idno"] == "DANE-ECC-2020"
    assert studies[0]["producer_entries_omitted"] == 1
    assert studies[1]["title_untrusted"] == "Encuesta de Micronegocios"
    assert all(s["semantic_approved"] is False for s in studies)
    matches = search(output, "videojuego", study_id=691, family="ECC")
    assert len(matches["variables"]) == 1
    assert matches["variables"][0]["code"] == "P5421"
    assert search(output, "videojuego", family="ENUT")["variables"] == []
    assert search(output, "videojuego", offset=1)["variables"] == []
    assert search(output, "cultural")["studies"][0]["study_id"] == 691
    definitions = read_rows(output / "variables.jsonl.gz")
    assert any(v["meaning_status"] == "code_only_meaning_unknown" for v in definitions)
    assert any(v["meaning_status"] == "orphan_label_no_header_binding" for v in definitions)
    for path in output.glob("*.jsonl.gz"):
        decoded = gzip.decompress(path.read_bytes()).decode()
        for forbidden in (
            "PRIVATE_VALUE",
            "PRIVATE_AUTHOR",
            "PRIVATE_SECRET",
            "private@example.org",
        ):
            assert forbidden not in decoded
    with sqlite3.connect(output / "search.sqlite3") as db:
        assert "fields_schema" in {r[1] for r in db.execute("PRAGMA index_list(fields)")}
        assert (
            db.execute(
                "SELECT count(*) FROM fields f LEFT JOIN variables v USING(definition_id) "
                "WHERE v.definition_id IS NULL"
            ).fetchone()[0]
            == 0
        )


def test_replay_byte_identical_and_input_immutable(tmp_path):
    history, output = setup_inputs(tmp_path)
    before = file_hash(history)
    first = build(history, output)
    second = build(history, output)
    assert first == second
    assert file_hash(history) == before
    for name, receipt in second["artifacts"].items():
        assert file_hash(output / name) == receipt["sha256"]


def test_pins_ids_and_append_only_capture_fail_closed(tmp_path):
    history, output = setup_inputs(tmp_path)
    with pytest.raises(ValueError, match="INPUT_EXISTS"):
        asyncio.run(capture_current(history, output))
    supplement = output / ANDA_SUPPLEMENT_NAME
    write_rows(supplement, [{"study_id": 691}])
    with pytest.raises(ValueError, match="SUPPLEMENT_PIN"):
        build(history, output)
    receipt = json.loads((output / "catalog-reconciliation.json").read_text())
    receipt["supplement_sha256"] = file_hash(supplement)
    write_json(output / "catalog-reconciliation.json", receipt)
    with pytest.raises(ValueError, match="DUPLICATE"):
        build(history, output)


def test_labels_never_backfill_different_codes_or_formats():
    fields, definitions = module_schema(
        {"headers": ["P1", "p1"], "column_labels": {"P1": "Pregunta"}}
    )
    assert len(fields) == 2
    assert definitions[0]["question_label_untrusted"] == "Pregunta"
    assert definitions[1]["question_label_untrusted"] is None
    assert all(v["unit"] is None and not v["semantic_approved"] for v in definitions)


def test_listing_parser_retains_titles_not_authors():
    parser = ListingTitles()
    parser.feed(f'<a href="{BASE}/catalog/691"><b>Consumo cultural</b></a><p>PRIVATE_AUTHOR</p>')
    assert parser.titles == {"691": "Consumo cultural"}
    assert official_url(BASE + "/catalog/691/download/1") is not None
    for url in (
        "http://microdatos.dane.gov.co/a",
        BASE + "/a?token=secret",
        "https://private@example.org/a",
        "https://microdatos.dane.gov.co:invalid/a",
    ):
        assert official_url(url) is None


@pytest.mark.parametrize("updates", [{"limit": 101}, {"offset": -1}, {"offset": 10001}])
def test_query_bounds(tmp_path, updates):
    with pytest.raises(ValueError, match="QUERY_BOUND"):
        search(tmp_path, "cultural", **updates)


def test_input_identity_rejects_boolean(tmp_path):
    path = tmp_path / "input.jsonl.gz"
    write_rows(path, [{"study_id": True}])
    with pytest.raises(ValueError, match="STUDY_ID_REQUIRED"):
        list(records(path))
