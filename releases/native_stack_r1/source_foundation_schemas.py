"""Stream supplemental field declarations into shared schemas, not data copies.

Equal schema definitions share storage only. They never imply equal datasets,
records, business entities, meanings or approved joins. Sample profiles remain
in the hash-pinned supplemental artifact; this index does not copy sample values.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, rows, write_rows


def build_schemas(output: Path, component: Path, manifest: dict, resource_ids: set) -> dict:
    filename = "supplemental-fields.jsonl.gz"
    if filename not in manifest["artifacts"]:
        raise ValueError("FOUNDATION_SUPPLEMENTAL_SCHEMA_ARTIFACT_MISSING")
    counts, families = Counter(), Counter()
    with tempfile.TemporaryDirectory(prefix="schema-index-", dir=output) as temporary:
        connection = sqlite3.connect(Path(temporary) / "index.sqlite")
        connection.execute("PRAGMA cache_size=-8192")
        connection.execute("CREATE TABLE schemas (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        connection.execute("CREATE TABLE bindings (id TEXT PRIMARY KEY)")

        def bindings():
            for record in rows(component / filename):
                identity = record["source_identity"]
                if identity not in resource_ids:
                    raise ValueError("FOUNDATION_SUPPLEMENTAL_FIELD_OWNER_MISSING")
                binding_id = record["field_binding_id"]
                try:
                    connection.execute("INSERT INTO bindings VALUES (?)", (binding_id,))
                except sqlite3.IntegrityError:
                    raise ValueError("FOUNDATION_DUPLICATE_SUPPLEMENTAL_SCHEMA_BINDING") from None
                definitions = []
                for field in record["fields"]:
                    key = field.get("source_field_key")
                    if key is not None and type(key) not in (str, int):
                        raise ValueError("FOUNDATION_SUPPLEMENTAL_FIELD_KEY_MISSING")
                    if key is None or key == "":
                        if type(field.get("position")) is not int or field["position"] < 0:
                            raise ValueError("FOUNDATION_ANONYMOUS_FIELD_POSITION_MISSING")
                        # A observed blank header is still a source field. Its
                        # position/scope remains explicit; no invented API key.
                        counts["anonymous_field_declaration_occurrences"] += 1
                    definitions.append(
                        {k: v for k, v in field.items() if k != "observed_sample_profile"}
                    )
                # Position and source binding distinguish repeated headers/sheets.
                # Never flatten the same column name across two workbook sheets.
                definition = {"fields": definitions, "binding_kind": record["binding_kind"]}
                schema_id = canonical_json_hash(definition)
                payload = json.dumps(definition, ensure_ascii=False, sort_keys=True)
                connection.execute(
                    "INSERT OR IGNORE INTO schemas VALUES (?, ?)", (schema_id, payload)
                )
                counts["schema_binding_receipts"] += 1
                counts["nonempty_schema_bindings"] += bool(definitions)
                counts["field_declaration_occurrences"] += len(definitions)
                families[record["source_family"]] += len(definitions)
                yield {
                    "schema_binding_id": binding_id,
                    "source_identity": identity,
                    "schema_sha256": schema_id,
                    "source_binding": record["source_binding"],
                    "field_declaration_count": len(definitions),
                    "schema_status": record["schema_status"],
                    "sample_rows_considered": record["sample_rows_considered"],
                    "binding_evidence_sha256": canonical_json_hash(record),
                    "evidence_ref": {
                        "artifact": f"supplemental/{filename}",
                        "field_binding_id": binding_id,
                    },
                    "source_family": record["source_family"],
                    "review_required": True,
                    "auto_usable": False,
                    "equal_schema_is_equal_data": False,
                }

        try:
            write_rows(output / "resource-schema-bindings.jsonl.gz", bindings())

            def schemas():
                for schema_id, payload in connection.execute("SELECT * FROM schemas ORDER BY id"):
                    definition = json.loads(payload)
                    counts["distinct_schema_definitions"] += 1
                    counts["fields_in_distinct_schema_definitions"] += len(definition["fields"])
                    yield {
                        "schema_sha256": schema_id,
                        **definition,
                        "semantic_approval": False,
                        "raw_rows_retained": False,
                    }

            write_rows(output / "source-schemas.jsonl.gz", schemas())
        finally:
            connection.close()
    return {
        "counts": dict(counts),
        "field_declaration_occurrences_by_family": dict(families),
        "artifacts": {
            name: artifact_record(output / name)
            for name in ("resource-schema-bindings.jsonl.gz", "source-schemas.jsonl.gz")
        },
    }
