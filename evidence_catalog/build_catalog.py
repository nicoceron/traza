#!/usr/bin/env python3
"""Build a value-evidence catalog and relationship graph from collected artifacts.

The pipeline deliberately treats source names, descriptions, publisher labels,
licenses, and declared data types as untrusted claims. Semantic candidates are
derived only from observed values, explicit reference contracts, or source
structure. Nothing is auto-merged or promoted to a canonical fact.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import math
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator

try:
    import duckdb
except ModuleNotFoundError:  # pure inference tests do not require the storage runtime
    duckdb = None  # type: ignore[assignment]

try:
    import pyarrow as pa
except ModuleNotFoundError:  # pure inference tests do not require the storage runtime
    pa = None  # type: ignore[assignment]


RULE_VERSION = "evidence-catalog/1.0.0"
ROW_CONTAINER_KEYS = {"rows", "sample_rows", "features", "records"}
CLAIM_KEYS = {
    "dataset_id",
    "study_id",
    "item_id",
    "source_id",
    "endpoint_id",
    "id",
    "name",
    "title",
    "source_name",
    "provider",
    "publisher",
    "owner",
    "license",
    "category",
    "description",
    "purpose",
    "source_url",
    "service_url",
    "asset_url",
    "url",
}
EXTERNAL_ID_KEYS = (
    "dataset_id",
    "study_id",
    "item_id",
    "source_id",
    "endpoint_id",
    "service_url",
    "asset_url",
    "source_url",
    "url",
    "id",
)
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)
INTEGER_RE = re.compile(r"^[+-]?\d+$")
DECIMAL_RE = re.compile(r"^[+-]?(?:\d+[.,]\d+|\d+\.?\d*[eE][+-]?\d+)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_id(prefix: str, *parts: Any) -> str:
    payload = "\x1f".join(str(part) for part in parts)
    return f"{prefix}:{sha256_text(payload)[:24]}"


def json_path(parts: tuple[str, ...]) -> str:
    return "$" + "".join(f"[{part}]" if part.isdigit() else f".{part}" for part in parts)


def iter_row_collections(
    value: Any, path: tuple[str, ...] = (), depth: int = 0
) -> Iterator[tuple[tuple[str, ...], list[Any], dict[str, Any] | None]]:
    """Find explicit row containers without mistaking schema/metadata arrays for rows."""
    if depth > 10:
        return
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = path + (key,)
            if key in ROW_CONTAINER_KEYS and isinstance(child, list):
                yield child_path, child, value
                continue
            if isinstance(child, (dict, list)):
                yield from iter_row_collections(child, child_path, depth + 1)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            if isinstance(child, (dict, list)):
                yield from iter_row_collections(child, path + (str(index),), depth + 1)


def normalize_row(value: Any) -> dict[str, Any] | None:
    if isinstance(value, list):
        return {f"position_{index + 1:04d}": item for index, item in enumerate(value)}
    if isinstance(value, str) and "\t" in value and not value.lstrip().startswith("<"):
        return {
            f"position_{index + 1:04d}": item
            for index, item in enumerate(value.rstrip("\r\n").split("\t"))
        }
    if not isinstance(value, dict):
        return None
    attributes = value.get("attributes")
    if isinstance(attributes, dict):
        row = dict(attributes)
        if "geometry" in value:
            row["__source_geometry__"] = value["geometry"]
        return row
    return value


def parse_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not (INTEGER_RE.match(text) or DECIMAL_RE.match(text)):
        return None
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def infer_scalar_type(value: Any) -> str:
    if value is None or value == "":
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "decimal" if math.isfinite(value) else "non_finite_number"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if not isinstance(value, str):
        return "unknown"
    text = value.strip()
    if not text:
        return "null"
    lowered = text.casefold()
    if lowered in {"true", "false", "yes", "no", "si", "sí"}:
        return "boolean_token"
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return "url"
    if EMAIL_RE.match(text):
        return "email"
    if UUID_RE.match(text):
        return "uuid"
    if TIMESTAMP_RE.match(text):
        try:
            dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            return "timestamp"
        except ValueError:
            pass
    if DATE_RE.match(text):
        try:
            dt.date.fromisoformat(text)
            return "date"
        except ValueError:
            pass
    if INTEGER_RE.match(text):
        unsigned = text.lstrip("+-")
        if len(unsigned) > 1 and unsigned.startswith("0"):
            return "digit_code"
        return "integer"
    if DECIMAL_RE.match(text):
        return "decimal"
    return "text"


def combine_types(values: Iterable[Any]) -> tuple[str, Counter[str]]:
    counts = Counter(infer_scalar_type(value) for value in values)
    non_null = set(counts) - {"null"}
    if not non_null:
        return "unknown_no_values", counts
    if non_null <= {"integer", "decimal"}:
        return ("decimal" if "decimal" in non_null else "integer"), counts
    if non_null <= {"boolean", "boolean_token"}:
        return "boolean", counts
    if len(non_null) == 1:
        return next(iter(non_null)), counts
    return "mixed", counts


def confidence_from_count(count: int, *, base: float = 0.35, cap: float = 0.95) -> float:
    if count <= 0:
        return 0.0
    return round(min(cap, base + 0.1 * min(count, 6)), 3)


def safe_claim_value(value: Any, limit: int = 4000) -> str:
    text = value if isinstance(value, str) else canonical_json(value)
    return text[:limit]


def claim_candidates(record: dict[str, Any], adapter: str) -> list[tuple[str, Any, str]]:
    claims: list[tuple[str, Any, str]] = []
    for key in CLAIM_KEYS:
        if key in record and record[key] not in (None, "", [], {}):
            claims.append((key, record[key], f"$.{key}"))
    metadata = record.get("metadata")
    if isinstance(metadata, dict):
        for key in CLAIM_KEYS:
            if key in metadata and metadata[key] not in (None, "", [], {}):
                claims.append((f"metadata.{key}", metadata[key], f"$.metadata.{key}"))
    if adapter == "socrata":
        catalog = record.get("catalog") or {}
        for prefix, obj in (("catalog.resource", catalog.get("resource")), ("catalog.owner", catalog.get("owner"))):
            if isinstance(obj, dict):
                for key in ("name", "description", "id", "type", "display_name"):
                    if obj.get(key) not in (None, "", [], {}):
                        claims.append((f"{prefix}.{key}", obj[key], f"$.{prefix}.{key}"))
    return claims


def external_id_claim(record: dict[str, Any]) -> str | None:
    for key in EXTERNAL_ID_KEYS:
        value = record.get(key)
        if value not in (None, "", [], {}):
            return safe_claim_value(value, 1000)
    metadata = record.get("metadata")
    if isinstance(metadata, dict):
        for key in EXTERNAL_ID_KEYS:
            value = metadata.get(key)
            if value not in (None, "", [], {}):
                return safe_claim_value(value, 1000)
    return None


class EvidenceCatalogBuilder:
    def __init__(self, root: Path, output: Path, reference_values: dict[str, set[str]]):
        self.root = root
        self.output = output
        self.reference_values = reference_values
        self.artifacts: list[tuple[Any, ...]] = []
        self.assets: list[tuple[Any, ...]] = []
        self.tables: list[tuple[Any, ...]] = []
        self.columns: list[tuple[Any, ...]] = []
        self.claims: list[tuple[Any, ...]] = []
        self.assertions: list[tuple[Any, ...]] = []
        self.duplicates: list[tuple[Any, ...]] = []
        self.issues: list[tuple[Any, ...]] = []
        self.nodes: dict[str, tuple[Any, ...]] = {}
        self.edges: dict[str, tuple[Any, ...]] = {}
        self.table_fingerprints: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
        self.column_values: dict[str, list[Any]] = {}
        self.table_columns: dict[str, list[str]] = defaultdict(list)
        self.runtime_errors: list[str] = []

    def add_node(self, node_id: str, node_type: str, label_claim: str | None, evidence_status: str) -> None:
        self.nodes[node_id] = (node_id, node_type, label_claim, evidence_status)

    def add_edge(
        self,
        from_node: str,
        edge_type: str,
        to_node: str,
        confidence: float,
        status: str,
        evidence_hash: str,
        auto_usable: bool,
    ) -> None:
        edge_id = stable_id("edge", from_node, edge_type, to_node, evidence_hash)
        self.edges[edge_id] = (
            edge_id,
            from_node,
            edge_type,
            to_node,
            confidence,
            status,
            evidence_hash,
            auto_usable,
        )

    def add_issue(self, subject_id: str, code: str, severity: str, detail: str, locator: str) -> None:
        issue_id = stable_id("issue", subject_id, code, detail, locator)
        self.issues.append((issue_id, subject_id, code, severity, detail[:4000], locator))

    def add_assertion(
        self,
        subject_id: str,
        predicate: str,
        object_id: str,
        confidence: float,
        evidence_count: int,
        evidence_hash: str,
        locator: str,
    ) -> None:
        assertion_id = stable_id("assertion", subject_id, predicate, object_id, evidence_hash)
        self.assertions.append(
            (
                assertion_id,
                subject_id,
                predicate,
                object_id,
                confidence,
                evidence_count,
                evidence_hash,
                locator,
                "machine_candidate",
                False,
                RULE_VERSION,
            )
        )
        self.add_node(object_id, "concept", object_id.removeprefix("concept:"), "reference_or_rule")
        self.add_edge(
            subject_id,
            "CANDIDATE_MATCHES",
            object_id,
            confidence,
            "machine_candidate",
            evidence_hash,
            False,
        )

    def process_contract(self, contract: dict[str, Any]) -> None:
        for entry in contract["artifacts"]:
            self.process_artifact(entry)
        self.finish_duplicates()

    def process_artifact(self, entry: dict[str, Any]) -> None:
        path = (self.root / entry["path"]).resolve()
        if not path.exists():
            artifact_id = stable_id("artifact-missing", entry["path"])
            self.artifacts.append(
                (artifact_id, entry["family"], entry["role"], str(path), None, None, entry["adapter"], 0, 1)
            )
            self.add_issue(artifact_id, "INPUT_MISSING", "error", "Configured artifact is missing", str(path))
            return
        file_hash = sha256_file(path)
        artifact_id = f"artifact:sha256:{file_hash}"
        self.add_node(artifact_id, "source_artifact", path.name, "content_addressed")
        if entry["adapter"] == "artifact_only":
            self.artifacts.append(
                (artifact_id, entry["family"], entry["role"], str(path), file_hash, path.stat().st_size, entry["adapter"], 0, 0)
            )
            return

        records_seen = 0
        parse_errors = 0
        opener = gzip.open if path.suffix == ".gz" else path.open
        try:
            with opener(path, "rt", encoding="utf-8") as handle:
                for ordinal, line in enumerate(handle):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError as exc:
                        parse_errors += 1
                        self.add_issue(
                            artifact_id,
                            "JSON_RECORD_INVALID",
                            "error",
                            f"record={ordinal}; {type(exc).__name__}: {exc}",
                            f"{path}#record={ordinal}",
                        )
                        continue
                    if not isinstance(record, dict):
                        parse_errors += 1
                        self.add_issue(
                            artifact_id,
                            "JSON_RECORD_NOT_OBJECT",
                            "error",
                            f"record={ordinal}; observed={type(record).__name__}",
                            f"{path}#record={ordinal}",
                        )
                        continue
                    records_seen += 1
                    self.process_record(entry, artifact_id, path, ordinal, record)
        except Exception as exc:  # retain artifact-level failure and continue
            parse_errors += 1
            self.runtime_errors.append(f"{path}: {type(exc).__name__}: {exc}")
            self.add_issue(artifact_id, "ARTIFACT_READ_FAILED", "error", f"{type(exc).__name__}: {exc}", str(path))
        self.artifacts.append(
            (
                artifact_id,
                entry["family"],
                entry["role"],
                str(path),
                file_hash,
                path.stat().st_size,
                entry["adapter"],
                records_seen,
                parse_errors,
            )
        )

    def process_record(
        self,
        entry: dict[str, Any],
        artifact_id: str,
        path: Path,
        ordinal: int,
        record: dict[str, Any],
    ) -> None:
        record_hash = sha256_text(canonical_json(record))
        source_id = external_id_claim(record)
        if entry["adapter"] == "socrata" and record.get("dataset_id"):
            asset_id = f"asset:socrata:datos.gov.co:{record['dataset_id']}"
        else:
            asset_id = stable_id("asset", artifact_id, ordinal, record_hash)
        locator = f"{path}#record={ordinal}"
        self.add_node(asset_id, entry["record_kind"], source_id, "source_record")
        self.add_edge(artifact_id, "CONTAINS_RECORD", asset_id, 1.0, "observed_structure", record_hash, True)

        for claim_kind, claim_value, claim_path in claim_candidates(record, entry["adapter"]):
            claim_text = safe_claim_value(claim_value)
            claim_id = stable_id("claim", asset_id, claim_kind, claim_text, claim_path)
            self.claims.append(
                (claim_id, asset_id, claim_kind, claim_text, f"{locator}{claim_path}", False)
            )

        collections = list(iter_row_collections(record))
        total_rows = 0
        total_cells = 0
        for table_ordinal, (parts, raw_rows, parent) in enumerate(collections):
            row_count, cell_count = self.process_table(
                entry,
                asset_id,
                path,
                ordinal,
                table_ordinal,
                parts,
                raw_rows,
                parent,
                record,
            )
            total_rows += row_count
            total_cells += cell_count
        evidence_status = "observed_rows" if total_rows else "metadata_or_structure_only"
        if not collections:
            self.add_issue(asset_id, "NO_ROW_CONTAINER_OBSERVED", "info", "No explicit row/sample container found", locator)
        elif total_rows < 3:
            self.add_issue(
                asset_id,
                "INSUFFICIENT_VALUE_EVIDENCE",
                "warning",
                f"Only {total_rows} observed row(s) across {len(collections)} table container(s)",
                locator,
            )
        self.assets.append(
            (
                asset_id,
                artifact_id,
                entry["family"],
                entry["role"],
                entry["record_kind"],
                ordinal,
                record_hash,
                source_id,
                locator,
                len(collections),
                total_rows,
                total_cells,
                evidence_status,
            )
        )

    def declared_columns(self, entry: dict[str, Any], record: dict[str, Any], parent: dict[str, Any] | None) -> list[dict[str, Any]]:
        if entry["adapter"] == "socrata":
            metadata = record.get("metadata") or {}
            columns = metadata.get("columns")
            return columns if isinstance(columns, list) else []
        if isinstance(parent, dict):
            metadata = parent.get("metadata")
            if isinstance(metadata, dict) and isinstance(metadata.get("fields"), list):
                return metadata["fields"]
            if isinstance(parent.get("fields"), list):
                return parent["fields"]
            if isinstance(parent.get("columns"), list):
                return parent["columns"]
        return []

    def process_table(
        self,
        entry: dict[str, Any],
        asset_id: str,
        artifact_path: Path,
        record_ordinal: int,
        table_ordinal: int,
        parts: tuple[str, ...],
        raw_rows: list[Any],
        parent: dict[str, Any] | None,
        record: dict[str, Any],
    ) -> tuple[int, int]:
        path_text = json_path(parts)
        table_id = stable_id("table", asset_id, table_ordinal, path_text)
        locator = f"{artifact_path}#record={record_ordinal}&path={path_text}"
        self.add_node(table_id, "observed_table", path_text, "observed_structure")
        self.add_edge(asset_id, "HAS_TABLE", table_id, 1.0, "observed_structure", sha256_text(locator), True)

        rows = [row for item in raw_rows if (row := normalize_row(item)) is not None]
        non_object_rows = len(raw_rows) - len(rows)
        if non_object_rows:
            self.add_issue(
                table_id,
                "NON_OBJECT_SAMPLE_ROWS",
                "warning",
                f"{non_object_rows} row item(s) were not objects and were excluded from column profiling",
                locator,
            )

        observed_fields: list[str] = []
        seen_fields: set[str] = set()
        for row in rows:
            for key in row:
                key_text = str(key)
                if key_text not in seen_fields:
                    seen_fields.add(key_text)
                    observed_fields.append(key_text)

        declarations = self.declared_columns(entry, record, parent)
        declared_by_field: dict[str, dict[str, Any]] = {}
        declaration_order: list[str] = []
        for declaration in declarations:
            if not isinstance(declaration, dict):
                continue
            field = declaration.get("fieldName") or declaration.get("name")
            if field is None:
                continue
            field = str(field)
            if field not in declared_by_field:
                declared_by_field[field] = declaration
                declaration_order.append(field)

        fields = declaration_order + [field for field in observed_fields if field not in declared_by_field]
        row_hashes: list[str] = []
        non_null_cells = 0
        for row in rows:
            canonical_cells = []
            for value in row.values():
                if value not in (None, ""):
                    non_null_cells += 1
                    canonical_cells.append(canonical_json(value))
            row_hashes.append(sha256_text("\x1e".join(sorted(canonical_cells))))
        row_fingerprint = sha256_text("\x1f".join(sorted(row_hashes))) if row_hashes else sha256_text("empty")

        observed_type_signature: list[str] = []
        column_ids: list[str] = []
        numeric_profiles: list[tuple[str, list[float]]] = []
        for index, field in enumerate(fields):
            declaration = declared_by_field.get(field, {})
            values = [row.get(field) for row in rows]
            non_null_values = [value for value in values if value not in (None, "")]
            observed_type, type_counts = combine_types(values)
            observed_type_signature.append(observed_type)
            value_hashes = [sha256_text(canonical_json(value)) for value in non_null_values]
            value_fingerprint = sha256_text("\x1f".join(sorted(value_hashes))) if value_hashes else sha256_text("no-values")
            distinct_count = len(set(value_hashes))
            lengths = [len(str(value)) for value in non_null_values]
            column_id = stable_id("column", table_id, index, field)
            column_ids.append(column_id)
            self.table_columns[table_id].append(column_id)
            self.column_values[column_id] = non_null_values
            claim_name = declaration.get("name") or declaration.get("alias")
            declared_type = declaration.get("dataTypeName") or declaration.get("type")
            claim_description = declaration.get("description")
            evidence_status = "observed_values" if non_null_values else "declared_or_empty"
            inference_confidence = confidence_from_count(len(non_null_values), cap=0.9)
            self.columns.append(
                (
                    column_id,
                    table_id,
                    index,
                    field,
                    safe_claim_value(claim_name) if claim_name is not None else None,
                    safe_claim_value(declared_type) if declared_type is not None else None,
                    safe_claim_value(claim_description) if claim_description is not None else None,
                    observed_type,
                    len(non_null_values),
                    distinct_count,
                    value_fingerprint,
                    min(lengths) if lengths else None,
                    max(lengths) if lengths else None,
                    inference_confidence,
                    evidence_status,
                )
            )
            self.add_node(column_id, "column", field, evidence_status)
            self.add_edge(table_id, "HAS_COLUMN", column_id, 1.0, "observed_or_declared_structure", value_fingerprint, bool(non_null_values))

            for kind, value in (
                ("source_field_locator", field),
                ("declared_name", claim_name),
                ("declared_type", declared_type),
                ("declared_description", claim_description),
            ):
                if value not in (None, ""):
                    claim_text = safe_claim_value(value)
                    claim_id = stable_id("claim", column_id, kind, claim_text)
                    self.claims.append((claim_id, column_id, kind, claim_text, locator, False))

            if non_null_values:
                evidence_hash = sha256_text("\x1f".join(sorted(value_hashes)))
                self.add_assertion(
                    column_id,
                    "observed_type",
                    f"concept:type:{observed_type}",
                    inference_confidence,
                    len(non_null_values),
                    evidence_hash,
                    locator,
                )
                self.add_value_semantics(column_id, non_null_values, observed_type, evidence_hash, locator)
                numbers = [parse_number(value) for value in non_null_values]
                if numbers and all(number is not None for number in numbers):
                    numeric_profiles.append((column_id, [float(number) for number in numbers if number is not None]))

            if field in observed_fields and field not in declared_by_field and declarations:
                self.add_issue(
                    column_id,
                    "OBSERVED_FIELD_NOT_DECLARED",
                    "warning",
                    "Observed row field has no matching declared schema field",
                    locator,
                )
            if field in declared_by_field and not non_null_values:
                self.add_issue(
                    column_id,
                    "COLUMN_WITHOUT_VALUE_EVIDENCE",
                    "info",
                    "Declared column had no non-null value in the collected rows",
                    locator,
                )
            if declared_type and non_null_values and not self.declared_type_compatible(str(declared_type), observed_type):
                self.add_issue(
                    column_id,
                    "DECLARED_TYPE_SUSPECT",
                    "warning",
                    f"Untrusted declared type {declared_type!r} conflicts with observed type {observed_type!r}",
                    locator,
                )

        structural_fingerprint = sha256_text(canonical_json(sorted(observed_type_signature)))
        self.tables.append(
            (
                table_id,
                asset_id,
                path_text,
                len(rows),
                non_null_cells,
                len(fields),
                row_fingerprint,
                structural_fingerprint,
                locator,
                "collected_rows_not_full_table",
            )
        )
        if len(rows) >= 2 and non_null_cells >= 6:
            self.table_fingerprints[row_fingerprint].append((table_id, len(rows), non_null_cells))
        self.add_coordinate_pair_candidates(table_id, numeric_profiles, locator)
        return len(rows), non_null_cells

    @staticmethod
    def declared_type_compatible(declared: str, observed: str) -> bool:
        lowered = declared.casefold()
        if observed.startswith("unknown"):
            return True
        if lowered in {"number", "integer", "double", "esrifieldtypedouble", "esrifieldtypeinteger", "esrifieldtypesmallinteger", "esrifieldtypeoid"}:
            return observed in {"integer", "decimal", "digit_code"}
        if lowered in {"calendar_date", "date", "datetime", "esrifieldtypedate"}:
            return observed in {"date", "timestamp"}
        if lowered in {"checkbox", "boolean"}:
            return observed == "boolean"
        if lowered in {"url"}:
            return observed == "url"
        if lowered in {"text", "esrifieldtypestring"}:
            return observed in {"text", "digit_code", "url", "email", "uuid", "boolean"}
        return True

    def add_value_semantics(
        self,
        column_id: str,
        values: list[Any],
        observed_type: str,
        evidence_hash: str,
        locator: str,
    ) -> None:
        normalized = [str(value).strip() for value in values]
        for concept, reference_set in self.reference_values.items():
            if normalized and all(value in reference_set for value in normalized):
                self.add_assertion(
                    column_id,
                    "matches_reference_values",
                    concept,
                    confidence_from_count(len(normalized), base=0.45),
                    len(normalized),
                    evidence_hash,
                    locator,
                )
        if normalized and all(re.fullmatch(r"\d{4}", value) and 1900 <= int(value) <= dt.date.today().year + 1 for value in normalized):
            self.add_assertion(
                column_id,
                "candidate_semantic_role",
                "concept:time:calendar_year",
                confidence_from_count(len(normalized), base=0.4, cap=0.85),
                len(normalized),
                evidence_hash,
                locator,
            )
        if observed_type in {"date", "timestamp", "url", "email", "uuid"}:
            self.add_assertion(
                column_id,
                "candidate_semantic_role",
                f"concept:value_kind:{observed_type}",
                confidence_from_count(len(normalized), base=0.55),
                len(normalized),
                evidence_hash,
                locator,
            )
        if observed_type == "email":
            self.add_issue(
                column_id,
                "POTENTIAL_PERSONAL_DATA_EMAIL",
                "high",
                "Observed values match email syntax; no raw values were copied into the derived catalog",
                locator,
            )

    def add_coordinate_pair_candidates(
        self, table_id: str, numeric_profiles: list[tuple[str, list[float]]], locator: str
    ) -> None:
        longitude = [item for item in numeric_profiles if item[1] and all(-82.5 <= value <= -66.0 for value in item[1])]
        latitude = [item for item in numeric_profiles if item[1] and all(-5.0 <= value <= 14.5 for value in item[1])]
        for lon_id, lon_values in longitude:
            for lat_id, lat_values in latitude:
                if lon_id == lat_id or len(lon_values) != len(lat_values):
                    continue
                evidence_hash = sha256_text(canonical_json([lon_values, lat_values]))
                pair_id = stable_id("coordinate-pair", table_id, lon_id, lat_id)
                self.add_node(pair_id, "semantic_candidate", "Colombia coordinate pair", "value_range_candidate")
                confidence = confidence_from_count(len(lon_values), base=0.55, cap=0.9)
                self.add_edge(lon_id, "CANDIDATE_LONGITUDE_IN", pair_id, confidence, "machine_candidate", evidence_hash, False)
                self.add_edge(lat_id, "CANDIDATE_LATITUDE_IN", pair_id, confidence, "machine_candidate", evidence_hash, False)
                self.add_edge(pair_id, "CANDIDATE_COORDINATE_SYSTEM", "concept:geo:wgs84_or_decimal_degrees", confidence, "machine_candidate", evidence_hash, False)
                self.add_node("concept:geo:wgs84_or_decimal_degrees", "concept", "WGS84 or decimal degrees", "rule_candidate")

    def finish_duplicates(self) -> None:
        for fingerprint, members in self.table_fingerprints.items():
            if len(members) < 2:
                continue
            if len(members) > 50:
                for table_id, _, _ in members:
                    self.add_issue(
                        table_id,
                        "DUPLICATE_CLUSTER_TOO_LARGE",
                        "warning",
                        f"Value fingerprint matched {len(members)} sampled tables; pair expansion suppressed",
                        "derived:sample-value-fingerprint",
                    )
                continue
            for left_index, (left_id, left_rows, left_cells) in enumerate(members):
                for right_id, right_rows, right_cells in members[left_index + 1 :]:
                    evidence_strength = min(left_rows, right_rows, left_cells // 3, right_cells // 3)
                    confidence = confidence_from_count(evidence_strength, base=0.35, cap=0.78)
                    candidate_id = stable_id("duplicate", left_id, right_id, fingerprint)
                    self.duplicates.append(
                        (
                            candidate_id,
                            left_id,
                            right_id,
                            "sample_value_multiset_exact",
                            confidence,
                            fingerprint,
                            False,
                            "review_required",
                        )
                    )
                    self.add_edge(left_id, "POSSIBLE_DUPLICATE", right_id, confidence, "review_required", fingerprint, False)

    def write(self) -> dict[str, Any]:
        if duckdb is None or pa is None:
            raise RuntimeError(
                "DuckDB and PyArrow are required to write catalog artifacts. Run with "
                "`uv run --no-project --with duckdb==1.5.5 --with pyarrow==22.0.0`."
            )
        self.output.mkdir(parents=True, exist_ok=True)
        database_path = self.output / "catalog.duckdb"
        if database_path.exists():
            database_path.unlink()
        connection = duckdb.connect(str(database_path))
        schemas = {
            "artifacts": "artifact_id VARCHAR, family VARCHAR, role VARCHAR, path VARCHAR, sha256 VARCHAR, bytes BIGINT, adapter VARCHAR, records_seen BIGINT, parse_errors BIGINT",
            "assets": "asset_id VARCHAR, artifact_id VARCHAR, family VARCHAR, role VARCHAR, record_kind VARCHAR, record_ordinal BIGINT, record_sha256 VARCHAR, source_external_id_claim VARCHAR, evidence_locator VARCHAR, table_count BIGINT, observed_row_count BIGINT, observed_non_null_cells BIGINT, evidence_status VARCHAR",
            "tables": "table_id VARCHAR, asset_id VARCHAR, json_path VARCHAR, observed_row_count BIGINT, observed_non_null_cells BIGINT, observed_column_count BIGINT, row_fingerprint VARCHAR, structural_fingerprint VARCHAR, evidence_locator VARCHAR, sample_scope VARCHAR",
            "columns": "column_id VARCHAR, table_id VARCHAR, ordinal BIGINT, source_field_locator VARCHAR, metadata_claim_name VARCHAR, metadata_claim_declared_type VARCHAR, metadata_claim_description VARCHAR, observed_type VARCHAR, observed_non_null_count BIGINT, observed_distinct_count BIGINT, observed_value_fingerprint VARCHAR, min_length BIGINT, max_length BIGINT, inference_confidence DOUBLE, evidence_status VARCHAR",
            "untrusted_claims": "claim_id VARCHAR, subject_id VARCHAR, claim_kind VARCHAR, claim_value VARCHAR, claim_source VARCHAR, trusted BOOLEAN",
            "semantic_assertions": "assertion_id VARCHAR, subject_id VARCHAR, predicate VARCHAR, object_id VARCHAR, confidence DOUBLE, evidence_count BIGINT, evidence_hash VARCHAR, evidence_locator VARCHAR, status VARCHAR, auto_usable BOOLEAN, rule_version VARCHAR",
            "duplicate_candidates": "candidate_id VARCHAR, left_table_id VARCHAR, right_table_id VARCHAR, match_kind VARCHAR, confidence DOUBLE, evidence_hash VARCHAR, auto_merge BOOLEAN, status VARCHAR",
            "issues": "issue_id VARCHAR, subject_id VARCHAR, code VARCHAR, severity VARCHAR, detail VARCHAR, evidence_locator VARCHAR",
            "graph_nodes": "node_id VARCHAR, node_type VARCHAR, label_claim VARCHAR, evidence_status VARCHAR",
            "graph_edges": "edge_id VARCHAR, from_node VARCHAR, edge_type VARCHAR, to_node VARCHAR, confidence DOUBLE, status VARCHAR, evidence_hash VARCHAR, auto_usable BOOLEAN",
        }
        rows = {
            "artifacts": self.artifacts,
            "assets": self.assets,
            "tables": self.tables,
            "columns": self.columns,
            "untrusted_claims": self.claims,
            "semantic_assertions": self.assertions,
            "duplicate_candidates": self.duplicates,
            "issues": self.issues,
            "graph_nodes": list(self.nodes.values()),
            "graph_edges": list(self.edges.values()),
        }
        for name, schema in schemas.items():
            connection.execute(f"CREATE TABLE {name} ({schema})")
            if rows[name]:
                column_names = [part.strip().split()[0] for part in schema.split(",")]
                for offset in range(0, len(rows[name]), 100_000):
                    batch = rows[name][offset : offset + 100_000]
                    arrow_table = pa.table(
                        {
                            column_name: [row[index] for row in batch]
                            for index, column_name in enumerate(column_names)
                        }
                    )
                    connection.register("_catalog_batch", arrow_table)
                    connection.execute(f"INSERT INTO {name} SELECT * FROM _catalog_batch")
                    connection.unregister("_catalog_batch")
            parquet_path = (self.output / f"{name}.parquet").as_posix().replace("'", "''")
            connection.execute(f"COPY {name} TO '{parquet_path}' (FORMAT PARQUET, COMPRESSION ZSTD)")

        connection.execute(
            """
            CREATE VIEW trusted_structural_edges AS
            SELECT * FROM graph_edges
            WHERE status IN ('observed_structure', 'observed_or_declared_structure')
              AND auto_usable = TRUE
            """
        )
        connection.execute(
            """
            CREATE VIEW review_queue AS
            SELECT subject_id, code AS reason, severity, detail, evidence_locator FROM issues
            UNION ALL
            SELECT subject_id, predicate || ' -> ' || object_id, 'candidate',
                   'confidence=' || CAST(confidence AS VARCHAR), evidence_locator
            FROM semantic_assertions WHERE status = 'machine_candidate'
            UNION ALL
            SELECT left_table_id, 'possible_duplicate -> ' || right_table_id, 'candidate',
                   'confidence=' || CAST(confidence AS VARCHAR), evidence_hash
            FROM duplicate_candidates WHERE status = 'review_required'
            """
        )
        counts = {
            name: connection.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            for name in schemas
        }
        integrity = {
            "orphan_tables": connection.execute(
                "SELECT count(*) FROM tables t LEFT JOIN assets a USING(asset_id) WHERE a.asset_id IS NULL"
            ).fetchone()[0],
            "orphan_columns": connection.execute(
                "SELECT count(*) FROM columns c LEFT JOIN tables t USING(table_id) WHERE t.table_id IS NULL"
            ).fetchone()[0],
            "orphan_edges": connection.execute(
                """
                SELECT count(*) FROM graph_edges e
                LEFT JOIN graph_nodes f ON e.from_node=f.node_id
                LEFT JOIN graph_nodes t ON e.to_node=t.node_id
                WHERE f.node_id IS NULL OR t.node_id IS NULL
                """
            ).fetchone()[0],
            "trusted_semantic_edges": connection.execute(
                "SELECT count(*) FROM graph_edges WHERE edge_type='CANDIDATE_MATCHES' AND auto_usable=TRUE"
            ).fetchone()[0],
            "auto_merged_duplicates": connection.execute(
                "SELECT count(*) FROM duplicate_candidates WHERE auto_merge=TRUE"
            ).fetchone()[0],
        }
        connection.execute("CHECKPOINT")
        connection.close()

        output_hashes = {
            path.name: sha256_file(path)
            for path in sorted(self.output.glob("*.parquet"))
        }
        manifest = {
            "contract_version": 1,
            "rule_version": RULE_VERSION,
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "policy": {
                "source_names_and_metadata_trusted": False,
                "declared_types_trusted": False,
                "automatic_semantic_promotion": False,
                "automatic_duplicate_merge": False,
                "raw_values_copied_to_catalog": False,
                "semantic_evidence": ["observed_values", "explicit_reference_contract", "observed_structure"],
            },
            "counts": counts,
            "integrity": integrity,
            "runtime": {
                "python": sys.version.split()[0],
                "duckdb": duckdb.__version__,
                "pyarrow": pa.__version__,
            },
            "runtime_errors": self.runtime_errors,
            "outputs": output_hashes,
        }
        manifest_path = self.output / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return manifest


def fetch_reference_values(
    contract_path: Path, output: Path, offline: bool
) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    raw_dir = output / "raw_reference"
    raw_dir.mkdir(parents=True, exist_ok=True)
    concept_values: dict[str, set[str]] = defaultdict(set)
    manifest: list[dict[str, Any]] = []
    for reference in contract["references"]:
        dataset_id = reference["dataset_id"]
        raw_path = raw_dir / f"{dataset_id}.json"
        status = "cached"
        error = None
        if not raw_path.exists() and not offline:
            parsed = urllib.parse.urlparse(reference["url"])
            if parsed.scheme != "https" or parsed.hostname != "www.datos.gov.co":
                raise ValueError(f"Reference URL outside allowlist: {reference['url']}")
            request = urllib.request.Request(
                reference["url"],
                headers={"Accept": "application/json", "User-Agent": "col-data-engine-evidence-catalog/1.0"},
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    payload = response.read()
                json.loads(payload)
                temporary = raw_path.with_suffix(".json.tmp")
                temporary.write_bytes(payload)
                temporary.replace(raw_path)
                status = "fetched"
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                status = "failed"
        if raw_path.exists():
            try:
                rows = json.loads(raw_path.read_text(encoding="utf-8"))
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    for field, concept in reference["fields"].items():
                        value = row.get(field)
                        if value not in (None, ""):
                            concept_values[concept].add(str(value).strip())
                manifest.append(
                    {
                        "dataset_id": dataset_id,
                        "url": reference["url"],
                        "status": status,
                        "raw_path": str(raw_path),
                        "sha256": sha256_file(raw_path),
                        "rows": len(rows),
                        "error": error,
                    }
                )
            except Exception as exc:
                manifest.append(
                    {
                        "dataset_id": dataset_id,
                        "url": reference["url"],
                        "status": "invalid_cache",
                        "raw_path": str(raw_path),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
        else:
            manifest.append(
                {
                    "dataset_id": dataset_id,
                    "url": reference["url"],
                    "status": "offline_missing" if offline else status,
                    "raw_path": str(raw_path),
                    "error": error,
                }
            )
    (output / "reference_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return concept_values, manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--contract", type=Path, default=Path(__file__).with_name("input_contract.json")
    )
    parser.add_argument(
        "--reference-contract",
        type=Path,
        default=Path(__file__).with_name("reference_contract.json"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    reference_values, reference_manifest = fetch_reference_values(
        args.reference_contract, output, args.offline
    )
    builder = EvidenceCatalogBuilder(root, output, reference_values)
    builder.process_contract(contract)
    manifest = builder.write()
    manifest["reference_manifest"] = reference_manifest
    manifest["input_contract_sha256"] = sha256_file(args.contract)
    manifest["reference_contract_sha256"] = sha256_file(args.reference_contract)
    manifest["builder_sha256"] = sha256_file(Path(__file__))
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(output), **manifest["counts"], "integrity": manifest["integrity"]}, indent=2))
    return 0 if not builder.runtime_errors and not any(manifest["integrity"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
