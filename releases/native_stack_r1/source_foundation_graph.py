"""Small provenance graph projection; not a business-entity/identity graph.

Vocabulary references: W3C DCAT 3 and PROV-O. Unknown catalog resources are not
asserted to be datasets; equal locators do not produce owl:sameAs or a merge.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, write_rows

DCAT = "http://www.w3.org/ns/dcat#"
PROV = "http://www.w3.org/ns/prov#"
FOAF = "http://xmlns.com/foaf/0.1/"
CPDI = "urn:cpdi:source-foundation:"


def node_id(kind: str, identity: object) -> str:
    return f"urn:cpdi:{kind}:{canonical_json_hash(identity)}"


def graph_records(
    resources: Iterable[Mapping], fields: Iterable[Mapping], *, schema_bindings=(), relations=()
):
    """Project exact field ownership and revision provenance, never business joins.

    Resources require source_identity and catalog_record_sha256. Optional locator
    hashes were sanitized by inventory builders; do not emit source URL literals.
    Fields require source_identity and source_field_key_sha256. Observed profile
    row hashes can be linked separately without retaining any sample values.
    """
    seen_resources, emitted_nodes, emitted_edges = set(), {}, set()

    def node(kind, identity, types, **properties):
        nid = node_id(kind, identity)
        value = {"record_type": "node", "node_id": nid, "types": types, **properties}
        if nid in emitted_nodes:
            if emitted_nodes[nid] != value:
                raise ValueError("FOUNDATION_GRAPH_NODE_CONFLICT")
            return nid, []
        emitted_nodes[nid] = value
        return nid, [value]

    def edge(source, predicate, target, evidence):
        identity = [source, predicate, target, evidence]
        eid = node_id("source-edge", identity)
        if eid in emitted_edges:
            return []
        emitted_edges.add(eid)
        return [
            {
                "record_type": "edge",
                "edge_id": eid,
                "from": source,
                "predicate": predicate,
                "to": target,
                "evidence_sha256": evidence,
                "assertion_status": "source_provenance_not_business_relationship",
                "auto_entity_merge": False,
            }
        ]

    for resource in resources:
        identity = resource["source_identity"]
        if identity in seen_resources:
            raise ValueError("FOUNDATION_GRAPH_DUPLICATE_RESOURCE")
        seen_resources.add(identity)
        source, emitted = node(
            "source-resource", identity, [DCAT + "Resource"], source_identity=identity
        )
        yield from emitted
        catalog_hash = resource["catalog_record_sha256"]
        record, emitted = node(
            "source-record", [identity, catalog_hash], [DCAT + "CatalogRecord", PROV + "Entity"]
        )
        yield from emitted
        yield from edge(record, FOAF + "primaryTopic", source, catalog_hash)
        artifact, emitted = node("evidence", catalog_hash, [PROV + "Entity"], sha256=catalog_hash)
        yield from emitted
        yield from edge(record, PROV + "wasDerivedFrom", artifact, catalog_hash)
        for locator_hash in sorted(set(resource.get("locator_sha256", []))):
            locator, emitted = node("locator", locator_hash, [CPDI + "SourceLocator"])
            yield from emitted
            yield from edge(record, CPDI + "declaresLocator", locator, catalog_hash)
    seen_fields = set()
    for field in fields:
        identity, key_hash = field["source_identity"], field["source_field_key_sha256"]
        if identity not in seen_resources:
            raise ValueError("FOUNDATION_GRAPH_FIELD_OWNER_MISSING")
        field_identity = [identity, key_hash]
        if (identity, key_hash) in seen_fields:
            raise ValueError("FOUNDATION_GRAPH_DUPLICATE_FIELD")
        seen_fields.add((identity, key_hash))
        fid, emitted = node("source-field", field_identity, [CPDI + "SourceField"])
        yield from emitted
        evidence_hash = field["binding_evidence_sha256"]
        evidence, emitted = node("evidence", evidence_hash, [PROV + "Entity"], sha256=evidence_hash)
        yield from emitted
        yield from edge(fid, PROV + "wasDerivedFrom", evidence, evidence_hash)
        yield from edge(
            node_id("source-resource", identity), CPDI + "declaresField", fid, evidence_hash
        )
    seen_bindings = set()
    for binding in schema_bindings:
        identity = binding["source_identity"]
        if identity not in seen_resources:
            raise ValueError("FOUNDATION_GRAPH_SCHEMA_OWNER_MISSING")
        if binding["schema_binding_id"] in seen_bindings:
            raise ValueError("FOUNDATION_GRAPH_DUPLICATE_SCHEMA_BINDING")
        seen_bindings.add(binding["schema_binding_id"])
        schema, emitted = node("source-schema", binding["schema_sha256"], [CPDI + "DeclaredSchema"])
        yield from emitted
        bind, emitted = node(
            "schema-binding", binding["schema_binding_id"], [CPDI + "SchemaBinding"]
        )
        yield from emitted
        sha = binding["binding_evidence_sha256"]
        yield from edge(node_id("source-resource", identity), CPDI + "hasSchemaBinding", bind, sha)
        yield from edge(bind, CPDI + "declaresSchema", schema, sha)
    for relation in relations:
        source, target = relation["from_source_identity"], relation["to_source_identity"]
        if source not in seen_resources or target not in seen_resources:
            raise ValueError("FOUNDATION_GRAPH_RELATION_ENDPOINT_MISSING")
        # Store the source claim using a local vocabulary, not owl:sameAs or a
        # business relationship. A source locator need not be a data download.
        yield from edge(
            node_id("source-resource", source),
            CPDI + "sourceClaim/" + relation["relation_type"],
            node_id("source-resource", target),
            canonical_json_hash(relation),
        )


def build_graph(
    output: Path,
    resources: Iterable[Mapping],
    fields: Iterable[Mapping],
    *,
    schema_bindings=(),
    relations=(),
) -> dict:
    target = output / "source-provenance-graph.jsonl.gz"
    write_rows(
        target,
        graph_records(resources, fields, schema_bindings=schema_bindings, relations=relations),
    )
    return {target.name: artifact_record(target)}
