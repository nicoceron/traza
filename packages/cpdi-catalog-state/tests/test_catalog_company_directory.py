"""Actual refreshed records for product checks; labelled token-only unit indexes below.

Unit FTS documents have no corporate identifiers, provenance or completion claim.
"""

import copy
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from cpdi_catalog_state.company_directory import (
    SEARCH_POOL,
    CompanyDirectoryStore,
    RuesDirectoryStore,
    RuesStaging,
    _name_pool,
    _one_edit,
    json_text,
    legal_form_tokens,
    name_match,
    rues_keyset_query,
    validate_manifest,
)
from cpdi_contracts import ContractViolation, DependencyUnavailable


@pytest.mark.parametrize(
    "left,right",
    [
        ("alpha", "alpah"),
        ("alpha", "alphi"),
        ("alpha", "alph"),
        ("alpha", "alphaa"),
    ],
)
def test_unit_single_edit_includes_transposition(left, right):
    assert _one_edit(left, right) and _one_edit(right, left)


@pytest.mark.parametrize(
    "query,name",
    [
        ("alpha", "alpha"),
        ("alpha", "omega"),
        ("nequi", "conequipos"),
        ("alpha", "alphabeta"),
    ],
)
def test_unit_non_edits_are_not_suggestions(query, name):
    assert not _one_edit(query, name)
    assert name_match(query, name, suggestion=True) is None


def test_unit_token_order_multiplicity_and_prefix_boundaries():
    assert name_match("beta alpha", "alpha beta")[1] == "exact_tokens"
    assert name_match("beta alp", "alpha beta")[1] == "token_prefix"
    assert name_match("alp beta", "alpha beta")[1] == "token_prefix"
    assert name_match("alpha alpha", "alpha beta") is None
    assert name_match("alpha alp", "alpha") is None
    assert name_match("pha", "alpha") is None
    assert name_match("alpha bet", "alpha beta")[0] > name_match("alpha beta", "alpha beta")[0]
    assert name_match("alpha", "alpha beta")[0] < name_match("alpha", "alphabet")[0]


def _unit_token_index(names):
    # SQLite FTS protocol only, never a source dataset or completed generation.
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE VIRTUAL TABLE directory_fts USING fts5(candidate_id UNINDEXED,name)")
    db.executemany(
        "INSERT INTO directory_fts VALUES (?,?)", [(f"unit-{i}", n) for i, n in enumerate(names)]
    )
    return db


def test_unit_exact_name_is_retrieved_before_large_prefix_pool():
    with _unit_token_index([f"alpha word{i}" for i in range(SEARCH_POOL + 10)] + ["alpha"]) as db:
        ranked, capped, scanned = _name_pool(db, "alpha")
        assert len(ranked) == 1 and ranked[0][2] == "exact_name"
        assert not capped and scanned == 1


def test_unit_equal_rank_source_top_k_uses_normalized_name():
    with _unit_token_index(["alpha ba", "alpha aa"]) as db:
        ranked, _, _ = _name_pool(db, "alpha")
        assert ranked[0][1] == ranked[1][1]
        assert ranked[:1][0][0] == "unit-1"


def test_unit_pool_is_bounded_and_query_order_does_not_change_membership():
    with _unit_token_index([f"alpha beta word{i}" for i in range(SEARCH_POOL + 10)]) as db:
        first, capped, scanned = _name_pool(db, "alp beta")
        second, _, _ = _name_pool(db, "beta alp")
        assert first == second and len(first) == SEARCH_POOL and capped
        assert scanned <= SEARCH_POOL * 3


def test_unit_suggestions_are_anchored_single_edits_not_arbitrary_substrings():
    with _unit_token_index(["alpha beta", "alphabeta", "omega beta", "conequipos"]) as db:
        ranked, _, scanned = _name_pool(db, "alpah beta", suggestions=True)
        assert len(ranked) == 1 and ranked[0][2] == "one_edit_suggestion"
        assert scanned <= SEARCH_POOL
        assert not _name_pool(db, "nequi", suggestions=True)[0]


