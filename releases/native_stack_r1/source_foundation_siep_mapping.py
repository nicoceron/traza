"""Build an evidence-pinned, metadata-only SIEP mapping candidate bundle.

The held SIEP evidence contains source-declared SDMX component roles, positions,
concept references, and codelist references.  This module turns those
declarations into reusable candidates without treating a field name, a
normalizer profile, or a source catalog record as semantic approval.

The held-evidence build is offline.  An explicit bounded enrichment option can
use the existing managed HTTP client against three exact official SIEP SDMX
codelist endpoints.  That enrichment retains only public codelist metadata
(codes, labels, parents, and receipts); it never reads or writes observations,
sample values, or PII.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import FetchRequest, HostPolicy, RunContext, canonical_json_hash
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_parsers import SdmxStructureLimits, inspect_sdmx_structure
from releases.native_stack_r1.source_foundation_acceptance import (
    digest,
    rows,
    verify_artifact,
    write_rows,
)

SIEP_SOURCE_SYSTEM_ID = "dane-siep-sdmx"
OUTPUT_VERSION = "source-foundation-siep-mapping/1"
OFFICIAL_METADATA_VERSION = "source-foundation-siep-official-metadata/1"
OFFICIAL_METADATA_CACHE_FILENAME = "official-codelist-metadata-cache.json"
SUPPLEMENTAL_COMPONENT = "supplemental"
DATAFLOW_BINDING_KIND = "sdmx_dataflow_structure"
STRUCTURE_BINDING_KIND = "sdmx_structure_components"
DATAFLOW_RESOURCE_KIND = "sdmx_dataflow"
STRUCTURE_RESOURCE_KIND = "sdmx_structure"

_ROLES = frozenset(
    {"dimension", "time_dimension", "measure_dimension", "attribute", "primary_measure"}
)
_RAW_CONTENT_KEYS = frozenset(
    {
        "raw_rows",
        "raw_values",
        "sample_values",
        "sample_records",
        "first_rows",
        "example_values",
        "observed_values",
    }
)
_FALSE_ONLY_KEYS = frozenset(
    {
        "semantic_auto_promoted",
        "auto_usable",
        "auto_merge",
        "auto_create_canonical_entities",
    }
)
OFFICIAL_METADATA_MAX_BYTES = 8_000_000
OFFICIAL_METADATA_MAX_CODES = 25_000
OFFICIAL_METADATA_REQUEST_COUNT = 14
OFFICIAL_CODELIST_TARGETS: dict[str, dict[str, str]] = {
    "DANE:CL_CIIU(1.1)": {"id": "CL_CIIU", "version": "1.1", "role": "activity"},
    "DANE:CL_CUOC(1.0)": {"id": "CL_CUOC", "version": "1.0", "role": "occupation"},
    "DANE:CL_NIV_EP(1.0)": {
        "id": "CL_NIV_EP",
        "version": "1.0",
        "role": "employment_level",
    },
    "DANE:CL_ODS_EDADES(1.6)": {"id": "CL_ODS_EDADES", "version": "1.6", "role": "age"},
    "DANE:CL_ODS_FREQ(2.0)": {
        "id": "CL_ODS_FREQ",
        "version": "2.0",
        "role": "frequency",
    },
    "DANE:CL_ODS_LOCAL_GEOGR(1.3)": {
        "id": "CL_ODS_LOCAL_GEOGR",
        "version": "1.3",
        "role": "geography",
    },
    "DANE:CL_ODS_NIV_EDUC(1.1)": {
        "id": "CL_ODS_NIV_EDUC",
        "version": "1.1",
        "role": "education",
    },
    "DANE:CL_ODS_SEX(1.3)": {"id": "CL_ODS_SEX", "version": "1.3", "role": "sex"},
    "DANE:CL_SIEP_TIPO_LUGAR(1.0)": {
        "id": "CL_SIEP_TIPO_LUGAR",
        "version": "1.0",
        "role": "place",
    },
    "DANE:CL_SIEP_TIPO_TAMANO(1.0)": {
        "id": "CL_SIEP_TIPO_TAMANO",
        "version": "1.0",
        "role": "size",
    },
    "DANE:CL_TASA_SV(1.0)": {
        "id": "CL_TASA_SV",
        "version": "1.0",
        "role": "supervision_rate",
    },
    "SDMX:CL_OBS_STATUS(2.2)": {
        "id": "CL_OBS_STATUS",
        "version": "2.2",
        "role": "observation_status",
        "agency": "SDMX",
    },
    "DANE:CL_UNIT_MEASURE(1.0)": {
        "id": "CL_UNIT_MEASURE",
        "version": "1.0",
        "role": "unit",
    },
    "DANE:CL_SIEP_INDICADORES(1.1)": {
        "id": "CL_SIEP_INDICADORES",
        "version": "1.1",
        "role": "indicator",
    },
}
_UNIT_LABEL_TARGETS = {
    "percent": "percent",
    "percentage": "percent",
    "porcentaje": "percent",
    "persons": "persons",
    "personas": "persons",
    "toneladas metricas": "tons",
    "indice": "index_points",
    "index": "index_points",
}
_FREQUENCY_LABEL_TARGETS = {
    "annual": "annual",
    "anual": "annual",
    "semiannual": "semiannual",
    "semestral": "semiannual",
    "quarterly": "quarterly",
    "trimestral": "quarterly",
    "monthly": "monthly",
    "mensual": "monthly",
    "weekly": "weekly",
    "semanal": "weekly",
    "daily": "daily",
    "diario": "daily",
    "diaria": "daily",
}


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"SIEP_JSON_OBJECT_REQUIRED:{path.name}")
    return value


def _manifest_artifact(
    *,
    base: Path,
    manifest: Mapping[str, Any],
    filename: str,
    public_path: str,
) -> dict[str, Any]:
    artifacts = manifest.get("artifacts")
    declaration = artifacts.get(filename) if isinstance(artifacts, Mapping) else None
    if not isinstance(declaration, Mapping):
        raise ValueError(f"SIEP_EVIDENCE_ARTIFACT_MISSING:{filename}")
    expected_sha256 = declaration.get("sha256")
    expected_records = declaration.get("records")
    if not isinstance(expected_sha256, str):
        raise ValueError(f"SIEP_EVIDENCE_ARTIFACT_HASH_MISSING:{filename}")
    verified = verify_artifact(base, filename, expected_sha256, expected_records)
    return {
        "path": public_path,
        "sha256": digest(verified),
        "records": expected_records,
    }


def _string(value: object, *, code: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(code)
    return value


def _optional_string(value: object, *, code: str) -> str | None:
    if value is None:
        return None
    return _string(value, code=code)


def _optional_int(value: object, *, code: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int:
        raise ValueError(code)
    return value


def _assert_input_retention_flags(record: Mapping[str, Any]) -> None:
    for key in ("raw_rows_retained", "raw_values_retained"):
        if record.get(key) is not False:
            raise ValueError(f"SIEP_INPUT_RETENTION_FLAG:{key}")
    if record.get("raw_pii_retained") not in (None, False):
        raise ValueError("SIEP_INPUT_RETENTION_FLAG:raw_pii_retained")
    for key in _FALSE_ONLY_KEYS:
        if key in record and record[key] is not False:
            raise ValueError(f"SIEP_INPUT_UNSAFE_FLAG:{key}")
    if record.get("individual_value_hashes_retained") not in (None, False):
        raise ValueError("SIEP_INPUT_VALUE_HASH_RETENTION")


def _field_projection(field: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only structural declarations; deliberately drop profile/value payloads."""

    source_field_key = _string(field.get("source_field_key"), code="SIEP_FIELD_KEY_MISSING")
    source_field_id = _string(field.get("source_field_id"), code="SIEP_FIELD_ID_MISSING")
    role = _string(field.get("sdmx_component_role"), code="SIEP_FIELD_ROLE_MISSING")
    if role not in _ROLES:
        raise ValueError("SIEP_FIELD_ROLE_UNSUPPORTED")
    sdmx_position = _optional_int(field.get("sdmx_position"), code="SIEP_FIELD_POSITION_INVALID")
    if role in {"dimension", "time_dimension", "measure_dimension"} and sdmx_position is None:
        raise ValueError("SIEP_DIMENSION_POSITION_MISSING")
    return {
        "source_field_key": source_field_key,
        "source_field_id": source_field_id,
        "binding_position": _optional_int(
            field.get("position"), code="SIEP_BINDING_POSITION_INVALID"
        ),
        "sdmx_position": sdmx_position,
        "sdmx_component_role": role,
        "sdmx_component_type": _optional_string(
            field.get("sdmx_component_type"), code="SIEP_COMPONENT_TYPE_INVALID"
        ),
        "concept_identity_ref": _optional_string(
            field.get("sdmx_concept_identity_ref"), code="SIEP_CONCEPT_REFERENCE_INVALID"
        ),
        "codelist_ref": _optional_string(
            field.get("sdmx_enumeration_ref"), code="SIEP_CODELIST_REFERENCE_INVALID"
        ),
    }


def _project_fields(record: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    _assert_input_retention_flags(record)
    fields = record.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ValueError("SIEP_FIELDS_MISSING")
    return tuple(_field_projection(field) for field in fields if isinstance(field, Mapping))


def _field_signature(fields: Iterable[Mapping[str, Any]]) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        (
            field["source_field_key"],
            field["source_field_id"],
            field["binding_position"],
            field["sdmx_position"],
            field["sdmx_component_role"],
            field["sdmx_component_type"],
            field["concept_identity_ref"],
            field["codelist_ref"],
        )
        for field in fields
    )


