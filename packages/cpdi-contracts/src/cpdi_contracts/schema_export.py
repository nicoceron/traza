"""Deterministic JSON Schema and PyArrow schema export for cpdi-contracts.

This module generates canonical, reproducible schema artifacts:

* JSON Schema files under ``contracts/jsonschema/<ModelName>.json`` for every
  public Pydantic model, with sorted keys and stable ``$defs``.
* PyArrow schema files under ``contracts/arrow/<table_name>.json`` for
  representative table contracts, plus a ``manifest.json`` tracking hashes.

All outputs are deterministic: the same inputs always produce byte-identical
files (and therefore identical hashes) on repeated runs.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pyarrow as pa
from pydantic import BaseModel, TypeAdapter

import cpdi_contracts
from cpdi_contracts import ColumnContract, TableContract
from cpdi_contracts.r1 import SERIALIZED_SYMBOLS

# ---------------------------------------------------------------------------
# Model discovery
# ---------------------------------------------------------------------------


def iter_contract_models() -> list[type[BaseModel]]:
    """Return every public Pydantic model exported by ``cpdi_contracts``.

    Models are returned sorted by name with duplicates (aliases such as
    ``RawObjectReference``/``ObjectRef``) removed so each class is emitted once.
    """
    seen: set[type[BaseModel]] = set()
    models: list[type[BaseModel]] = []
    for name in cpdi_contracts.__all__:
        obj = getattr(cpdi_contracts, name, None)
        if not isinstance(obj, type):
            continue
        if not issubclass(obj, BaseModel):
            continue
        if obj in seen:
            continue
        seen.add(obj)
        models.append(obj)
    models.sort(key=lambda m: m.__name__)
    return models


def iter_serialized_contracts() -> list[tuple[str, Any]]:
    """Return every registry-pinned P01 wire contract in deterministic order."""
    return [(name, getattr(cpdi_contracts, name)) for name in sorted(SERIALIZED_SYMBOLS)]


# ---------------------------------------------------------------------------
# Canonical serialization helpers
# ---------------------------------------------------------------------------


def _sort_recursive(value: Any) -> Any:
    """Return a copy of *value* with dict keys sorted recursively.

    List order is preserved (array order is semantically meaningful), but
    every mapping has its keys sorted alphabetically for stable output.
    """
    if isinstance(value, dict):
        return {key: _sort_recursive(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_sort_recursive(item) for item in value]
    return value


def canonical_schema_json(schema: dict[str, Any]) -> bytes:
    """Serialize a schema dict to canonical, deterministic JSON bytes.

    Keys are sorted recursively, indentation is two spaces, and a trailing
    newline is appended so the file is stable on disk.
    """
    sorted_schema = _sort_recursive(schema)
    return (json.dumps(sorted_schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def schema_sha256(schema: dict[str, Any]) -> str:
    """Return the SHA-256 hex digest of the canonical schema serialization."""
    return hashlib.sha256(canonical_schema_json(schema)).hexdigest()


# ---------------------------------------------------------------------------
# JSON Schema generation
# ---------------------------------------------------------------------------


def model_to_json_schema(model: Any) -> dict[str, Any]:
    """Return the canonical JSON schema dict for a model or type alias.

    Uses Pydantic's ``model_json_schema()`` with ``mode="serialization"`` so
    the schema reflects the wire format. The result is recursively key-sorted
    for deterministic output.
    """
    raw = TypeAdapter(model).json_schema(mode="serialization")
    return _sort_recursive(raw)  # type: ignore[return-value]


def generate_json_schemas(output_dir: Path) -> dict[str, Path]:
    """Write one JSON schema file per public model under *output_dir*.

    Args:
        output_dir: Directory to write ``<ModelName>.json`` files into.

    Returns:
        A mapping of model name to the written file path, sorted by name.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    expected_names = {f"{name}.json" for name in SERIALIZED_SYMBOLS}
    for stale_path in output_dir.glob("*.json"):
        if stale_path.name not in expected_names:
            stale_path.unlink()
    for name, contract in iter_serialized_contracts():
        schema = model_to_json_schema(contract)
        path = output_dir / f"{name}.json"
        path.write_bytes(canonical_schema_json(schema))
        written[name] = path
    return dict(sorted(written.items()))


