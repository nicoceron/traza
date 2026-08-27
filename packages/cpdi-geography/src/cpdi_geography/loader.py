"""Strict loader for versioned DIVIPOLA and boundary reference rows."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa

from cpdi_contracts import (
    ContractViolation,
    GeographyUnit,
    GeographyVersion,
    ObjectRef,
    canonical_json_hash,
)

from .models import GeographyIdentifier

_CODE_WIDTHS = {
    "DIVIPOLA_DEPARTMENT": 2,
    "DIVIPOLA_MUNICIPALITY": 5,
    "DIVIPOLA_POPULATED_CENTER": 8,
}
_DIVIPOLA_LEVEL_WIDTHS = {
    "department": 2,
    "municipality": 5,
    "populated_center": 8,
}


@dataclass(frozen=True)
class GeographyReferenceBundle:
    version: GeographyVersion
    units: tuple[GeographyUnit, ...]
    identifiers: tuple[GeographyIdentifier, ...]
    boundary_fingerprints: dict[tuple[str, str], str]


def _optional_date(value: object, field: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ContractViolation(
            f"{field} must be an ISO date string.", code="GEOGRAPHY_DATE_INVALID", field=field
        )
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ContractViolation(
            f"{field} must be an ISO date string.", code="GEOGRAPHY_DATE_INVALID", field=field
        ) from None


def _required_text(record: Mapping[str, Any], field: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ContractViolation(
            f"{field} must be non-empty text.", code="GEOGRAPHY_FIELD_INVALID", field=field
        )
    return value.strip()


class DivipolaReferenceLoader:
    """Load literal text codes and effective periods without numeric coercion."""

    def load_json(self, path: Path) -> GeographyReferenceBundle:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ContractViolation(
                "Geography fixture root must be an object.", code="GEOGRAPHY_FIXTURE_INVALID"
            )
        version = payload.get("version")
        rows = payload.get("units")
        if not isinstance(version, dict) or not isinstance(rows, list):
            raise ContractViolation(
                "Geography fixture requires version and units.",
                code="GEOGRAPHY_FIXTURE_INVALID",
            )
        return self.load_records(version, rows)

    def load_arrow(
        self,
        version_record: Mapping[str, Any],
        table: pa.Table,
    ) -> GeographyReferenceBundle:
        if "code" not in table.column_names:
            raise ContractViolation(
                "DIVIPOLA code column is required.", code="GEOGRAPHY_CODE_MISSING"
            )
        if not (
            pa.types.is_string(table.schema.field("code").type)
            or pa.types.is_large_string(table.schema.field("code").type)
        ):
            raise ContractViolation(
                "DIVIPOLA code must arrive as text so leading zeroes cannot be lost.",
                code="GEOGRAPHY_CODE_NUMERIC_COERCION",
                field="code",
            )
        return self.load_records(version_record, table.to_pylist())

    def load_records(
        self,
        version_record: Mapping[str, Any],
        rows: Sequence[Mapping[str, Any]],
    ) -> GeographyReferenceBundle:
        scheme = _required_text(version_record, "scheme").upper()
        version_id = _required_text(version_record, "geography_version_id")
        version = GeographyVersion(
            geography_version_id=version_id,
            scheme=scheme,
            label=_required_text(version_record, "label"),
            valid_from=_optional_date(version_record.get("valid_from"), "valid_from"),
            valid_to=_optional_date(version_record.get("valid_to"), "valid_to"),
            source_revision_id=_required_text(version_record, "source_revision_id"),
            boundary_object=self._object_ref(version_record.get("boundary_object")),
            status=version_record.get("status", "draft"),
        )
        if version.valid_from and version.valid_to and version.valid_from > version.valid_to:
            raise ContractViolation(
                "Geography version has an impossible effective range.",
                code="GEOGRAPHY_EFFECTIVE_RANGE_INVALID",
            )
        units: list[GeographyUnit] = []
        identifiers: list[GeographyIdentifier] = []
        boundary_fingerprints: dict[tuple[str, str], str] = {}
        for ordinal, row in enumerate(rows):
            code_value = row.get("code")
            if not isinstance(code_value, str):
                raise ContractViolation(
                    "DIVIPOLA code must be literal text.",
                    code="GEOGRAPHY_CODE_NUMERIC_COERCION",
                    field=f"units[{ordinal}].code",
                )
            code = code_value.strip()
            level = _required_text(row, "level")
            expected_width = _CODE_WIDTHS.get(scheme)
            if scheme == "DIVIPOLA":
                expected_width = _DIVIPOLA_LEVEL_WIDTHS.get(level)
            if expected_width is not None and (not code.isdigit() or len(code) != expected_width):
                raise ContractViolation(
                    f"{scheme} code must contain exactly {expected_width} digits.",
                    code="GEOGRAPHY_CODE_SHAPE_INVALID",
                    field=f"units[{ordinal}].code",
                )
            geography_id = _required_text(row, "geography_id")
            unit_from = _optional_date(row.get("valid_from", version.valid_from), "valid_from")
            unit_to = _optional_date(row.get("valid_to", version.valid_to), "valid_to")
            unit = GeographyUnit(
                geography_id=geography_id,
                scheme=scheme,
                code=code,
                name=_required_text(row, "name"),
                level=level,
                parent_geography_id=(
                    str(row["parent_geography_id"]).strip()
                    if row.get("parent_geography_id") not in (None, "")
                    else None
                ),
                valid_from=unit_from,
                valid_to=unit_to,
                geography_version_id=version_id,
            )
            units.append(unit)
            identifiers.append(
                GeographyIdentifier(
                    geography_identifier_id=(
                        "geo-ident-"
                        + canonical_json_hash(
                            {
                                "geography_id": geography_id,
                                "scheme": scheme,
                                "value": code,
                                "valid_from": unit_from.isoformat() if unit_from else None,
                            }
                        )[:32]
                    ),
                    geography_id=geography_id,
                    scheme=scheme,
                    value=code,
                    valid_from=unit_from,
                    valid_to=unit_to,
                    source_revision_id=str(version.source_revision_id),
                )
            )
            fingerprint = row.get("boundary_fingerprint")
            if fingerprint is not None:
                if not isinstance(fingerprint, str) or not fingerprint.strip():
                    raise ContractViolation(
                        "Boundary fingerprint must be non-empty text.",
                        code="GEOGRAPHY_BOUNDARY_FINGERPRINT_INVALID",
                    )
                boundary_fingerprints[(version_id, geography_id)] = fingerprint.strip()
        return GeographyReferenceBundle(
            version=version,
            units=tuple(units),
            identifiers=tuple(identifiers),
            boundary_fingerprints=boundary_fingerprints,
        )

    @staticmethod
    def _object_ref(value: object) -> ObjectRef | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ContractViolation(
                "boundary_object must match ObjectRef.", code="GEOGRAPHY_BOUNDARY_REF_INVALID"
            )
        return ObjectRef.model_validate(value)


__all__ = ["DivipolaReferenceLoader", "GeographyReferenceBundle"]