def test_unit_legal_form_spellings_collapse_to_one_general_token():
    assert legal_form_tokens("alpha s a s".split()) == ["alpha", "sas"]
    assert legal_form_tokens("c i alpha s a".split()) == ["ci", "alpha", "sa"]
    assert legal_form_tokens("alpha limitada".split()) == legal_form_tokens(["alpha", "ltda"])
    assert legal_form_tokens("alpha s en c s".split()) == ["alpha", "sencs"]
    assert legal_form_tokens("alpha e s p".split()) == ["alpha", "esp"]
    # A single letter alone is not a legal form.
    assert legal_form_tokens("a alpha s".split()) == ["a", "alpha", "s"]


def test_unit_legal_forms_compare_canonically_and_only_rank():
    assert name_match("alpha sas", "alpha s a s")[1] == "exact_name"
    assert name_match("alpha ltda", "alpha limitada")[1] == "exact_name"
    # Another legal form keeps the same name, ranked after an exact form.
    other = name_match("alpha sa", "alpha s a s")
    assert other[1] == "exact_tokens" and other[0][:2] == (2, 1)
    assert name_match("alpha", "alpha s a s")[0][:2] == (2, 0)
    assert name_match("alp sas", "alpha s a s")[1] == "token_prefix"
    # Legal forms never satisfy a distinguishing token.
    assert name_match("beta sas", "alpha s a s") is None
    assert name_match("sas", "alpha s a s")[1] == "exact_tokens"
    assert name_match("alpah sas", "alpha s a", suggestion=True)[1] == "one_edit_suggestion"


def test_unit_same_name_in_any_legal_form_is_retrieved_with_an_exact_name():
    names = ["alpha beta s a s", "alpha beta limitada", "alpha beta", "alpha beta gamma s a s"]
    with _unit_token_index(names) as db:
        ranked, _, _ = _name_pool(db, "alpha beta sas")
        assert [(unit, detail) for unit, _, detail in ranked] == [
            ("unit-0", "exact_name"),
            ("unit-1", "exact_tokens"),
            ("unit-2", "exact_tokens"),
        ]
        # Without an exact form, superset names are still candidates after the same name.
        ranked, _, _ = _name_pool(db, "alpha beta s a")
        assert [unit for unit, _, _ in ranked] == ["unit-0", "unit-1", "unit-2", "unit-3"]
        # A query without any legal form keeps its exact-name stop.
        ranked, _, scanned = _name_pool(db, "alpha beta")
        assert ranked[0][0] == "unit-2" and ranked[0][2] == "exact_name"
        assert len(ranked) == 3 and scanned == 3


@pytest.mark.retained_data("company-directory")
def test_actual_suggestion_keeps_source_evidence_separate(retained_directory):
    result = retained_directory.discover(
        {"kind": "name", "value": "distracon", "public_query": "DISTRACON"}
    )
    assert not result["candidates"]
    assert result["suggestions"]
    assert all(
        c["match_method"] == "typo_suggestion"
        and c["evidence_page_sha256"]
        and c["match_details"]["token_edits"] == 1
        for c in result["suggestions"]
    )
    assert result["search"]["suggestions_not_proof"] and not result["auto_merge"]
    assert all("nit_base" not in c for c in result["suggestions"])


@pytest.fixture
def retained_directory(tmp_path, retained_company_directory):
    source = retained_company_directory / "directory.sqlite"
    destination = tmp_path / "directory.sqlite"
    with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as original:
        with sqlite3.connect(destination) as copied:
            original.backup(copied)
    return CompanyDirectoryStore(destination)


def test_missing_read_does_not_create_database(tmp_path):
    path = tmp_path / "not-created" / "directory.sqlite"
    with pytest.raises(DependencyUnavailable):
        CompanyDirectoryStore(path).snapshot()
    assert not path.exists() and not path.parent.exists()


def test_partial_snapshot_cannot_initialize_or_replace(tmp_path):
    path = tmp_path / "directory.sqlite"
    with pytest.raises(ContractViolation):
        CompanyDirectoryStore(path).replace_snapshot([], {"status": "in_progress"})
    assert not path.exists()