def _evidence_ref(record: Mapping[str, Any], artifact: Mapping[str, Any]) -> dict[str, Any]:
    binding_id = _string(record.get("field_binding_id"), code="SIEP_FIELD_BINDING_ID_MISSING")
    evidence: dict[str, Any] = {
        "artifact": artifact["path"],
        "artifact_sha256": artifact["sha256"],
        "field_binding_id": binding_id,
        "binding_kind": _string(record.get("binding_kind"), code="SIEP_BINDING_KIND_MISSING"),
    }
    for key in ("input", "input_record_ordinal", "binding_scope"):
        value = record.get(key)
        if value is not None:
            if key == "input" and not isinstance(value, str):
                raise ValueError("SIEP_EVIDENCE_INPUT_INVALID")
            if key == "input_record_ordinal" and type(value) is not int:
                raise ValueError("SIEP_EVIDENCE_ORDINAL_INVALID")
            if key == "binding_scope" and not isinstance(value, str):
                raise ValueError("SIEP_EVIDENCE_SCOPE_INVALID")
            evidence[key] = value
    return evidence


def _candidate_target(field: Mapping[str, Any]) -> tuple[str, str]:
    """Return a role-based target and a cautious review hint.

    The target is derived from SDMX role and representation, not from a title
    or an observed value.  Component IDs only provide review hints, never an
    approval decision.
    """

    role = field["sdmx_component_role"]
    has_codelist = field["codelist_ref"] is not None
    if role == "time_dimension":
        return "observation_period_candidate", "time_dimension_role"
    if role == "primary_measure":
        return "primary_observation_value_candidate", "primary_measure_role"
    if role == "attribute":
        target = (
            "coded_observation_attribute_candidate"
            if has_codelist
            else "observation_attribute_candidate"
        )
        if field["source_field_id"] == "UNIT_MEASURE":
            return target, "unit_attribute_role_and_codelist"
        if field["source_field_id"] == "OBS_STATUS":
            return target, "status_attribute_role_and_codelist"
        return target, "attribute_role_and_representation"
    if role in {"dimension", "measure_dimension"}:
        target = (
            "coded_dimension_member_candidate" if has_codelist else "dimension_member_candidate"
        )
        if field["source_field_id"] == "MEASURE":
            return target, "measure_dimension_role_and_codelist"
        if field["source_field_id"] == "FREQ":
            return target, "frequency_dimension_role_and_codelist"
        if field["source_field_id"] == "LOCAL_GEOGR":
            return target, "geography_candidate_requires_level_and_version"
        return target, "dimension_role_and_representation"
    raise ValueError("SIEP_FIELD_ROLE_UNSUPPORTED")


def _field_gaps(field: Mapping[str, Any]) -> list[str]:
    role = field["sdmx_component_role"]
    identifier = field["source_field_id"]
    gaps: list[str] = []
    if field["codelist_ref"] is not None:
        gaps.append("codelist_membership_and_labels_unresolved")
    if role == "time_dimension":
        gaps.extend(("time_period_encoding_unresolved", "frequency_code_semantics_unresolved"))
    if role == "primary_measure":
        gaps.extend(("measure_value_type_unresolved", "measure_scale_and_denominator_unresolved"))
    if identifier == "MEASURE":
        gaps.extend(("indicator_definition_unresolved", "statistical_universe_unresolved"))
    if identifier == "UNIT_MEASURE":
        gaps.extend(("unit_code_to_canonical_unit_unresolved", "unit_scale_unresolved"))
    if identifier in {"LOCAL_GEOGR", "LUGAR"}:
        gaps.extend(("geography_level_unresolved", "geography_scheme_version_unresolved"))
    if identifier == "OBS_STATUS":
        gaps.append("observation_status_and_suppression_semantics_unresolved")
    return sorted(set(gaps))


def _field_candidate(
    field: Mapping[str, Any],
    *,
    dsd_ref: str,
    evidence: Mapping[str, Any] | list[Mapping[str, Any]],
    dataflow_identity: str | None = None,
) -> dict[str, Any]:
    target, basis = _candidate_target(field)
    return {
        "source_field_key": field["source_field_key"],
        "source_field_id": field["source_field_id"],
        "source_role": field["sdmx_component_role"],
        "source_component_type": field["sdmx_component_type"],
        "binding_position": field["binding_position"],
        "sdmx_position": field["sdmx_position"],
        "source_concept_identity_ref": field["concept_identity_ref"],
        "source_codelist_ref": field["codelist_ref"],
        "target_concept_candidate": target,
        "candidate_basis": basis,
        "unresolved": _field_gaps(field),
        "dsd_ref": dsd_ref,
        "dataflow_identity": dataflow_identity,
        "evidence": evidence,
        "review_status": "candidate_review_required",
        "semantic_approval_status": "not_approved",
        "auto_usable": False,
        "semantic_auto_promoted": False,
    }


