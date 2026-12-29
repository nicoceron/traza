"""Independent resource-serving acceptance; only tiny local SQLite fixtures."""

import gzip
import hashlib
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from apps.api.tests.conftest import api_bundle as api_bundle
from ops.runtime import ontology_coverage as runtime
from tests.e2e.asgi_client import ASGIClient as TestClient

from cpdi_api import create_app
from cpdi_contracts import ContractViolation, DependencyUnavailable, canonical_json_dumps

RESPONSE_CAP = 4_000_000


def _search_text(record: Mapping[str, Any]) -> str:
    values = [
        record.get("source_identity"),
        record.get("source_system_id"),
        record.get("family"),
        record.get("resource_kind"),
        record.get("disposition"),
        record.get("title_untrusted"),
        record.get("canonical_locator"),
        *record.get("source_families", []),
        *record.get("source_claimed_kinds", []),
        *record.get("semantic_gaps", []),
        *record.get("existing_projection_ids", []),
    ]
    return " ".join(str(value).casefold() for value in values if value is not None)


def _create_matrix_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE resource_matrix (
          source_identity TEXT PRIMARY KEY,
          source_system_id TEXT NOT NULL,
          family TEXT NOT NULL,
          source_families_json TEXT NOT NULL,
          source_claimed_kinds_json TEXT NOT NULL,
          resource_kind TEXT NOT NULL,
          disposition TEXT NOT NULL,
          title_untrusted TEXT,
          canonical_locator TEXT,
          accounting_status TEXT NOT NULL CHECK (accounting_status='accounted'),
          current_inventory_present INTEGER NOT NULL CHECK (current_inventory_present IN (0,1)),
          root_access_status TEXT NOT NULL,
          access_status TEXT NOT NULL,
          root_structure_status TEXT NOT NULL,
          current_revision_verified INTEGER NOT NULL CHECK (current_revision_verified IN (0,1)),
          declared_endpoint_count INTEGER NOT NULL,
          tested_endpoint_count INTEGER NOT NULL,
          declared_endpoints_json TEXT NOT NULL,
          tested_access_json TEXT NOT NULL,
          schema_coverage_json TEXT NOT NULL,
          semantic_gaps_json TEXT NOT NULL,
          existing_projection_ids_json TEXT NOT NULL,
          usecase_mappings_json TEXT NOT NULL,
          parent_refs_json TEXT NOT NULL,
          provenance_json TEXT NOT NULL,
          next_action_json TEXT NOT NULL,
          search_text TEXT NOT NULL
        );
        CREATE INDEX resource_matrix_kind_id ON resource_matrix(resource_kind, source_identity);
        CREATE INDEX resource_matrix_access_id ON resource_matrix(access_status, source_identity);
        CREATE INDEX resource_matrix_system_id
        ON resource_matrix(source_system_id, source_identity);
        CREATE INDEX resource_matrix_family_id ON resource_matrix(family, source_identity);
        CREATE TABLE family_queue (
          family TEXT PRIMARY KEY,
          resource_count INTEGER NOT NULL,
          current_resource_count INTEGER NOT NULL,
          root_only_count INTEGER NOT NULL,
          tested_data_count INTEGER NOT NULL,
          tested_capability_count INTEGER NOT NULL,
          declared_only_count INTEGER NOT NULL,
          tested_error_count INTEGER NOT NULL,
          unknown_kind_count INTEGER NOT NULL,
          semantic_gap_resource_count INTEGER NOT NULL,
          next_action_counts_json TEXT NOT NULL
        );
        CREATE TABLE artifact_metadata (
          name TEXT PRIMARY KEY,
          sha256 TEXT NOT NULL,
          records INTEGER
        );
        """
    )


def _insert_matrix_row(connection: sqlite3.Connection, record: Mapping[str, Any]) -> None:
    connection.execute(
        """
        INSERT INTO resource_matrix VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            record["source_identity"],
            record["source_system_id"],
            record["family"],
            canonical_json_dumps(record["source_families"]),
            canonical_json_dumps(record["source_claimed_kinds"]),
            record["resource_kind"],
            record["disposition"],
            record["title_untrusted"],
            record["canonical_locator"],
            record["accounting_status"],
            int(record["current_inventory_present"]),
            record["root_access_status"],
            record["access_status"],
            record["root_structure_status"],
            int(record["current_revision_verified"]),
            record["declared_endpoint_count"],
            record["tested_endpoint_count"],
            canonical_json_dumps(record["declared_endpoints"]),
            canonical_json_dumps(record["tested_access"]),
            canonical_json_dumps(record["schema_coverage"]),
            canonical_json_dumps(record["semantic_gaps"]),
            canonical_json_dumps(record["existing_projection_ids"]),
            canonical_json_dumps(record["usecase_mappings"]),
            canonical_json_dumps(record["parent_refs"]),
            canonical_json_dumps(record["provenance"]),
            canonical_json_dumps(record["next_action"]),
            _search_text(record),
        ),
    )


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False), encoding="utf-8")