@pytest.mark.retained_data("company-directory")
def test_actual_sqlite_fts_and_identifier_lookup_survive_restart(retained_directory):
    store = retained_directory
    with sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True) as db:
        candidate_id, name, normalized, base = db.execute(
            "SELECT candidate_id,name,normalized_name,nit_base FROM directory_candidate "
            "WHERE length(normalized_name)>3 ORDER BY candidate_id LIMIT 1"
        ).fetchone()
    parsed = {"kind": "nit", "value": base, "public_query": "******" + base[-3:]}
    result = CompanyDirectoryStore(store.path).discover(parsed)
    assert any(c["candidate_id"] == candidate_id for c in result["candidates"])
    assert base not in json.dumps(result)
    internal = store.lookup_candidate(candidate_id)
    assert internal["nit_base"] == base and internal["name"] == name
    result = store.discover({"kind": "name", "value": normalized, "public_query": name}, 100)
    assert candidate_id in {c["candidate_id"] for c in result["candidates"]}
    assert (
        not result["coverage"]["all_companies"] and result["coverage"]["publication_scan_complete"]
    )


@pytest.mark.retained_data("company-directory")
def test_no_interior_substring_match_and_stale_is_visible(retained_directory):
    store = retained_directory
    result = store.discover({"kind": "name", "value": "nequi", "public_query": "NEQUI"})
    assert all(
        any(t.startswith("nequi") for t in c["name"].casefold().split())
        for c in result["candidates"]
    )
    observed = datetime.fromisoformat(store.snapshot()["observed_at"])
    stale = store.discover(
        {"kind": "name", "value": "distra", "public_query": "DISTRA"},
        now=observed + timedelta(days=8),
    )
    assert stale["freshness"]["status"] == "stale"


@pytest.mark.retained_data("company-directory")
def test_real_rows_bad_page_count_revision_and_checkpoint_keep_last_good(retained_directory):
    store = retained_directory
    manifest = store.snapshot()
    with sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True) as db:
        observations = [
            json.loads(r[0]) for r in db.execute("SELECT payload FROM directory_observation")
        ]
    validate_manifest(manifest, observations)
    for field, value in [
        ("expected_rows", manifest["expected_rows"] + 1),
        ("status", "in_progress"),
        ("revision_rechecked", False),
        ("terminal_empty_page", False),
        ("source_id", "www.datos.gov.co:qmzu-gj57"),
        ("revision_id", "0" * 64),
    ]:
        bad = {**manifest, field: value}
        with pytest.raises(ContractViolation):
            store.replace_snapshot(observations, bad)
        assert store.snapshot() == manifest
    bad = copy.deepcopy(manifest)
    bad["pages"][0]["offset"] = 1
    with pytest.raises(ContractViolation):
        store.replace_snapshot(observations, bad)
    assert store.snapshot() == manifest


@pytest.mark.retained_data("company-directory")
def test_real_literal_conflicts_are_not_canonical_merges(retained_directory):
    store = retained_directory
    with sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True) as db:
        conflict = db.execute(
            "SELECT nit_base FROM directory_candidate GROUP BY nit_base HAVING count(*)>1 LIMIT 1"
        ).fetchone()
    if conflict is None:
        pytest.skip("No actual literal conflict in this source revision")
    result = store.discover({"kind": "nit", "value": conflict[0], "public_query": "masked"}, 100)
    assert result["ambiguous"] and len(result["candidates"]) > 1 and not result["auto_merge"]
    assert all(
        c["literal_name_conflict"] and c["identity_status"] == "source_observation_not_canonical"
        for c in result["candidates"]
    )


@pytest.mark.retained_data("company-directory")
def test_transaction_rolls_back_after_delete_on_corrupt_real_projection(retained_directory):
    store = retained_directory
    manifest = store.snapshot()
    with sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True) as db:
        observations = [
            json.loads(r[0]) for r in db.execute("SELECT payload FROM directory_observation")
        ]
    seen = set()
    for row in observations:
        if row["candidate_id"] in seen:
            # Corrupt a derived token string, not the retained original or source evidence.
            row["normalized_name"] += " "
            break
        seen.add(row["candidate_id"])
    else:
        pytest.skip("No repeated actual candidate across publication observations")
    with pytest.raises(ContractViolation):
        store.replace_snapshot(observations, manifest)
    assert store.snapshot() == manifest
    result = store.discover({"kind": "name", "value": "distra", "public_query": "DISTRA"})
    assert result["candidates"]


