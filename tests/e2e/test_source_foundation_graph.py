import pytest
from releases.native_stack_r1.source_foundation_graph import DCAT, graph_records, node_id


def resource(identity):
    return {
        "source_identity": identity,
        "catalog_record_sha256": "a" * 64,
        "locator_sha256": ["b" * 64],
    }


def test_same_locator_does_not_merge_resources_or_assert_business_edges():
    records = list(graph_records([resource("a"), resource("b")], []))
    resources = [r for r in records if DCAT + "Resource" in r.get("types", [])]
    assert len(resources) == 2
    assert node_id("source-resource", "a") != node_id("source-resource", "b")
    edges = [r for r in records if r["record_type"] == "edge"]
    assert all(not r["auto_entity_merge"] for r in edges)
    assert all("sameAs" not in r["predicate"] for r in edges)
    assert all(DCAT + "Dataset" not in r.get("types", []) for r in records)


def test_graph_ids_survive_reordering_and_source_revision_changes():
    left = list(graph_records([resource("a"), resource("b")], []))
    right = list(graph_records([resource("b"), resource("a")], []))

    def key(record):
        return record.get("node_id", record.get("edge_id"))

    assert sorted(left, key=key) == sorted(right, key=key)
    changed = list(graph_records([resource("a") | {"catalog_record_sha256": "c" * 64}], []))
    assert any(r.get("node_id") == node_id("source-resource", "a") for r in changed)


def test_exact_field_binding_and_owner_validation():
    field = {
        "source_identity": "a",
        "source_field_key_sha256": "d" * 64,
        "binding_evidence_sha256": "e" * 64,
    }
    records = list(graph_records([resource("a")], [field]))
    node_ids = {r["node_id"] for r in records if r["record_type"] == "node"}
    assert all(
        r["from"] in node_ids and r["to"] in node_ids for r in records if r["record_type"] == "edge"
    )
    with pytest.raises(ValueError, match="OWNER_MISSING"):
        list(graph_records([], [field]))
    with pytest.raises(ValueError, match="DUPLICATE_FIELD"):
        list(graph_records([resource("a")], [field, field]))
    with pytest.raises(ValueError, match="DUPLICATE_RESOURCE"):
        list(graph_records([resource("a"), resource("a")], []))


def test_schema_sharing_and_source_links_preserve_distinct_owners():
    bindings = [
        {
            "source_identity": owner,
            "schema_binding_id": owner,
            "schema_sha256": "a" * 64,
            "binding_evidence_sha256": "e" * 64,
        }
        for owner in ("a", "b")
    ]
    relation = {
        "from_source_identity": "a",
        "to_source_identity": "b",
        "relation_type": "SOURCE_LOCATOR_OF",
    }
    records = list(
        graph_records(
            [resource("a"), resource("b")], [], schema_bindings=bindings, relations=[relation]
        )
    )
    nodes = {r["node_id"] for r in records if r["record_type"] == "node"}
    edges = [r for r in records if r["record_type"] == "edge"]
    assert all(r["from"] in nodes and r["to"] in nodes for r in edges)
    assert all(r["auto_entity_merge"] is False for r in edges)
    assert len([r for r in edges if r["predicate"].endswith("declaresSchema")]) == 2
    with pytest.raises(ValueError, match="SCHEMA_OWNER_MISSING"):
        list(graph_records([], [], schema_bindings=bindings))
    with pytest.raises(ValueError, match="RELATION_ENDPOINT_MISSING"):
        list(graph_records([resource("a")], [], relations=[relation]))