def json_schema_directory_hash(output_dir: Path) -> str:
    """Return a stable SHA-256 over the concatenation of all schema files.

    Files are visited in sorted name order so the hash is deterministic across
    runs regardless of filesystem ordering.
    """
    output_dir = Path(output_dir)
    digest = hashlib.sha256()
    for path in sorted(output_dir.glob("*.json")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# PyArrow schema generation
# ---------------------------------------------------------------------------

LOGICAL_TYPE_TO_ARROW: dict[str, pa.DataType] = {
    "string": pa.string(),
    "str": pa.string(),
    "integer": pa.int64(),
    "int": pa.int64(),
    "int64": pa.int64(),
    "long": pa.int64(),
    "int32": pa.int32(),
    "int16": pa.int16(),
    "int8": pa.int8(),
    "uint32": pa.uint32(),
    "float": pa.float64(),
    "double": pa.float64(),
    "number": pa.float64(),
    "float64": pa.float64(),
    "float32": pa.float32(),
    "boolean": pa.bool_(),
    "bool": pa.bool_(),
    "date": pa.date32(),
    "datetime": pa.timestamp("us"),
    "timestamp": pa.timestamp("us"),
    "time": pa.time64("us"),
    "binary": pa.binary(),
    "decimal": pa.decimal128(38, 9),
}


def logical_type_to_arrow(logical_type: str) -> pa.DataType:
    """Map a ColumnContract ``logical_type`` string to a PyArrow data type.

    Unknown logical types fall back to ``pa.string()`` so generation never
    fails on an unmapped type name.
    """
    return LOGICAL_TYPE_TO_ARROW.get(logical_type, pa.string())


def column_to_arrow_field(column: ColumnContract) -> pa.Field:
    """Convert a :class:`ColumnContract` to a PyArrow field."""
    return pa.field(
        column.name, logical_type_to_arrow(column.logical_type), nullable=column.nullable
    )


def table_contract_to_arrow_schema(contract: TableContract) -> pa.Schema:
    """Build a PyArrow schema from a :class:`TableContract`'s columns."""
    return pa.schema([column_to_arrow_field(col) for col in contract.columns])


def arrow_schema_to_dict(schema: pa.Schema) -> dict[str, Any]:
    """Serialize a PyArrow schema to a deterministic JSON-compatible dict."""
    return {
        "fields": [
            {
                "name": field.name,
                "type": str(field.type),
                "nullable": bool(field.nullable),
            }
            for field in schema
        ],
    }


def arrow_schema_hash(schema_dict: dict[str, Any]) -> str:
    """Return a stable SHA-256 over the canonical Arrow schema dict."""
    canonical = json.dumps(schema_dict, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


# ---------------------------------------------------------------------------
# Representative table contracts for Arrow export
# ---------------------------------------------------------------------------


def _column(
    name: str,
    logical_type: str,
    *,
    nullable: bool = False,
    description: str = "",
    **extra: Any,
) -> ColumnContract:
    payload: dict[str, Any] = {
        "name": name,
        "logical_type": logical_type,
        "nullable": nullable,
        "description": description,
    }
    payload.update(extra)
    return ColumnContract.model_validate(payload)


def representative_table_contracts() -> list[TableContract]:
    """Return representative table contracts used for Arrow schema export.

    These are deterministic fixtures covering the bronze, silver, and gold
    zones so the Arrow export has stable, meaningful schemas to materialize.
    """
    bronze = TableContract.model_validate(
        {
            "contract_id": "tc-bronze-socrata-assets",
            "contract_version": "1.0",
            "zone": "bronze",
            "table_name": "bronze.socrata_assets",
            "owner_package_id": "P09",
            "columns": [
                _column("asset_id", "string", description="Source asset identifier"),
                _column("revision_id", "string", description="Source revision identifier"),
                _column("retrieved_at", "timestamp", description="Fetch timestamp"),
                _column("raw_size_bytes", "integer", description="Raw payload size"),
                _column("status", "string", description="Revision status"),
            ],
            "key_columns": ["asset_id", "revision_id"],
            "partition_columns": [],
            "write_mode": "append",
            "source_dependencies": ["socrata-datos-gov-co"],
            "quality_rule_ids": [],
        }
    )
    silver = TableContract.model_validate(
        {
            "contract_id": "tc-silver-geography-units",
            "contract_version": "1.0",
            "zone": "silver",
            "table_name": "silver.geography_units",
            "owner_package_id": "P12",
            "columns": [
                _column("geography_id", "string", description="Geography identifier"),
                _column("scheme", "string", description="Geography scheme"),
                _column("code", "string", description="Geography code"),
                _column("name", "string", description="Geography display name"),
                _column("level", "string", description="Hierarchy level"),
                _column("valid_from", "date", nullable=True, description="Validity start"),
                _column("valid_to", "date", nullable=True, description="Validity end"),
            ],
            "key_columns": ["geography_id"],
            "partition_columns": ["scheme"],
            "write_mode": "replace_snapshot",
            "source_dependencies": ["geography-versions"],
            "quality_rule_ids": [],
        }
    )
    gold = TableContract.model_validate(
        {
            "contract_id": "tc-gold-metric-observations",
            "contract_version": "1.0",
            "zone": "gold",
            "table_name": "gold.metric_observations",
            "owner_package_id": "P13",
            "columns": [
                _column("metric_version_id", "string", description="Metric version identifier"),
                _column("query_execution_id", "string", description="Query execution id"),
                _column("geography_id", "string", nullable=True, description="Geography target"),
                _column("value", "double", nullable=True, description="Observed value"),
                _column("as_of", "date", description="Observation date"),
            ],
            "key_columns": ["metric_version_id", "query_execution_id"],
            "partition_columns": ["as_of"],
            "write_mode": "merge",
            "source_dependencies": ["metric-versions"],
            "quality_rule_ids": [],
        }
    )
    return [bronze, silver, gold]


def generate_arrow_schemas(output_dir: Path) -> dict[str, Path]:
    """Write PyArrow schema files and a manifest under *output_dir*.

    Each table contract produces ``<table_name>.json`` (dots replaced with
    underscores) plus a ``manifest.json`` mapping table names to their schema
    file and hash. Output is fully deterministic across runs.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    manifest_entries: list[dict[str, Any]] = []

    for contract in representative_table_contracts():
        schema = table_contract_to_arrow_schema(contract)
        schema_dict = arrow_schema_to_dict(schema)
        schema_hash = arrow_schema_hash(schema_dict)
        file_name = f"{contract.table_name.replace('.', '_')}.json"
        file_path = output_dir / file_name
        file_path.write_bytes(
            (json.dumps(schema_dict, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
                "utf-8"
            )
        )
        written[contract.table_name] = file_path
        manifest_entries.append(
            {
                "table_name": contract.table_name,
                "table_contract_id": str(contract.contract_id),
                "table_contract_version": contract.contract_version,
                "zone": contract.zone,
                "schema_file": file_name,
                "schema_hash": schema_hash,
                "field_count": len(schema),
            }
        )

    manifest_entries.sort(key=lambda entry: entry["table_name"])
    manifest = {
        "contract_version": cpdi_contracts.CONTRACT_VERSION,
        "schemas": manifest_entries,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_bytes(
        (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    )
    written["manifest.json"] = manifest_path
    return dict(sorted(written.items()))


def arrow_directory_hash(output_dir: Path) -> str:
    """Return a stable SHA-256 over all Arrow schema files (incl. manifest)."""
    output_dir = Path(output_dir)
    digest = hashlib.sha256()
    for path in sorted(output_dir.glob("*.json")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
