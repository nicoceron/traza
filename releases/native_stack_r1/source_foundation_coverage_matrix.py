"""Build the evidence-bound source coverage matrix for the native stack.

This sidecar deliberately consumes the published source-foundation artifacts as
files, rather than importing the root builder or its manifest.  The output is a
small queryable SQLite index plus streaming JSONL views.  It is metadata-only:
source rows, raw values, credentials and the full provenance graph are never
copied into the published index.

The matrix is an accounting and capability projection, not semantic approval.
Unknown source kinds remain ``unknown`` and metadata/service capability checks
are never promoted to data access.  Existing executable projections are copied
only when the exact source identity, projection id and source field keys bind to
the reviewed mapping contract.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from releases.native_stack_r1.source_foundation_terminal_index import terminal_index_views

VERSION = "coverage-matrix/1"
EXPECTED_ROOT_RECORDS = 121_711
EXPECTED_CURRENT_RECORDS = 22_120
MAX_QUERY_LIMIT = 100
MAX_QUERY_OFFSET = 1_000_000

ACCESS_STATUSES = (
    "tested_data",
    "tested_capability",
    "tested_error",
    "declared_only",
    "not_attempted",
    "unknown",
)
DISPOSITIONS = (
    "data_candidate",
    "distribution",
    "archive_member",
    "locator",
    "document",
    "service",
    "layer",
    "metadata",
    "resource",
    "unknown",
)

_JSON_COLUMN_QUERIES = {
    (
        "root_resources",
        "supplemental_schema_summary_json",
    ): ("SELECT supplemental_schema_summary_json FROM root_resources WHERE source_identity=?"),
}
_GROUPED_RESOURCE_MATRIX_QUERIES = {
    "access_status": (
        "SELECT access_status,count(*) FROM resource_matrix "
        "GROUP BY access_status ORDER BY access_status"
    ),
    "root_access_status": (
        "SELECT root_access_status,count(*) FROM resource_matrix "
        "GROUP BY root_access_status ORDER BY root_access_status"
    ),
    "resource_kind": (
        "SELECT resource_kind,count(*) FROM resource_matrix "
        "GROUP BY resource_kind ORDER BY resource_kind"
    ),
    "disposition": (
        "SELECT disposition,count(*) FROM resource_matrix GROUP BY disposition ORDER BY disposition"
    ),
    "source_system_id": (
        "SELECT source_system_id,count(*) FROM resource_matrix "
        "GROUP BY source_system_id ORDER BY source_system_id"
    ),
    "family": ("SELECT family,count(*) FROM resource_matrix GROUP BY family ORDER BY family"),
}


class CoverageMatrixError(ValueError):
    """Raised when an input cannot be reconciled without a silent drop."""


def canonical_json_dumps(value: Any) -> str:
    """Use the same canonical JSON bytes as the repository contracts."""

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_json_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json_dumps(value).encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    return canonical_json_dumps(value)


def _as_list(value: Any, *, field: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise CoverageMatrixError(f"{field}_NOT_LIST")
    return value


def _as_string_list(value: Any, *, field: str) -> list[str]:
    values = _as_list(value, field=field)
    if any(not isinstance(item, str) or not item for item in values):
        raise CoverageMatrixError(f"{field}_INVALID_STRING")
    if len(set(values)) != len(values):
        raise CoverageMatrixError(f"{field}_DUPLICATE")
    return values


def _bool_int(value: Any, *, field: str, default: bool = False) -> int:
    if value is None:
        value = default
    if not isinstance(value, bool):
        raise CoverageMatrixError(f"{field}_NOT_BOOLEAN")
    return int(value)


def _safe_int(value: Any, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CoverageMatrixError(f"{field}_NOT_NONNEGATIVE_INTEGER")
    return value


def _require_string(value: Any, *, field: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value):
        raise CoverageMatrixError(f"{field}_INVALID_STRING")
    return value


def iter_jsonl_gzip(path: Path) -> Iterator[dict[str, Any]]:
    """Read a framed JSONL gzip artifact without loading it into RAM."""

    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.endswith("\n"):
                raise CoverageMatrixError(f"FRAMING:{path}:{line_number}")
            if not line.strip():
                raise CoverageMatrixError(f"BLANK_RECORD:{path}:{line_number}")
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise CoverageMatrixError(f"JSON_INVALID:{path}:{line_number}") from exc
            if not isinstance(value, dict):
                raise CoverageMatrixError(f"RECORD_NOT_OBJECT:{path}:{line_number}")
            yield value


def iter_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CoverageMatrixError(f"JSON_INVALID:{path}") from exc
    if not isinstance(value, dict):
        raise CoverageMatrixError(f"JSON_NOT_OBJECT:{path}")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_path(path: Path, repo_root: Path) -> str:
    try:
        return path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _artifact(path: Path, repo_root: Path, records: int | None) -> dict[str, Any]:
    return {
        "path": _relative_path(path, repo_root),
        "sha256": sha256_file(path),
        "records": records,
    }


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _source_id_from_current_registry(record: Mapping[str, Any], *, socrata: bool) -> str:
    source_system_id = _require_string(record.get("source_system_id"), field="source_system_id")
    external_id = _require_string(record.get("external_id"), field="external_id")
    if socrata:
        return f"www.datos.gov.co:{external_id}"
    return f"{source_system_id}:{external_id}"


def _resource_kind(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "unknown"
    return value


def classify_disposition(resource_kind: str) -> str:
    """Classify the record shape conservatively, without semantic promotion."""

    if resource_kind == "unknown":
        return "unknown"
    if resource_kind in {"locator", "federated_href", "filter"}:
        return "locator"
    if resource_kind in {"nada_member"}:
        return "archive_member"
    if resource_kind in {
        "distribution",
        "nada_file",
        "Bulk file",
        "Checksum file",
        "Manifest file",
        "REST API template",
        "Index API template",
        "compressed_delimited_database",
        "historical_pdf_table",
        "html_table",
    }:
        return "distribution"
    if resource_kind in {
        "arcgis_service",
        "geonetwork_service",
        "geoservice_wfs",
        "geoservice_wms",
        "geoservice_wmts",
        "CKAN API",
        "REST API",
        "Catalog API",
        "FDSN event API",
        "OData API",
        "SPARQL API",
        "STAC API",
        "Query API",
        "rest_catalog",
        "cenu_openapi",
    }:
        return "service"
    if resource_kind in {"arcgis_child_layer"}:
        return "layer"
    if resource_kind in {
        "document",
        "pdf",
        "technical_document",
        "html_document",
        "web_page",
        "documentation",
    }:
        return "document"
    if resource_kind in {
        "resource",
        "dataset",
        "geonetwork_dataset",
        "nada_study",
        "sdmx_dataflow",
        "cenu_static_dataset",
        "population_certificate_dataset",
        "powerbi_public_dataset",
        "powerbi_table",
        "cdge_catalog_item",
        "statistical_operation_metadata",
    }:
        return "data_candidate"
    if resource_kind in {
        "canonical_workbook_row",
        "workbook",
        "sdmx_catalog",
        "sdmx_structure",
        "cenu_module_variable",
        "cenu_module_geography",
        "cenu_module_universes",
        "cenu_department_counts",
        "powerbi_embedded_report",
        "powerbi_embedded_visual",
        "powerbi_model",
        "population_certificate_catalog",
        "technical_library_catalog",
        "geonetwork_feature",
        "geonetwork_model",
        "geonetwork_Maps and graphics",
        "public_source_seed",
    }:
        return "metadata"
    return "unknown"


def _family(source_families: Sequence[str], source_system_id: str) -> str:
    values = sorted(set(source_families))
    return values[0] if values else source_system_id


def _input_paths(data_root: Path) -> dict[str, Path]:
    root = data_root / "source-foundation"
    return {
        "root_resources": root / "resources.jsonl.gz",
        "root_schemas": root / "source-schemas.jsonl.gz",
        "root_schema_bindings": root / "resource-schema-bindings.jsonl.gz",
        "root_field_ownership": root / "field-ownership.jsonl.gz",
        "root_graph": root / "source-provenance-graph.jsonl.gz",
        "root_graph_check": root / "independent-graph-check.json",
        "root_relations": root / "supplemental" / "relation-ledger.jsonl.gz",
        "socrata_registry": data_root / "socrata-public-metadata-registry.jsonl.gz",
        "external_registry": data_root / "external-metadata-registry.jsonl.gz",
        "ontology_mappings": data_root / "ontology-mappings.json",
        **(
            {
                "terminal_recovery": root / "terminal-recovery/recovery-evidence.json",
                "terminal_manifest": root / "terminal-recovery/manifest.json",
            }
            if (root / "terminal-recovery").exists()
            else {}
        ),
        "semantic_candidates": root / "socrata" / "source-semantic-candidate-refs.jsonl.gz",
        "join_refs": root / "socrata" / "source-observed-join-refs.jsonl.gz",
        "geospatial_receipts": root / "geospatial" / "validation-receipts.jsonl.gz",
        "geospatial_errors": root / "geospatial" / "validation-errors.jsonl.gz",
        "geospatial_receipts_untimed": root / "geospatial" / "validation-receipts-untimed.jsonl.gz",
        "geospatial_errors_untimed": root / "geospatial" / "validation-errors-untimed.jsonl.gz",
    }


def _assert_files(paths: Mapping[str, Path]) -> None:
    missing = [f"{name}:{path}" for name, path in paths.items() if not path.exists()]
    if missing:
        raise CoverageMatrixError("INPUT_MISSING:" + ",".join(missing))


def _create_staging_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA journal_mode=DELETE;
        PRAGMA synchronous=NORMAL;
        PRAGMA temp_store=FILE;
        PRAGMA cache_size=-32768;

        CREATE TABLE root_resources (
          source_identity TEXT PRIMARY KEY,
          source_system_id TEXT NOT NULL,
          resource_kind TEXT NOT NULL,
          title_untrusted TEXT,
          current_inventory_present INTEGER NOT NULL,
          accounting_status TEXT NOT NULL,
          catalog_record_sha256 TEXT,
          access_status TEXT NOT NULL,
          structure_status TEXT NOT NULL,
          current_revision_verified INTEGER NOT NULL,
          source_revision_sha256 TEXT,
          source_revision_observed_at TEXT,
          source_revision_recheck_by TEXT,
          whole_resource_usable INTEGER NOT NULL,
          source_families_json TEXT NOT NULL,
          source_claimed_kinds_json TEXT NOT NULL,
          field_keys_json TEXT NOT NULL,
          locator_sha256_json TEXT NOT NULL,
          verified_evidence_sha256_json TEXT NOT NULL,
          evidence_refs_json TEXT NOT NULL,
          unresolved_json TEXT NOT NULL,
          existing_projection_ids_json TEXT NOT NULL,
          supplemental_schema_summary_json TEXT NOT NULL,
          historical_blocker_codes_json TEXT NOT NULL,
          runtime_recheck_required INTEGER NOT NULL
        );
        CREATE TABLE root_fields (
          source_identity TEXT NOT NULL,
          field_key TEXT NOT NULL,
          PRIMARY KEY (source_identity, field_key)
        );
        CREATE TABLE current_registry (
          source_identity TEXT PRIMARY KEY,
          registry_path TEXT NOT NULL,
          registry_record_sha256 TEXT NOT NULL,
          source_system_id TEXT NOT NULL,
          external_id TEXT NOT NULL,
          resource_kind TEXT NOT NULL,
          canonical_url TEXT,
          title_untrusted TEXT,
          metadata_summary_json TEXT NOT NULL
        );
        CREATE TABLE field_ownership (
          source_identity TEXT NOT NULL,
          field_key TEXT NOT NULL,
          source_field_key_sha256 TEXT NOT NULL,
          evidence_kind TEXT NOT NULL,
          observed_type TEXT,
          sample_rows_observed INTEGER NOT NULL,
          PRIMARY KEY (source_identity, field_key)
        );
        CREATE TABLE schemas (
          schema_sha256 TEXT PRIMARY KEY,
          field_count INTEGER NOT NULL,
          nonanonymous_field_count INTEGER NOT NULL,
          schema_status TEXT NOT NULL,
          semantic_approval INTEGER NOT NULL
        );
        CREATE TABLE schema_bindings (
          schema_binding_id TEXT PRIMARY KEY,
          source_identity TEXT NOT NULL,
          schema_sha256 TEXT NOT NULL,
          source_family TEXT,
          schema_status TEXT NOT NULL,
          field_declaration_count INTEGER NOT NULL,
          sample_rows_considered INTEGER NOT NULL
        );
        CREATE TABLE semantic_stats (
          source_identity TEXT PRIMARY KEY,
          candidate_count INTEGER NOT NULL,
          linked_field_count INTEGER NOT NULL,
          dataset_scoped_count INTEGER NOT NULL,
          orphan_count INTEGER NOT NULL,
          current_field_count INTEGER NOT NULL
        );
        CREATE TABLE join_stats (
          source_identity TEXT PRIMARY KEY,
          candidate_count INTEGER NOT NULL,
          linked_field_count INTEGER NOT NULL,
          orphan_count INTEGER NOT NULL,
          review_required_count INTEGER NOT NULL,
          auto_usable_count INTEGER NOT NULL
        );
        CREATE TABLE relations (
          relation_id TEXT PRIMARY KEY,
          relation_type TEXT NOT NULL,
          from_source_identity TEXT NOT NULL,
          to_source_identity TEXT NOT NULL
        );
        CREATE TABLE tested_endpoints (
          source_identity TEXT NOT NULL,
          endpoint_url TEXT NOT NULL,
          endpoint_kind TEXT NOT NULL,
          outcome TEXT NOT NULL,
          receipt_id TEXT,
          response_sha256 TEXT,
          observed_at TEXT,
          receipt_scope TEXT NOT NULL,
          error_code TEXT,
          PRIMARY KEY (source_identity, endpoint_url, endpoint_kind, receipt_scope)
        );
        CREATE TABLE socrata_test_evidence (
          source_identity TEXT PRIMARY KEY,
          artifact TEXT NOT NULL,
          record_sha256 TEXT NOT NULL,
          access_status TEXT NOT NULL,
          current_revision_verified INTEGER NOT NULL,
          response_identity_verified INTEGER NOT NULL
        );
        CREATE TABLE mapping_contracts (
          mapping_id TEXT PRIMARY KEY,
          source_identity TEXT NOT NULL,
          mapping_json TEXT NOT NULL,
          contract_sha256 TEXT NOT NULL,
          bound_field_count INTEGER NOT NULL
        );
        CREATE TABLE family_membership (
          family TEXT NOT NULL,
          source_identity TEXT NOT NULL,
          PRIMARY KEY (family, source_identity)
        );
        CREATE TABLE graph_nodes (
          node_id TEXT PRIMARY KEY,
          is_resource INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE graph_edges (
          edge_id TEXT PRIMARY KEY,
          from_node TEXT NOT NULL,
          to_node TEXT NOT NULL
        );
        """
    )