def test_rues_staging_rejects_wrong_source_or_unfiltered_count_before_io(tmp_path):
    with pytest.raises(ContractViolation):
        RuesDirectoryStore(tmp_path / "rues.sqlite").replace_snapshot([], {})
    for manifest in (
        {"source_id": "www.datos.gov.co:6cat-2gcs"},
        {
            "source_id": RuesDirectoryStore.source_id,
            "version": "rues-corporate-directory/1",
            "status": "in_progress",
            "expected_rows": 9407309,
        },
    ):
        with pytest.raises(ContractViolation):
            RuesStaging(tmp_path / "rues.sqlite", manifest, deadline=time.monotonic() + 5)
        assert not list(tmp_path.iterdir())


@pytest.mark.retained_data("company-directory")
def test_rues_empty_staging_never_promotes_and_preserves_actual_6cat(retained_directory):
    import hashlib

    source = retained_directory.path
    with source.open("rb") as stream:
        before = hashlib.file_digest(stream, "sha256").hexdigest()
    # Negative staging configuration, not a fabricated company/source acceptance.
    config = {
        "source_id": RuesDirectoryStore.source_id,
        "version": "rues-corporate-directory/1",
        "status": "in_progress",
        "expected_rows": 1,
        "revision_id": "0" * 64,
        "source_revision": {},
        "filter": "invalid-test-boundary",
    }
    target = source.parent / "rues.sqlite"
    with RuesStaging(target, config, deadline=time.monotonic() + 10) as stage:
        assert stage.db.execute("PRAGMA cache_size").fetchone()[0] == -32768
        assert stage.db.execute("PRAGMA temp_store").fetchone()[0] == 1
        assert stage.db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert stage.path.stat().st_mode & 0o777 == 0o600
        for changed in (
            {"status": "in_progress"},
            {"revision_id": "1" * 64},
            {"expected_rows": 2},
            {"source_id": "www.datos.gov.co:6cat-2gcs"},
        ):
            with pytest.raises(ContractViolation):
                stage.finish({**config, **changed})
        with pytest.raises(ContractViolation):
            stage.add_page({"row_ids": [], "observations": []}, offset=0, sha256="0" * 64)
        assert stage.db.execute("SELECT count(*) FROM directory_candidate").fetchone()[0] == 0
        assert not target.exists()
    with source.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == before
    assert not list(source.parent.glob("rues-stage-*"))


@pytest.mark.retained_data("company-directory")
def test_rues_reader_cannot_silently_relabel_6cat(retained_directory):
    with pytest.raises(ContractViolation):
        RuesDirectoryStore(retained_directory.path).snapshot()


@pytest.mark.retained_data("company-directory")
def test_actual_fts_read_deadline_is_safe_and_does_not_change_generation(retained_directory):
    before = retained_directory.snapshot()
    bounded = CompanyDirectoryStore(retained_directory.path, read_timeout_seconds=0.000001)
    started = time.monotonic()
    with pytest.raises(DependencyUnavailable) as error:
        bounded.discover({"kind": "name", "value": "s", "public_query": "s"})
    assert error.value.to_error_detail().code == "DIRECTORY_READ_DEADLINE"
    assert time.monotonic() - started < 2
    assert retained_directory.snapshot() == before


@pytest.mark.retained_data("company-directory")
def test_read_deadline_covers_fetch_and_closes_connection(retained_directory):
    bounded = CompanyDirectoryStore(retained_directory.path, read_timeout_seconds=0.001)
    with pytest.raises(DependencyUnavailable) as error:
        with bounded._read() as db:
            # Actual retained records, no synthetic companies or replacement clock.
            db.execute(
                "SELECT count(*) FROM directory_candidate a CROSS JOIN directory_candidate b"
            ).fetchone()
    assert error.value.to_error_detail().code == "DIRECTORY_READ_DEADLINE"
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")


@pytest.mark.parametrize("seconds", [0, -1, 6, float("inf"), float("nan")])
def test_directory_read_deadline_cannot_be_disabled(tmp_path, seconds):
    with pytest.raises(ContractViolation):
        CompanyDirectoryStore(tmp_path / "directory.sqlite", read_timeout_seconds=seconds)