def _safe_resource(row: Mapping[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "source_identity": _string(row.get("source_identity"), code="SIEP_RESOURCE_ID_MISSING"),
        "resource_kind": _string(row.get("resource_kind"), code="SIEP_RESOURCE_KIND_MISSING"),
        "source_system_id": _string(
            row.get("source_system_id"), code="SIEP_RESOURCE_SOURCE_MISSING"
        ),
        "catalog_record_sha256": _string(
            row.get("catalog_record_sha256"), code="SIEP_RESOURCE_RECORD_HASH_MISSING"
        ),
        "access_status": row.get("access_status"),
        "current_revision_verified": row.get("current_revision_verified"),
        "structure_status": row.get("structure_status"),
        "source_revision_sha256": row.get("source_revision_sha256"),
        "whole_resource_usable": row.get("whole_resource_usable"),
        "unresolved": sorted(
            value for value in row.get("unresolved", []) if isinstance(value, str)
        ),
        "semantic_auto_promoted": False,
        "auto_usable": False,
    }
    evidence_refs: list[dict[str, Any]] = []
    for ref in row.get("evidence_refs", []):
        if not isinstance(ref, Mapping):
            continue
        safe = {
            key: ref[key]
            for key in ("artifact", "component", "record_sha256", "source_identity")
            if key in ref
        }
        if safe:
            evidence_refs.append(safe)
    summary["evidence_refs"] = sorted(
        evidence_refs, key=lambda value: json.dumps(value, sort_keys=True)
    )
    return summary


def _missing_dataflow_resource(source_identity: str) -> dict[str, Any]:
    return {
        "source_identity": source_identity,
        "resource_kind": DATAFLOW_RESOURCE_KIND,
        "source_system_id": SIEP_SOURCE_SYSTEM_ID,
        "catalog_record_sha256": None,
        "access_status": "not_present_in_held_resource_ledger",
        "current_revision_verified": False,
        "structure_status": "bound_by_held_supplemental_evidence",
        "source_revision_sha256": None,
        "whole_resource_usable": False,
        "unresolved": [
            "current_revision_not_verified",
            "data_access_not_verified",
            "whole_resource_semantic_review_missing",
        ],
        "semantic_auto_promoted": False,
        "auto_usable": False,
        "evidence_refs": [],
    }


def _profile_reference() -> dict[str, Any]:
    from cpdi_source_web import SILVER_NORMALIZATION_PROFILES

    matches = [
        profile
        for profile in SILVER_NORMALIZATION_PROFILES
        if profile.source_system_id == SIEP_SOURCE_SYSTEM_ID
    ]
    if len(matches) != 1:
        raise ValueError("SIEP_NORMALIZATION_PROFILE_NOT_UNIQUE")
    profile = matches[0]
    return {
        "source_system_id": profile.source_system_id,
        "profile_module": "packages/cpdi-source-web/src/cpdi_source_web/normalization.py",
        "table_name": profile.table_name,
        "source_contract_id": profile.source_contract_identity,
        "value_column": profile.value_column,
        "value_aliases": list(profile.value_aliases),
        "metric_aliases": list(profile.metric_aliases),
        "unit_aliases": list(profile.unit_aliases),
        "allowed_units_declared_by_profile": list(profile.allowed_units),
        "profile_default_unit": profile.default_unit,
        "profile_scope": "executable_shape_and_contract_binding_only",
        "semantic_approval_status": "not_approved",
        "review_required": True,
        "review_note": (
            "The existing profile is reusable only after a dataflow-specific, "
            "revision-pinned review. Its aliases and allowed units do not resolve "
            "SIEP codelist membership, indicator definitions, scales, or universes."
        ),
        "auto_usable": False,
        "semantic_auto_promoted": False,
    }


def _official_code_labels(names: Iterable[Mapping[str, Any]]) -> str:
    return " ".join(
        str(item["value"])
        for item in names
        if isinstance(item, Mapping) and isinstance(item.get("value"), str)
    )


def _normalized_official_label(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value)
    ascii_value = "".join(character for character in folded if not unicodedata.combining(character))
    return " ".join(ascii_value.casefold().split())


def _official_label_resolution(*, role: str, names: list[dict[str, str | None]]) -> dict[str, Any]:
    target_map = {
        "unit": _UNIT_LABEL_TARGETS,
        "frequency": _FREQUENCY_LABEL_TARGETS,
    }.get(role)
    if target_map is None:
        return {
            "canonical_target_candidate": None,
            "matched_source_label": None,
            "resolution_status": "official_source_label_resolved_only",
            "mapping_basis": "official_sdmx_codelist_code_and_label",
        }
    for name in names:
        source_label = name.get("value")
        if not isinstance(source_label, str):
            continue
        target = target_map.get(_normalized_official_label(source_label))
        if target is not None:
            return {
                "canonical_target_candidate": target,
                "matched_source_label": source_label,
                "resolution_status": "evidence_pinned_candidate",
                "mapping_basis": "official_sdmx_codelist_code_and_exact_label",
            }
    if role == "indicator":
        return {
            "canonical_target_candidate": None,
            "matched_source_label": None,
            "resolution_status": "official_source_label_resolved_only",
            "mapping_basis": "official_sdmx_codelist_code_and_label",
        }
    return {
        "canonical_target_candidate": None,
        "matched_source_label": None,
        "resolution_status": "official_code_retained_label_unmatched",
        "mapping_basis": "official_sdmx_codelist_code_and_label",
    }


def _official_code_rows(metadata: Mapping[str, Any]) -> list[dict[str, Any]]:
    role = _string(metadata.get("resolution_role"), code="SIEP_OFFICIAL_ROLE_MISSING")
    codelist_ref = _string(metadata.get("codelist_ref"), code="SIEP_OFFICIAL_REF_MISSING")
    source_receipt = metadata.get("source_receipt")
    if not isinstance(source_receipt, Mapping):
        raise ValueError("SIEP_OFFICIAL_RECEIPT_MISSING")
    codes = metadata.get("codes")
    if not isinstance(codes, list):
        raise ValueError("SIEP_OFFICIAL_CODES_MISSING")
    rows_out: list[dict[str, Any]] = []
    for code in codes:
        if not isinstance(code, Mapping):
            raise ValueError("SIEP_OFFICIAL_CODE_INVALID")
        code_id = _string(code.get("id"), code="SIEP_OFFICIAL_CODE_ID_MISSING")
        names = code.get("names")
        if not isinstance(names, list):
            raise ValueError("SIEP_OFFICIAL_CODE_NAMES_MISSING")
        resolution = _official_label_resolution(role=role, names=names)
        body = {
            "codelist_ref": codelist_ref,
            "source_code": code_id,
            "source_labels": names,
            "parent_code": code.get("parent_id"),
            "resolution_role": role,
            **resolution,
            "source_receipt": source_receipt,
            "semantic_approval_status": "not_approved",
            "review_status": "candidate_review_required",
            "auto_usable": False,
            "semantic_auto_promoted": False,
        }
        rows_out.append(
            {
                "mapping_id": f"siep-official-mapping:{canonical_json_hash(body)}",
                **body,
            }
        )
    return rows_out


def _official_resolution_summary(codelist_ref: str, metadata: Mapping[str, Any]) -> dict[str, Any]:
    codes = metadata.get("codes")
    if not isinstance(codes, list):
        raise ValueError("SIEP_OFFICIAL_CODES_MISSING")
    code_rows = _official_code_rows(metadata)
    candidate_count = sum(row.get("canonical_target_candidate") is not None for row in code_rows)
    return {
        "codelist_ref": codelist_ref,
        "resolution_role": metadata["resolution_role"],
        "definition_status": "official_metadata_resolved",
        "entry_count": len(codes),
        "canonical_candidate_count": candidate_count,
        "source_receipt": metadata["source_receipt"],
        "semantic_approval_status": "not_approved",
        "review_required": True,
    }


def _official_codelist_request_policy(profile: Any) -> HostPolicy:
    return HostPolicy(
        host_policy_id=profile.host_policy_id,
        allowed_schemes={"https"},
        allowed_hosts={profile.host},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1.0,
        burst=1,
        connect_timeout_seconds=15.0,
        read_timeout_seconds=45.0,
        max_response_bytes=OFFICIAL_METADATA_MAX_BYTES,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=1,
        user_agent="cpdi-native-stack/source-foundation-siep-mapping/1.0",
    )


class _OfficialClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def _official_error_code(error: BaseException) -> str:
    code = getattr(error, "code", None)
    if isinstance(code, str) and code:
        return code
    detail = getattr(error, "to_error_detail", None)
    if callable(detail):
        try:
            value = detail().code
        except Exception:
            value = None
        if isinstance(value, str) and value:
            return value
    message = str(error)
    return message.split(":", 1)[0] if message else type(error).__name__


def _official_failure(
    *,
    codelist_ref: str,
    target: Mapping[str, str],
    url: str,
    policy: HostPolicy,
    error: BaseException,
    response: Any = None,
) -> dict[str, Any]:
    failure: dict[str, Any] = {
        "codelist_ref": codelist_ref,
        "resolution_role": target["role"],
        "status": "blocked",
        "code": _official_error_code(error),
        "request_url": url,
        "method": "GET",
        "host_policy_id": policy.host_policy_id,
        "max_response_bytes": OFFICIAL_METADATA_MAX_BYTES,
        "max_codes": OFFICIAL_METADATA_MAX_CODES,
        "semantic_approval_status": "not_approved",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
    }
    if response is not None:
        failure.update(
            {
                "status_code": response.observation.status_code,
                "retrieved_at": response.observation.retrieved_at.isoformat(),
                "body_sha256": response.sha256.hex_digest,
                "response_bytes": response.size_bytes,
                "detected_content_type": response.detected_content_type,
                "classification": response.classification,
                "warning_codes": response.warning_codes,
            }
        )
    return failure


def _official_reference_matches_target(
    reference: Mapping[str, Any] | None, target: Mapping[str, str]
) -> bool:
    expected_agency = target.get("agency", "DANE")
    return (
        isinstance(reference, Mapping)
        and reference.get("agency_id") == expected_agency
        and reference.get("id") == target["id"]
        and reference.get("version") == target["version"]
    )


def _matching_official_codelists(codelists: Iterable[Any], target: Mapping[str, str]) -> list[Any]:
    expected_agency = target.get("agency", "DANE")
    return [
        descriptor
        for descriptor in codelists
        if descriptor.reference.agency_id == expected_agency
        and descriptor.reference.id == target["id"]
        and descriptor.reference.version == target["version"]
    ]


def _validate_official_metadata_reference(
    codelist_ref: str,
    metadata: Mapping[str, Any],
    *,
    error_code: str,
) -> None:
    target = OFFICIAL_CODELIST_TARGETS.get(codelist_ref)
    if target is None:
        raise ValueError(f"{error_code}_TARGET_UNKNOWN:{codelist_ref}")
    if metadata.get("codelist_ref") != codelist_ref or not _official_reference_matches_target(
        metadata.get("official_reference"), target
    ):
        raise ValueError(f"{error_code}:{codelist_ref}")


async def _fetch_official_codelists_async(
    codelist_refs: Iterable[str],
    *,
    cached_metadata: Mapping[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fetch held SIEP codelists sequentially, reusing successful cache entries."""

    requested = set(codelist_refs)
    expected = set(OFFICIAL_CODELIST_TARGETS)
    if requested != expected:
        raise ValueError(
            "SIEP_OFFICIAL_CODELIST_SCOPE_MISMATCH:"
            f"expected={sorted(expected)}:received={sorted(requested)}"
        )
    if len(requested) != OFFICIAL_METADATA_REQUEST_COUNT:
        raise ValueError("SIEP_OFFICIAL_CODELIST_REQUEST_BOUND")

    from cpdi_source_web import official_profile

    profile = official_profile("dane-siep-sdmx")
    policy = _official_codelist_request_policy(profile)
    base_url = profile.discovery_url.rsplit("/dataflow", 1)[0]
    result = {
        codelist_ref: cached_metadata[codelist_ref]
        for codelist_ref in sorted(requested)
        if cached_metadata is not None and codelist_ref in cached_metadata
    }
    pending = sorted(requested - set(result))
    failures: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="cpdi-siep-official-") as scratch:
        client = ManagedHttpClient(
            HostPolicyRegistry([policy]), Path(scratch), clock=_OfficialClock()
        )
        try:
            for ordinal, codelist_ref in enumerate(pending, start=1):
                target = OFFICIAL_CODELIST_TARGETS[codelist_ref]
                agency = target.get("agency", "DANE")
                url = f"{base_url}/codelist/{agency}/{target['id']}/{target['version']}"
                request_id = f"siep-official-codelist-{ordinal}"
                request = FetchRequest(
                    source_system_id=SIEP_SOURCE_SYSTEM_ID,
                    asset_id=codelist_ref,
                    url=url,
                    host_policy_id=policy.host_policy_id,
                    expected_content_types=list(profile.media_types),
                    max_response_bytes=OFFICIAL_METADATA_MAX_BYTES,
                    idempotency_key=request_id,
                )
                context = RunContext(
                    trace_id=request_id,
                    pipeline_run_id="siep-official-codelists-20260907",
                    package_id="P07",
                    idempotency_key=request_id,
                    requested_by="source_foundation_siep_mapping",
                )
                response = None
                try:
                    async with asyncio.timeout(90):
                        response = await client.fetch(request, context)
                    if response.observation.status_code != 200:
                        raise ValueError(
                            "SIEP_OFFICIAL_CODELIST_HTTP_STATUS:"
                            f"{codelist_ref}:{response.observation.status_code}"
                        )
                    payload = response.local_spool_path.read_bytes()
                    inspection = inspect_sdmx_structure(
                        payload,
                        limits=SdmxStructureLimits(
                            max_bytes=OFFICIAL_METADATA_MAX_BYTES,
                            max_codes=OFFICIAL_METADATA_MAX_CODES,
                        ),
                    )
                    matches = _matching_official_codelists(inspection.codelists, target)
                    if len(matches) != 1:
                        raise ValueError(
                            "SIEP_OFFICIAL_CODELIST_REFERENCE_MISMATCH:"
                            f"{codelist_ref}:{len(matches)}"
                        )
                    descriptor = matches[0]
                    code_rows = [
                        {
                            "id": code.id,
                            "parent_id": code.parent_id,
                            "names": [
                                {"value": text.value, "language": text.language}
                                for text in code.names
                            ],
                        }
                        for code in descriptor.codes
                    ]
                    receipt = {
                        "request_url": str(response.observation.request_url),
                        "final_url": str(response.observation.final_url),
                        "method": "GET",
                        "query": [],
                        "host_policy_id": policy.host_policy_id,
                        "status_code": response.observation.status_code,
                        "retrieved_at": response.observation.retrieved_at.isoformat(),
                        "selected_headers": response.observation.selected_headers,
                        "body_sha256": response.sha256.hex_digest,
                        "response_bytes": response.size_bytes,
                        "detected_content_type": response.detected_content_type,
                        "classification": response.classification,
                        "warning_codes": response.warning_codes,
                    }
                    result[codelist_ref] = {
                        "codelist_ref": codelist_ref,
                        "resolution_role": target["role"],
                        "definition_status": "official_metadata_resolved",
                        "official_reference": {
                            "agency_id": descriptor.reference.agency_id,
                            "id": descriptor.reference.id,
                            "version": descriptor.reference.version,
                            "urn": descriptor.reference.urn,
                        },
                        "names": [
                            {"value": text.value, "language": text.language}
                            for text in descriptor.names
                        ],
                        "entry_count": len(code_rows),
                        "codes": code_rows,
                        "source_receipt": receipt,
                        "semantic_approval_status": "not_approved",
                        "review_required": True,
                    }
                except Exception as error:
                    failures[codelist_ref] = _official_failure(
                        codelist_ref=codelist_ref,
                        target=target,
                        url=url,
                        policy=policy,
                        error=error,
                        response=response,
                    )
                finally:
                    if response is not None:
                        response.local_spool_path.unlink(missing_ok=True)
        finally:
            await client.close()
    return result, failures


def fetch_official_codelists(
    codelist_refs: Iterable[str],
    *,
    cached_metadata: Mapping[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Synchronously run the bounded official codelist enrichment."""

    return asyncio.run(
        _fetch_official_codelists_async(codelist_refs, cached_metadata=cached_metadata)
    )


def _cache_metadata_from_output(
    output: Path, held_codelist_refs: Iterable[str]
) -> dict[str, dict[str, Any]]:
    path = output / "codelist-gaps.jsonl.gz"
    if not path.exists():
        return {}
    held = set(held_codelist_refs)
    result: dict[str, dict[str, Any]] = {}
    for row in rows(path):
        if row.get("definition_status") != "official_metadata_resolved":
            continue
        source_ref = row.get("codelist_ref")
        if not isinstance(source_ref, str):
            continue
        codelist_ref = _compact_codelist_ref(source_ref)
        if codelist_ref not in held or codelist_ref in result:
            continue
        codes = row.get("codes")
        receipt = row.get("source_receipt")
        if not isinstance(codes, list) or not isinstance(receipt, Mapping):
            raise ValueError("SIEP_OFFICIAL_OUTPUT_CACHE_ENTRY_INVALID")
        target = OFFICIAL_CODELIST_TARGETS.get(codelist_ref)
        if target is None:
            raise ValueError("SIEP_OFFICIAL_OUTPUT_CACHE_TARGET_UNKNOWN")
        candidate = {
            "codelist_ref": codelist_ref,
            "resolution_role": target["role"],
            "definition_status": "official_metadata_resolved",
            "official_reference": row.get("official_reference"),
            "names": row.get("codelist_names", []),
            "entry_count": len(codes),
            "codes": codes,
            "source_receipt": receipt,
            "semantic_approval_status": "not_approved",
            "review_required": True,
        }
        _validate_official_metadata_reference(
            codelist_ref,
            candidate,
            error_code="SIEP_OFFICIAL_OUTPUT_CACHE_REFERENCE_MISMATCH",
        )
        result[codelist_ref] = candidate
    return result


def _load_official_metadata_cache(
    output: Path, held_codelist_refs: Iterable[str]
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
]:
    """Load successful metadata and preserved failures without any network access."""

    held = set(held_codelist_refs)
    path = output / OFFICIAL_METADATA_CACHE_FILENAME
    successes: dict[str, dict[str, Any]] = {}
    failures: dict[str, dict[str, Any]] = {}
    failure_history: dict[str, list[dict[str, Any]]] = {}
    if path.exists():
        cache = _json(path)
        if cache.get("version") != OFFICIAL_METADATA_VERSION:
            raise ValueError("SIEP_OFFICIAL_CACHE_VERSION_UNSUPPORTED")
        cached_codelists = cache.get("codelists")
        if not isinstance(cached_codelists, Mapping):
            raise ValueError("SIEP_OFFICIAL_CACHE_CODELISTS_INVALID")
        for codelist_ref, metadata in cached_codelists.items():
            if codelist_ref not in held:
                continue
            if not isinstance(metadata, Mapping):
                raise ValueError("SIEP_OFFICIAL_CACHE_ENTRY_INVALID")
            if metadata.get("definition_status") != "official_metadata_resolved":
                raise ValueError("SIEP_OFFICIAL_CACHE_ENTRY_STATUS_INVALID")
            candidate = dict(metadata)
            _validate_official_metadata_reference(
                codelist_ref,
                candidate,
                error_code="SIEP_OFFICIAL_CACHE_REFERENCE_MISMATCH",
            )
            successes[codelist_ref] = candidate
        cached_failures = cache.get("failures", {})
        if not isinstance(cached_failures, Mapping):
            raise ValueError("SIEP_OFFICIAL_CACHE_FAILURES_INVALID")
        for codelist_ref, failure in cached_failures.items():
            if codelist_ref in held:
                if not isinstance(failure, Mapping):
                    raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_INVALID")
                if failure.get("codelist_ref") != codelist_ref:
                    raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_REFERENCE_MISMATCH")
                failures[codelist_ref] = dict(failure)
        cached_history = cache.get("failure_history", {})
        if not isinstance(cached_history, Mapping):
            raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_HISTORY_INVALID")
        for codelist_ref, entries in cached_history.items():
            if codelist_ref not in held:
                continue
            if not isinstance(entries, list):
                raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_HISTORY_ENTRY_INVALID")
            copied_entries: list[dict[str, Any]] = []
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_HISTORY_RECORD_INVALID")
                if entry.get("codelist_ref") != codelist_ref:
                    raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_HISTORY_REFERENCE_MISMATCH")
                copied_entries.append(dict(entry))
            failure_history[codelist_ref] = copied_entries
    seeded = _cache_metadata_from_output(output, held - set(successes))
    successes.update(seeded)
    return successes, failures, failure_history


def _write_official_metadata_cache(
    output: Path,
    successes: Mapping[str, dict[str, Any]],
    failures: Mapping[str, dict[str, Any]],
    failure_history: Mapping[str, list[dict[str, Any]]] | None = None,
) -> Path:
    path = output / OFFICIAL_METADATA_CACHE_FILENAME
    history = failure_history or {}
    for codelist_ref, metadata in successes.items():
        _validate_official_metadata_reference(
            codelist_ref,
            metadata,
            error_code="SIEP_OFFICIAL_CACHE_REFERENCE_MISMATCH",
        )
    for codelist_ref, failure in failures.items():
        if failure.get("codelist_ref") != codelist_ref:
            raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_REFERENCE_MISMATCH")
    for codelist_ref, entries in history.items():
        if codelist_ref not in OFFICIAL_CODELIST_TARGETS:
            raise ValueError(f"SIEP_OFFICIAL_CACHE_FAILURE_HISTORY_TARGET_UNKNOWN:{codelist_ref}")
        for entry in entries:
            if entry.get("codelist_ref") != codelist_ref:
                raise ValueError("SIEP_OFFICIAL_CACHE_FAILURE_HISTORY_REFERENCE_MISMATCH")
    payload = {
        "version": OFFICIAL_METADATA_VERSION,
        "source_system_id": SIEP_SOURCE_SYSTEM_ID,
        "codelists": {key: successes[key] for key in sorted(successes)},
        "failures": {key: failures[key] for key in sorted(failures)},
        "failure_history": {
            key: [dict(entry) for entry in history[key]] for key in sorted(history)
        },
        "request_policy": {
            "host_policy_id": "dane-siep-sdmx-v1",
            "sequential": True,
            "max_requests": OFFICIAL_METADATA_REQUEST_COUNT,
            "max_response_bytes": OFFICIAL_METADATA_MAX_BYTES,
            "max_codes_per_response": OFFICIAL_METADATA_MAX_CODES,
        },
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
        "auto_usable": False,
        "observation_values_retained": False,
    }
    _validate_no_raw_content(payload)
    output.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    return path


def _gap(
    *,
    scope_type: str,
    scope_identity: str,
    aspect: str,
    code: str,
    affected_fields: Iterable[str],
    required_evidence: str,
    evidence: Mapping[str, Any] | list[Mapping[str, Any]],
) -> dict[str, Any]:
    body = {
        "scope_type": scope_type,
        "scope_identity": scope_identity,
        "aspect": aspect,
        "gap_code": code,
        "affected_fields": sorted(set(affected_fields)),
        "required_evidence": required_evidence,
        "evidence": evidence,
        "status": "unresolved",
        "review_status": "review_required",
        "auto_usable": False,
        "semantic_auto_promoted": False,
    }
    return {"gap_id": f"siep-gap:{canonical_json_hash(body)}", **body}


def _parse_dataflow_reference(dataset_id: str) -> dict[str, str | None]:
    parts = dataset_id.split(":")
    if len(parts) < 3:
        return {"agency_id": None, "id": None, "version": None}
    return {
        "agency_id": parts[0],
        "id": ":".join(parts[1:-1]),
        "version": parts[-1],
    }


def _validate_no_raw_content(value: object) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in _RAW_CONTENT_KEYS and child not in (None, [], {}):
                raise ValueError(f"SIEP_OUTPUT_RAW_CONTENT:{key}")
            if key in _FALSE_ONLY_KEYS and child is not False:
                raise ValueError(f"SIEP_OUTPUT_UNSAFE_FLAG:{key}")
            _validate_no_raw_content(child)
    elif isinstance(value, list):
        for child in value:
            _validate_no_raw_content(child)


def _read_inputs(
    root: Path,
    *,
    expected_dataflow_count: int | None,
    expected_dsd_count: int | None,
) -> tuple[
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
    list[dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    root_manifest_path = root / "manifest.json"
    supplemental_dir = root / SUPPLEMENTAL_COMPONENT
    supplemental_manifest_path = supplemental_dir / "manifest.json"
    root_manifest = _json(root_manifest_path)
    supplemental_manifest = _json(supplemental_manifest_path)
    fields_artifact = _manifest_artifact(
        base=supplemental_dir,
        manifest=supplemental_manifest,
        filename="supplemental-fields.jsonl.gz",
        public_path="supplemental/supplemental-fields.jsonl.gz",
    )
    resources_artifact = _manifest_artifact(
        base=root,
        manifest=root_manifest,
        filename="resources.jsonl.gz",
        public_path="resources.jsonl.gz",
    )
    schemas_artifact = _manifest_artifact(
        base=root,
        manifest=root_manifest,
        filename="source-schemas.jsonl.gz",
        public_path="source-schemas.jsonl.gz",
    )
    artifact_pins = {
        "supplemental_fields": fields_artifact,
        "resources": resources_artifact,
        "source_schemas": schemas_artifact,
    }

    dataflows: list[dict[str, Any]] = []
    structures: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in rows(supplemental_dir / "supplemental-fields.jsonl.gz"):
        identity = record.get("source_identity")
        family = record.get("source_family")
        kind = record.get("binding_kind")
        if family != "dane_siep_sdmx":
            continue
        if kind == DATAFLOW_BINDING_KIND:
            dataflows.append(record)
        elif kind == STRUCTURE_BINDING_KIND:
            source_binding = record.get("source_binding")
            if not isinstance(source_binding, Mapping):
                raise ValueError("SIEP_STRUCTURE_BINDING_MISSING")
            structure_ref = _string(
                source_binding.get("structure_ref"), code="SIEP_DSD_REF_MISSING"
            )
            structures[structure_ref].append(record)
        elif kind == "sdmx_catalog":
            continue
        elif identity and "siep" in str(identity).lower():
            raise ValueError("SIEP_BINDING_KIND_UNSUPPORTED")

    dataflow_ids = [
        _string(record.get("source_identity"), code="SIEP_DATAFLOW_ID_MISSING")
        for record in dataflows
    ]
    if len(dataflow_ids) != len(set(dataflow_ids)):
        raise ValueError("SIEP_DUPLICATE_DATAFLOW_BINDING")
    if expected_dataflow_count is not None and len(dataflow_ids) != expected_dataflow_count:
        raise ValueError("SIEP_DATAFLOW_COUNT_MISMATCH")
    if expected_dsd_count is not None and len(structures) != expected_dsd_count:
        raise ValueError("SIEP_DSD_COUNT_MISMATCH")
    if not dataflows or not structures:
        raise ValueError("SIEP_HELD_STRUCTURAL_EVIDENCE_MISSING")

    canonical_structures: dict[str, dict[str, Any]] = {}
    for structure_ref, records in sorted(structures.items()):
        signatures = {_field_signature(_project_fields(record)) for record in records}
        if len(signatures) != 1:
            raise ValueError("SIEP_DSD_SCHEMA_DRIFT")
        canonical_record = sorted(
            records,
            key=lambda record: _string(record.get("field_binding_id"), code="SIEP_ID_MISSING"),
        )[0]
        canonical_fields = _project_fields(canonical_record)
        canonical_structures[structure_ref] = {
            "fields": canonical_fields,
            "records": records,
            "canonical_record": canonical_record,
            "structure_identity": _string(
                canonical_record.get("source_identity"), code="SIEP_STRUCTURE_ID_MISSING"
            ),
        }

    resources: dict[str, dict[str, Any]] = {}
    dsd_resources: dict[str, dict[str, Any]] = {}
    for record in rows(root / "resources.jsonl.gz"):
        if record.get("source_system_id") != SIEP_SOURCE_SYSTEM_ID:
            continue
        kind = record.get("resource_kind")
        if kind not in {DATAFLOW_RESOURCE_KIND, STRUCTURE_RESOURCE_KIND}:
            continue
        safe = _safe_resource(record)
        identity = safe["source_identity"]
        if identity in resources:
            raise ValueError("SIEP_DUPLICATE_RESOURCE_IDENTITY")
        resources[identity] = safe
        if kind == STRUCTURE_RESOURCE_KIND:
            dsd_resources[identity] = safe

    if expected_dsd_count is not None and len(dsd_resources) != expected_dsd_count:
        raise ValueError("SIEP_DSD_RESOURCE_COUNT_MISMATCH")

    schema_receipts = Counter()
    for record in rows(root / "source-schemas.jsonl.gz"):
        fields = record.get("fields")
        if not isinstance(fields, list):
            continue
        serialized = json.dumps(record, ensure_ascii=False, sort_keys=True)
        if "CS_SIEP_CONCEPTS" not in serialized and "CL_SIEP_" not in serialized:
            continue
        if (
            record.get("semantic_approval") is not False
            or record.get("raw_rows_retained") is not False
        ):
            raise ValueError("SIEP_SCHEMA_RECEIPT_APPROVAL_FLAG")
        binding_kind = record.get("binding_kind")
        if binding_kind not in {DATAFLOW_BINDING_KIND, STRUCTURE_BINDING_KIND}:
            raise ValueError("SIEP_SCHEMA_RECEIPT_KIND_INVALID")
        schema_receipts[binding_kind] += 1
    if expected_dsd_count is not None and schema_receipts != Counter(
        {DATAFLOW_BINDING_KIND: expected_dsd_count, STRUCTURE_BINDING_KIND: expected_dsd_count}
    ):
        raise ValueError("SIEP_SCHEMA_RECEIPT_COUNT_MISMATCH")

    evidence = {
        "root_manifest_sha256": digest(root_manifest_path),
        "supplemental_manifest_sha256": digest(supplemental_manifest_path),
        "artifacts": artifact_pins,
        "schema_receipts": dict(sorted(schema_receipts.items())),
    }
    return (
        evidence,
        artifact_pins,
        {"root": root_manifest, "supplemental": supplemental_manifest},
        dataflows,
        canonical_structures,
        resources,
        dsd_resources,
    )


def _dsd_candidates(
    *,
    structure_ref: str,
    structure: Mapping[str, Any],
    dataflows: list[Mapping[str, Any]],
    artifact: Mapping[str, Any],
    resource: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fields = list(structure["fields"])
    dimensions = sorted(
        [
            field
            for field in fields
            if field["sdmx_component_role"] in {"dimension", "measure_dimension"}
        ],
        key=lambda field: field["sdmx_position"],
    )
    time_dimensions = [
        field for field in fields if field["sdmx_component_role"] == "time_dimension"
    ]
    measures = [field for field in fields if field["sdmx_component_role"] == "primary_measure"]
    attributes = [field for field in fields if field["sdmx_component_role"] == "attribute"]
    if len(time_dimensions) != 1 or len(measures) != 1:
        raise ValueError("SIEP_DSD_REQUIRED_COMPONENT_MISSING")
    structure_records = structure["records"]
    structure_evidence = [
        _evidence_ref(record, artifact)
        for record in sorted(
            structure_records,
            key=lambda record: _string(
                record.get("field_binding_id"), code="SIEP_BINDING_ID_MISSING"
            ),
        )
    ]
    field_candidates = [
        _field_candidate(field, dsd_ref=structure_ref, evidence=structure_evidence)
        for field in fields
    ]
    dimension_keys = [field["source_field_key"] for field in dimensions]
    time_key = time_dimensions[0]["source_field_key"]
    measure_key = measures[0]["source_field_key"]
    attribute_keys = [field["source_field_key"] for field in attributes]
    codelist_refs = sorted(
        {field["codelist_ref"] for field in fields if field["codelist_ref"] is not None}
    )
    dsd_identity = structure["structure_identity"]
    grain = {
        "candidate_key_components": [*dimension_keys, time_key],
        "dimension_field_keys": dimension_keys,
        "time_field_key": time_key,
        "primary_measure_field_key": measure_key,
        "attribute_field_keys_not_in_key": attribute_keys,
        "status": "structural_candidate_only",
        "basis": "ordered_source_declared_dimensions_and_time_dimension",
        "unresolved": [
            "observation_uniqueness_not_tested_without_data",
            "statistical_universe_not_retained_in_this_evidence_slice",
            "duplicate_and_suppression_rules_not_resolved",
        ],
    }
    time_candidate = {
        "source_field_key": time_key,
        "target_concept_candidate": "observation_period_candidate",
        "frequency_field_key": next(
            (
                field["source_field_key"]
                for field in dimensions
                if field["source_field_id"] == "FREQ"
            ),
            None,
        ),
        "status": "candidate_review_required",
        "unresolved": [
            "time_period_encoding_unresolved",
            "frequency_code_semantics_unresolved",
            "period_granularity_unresolved",
        ],
    }
    measure_candidate = {
        "selector_field_key": next(
            (
                field["source_field_key"]
                for field in dimensions
                if field["source_field_id"] == "MEASURE"
            ),
            None,
        ),
        "value_field_key": measure_key,
        "unit_field_key": next(
            (
                field["source_field_key"]
                for field in attributes
                if field["source_field_id"] == "UNIT_MEASURE"
            ),
            None,
        ),
        "status_field_key": next(
            (
                field["source_field_key"]
                for field in attributes
                if field["source_field_id"] == "OBS_STATUS"
            ),
            None,
        ),
        "target_concept_candidate": "indicator_observation_candidate",
        "status": "candidate_review_required",
        "unresolved": [
            "indicator_code_definition_unresolved",
            "measure_value_type_unresolved",
            "unit_code_to_canonical_unit_unresolved",
            "unit_scale_and_denominator_unresolved",
            "statistical_universe_and_formula_unresolved",
        ],
    }
    unresolved = [
        "codelist_contents_unresolved",
        "measure_semantics_unresolved",
        "units_and_scales_unresolved",
        "time_semantics_unresolved",
        "observation_grain_unresolved",
    ]
    if any(field["source_field_id"] in {"LOCAL_GEOGR", "LUGAR"} for field in fields):
        unresolved.append("geography_level_and_version_unresolved")
    mapping_id = canonical_json_hash(
        {"structure_ref": structure_ref, "fields": _field_signature(fields)}
    )
    mapping = {
        "mapping_id": f"siep-dsd-candidate:{mapping_id}",
        "structure_identity": dsd_identity,
        "structure_ref": structure_ref,
        "dataflow_count": len(dataflows),
        "dataflow_identities": sorted(
            _string(row.get("source_identity"), code="SIEP_DATAFLOW_ID_MISSING")
            for row in dataflows
        ),
        "structural_fields": fields,
        "dimension_fields": dimensions,
        "time_dimension": time_dimensions[0],
        "attributes": attributes,
        "primary_measure": measures[0],
        "field_candidates": field_candidates,
        "codelist_refs": codelist_refs,
        "grain_candidate": grain,
        "time_candidate": time_candidate,
        "measure_candidate": measure_candidate,
        "source_resource_status": resource,
        "unresolved": sorted(unresolved),
        "evidence": structure_evidence,
        "review_status": "candidate_review_required",
        "semantic_approval_status": "not_approved",
        "auto_usable": False,
        "semantic_auto_promoted": False,
    }
    gaps = _dsd_gaps(mapping, structure_evidence)
    return mapping, gaps


def _dsd_gaps(
    mapping: Mapping[str, Any], evidence: list[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    ref = mapping["structure_ref"]
    fields = mapping["field_candidates"]
    field_ids = [field["source_field_id"] for field in fields]
    gaps = [
        _gap(
            scope_type="dsd",
            scope_identity=ref,
            aspect="observation_grain",
            code="grain_uniqueness_unverified",
            affected_fields=mapping["grain_candidate"]["candidate_key_components"],
            required_evidence=(
                "A bounded observation receipt plus duplicate/uniqueness checks "
                "and the statistical universe."
            ),
            evidence=evidence,
        ),
        _gap(
            scope_type="dsd",
            scope_identity=ref,
            aspect="measure_semantics",
            code="indicator_measure_definition_unresolved",
            affected_fields=[
                field_id for field_id in ("MEASURE", "OBS_VALUE") if field_id in field_ids
            ],
            required_evidence=(
                "Revision-pinned indicator definitions, formula/scale, denominator "
                "and universe documentation."
            ),
            evidence=evidence,
        ),
        _gap(
            scope_type="dsd",
            scope_identity=ref,
            aspect="units_and_scales",
            code="unit_semantics_unresolved",
            affected_fields=[
                field_id
                for field_id in ("UNIT_MEASURE", "MEASURE", "OBS_VALUE")
                if field_id in field_ids
            ],
            required_evidence=(
                "The referenced unit codelist and indicator metadata, including "
                "scale and denominator; no conversion is proposed."
            ),
            evidence=evidence,
        ),
        _gap(
            scope_type="dsd",
            scope_identity=ref,
            aspect="time_semantics",
            code="time_and_frequency_semantics_unresolved",
            affected_fields=[
                field_id for field_id in ("FREQ", "TIME_PERIOD") if field_id in field_ids
            ],
            required_evidence=(
                "Frequency code definitions and a revision-pinned explanation of "
                "TIME_PERIOD encoding and granularity."
            ),
            evidence=evidence,
        ),
    ]
    if any(field_id in field_ids for field_id in ("LOCAL_GEOGR", "LUGAR")):
        gaps.append(
            _gap(
                scope_type="dsd",
                scope_identity=ref,
                aspect="geography_and_version",
                code="geography_level_and_version_unresolved",
                affected_fields=[
                    field_id for field_id in ("LOCAL_GEOGR", "LUGAR") if field_id in field_ids
                ],
                required_evidence=(
                    "Codelist contents plus an explicit geography scheme, level "
                    "and version binding."
                ),
                evidence=evidence,
            )
        )
    if "OBS_STATUS" in field_ids:
        gaps.append(
            _gap(
                scope_type="dsd",
                scope_identity=ref,
                aspect="null_semantics",
                code="observation_status_semantics_unresolved",
                affected_fields=["OBS_STATUS"],
                required_evidence=(
                    "The status codelist and source documentation for suppression, "
                    "provisional, missing and estimated observations."
                ),
                evidence=evidence,
            )
        )
    return gaps


def _official_metadata_for(
    codelist_ref: str | None, official_metadata: Mapping[str, Any] | None
) -> Mapping[str, Any] | None:
    if codelist_ref is None or official_metadata is None:
        return None
    value = official_metadata.get(codelist_ref)
    if value is None and "=" in codelist_ref:
        value = official_metadata.get(codelist_ref.rsplit("=", 1)[1])
    return value if isinstance(value, Mapping) else None


def _compact_codelist_ref(codelist_ref: str) -> str:
    return codelist_ref.rsplit("=", 1)[1] if "=" in codelist_ref else codelist_ref


def _annotate_field_candidates(
    fields: list[dict[str, Any]], official_metadata: Mapping[str, Any] | None
) -> None:
    for field in fields:
        metadata = _official_metadata_for(field.get("source_codelist_ref"), official_metadata)
        if metadata is None:
            continue
        codelist_ref = field["source_codelist_ref"]
        field["official_codelist_resolution"] = _official_resolution_summary(codelist_ref, metadata)
        field["unresolved"] = [
            value
            for value in field["unresolved"]
            if value != "codelist_membership_and_labels_unresolved"
        ]


def _annotate_dsd_mapping(
    mapping: dict[str, Any], official_metadata: Mapping[str, Any] | None
) -> None:
    if official_metadata is None:
        return
    resolutions = [
        _official_resolution_summary(
            codelist_ref,
            _official_metadata_for(codelist_ref, official_metadata),  # type: ignore[arg-type]
        )
        for codelist_ref in mapping["codelist_refs"]
        if _official_metadata_for(codelist_ref, official_metadata) is not None
    ]
    if not resolutions:
        return
    _annotate_field_candidates(mapping["field_candidates"], official_metadata)
    mapping["official_codelist_resolutions"] = resolutions
    mapping["semantic_resolution_status"] = "partial_metadata_resolution"
    mapping["unresolved"] = [
        value for value in mapping["unresolved"] if value != "codelist_contents_unresolved"
    ]
    measure_candidate = mapping["measure_candidate"]
    time_candidate = mapping["time_candidate"]
    measure_ref = next(
        (
            field["source_codelist_ref"]
            for field in mapping["field_candidates"]
            if field["source_field_id"] == "MEASURE"
        ),
        None,
    )
    unit_ref = next(
        (
            field["source_codelist_ref"]
            for field in mapping["field_candidates"]
            if field["source_field_id"] == "UNIT_MEASURE"
        ),
        None,
    )
    frequency_ref = next(
        (
            field["source_codelist_ref"]
            for field in mapping["field_candidates"]
            if field["source_field_id"] == "FREQ"
        ),
        None,
    )
    measure_metadata = _official_metadata_for(measure_ref, official_metadata)
    unit_metadata = _official_metadata_for(unit_ref, official_metadata)
    frequency_metadata = _official_metadata_for(frequency_ref, official_metadata)
    if measure_metadata is not None:
        measure_candidate["indicator_codelist_resolution"] = _official_resolution_summary(
            measure_ref, measure_metadata
        )
        measure_candidate["unresolved"] = [
            value
            for value in measure_candidate["unresolved"]
            if value != "indicator_code_definition_unresolved"
        ]
    if unit_metadata is not None:
        measure_candidate["unit_codelist_resolution"] = _official_resolution_summary(
            unit_ref, unit_metadata
        )
        measure_candidate["unresolved"] = [
            value
            for value in measure_candidate["unresolved"]
            if value != "unit_code_to_canonical_unit_unresolved"
        ]
    if frequency_metadata is not None:
        time_candidate["frequency_codelist_resolution"] = _official_resolution_summary(
            frequency_ref, frequency_metadata
        )
        time_candidate["unresolved"] = [
            value
            for value in time_candidate["unresolved"]
            if value != "frequency_code_semantics_unresolved"
        ]


def _annotate_dsd_gaps(
    gaps: list[dict[str, Any]],
    mapping: Mapping[str, Any],
    official_metadata: Mapping[str, Any] | None,
) -> None:
    if not official_metadata:
        return
    field_candidates = mapping["field_candidates"]
    refs_by_field = {
        field["source_field_id"]: field.get("source_codelist_ref") for field in field_candidates
    }
    resolutions: dict[str, Mapping[str, Any]] = {}
    for field_id in ("MEASURE", "UNIT_MEASURE", "FREQ"):
        ref = refs_by_field.get(field_id)
        metadata = _official_metadata_for(ref, official_metadata)
        if metadata is not None:
            resolutions[field_id] = _official_resolution_summary(ref, metadata)
    for gap in gaps:
        if (
            gap["gap_code"] == "indicator_measure_definition_unresolved"
            and "MEASURE" in resolutions
        ):
            gap["status"] = "partially_resolved"
            gap["resolution_status"] = "official_indicator_codes_and_labels_retained"
            gap["resolved_aspects"] = ["indicator_code_identity", "indicator_source_labels"]
            gap["evidence"] = [*gap["evidence"], resolutions["MEASURE"]]
            gap["required_evidence"] = (
                "Indicator definitions, formulas, denominators, scales and statistical universes."
            )
        elif gap["gap_code"] == "unit_semantics_unresolved" and "UNIT_MEASURE" in resolutions:
            gap["status"] = "partially_resolved"
            gap["resolution_status"] = "official_unit_codes_and_labels_retained"
            gap["resolved_aspects"] = ["unit_code_identity", "unit_source_labels"]
            gap["evidence"] = [*gap["evidence"], resolutions["UNIT_MEASURE"]]
            gap["required_evidence"] = (
                "Indicator-specific scale, denominator and conversion rules; "
                "no conversion is proposed."
            )
        elif gap["gap_code"] == "time_and_frequency_semantics_unresolved" and "FREQ" in resolutions:
            gap["status"] = "partially_resolved"
            gap["resolution_status"] = "official_frequency_codes_and_labels_retained"
            gap["resolved_aspects"] = ["frequency_code_identity", "frequency_source_labels"]
            gap["evidence"] = [*gap["evidence"], resolutions["FREQ"]]
            gap["required_evidence"] = (
                "TIME_PERIOD encoding, observation-period granularity and source revision rules."
            )


def _codelist_gaps(
    dsd_mappings: Iterable[Mapping[str, Any]],
    artifact: Mapping[str, Any],
    official_metadata: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    uses: dict[str, dict[str, Any]] = {}
    for mapping in dsd_mappings:
        for field in mapping["field_candidates"]:
            codelist_ref = field["source_codelist_ref"]
            if codelist_ref is None:
                continue
            usage = uses.setdefault(
                codelist_ref,
                {"fields": set(), "dsds": set(), "roles": set(), "binding_ids": set()},
            )
            usage["fields"].add(field["source_field_id"])
            usage["dsds"].add(mapping["structure_ref"])
            usage["roles"].add(field["source_role"])
            for evidence in mapping["evidence"]:
                usage["binding_ids"].add(evidence["field_binding_id"])
    rows_out: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for codelist_ref, usage in sorted(uses.items()):
        metadata = _official_metadata_for(codelist_ref, official_metadata)
        official_codes = metadata.get("codes") if metadata is not None else None
        if official_codes is not None and not isinstance(official_codes, list):
            raise ValueError("SIEP_OFFICIAL_CODES_MISSING")
        code_rows = _official_code_rows(metadata) if metadata is not None else []
        unresolved: list[str]
        if metadata is None:
            unresolved = [
                "codelist_codes_not_retained",
                "codelist_labels_not_retained",
                "code_to_canonical_domain_mapping_unresolved",
            ]
        else:
            unresolved = []
            if usage["fields"] & {"UNIT_MEASURE"}:
                if any(row["canonical_target_candidate"] is None for row in code_rows):
                    unresolved.append("unit_code_to_canonical_unit_unresolved")
                unresolved.append("unit_scale_and_indicator_specific_semantics_unresolved")
            if usage["fields"] & {"MEASURE"}:
                unresolved.append("indicator_formula_universe_and_scale_unresolved")
        row = {
            "codelist_ref": codelist_ref,
            "field_ids": sorted(usage["fields"]),
            "dsd_refs": sorted(usage["dsds"]),
            "source_roles": sorted(usage["roles"]),
            "referenced_by_dsd_count": len(usage["dsds"]),
            "definition_status": (
                "official_metadata_resolved" if metadata is not None else "external_reference_only"
            ),
            "entry_count": len(official_codes) if official_codes is not None else None,
            "codes_retained": metadata is not None,
            "labels_retained": metadata is not None,
            "observation_values_retained": False,
            "semantic_approval_status": "not_approved",
            "review_status": "review_required",
            "auto_usable": False,
            "semantic_auto_promoted": False,
            "evidence": {
                "artifact": artifact["path"],
                "artifact_sha256": artifact["sha256"],
                "field_binding_ids": sorted(usage["binding_ids"]),
            },
            "unresolved": unresolved,
        }
        if metadata is not None:
            row["codelist_names"] = metadata["names"]
            row["codes"] = official_codes
            row["official_reference"] = metadata["official_reference"]
            row["source_receipt"] = metadata["source_receipt"]
            row["code_mapping_candidates"] = code_rows
        rows_out.append(row)
        if metadata is None:
            gaps.append(
                _gap(
                    scope_type="codelist",
                    scope_identity=codelist_ref,
                    aspect="codelist_definition",
                    code="codelist_contents_unresolved",
                    affected_fields=usage["fields"],
                    required_evidence=(
                        "A bounded, revision-pinned official codelist response containing "
                        "code IDs and labels; observation values are never retained."
                    ),
                    evidence=row["evidence"],
                )
            )
        if "UNIT_MEASURE" in usage["fields"] and (
            metadata is None or "unit_code_to_canonical_unit_unresolved" in unresolved
        ):
            gaps.append(
                _gap(
                    scope_type="codelist",
                    scope_identity=codelist_ref,
                    aspect="units_and_scales",
                    code="unit_code_to_canonical_unit_unresolved",
                    affected_fields=["UNIT_MEASURE", "OBS_VALUE"],
                    required_evidence=(
                        "Unit code definitions and indicator-specific scale/denominator "
                        "metadata; the existing profile allowed-unit list is not sufficient."
                    ),
                    evidence=row["evidence"],
                )
            )
        if "UNIT_MEASURE" in usage["fields"] and metadata is not None:
            gaps.append(
                _gap(
                    scope_type="codelist",
                    scope_identity=codelist_ref,
                    aspect="units_and_scales",
                    code="unit_scale_and_indicator_specific_semantics_unresolved",
                    affected_fields=["UNIT_MEASURE", "OBS_VALUE"],
                    required_evidence=(
                        "Indicator-specific scale, denominator and conversion rules; "
                        "the codelist label alone does not establish them."
                    ),
                    evidence=row["evidence"],
                )
            )
        if "MEASURE" in usage["fields"]:
            gaps.append(
                _gap(
                    scope_type="codelist",
                    scope_identity=codelist_ref,
                    aspect="measure_semantics",
                    code=(
                        "indicator_code_definition_unresolved"
                        if metadata is None
                        else "indicator_formula_universe_and_scale_unresolved"
                    ),
                    affected_fields=["MEASURE", "OBS_VALUE"],
                    required_evidence=(
                        "Indicator code labels, definitions, formulas, universes and "
                        "scale/denominator documentation."
                    ),
                    evidence=row["evidence"],
                )
            )
    return rows_out, gaps


def _dataflow_gaps(
    dataflow: Mapping[str, Any],
    resource: Mapping[str, Any],
    evidence: Mapping[str, Any],
) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for code in resource["unresolved"]:
        aspect = {
            "resource_ledger_entry_missing": "held_evidence_boundary",
            "current_revision_not_verified": "bounded_retrieval",
            "data_access_not_verified": "bounded_retrieval",
            "structure_not_fully_bound": "structure",
            "whole_resource_semantic_review_missing": "semantic_review",
        }.get(code, "source_foundation")
        gaps.append(
            _gap(
                scope_type="dataflow",
                scope_identity=dataflow["source_identity"],
                aspect=aspect,
                code=code,
                affected_fields=[],
                required_evidence=(
                    "A matching current-revision receipt and whole-resource review; "
                    "held metadata declarations remain candidate-only."
                ),
                evidence=evidence,
            )
        )
    return gaps


def build(
    root: Path,
    output: Path,
    *,
    expected_dataflow_count: int | None = 230,
    expected_dsd_count: int | None = 10,
    official_metadata: Mapping[str, dict[str, Any]] | None = None,
    official_failures: Mapping[str, dict[str, Any]] | None = None,
    official_failure_history: Mapping[str, list[dict[str, Any]]] | None = None,
    network_used: bool = False,
) -> dict[str, Any]:
    """Build the SIEP candidate bundle from held evidence and optional metadata."""

    (
        evidence,
        artifact_pins,
        _manifests,
        dataflow_bindings,
        structures,
        resources,
        dsd_resources,
    ) = _read_inputs(
        root,
        expected_dataflow_count=expected_dataflow_count,
        expected_dsd_count=expected_dsd_count,
    )
    held_codelist_refs = sorted(
        {
            _compact_codelist_ref(field["codelist_ref"])
            for structure in structures.values()
            for field in structure["fields"]
            if field["codelist_ref"] is not None
        }
    )
    if official_metadata is None or official_failures is None or official_failure_history is None:
        cached_metadata, cached_failures, cached_failure_history = _load_official_metadata_cache(
            output, held_codelist_refs
        )
        if official_metadata is None and cached_metadata:
            official_metadata = cached_metadata
        if official_failures is None:
            official_failures = cached_failures
        if official_failure_history is None:
            official_failure_history = cached_failure_history
    profile = _profile_reference()
    output.mkdir(parents=True, exist_ok=True)

    flow_by_dsd: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in dataflow_bindings:
        source_binding = record.get("source_binding")
        if not isinstance(source_binding, Mapping):
            raise ValueError("SIEP_DATAFLOW_BINDING_MISSING")
        dsd_ref = _string(source_binding.get("structure_ref"), code="SIEP_DSD_REF_MISSING")
        if dsd_ref not in structures:
            raise ValueError("SIEP_DATAFLOW_DSD_BINDING_MISSING")
        flow_by_dsd[dsd_ref].append(record)

    dsd_rows: list[dict[str, Any]] = []
    semantic_gaps: list[dict[str, Any]] = []
    dsd_by_ref: dict[str, dict[str, Any]] = {}
    for dsd_ref in sorted(structures):
        mapping, gaps = _dsd_candidates(
            structure_ref=dsd_ref,
            structure=structures[dsd_ref],
            dataflows=flow_by_dsd[dsd_ref],
            artifact=artifact_pins["supplemental_fields"],
            resource=dsd_resources.get(structures[dsd_ref]["structure_identity"]),
        )
        _annotate_dsd_mapping(mapping, official_metadata)
        _annotate_dsd_gaps(gaps, mapping, official_metadata)
        dsd_rows.append(mapping)
        dsd_by_ref[dsd_ref] = mapping
        semantic_gaps.extend(gaps)

    flow_rows: list[dict[str, Any]] = []
    field_rows: list[dict[str, Any]] = []
    dataflow_gaps: list[dict[str, Any]] = []
    for record in sorted(dataflow_bindings, key=lambda row: row["source_identity"]):
        identity = _string(record.get("source_identity"), code="SIEP_DATAFLOW_ID_MISSING")
        source_binding = record["source_binding"]
        dsd_ref = source_binding["structure_ref"]
        dataset_id = _string(source_binding.get("dataset_id"), code="SIEP_DATASET_ID_MISSING")
        dsd_mapping = dsd_by_ref[dsd_ref]
        resource = resources.get(identity, _missing_dataflow_resource(identity))
        dataflow_fields = _project_fields(record)
        if _field_signature(dataflow_fields) != _field_signature(dsd_mapping["structural_fields"]):
            raise ValueError("SIEP_DATAFLOW_SCHEMA_MISMATCH")
        flow_evidence = _evidence_ref(record, artifact_pins["supplemental_fields"])
        field_candidates = [
            _field_candidate(
                field,
                dsd_ref=dsd_ref,
                evidence=flow_evidence,
                dataflow_identity=identity,
            )
            for field in dataflow_fields
        ]
        _annotate_field_candidates(field_candidates, official_metadata)
        field_rows.extend(field_candidates)
        flow_gap_rows = _dataflow_gaps(record, resource, flow_evidence)
        dataflow_gaps.extend(flow_gap_rows)
        semantic_gaps.extend(flow_gap_rows)
        reference = _parse_dataflow_reference(dataset_id)
        mapping_id = canonical_json_hash(
            {
                "source_identity": identity,
                "dsd_ref": dsd_ref,
                "fields": _field_signature(dataflow_fields),
            }
        )
        row = {
            "mapping_id": f"siep-dataflow-candidate:{mapping_id}",
            "source_identity": identity,
            "source_dataset_id": dataset_id,
            "source_dataflow_reference": reference,
            "structure_identity": dsd_mapping["structure_identity"],
            "structure_ref": dsd_ref,
            "dimension_field_keys": dsd_mapping["grain_candidate"]["dimension_field_keys"],
            "time_field_key": dsd_mapping["grain_candidate"]["time_field_key"],
            "attribute_field_keys": dsd_mapping["grain_candidate"][
                "attribute_field_keys_not_in_key"
            ],
            "primary_measure_field_key": dsd_mapping["grain_candidate"][
                "primary_measure_field_key"
            ],
            "field_candidate_count": len(field_candidates),
            "grain_candidate": dsd_mapping["grain_candidate"],
            "time_candidate": dsd_mapping["time_candidate"],
            "measure_candidate": dsd_mapping["measure_candidate"],
            "official_codelist_resolutions": dsd_mapping.get("official_codelist_resolutions", []),
            "semantic_resolution_status": dsd_mapping.get(
                "semantic_resolution_status", "held_structural_only"
            ),
            "source_resource_status": resource,
            "unresolved": sorted(
                set(dsd_mapping["unresolved"]) | {gap["gap_code"] for gap in flow_gap_rows}
            ),
            "evidence": {
                "dataflow_binding": flow_evidence,
                "held_artifacts": {
                    "supplemental_fields": artifact_pins["supplemental_fields"],
                    "resources": artifact_pins["resources"],
                },
            },
            "review_status": "candidate_review_required",
            "semantic_approval_status": "not_approved",
            "auto_usable": False,
            "semantic_auto_promoted": False,
        }
        flow_rows.append(row)

    codelist_rows, codelist_gaps = _codelist_gaps(
        dsd_rows, artifact_pins["supplemental_fields"], official_metadata
    )
    semantic_gaps.extend(codelist_gaps)
    semantic_gaps.sort(key=lambda row: row["gap_id"])

    artifacts: dict[str, dict[str, Any]] = {}
    output_rows = {
        "dataflow-mapping-candidates.jsonl.gz": flow_rows,
        "dsd-mapping-candidates.jsonl.gz": dsd_rows,
        "field-mapping-candidates.jsonl.gz": field_rows,
        "codelist-gaps.jsonl.gz": codelist_rows,
        "semantic-gaps.jsonl.gz": semantic_gaps,
    }
    official_mapping_rows: list[dict[str, Any]] = []
    if official_metadata is not None:
        for codelist_ref in sorted(official_metadata):
            official_mapping_rows.extend(_official_code_rows(official_metadata[codelist_ref]))
        output_rows["official-codelist-mappings.jsonl.gz"] = official_mapping_rows
    official_failure_rows = [
        official_failures[codelist_ref] for codelist_ref in sorted(official_failures or {})
    ]
    official_failure_history_rows = [
        {
            "codelist_ref": codelist_ref,
            "attempt_index": attempt_index,
            "failure": failure,
        }
        for codelist_ref in sorted(official_failure_history or {})
        for attempt_index, failure in enumerate(official_failure_history[codelist_ref], start=1)
    ]
    if official_metadata is not None or official_failures is not None:
        output_rows["official-codelist-failures.jsonl.gz"] = official_failure_rows
    if official_failure_history_rows:
        output_rows["official-codelist-failure-history.jsonl.gz"] = official_failure_history_rows
    for filename, records in output_rows.items():
        for record in records:
            _validate_no_raw_content(record)
        path = output / filename
        count = write_rows(path, records)
        artifacts[filename] = {"sha256": digest(path), "records": count}

    profile_path = output / "profile-reference.json"
    profile_path.write_text(
        json.dumps(profile, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    )
    artifacts[profile_path.name] = {"sha256": digest(profile_path), "records": None}
    cache_path = output / OFFICIAL_METADATA_CACHE_FILENAME
    if cache_path.exists():
        _validate_no_raw_content(_json(cache_path))
        artifacts[cache_path.name] = {"sha256": digest(cache_path), "records": None}

    counts = {
        "dataflow_candidates": len(flow_rows),
        "dsd_candidates": len(dsd_rows),
        "field_candidates": len(field_rows),
        "codelist_references": len(codelist_rows),
        "semantic_gaps": len(semantic_gaps),
        "dataflow_gap_rows": len(dataflow_gaps),
        "dataflow_bindings": len(dataflow_bindings),
        "unique_dsd_refs": len(structures),
        "official_codelists_resolved": len(official_metadata or {}),
        "official_code_mappings": len(official_mapping_rows),
        "official_codelist_failures": len(official_failure_rows),
        "official_codelist_failure_history": len(official_failure_history_rows),
    }
    held_codelist_refs = {_compact_codelist_ref(row["codelist_ref"]) for row in codelist_rows}
    resolved_codelist_refs = set(official_metadata or {})
    remaining_codelist_refs = sorted(held_codelist_refs - resolved_codelist_refs)
    if official_metadata or official_failures:
        readiness_status = "candidate_only_partial_official_metadata"
        unresolved_scope = [
            "current revision and bounded data access are not verified for the held flow records",
            (
                f"{len(remaining_codelist_refs)} of {len(held_codelist_refs)} referenced "
                "codelists remain external-reference-only"
            ),
            (
                "official indicator labels do not establish formulas, denominators, "
                "scales or statistical universes"
            ),
            (
                "official unit labels do not establish indicator-specific scale, "
                "denominator or conversion rules"
            ),
            (
                "TIME_PERIOD encoding, observation-period granularity and source "
                "revision rules remain unresolved"
            ),
            "structural grain is a candidate key, not a tested uniqueness contract",
        ]
        if official_failures:
            unresolved_scope.insert(
                2,
                (
                    f"{len(official_failures)} official codelist requests remain blocked; "
                    "failure receipts are retained"
                ),
            )
    else:
        readiness_status = "candidate_only"
        unresolved_scope = [
            "current revision and bounded data access are not verified for the held flow records",
            "codelist contents and labels are not retained in this bundle",
            (
                "units, scales, denominators, indicator definitions and statistical "
                "universes are unresolved"
            ),
            "time encoding and frequency semantics are unresolved",
            "structural grain is a candidate key, not a tested uniqueness contract",
        ]
    external_requests = [
        {
            key: receipt[key]
            for key in (
                "request_url",
                "final_url",
                "method",
                "query",
                "host_policy_id",
                "status_code",
                "retrieved_at",
                "body_sha256",
                "response_bytes",
                "detected_content_type",
                "classification",
                "warning_codes",
            )
            if key in receipt
        }
        for metadata in (official_metadata or {}).values()
        for receipt in [metadata["source_receipt"]]
    ]
    manifest = {
        "version": OUTPUT_VERSION,
        "source_system_id": SIEP_SOURCE_SYSTEM_ID,
        "scope": "held SIEP SDMX structural roles and review-only mapping candidates",
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
        "auto_usable": False,
        "resource_ledger_required": False,
        "sidecar_merge_contract": "metadata_mapping_sidecar_only",
        "evidence": evidence,
        "counts": counts,
        "artifacts": artifacts,
        "existing_normalization_profile": {
            "artifact": "profile-reference.json",
            "semantic_approval_status": "not_approved",
            "review_required": True,
        },
        "readiness": {
            "status": readiness_status,
            "source_layer_usable": False,
            "semantic_approval": False,
            "whole_resource_review_complete": False,
            "auto_usable": False,
            "unresolved_scope": unresolved_scope,
        },
        "retention": {
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "raw_pii_retained": False,
            "value_hashes_retained": False,
            "network_used": network_used,
            "external_requests": external_requests,
        },
        "constraints": [
            "source labels and component IDs remain source claims",
            "no unit conversion or indicator semantic approval is emitted",
            "official public SDMX codelist codes, labels and parents are metadata-only references",
            "no observation rows, sampled values, credentials or PII are retained",
            "official enrichment uses bounded SIEP codelist requests only; no Socrata request",
        ],
    }
    _validate_no_raw_content(manifest)
    manifest_path = output / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="source-foundation artifact root")
    parser.add_argument("--output", type=Path, required=True, help="SIEP mapping output directory")
    parser.add_argument(
        "--fetch-official-codelists",
        action="store_true",
        help="fetch missing held public SIEP codelists through ManagedHttpClient",
    )
    args = parser.parse_args()
    official_metadata = None
    official_failures = None
    network_used = False
    cache_reused = 0
    requested_count = 0
    if args.fetch_official_codelists:
        held = _read_inputs(
            args.root,
            expected_dataflow_count=230,
            expected_dsd_count=10,
        )
        structure_rows = held[4]
        held_refs = sorted(
            {
                _compact_codelist_ref(field["codelist_ref"])
                for structure in structure_rows.values()
                for field in structure["fields"]
                if field["codelist_ref"] is not None
            }
        )
        cached_metadata, cached_failures, cached_failure_history = _load_official_metadata_cache(
            args.output, held_refs
        )
        cache_reused = len(cached_metadata)
        _write_official_metadata_cache(
            args.output, cached_metadata, cached_failures, cached_failure_history
        )
        requested_count = len(set(held_refs) - set(cached_metadata))
        official_metadata, official_failures = fetch_official_codelists(
            held_refs, cached_metadata=cached_metadata
        )
        failure_history = {
            codelist_ref: [dict(entry) for entry in entries]
            for codelist_ref, entries in cached_failure_history.items()
        }
        for codelist_ref in sorted(set(held_refs) - set(cached_metadata)):
            if codelist_ref in cached_failures:
                failure_history.setdefault(codelist_ref, []).append(
                    dict(cached_failures[codelist_ref])
                )
        _write_official_metadata_cache(
            args.output, official_metadata, official_failures, failure_history
        )
        network_used = requested_count > 0
    else:
        failure_history = None
    manifest = build(
        args.root,
        args.output,
        official_metadata=official_metadata,
        official_failures=official_failures,
        official_failure_history=failure_history,
        network_used=network_used,
    )
    print(
        json.dumps(
            {
                "manifest": str((args.output / "manifest.json").resolve()),
                "counts": manifest["counts"],
                "official_cache_reused": cache_reused,
                "official_requests_attempted": requested_count,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
