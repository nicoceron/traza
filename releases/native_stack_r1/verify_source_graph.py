"""Independently check a built source graph and shared-schema referential integrity."""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_acceptance import digest, rows


def verify(root: Path) -> dict:
    counts = Counter()
    resource_ids = {r["source_identity"] for r in rows(root / "resources.jsonl.gz")}
    with tempfile.TemporaryDirectory(prefix="graph-verify-") as temporary:
        connection = sqlite3.connect(Path(temporary) / "references.sqlite")
        connection.execute("PRAGMA cache_size=-8192")
        connection.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY)")
        connection.execute("CREATE TABLE edges (id TEXT PRIMARY KEY, src TEXT, dst TEXT)")
        connection.execute("CREATE TABLE schemas (id TEXT PRIMARY KEY, fields INTEGER)")
        try:
            for schema in rows(root / "source-schemas.jsonl.gz"):
                sha = canonical_json_hash(
                    {"fields": schema["fields"], "binding_kind": schema["binding_kind"]}
                )
                if sha != schema["schema_sha256"]:
                    raise ValueError("GRAPH_SCHEMA_CONTENT_HASH_MISMATCH")
                connection.execute(
                    "INSERT INTO schemas VALUES (?, ?)", (sha, len(schema["fields"]))
                )
                counts["distinct_schemas_verified"] += 1
            binding_ids = set()
            for binding in rows(root / "resource-schema-bindings.jsonl.gz"):
                found = connection.execute(
                    "SELECT fields FROM schemas WHERE id = ?", (binding["schema_sha256"],)
                ).fetchone()
                if found is None or found[0] != binding["field_declaration_count"]:
                    raise ValueError("GRAPH_SCHEMA_BINDING_INVALID")
                if binding["source_identity"] not in resource_ids:
                    raise ValueError("GRAPH_SCHEMA_OWNER_ABSENT")
                if binding["schema_binding_id"] in binding_ids:
                    raise ValueError("GRAPH_SCHEMA_BINDING_DUPLICATE")
                binding_ids.add(binding["schema_binding_id"])
                if (
                    binding["auto_usable"] is not False
                    or binding["equal_schema_is_equal_data"] is not False
                ):
                    raise ValueError("GRAPH_SCHEMA_UNSAFE_PROMOTION")
                counts["schema_bindings_verified"] += 1
            for record in rows(root / "source-provenance-graph.jsonl.gz"):
                if record["record_type"] == "node":
                    connection.execute("INSERT INTO nodes VALUES (?)", (record["node_id"],))
                    counts["nodes_verified"] += 1
                elif record["record_type"] == "edge":
                    if (
                        record["auto_entity_merge"] is not False
                        or record["assertion_status"]
                        != "source_provenance_not_business_relationship"
                    ):
                        raise ValueError("GRAPH_UNSAFE_RELATIONSHIP_PROMOTION")
                    if "sameAs" in record["predicate"]:
                        raise ValueError("GRAPH_UNREVIEWED_IDENTITY_MERGE")
                    connection.execute(
                        "INSERT INTO edges VALUES (?, ?, ?)",
                        (record["edge_id"], record["from"], record["to"]),
                    )
                    counts["edges_verified"] += 1
                else:
                    raise ValueError("GRAPH_RECORD_KIND_INVALID")
            absent = connection.execute(
                "SELECT COUNT(*) FROM edges e LEFT JOIN nodes s ON s.id=e.src "
                "LEFT JOIN nodes t ON t.id=e.dst WHERE s.id IS NULL OR t.id IS NULL"
            ).fetchone()[0]
            if absent:
                raise ValueError("GRAPH_DANGLING_ENDPOINT")
        except sqlite3.IntegrityError:
            raise ValueError("GRAPH_DUPLICATE_IDENTITY") from None
        finally:
            connection.close()
    return {
        "status": "pass",
        "counts": dict(counts),
        "input_sha256": {
            name: digest(root / name)
            for name in (
                "resources.jsonl.gz",
                "source-schemas.jsonl.gz",
                "resource-schema-bindings.jsonl.gz",
                "source-provenance-graph.jsonl.gz",
            )
        },
        "semantic_approval": False,
        "raw_rows_retained": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.root)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
