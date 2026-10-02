"""Isolated metadata fixtures exercise the reader; none are production artifacts."""

import gzip
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from ops.runtime import survey_reads
from ops.runtime.survey_reads import SurveyReads

from cpdi_contracts import ContractViolation, NotFound


def _jsonl(path, rows):
    with gzip.open(path, "wt") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "records": len(rows)}


@pytest.fixture
def data(tmp_path):
    root = tmp_path / "survey-discovery"
    root.mkdir()
    studies = [
        {
            "study_id": 1,
            "title_untrusted": "Encuesta cultural de prueba",
            "family_claim": "ECC",
            "study_url": "https://microdatos.dane.gov.co/index.php/catalog/1",
            "access_status": "historical_evidence_only",
            "semantic_approved": False,
        },
        {
            "study_id": 2,
            "title_untrusted": "Otra encuesta",
            "family_claim": "ECV",
            "study_url": "https://microdatos.dane.gov.co/index.php/catalog/2",
            "access_status": "metadata_only_no_file_receipt",
            "semantic_approved": False,
        },
    ]
    declaration = _jsonl(root / "studies.jsonl.gz", studies)
    with sqlite3.connect(root / "search.sqlite3") as db:
        db.executescript("""
            CREATE TABLE modules(module_id TEXT,study_id INTEGER,name TEXT,schema_id TEXT);
            CREATE TABLE fields(schema_id TEXT,definition_id TEXT,position INTEGER);
            CREATE TABLE variables(definition_id TEXT,code TEXT,label TEXT);
            CREATE VIRTUAL TABLE study_search USING fts5(title,family);
            CREATE VIRTUAL TABLE variable_search USING fts5(code,label);
            INSERT INTO modules VALUES('module',1,'Módulo','schema');
            INSERT INTO fields VALUES('schema','question',0);
            INSERT INTO variables VALUES('question','P1','¿Practica fotografía?');
            INSERT INTO study_search VALUES('Encuesta cultural de prueba','ECC');
            INSERT INTO study_search VALUES('Otra encuesta','ECV');
            INSERT INTO variable_search VALUES('P1','¿Practica fotografía?');
        """)
    manifest = {
        "schema_version": "survey-discovery/1",
        "raw_sample_values_retained": False,
        "raw_microdata_retained": False,
        "semantic_approved": False,
        "counts": {"studies": 2},
        "artifacts": {
            "studies.jsonl.gz": declaration,
            "search.sqlite3": {
                "sha256": hashlib.sha256((root / "search.sqlite3").read_bytes()).hexdigest()
            },
        },
    }
    (root / "manifest.json").write_text(json.dumps(manifest))
    return tmp_path


def test_metadata_search_and_bounds(data):
    service = SurveyReads(data)
    assert service.search()["total"] == 2
    found = service.search("fotografia")
    assert found["total"] == 1
    assert found["items"][0]["study_id"] == "1"
    assert found["items"][0]["semantic_approved"] is False
    assert service.search("fotografia", "ECV")["total"] == 0
    assert service.get("1")["variables"][0]["code"] == "P1"
    assert service.get("1", offset=1)["variables"] == []
    assert service.indicators("1")["status"] == "not_materialized"
    assert service.indicators("1")["items"] == []
    with pytest.raises(NotFound):
        service.get("999")
    for query in ("***", "a " * 17, "x" * 121):
        with pytest.raises(ContractViolation):
            service.search(query)
    with pytest.raises(ContractViolation):
        service.search(limit=101)
    assert service.search('" OR "1"="1')["items"] == []


def test_artifact_hash_mismatch_fails_closed(data):
    with (data / "survey-discovery/studies.jsonl.gz").open("ab") as stream:
        stream.write(b"modified")
    with pytest.raises(ContractViolation):
        SurveyReads(data)


def test_index_change_after_load_fails_closed(data):
    service = SurveyReads(data)
    with sqlite3.connect(data / "survey-discovery/search.sqlite3") as db:
        db.execute("DELETE FROM variables")
    with pytest.raises(ContractViolation):
        service.get("1")