def resource(number, *, title=None, kind="dataset", status="declared_only"):
    return {
        "source_identity": f"synthetic:{number:06}",
        "source_system_id": "synthetic-source",
        "family": "synthetic",
        "source_families": ["synthetic"],
        "source_claimed_kinds": [kind],
        "resource_kind": kind,
        "disposition": "data_candidate" if kind == "dataset" else kind,
        "title_untrusted": title if title is not None else f"Synthetic resource {number}",
        "canonical_locator": f"https://example.invalid/resources/{number}",
        "accounting_status": "accounted",
        "current_inventory_present": True,
        "root_access_status": status,
        "access_status": status,
        "root_structure_status": "unbound",
        "current_revision_verified": False,
        "declared_endpoint_count": 0,
        "tested_endpoint_count": 0,
        "declared_endpoints": [],
        "tested_access": {"status": status, "endpoint_count": 0},
        "schema_coverage": {"state": "unbound"},
        "semantic_gaps": ["schema_unreviewed"],
        "existing_projection_ids": [],
        "usecase_mappings": [],
        "parent_refs": {"parents": [], "child_counts_by_relation": {}},
        "provenance": {"synthetic_fixture": True},
        "next_action": {"action": "review_schema"},
    }


class MatrixFixture:
    def __init__(self, directory, rows):
        self.data = directory / "data"
        self.root = self.data / "source-foundation"
        self.matrix = self.root / "coverage-matrix"
        self.matrix.mkdir(parents=True)
        self.index = self.matrix / "coverage-matrix.sqlite3"
        self.manifest_path = self.matrix / "manifest.json"
        with closing(sqlite3.connect(self.index)) as db, db:
            # Reuse Copernicus's actual 27-column schema and declared indexes.
            _create_matrix_schema(db)
            for row in rows:
                _insert_matrix_row(db, row)
        foundation_rows = [
            {
                "source_identity": row["source_identity"],
                "whole_resource_usable": False,
                "reviewed_nondata": False,
                "unresolved": ["schema_unreviewed"],
            }
            for row in rows
        ]
        self.resources_path = self.root / "resources.jsonl.gz"
        self.resources_path.write_bytes(
            gzip.compress(
                ("\n".join(json.dumps(row) for row in foundation_rows) + "\n").encode(), mtime=0
            )
        )
        self.foundation = {
            "available": True,
            "version": digest(self.resources_path),
            "known_resource_records": len(rows),
        }
        self.manifest = {
            "version": "coverage-matrix/1",
            "inputs": {"root_resources": {"sha256": self.foundation["version"]}},
            "artifacts": {self.index.name: {"sha256": digest(self.index), "records": None}},
            "counts": {"resource_matrix_records": len(rows), "root_resource_records": len(rows)},
            "query": {"read_only": True, "index_file": self.index.name},
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "raw_pii_retained": False,
            "semantic_auto_promoted": False,
        }
        self.save_manifest()
        self.root_manifest = {
            "version": "source-foundation/1",
            "component_manifest_sha256": {},
            "enrichment_manifest_sha256": {"coverage-matrix": digest(self.manifest_path)},
            "artifacts": {
                self.resources_path.name: {
                    "sha256": self.foundation["version"],
                    "records": len(rows),
                }
            },
            "counts": {
                "known_resource_records": len(rows),
                "whole_resource_usable": 0,
                "reviewed_nondata_resources": 0,
                "unresolved_resource_records": len(rows),
                "unresolved_reasons": {"schema_unreviewed": len(rows)},
                "first_layer_complete": False,
            },
            "semantic_auto_promoted": False,
            "raw_rows_retained": False,
            "whole_inventory_freshly_sampled": False,
            "accounting_validation": "fixture_only",
        }
        write_json(self.root / "manifest.json", self.root_manifest)
        legacy = self.data / "ontology-coverage.jsonl.gz"
        legacy.write_bytes(
            gzip.compress(
                json.dumps(
                    {
                        "source_identity": "legacy:synthetic",
                        "workflow_status": "needs_review",
                        "title_untrusted": "Synthetic legacy review",
                    }
                ).encode()
                + b"\n",
                mtime=0,
            )
        )
        mappings = self.data / "ontology-mappings.json"
        write_json(mappings, {})
        write_json(
            self.data / "ontology-coverage-manifest.json",
            {
                "artifact_sha256": digest(legacy),
                "mapping_sha256": digest(mappings),
                "records": 1,
                "workflow_statuses": {"needs_review": 1},
            },
        )

    def save_manifest(self):
        write_json(self.manifest_path, self.manifest)

    def reseal_index(self):
        self.manifest["artifacts"][self.index.name]["sha256"] = digest(self.index)
        self.save_manifest()

    def open(self, *, full=False):
        if full:
            return runtime.OntologyCoverage(self.data)
        service = runtime.OntologyCoverage.__new__(runtime.OntologyCoverage)
        service.foundation = dict(self.foundation)
        service.resource_index = service._resource_index(self.root)
        return service


