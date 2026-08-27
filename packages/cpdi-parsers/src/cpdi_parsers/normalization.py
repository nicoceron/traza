"""Deterministic, collision-aware source column normalization."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import pyarrow as pa


@dataclass(frozen=True)
class ColumnNameMapping:
    source_name: str
    normalized_name: str
    ordinal: int


def normalize_column_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_like = "".join(char for char in decomposed if not unicodedata.combining(char))
    normalized = re.sub(r"[^0-9a-zA-Z]+", "_", ascii_like.casefold()).strip("_")
    normalized = re.sub(r"_+", "_", normalized)
    if not normalized:
        normalized = "column"
    if normalized[0].isdigit():
        normalized = f"col_{normalized}"
    return normalized[:96]


def normalize_column_names(names: list[str]) -> tuple[list[str], tuple[ColumnNameMapping, ...]]:
    counts: dict[str, int] = {}
    normalized: list[str] = []
    mappings: list[ColumnNameMapping] = []
    for ordinal, source_name in enumerate(names):
        base = normalize_column_name(str(source_name))
        counts[base] = counts.get(base, 0) + 1
        suffix = counts[base]
        candidate = base if suffix == 1 else f"{base}__{suffix}"
        normalized.append(candidate)
        mappings.append(ColumnNameMapping(str(source_name), candidate, ordinal))
    return normalized, tuple(mappings)


def normalize_record_batch(batch: pa.RecordBatch) -> tuple[pa.RecordBatch, bool]:
    names, mappings = normalize_column_names(batch.schema.names)
    collision = len(set(normalize_column_name(name) for name in batch.schema.names)) != len(names)
    fields: list[pa.Field] = []
    for field, mapping in zip(batch.schema, mappings, strict=True):
        metadata = dict(field.metadata or {})
        metadata[b"cpdi:source_name"] = mapping.source_name.encode("utf-8")
        metadata[b"cpdi:source_ordinal"] = str(mapping.ordinal).encode("ascii")
        fields.append(pa.field(mapping.normalized_name, field.type, field.nullable, metadata))
    schema = pa.schema(fields, metadata=batch.schema.metadata)
    return pa.RecordBatch.from_arrays(list(batch.columns), schema=schema), collision


__all__ = [
    "ColumnNameMapping",
    "normalize_column_name",
    "normalize_column_names",
    "normalize_record_batch",
]