def test_published_aggregate_requires_evidence_and_matching_study(data):
    root = data / "survey-indicators"
    root.mkdir()
    row = {
        "indicator_id": "isolated-test",
        "study_id": "1",
        "family": "ECC",
        "label": "Test only",
        "period": "2020",
        "population": "Test population",
        "unit": "percent",
        "value": 0,
        "source_url": "https://www.dane.gov.co/test",
        "source_sha256": "a" * 64,
        "source_locator": "Sheet A1",
        "geography": {"level": "national", "code": "CO", "label": "Colombia"},
    }

    def release():
        declaration = _jsonl(root / "indicators.jsonl.gz", [row])
        (root / "manifest.json").write_text(
            json.dumps(
                {
                    "version": "survey-indicators/1",
                    "artifacts": {"indicators.jsonl.gz": declaration},
                }
            )
        )

    release()
    # A numeric zero plus a fabricated hash is not evidence of a published estimate.
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_REQUIRED_ARTIFACT_MISSING"
    row["population"] = ""
    release()
    with pytest.raises(ContractViolation):
        SurveyReads(data)


REAL_DATA = Path(__file__).resolve().parents[2] / "releases/native_stack_r1/data"


def _rewrite_json(root, filename, update):
    path = root / filename
    value = json.loads(path.read_text())
    update(value)
    path.write_text(json.dumps(value))
    manifest = json.loads((root / "manifest.json").read_text())
    manifest.get("files", manifest.get("artifacts", {}))[filename]["sha256"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    (root / "manifest.json").write_text(json.dumps(manifest))


@pytest.fixture(params=["survey-indicators", "household-indicators"])
def real_release(tmp_path, request):
    # Immutable real metadata is read through this directory link, never modified.
    (tmp_path / "survey-discovery").symlink_to(
        REAL_DATA / "survey-discovery", target_is_directory=True
    )
    root = tmp_path / request.param
    shutil.copytree(REAL_DATA / request.param, root)
    return tmp_path, root


@pytest.mark.parametrize("filename", ["studies.jsonl.gz", "search.sqlite3"])
def test_consumed_metadata_must_be_declared(data, filename):
    path = data / "survey-discovery/manifest.json"
    manifest = json.loads(path.read_text())
    del manifest["artifacts"][filename]
    path.write_text(json.dumps(manifest))
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_REQUIRED_ARTIFACT_MISSING"


@pytest.mark.retained_data("survey-discovery")
def test_binding_hash_is_relationship_not_only_file_digest(real_release):
    data, root = real_release
    _rewrite_json(root, "study-bindings.json", lambda v: v.update(registry_sha256="0" * 64))
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_REGISTRY_BINDING_MISMATCH"


@pytest.mark.parametrize(
    "field,value",
    [
        ("idno", "wrong-wave"),
        ("title", "wrong-title"),
        ("registry_record_ordinal", 1),
        ("registry_record_ordinal", True),
        ("registry_provenance", {}),
        ("metadata_url", "https://example.org"),
    ],
)
@pytest.mark.retained_data("survey-discovery")
def test_exact_binding_fields_fail_even_with_updated_file_hash(real_release, field, value):
    data, root = real_release
    _rewrite_json(root, "study-bindings.json", lambda v: v["bindings"][0].update({field: value}))
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_STUDY_BINDING_INVALID"


@pytest.mark.parametrize("duplicate", [False, True])
@pytest.mark.retained_data("survey-discovery")
def test_binding_set_cannot_omit_or_repeat_studies(real_release, duplicate):
    data, root = real_release

    def change(value):
        if duplicate:
            value["bindings"].append(value["bindings"][0])
        else:
            value["bindings"].pop()

    _rewrite_json(root, "study-bindings.json", change)
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code in {
        "SURVEY_STUDY_BINDING_INVALID",
        "SURVEY_STUDY_BINDING_SET",
    }


@pytest.mark.retained_data("survey-discovery")
def test_global_rows_reject_before_replay(real_release, monkeypatch):
    data, _ = real_release
    monkeypatch.setattr(survey_reads, "MAX_ROWS", 572)
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_ROW_LIMIT"


def test_global_decoded_bytes_and_line_caps(tmp_path, monkeypatch):
    first, second = tmp_path / "a.gz", tmp_path / "b.gz"
    _jsonl(first, [{"x": "a" * 20}])
    _jsonl(second, [{"x": "b" * 20}])
    monkeypatch.setattr(survey_reads, "MAX_DECOMPRESSED_BYTES", 45)
    budget = survey_reads._Budget()
    assert len(list(survey_reads._rows(first, budget))) == 1
    with pytest.raises(ContractViolation) as error:
        list(survey_reads._rows(second, budget))
    assert error.value.to_error_detail().code == "SURVEY_DECOMPRESSED_LIMIT"
    monkeypatch.setattr(survey_reads, "MAX_LINE_BYTES", 8)
    with pytest.raises(ContractViolation) as error:
        list(survey_reads._rows(first, survey_reads._Budget()))
    assert error.value.to_error_detail().code == "SURVEY_LINE_LIMIT"


@pytest.mark.retained_data("survey-discovery")
def test_real_source_rows_are_replayed_not_just_hash_checked(real_release):
    data, root = real_release
    path = root / "indicators.jsonl.gz"
    with gzip.open(path, "rt") as stream:
        rows = [json.loads(line) for line in stream]
    rows[0]["value"] += 0.01
    declaration = _jsonl(path, rows)
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["files"][path.name] = declaration
    (root / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_SOURCE_REPLAY_INVALID"


@pytest.mark.parametrize(
    "field,value",
    [
        ("study_id", "publication-" + "0" * 24),
        ("period", "2025-Q1"),
        ("publication_url", "https://www.dane.gov.co/another.xlsx"),
    ],
)
@pytest.mark.parametrize("real_release", ["household-indicators"], indirect=True)
@pytest.mark.retained_data("survey-discovery")
def test_publication_identity_is_recomputed(real_release, field, value):
    data, root = real_release
    _rewrite_json(root, "publications.json", lambda v: v["items"][0].update({field: value}))
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_PUBLICATION_IDENTITY_INVALID"


@pytest.mark.parametrize("real_release", ["household-indicators"], indirect=True)
@pytest.mark.retained_data("survey-discovery")
def test_publication_source_hash_requires_actual_evidence(real_release):
    data, root = real_release
    _rewrite_json(root, "publications.json", lambda v: v["items"][0].update(source_sha256="0" * 64))
    with pytest.raises(ContractViolation) as error:
        SurveyReads(data)
    assert error.value.to_error_detail().code == "SURVEY_SOURCE_REPLAY_INVALID"


@pytest.mark.retained_data("survey-discovery")
def test_all_source_consumed_files_must_be_declared(real_release):
    data, root = real_release
    manifest_path = root / "manifest.json"
    original = manifest_path.read_text()
    for filename in survey_reads.REQUIRED[root.name]:
        manifest = json.loads(original)
        del manifest["files"][filename]
        manifest_path.write_text(json.dumps(manifest))
        with pytest.raises(ContractViolation) as error:
            SurveyReads(data)
        assert error.value.to_error_detail().code == "SURVEY_REQUIRED_ARTIFACT_MISSING"


@pytest.mark.retained_data("survey-discovery")
def test_real_replay_preserves_publication_counts_queries_and_zero():
    service = SurveyReads(REAL_DATA)
    assert service.anda_study_count == 571
    publications = [k for k in service.studies if k.startswith("publication-")]
    assert len(publications) == 1
    publication = publications[0]
    assert service.search()["total"] == 572
    assert service.search()["anda_study_count"] == 571
    assert service.get(publication)["variables"] == []
    assert service.get(publication)["study"]["record_type"] == "official_publication"
    assert service.indicators(publication)["total"] == 6
    assert service.indicators(publication, query="turismo")["total"] > 0
    assert service.indicators(publication, query="inexistenteqzx")["items"] == []
    assert service.indicators(publication, query="inexistenteqzx")["status"] == (
        "no_matching_estimates"
    )
    zeros = [r for r in service.indicator_rows["910"] if r["value"] == 0]
    assert len(zeros) == 6
    assert all(r["denominator"]["published_value"] > 0 for r in zeros)
    assert service.indicators("285")["status"] == "not_materialized"
    assert service.indicators("285")["items"] == []
    assert service.get("691")["study"]["variable_count"] == 1380
    assert sum(map(len, service.indicator_rows.values())) == 5386
