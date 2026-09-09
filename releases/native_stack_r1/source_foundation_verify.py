"""Independent worker-bundle validation, separate from each builder's counters."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from releases.native_stack_r1.source_foundation_acceptance import digest, rows, verify_artifact

FORBIDDEN_CONTENT_KEYS = frozenset(
    {"raw_rows", "raw_values", "sample_values", "sample_records", "first_rows", "example_values"}
)
FALSE_ONLY = frozenset(
    {
        "raw_rows_retained",
        "raw_values_retained",
        "raw_pii_retained",
        "semantic_auto_promoted",
        "auto_usable",
        "auto_merge",
        "auto_delete",
        "auto_create_canonical_entities",
    }
)


def validate_retention_shape(value: object) -> None:
    """Structural guard, not a claim that a keyword scan proves absence of PII."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in FORBIDDEN_CONTENT_KEYS and item not in (None, [], {}):
                raise ValueError(f"FOUNDATION_RETAINED_RAW_CONTENT:{key}")
            if key in FALSE_ONLY and item is not False:
                raise ValueError(f"FOUNDATION_UNSAFE_FLAG:{key}")
            validate_retention_shape(item)
    elif isinstance(value, list):
        for item in value:
            validate_retention_shape(item)


def verify_component(root: Path) -> dict:
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if (
        not isinstance(manifest, dict)
        or not manifest.get("version")
        or manifest.get("raw_rows_retained") is not False
        or manifest.get("semantic_auto_promoted") is not False
    ):
        raise ValueError("FOUNDATION_COMPONENT_MANIFEST_INVALID")
    validate_retention_shape(manifest)
    declarations = manifest.get("artifacts")
    if not isinstance(declarations, dict) or not declarations:
        raise ValueError("FOUNDATION_COMPONENT_ARTIFACTS_MISSING")
    counts, artifacts = {}, {}
    for name, declaration in declarations.items():
        if not isinstance(declaration, Mapping):
            raise ValueError("FOUNDATION_COMPONENT_ARTIFACT_DECLARATION_INVALID")
        expected_count = declaration.get("records")
        if name.endswith(".jsonl.gz") and type(expected_count) is not int:
            raise ValueError("FOUNDATION_COMPONENT_JSONL_COUNT_MISSING")
        path = verify_artifact(
            root,
            name,
            declaration.get("sha256", ""),
            expected_count if name.endswith(".jsonl.gz") else None,
        )
        if name.endswith(".jsonl.gz"):
            count = 0
            for record in rows(path):
                validate_retention_shape(record)
                count += 1
            counts[name] = count
        elif name.endswith(".json"):
            validate_retention_shape(json.loads(path.read_text()))
        artifacts[name] = declaration
    return {
        "status": "pass",
        "manifest_sha256": digest(manifest_path),
        "artifacts": artifacts,
        "independent_record_counts": counts,
        "semantic_approval": False,
        "validation_scope": "artifact_integrity_framing_counters_and_retention_flags",
    }