def test_actual_rues_restart_identity_and_local_read_contract():
    root = os.environ.get("CPDI_RUES_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires real approved RUES generation; no positive company fabrication")
    store = RuesDirectoryStore(Path(root) / "rues.sqlite")
    with sqlite3.connect(store.path.as_uri() + "?mode=ro", uri=True) as db:
        candidate_id, base = db.execute(
            "SELECT candidate_id,nit_base FROM directory_candidate LIMIT 1"
        ).fetchone()
    candidate = store.lookup_candidate(candidate_id)
    assert candidate["nit_base"] == base and candidate["source_years"] == []
    result = RuesDirectoryStore(store.path).discover(
        {"kind": "nit", "value": base, "public_query": "******" + base[-3:]}, 20
    )
    assert not result["coverage"]["all_companies"] and result["coverage"]["filtered_scan_complete"]
    assert not result["coverage"]["publication_scan_complete"]
    assert all(
        c["check_digit_status"] == "source_declared_checksum_valid" for c in result["candidates"]
    )
    assert base not in json.dumps(result)


# Explicitly synthetic UNIT PROTOCOL fixtures, authorized by main on 2026-09-08.
# Never source evidence, publication acceptance or old-R2 compatibility proof.
# No P09 import: preserve P04's declared ownership boundary.
def _unit_seek_config():
    import hashlib

    source_id = RuesDirectoryStore.source_id
    category = "SOCIEDAD ó PERSONA JURIDICA PRINCIPAL ó ESAL"
    label = "SOCIEDADES POR ACCIONES SIMPLIFICADAS SAS"
    # Exact reviewed source filter; only the row payloads below are synthetic.
    legal_forms = {
        "03": "SOCIEDAD LIMITADA",
        "04": "SOCIEDAD ANONIMA",
        "05": "SOCIEDAD COLECTIVA",
        "06": "SOCIEDAD EN COMANDITA SIMPLE",
        "07": "SOCIEDAD EN COMANDITA POR ACCIONES",
        "08": "SOCIEDAD EXTRANJERA",
        "09": "EMPRESAS ASOCIATIVAS DE TRABAJO",
        "10": "EMPRESAS UNIPERSONALES",
        "11": "SOCIEDAD AGRARIA DE TRANSFORMACIÓN",
        "13": "EMPRESAS INDUSTRIALES Y COMERCIALES DEL ESTADO",
        "16": label,
    }
    forms = " OR ".join(
        f"(codigo_organizacion_juridica='{code}' AND organizacion_juridica='{name}')"
        for code, name in sorted(legal_forms.items())
    )
    reviewed_filter = (
        f"codigo_categoria_matricula='01' AND categoria_matricula='{category}' AND ({forms})"
    )
    fields = {
        "codigo_camara": "UNIT",
        "camara_comercio": "UNIT TEST ONLY",
        "matricula": "UNIT",
        "razon_social": "UNIT TEST ONLY NOT A SOURCE COMPANY",
        "nit": "800000000",
        "digito_verificacion": "2",
        "codigo_organizacion_juridica": "16",
        "organizacion_juridica": label,
        "codigo_categoria_matricula": "01",
        "categoria_matricula": category,
        "codigo_estado_matricula": "UNIT",
        "estado_matricula": "UNIT TEST ONLY",
    }
    revision = {
        "source_id": source_id,
        "filter": reviewed_filter,
        "category_code": "01",
        "category_label": category,
        "legal_forms": legal_forms,
    }
    revision["revision_id"] = hashlib.sha256(json_text(revision).encode()).hexdigest()
    traversal = {
        "version": "socrata-id-keyset/2",
        "source_id": source_id,
        "filter": revision["filter"],
        "select": ":id as source_row_id," + ",".join(fields),
        "order": ":id",
        "comparison": ">",
        "page_rows": 10000,
        "resume_supported": False,
        "cursor_hash": "hmac-sha256-private-generation-key",
        "query_hash": "hmac-sha256-canonical-json-private-generation-key",
        "ordered_row_ids_hash": "hmac-sha256-canonical-json-private-generation-key",
    }
    traversal["contract_sha256"] = hashlib.sha256(json_text(traversal).encode()).hexdigest()
    manifest = {
        "source_id": source_id,
        "version": "rues-corporate-directory/1",
        "status": "in_progress",
        "expected_rows": 10001,
        "revision_id": revision["revision_id"],
        "source_revision": revision,
        "filter": revision["filter"],
        "traversal": traversal,
        "worker_identity": {
            "context_sha256": "b" * 64,
            "config_digest": "sha256:" + "a" * 64,
            "image_reference": "ghcr.io/nicoceron/col-data-engine/api:sha-" + "b" * 40,
            "source_sha256": dict.fromkeys(("P04", "P09", "runtime"), "c" * 64),
        },
    }
    return manifest, fields


