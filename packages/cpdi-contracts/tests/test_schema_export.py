"""Tests for deterministic JSON Schema and PyArrow schema export."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa

from cpdi_contracts.schema_export import (
    arrow_directory_hash,
    arrow_schema_hash,
    arrow_schema_to_dict,
    canonical_schema_json,
    column_to_arrow_field,
    generate_arrow_schemas,
    generate_json_schemas,
    iter_contract_models,
    json_schema_directory_hash,
    logical_type_to_arrow,
    model_to_json_schema,
    representative_table_contracts,
    schema_sha256,
    table_contract_to_arrow_schema,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
JSONSCHEMA_DIR = REPO_ROOT / "contracts" / "jsonschema"
ARROW_DIR = REPO_ROOT / "contracts" / "arrow"


# ---------------------------------------------------------------------------
# Model discovery
# ---------------------------------------------------------------------------


def test_iter_contract_models_returns_unique_sorted_models() -> None:
    """Every public Pydantic model is discovered once, sorted by name."""
    models = iter_contract_models()
    names = [m.__name__ for m in models]
    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert len(models) >= 80


def test_iter_contract_models_excludes_aliases() -> None:
    """Aliases (RawObjectReference=ObjectRef, EvidenceRef=EvidenceReference) are deduped."""
    models = iter_contract_models()
    classes = {m for m in models}
    names = [m.__name__ for m in models]
    # ObjectRef appears once, not as both ObjectRef and RawObjectReference
    assert "ObjectRef" in names
    assert "RawObjectReference" not in names
    assert "EvidenceReference" in names
    assert "EvidenceRef" not in names
    assert all(c for c in classes)


# ---------------------------------------------------------------------------
# JSON Schema generation
# ---------------------------------------------------------------------------


def test_model_to_json_schema_is_sorted() -> None:
    """Generated schema dicts have sorted top-level keys."""
    from cpdi_contracts import ErrorDetail

    schema = model_to_json_schema(ErrorDetail)
    keys = list(schema)
    assert keys == sorted(keys)


def test_canonical_schema_json_is_stable() -> None:
    """Canonical serialization is byte-identical for the same input."""
    schema = {"b": 1, "a": 2, "nested": {"z": 1, "y": 2}}
    assert canonical_schema_json(schema) == canonical_schema_json(schema)
    # Sorted keys appear in output
    text = canonical_schema_json(schema).decode("utf-8")
    assert text.index('"a"') < text.index('"b"')


def test_schema_sha256_stable() -> None:
    """Schema hash is deterministic for the same schema dict."""
    schema = {"properties": {"id": {"type": "string"}}, "required": ["id"]}
    assert schema_sha256(schema) == schema_sha256(schema)
    assert len(schema_sha256(schema)) == 64


def test_generate_json_schemas_writes_one_file_per_model(tmp_path: Path) -> None:
    """generate_json_schemas writes a file per discovered model."""
    out = tmp_path / "jsonschema"
    written = generate_json_schemas(out)
    models = iter_contract_models()
    assert len(written) == len(models)
    for path in written.values():
        assert path.is_file()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert "$schema" in data or "type" in data or "properties" in data


def test_generate_json_schemas_is_deterministic(tmp_path: Path) -> None:
    """Two runs produce identical directory hashes."""
    out1 = tmp_path / "a"
    out2 = tmp_path / "b"
    generate_json_schemas(out1)
    generate_json_schemas(out2)
    h1 = json_schema_directory_hash(out1)
    h2 = json_schema_directory_hash(out2)
    assert h1 == h2
    # And file-by-file identical
    for path in out1.glob("*.json"):
        other = out2 / path.name
        assert other.read_bytes() == path.read_bytes()


def test_committed_jsonschema_directory_is_valid() -> None:
    """The committed contracts/jsonschema directory has valid JSON files."""
    assert JSONSCHEMA_DIR.is_dir()
    files = list(JSONSCHEMA_DIR.glob("*.json"))
    assert len(files) >= 80
    for path in files:
        json.loads(path.read_text(encoding="utf-8"))


def test_committed_jsonschema_directory_deterministic() -> None:
    """Regenerating matches the committed directory hash."""
    committed = json_schema_directory_hash(JSONSCHEMA_DIR)
    out = JSONSCHEMA_DIR.parent / "_jsonschema_tmp"
    generate_json_schemas(out)
    regenerated = json_schema_directory_hash(out)
    assert committed == regenerated
    # cleanup
    for f in out.glob("*"):
        f.unlink()
    out.rmdir()


# ---------------------------------------------------------------------------
# PyArrow schema generation
# ---------------------------------------------------------------------------


def test_logical_type_to_arrow_mapping() -> None:
    """Logical type strings map to expected Arrow types."""
    assert logical_type_to_arrow("string") == pa.string()
    assert logical_type_to_arrow("integer") == pa.int64()
    assert logical_type_to_arrow("double") == pa.float64()
    assert logical_type_to_arrow("boolean") == pa.bool_()
    assert logical_type_to_arrow("timestamp") == pa.timestamp("us")
    assert logical_type_to_arrow("date") == pa.date32()
    # Unknown type falls back to string
    assert logical_type_to_arrow("unknown_type") == pa.string()


def test_column_to_arrow_field_respects_nullable() -> None:
    """ColumnContract nullable flag is reflected in the Arrow field."""
    from cpdi_contracts import ColumnContract

    col = ColumnContract(name="id", logical_type="string", nullable=False, description="id")
    field = column_to_arrow_field(col)
    assert field.name == "id"
    assert field.type == pa.string()
    assert field.nullable is False


def test_table_contract_to_arrow_schema() -> None:
    """A table contract builds an Arrow schema with matching fields."""
    contract = representative_table_contracts()[0]
    schema = table_contract_to_arrow_schema(contract)
    assert schema.names == [col.name for col in contract.columns]


def test_arrow_schema_to_dict_is_deterministic() -> None:
    """Arrow schema dict serialization is stable."""
    contract = representative_table_contracts()[0]
    schema = table_contract_to_arrow_schema(contract)
    d1 = arrow_schema_to_dict(schema)
    d2 = arrow_schema_to_dict(schema)
    assert d1 == d2
    assert arrow_schema_hash(d1) == arrow_schema_hash(d2)


def test_generate_arrow_schemas_writes_manifest(tmp_path: Path) -> None:
    """generate_arrow_schemas writes schema files and a manifest.json."""
    out = tmp_path / "arrow"
    written = generate_arrow_schemas(out)
    assert (out / "manifest.json").is_file()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert "schemas" in manifest
    assert len(manifest["schemas"]) == 3
    for entry in manifest["schemas"]:
        schema_path = out / entry["schema_file"]
        assert schema_path.is_file()
        assert len(entry["schema_hash"]) == 64
        assert entry["field_count"] >= 1
    assert "manifest.json" in written


def test_generate_arrow_schemas_is_deterministic(tmp_path: Path) -> None:
    """Two Arrow generation runs produce identical directory hashes."""
    out1 = tmp_path / "a"
    out2 = tmp_path / "b"
    generate_arrow_schemas(out1)
    generate_arrow_schemas(out2)
    assert arrow_directory_hash(out1) == arrow_directory_hash(out2)
    for path in out1.glob("*.json"):
        other = out2 / path.name
        assert other.read_bytes() == path.read_bytes()


def test_committed_arrow_directory_has_manifest() -> None:
    """The committed contracts/arrow directory has a manifest and schema files."""
    assert ARROW_DIR.is_dir()
    assert (ARROW_DIR / "manifest.json").is_file()
    files = list(ARROW_DIR.glob("*.json"))
    assert len(files) >= 4  # 3 schemas + manifest


def test_committed_arrow_directory_deterministic() -> None:
    """Regenerating Arrow schemas matches the committed directory hash."""
    committed = arrow_directory_hash(ARROW_DIR)
    out = ARROW_DIR.parent / "_arrow_tmp"
    generate_arrow_schemas(out)
    regenerated = arrow_directory_hash(out)
    assert committed == regenerated
    for f in out.glob("*"):
        f.unlink()
    out.rmdir()


def test_arrow_manifest_has_stable_hashes() -> None:
    """Each manifest entry's schema_hash matches its file content hash."""
    manifest = json.loads((ARROW_DIR / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["schemas"]:
        schema_path = ARROW_DIR / entry["schema_file"]
        schema_dict = json.loads(schema_path.read_text(encoding="utf-8"))
        assert entry["schema_hash"] == arrow_schema_hash(schema_dict)
