import gzip
import json
import sqlite3

import pytest
from releases.native_stack_r1.source_foundation_coverage_matrix import (
    MAX_QUERY_LIMIT,
    MAX_QUERY_OFFSET,
    _create_matrix_schema,
    _independent_output_check,
    _insert_matrix_row,
    _write_jsonl_gzip,
    classify_disposition,
    query_resource_index,
)


def _record(identity: str, *, kind: str = "dataset", access_status: str = "declared_only"):
    return {
        "schema_version": "coverage-matrix-resource/1",
        "source_identity": identity,
        "source_system_id": "fixture-source",
        "family": "fixture-family",
        "source_families": ["fixture-family"],
        "source_claimed_kinds": [kind],
        "resource_kind": kind,
        "disposition": classify_disposition(kind),
        "title_untrusted": "Fixture title",
        "canonical_locator": None,
        "accounting_status": "accounted",
        "current_inventory_present": access_status == "tested_data",
        "root_access_status": "not_verified_in_this_batch",
        "access_status": access_status,
        "root_structure_status": "not_bound",
        "current_revision_verified": False,
        "declared_endpoint_count": 0,
        "tested_endpoint_count": 0,
        "declared_endpoints": [],
        "tested_access": {"outcome": "not_attempted", "endpoints": []},
        "schema_coverage": {"declared_field_count": 0},
        "semantic_gaps": [],
        "existing_projection_ids": [],
        "usecase_mappings": [],
        "parent_refs": {"parents": [], "child_counts_by_relation": {}},
        "provenance": {"input_artifact_names": ["fixture.jsonl.gz"]},
        "next_action": {"action": "bounded_capability_probe"},
    }


def _make_index(path, records):
    connection = sqlite3.connect(path)
    try:
        _create_matrix_schema(connection)
        for record in records:
            _insert_matrix_row(connection, record)
        connection.commit()
    finally:
        connection.close()


def test_query_contract_is_deterministic_and_bounded(tmp_path):
    database = tmp_path / "coverage-matrix.sqlite3"
    records = [
        _record("fixture:03", kind="service", access_status="tested_capability"),
        _record("fixture:01", kind="dataset", access_status="declared_only"),
        _record("fixture:02", kind="dataset", access_status="tested_data"),
    ]
    records[1]["title_untrusted"] = "Bogotá metadata"
    _make_index(database, records)

    page = query_resource_index(database, limit=2)
    assert [item["source_identity"] for item in page["items"]] == [
        "fixture:01",
        "fixture:02",
    ]
    assert page["total"] == 3
    assert page["has_more"] is True
    assert page["items"][0]["schema_version"] == "coverage-matrix-resource/1"
    assert page["items"][0]["accounting_status"] == "accounted"

    filtered = query_resource_index(database, query="BOGOTÁ", kind="dataset")
    assert [item["source_identity"] for item in filtered["items"]] == ["fixture:01"]
    assert query_resource_index(database, access_status="tested_capability")["total"] == 1

    with pytest.raises(ValueError, match="LIMIT_EXCEEDS_100"):
        query_resource_index(database, limit=MAX_QUERY_LIMIT + 1)
    with pytest.raises(ValueError, match="OFFSET_EXCEEDS_1000000"):
        query_resource_index(database, offset=MAX_QUERY_OFFSET + 1)


def test_independent_jsonl_and_sqlite_counts_and_identities(tmp_path):
    database = tmp_path / "coverage-matrix.sqlite3"
    records_path = tmp_path / "resource-records.jsonl.gz"
    records = [_record("fixture:01"), _record("fixture:02", access_status="tested_data")]
    _make_index(database, records)
    _write_jsonl_gzip(records_path, records)

    receipt = _independent_output_check(
        database,
        records_path,
        expected_rows=2,
        expected_current_rows=1,
    )
    assert receipt == {
        "sqlite_rows": 2,
        "sqlite_distinct_source_identities": 2,
        "resource_records_jsonl": 2,
        "resource_records_current": 1,
        "strict_source_identity_order": True,
        "sqlite_jsonl_identity_join": True,
    }

    # The check must detect a JSONL row that is not the SQLite row at the same
    # deterministic position, instead of trusting a separate insertion count.
    with gzip.open(records_path, "wt", encoding="utf-8", newline="\n") as stream:
        for record in reversed(records):
            stream.write(json.dumps(record) + "\n")
    with pytest.raises(ValueError, match="OUTPUT_IDENTITY_MISMATCH"):
        _independent_output_check(
            database,
            records_path,
            expected_rows=2,
            expected_current_rows=1,
        )


def test_unknown_kind_remains_in_unknown_disposition():
    assert classify_disposition("unknown") == "unknown"
    assert classify_disposition("future_unrecognized_kind") == "unknown"


def test_unbound_verified_access_is_not_silently_accepted():
    from releases.native_stack_r1.source_foundation_coverage_matrix import _tested_access

    with pytest.raises(ValueError, match="TESTED_ACCESS_RECEIPT_MISSING"):
        _tested_access(
            {"access_status": "verified_data"}, identity="unbound:source", geospatial={}, socrata={}
        )


@pytest.mark.parametrize("extra_evidence", [False, True])
def test_graph_count_tracks_hash_bound_revision_and_rejects_wrong_receipt(tmp_path, extra_evidence):
    from releases.native_stack_r1.source_foundation_coverage_matrix import _validate_graph

    graph = tmp_path / "graph.jsonl.gz"
    check = tmp_path / "check.json"
    records = [
        {
            "record_type": "node",
            "node_id": "resource",
            "source_identity": "fixture:01",
            "types": ["http://www.w3.org/ns/dcat#Resource"],
        }
    ]
    if extra_evidence:
        records += [
            {"record_type": "node", "node_id": "evidence", "types": []},
            {"record_type": "edge", "edge_id": "edge", "from": "resource", "to": "evidence"},
        ]
    _write_jsonl_gzip(graph, records)
    receipt = {
        "status": "pass",
        "input_sha256": {"graph": "fixture-pinned-hash"},
        "counts": {
            "nodes_verified": 2 if extra_evidence else 1,
            "edges_verified": int(extra_evidence),
        },
    }

    def validate(payload):
        check.write_text(json.dumps(payload))
        with sqlite3.connect(":memory:") as db:
            db.executescript(
                "CREATE TABLE root_resources(source_identity TEXT PRIMARY KEY);"
                "INSERT INTO root_resources VALUES('fixture:01');"
                "CREATE TABLE graph_nodes(node_id TEXT PRIMARY KEY,is_resource INT);"
                "CREATE TABLE graph_edges(edge_id TEXT PRIMARY KEY,from_node TEXT,to_node TEXT);"
            )
            return _validate_graph(
                db,
                graph_path=graph,
                graph_check_path=check,
                input_hashes={"graph": "fixture-pinned-hash"},
            )

    assert validate(receipt)["status"] == "pass"
    receipt["counts"]["nodes_verified"] += 1
    with pytest.raises(ValueError, match="GRAPH_NODE_COUNT"):
        validate(receipt)
    receipt["input_sha256"]["graph"] = "different-revision"
    with pytest.raises(ValueError, match="GRAPH_INPUT_HASH_MISMATCH"):
        validate(receipt)