def _unit_seek_page(manifest, fields, *, last=False):
    import hashlib

    ids = ["protocol-test-last"] if last else [f"protocol-test-{i}" for i in range(10000)]
    identity = [
        manifest["source_id"],
        fields["codigo_camara"],
        fields["matricula"],
        fields["nit"],
        fields["digito_verificacion"],
        fields["razon_social"],
    ]
    observation = {
        "source_row_id": ids[0],
        "candidate_id": "company-candidate-"
        + hashlib.sha256(json_text(identity).encode()).hexdigest(),
        "source_id": manifest["source_id"],
        "revision_id": manifest["revision_id"],
        "page_sha256": "1" * 64,
        "source_fields": fields,
        "nit_base": fields["nit"],
        "name": fields["razon_social"],
        "normalized_name": "unit test only not a source company",
        "check_digit": "2",
        "calculated_check_digit": "2",
    }
    exclusions = dict.fromkeys(
        ("invalid_nit", "invalid_dv", "unusable_source_name", "missing_registration"), 0
    )
    exclusions["invalid_nit"] = len(ids) if last else len(ids) - 1
    return {
        "row_ids": ids,
        "observations": [] if last else [observation],
        "excluded_rows": exclusions["invalid_nit"],
        "exclusions": exclusions,
    }


def _unit_complete_seek(stage, manifest, pages):
    return {
        **manifest,
        "status": "complete",
        "revision_rechecked": True,
        "terminal_empty_page": True,
        "fetched_rows": 10001,
        "unique_source_rows": 10001,
        "exclusions": dict(stage.exclusions),
        "excluded_rows": sum(stage.exclusions.values()),
        "pages": pages,
        "source_bytes": 1,
        "observed_at": "2026-09-08T00:00:00+00:00",
        "tail_sha256": "3" * 64,
        "terminal_continuation": stage.terminal,
    }


