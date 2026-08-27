"""Registry-wide deterministic golden fixtures for P01 R1 contracts."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from cpdi_contracts.schema_export import iter_serialized_contracts, model_to_json_schema


def _resolve_ref(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """Resolve local JSON Schema references, breaking recursive loops safely."""
    seen: set[str] = set()
    current = schema
    while "$ref" in current:
        reference = current["$ref"]
        if reference in seen:
            return {"type": "string"}
        seen.add(reference)
        value: Any = root
        for part in reference.removeprefix("#/").split("/"):
            value = value[part.replace("~1", "/").replace("~0", "~")]
        current = value
    return current


def _string_value(schema: dict[str, Any]) -> str:
    format_name = schema.get("format")
    if format_name == "date-time":
        return "2024-01-01T00:00:00Z"
    if format_name == "date":
        return "2024-01-01"
    if format_name in {"uri", "url"}:
        return "https://example.com/data"
    pattern = schema.get("pattern", "")
    if "{64}" in pattern:
        return "0" * 64
    if "\\d" in pattern:
        return "0"
    return "x" * max(1, int(schema.get("minLength", 0)))


def synthesize_valid_value(
    schema: dict[str, Any],
    root: dict[str, Any] | None = None,
    *,
    depth: int = 0,
) -> Any:
    """Create a minimal deterministic value accepted by a JSON Schema."""
    if depth > 30:
        return None
    root = schema if root is None else root
    schema = _resolve_ref(schema, root)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    for combinator in ("anyOf", "oneOf", "allOf"):
        if combinator not in schema:
            continue
        choices = schema[combinator]
        if combinator == "allOf":
            return synthesize_valid_value(choices[0], root, depth=depth + 1)
        non_null = [choice for choice in choices if choice.get("type") != "null"]
        return synthesize_valid_value((non_null or choices)[0], root, depth=depth + 1)

    value_type = schema.get("type")
    if isinstance(value_type, list):
        value_type = next((item for item in value_type if item != "null"), value_type[0])
    if value_type == "object" or "properties" in schema:
        properties = schema.get("properties", {})
        return {
            name: synthesize_valid_value(properties[name], root, depth=depth + 1)
            for name in schema.get("required", [])
        }
    if value_type == "array":
        prefix_items = schema.get("prefixItems", [])
        if prefix_items:
            return [synthesize_valid_value(item, root, depth=depth + 1) for item in prefix_items]
        minimum = int(schema.get("minItems", 0))
        return [
            synthesize_valid_value(schema.get("items", {}), root, depth=depth + 1)
            for _ in range(minimum)
        ]
    if value_type == "string":
        return _string_value(schema)
    if value_type == "integer":
        if "exclusiveMinimum" in schema:
            return int(schema["exclusiveMinimum"]) + 1
        return int(schema.get("minimum", 0))
    if value_type == "number":
        if "exclusiveMinimum" in schema:
            return float(schema["exclusiveMinimum"]) + 1.0
        return schema.get("minimum", 0)
    if value_type == "boolean":
        return False
    if value_type == "null":
        return None
    return None


def build_valid_fixtures() -> dict[str, tuple[Any, Any]]:
    """Build and validate one deterministic payload for every wire contract."""
    fixtures: dict[str, tuple[Any, Any]] = {}
    for name, contract in iter_serialized_contracts():
        schema = model_to_json_schema(contract)
        payload = synthesize_valid_value(schema)
        TypeAdapter(contract).validate_python(payload)
        fixtures[name] = (contract, payload)
    return fixtures


def _invalid_candidate(contract: Any, valid_payload: Any) -> tuple[Any, str] | None:
    adapter = TypeAdapter(contract)
    candidates: list[tuple[Any, str]] = []
    if isinstance(valid_payload, dict):
        candidates.append(({**valid_payload, "__unexpected_field__": True}, "extra_field"))
    candidates.extend(
        [
            ({"__wrong_shape__": True}, "wrong_shape"),
            ([], "wrong_type_array"),
            (None, "wrong_type_null"),
            ("", "wrong_type_string"),
            (-1, "wrong_type_number"),
        ]
    )
    for candidate, kind in candidates:
        try:
            adapter.validate_python(candidate)
        except ValidationError:
            return candidate, kind
    return None


def build_invalid_fixtures(
    valid_fixtures: dict[str, tuple[Any, Any]] | None = None,
) -> dict[str, tuple[Any, Any, str]]:
    """Build one rejected payload wherever a contract has an invalid JSON value."""
    valid_fixtures = valid_fixtures or build_valid_fixtures()
    fixtures: dict[str, tuple[Any, Any, str]] = {}
    for name, (contract, valid_payload) in valid_fixtures.items():
        candidate = _invalid_candidate(contract, valid_payload)
        if candidate is not None:
            payload, kind = candidate
            fixtures[name] = (contract, payload, kind)
    return fixtures


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _replace_fixture_directory(directory: Path, names: set[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    expected = {f"{name}.json" for name in names}
    for path in directory.glob("*.json"):
        if path.name not in expected:
            path.unlink()


def generate_fixtures(valid_dir: Path, invalid_dir: Path) -> tuple[list[Path], list[Path]]:
    """Write deterministic valid and invalid fixture sets."""
    valid = build_valid_fixtures()
    invalid = build_invalid_fixtures(valid)
    _replace_fixture_directory(valid_dir, set(valid))
    _replace_fixture_directory(invalid_dir, set(invalid))
    valid_paths: list[Path] = []
    invalid_paths: list[Path] = []
    for name, (_contract, payload) in sorted(valid.items()):
        path = valid_dir / f"{name}.json"
        _write_json(path, payload)
        valid_paths.append(path)
    for name, (_contract, payload, _kind) in sorted(invalid.items()):
        path = invalid_dir / f"{name}.json"
        _write_json(path, payload)
        invalid_paths.append(path)
    return valid_paths, invalid_paths


def iter_valid_fixtures(directory: Path) -> Iterator[tuple[str, Any, Any]]:
    contracts = dict(iter_serialized_contracts())
    for path in sorted(directory.glob("*.json")):
        if path.stem in contracts:
            yield path.stem, contracts[path.stem], json.loads(path.read_text(encoding="utf-8"))


def iter_invalid_fixtures(directory: Path) -> Iterator[tuple[str, Any, Any, str]]:
    contracts = dict(iter_serialized_contracts())
    generated = build_invalid_fixtures()
    for path in sorted(directory.glob("*.json")):
        if path.stem in contracts:
            kind = generated[path.stem][2]
            yield (
                path.stem,
                contracts[path.stem],
                json.loads(path.read_text(encoding="utf-8")),
                kind,
            )