@pytest.fixture
def matrix(tmp_path):
    return MatrixFixture(
        tmp_path,
        [
            resource(
                3,
                title="Quoted x' OR 1=1 -- and 100%_literal",
                kind="distribution",
                status="tested_data",
            ),
            resource(1, title="Straße resource", kind="dataset", status="declared_only"),
            resource(2, title="Synthetic service", kind="service", status="tested_capability"),
        ],
    )


def page(service, **parameters):
    return service.resources(
        **{
            "query": "",
            "kind": "all",
            "access_status": "all",
            "offset": 0,
            "limit": 25,
            **parameters,
        }
    )


def test_semantic_contracts_attach_only_by_exact_source_identity(matrix):
    service = matrix.open()
    rule = {"mapping_id": "synthetic-rule", "source_identity": "synthetic:000001"}
    service.source_semantics = [rule]
    rows = page(service)["items"]
    assert [r["source_identity"] for r in rows if r["source_semantic_contracts"]] == [
        "synthetic:000001"
    ]
    assert rows[0]["source_semantic_contracts"] == [rule]
    assert all(r["existing_projection_ids"] == [] for r in rows)


def assert_index_invalid(action):
    with pytest.raises(ContractViolation) as caught:
        action()
    assert caught.value.to_error_detail().code == "SOURCE_RESOURCE_INDEX_INVALID"