def test_unit_seek_atomic_receipts_terminal_and_serving_schema_unchanged(tmp_path):
    manifest, fields = _unit_seek_config()
    target = tmp_path / "rues.sqlite"
    contract = manifest["traversal"]
    pages = []
    with RuesStaging(target, manifest, deadline=time.monotonic() + 30) as stage:
        for last, offset, sha in ((False, 0, "1" * 64), (True, 10000, "2" * 64)):
            projected = _unit_seek_page(manifest, fields, last=last)
            cursor = stage.cursor
            stage.add_page(
                projected,
                offset=offset,
                sha256=sha,
                cursor=cursor,
                query=rues_keyset_query(contract, cursor),
            )
            pages.append(
                {
                    "offset": offset,
                    "rows": len(projected["row_ids"]),
                    "sha256": sha,
                    "continuation": dict(stage.last_continuation),
                }
            )
        incomplete = _unit_complete_seek(stage, manifest, pages)
        with pytest.raises(ContractViolation):
            stage.finish(incomplete)
        assert not target.exists()
        for payload, cursor, query in (
            ([{}], stage.cursor, rues_keyset_query(contract, stage.cursor, 1)),
            ([], "wrong", rues_keyset_query(contract, stage.cursor, 1)),
            ([], stage.cursor, rues_keyset_query(contract, stage.cursor)),
        ):
            with pytest.raises(ContractViolation):
                stage.record_terminal(payload, cursor=cursor, query=query, sha256="3" * 64)
        stage.record_terminal(
            [],
            cursor=stage.cursor,
            query=rues_keyset_query(contract, stage.cursor, 1),
            sha256="3" * 64,
        )
        complete = _unit_complete_seek(stage, manifest, pages)
        for field in ("worker_identity", "traversal"):
            bad = copy.deepcopy(complete)
            bad[field] = {}
            with pytest.raises(ContractViolation):
                stage.finish(bad)
        bad = copy.deepcopy(complete)
        bad["pages"][1]["continuation"]["query_hmac_sha256"] = "f" * 64
        with pytest.raises(ContractViolation):
            stage.finish(bad)
        retained = stage.finish(complete)
        assert retained["candidate_count"] == 1
    with sqlite3.connect(target.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert [r[1] for r in db.execute("PRAGMA table_info(directory_observation)")] == [
            "source_row_id",
            "candidate_id",
            "payload",
        ]
        assert db.execute("SELECT count(*) FROM rues_seen").fetchone()[0] == 10001
        assert db.execute("SELECT count(*) FROM rues_continuation").fetchone()[0] == 3
        assert len(db.execute("SELECT key FROM rues_traversal_key").fetchone()[0]) == 32
    public = json_text(RuesDirectoryStore(target).snapshot())
    assert "protocol-test-" not in public and "cursor_key" not in public
    # Schema assertions above are unit checks, NOT an actual old-image reader proof.


def test_unit_seek_rejects_bad_query_cursor_duplicate_and_dv_without_advancing(tmp_path):
    manifest, fields = _unit_seek_config()
    with RuesStaging(tmp_path / "rues.sqlite", manifest, deadline=time.monotonic() + 30) as stage:
        page = _unit_seek_page(manifest, fields)
        query = rues_keyset_query(manifest["traversal"], None)
        for cursor, wrong in (
            ("wrong", query),
            (None, [*query, ("$offset", "0")]),
            (None, [(k, "1" if k == "$limit" else v) for k, v in query]),
        ):
            with pytest.raises(ContractViolation):
                stage.add_page(page, offset=0, sha256="1" * 64, cursor=cursor, query=wrong)
            assert stage.offset == 0 and stage.cursor is None
        bad = copy.deepcopy(page)
        bad["observations"][0]["calculated_check_digit"] = "3"
        with pytest.raises(ContractViolation):
            stage.add_page(bad, offset=0, sha256="1" * 64, query=query)
        assert stage.db.execute("SELECT count(*) FROM rues_continuation").fetchone()[0] == 0
        stage.add_page(page, offset=0, sha256="1" * 64, query=query)
        final = _unit_seek_page(manifest, fields, last=True)
        final["row_ids"] = [page["row_ids"][0]]
        with pytest.raises(sqlite3.IntegrityError):
            stage.add_page(
                final,
                offset=10000,
                sha256="2" * 64,
                cursor=stage.cursor,
                query=rues_keyset_query(manifest["traversal"], stage.cursor),
            )
        assert (
            stage.offset == 10000
            and stage.db.execute("SELECT count(*) FROM rues_seen").fetchone()[0] == 10000
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", "offset/1"),
        ("order", "nit"),
        ("comparison", ">="),
        ("resume_supported", True),
        ("page_rows", 5000),
        ("select", "*"),
        ("filter", "1=1"),
        ("cursor_hash", "sha256"),
    ],
)
def test_unit_seek_contract_rejects_changed_protocol_even_with_rehashed_envelope(field, value):
    import hashlib

    contract = _unit_seek_config()[0]["traversal"]
    contract[field] = value
    contract["contract_sha256"] = hashlib.sha256(
        json_text({k: v for k, v in contract.items() if k != "contract_sha256"}).encode()
    ).hexdigest()
    with pytest.raises(ContractViolation):
        rues_keyset_query(contract, None)


@pytest.mark.parametrize("change", ["broaden", "narrow", "drop_label"])
@pytest.mark.parametrize("cursor", [None, "protocol-test-cursor"])
def test_unit_seek_rejects_rehashed_filter_changes(change, cursor):
    import hashlib

    contract = _unit_seek_config()[0]["traversal"]
    approved = contract["filter"]
    assert hashlib.sha256(approved.encode()).hexdigest() == (
        "d1e7a37e6c61f9234ba727b04eecc3e4900bd01ee9752f36222736f1b006629a"
    )
    assert dict(rues_keyset_query(contract, None))["$where"] == approved
    contract["filter"] = {
        "broaden": f"({approved}) OR 1=1",
        "narrow": f"({approved}) AND codigo_organizacion_juridica='16'",
        "drop_label": approved.replace(
            " AND categoria_matricula='SOCIEDAD ó PERSONA JURIDICA PRINCIPAL ó ESAL'", ""
        ),
    }[change]
    contract["contract_sha256"] = hashlib.sha256(
        json_text({k: v for k, v in contract.items() if k != "contract_sha256"}).encode()
    ).hexdigest()
    with pytest.raises(ContractViolation) as error:
        rues_keyset_query(contract, cursor)
    assert error.value.to_error_detail().code == "DIRECTORY_TRAVERSAL_INVALID"
