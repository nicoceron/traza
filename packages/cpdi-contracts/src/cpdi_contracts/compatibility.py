"""Contract compatibility checker for JSON schema evolution.

Compares a current set of generated JSON schemas against a baseline set and
classifies every difference as either *breaking* (field removal, type change,
newly-required field) or *additive* (new optional field). The checker is used
to guard the contract version freeze so that breaking changes are detected
before they ship.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ChangeKind = str  # "breaking" | "additive"


@dataclass(frozen=True, slots=True)
class SchemaChange:
    """A single detected schema change between baseline and current."""

    model: str
    kind: ChangeKind
    description: str


def _properties(schema: dict[str, Any]) -> dict[str, Any]:
    """Return the ``properties`` mapping of a JSON schema, or empty."""
    props = schema.get("properties", {})
    return props if isinstance(props, dict) else {}


def _required(schema: dict[str, Any]) -> set[str]:
    """Return the set of required property names in a JSON schema."""
    required = schema.get("required", [])
    if not isinstance(required, list):
        return set()
    return {item for item in required if isinstance(item, str)}


def _type_of(props: dict[str, Any], field: str) -> Any:
    """Return the ``type`` entry for *field*, or ``None`` when absent."""
    field_schema = props.get(field, {})
    if not isinstance(field_schema, dict):
        return None
    return field_schema.get("type")


def compare_schemas(
    baseline: dict[str, Any],
    current: dict[str, Any],
    *,
    model_name: str = "<model>",
) -> list[SchemaChange]:
    """Compare two JSON schema dicts and return classified changes.

    Detected changes:
    * **breaking**: a property was removed, a property's type changed, or a
      previously-optional property became required.
    * **additive**: a new optional property was added.

    Args:
        baseline: The baseline (frozen) JSON schema dict.
        current: The current (candidate) JSON schema dict.
        model_name: Model name used in change descriptions.

    Returns:
        A list of :class:`SchemaChange` instances, sorted by description.
    """
    changes: list[SchemaChange] = []
    base_props = _properties(baseline)
    cur_props = _properties(current)
    base_required = _required(baseline)
    cur_required = _required(current)

    # Field removal -> breaking
    for field in sorted(base_props):
        if field not in cur_props:
            changes.append(SchemaChange(model_name, "breaking", f"field removed: {field}"))

    # Type change -> breaking
    for field in sorted(base_props):
        if field not in cur_props:
            continue
        base_type = _type_of(base_props, field)
        cur_type = _type_of(cur_props, field)
        if base_type != cur_type:
            changes.append(
                SchemaChange(
                    model_name,
                    "breaking",
                    f"type changed for {field}: {base_type!r} -> {cur_type!r}",
                )
            )

    # Newly-required field -> breaking
    for field in sorted(cur_required - base_required):
        if field in base_props:
            changes.append(
                SchemaChange(
                    model_name,
                    "breaking",
                    f"field became required: {field}",
                )
            )

    # New optional field -> additive
    for field in sorted(cur_props):
        if field in base_props:
            continue
        if field in cur_required:
            changes.append(
                SchemaChange(
                    model_name,
                    "breaking",
                    f"new required field added: {field}",
                )
            )
        else:
            changes.append(SchemaChange(model_name, "additive", f"new optional field: {field}"))

    changes.sort(key=lambda change: change.description)
    return changes


def check_compatibility(
    baseline_dir: Path,
    current_dir: Path,
) -> list[SchemaChange]:
    """Compare every baseline schema file against the current directory.

    Files are matched by name. A baseline file with no current counterpart is
    reported as a breaking removal of the whole model.

    Args:
        baseline_dir: Directory of baseline JSON schema files.
        current_dir: Directory of current JSON schema files.

    Returns:
        A list of :class:`SchemaChange` instances across all models.
    """
    baseline_dir = Path(baseline_dir)
    current_dir = Path(current_dir)
    changes: list[SchemaChange] = []

    current_files = {path.name: path for path in current_dir.glob("*.json")}
    for path in sorted(baseline_dir.glob("*.json")):
        model_name = path.stem
        baseline_schema = json.loads(path.read_text(encoding="utf-8"))
        if path.name not in current_files:
            changes.append(SchemaChange(model_name, "breaking", "model schema removed"))
            continue
        current_schema = json.loads(current_files[path.name].read_text(encoding="utf-8"))
        changes.extend(compare_schemas(baseline_schema, current_schema, model_name=model_name))

    changes.sort(key=lambda change: (change.model, change.description))
    return changes


def has_breaking_changes(changes: list[SchemaChange]) -> bool:
    """Return True if any change in *changes* is breaking."""
    return any(change.kind == "breaking" for change in changes)