def test_real_current_schema_readonly_sql_paging_and_stable_order(matrix, monkeypatch):
    service = matrix.open()
    assert not hasattr(service, "rows")
    version = digest(matrix.index)
    statements, uris = [], []
    connect = sqlite3.connect

    def recorded_connect(database, **kwargs):
        uris.append((database, kwargs))
        db = connect(database, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(runtime.sqlite3, "connect", recorded_connect)
    first = page(service, limit=2)
    second = page(service, offset=first["next_offset"], limit=2)
    assert [row["source_identity"] for row in first["items"] + second["items"]] == [
        "synthetic:000001",
        "synthetic:000002",
        "synthetic:000003",
    ]
    assert first["total"] == second["total"] == 3
    assert first["next_offset"] == 2 and second["next_offset"] is None
    assert first["version"] == second["version"] == version
    assert not first["semantic_approval_from_accounting"]
    assert first["items"][0]["current_inventory_present"] is True
    assert first["items"][0]["current_revision_verified"] is False
    assert all(
        not key.endswith("_json") and key != "search_text" for row in first["items"] for key in row
    )
    assert first["filters"] == {
        "kinds": ["dataset", "distribution", "service"],
        "access_statuses": ["declared_only", "tested_capability", "tested_data"],
    }
    assert all("mode=ro" in uri and "immutable=1" in uri and kwargs["uri"] for uri, kwargs in uris)
    selects = [sql for sql in statements if "SELECT * FROM resource_matrix" in sql]
    assert len(selects) == 2 and all("LIMIT 2 OFFSET" in sql for sql in selects)
    with closing(connect(service.resource_index["uri"], uri=True)) as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM resource_matrix")
        plan = db.execute("EXPLAIN QUERY PLAN " + selects[0]).fetchall()
        assert any("USING INDEX" in row[3] for row in plan)
    assert digest(matrix.index) == version
    assert not list(matrix.matrix.glob("*-wal")) and not list(matrix.matrix.glob("*-journal"))


@pytest.mark.parametrize(
    "query,ids",
    [
        ("x' OR 1=1 --", ["synthetic:000003"]),
        ("%_literal", ["synthetic:000003"]),
        ("' UNION SELECT * FROM resource_matrix --", []),
        ("'; DROP TABLE resource_matrix; --", []),
        ("SYNTHETIC SERVICE", ["synthetic:000002"]),
        ("Straße", ["synthetic:000001"]),
    ],
)
def test_query_is_literal_casefolded_substring_not_sql_or_like(matrix, query, ids):
    result = page(matrix.open(), query=query)
    assert [row["source_identity"] for row in result["items"]] == ids
    assert result["total"] == len(ids)
    with closing(sqlite3.connect(matrix.index)) as db:
        assert db.execute("SELECT count(*) FROM resource_matrix").fetchone()[0] == 3


def test_exact_kind_and_access_filters_combine_without_changing_denominator(matrix):
    service = matrix.open()
    result = page(service, kind="distribution", access_status="tested_data")
    assert result["total"] == 1 and result["items"][0]["source_identity"] == "synthetic:000003"
    assert not page(service, kind="distribution", access_status="declared_only")["items"]
    for field in ("kind", "access_status"):
        with pytest.raises(ContractViolation) as caught:
            page(service, **{field: "' OR 1=1 --"})
        assert caught.value.to_error_detail().code == "ONTOLOGY_QUERY_INVALID"
    assert page(service)["total"] == 3


def test_exact_filter_uses_declared_lookup_index(matrix, monkeypatch):
    service = matrix.open()
    statements = []
    connect = sqlite3.connect

    def traced(database, **kwargs):
        db = connect(database, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(runtime.sqlite3, "connect", traced)
    page(service, kind="distribution")
    select = next(sql for sql in statements if "SELECT * FROM resource_matrix" in sql)
    with closing(connect(service.resource_index["uri"], uri=True)) as db:
        plan = db.execute("EXPLAIN QUERY PLAN " + select).fetchall()
    assert any("SEARCH" in row[3] and "resource_matrix_kind_id" in row[3] for row in plan), plan


@pytest.mark.parametrize("offset", [100_000, 100_001, 999_999, 1_000_000])
def test_offsets_above_legacy_100k_limit_are_valid_without_large_fixture(matrix, offset):
    result = page(matrix.open(), offset=offset)
    assert result["items"] == [] and result["total"] == 3 and result["next_offset"] is None


@pytest.mark.parametrize(
    "parameters",
    [
        {"offset": -1},
        {"offset": 1_000_001},
        {"limit": 0},
        {"limit": 101},
        {"query": "x" * 161},
    ],
)
def test_invalid_paging_bounds_fail_before_sql(matrix, monkeypatch, parameters):
    service = matrix.open()

    def no_sql(*args, **kwargs):
        raise AssertionError("Invalid input reached SQLite")

    monkeypatch.setattr(runtime.sqlite3, "connect", no_sql)
    with pytest.raises(ContractViolation) as caught:
        page(service, **parameters)
    assert caught.value.to_error_detail().code == "ONTOLOGY_QUERY_INVALID"


@pytest.mark.parametrize(
    "field",
    [
        "raw_rows_retained",
        "raw_values_retained",
        "raw_pii_retained",
        "semantic_auto_promoted",
    ],
)
@pytest.mark.parametrize("value", [True, 0, None, "false"])
def test_manifest_privacy_and_promotion_flags_must_be_explicit_false(matrix, field, value):
    matrix.manifest[field] = value
    matrix.save_manifest()
    assert_index_invalid(matrix.open)


@pytest.mark.parametrize(
    "tamper", ["hash", "root_revision", "count", "version", "multiple_indexes", "escape"]
)
def test_index_manifest_hash_revision_count_and_paths_are_verified(matrix, tamper):
    if tamper == "hash":
        matrix.manifest["artifacts"][matrix.index.name]["sha256"] = "0" * 64
    elif tamper == "root_revision":
        matrix.manifest["inputs"]["root_resources"]["sha256"] = "0" * 64
    elif tamper == "count":
        matrix.foundation["known_resource_records"] += 1
    elif tamper == "version":
        matrix.manifest["version"] = "coverage-matrix/unreviewed"
    elif tamper == "multiple_indexes":
        matrix.manifest["artifacts"]["another.sqlite3"] = {"sha256": "0" * 64}
    else:
        matrix.manifest["artifacts"] = {"../escape.sqlite3": {"sha256": "0" * 64}}
    matrix.save_manifest()
    assert_index_invalid(matrix.open)


def test_index_tampered_after_verification_cannot_be_served_under_old_hash(matrix):
    service = matrix.open()
    with closing(sqlite3.connect(matrix.index)) as db, db:
        db.execute(
            "UPDATE resource_matrix SET title_untrusted='TAMPERED' WHERE source_identity=?",
            ("synthetic:000001",),
        )
    assert digest(matrix.index) != service.resource_index["version"]
    assert_index_invalid(lambda: page(service))


def test_empty_missing_index_is_explicit_unavailable(tmp_path):
    service = runtime.OntologyCoverage.__new__(runtime.OntologyCoverage)
    service.resource_index = service._resource_index(tmp_path)
    assert service.resource_index is None
    with pytest.raises(DependencyUnavailable) as caught:
        page(service)
    assert caught.value.to_error_detail().code == "SOURCE_RESOURCE_INDEX_UNAVAILABLE"


def test_constructor_never_loads_full_graph_or_jsonl_resource_index(matrix, monkeypatch):
    opened = []
    original_open = Path.open
    allowed = {
        "ontology-coverage-manifest.json",
        "ontology-coverage.jsonl.gz",
        "ontology-mappings.json",
        "manifest.json",
        "resources.jsonl.gz",
        "coverage-matrix.sqlite3",
    }

    def bounded_open(path, *args, **kwargs):
        opened.append(path.name)
        assert path.name in allowed, f"Unexpected full graph/resource artifact read: {path.name}"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", bounded_open)
    result = page(matrix.open(full=True), limit=1)
    assert len(result["items"]) == 1 and result["total"] == 3
    assert "coverage-matrix.sqlite3" in opened
    assert not any("field" in name or "graph" in name for name in opened)


def test_page_does_not_decode_unrequested_records(matrix):
    with closing(sqlite3.connect(matrix.index)) as db, db:
        db.execute(
            "UPDATE resource_matrix SET next_action_json='INVALID JSON' WHERE source_identity=?",
            ("synthetic:000003",),
        )
    matrix.reseal_index()
    service = matrix.open()
    assert len(page(service, limit=1)["items"]) == 1
    assert_index_invalid(lambda: page(service, offset=2, limit=1))


def test_response_byte_cap_paginates_by_actual_returned_items(tmp_path):
    matrix = MatrixFixture(
        tmp_path, [resource(1, title="x" * 2_100_000), resource(2, title="y" * 2_100_000)]
    )
    service = matrix.open()
    first = page(service, limit=100)
    assert len(first["items"]) == 1 and first["next_offset"] == 1 and first["total"] == 2
    second = page(service, offset=first["next_offset"], limit=100)
    assert len(second["items"]) == 1 and second["next_offset"] is None
    assert [first["items"][0]["source_identity"], second["items"][0]["source_identity"]] == [
        "synthetic:000001",
        "synthetic:000002",
    ]
    assert len(json.dumps(first, ensure_ascii=False).encode()) <= RESPONSE_CAP


def test_single_oversize_resource_fails_closed(tmp_path):
    matrix = MatrixFixture(tmp_path, [resource(1, title="x" * RESPONSE_CAP)])
    assert_index_invalid(lambda: page(matrix.open()))


def test_response_cap_includes_wire_envelope_and_filters(api_bundle, tmp_path):
    row = resource(1, title="")
    row["title_untrusted"] = "x" * (
        RESPONSE_CAP - len(json.dumps(row, ensure_ascii=False).encode()) - 1
    )
    matrix = MatrixFixture(tmp_path, [row])
    client = TestClient(
        create_app(
            api_bundle.settings, replace(api_bundle.services, ontology_coverage=matrix.open())
        )
    )
    response = client.get("/v1/ontology/resources", headers=api_bundle.auth)
    assert len(response.content) <= RESPONSE_CAP
    assert (
        response.status_code == 200
        or response.json()["error"]["code"] == "SOURCE_RESOURCE_INDEX_INVALID"
    )


def test_api_auth_closed_query_and_typed_paging_validation(api_bundle, matrix):
    client = TestClient(
        create_app(
            api_bundle.settings, replace(api_bundle.services, ontology_coverage=matrix.open())
        )
    )
    route = "/v1/ontology/resources"
    assert client.get(route).status_code == 401
    assert (
        client.get(
            route, headers=api_bundle.auth, params={"arbitrary_url": "https://example.invalid"}
        ).status_code
        == 400
    )
    for parameters in (
        {"limit": 101},
        {"offset": 1_000_001},
        {"query": "x" * 161},
        {"limit": "bad"},
    ):
        response = client.get(route, headers=api_bundle.auth, params=parameters)
        assert response.status_code == 422
    high = client.get(route, headers=api_bundle.auth, params={"offset": 100_001})
    assert high.status_code == 200 and high.json()["items"] == []
    literal = client.get(route, headers=api_bundle.auth, params={"query": "x' OR 1=1 --"})
    assert literal.status_code == 200 and literal.json()["total"] == 1
    disabled = TestClient(api_bundle.public).get(route, headers=api_bundle.auth)
    assert disabled.status_code == 503
    assert disabled.json()["error"]["code"] == "ONTOLOGY_COVERAGE_DISABLED"