def _load_root_resources(
    connection: sqlite3.Connection,
    path: Path,
    *,
    expected_records: int | None,
) -> int:
    count = 0
    insert = connection.cursor()
    for record in iter_jsonl_gzip(path):
        count += 1
        identity = _require_string(record.get("source_identity"), field="source_identity")
        source_system_id = _require_string(record.get("source_system_id"), field="source_system_id")
        source_families = _as_string_list(
            record.get("source_families", []), field="source_families"
        )
        source_claimed_kinds = _as_string_list(
            record.get("source_claimed_kinds", []), field="source_claimed_kinds"
        )
        field_keys = _as_string_list(record.get("field_keys", []), field="field_keys")
        locator_sha256 = _as_string_list(record.get("locator_sha256", []), field="locator_sha256")
        evidence_sha256 = _as_string_list(
            record.get("verified_evidence_sha256", []), field="verified_evidence_sha256"
        )
        evidence_refs = _as_list(record.get("evidence_refs", []), field="evidence_refs")
        if any(not isinstance(item, dict) for item in evidence_refs):
            raise CoverageMatrixError("evidence_refs_INVALID_OBJECT")
        unresolved = _as_string_list(record.get("unresolved", []), field="unresolved")
        projection_ids = _as_string_list(
            record.get("existing_projection_ids", []), field="existing_projection_ids"
        )
        historical_blockers = _as_string_list(
            record.get("historical_blocker_codes", []), field="historical_blocker_codes"
        )
        current = _bool_int(
            record.get("current_inventory_present"), field="current_inventory_present"
        )
        accounting = _require_string(record.get("accounting_status"), field="accounting_status")
        if accounting != "accounted":
            raise CoverageMatrixError(f"ROOT_NOT_ACCOUNTED:{identity}")
        resource_kind = _resource_kind(record.get("resource_kind"))
        try:
            insert.execute(
                """
                INSERT INTO root_resources VALUES
                (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    identity,
                    source_system_id,
                    resource_kind,
                    record.get("title_untrusted"),
                    current,
                    accounting,
                    record.get("catalog_record_sha256"),
                    _require_string(
                        record.get("access_status"), field="access_status", allow_empty=False
                    ),
                    _require_string(
                        record.get("structure_status"), field="structure_status", allow_empty=False
                    ),
                    _bool_int(
                        record.get("current_revision_verified"),
                        field="current_revision_verified",
                    ),
                    record.get("source_revision_sha256"),
                    record.get("source_revision_observed_at"),
                    record.get("source_revision_recheck_by"),
                    _bool_int(record.get("whole_resource_usable"), field="whole_resource_usable"),
                    _json(source_families),
                    _json(source_claimed_kinds),
                    _json(field_keys),
                    _json(locator_sha256),
                    _json(evidence_sha256),
                    _json(evidence_refs),
                    _json(unresolved),
                    _json(projection_ids),
                    _json(record.get("supplemental_schema_summary") or {}),
                    _json(historical_blockers),
                    _bool_int(
                        record.get("runtime_recheck_required"), field="runtime_recheck_required"
                    ),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CoverageMatrixError(f"ROOT_DUPLICATE_IDENTITY:{identity}") from exc
        insert.executemany(
            "INSERT INTO root_fields(source_identity, field_key) VALUES (?,?)",
            [(identity, key) for key in field_keys],
        )
    connection.commit()
    if expected_records is not None and count != expected_records:
        raise CoverageMatrixError(f"ROOT_RECORD_COUNT:{count}!={expected_records}")
    if count == 0:
        raise CoverageMatrixError("ROOT_RECORDS_EMPTY")
    return count


def _metadata_summary(source_metadata: Any) -> dict[str, Any]:
    if not isinstance(source_metadata, dict):
        return {}
    allowed = (
        "metadata_status",
        "metadata_observed_at",
        "metadata_response_sha256",
        "count_status",
        "countability",
        "count_observed_at",
        "count_response_sha256",
        "exact_count",
        "trust_status",
        "raw_rows_retained",
        "raw_pii_retained",
    )
    return {key: source_metadata[key] for key in allowed if key in source_metadata}


def _load_current_registry(
    connection: sqlite3.Connection,
    path: Path,
    *,
    repo_root: Path,
    socrata: bool,
) -> int:
    count = 0
    insert = connection.cursor()
    registry_path = _relative_path(path, repo_root)
    for record in iter_jsonl_gzip(path):
        count += 1
        identity = _source_id_from_current_registry(record, socrata=socrata)
        source_system_id = _require_string(record.get("source_system_id"), field="source_system_id")
        external_id = _require_string(record.get("external_id"), field="external_id")
        canonical_url = record.get("canonical_url")
        if canonical_url is not None and not isinstance(canonical_url, str):
            raise CoverageMatrixError(f"CANONICAL_URL_INVALID:{identity}")
        try:
            insert.execute(
                "INSERT INTO current_registry VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    identity,
                    registry_path,
                    canonical_json_hash(record),
                    source_system_id,
                    external_id,
                    _resource_kind(record.get("resource_kind")),
                    canonical_url,
                    record.get("title_untrusted"),
                    _json(_metadata_summary(record.get("source_metadata"))),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CoverageMatrixError(f"CURRENT_REGISTRY_DUPLICATE_IDENTITY:{identity}") from exc
    connection.commit()
    return count


def _validate_current_join(
    connection: sqlite3.Connection,
    *,
    expected_current_records: int | None,
) -> dict[str, int]:
    current_count = connection.execute("SELECT count(*) FROM current_registry").fetchone()[0]
    root_current_count = connection.execute(
        "SELECT count(*) FROM root_resources WHERE current_inventory_present=1"
    ).fetchone()[0]
    if expected_current_records is not None and current_count != expected_current_records:
        raise CoverageMatrixError(
            f"CURRENT_REGISTRY_COUNT:{current_count}!={expected_current_records}"
        )
    if current_count != root_current_count:
        raise CoverageMatrixError(
            f"CURRENT_ROOT_COUNT_MISMATCH:{current_count}!={root_current_count}"
        )
    missing_root = connection.execute(
        """
        SELECT count(*) FROM current_registry c
        LEFT JOIN root_resources r ON r.source_identity=c.source_identity
        WHERE r.source_identity IS NULL OR r.current_inventory_present=0
        """
    ).fetchone()[0]
    missing_registry = connection.execute(
        """
        SELECT count(*) FROM root_resources r
        LEFT JOIN current_registry c ON c.source_identity=r.source_identity
        WHERE r.current_inventory_present=1 AND c.source_identity IS NULL
        """
    ).fetchone()[0]
    if missing_root or missing_registry:
        raise CoverageMatrixError(
            f"CURRENT_IDENTITY_JOIN_FAILED:registry_not_root={missing_root}:root_not_registry={missing_registry}"
        )
    hash_mismatch = connection.execute(
        """
        SELECT count(*)
        FROM root_resources r JOIN current_registry c USING(source_identity)
        WHERE r.current_inventory_present=1
          AND r.catalog_record_sha256 IS NOT NULL
          AND r.catalog_record_sha256 != c.registry_record_sha256
        """
    ).fetchone()[0]
    if hash_mismatch:
        raise CoverageMatrixError(f"CURRENT_CATALOG_HASH_MISMATCH:{hash_mismatch}")
    return {
        "registry_records": current_count,
        "root_current_records": root_current_count,
        "registry_not_in_root": missing_root,
        "root_current_not_in_registry": missing_registry,
        "catalog_hash_mismatches": hash_mismatch,
    }


def _load_field_ownership(connection: sqlite3.Connection, path: Path) -> dict[str, Any]:
    count = 0
    evidence_counts: collections.Counter[str] = collections.Counter()
    insert = connection.cursor()
    for record in iter_jsonl_gzip(path):
        count += 1
        identity = _require_string(record.get("source_identity"), field="field.source_identity")
        field_key = _require_string(record.get("source_field_key"), field="source_field_key")
        source_hash = _require_string(
            record.get("source_field_key_sha256"), field="source_field_key_sha256"
        )
        if hashlib.sha256(field_key.encode("utf-8")).hexdigest() != source_hash:
            raise CoverageMatrixError(f"FIELD_KEY_HASH_MISMATCH:{identity}:{field_key}")
        if (
            connection.execute(
                "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
            ).fetchone()
            is None
        ):
            raise CoverageMatrixError(f"FIELD_OWNER_RESOURCE_MISSING:{identity}")
        if (
            connection.execute(
                "SELECT 1 FROM root_fields WHERE source_identity=? AND field_key=?",
                (identity, field_key),
            ).fetchone()
            is None
        ):
            raise CoverageMatrixError(f"FIELD_OWNER_KEY_MISSING:{identity}:{field_key}")
        evidence_kind = _require_string(record.get("evidence_kind"), field="evidence_kind")
        evidence_counts[evidence_kind] += 1
        try:
            insert.execute(
                "INSERT INTO field_ownership VALUES (?,?,?,?,?,?)",
                (
                    identity,
                    field_key,
                    source_hash,
                    evidence_kind,
                    record.get("observed_type"),
                    _safe_int(record.get("sample_rows_observed"), field="sample_rows_observed"),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CoverageMatrixError(f"FIELD_OWNER_DUPLICATE:{identity}:{field_key}") from exc
    connection.commit()
    missing_owners = connection.execute(
        """
        SELECT count(*) FROM root_fields f
        LEFT JOIN field_ownership o
          ON o.source_identity=f.source_identity AND o.field_key=f.field_key
        WHERE o.source_identity IS NULL
        """
    ).fetchone()[0]
    unexpected_owners = connection.execute(
        """
        SELECT count(*) FROM field_ownership o
        LEFT JOIN root_fields f
          ON f.source_identity=o.source_identity AND f.field_key=o.field_key
        WHERE f.source_identity IS NULL
        """
    ).fetchone()[0]
    if missing_owners or unexpected_owners:
        raise CoverageMatrixError(
            f"FIELD_COVERAGE_FAILED:missing={missing_owners}:unexpected={unexpected_owners}"
        )
    return {
        "records": count,
        "root_declared_fields": connection.execute("SELECT count(*) FROM root_fields").fetchone()[
            0
        ],
        "missing_owners": missing_owners,
        "unexpected_owners": unexpected_owners,
        "evidence_kind_counts": dict(sorted(evidence_counts.items())),
    }


def _load_schemas(connection: sqlite3.Connection, path: Path) -> int:
    count = 0
    insert = connection.cursor()
    for record in iter_jsonl_gzip(path):
        count += 1
        schema_hash = _require_string(record.get("schema_sha256"), field="schema_sha256")
        fields = _as_list(record.get("fields", []), field="schema.fields")
        keys: list[str] = []
        for field in fields:
            if not isinstance(field, dict):
                raise CoverageMatrixError(f"SCHEMA_FIELD_NOT_OBJECT:{schema_hash}")
            key = field.get("source_field_key")
            if key is not None:
                if not isinstance(key, str):
                    raise CoverageMatrixError(
                        f"schema.source_field_key_INVALID_STRING:{schema_hash}"
                    )
                # The source schema contract permits an explicit anonymous
                # field declaration.  It contributes to field_count but has
                # no field-key referential check or searchable identity.
                if key:
                    keys.append(key)
        if len(keys) != len(set(keys)):
            raise CoverageMatrixError(f"SCHEMA_DUPLICATE_FIELD:{schema_hash}")
        try:
            insert.execute(
                "INSERT INTO schemas VALUES (?,?,?,?,?)",
                (
                    schema_hash,
                    len(fields),
                    len(keys),
                    _resource_kind(record.get("schema_status")),
                    _bool_int(record.get("semantic_approval"), field="schema.semantic_approval"),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CoverageMatrixError(f"SCHEMA_DUPLICATE:{schema_hash}") from exc
    connection.commit()
    return count


def _load_schema_bindings(connection: sqlite3.Connection, path: Path) -> int:
    count = 0
    insert = connection.cursor()
    for record in iter_jsonl_gzip(path):
        count += 1
        binding_id = _require_string(record.get("schema_binding_id"), field="schema_binding_id")
        identity = _require_string(record.get("source_identity"), field="binding.source_identity")
        schema_hash = _require_string(record.get("schema_sha256"), field="binding.schema_sha256")
        if (
            connection.execute(
                "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
            ).fetchone()
            is None
        ):
            raise CoverageMatrixError(f"SCHEMA_BINDING_RESOURCE_MISSING:{identity}")
        if (
            connection.execute(
                "SELECT 1 FROM schemas WHERE schema_sha256=?", (schema_hash,)
            ).fetchone()
            is None
        ):
            raise CoverageMatrixError(f"SCHEMA_BINDING_SCHEMA_MISSING:{schema_hash}")
        try:
            insert.execute(
                "INSERT INTO schema_bindings VALUES (?,?,?,?,?,?,?)",
                (
                    binding_id,
                    identity,
                    schema_hash,
                    record.get("source_family"),
                    _resource_kind(record.get("schema_status")),
                    _safe_int(
                        record.get("field_declaration_count"), field="field_declaration_count"
                    ),
                    _safe_int(record.get("sample_rows_considered"), field="sample_rows_considered"),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise CoverageMatrixError(f"SCHEMA_BINDING_DUPLICATE:{binding_id}") from exc
    connection.commit()
    return count


def _load_semantic_candidates(connection: sqlite3.Connection, path: Path) -> int:
    stats: dict[str, list[int]] = {}
    count = 0
    for record in iter_jsonl_gzip(path):
        count += 1
        identity = _require_string(record.get("source_identity"), field="candidate.source_identity")
        if (
            connection.execute(
                "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
            ).fetchone()
            is None
        ):
            raise CoverageMatrixError(f"CANDIDATE_RESOURCE_MISSING:{identity}")
        values = stats.setdefault(identity, [0, 0, 0, 0, 0])
        values[0] += 1
        scope = record.get("candidate_scope")
        if scope == "field":
            values[1] += 1
            key = record.get("api_field_name")
            current = record.get("current_field_present") is True
            if current:
                if (
                    not isinstance(key, str)
                    or connection.execute(
                        "SELECT 1 FROM root_fields WHERE source_identity=? AND field_key=?",
                        (identity, key),
                    ).fetchone()
                    is None
                ):
                    raise CoverageMatrixError(f"CANDIDATE_FIELD_MISSING:{identity}:{key}")
                values[4] += 1
        elif scope == "dataset":
            values[2] += 1
        elif scope is not None:
            raise CoverageMatrixError(f"CANDIDATE_SCOPE_UNKNOWN:{scope}")
        if record.get("orphan_evidence") is True:
            values[3] += 1
    connection.executemany(
        "INSERT INTO semantic_stats VALUES (?,?,?,?,?,?)",
        [(identity, *values) for identity, values in stats.items()],
    )
    connection.commit()
    return count


def _load_join_refs(connection: sqlite3.Connection, path: Path) -> int:
    stats: dict[str, list[int]] = {}
    count = 0
    for record in iter_jsonl_gzip(path):
        count += 1
        identity = _require_string(record.get("source_identity"), field="join.source_identity")
        if (
            connection.execute(
                "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
            ).fetchone()
            is None
        ):
            raise CoverageMatrixError(f"JOIN_RESOURCE_MISSING:{identity}")
        values = stats.setdefault(identity, [0, 0, 0, 0, 0])
        values[0] += 1
        key = record.get("api_field_name")
        current = record.get("current_field_present") is True
        if current:
            if (
                not isinstance(key, str)
                or connection.execute(
                    "SELECT 1 FROM root_fields WHERE source_identity=? AND field_key=?",
                    (identity, key),
                ).fetchone()
                is None
            ):
                raise CoverageMatrixError(f"JOIN_FIELD_MISSING:{identity}:{key}")
            values[1] += 1
        if record.get("orphan_evidence") is True:
            values[2] += 1
        if record.get("review_required") is True:
            values[3] += 1
        if record.get("auto_usable") is True:
            values[4] += 1
    connection.executemany(
        "INSERT INTO join_stats VALUES (?,?,?,?,?,?)",
        [(identity, *values) for identity, values in stats.items()],
    )
    connection.commit()
    return count


ALLOWED_RELATIONS = {"DISTRIBUTION_OF", "LAYER_OF", "SOURCE_LOCATOR_OF", "REFERENCES"}


def _load_relations(connection: sqlite3.Connection, path: Path) -> dict[str, int]:
    counts: collections.Counter[str] = collections.Counter()
    insert = connection.cursor()
    for record in iter_jsonl_gzip(path):
        relation_id = _require_string(record.get("relation_id"), field="relation_id")
        relation_type = _require_string(record.get("relation_type"), field="relation_type")
        if relation_type not in ALLOWED_RELATIONS:
            raise CoverageMatrixError(f"RELATION_TYPE_UNKNOWN:{relation_type}")
        from_id = _require_string(record.get("from_source_identity"), field="from_source_identity")
        to_id = _require_string(record.get("to_source_identity"), field="to_source_identity")
        for identity in (from_id, to_id):
            if (
                connection.execute(
                    "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
                ).fetchone()
                is None
            ):
                raise CoverageMatrixError(f"RELATION_ENDPOINT_MISSING:{relation_id}:{identity}")
        try:
            insert.execute(
                "INSERT INTO relations VALUES (?,?,?,?)",
                (relation_id, relation_type, from_id, to_id),
            )
        except sqlite3.IntegrityError as exc:
            raise CoverageMatrixError(f"RELATION_DUPLICATE:{relation_id}") from exc
        counts[relation_type] += 1
    connection.commit()
    mismatches = connection.execute(
        """
        SELECT count(*)
        FROM relations r JOIN root_resources child ON child.source_identity=r.to_source_identity
        WHERE (r.relation_type IN ('DISTRIBUTION_OF','SOURCE_LOCATOR_OF')
               AND ((r.relation_type='SOURCE_LOCATOR_OF' AND child.resource_kind!='locator')
                    OR (r.relation_type='DISTRIBUTION_OF' AND child.resource_kind!='distribution')))
           OR (r.relation_type='LAYER_OF' AND child.resource_kind!='arcgis_child_layer')
        """
    ).fetchone()[0]
    if mismatches:
        raise CoverageMatrixError(f"RELATION_CHILD_KIND_MISMATCH:{mismatches}")
    return dict(sorted(counts.items()))


def _load_geospatial_receipts(
    connection: sqlite3.Connection,
    paths: Sequence[tuple[Path, str]],
) -> dict[str, int]:
    counts: collections.Counter[str] = collections.Counter()
    insert = connection.cursor()
    for path, receipt_scope in paths:
        for record in iter_jsonl_gzip(path):
            identity = _require_string(
                record.get("source_identity"), field="receipt.source_identity"
            )
            endpoint_url = record.get("url")
            if not isinstance(endpoint_url, str) or not endpoint_url:
                raise CoverageMatrixError(f"RECEIPT_URL_MISSING:{identity}")
            kind = _require_string(record.get("kind"), field="receipt.kind")
            status = record.get("status")
            error_code = record.get("error_code")
            success = status in {"validated_metadata", "complete"}
            outcome = "success" if success else "error"
            if (
                connection.execute(
                    "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
                ).fetchone()
                is None
            ):
                raise CoverageMatrixError(f"RECEIPT_RESOURCE_MISSING:{identity}")
            try:
                insert.execute(
                    """
                    INSERT INTO tested_endpoints
                    VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(source_identity, endpoint_url, endpoint_kind, receipt_scope)
                    DO UPDATE SET
                      receipt_id=excluded.receipt_id,
                      response_sha256=excluded.response_sha256,
                      observed_at=excluded.observed_at,
                      error_code=excluded.error_code
                    """,
                    (
                        identity,
                        endpoint_url,
                        kind,
                        outcome,
                        record.get("receipt_id"),
                        record.get("response_sha256"),
                        record.get("retrieved_at") or record.get("ended_at"),
                        receipt_scope,
                        error_code,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise CoverageMatrixError(f"RECEIPT_DUPLICATE:{identity}:{endpoint_url}") from exc
            counts[f"{receipt_scope}:{path.name}"] += 1
            counts[f"{receipt_scope}:{outcome}"] += 1
    connection.commit()
    return dict(sorted(counts.items()))


def _validate_graph(
    connection: sqlite3.Connection,
    *,
    graph_path: Path,
    graph_check_path: Path,
    input_hashes: Mapping[str, str],
) -> dict[str, Any]:
    receipt = iter_json(graph_check_path)
    if receipt.get("status") != "pass":
        raise CoverageMatrixError("GRAPH_RECEIPT_NOT_PASS")
    expected_inputs = receipt.get("input_sha256")
    if not isinstance(expected_inputs, dict):
        raise CoverageMatrixError("GRAPH_RECEIPT_INPUTS_MISSING")
    for name, expected in expected_inputs.items():
        actual = input_hashes.get(name)
        if actual != expected:
            raise CoverageMatrixError(f"GRAPH_INPUT_HASH_MISMATCH:{name}")

    node_count = edge_count = resource_node_count = 0
    node_insert = connection.cursor()
    edge_insert = connection.cursor()
    for record in iter_jsonl_gzip(graph_path):
        record_type = record.get("record_type")
        if record_type == "node":
            node_id = _require_string(record.get("node_id"), field="graph.node_id")
            types = _as_string_list(record.get("types", []), field="graph.types")
            is_resource = int("http://www.w3.org/ns/dcat#Resource" in types)
            try:
                node_insert.execute(
                    "INSERT INTO graph_nodes(node_id,is_resource) VALUES (?,?)",
                    (node_id, is_resource),
                )
            except sqlite3.IntegrityError as exc:
                raise CoverageMatrixError(f"GRAPH_DUPLICATE_NODE:{node_id}") from exc
            if is_resource:
                resource_node_count += 1
                identity = record.get("source_identity")
                if (
                    not isinstance(identity, str)
                    or connection.execute(
                        "SELECT 1 FROM root_resources WHERE source_identity=?", (identity,)
                    ).fetchone()
                    is None
                ):
                    raise CoverageMatrixError(f"GRAPH_RESOURCE_IDENTITY_MISSING:{identity}")
            node_count += 1
        elif record_type == "edge":
            edge_id = _require_string(record.get("edge_id"), field="graph.edge_id")
            from_node = _require_string(record.get("from"), field="graph.from")
            to_node = _require_string(record.get("to"), field="graph.to")
            try:
                edge_insert.execute(
                    "INSERT INTO graph_edges VALUES (?,?,?)", (edge_id, from_node, to_node)
                )
            except sqlite3.IntegrityError as exc:
                raise CoverageMatrixError(f"GRAPH_DUPLICATE_EDGE:{edge_id}") from exc
            edge_count += 1
        else:
            raise CoverageMatrixError(f"GRAPH_RECORD_TYPE_UNKNOWN:{record_type}")
    connection.commit()
    dangling = connection.execute(
        """
        SELECT count(*) FROM graph_edges e
        LEFT JOIN graph_nodes f ON f.node_id=e.from_node
        LEFT JOIN graph_nodes t ON t.node_id=e.to_node
        WHERE f.node_id IS NULL OR t.node_id IS NULL
        """
    ).fetchone()[0]
    if dangling:
        raise CoverageMatrixError(f"GRAPH_DANGLING_EDGES:{dangling}")
    expected_counts = receipt.get("counts", {})
    if any(
        type(expected_counts.get(key)) is not int or expected_counts[key] < 0
        for key in ("nodes_verified", "edges_verified")
    ):
        raise CoverageMatrixError("GRAPH_RECEIPT_COUNTS_INVALID")
    if node_count != expected_counts.get("nodes_verified"):
        raise CoverageMatrixError(
            f"GRAPH_NODE_COUNT:{node_count}!={expected_counts.get('nodes_verified')}"
        )
    if edge_count != expected_counts.get("edges_verified"):
        raise CoverageMatrixError(
            f"GRAPH_EDGE_COUNT:{edge_count}!={expected_counts.get('edges_verified')}"
        )
    # The hash-bound independent graph receipt is revision-specific. A fixed
    # old node total rejects legitimate new evidence; it is not a second proof.
    # Exact count, source ownership, duplicate and dangling-edge checks stay on.
    root_count = connection.execute("SELECT count(*) FROM root_resources").fetchone()[0]
    if resource_node_count != root_count:
        raise CoverageMatrixError(f"GRAPH_RESOURCE_NODE_COUNT:{resource_node_count}!={root_count}")
    return {
        "status": "pass",
        "nodes_verified": node_count,
        "edges_verified": edge_count,
        "resource_nodes_verified": resource_node_count,
        "dangling_edges": dangling,
        "receipt_counts": expected_counts,
    }


def _load_mapping_contracts(connection: sqlite3.Connection, path: Path) -> dict[str, Any]:
    document = iter_json(path)
    mappings = _as_list(document.get("mappings", []), field="mappings")
    if any(not isinstance(item, dict) for item in mappings):
        raise CoverageMatrixError("MAPPING_NOT_OBJECT")
    mapping_ids: set[str] = set()
    bound = 0
    excluded: list[dict[str, Any]] = []
    bound_field_counts: dict[str, int] = {}
    insert = connection.cursor()
    for mapping in mappings:
        mapping_id = _require_string(mapping.get("mapping_id"), field="mapping_id")
        if mapping_id in mapping_ids:
            raise CoverageMatrixError(f"MAPPING_DUPLICATE:{mapping_id}")
        mapping_ids.add(mapping_id)
        identity = mapping.get("source_identity")
        if not isinstance(identity, str) or not identity:
            excluded.append({"mapping_id": mapping_id, "reason": "source_identity_missing"})
            continue
        root = connection.execute(
            "SELECT existing_projection_ids_json FROM root_resources WHERE source_identity=?",
            (identity,),
        ).fetchone()
        if root is None:
            excluded.append({"mapping_id": mapping_id, "reason": "source_identity_not_in_root"})
            continue
        projections = json.loads(root[0])
        if mapping_id not in projections:
            excluded.append({"mapping_id": mapping_id, "reason": "projection_id_not_bound"})
            continue
        fields = _as_list(mapping.get("fields", []), field="mapping.fields")
        source_keys: list[str] = []
        for field in fields:
            if not isinstance(field, dict):
                raise CoverageMatrixError(f"MAPPING_FIELD_NOT_OBJECT:{mapping_id}")
            source = field.get("source")
            if isinstance(source, str):
                source_keys.extend(part.strip() for part in source.split(",") if part.strip())
        missing = [
            key
            for key in sorted(set(source_keys))
            if connection.execute(
                "SELECT 1 FROM root_fields WHERE source_identity=? AND field_key=?",
                (identity, key),
            ).fetchone()
            is None
        ]
        if missing:
            raise CoverageMatrixError(f"MAPPING_FIELD_NOT_BOUND:{mapping_id}:{','.join(missing)}")
        bound += 1
        target_concepts = sorted(
            {
                field.get("target")
                for field in fields
                if isinstance(field.get("target"), str) and field.get("target")
            }
        )
        compact = {
            "mapping_id": mapping_id,
            "state": mapping.get("state"),
            "target_concepts": target_concepts,
            "workflow_ids": sorted(
                value
                for value in _as_list(mapping.get("workflow_ids", []), field="workflow_ids")
                if isinstance(value, str)
            ),
            "implementation": mapping.get("implementation"),
            "tests": mapping.get("tests"),
            "auto_create_canonical_entities": mapping.get("auto_create_canonical_entities"),
            "bound_source_fields": sorted(set(source_keys)),
        }
        insert.execute(
            "INSERT INTO mapping_contracts VALUES (?,?,?,?,?)",
            (
                mapping_id,
                identity,
                _json(compact),
                canonical_json_hash(mapping),
                len(set(source_keys)),
            ),
        )
        bound_field_counts[mapping_id] = len(set(source_keys))
    connection.commit()
    root_projection_ids = {
        projection_id
        for (payload,) in connection.execute(
            "SELECT existing_projection_ids_json FROM root_resources"
        )
        for projection_id in json.loads(payload)
    }
    bound_projection_ids = {
        row[0] for row in connection.execute("SELECT mapping_id FROM mapping_contracts")
    }
    if root_projection_ids != bound_projection_ids:
        raise CoverageMatrixError(
            "MAPPING_PROJECTION_SET_MISMATCH:"
            f"root_only={sorted(root_projection_ids - bound_projection_ids)}:"
            f"mapping_only={sorted(bound_projection_ids - root_projection_ids)}"
        )
    extensions = _as_list(document.get("source_extensions", []), field="source_extensions")
    extension_ids: set[str] = set()
    product_extensions: list[dict[str, Any]] = []
    for extension in extensions:
        if not isinstance(extension, dict):
            raise CoverageMatrixError("SOURCE_EXTENSION_NOT_OBJECT")
        extension_id = _require_string(
            extension.get("mapping_id"), field="source_extension.mapping_id"
        )
        if extension_id in extension_ids:
            raise CoverageMatrixError(f"SOURCE_EXTENSION_DUPLICATE:{extension_id}")
        extension_ids.add(extension_id)
        extension_identity = _require_string(
            extension.get("source_identity"), field="source_extension.source_identity"
        )
        extension_fields = _as_list(extension.get("fields", []), field="source_extension.fields")
        for field in extension_fields:
            if not isinstance(field, dict):
                raise CoverageMatrixError(f"SOURCE_EXTENSION_FIELD_NOT_OBJECT:{extension_id}")
            _require_string(field.get("source"), field="source_extension.field.source")
            _require_string(field.get("target"), field="source_extension.field.target")
        if extension.get("auto_create_canonical_entities") is not False:
            raise CoverageMatrixError(f"SOURCE_EXTENSION_AUTO_CREATE:{extension_id}")
        product_extensions.append(
            {
                "mapping_id": extension_id,
                "source_identity": extension_identity,
                "state": extension.get("state"),
                "inventory_scope": extension.get("inventory_scope"),
                "field_count": len(extension_fields),
                "contract_sha256": canonical_json_hash(extension),
            }
        )
    return {
        "declared_mappings": len(mappings),
        "bound_mappings": bound,
        "excluded_mappings": excluded,
        "source_extensions_declared": len(extensions),
        "product_source_extensions": product_extensions,
        "bound_field_counts": dict(sorted(bound_field_counts.items())),
        "document_sha256": sha256_file(path),
        "projection_ids": sorted(bound_projection_ids),
    }


def _validate_socrata_test_evidence(
    connection: sqlite3.Connection,
    root: Path,
) -> dict[str, int]:
    expected: dict[tuple[str, str], dict[str, Any]] = {}
    for identity, evidence_json in connection.execute(
        "SELECT source_identity,evidence_refs_json FROM root_resources "
        "WHERE access_status='verified_data' AND source_identity GLOB 'www.datos.gov.co:*'"
    ):
        refs = json.loads(evidence_json)
        selected = [
            ref
            for ref in refs
            if isinstance(ref, dict)
            and isinstance(ref.get("artifact"), str)
            and (
                ref["artifact"].startswith("gap-profiles/")
                or ref["artifact"].startswith("live-socrata/")
            )
        ]
        if not selected:
            raise CoverageMatrixError(f"SOCRATA_TEST_EVIDENCE_MISSING:{identity}")
        for ref in selected:
            artifact = ref["artifact"]
            record_hash = _require_string(ref.get("record_sha256"), field="record_sha256")
            expected[(artifact, identity)] = {
                "record_sha256": record_hash,
                "component": ref.get("component"),
                "current_revision_verified": None,
                "response_identity_verified": None,
            }
    found: set[tuple[str, str]] = set()
    for artifact, identity in sorted(expected):
        path = root / artifact
        if not path.exists():
            raise CoverageMatrixError(f"SOCRATA_TEST_ARTIFACT_MISSING:{artifact}")
        # Each selected artifact is small and this keeps the exact hash check
        # independent from the root builder's evidence summary.
        for row in iter_jsonl_gzip(path):
            if row.get("source_identity") != identity:
                continue
            actual_hash = canonical_json_hash(row)
            if actual_hash != expected[(artifact, identity)]["record_sha256"]:
                raise CoverageMatrixError(
                    f"SOCRATA_TEST_RECORD_HASH_MISMATCH:{identity}:{artifact}"
                )
            if row.get("access_status") != "verified_data":
                raise CoverageMatrixError(f"SOCRATA_TEST_RECORD_NOT_SUCCESS:{identity}")
            if not isinstance(row.get("current_revision_verified"), bool):
                raise CoverageMatrixError(f"SOCRATA_TEST_REVISION_FLAG_INVALID:{identity}")
            if not isinstance(row.get("response_identity_verified"), bool):
                raise CoverageMatrixError(f"SOCRATA_TEST_RESPONSE_IDENTITY_FLAG_INVALID:{identity}")
            expected[(artifact, identity)]["current_revision_verified"] = row[
                "current_revision_verified"
            ]
            expected[(artifact, identity)]["response_identity_verified"] = row[
                "response_identity_verified"
            ]
            found.add((artifact, identity))
            break
    missing = set(expected) - found
    if missing:
        raise CoverageMatrixError(f"SOCRATA_TEST_EVIDENCE_UNFOUND:{len(missing)}")
    insert = connection.cursor()
    for (artifact, identity), value in expected.items():
        row = next(
            iter(
                connection.execute(
                    "SELECT access_status,current_revision_verified FROM root_resources "
                    "WHERE source_identity=?",
                    (identity,),
                )
            )
        )
        insert.execute(
            "INSERT OR REPLACE INTO socrata_test_evidence VALUES (?,?,?,?,?,?)",
            (
                identity,
                artifact,
                value["record_sha256"],
                row[0],
                int(value["current_revision_verified"]),
                int(value["response_identity_verified"]),
            ),
        )
    connection.commit()
    return {"resources": len(expected), "evidence_refs": len(expected)}


def _read_json_column(
    connection: sqlite3.Connection, table: str, column: str, identity: str
) -> Any:
    query = _JSON_COLUMN_QUERIES.get((table, column))
    if query is None:
        raise CoverageMatrixError(f"JSON_COLUMN_NOT_ALLOWLISTED:{table}:{column}")
    row = connection.execute(query, (identity,)).fetchone()
    if row is None:
        return None
    return json.loads(row[0])


def _relation_views(
    connection: sqlite3.Connection,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    parents: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    children: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    rows = connection.execute(
        """
        SELECT r.relation_id,r.relation_type,r.from_source_identity,r.to_source_identity,
               parent.resource_kind,child.resource_kind
        FROM relations r
        JOIN root_resources parent ON parent.source_identity=r.from_source_identity
        JOIN root_resources child ON child.source_identity=r.to_source_identity
        ORDER BY r.relation_id
        """
    )
    for relation_id, relation_type, parent_id, child_id, parent_kind, child_kind in rows:
        entry = {
            "relation_id": relation_id,
            "relation_type": relation_type,
            "source_identity": parent_id,
            "resource_kind": parent_kind,
        }
        parents[child_id].append(entry)
        children[parent_id].append(
            {
                "relation_id": relation_id,
                "relation_type": relation_type,
                "source_identity": child_id,
                "resource_kind": child_kind,
            }
        )
    return parents, children


def _tested_views(connection: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in connection.execute(
        """
        SELECT source_identity,endpoint_url,endpoint_kind,outcome,receipt_id,
               response_sha256,observed_at,receipt_scope,error_code
        FROM tested_endpoints
        ORDER BY source_identity,endpoint_url,endpoint_kind,receipt_scope
        """
    ):
        (
            identity,
            endpoint_url,
            endpoint_kind,
            outcome,
            receipt_id,
            response_sha256,
            observed_at,
            receipt_scope,
            error_code,
        ) = row
        result[identity].append(
            {
                "url": endpoint_url,
                "endpoint_kind": endpoint_kind,
                "outcome": outcome,
                "receipt_ref": receipt_id,
                "response_sha256": response_sha256,
                "observed_at": observed_at,
                "receipt_scope": receipt_scope,
                "error_code": error_code,
            }
        )
    return result


def _socrata_test_views(connection: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for (
        identity,
        artifact,
        record_hash,
        access_status,
        revision,
        response_identity,
    ) in connection.execute(
        "SELECT source_identity,artifact,record_sha256,access_status,"
        "current_revision_verified,response_identity_verified "
        "FROM socrata_test_evidence"
    ):
        dataset_id = identity.split(":", 1)[1] if ":" in identity else identity
        receipt = f"{artifact}#{record_hash}"
        result[identity] = {
            "outcome": "data_profile_success",
            "scope": "bounded_data_and_schema",
            "endpoint_count": 2,
            "success_count": 2,
            "error_count": 0,
            "endpoints": [
                {
                    "url": f"https://www.datos.gov.co/api/views/{dataset_id}.json",
                    "endpoint_kind": "metadata",
                    "outcome": "success",
                    "receipt_ref": receipt,
                    "observed_at": None,
                    "receipt_scope": "component_resource_ledger",
                },
                {
                    "url": f"https://www.datos.gov.co/resource/{dataset_id}.json",
                    "endpoint_kind": "bounded_data_sample",
                    "outcome": "success",
                    "receipt_ref": receipt,
                    "observed_at": None,
                    "receipt_scope": "component_resource_ledger",
                },
            ],
            "response_identity_verified": bool(response_identity),
            "current_revision_verified": bool(revision),
            "root_access_status": access_status,
        }
    return result


def _preload_schema_coverage(connection: sqlite3.Connection) -> dict[str, Any]:
    field_rows: dict[str, list[tuple[str, Any]]] = collections.defaultdict(list)
    for identity, evidence_kind, observed_type in connection.execute(
        "SELECT source_identity,evidence_kind,observed_type "
        "FROM field_ownership ORDER BY source_identity,field_key"
    ):
        field_rows[identity].append((evidence_kind, observed_type))
    schema_rows: dict[str, list[tuple[Any, ...]]] = collections.defaultdict(list)
    for row in connection.execute(
        "SELECT source_identity,schema_binding_id,schema_sha256,schema_status,"
        "field_declaration_count,sample_rows_considered "
        "FROM schema_bindings ORDER BY source_identity,schema_binding_id"
    ):
        schema_rows[row[0]].append(tuple(row[1:]))
    schema_field_counts = {
        schema_sha256: field_count
        for schema_sha256, field_count in connection.execute(
            "SELECT schema_sha256,field_count FROM schemas"
        )
    }
    metadata_summaries = {
        identity: json.loads(summary_json)
        for identity, summary_json in connection.execute(
            "SELECT source_identity,supplemental_schema_summary_json FROM root_resources"
        )
    }
    return {
        "field_rows": field_rows,
        "schema_rows": schema_rows,
        "schema_field_counts": schema_field_counts,
        "metadata_summaries": metadata_summaries,
    }


def _schema_coverage(
    connection: sqlite3.Connection,
    identity: str,
    field_keys: list[str],
    *,
    cache: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if cache is None:
        field_rows = connection.execute(
            "SELECT evidence_kind,observed_type FROM field_ownership "
            "WHERE source_identity=? ORDER BY field_key",
            (identity,),
        ).fetchall()
        schema_rows = connection.execute(
            "SELECT schema_binding_id,schema_sha256,schema_status,"
            "field_declaration_count,sample_rows_considered FROM schema_bindings "
            "WHERE source_identity=? ORDER BY schema_binding_id",
            (identity,),
        ).fetchall()
        schema_field_counts = {
            row[0]: row[1]
            for row in connection.execute("SELECT schema_sha256,field_count FROM schemas")
        }
        metadata_summary = (
            _read_json_column(
                connection, "root_resources", "supplemental_schema_summary_json", identity
            )
            or {}
        )
    else:
        field_rows = cache["field_rows"].get(identity, [])
        schema_rows = cache["schema_rows"].get(identity, [])
        schema_field_counts = cache["schema_field_counts"]
        metadata_summary = cache["metadata_summaries"].get(identity, {}) or {}
    evidence_counts = collections.Counter(row[0] for row in field_rows)
    profile_count = sum(
        count for kind, count in evidence_counts.items() if kind != "declaration_only"
    )
    non_null_profiled = sum(
        1
        for kind, observed_type in field_rows
        if kind in {"exact_legacy_field_profile", "live_bounded_field_profile"}
        and observed_type not in {None, "unknown", "null"}
    )
    schema_status_counts = collections.Counter(row[2] for row in schema_rows)
    # The root summary is itself an input claim; compare only fields it emits.
    actual_summary = {
        "binding_count": len(schema_rows),
        "metadata_declared_observations": schema_status_counts.get("metadata_declared", 0)
        + schema_status_counts.get("metadata_declared_and_sample_profiled", 0),
        "observed_sample_profile_observations": schema_status_counts.get(
            "metadata_declared_and_sample_profiled", 0
        ),
    }
    root_summary_mismatches = {
        key: {"root_claim": metadata_summary[key], "binding_ledger": actual}
        for key, actual in actual_summary.items()
        if key in metadata_summary and metadata_summary[key] != actual
    }
    if identity.startswith("www.datos.gov.co:"):
        owned = (
            len(field_rows)
            if cache is not None
            else connection.execute(
                "SELECT count(*) FROM field_ownership WHERE source_identity=?", (identity,)
            ).fetchone()[0]
        )
        if owned != len(field_keys):
            raise CoverageMatrixError(f"FIELD_COUNT_MISMATCH:{identity}:{owned}!={len(field_keys)}")
    return {
        "declared_field_count": len(field_keys),
        "bound_field_count": len(field_rows),
        "profile_evidence_field_count": profile_count,
        "non_null_profiled_field_count": non_null_profiled,
        "unknown_field_count": len(field_keys) - len(field_rows),
        "evidence_kind_counts": dict(sorted(evidence_counts.items())),
        "schema_binding_count": len(schema_rows),
        "schema_status_counts": dict(sorted(schema_status_counts.items())),
        "schema_ids": sorted({row[1] for row in schema_rows}),
        "declared_schema_field_count": sum(schema_field_counts[row[1]] for row in schema_rows),
        "metadata_declared_observations": actual_summary["metadata_declared_observations"],
        "observed_sample_profile_observations": actual_summary[
            "observed_sample_profile_observations"
        ],
        "root_schema_summary": metadata_summary,
        "root_summary_mismatches": root_summary_mismatches,
    }


def _semantic_coverage(connection: sqlite3.Connection, identity: str) -> dict[str, int]:
    semantic = connection.execute(
        "SELECT candidate_count,linked_field_count,dataset_scoped_count,"
        "orphan_count,current_field_count FROM semantic_stats WHERE source_identity=?",
        (identity,),
    ).fetchone()
    joins = connection.execute(
        "SELECT candidate_count,linked_field_count,orphan_count,review_required_count,"
        "auto_usable_count FROM join_stats WHERE source_identity=?",
        (identity,),
    ).fetchone()
    return {
        "semantic_candidate_count": semantic[0] if semantic else 0,
        "semantic_candidate_linked_field_count": semantic[1] if semantic else 0,
        "semantic_candidate_dataset_scoped_count": semantic[2] if semantic else 0,
        "semantic_candidate_orphan_count": semantic[3] if semantic else 0,
        "semantic_candidate_current_field_count": semantic[4] if semantic else 0,
        "join_candidate_count": joins[0] if joins else 0,
        "join_candidate_linked_field_count": joins[1] if joins else 0,
        "join_candidate_orphan_count": joins[2] if joins else 0,
        "join_review_required_count": joins[3] if joins else 0,
        "join_auto_usable_count": joins[4] if joins else 0,
    }


def _declared_endpoints(
    connection: sqlite3.Connection,
    identity: str,
    canonical_url: str | None,
    locator_hashes: list[str],
    children: Mapping[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    endpoints: list[dict[str, Any]] = []
    if canonical_url:
        endpoints.append(
            {
                "url": canonical_url,
                "endpoint_kind": "catalog_locator",
                "locator_identity": None,
                "locator_sha256": hashlib.sha256(canonical_url.encode("utf-8")).hexdigest(),
                "source": "current_registry",
            }
        )
    for child in children.get(identity, []):
        relation_type = child["relation_type"]
        if relation_type not in {"SOURCE_LOCATOR_OF", "DISTRIBUTION_OF"}:
            continue
        child_identity = child["source_identity"]
        child_hash = None
        if ":sha256:" in child_identity:
            child_hash = child_identity.rsplit(":sha256:", 1)[1]
        endpoints.append(
            {
                "url": None,
                "endpoint_kind": "locator"
                if relation_type == "SOURCE_LOCATOR_OF"
                else "distribution",
                "locator_identity": child_identity,
                "locator_sha256": child_hash,
                "source": "relation_ledger",
            }
        )
    declared_hashes = {item["locator_sha256"] for item in endpoints if item["locator_sha256"]}
    if set(locator_hashes) - declared_hashes:
        # Keep an explicit hash-only endpoint instead of silently dropping a
        # locator that was retained by the root resource ledger.
        for locator_hash in sorted(set(locator_hashes) - declared_hashes):
            endpoints.append(
                {
                    "url": None,
                    "endpoint_kind": "locator_hash_only",
                    "locator_identity": None,
                    "locator_sha256": locator_hash,
                    "source": "root_resource_locator_hash",
                }
            )
    return endpoints


def _semantic_gaps(
    root: Mapping[str, Any],
    *,
    disposition: str,
    declared_endpoints: Sequence[Mapping[str, Any]],
    access_status: str,
    schema: Mapping[str, Any],
    semantic: Mapping[str, int],
) -> list[str]:
    gaps = set(_as_string_list(json.loads(root["unresolved_json"]), field="unresolved"))
    if root["resource_kind"] == "unknown":
        gaps.add("resource_kind_unknown")
    if not declared_endpoints:
        gaps.add("declared_endpoint_missing")
    if access_status == "tested_capability":
        gaps.add("capability_metadata_not_data_access")
    if access_status == "tested_error":
        gaps.add("tested_endpoint_error")
    if schema["declared_field_count"] and schema["unknown_field_count"]:
        gaps.add("field_binding_incomplete")
    if (
        schema["declared_field_count"]
        and schema["profile_evidence_field_count"] < schema["declared_field_count"]
    ):
        gaps.add("field_profile_incomplete")
    if semantic["semantic_candidate_orphan_count"]:
        gaps.add("orphan_semantic_candidate_evidence")
    if semantic["join_candidate_orphan_count"]:
        gaps.add("orphan_join_evidence")
    if schema.get("root_summary_mismatches"):
        gaps.add("schema_summary_reconciliation_gap")
    if disposition == "unknown":
        gaps.add("disposition_unknown")
    if root["current_inventory_present"] == 0:
        gaps.add("not_in_current_registry")
    return sorted(gaps)


def _tested_access(
    root: Mapping[str, Any],
    *,
    identity: str,
    geospatial: Mapping[str, list[dict[str, Any]]],
    socrata: Mapping[str, dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    if identity in socrata:
        value = socrata[identity]
        return "tested_data", value
    endpoints = geospatial.get(identity, [])
    if endpoints:
        successes = sum(item["outcome"] == "success" for item in endpoints)
        errors = sum(item["outcome"] == "error" for item in endpoints)
        scope = "bounded_capability_metadata"
        outcome = "capability_success" if successes else "blocked"
        return (
            "tested_capability" if successes else "tested_error",
            {
                "outcome": outcome,
                "scope": scope,
                "endpoint_count": len(endpoints),
                "success_count": successes,
                "error_count": errors,
                "endpoints": endpoints,
            },
        )
    root_status = root["access_status"]
    if root_status in {"verified_data"}:
        raise CoverageMatrixError(f"TESTED_ACCESS_RECEIPT_MISSING:{identity}")
    if root["current_inventory_present"] or root["locator_sha256_json"] != "[]":
        status = "declared_only"
    else:
        status = "not_attempted"
    return status, {
        "outcome": "not_attempted",
        "scope": "none",
        "endpoint_count": 0,
        "success_count": 0,
        "error_count": 0,
        "endpoints": [],
    }


def _next_action(
    *,
    root: Mapping[str, Any],
    disposition: str,
    access_status: str,
    schema: Mapping[str, Any],
    semantic_gaps: Sequence[str],
) -> dict[str, Any]:
    if disposition == "unknown":
        return {
            "action": "classify_source_kind",
            "protocol": "offline_source_kind_review",
            "bounded": True,
            "limits": {"resource_count": 1, "source_claims_only": True},
            "reason": "The source kind is unknown and remains in the denominator.",
        }
    if access_status == "tested_error":
        return {
            "action": "retry_failed_access",
            "protocol": "P07_managed_http",
            "bounded": True,
            "limits": {
                "max_response_bytes": 2 * 1024 * 1024,
                "max_attempts": 2,
                "requests_per_host": 1,
            },
            "reason": (
                "A bounded receipt records a failed endpoint; no negative data claim is made."
            ),
        }
    if access_status in {"declared_only", "not_attempted", "unknown"}:
        protocol = (
            "P07_managed_http"
            if root["current_inventory_present"]
            else "offline_provenance_reconciliation"
        )
        action = (
            "bounded_capability_probe"
            if root["current_inventory_present"]
            else "resolve_declared_distribution"
        )
        return {
            "action": action,
            "protocol": protocol,
            "bounded": True,
            "limits": (
                {"max_response_bytes": 2 * 1024 * 1024, "max_attempts": 2, "requests_per_host": 1}
                if protocol == "P07_managed_http"
                else {"resource_count": 1, "no_network": True}
            ),
            "reason": (
                "Declared or historical locator evidence exists without a current "
                "tested capability receipt."
            ),
        }
    if access_status == "tested_capability":
        return {
            "action": "inspect_data_distribution",
            "protocol": "P07_managed_http",
            "bounded": True,
            "limits": {
                "max_response_bytes": 2 * 1024 * 1024,
                "max_attempts": 2,
                "requests_per_host": 1,
            },
            "reason": (
                "Capability metadata is observed, but data access and schema are not "
                "thereby proven."
            ),
        }
    if (
        schema["unknown_field_count"]
        or schema["profile_evidence_field_count"] < schema["declared_field_count"]
    ):
        return {
            "action": "complete_bounded_field_profile",
            "protocol": "P07_managed_http",
            "bounded": True,
            "limits": {
                "max_response_bytes": 2 * 1024 * 1024,
                "max_attempts": 2,
                "requests_per_host": 1,
            },
            "reason": "Current fields remain declared or only partially profiled.",
        }
    if semantic_gaps:
        return {
            "action": "review_semantics_and_mapping",
            "protocol": "offline_semantic_review_registry",
            "bounded": True,
            "limits": {"resource_count": 1, "field_set_pinned": True, "network": False},
            "reason": (
                "Access and structure evidence do not establish grain, units, universe or joins."
            ),
        }
    return {
        "action": "recheck_current_revision",
        "protocol": "P07_managed_http",
        "bounded": True,
        "limits": {
            "max_response_bytes": 2 * 1024 * 1024,
            "max_attempts": 2,
            "requests_per_host": 1,
        },
        "reason": "Reuse requires a current source revision and exact field-set check.",
    }


def _build_resource_record(
    connection: sqlite3.Connection,
    root_row: sqlite3.Row,
    *,
    parents: Mapping[str, list[dict[str, Any]]],
    children: Mapping[str, list[dict[str, Any]]],
    tested: Mapping[str, list[dict[str, Any]]],
    socrata: Mapping[str, dict[str, Any]],
    mapping_by_identity: Mapping[str, list[dict[str, Any]]],
    schema_cache: Mapping[str, Any] | None = None,
    terminal_counts: Mapping[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    identity = root_row["source_identity"]
    source_families = json.loads(root_row["source_families_json"])
    field_keys = json.loads(root_row["field_keys_json"])
    locator_hashes = json.loads(root_row["locator_sha256_json"])
    source_claimed_kinds = json.loads(root_row["source_claimed_kinds_json"])
    disposition = classify_disposition(root_row["resource_kind"])
    declared = _declared_endpoints(
        connection,
        identity,
        connection.execute(
            "SELECT canonical_url FROM current_registry WHERE source_identity=?", (identity,)
        ).fetchone()[0]
        if connection.execute(
            "SELECT canonical_url FROM current_registry WHERE source_identity=?", (identity,)
        ).fetchone()
        else None,
        locator_hashes,
        children,
    )
    access_status, tested_access = _tested_access(
        root_row, identity=identity, geospatial=tested, socrata=socrata
    )
    schema = _schema_coverage(connection, identity, field_keys, cache=schema_cache)
    if terminal_counts and identity in terminal_counts:
        schema["row_count_observation"] = terminal_counts[identity]
    semantic = _semantic_coverage(connection, identity)
    gaps = _semantic_gaps(
        root_row,
        disposition=disposition,
        declared_endpoints=declared,
        access_status=access_status,
        schema=schema,
        semantic=semantic,
    )
    parent_rows = parents.get(identity, [])
    child_rows = children.get(identity, [])
    child_counts = collections.Counter(item["relation_type"] for item in child_rows)
    mapping_records = mapping_by_identity.get(identity, [])
    evidence_refs = json.loads(root_row["evidence_refs_json"])
    evidence_components = sorted(
        {
            ref.get("component")
            for ref in evidence_refs
            if isinstance(ref, dict) and isinstance(ref.get("component"), str)
        }
    )
    input_artifacts = ["source-foundation/resources.jsonl.gz"]
    if root_row["current_inventory_present"]:
        input_artifacts.append(
            "releases/native_stack_r1/data/socrata-public-metadata-registry.jsonl.gz"
            if root_row["source_system_id"] == "source-socrata-materialized"
            else "releases/native_stack_r1/data/external-metadata-registry.jsonl.gz"
        )
    if field_keys:
        input_artifacts.append("source-foundation/field-ownership.jsonl.gz")
    if schema["schema_binding_count"]:
        input_artifacts.extend(
            [
                "source-foundation/source-schemas.jsonl.gz",
                "source-foundation/resource-schema-bindings.jsonl.gz",
            ]
        )
    if parent_rows or child_rows:
        input_artifacts.append("source-foundation/supplemental/relation-ledger.jsonl.gz")
    input_artifacts.append("source-foundation/source-provenance-graph.jsonl.gz")
    input_artifacts = sorted(set(input_artifacts))
    provenance = {
        "catalog_record_sha256": root_row["catalog_record_sha256"],
        "registry_record_sha256": (
            connection.execute(
                "SELECT registry_record_sha256 FROM current_registry WHERE source_identity=?",
                (identity,),
            ).fetchone()[0]
            if root_row["current_inventory_present"]
            else None
        ),
        "verified_evidence_sha256": json.loads(root_row["verified_evidence_sha256_json"]),
        "evidence_refs": evidence_refs,
        "evidence_components": evidence_components,
        "input_artifact_names": input_artifacts,
    }
    next_action = _next_action(
        root=root_row,
        disposition=disposition,
        access_status=access_status,
        schema=schema,
        semantic_gaps=gaps,
    )
    return {
        "schema_version": "coverage-matrix-resource/1",
        "source_identity": identity,
        "source_system_id": root_row["source_system_id"],
        "family": _family(source_families, root_row["source_system_id"]),
        "source_families": source_families,
        "source_claimed_kinds": source_claimed_kinds,
        "resource_kind": root_row["resource_kind"],
        "disposition": disposition,
        "title_untrusted": root_row["title_untrusted"],
        "canonical_locator": (
            connection.execute(
                "SELECT canonical_url FROM current_registry WHERE source_identity=?", (identity,)
            ).fetchone()[0]
            if root_row["current_inventory_present"]
            else None
        ),
        "accounting_status": root_row["accounting_status"],
        "current_inventory_present": bool(root_row["current_inventory_present"]),
        "root_access_status": root_row["access_status"],
        "access_status": access_status,
        "root_structure_status": root_row["structure_status"],
        "current_revision_verified": bool(root_row["current_revision_verified"]),
        "declared_endpoint_count": len(declared),
        "tested_endpoint_count": tested_access["endpoint_count"],
        "declared_endpoints": declared,
        "tested_access": tested_access,
        "schema_coverage": {**schema, **semantic},
        "semantic_gaps": gaps,
        "existing_projection_ids": json.loads(root_row["existing_projection_ids_json"]),
        "usecase_mappings": mapping_records,
        "parent_refs": {
            "parents": parent_rows,
            "child_counts_by_relation": dict(sorted(child_counts.items())),
        },
        "provenance": provenance,
        "next_action": next_action,
    }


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
            _json(record["source_families"]),
            _json(record["source_claimed_kinds"]),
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
            _json(record["declared_endpoints"]),
            _json(record["tested_access"]),
            _json(record["schema_coverage"]),
            _json(record["semantic_gaps"]),
            _json(record["existing_projection_ids"]),
            _json(record["usecase_mappings"]),
            _json(record["parent_refs"]),
            _json(record["provenance"]),
            _json(record["next_action"]),
            _search_text(record),
        ),
    )


def _family_queue(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    families = sorted(
        {
            family
            for (family,) in connection.execute(
                "SELECT DISTINCT value FROM resource_matrix, "
                "json_each(resource_matrix.source_families_json)"
            )
        }
    )
    result: list[dict[str, Any]] = []
    for family in families:
        rows = connection.execute(
            "SELECT access_status,resource_kind,current_inventory_present,"
            "semantic_gaps_json,next_action_json FROM resource_matrix "
            "WHERE source_identity IN ("
            "SELECT source_identity FROM resource_matrix, "
            "json_each(resource_matrix.source_families_json) "
            "WHERE json_each.value=?) ORDER BY source_identity",
            (family,),
        ).fetchall()
        action_counts: collections.Counter[str] = collections.Counter()
        for _access, _kind, _current, _gaps_json, action_json in rows:
            action_counts[json.loads(action_json)["action"]] += 1
        item = {
            "family": family,
            "resource_count": len(rows),
            "current_resource_count": sum(row[2] == 1 for row in rows),
            "root_only_count": sum(row[2] == 0 for row in rows),
            "tested_data_count": sum(row[0] == "tested_data" for row in rows),
            "tested_capability_count": sum(row[0] == "tested_capability" for row in rows),
            "declared_only_count": sum(row[0] == "declared_only" for row in rows),
            "tested_error_count": sum(row[0] == "tested_error" for row in rows),
            "unknown_kind_count": sum(kind == "unknown" for _, kind, *_ in rows),
            "semantic_gap_resource_count": sum(bool(json.loads(row[3])) for row in rows),
            "next_action_counts": dict(sorted(action_counts.items())),
        }
        connection.execute(
            "INSERT INTO family_queue VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                item["family"],
                item["resource_count"],
                item["current_resource_count"],
                item["root_only_count"],
                item["tested_data_count"],
                item["tested_capability_count"],
                item["declared_only_count"],
                item["tested_error_count"],
                item["unknown_kind_count"],
                item["semantic_gap_resource_count"],
                _json(item["next_action_counts"]),
            ),
        )
        result.append(item)
    connection.commit()
    return result


def _row_to_record(row: sqlite3.Row) -> dict[str, Any]:
    names = row.keys()
    record = {name: row[name] for name in names}
    for name in (
        "source_families_json",
        "source_claimed_kinds_json",
        "declared_endpoints_json",
        "tested_access_json",
        "schema_coverage_json",
        "semantic_gaps_json",
        "existing_projection_ids_json",
        "usecase_mappings_json",
        "parent_refs_json",
        "provenance_json",
        "next_action_json",
    ):
        record[name.removesuffix("_json")] = json.loads(record.pop(name))
    record["current_inventory_present"] = bool(record["current_inventory_present"])
    record["current_revision_verified"] = bool(record["current_revision_verified"])
    record.pop("search_text", None)
    record["schema_version"] = "coverage-matrix-resource/1"
    return record


def query_resource_index(
    database: Path,
    *,
    query: str | None = None,
    kind: str | None = None,
    access_status: str | None = None,
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """Read one bounded page from the published SQLite index."""

    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("OFFSET_INVALID")
    if offset > MAX_QUERY_OFFSET:
        raise ValueError("OFFSET_EXCEEDS_1000000")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("LIMIT_INVALID")
    if limit > MAX_QUERY_LIMIT:
        raise ValueError("LIMIT_EXCEEDS_100")
    if kind is not None and not isinstance(kind, str):
        raise ValueError("KIND_INVALID")
    if access_status is not None and access_status not in ACCESS_STATUSES:
        raise ValueError("ACCESS_STATUS_INVALID")
    if not database.exists():
        raise FileNotFoundError(database)
    uri = "file:" + quote(str(database.resolve()), safe="/") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        clauses: list[str] = []
        args: list[Any] = []
        if query:
            clauses.append("instr(search_text, ?) > 0")
            args.append(query.casefold())
        if kind:
            clauses.append("resource_kind = ?")
            args.append(kind)
        if access_status:
            clauses.append("access_status = ?")
            args.append(access_status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        # Safe dynamic suffix: `where` contains only fixed clauses; all values are bound.
        total = connection.execute(
            "SELECT count(*) FROM resource_matrix" + where,  # noqa: S608
            args,
        ).fetchone()[0]
        # Safe dynamic suffix: `where` contains only fixed clauses; all values are bound.
        rows = connection.execute(
            "SELECT * FROM resource_matrix"  # noqa: S608
            + where
            + " ORDER BY source_identity LIMIT ? OFFSET ?",
            [*args, limit, offset],
        ).fetchall()
        items = [_row_to_record(row) for row in rows]
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(items) < total,
        }
    finally:
        connection.close()


def _write_jsonl_gzip(path: Path, records: Iterable[Mapping[str, Any]]) -> int:
    count = 0
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(canonical_json_dumps(dict(record)))
            stream.write("\n")
            count += 1
    return count


def _independent_output_check(
    index_path: Path,
    records_path: Path,
    *,
    expected_rows: int,
    expected_current_rows: int,
) -> dict[str, Any]:
    """Cross-check the published JSONL view against SQLite by streaming both.

    This deliberately does not trust the builder's insertion counter or load
    all identities into Python memory.  The two independently readable views
    must have the same strict source_identity order and current-row count.
    """

    uri = "file:" + quote(str(index_path.resolve()), safe="/") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        sqlite_total = connection.execute("SELECT count(*) FROM resource_matrix").fetchone()[0]
        sqlite_distinct = connection.execute(
            "SELECT count(DISTINCT source_identity) FROM resource_matrix"
        ).fetchone()[0]
        if sqlite_total != expected_rows or sqlite_distinct != expected_rows:
            raise CoverageMatrixError(
                f"OUTPUT_SQLITE_COUNT:{sqlite_total}:{sqlite_distinct}!={expected_rows}"
            )
        db_rows = iter(
            connection.execute(
                "SELECT source_identity,current_inventory_present "
                "FROM resource_matrix ORDER BY source_identity"
            )
        )
        previous_identity: str | None = None
        jsonl_rows = 0
        jsonl_current_rows = 0
        for record in iter_jsonl_gzip(records_path):
            identity = _require_string(
                record.get("source_identity"), field="output.source_identity"
            )
            if previous_identity is not None and identity <= previous_identity:
                raise CoverageMatrixError(f"OUTPUT_IDENTITY_ORDER:{previous_identity}:{identity}")
            previous_identity = identity
            try:
                db_identity, db_current = next(db_rows)
            except StopIteration as exc:
                raise CoverageMatrixError(f"OUTPUT_JSONL_EXTRA_ROW:{identity}") from exc
            if db_identity != identity:
                raise CoverageMatrixError(f"OUTPUT_IDENTITY_MISMATCH:{identity}:{db_identity}")
            current = record.get("current_inventory_present")
            if not isinstance(current, bool):
                raise CoverageMatrixError(f"OUTPUT_CURRENT_FLAG_INVALID:{identity}")
            if int(current) != db_current:
                raise CoverageMatrixError(f"OUTPUT_CURRENT_FLAG_MISMATCH:{identity}")
            jsonl_rows += 1
            jsonl_current_rows += int(current)
        try:
            extra_identity, _ = next(db_rows)
        except StopIteration:
            extra_identity = None
        if extra_identity is not None:
            raise CoverageMatrixError(f"OUTPUT_SQLITE_EXTRA_ROW:{extra_identity}")
        if jsonl_rows != expected_rows or jsonl_current_rows != expected_current_rows:
            raise CoverageMatrixError(
                f"OUTPUT_JSONL_COUNT:{jsonl_rows}:{jsonl_current_rows}!="
                f"{expected_rows}:{expected_current_rows}"
            )
        return {
            "sqlite_rows": sqlite_total,
            "sqlite_distinct_source_identities": sqlite_distinct,
            "resource_records_jsonl": jsonl_rows,
            "resource_records_current": jsonl_current_rows,
            "strict_source_identity_order": True,
            "sqlite_jsonl_identity_join": True,
        }
    finally:
        connection.close()


def _coverage_report(
    connection: sqlite3.Connection,
    *,
    input_validation: Mapping[str, Any],
    graph_validation: Mapping[str, Any],
    mapping_validation: Mapping[str, Any],
) -> dict[str, Any]:
    def grouped(column: str) -> dict[str, int]:
        query = _GROUPED_RESOURCE_MATRIX_QUERIES.get(column)
        if query is None:
            raise CoverageMatrixError(f"GROUPED_COLUMN_NOT_ALLOWLISTED:{column}")
        return {str(key): int(value) for key, value in connection.execute(query)}

    total = connection.execute("SELECT count(*) FROM resource_matrix").fetchone()[0]
    current = connection.execute(
        "SELECT count(*) FROM resource_matrix WHERE current_inventory_present=1"
    ).fetchone()[0]
    root_only = total - current
    return {
        "version": VERSION,
        "accounting": {
            "root_resource_records": total,
            "current_registry_records": current,
            "root_only_records": root_only,
            "matrix_records": total,
            "unaccounted_root_records": 0,
            "unaccounted_current_records": 0,
            "nondata_removed_from_denominator": False,
            "unknown_stays_unknown": True,
        },
        "counts": {
            "by_access_status": grouped("access_status"),
            "by_root_access_status": grouped("root_access_status"),
            "by_resource_kind": grouped("resource_kind"),
            "by_disposition": grouped("disposition"),
            "by_source_system": grouped("source_system_id"),
            "by_family_primary": grouped("family"),
            "tested_endpoint_rows": connection.execute(
                "SELECT count(*) FROM tested_endpoints"
            ).fetchone()[0],
            "tested_resource_rows": connection.execute(
                """
                SELECT count(*) FROM (
                  SELECT DISTINCT source_identity FROM tested_endpoints
                  UNION
                  SELECT source_identity FROM socrata_test_evidence
                )
                """
            ).fetchone()[0],
            "declared_endpoint_rows": connection.execute(
                "SELECT coalesce(sum(declared_endpoint_count),0) FROM resource_matrix"
            ).fetchone()[0],
            "existing_projection_resource_count": connection.execute(
                "SELECT count(*) FROM resource_matrix "
                "WHERE json_array_length(existing_projection_ids_json)>0"
            ).fetchone()[0],
            "usecase_mapping_rows": connection.execute(
                "SELECT coalesce(sum(json_array_length(usecase_mappings_json)),0) "
                "FROM resource_matrix"
            ).fetchone()[0],
        },
        "validation": {
            "current_identity_join": input_validation,
            "graph": graph_validation,
            "mapping_contracts": mapping_validation,
            "all_resource_rows_accounted": True,
            "all_current_registry_rows_accounted": True,
            "all_index_rows_have_unique_source_identity": True,
            "all_index_rows_have_source_identity": True,
            "all_parent_child_refs_validated": True,
        },
        "status": "accounting_pass_capability_and_semantics_remain_scoped",
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "source_claims_untrusted": True,
    }


def build(
    data_root: Path,
    output: Path,
    *,
    expected_root_records: int | None = EXPECTED_ROOT_RECORDS,
    expected_current_records: int | None = EXPECTED_CURRENT_RECORDS,
) -> dict[str, Any]:
    """Build the matrix and return its manifest.

    ``expected_*`` may be set to ``None`` for small synthetic fixtures.  The
    command-line default enforces the current 121,711/22,120 reconciliation.
    """

    data_root = data_root.resolve()
    output = output.resolve()
    repo_root = data_root.parents[2] if len(data_root.parents) >= 3 else data_root.parent
    paths = _input_paths(data_root)
    _assert_files(paths)
    root = data_root / "source-foundation"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="coverage-matrix-", dir=str(output.parent)
    ) as temporary:
        stage = Path(temporary)
        work_db_path = stage / "work.sqlite3"
        connection = sqlite3.connect(work_db_path)
        connection.row_factory = sqlite3.Row
        try:
            _create_staging_schema(connection)
            root_count = _load_root_resources(
                connection,
                paths["root_resources"],
                expected_records=expected_root_records,
            )
            _load_current_registry(
                connection,
                paths["socrata_registry"],
                repo_root=repo_root,
                socrata=True,
            )
            _load_current_registry(
                connection,
                paths["external_registry"],
                repo_root=repo_root,
                socrata=False,
            )
            current_validation = _validate_current_join(
                connection, expected_current_records=expected_current_records
            )
            field_validation = _load_field_ownership(connection, paths["root_field_ownership"])
            schema_count = _load_schemas(connection, paths["root_schemas"])
            binding_count = _load_schema_bindings(connection, paths["root_schema_bindings"])
            semantic_candidate_count = _load_semantic_candidates(
                connection, paths["semantic_candidates"]
            )
            join_count = _load_join_refs(connection, paths["join_refs"])
            relation_counts = _load_relations(connection, paths["root_relations"])
            geospatial_receipt_counts = _load_geospatial_receipts(
                connection,
                (
                    (paths["geospatial_receipts"], "timed"),
                    (paths["geospatial_errors"], "timed"),
                    (paths["geospatial_receipts_untimed"], "archived_untimed"),
                    (paths["geospatial_errors_untimed"], "archived_untimed"),
                ),
            )

            input_artifact_receipts: dict[str, dict[str, Any]] = {}
            for name, path in paths.items():
                if name.startswith("geospatial_") or name in {
                    "root_resources",
                    "root_schemas",
                    "root_schema_bindings",
                    "root_field_ownership",
                    "root_graph",
                    "root_graph_check",
                    "root_relations",
                    "socrata_registry",
                    "external_registry",
                    "ontology_mappings",
                    "semantic_candidates",
                    "join_refs",
                }:
                    input_artifact_receipts[name] = _artifact(path, repo_root, None)
            # JSONL counts are recorded from the independent streaming reads.
            input_artifact_receipts["root_resources"]["records"] = root_count
            input_artifact_receipts["root_schemas"]["records"] = schema_count
            input_artifact_receipts["root_schema_bindings"]["records"] = binding_count
            input_artifact_receipts["root_field_ownership"]["records"] = field_validation["records"]
            input_artifact_receipts["socrata_registry"]["records"] = connection.execute(
                "SELECT count(*) FROM current_registry WHERE registry_path=?",
                (_relative_path(paths["socrata_registry"], repo_root),),
            ).fetchone()[0]
            input_artifact_receipts["external_registry"]["records"] = connection.execute(
                "SELECT count(*) FROM current_registry WHERE registry_path=?",
                (_relative_path(paths["external_registry"], repo_root),),
            ).fetchone()[0]
            input_artifact_receipts["semantic_candidates"]["records"] = semantic_candidate_count
            input_artifact_receipts["join_refs"]["records"] = join_count
            input_artifact_receipts["root_relations"]["records"] = sum(relation_counts.values())
            input_artifact_receipts["geospatial_receipts"]["records"] = geospatial_receipt_counts[
                "timed:validation-receipts.jsonl.gz"
            ]
            input_artifact_receipts["geospatial_errors"]["records"] = geospatial_receipt_counts[
                "timed:validation-errors.jsonl.gz"
            ]
            input_artifact_receipts["geospatial_receipts_untimed"]["records"] = (
                geospatial_receipt_counts["archived_untimed:validation-receipts-untimed.jsonl.gz"]
            )
            input_artifact_receipts["geospatial_errors_untimed"]["records"] = (
                geospatial_receipt_counts["archived_untimed:validation-errors-untimed.jsonl.gz"]
            )

            graph_hashes = {
                "resources.jsonl.gz": input_artifact_receipts["root_resources"]["sha256"],
                "source-schemas.jsonl.gz": input_artifact_receipts["root_schemas"]["sha256"],
                "resource-schema-bindings.jsonl.gz": input_artifact_receipts[
                    "root_schema_bindings"
                ]["sha256"],
                "source-provenance-graph.jsonl.gz": input_artifact_receipts["root_graph"]["sha256"],
            }
            graph_validation = _validate_graph(
                connection,
                graph_path=paths["root_graph"],
                graph_check_path=paths["root_graph_check"],
                input_hashes=graph_hashes,
            )
            input_artifact_receipts["root_graph"]["records"] = (
                graph_validation["nodes_verified"] + graph_validation["edges_verified"]
            )
            mapping_validation = _load_mapping_contracts(connection, paths["ontology_mappings"])
            if (
                mapping_validation["document_sha256"]
                != input_artifact_receipts["ontology_mappings"]["sha256"]
            ):
                raise CoverageMatrixError("MAPPING_INPUT_CHANGED_DURING_BUILD")
            socrata_validation = _validate_socrata_test_evidence(connection, root)

            parents, children = _relation_views(connection)
            tested = _tested_views(connection)
            socrata_tests = _socrata_test_views(connection)
            terminal_tests, terminal_counts = terminal_index_views(root)
            if socrata_tests.keys() & terminal_tests.keys():
                raise CoverageMatrixError("TESTED_ACCESS_SOURCE_COLLISION")
            data_tests = {**socrata_tests, **terminal_tests}
            mapping_by_identity: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
            for (
                _mapping_id,
                identity,
                mapping_json,
                contract_hash,
                bound_field_count,
            ) in connection.execute(
                "SELECT mapping_id,source_identity,mapping_json,contract_sha256,"
                "bound_field_count FROM mapping_contracts ORDER BY mapping_id"
            ):
                mapping = json.loads(mapping_json)
                mapping["contract_sha256"] = contract_hash
                mapping["bound_field_count"] = bound_field_count
                mapping_by_identity[identity].append(mapping)

            schema_cache = _preload_schema_coverage(connection)
            _create_matrix_schema(connection)
            root_rows = connection.execute("SELECT * FROM root_resources ORDER BY source_identity")
            matrix_count = 0
            for row in root_rows:
                record = _build_resource_record(
                    connection,
                    row,
                    parents=parents,
                    children=children,
                    tested=tested,
                    socrata=data_tests,
                    mapping_by_identity=mapping_by_identity,
                    schema_cache=schema_cache,
                    terminal_counts=terminal_counts,
                )
                _insert_matrix_row(connection, record)
                for family in record["source_families"] or [record["family"]]:
                    connection.execute(
                        "INSERT INTO family_membership VALUES (?,?)",
                        (family, record["source_identity"]),
                    )
                matrix_count += 1
                if matrix_count % 1000 == 0:
                    connection.commit()
            connection.commit()
            if matrix_count != root_count:
                raise CoverageMatrixError(f"MATRIX_RECORD_COUNT:{matrix_count}!={root_count}")
            current_matrix_count = connection.execute(
                "SELECT count(*) FROM resource_matrix WHERE current_inventory_present=1"
            ).fetchone()[0]
            if current_matrix_count != current_validation["registry_records"]:
                raise CoverageMatrixError(
                    f"MATRIX_CURRENT_RECORD_COUNT:{current_matrix_count}!={current_validation['registry_records']}"
                )
            family_rows = _family_queue(connection)

            report = _coverage_report(
                connection,
                input_validation={
                    **current_validation,
                    "field_ownership": field_validation,
                    "relation_counts": relation_counts,
                    "geospatial_receipt_counts": geospatial_receipt_counts,
                    "socrata_test_evidence": socrata_validation,
                    "terminal_test_evidence": {
                        "bounded_siep_sources": len(terminal_tests),
                        "native_count_sources": len(terminal_counts),
                    },
                },
                graph_validation=graph_validation,
                mapping_validation=mapping_validation,
            )
            (stage / "coverage-report.json").write_text(_json(report) + "\n", encoding="utf-8")
            query_schema = {
                "version": VERSION,
                "table": "resource_matrix",
                "primary_key": "source_identity",
                "stable_order": "source_identity ASC",
                "query_parameters": {
                    "query": (
                        "case-insensitive substring over source_identity, source_system_id, "
                        "family, kind, title, locator, claims, gaps and projections"
                    ),
                    "kind": "exact resource_kind filter",
                    "access_status": list(ACCESS_STATUSES),
                    "offset": {"type": "integer", "minimum": 0, "maximum": MAX_QUERY_OFFSET},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_QUERY_LIMIT},
                },
                "record_columns": [
                    "schema_version",
                    "source_identity",
                    "source_system_id",
                    "family",
                    "source_families",
                    "source_claimed_kinds",
                    "resource_kind",
                    "disposition",
                    "title_untrusted",
                    "canonical_locator",
                    "accounting_status",
                    "current_inventory_present",
                    "root_access_status",
                    "access_status",
                    "root_structure_status",
                    "current_revision_verified",
                    "declared_endpoint_count",
                    "tested_endpoint_count",
                    "declared_endpoints",
                    "tested_access",
                    "schema_coverage",
                    "semantic_gaps",
                    "existing_projection_ids",
                    "usecase_mappings",
                    "parent_refs",
                    "provenance",
                    "next_action",
                ],
                "disposition_enum": list(DISPOSITIONS),
                "access_status_enum": list(ACCESS_STATUSES),
                "max_offset": MAX_QUERY_OFFSET,
                "raw_data_retained": False,
                "graph_loaded_by_api": False,
            }
            (stage / "query-schema.json").write_text(_json(query_schema) + "\n", encoding="utf-8")

            records_path = stage / "resource-records.jsonl.gz"
            with gzip.open(records_path, "wt", encoding="utf-8", newline="\n") as stream:
                connection.row_factory = sqlite3.Row
                for row in connection.execute(
                    "SELECT * FROM resource_matrix ORDER BY source_identity"
                ):
                    stream.write(canonical_json_dumps(_row_to_record(row)))
                    stream.write("\n")
            family_path = stage / "family-queue.jsonl.gz"
            _write_jsonl_gzip(family_path, family_rows)

            # The graph and staging tables are validation-only.  Drop them
            # before publishing so the API cannot accidentally load the full
            # graph into memory or expose it through this index.
            connection.executescript(
                """
                DROP TABLE graph_edges;
                DROP TABLE graph_nodes;
                DROP TABLE family_membership;
                DROP TABLE socrata_test_evidence;
                DROP TABLE tested_endpoints;
                DROP TABLE relations;
                DROP TABLE join_stats;
                DROP TABLE semantic_stats;
                DROP TABLE schema_bindings;
                DROP TABLE schemas;
                DROP TABLE field_ownership;
                DROP TABLE current_registry;
                DROP TABLE root_fields;
                DROP TABLE root_resources;
                """
            )
            connection.commit()
            connection.execute("VACUUM")
            connection.commit()
            index_path = stage / "coverage-matrix.sqlite3"
            # VACUUM leaves the connection on the original work path; the
            # published filename is assigned after all writes are complete.
            connection.close()
            work_db_path.replace(index_path)
            connection = None  # type: ignore[assignment]

            independent_output_validation = _independent_output_check(
                index_path,
                records_path,
                expected_rows=root_count,
                expected_current_rows=current_validation["registry_records"],
            )
            artifact_paths = {
                "coverage-matrix.sqlite3": (index_path, None),
                "resource-records.jsonl.gz": (records_path, matrix_count),
                "family-queue.jsonl.gz": (family_path, len(family_rows)),
                "coverage-report.json": (stage / "coverage-report.json", None),
                "query-schema.json": (stage / "query-schema.json", None),
            }
            artifact_declarations = {
                name: {"sha256": sha256_file(path), "records": records}
                for name, (path, records) in artifact_paths.items()
            }
            output_artifacts = {
                name: {**declaration, "path": name}
                for name, declaration in artifact_declarations.items()
            }
            manifest_counts = {
                "root_resource_records": root_count,
                "current_registry_records": current_validation["registry_records"],
                "root_only_records": root_count - current_validation["registry_records"],
                "resource_matrix_records": matrix_count,
                "resource_records_jsonl": independent_output_validation["resource_records_jsonl"],
                "family_queue_records": len(family_rows),
                "sqlite_rows": independent_output_validation["sqlite_rows"],
                "by_access_status": report["counts"]["by_access_status"],
                "by_resource_kind": report["counts"]["by_resource_kind"],
                "by_disposition": report["counts"]["by_disposition"],
                "bound_projection_field_counts": mapping_validation["bound_field_counts"],
                "product_source_extension_count": mapping_validation["source_extensions_declared"],
            }
            manifest = {
                "version": VERSION,
                "accounting": report["accounting"],
                "inputs": input_artifact_receipts,
                "artifacts": artifact_declarations,
                "outputs": output_artifacts,
                "counts": manifest_counts,
                "ontology_mappings_sha256": mapping_validation["document_sha256"],
                "validation": {
                    **report["validation"],
                    "independent_output_check": independent_output_validation,
                },
                "query": {
                    "index_file": "coverage-matrix.sqlite3",
                    "records_file": "resource-records.jsonl.gz",
                    "family_queue_file": "family-queue.jsonl.gz",
                    "records": None,
                    "max_limit": MAX_QUERY_LIMIT,
                    "max_offset": MAX_QUERY_OFFSET,
                    "read_only": True,
                },
                "raw_rows_retained": False,
                "raw_values_retained": False,
                "raw_pii_retained": False,
                "semantic_auto_promoted": False,
                "root_manifest_pinned": False,
                "root_manifest_pin_policy": "actual_input_files_only",
            }
            (stage / "manifest.json").write_text(_json(manifest) + "\n", encoding="utf-8")
            output.mkdir(parents=True, exist_ok=True)
            for name in (
                "coverage-matrix.sqlite3",
                "resource-records.jsonl.gz",
                "family-queue.jsonl.gz",
                "coverage-report.json",
                "query-schema.json",
                "manifest.json",
            ):
                (stage / name).replace(output / name)
            return manifest
        finally:
            if connection is not None:
                connection.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expect-root-records", type=int, default=EXPECTED_ROOT_RECORDS)
    parser.add_argument("--expect-current-records", type=int, default=EXPECTED_CURRENT_RECORDS)
    args = parser.parse_args(argv)
    manifest = build(
        args.data,
        args.output,
        expected_root_records=args.expect_root_records,
        expected_current_records=args.expect_current_records,
    )
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
