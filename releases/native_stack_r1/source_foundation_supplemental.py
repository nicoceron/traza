"""Build metadata-only supplemental source-foundation ledgers.

The historical audit checkout is read-only input. This module performs no network
requests, does not retain source rows or values, and never promotes labels into
semantic meaning.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import ipaddress
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

VERSION = "source-foundation-supplemental/1"
CANONICAL_WORKBOOK_INPUT_NAME = "canonical-workbook-input.jsonl.gz"
ANDA_SUPPLEMENT_NAME = "anda-study-supplements.jsonl.gz"
RAW_CONTAINER_KEYS = frozenset(
    {
        "rows",
        "sample_rows",
        "current_rows",
        "raw_rows",
        "rows_csv",
        "features",
        "records",
        "values",
        "sample_values",
        "initial_rows",
        "body",
        "body_text",
    }
)
OUTPUT_RAW_CONTAINER_KEYS = RAW_CONTAINER_KEYS - {"records"}
URL_FIELDS = (
    "asset_url",
    "canonical_url",
    "candidate_child_link",
    "catalog",
    "data_url",
    "documentation_url",
    "download_url",
    "final_url",
    "metadata_endpoint",
    "metadata_url",
    "microdata_page",
    "page_url",
    "query_url",
    "report_url",
    "resolved_url",
    "rows_endpoint",
    "service_url",
    "source_url",
    "study_url",
    "seed_url",
    "url",
)
DISTRIBUTION_FIELDS = frozenset(
    {
        "asset_url",
        "data_url",
        "download_url",
        "query_url",
        "rows_endpoint",
        "service_url",
    }
)
REFERENCE_FIELDS = frozenset({"catalog", "documentation_url"})
CURRENT_REGISTRY_NAMES = (
    "socrata-public-metadata-registry.jsonl.gz",
    "external-metadata-registry.jsonl.gz",
)
CURRENT_SUPPORT_NAMES = (
    "socrata-public-metadata-manifest.json",
    "external-metadata-manifest.json",
    "external-metadata-errors.jsonl",
    "priority-source-recovery-overrides.json",
)
AUDIT_SUPPORT_NAMES = (
    "dane-export-manifest.json",
    "dane-datos-gov-co-export-manifest.json",
    "datos-gov-co-export-manifest.json",
    "dane-error-report.json",
    "dane-error-report.md",
    "colombia-granular-registry-verification-report.json",
    "colombia-granular-registry-verification-report.md",
    "colombia-registry-duplicate-audit.json",
    "evidence_catalog/input_contract.json",
    "outputs/registry-cleanup-20260825/colombia_canonical_data_registry_v3.xlsx",
    "outputs/registry-cleanup-20260825/colombia_canonical_data_registry_v3.xlsx.inspect.ndjson",
)
EXPECTED_FAMILIES = (
    "colombia_canonical_data_registry_v3",
    "current_socrata_metadata_registry",
    "current_external_metadata_registry",
    "dane_anda",
    "dane_cdge",
    "dane_cenu",
    "dane_certified_operations",
    "dane_datos_gov_co",
    "dane_geoportal",
    "dane_national_accounts",
    "dane_population_certificates",
    "dane_powerbi",
    "dane_sen",
    "dane_sieat_historical",
    "dane_sieat_terridata_alternate",
    "dane_siep_sdmx",
    "dane_sipsa",
    "dane_site_assets",
    "dane_technical_library",
    "dane_thematic_downloads",
    "colombia_global_source_candidates",
    "colombia_granular_direct",
    "colombia_granular_discovery",
    "colombia_granular_socrata",
    "colombia_priority_gap",
    "datos_gov_co_global_inventory",
)
EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
SECRET_QUERY_RE = re.compile(
    r"(?i)^(?:token|secret|password|passwd|auth|api[_-]?key|apikey|signature|sig|"
    r"access[_-]?token|credential|private|x-amz-[^=]+)$"
)
SECRET_TEXT_RE = re.compile(
    r"(?i)(?<![\w:-])(?:bearer\s+|api[_-]?key\s*[:=]|access[_-]?token\s*[:=]|"
    r"password\s*[:=]|secret\s*[:=])"
)
SOCRATA_ID_RE = re.compile(r"^[A-Za-z0-9]{4}-[A-Za-z0-9]{4}$")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_text(value: Any, *, limit: int = 512) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text or len(text) > limit or EMAIL_RE.search(text) or SECRET_TEXT_RE.search(text):
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        return None
    return text


def _safe_source_id(value: Any) -> str | int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return _safe_text(value, limit=512)


def _safe_identity_token(value: Any) -> str | int | None:
    safe_id = _safe_source_id(value)
    if isinstance(safe_id, str) and (
        safe_id.casefold().startswith(("http://", "https://")) or SECRET_TEXT_RE.search(safe_id)
    ):
        return f"sha256:{_text_digest(safe_id)}"
    return safe_id


def _safe_scalar(value: Any) -> str | int | float | bool | None:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else None
    return _safe_text(value)


def _relative_label(path: Path, data: Path, audit_root: Path) -> str:
    path = path.resolve()
    data = data.resolve()
    audit_root = audit_root.resolve()
    if path.is_relative_to(data):
        return f"data/{path.relative_to(data).as_posix()}"
    if path.is_relative_to(audit_root):
        return f"audit_root/{path.relative_to(audit_root).as_posix()}"
    return f"external/{path.name}"


def _canonical_url(value: Any) -> dict[str, Any]:
    """Return a safe locator observation without retaining hostile literals."""

    if not isinstance(value, str) or not value.strip():
        return {"status": "missing", "protocol": None, "reason_code": "url_missing"}
    text = value.strip()
    if len(text) > 4096:
        return {"status": "blocked", "protocol": None, "reason_code": "url_too_long"}
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        return {"status": "blocked", "protocol": None, "reason_code": "url_control_character"}
    if any(char.isspace() for char in text):
        return {"status": "blocked", "protocol": None, "reason_code": "url_whitespace"}
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.casefold()
        if scheme not in {"http", "https"}:
            return {"status": "blocked", "protocol": None, "reason_code": "url_scheme_not_http"}
        if parts.username or parts.password:
            return {"status": "blocked", "protocol": scheme, "reason_code": "url_userinfo"}
        if EMAIL_RE.search(unquote(parts.path)):
            return {"status": "blocked", "protocol": scheme, "reason_code": "url_pii_path"}
        host = parts.hostname
        if not host:
            return {"status": "blocked", "protocol": scheme, "reason_code": "url_host_missing"}
        host = host.casefold().rstrip(".")
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            return {"status": "blocked", "protocol": scheme, "reason_code": "url_private_host"}
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_unspecified
            or address.is_reserved
        ):
            return {"status": "blocked", "protocol": scheme, "reason_code": "url_private_host"}
        try:
            port = parts.port
        except ValueError:
            return {"status": "blocked", "protocol": scheme, "reason_code": "url_port_invalid"}
        host_literal = f"[{host}]" if ":" in host and not host.startswith("[") else host
        netloc = host_literal if port is None else f"{host_literal}:{port}"
        query_pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=False)
        for key, query_value in query_pairs:
            if SECRET_QUERY_RE.fullmatch(key.strip()) or SECRET_TEXT_RE.search(query_value):
                return {
                    "status": "blocked",
                    "protocol": scheme,
                    "reason_code": "url_sensitive_query",
                }
            if EMAIL_RE.search(query_value):
                return {"status": "blocked", "protocol": scheme, "reason_code": "url_pii_query"}
        query_pairs.sort()
        canonical = urlunsplit((scheme, netloc, parts.path or "/", urlencode(query_pairs), ""))
        return {"status": "observed", "protocol": scheme, "canonical_url": canonical}
    except Exception:
        return {"status": "blocked", "protocol": None, "reason_code": "url_parse_error"}


def _error_codes(record: dict[str, Any]) -> list[str]:
    codes: set[str] = set()
    workbook_url_blockers = record.get("workbook_url_blocker_codes")
    if isinstance(workbook_url_blockers, list):
        codes.update(value for value in workbook_url_blockers if isinstance(value, str) and value)
    if record.get("ok") is False or record.get("verified") is False:
        codes.add("record_not_ok")
    if record.get("body_complete") is False:
        codes.add("body_incomplete")
    if record.get("error") or record.get("errors"):
        codes.add("error_receipt_present")
    status = record.get("http_status")
    if isinstance(status, int):
        if status >= 500:
            codes.add("http_5xx")
        elif status >= 400:
            codes.add("http_4xx")
            if status in {401, 403}:
                codes.add("access_denied")
            if status == 404:
                codes.add("not_found")
    if record.get("error_code"):
        codes.add("source_error_code_present")
    return sorted(codes)


def _receipt_flags(record: dict[str, Any]) -> dict[str, Any]:
    hash_keys = {
        "body_sha256",
        "response_sha256",
        "count_response_sha256",
        "metadata_response_sha256",
        "fingerprint_sha256",
        "source_workbook_sha256",
        "source_row_sha256",
    }
    return {
        "record_ok_present": "ok" in record or "verified" in record,
        "record_ok_true": record.get("ok") is True or record.get("verified") is True,
        "http_status_present": isinstance(record.get("http_status"), int),
        "http_status": record.get("http_status")
        if isinstance(record.get("http_status"), int)
        else None,
        "body_complete_present": "body_complete" in record,
        "body_complete": record.get("body_complete")
        if isinstance(record.get("body_complete"), bool)
        else None,
        "source_hash_present": any(
            key in record and isinstance(record[key], str) for key in hash_keys
        ),
        "bytes_present": isinstance(record.get("bytes"), int)
        or isinstance(record.get("response_bytes"), int),
        "error_present": bool(record.get("error") or record.get("errors")),
    }


def _sample_container(record: dict[str, Any]) -> tuple[bool, list[Any]]:
    for key in ("rows", "sample_rows", "current_rows"):
        value = record.get(key)
        if isinstance(value, list):
            return True, value[:3]
    return False, []


def _count_presence(
    record: dict[str, Any], sample_present: bool, sample_count: int
) -> dict[str, Any]:
    signals: list[str] = []
    for key in (
        "exact_count",
        "total_count",
        "row_count",
        "returned_value_count",
        "dataflow_count",
    ):
        if key in record:
            signals.append(key)
    metadata = record.get("metadata")
    if isinstance(metadata, dict):
        for key in (
            "exact_count",
            "total_count",
            "row_count",
            "returned_value_count",
            "current_row_count",
        ):
            if key in metadata:
                signals.append(f"metadata.{key}")
    return {
        "count_signals": sorted(set(signals)),
        "count_signal_present": bool(signals),
        "sample_rows_present": sample_present,
        "sample_rows_considered": sample_count,
        "bytes_present": isinstance(record.get("bytes"), int)
        or isinstance(record.get("response_bytes"), int),
    }


def _normalize_sample_rows(
    rows: list[Any], headers: list[Any] | None = None
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    safe_headers = [_safe_source_id(value) for value in (headers or [])]
    safe_headers = [str(value) for value in safe_headers if value is not None]
    for row in rows[:3]:
        if isinstance(row, dict):
            attributes = row.get("attributes")
            row = attributes if isinstance(attributes, dict) else row
            normalized.append(
                {
                    str(key): value
                    for key, value in row.items()
                    if str(key) not in RAW_CONTAINER_KEYS
                }
            )
        elif isinstance(row, list) and safe_headers:
            normalized.append({key: value for key, value in zip(safe_headers, row, strict=False)})
    return normalized


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int) and not isinstance(value, bool):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _profile_fields(
    fields: list[dict[str, Any]], rows: list[Any], headers: list[Any] | None = None
) -> dict[str, dict[str, Any]]:
    normalized = _normalize_sample_rows(rows, headers)
    if not normalized:
        return {}
    keys = {str(key) for row in normalized for key in row}
    keys.update(
        str(field["source_field_key"])
        for field in fields
        if field.get("source_field_key") is not None
    )
    profile: dict[str, dict[str, Any]] = {}
    for key in sorted(keys):
        null_count = 0
        non_null_count = 0
        types: set[str] = set()
        for row in normalized:
            value = row.get(key)
            if value is None or key not in row:
                null_count += 1
            else:
                non_null_count += 1
                types.add(_json_type(value))
        if null_count:
            types.add("null")
        profile[key] = {
            "status": "historical_sample_only",
            "rows_considered": len(normalized),
            "non_null_count": non_null_count,
            "null_count": null_count,
            "observed_json_types": sorted(types),
        }
    return profile


def _descriptor_field(item: Any, position: int, source_key: Any = None) -> dict[str, Any] | None:
    if isinstance(item, dict):
        actual_key = source_key
        for candidate in (
            "fieldName",
            "field_name",
            "field",
            "Name",
            "name",
            "Column",
            "column",
            "key",
            "id",
            "ID",
        ):
            if actual_key is None and candidate in item:
                actual_key = item[candidate]
                break
        source_id = None
        for candidate in (
            "source_field_id",
            "StableName",
            "stable_name",
            "variable_id",
            "id",
            "ID",
            "Column",
            "column",
        ):
            if candidate in item and _safe_source_id(item[candidate]) is not None:
                source_id = _safe_source_id(item[candidate])
                break
        field_key = _safe_source_id(actual_key)
        if field_key is None:
            field_key = source_id
        if field_key is None:
            return None
        label = None
        for candidate in ("alias", "label", "Label", "Name", "name", "title"):
            if candidate in item:
                label = _safe_text(item[candidate])
                if label is not None:
                    break
        declared_type = None
        for candidate in (
            "declared_type",
            "DataType",
            "dataType",
            "dataTypeName",
            "type",
            "format",
        ):
            if candidate in item:
                declared_type = _safe_scalar(item[candidate])
                if declared_type is not None:
                    break
        alias = _safe_text(item.get("alias")) if "alias" in item else None
        return {
            "position": position,
            "source_field_id": source_id,
            "source_field_key": field_key,
            "field_name_untrusted": label,
            "declared_type_untrusted": declared_type,
            "alias_untrusted": alias,
        }
    field_key = _safe_source_id(item)
    if field_key is None:
        return None
    return {
        "position": position,
        "source_field_id": field_key,
        "source_field_key": field_key,
        "field_name_untrusted": None,
        "declared_type_untrusted": None,
        "alias_untrusted": None,
    }


def _field_descriptors(value: Any) -> list[dict[str, Any]]:
    descriptors: list[dict[str, Any]] = []
    if isinstance(value, dict):
        for position, (key, item) in enumerate(value.items()):
            descriptor = _descriptor_field(item, position, key)
            if descriptor is not None:
                descriptors.append(descriptor)
    elif isinstance(value, list):
        for position, item in enumerate(value):
            descriptor = _descriptor_field(item, position)
            if descriptor is not None:
                descriptors.append(descriptor)
    return descriptors


def _header_descriptors(headers: Any, labels: dict[Any, Any] | None = None) -> list[dict[str, Any]]:
    if not isinstance(headers, list):
        return []
    result: list[dict[str, Any]] = []
    for position, value in enumerate(headers):
        field_key = _safe_source_id(value)
        if field_key is None:
            result.append(
                {
                    "position": position,
                    "source_field_id": None,
                    "source_field_key": None,
                    "field_name_untrusted": None,
                    "declared_type_untrusted": None,
                    "alias_untrusted": None,
                    "field_status": "anonymous_position_preserved",
                }
            )
            continue
        label = _safe_text(labels.get(value)) if isinstance(labels, dict) else None
        result.append(
            {
                "position": position,
                "source_field_id": field_key,
                "source_field_key": field_key,
                "field_name_untrusted": label,
                "declared_type_untrusted": None,
                "alias_untrusted": None,
            }
        )
    return result


def _dictionary_spec(
    dictionary_id: Any, kind: str, entry_count: int | None = None
) -> dict[str, Any] | None:
    safe_id = _safe_source_id(dictionary_id)
    if safe_id is None:
        return None
    return {
        "dictionary_id": safe_id,
        "dictionary_kind": kind,
        "entry_count": entry_count if isinstance(entry_count, int) and entry_count >= 0 else None,
        "labels_retained": False,
        "values_retained": False,
    }


def _nada_variable_ids(value: Any) -> list[str | int]:
    found: set[str | int] = set()

    def visit(item: Any, variable_context: bool = False) -> None:
        if isinstance(item, dict):
            context = variable_context
            for key in item:
                if str(key).casefold() in {
                    "variables",
                    "variable",
                    "var",
                    "variable_list",
                    "data_dictionary",
                }:
                    context = True
            for key, child in item.items():
                lowered = str(key).casefold()
                if context and lowered in {"id", "variable_id", "var_id", "idno", "key"}:
                    safe_id = _safe_source_id(child)
                    if safe_id is not None:
                        found.add(safe_id)
                if str(key) not in RAW_CONTAINER_KEYS:
                    visit(child, context)
        elif isinstance(item, list):
            for child in item[:1000]:
                visit(child, variable_context)

    visit(value)
    return sorted(found, key=lambda item: (type(item).__name__, str(item)))


def _sdmx_components(
    structure: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(structure, dict):
        return [], []
    metadata = structure.get("metadata")
    if not isinstance(metadata, dict):
        return [], []
    data = metadata.get("data")
    if not isinstance(data, dict):
        return [], []
    structures = data.get("dataStructures")
    if not isinstance(structures, list) or not structures or not isinstance(structures[0], dict):
        return [], []
    components = structures[0].get("dataStructureComponents")
    if not isinstance(components, dict):
        return [], []
    fields: list[dict[str, Any]] = []
    dictionaries: list[dict[str, Any]] = []
    dimension_list = components.get("dimensionList")
    if isinstance(dimension_list, dict):
        for collection_name in ("dimensions", "timeDimensions"):
            collection = dimension_list.get(collection_name)
            if not isinstance(collection, list):
                continue
            for position, item in enumerate(collection):
                descriptor = _descriptor_field(item, position)
                if descriptor is None:
                    continue
                descriptor["sdmx_component_role"] = (
                    "dimension" if collection_name == "dimensions" else "time_dimension"
                )
                descriptor["sdmx_position"] = (
                    item.get("position")
                    if isinstance(item, dict) and isinstance(item.get("position"), int)
                    else None
                )
                descriptor["sdmx_component_type"] = (
                    _safe_scalar(item.get("type")) if isinstance(item, dict) else None
                )
                descriptor["sdmx_concept_identity_ref"] = (
                    _safe_text(item.get("conceptIdentity"), limit=2048)
                    if isinstance(item, dict)
                    else None
                )
                fields.append(descriptor)
                local = item.get("localRepresentation") if isinstance(item, dict) else None
                enumeration = local.get("enumeration") if isinstance(local, dict) else None
                descriptor["sdmx_enumeration_ref"] = _safe_text(enumeration, limit=2048)
                dictionary = _dictionary_spec(enumeration, "sdmx_codelist_reference")
                if dictionary is not None:
                    dictionaries.append(dictionary)
    attribute_list = components.get("attributeList")
    if isinstance(attribute_list, dict):
        for position, item in enumerate(attribute_list.get("attributes", [])):
            descriptor = _descriptor_field(item, len(fields) + position)
            if descriptor is not None:
                descriptor["sdmx_component_role"] = "attribute"
                descriptor["sdmx_position"] = (
                    item.get("position")
                    if isinstance(item, dict) and isinstance(item.get("position"), int)
                    else None
                )
                descriptor["sdmx_component_type"] = (
                    _safe_scalar(item.get("type")) if isinstance(item, dict) else None
                )
                descriptor["sdmx_concept_identity_ref"] = (
                    _safe_text(item.get("conceptIdentity"), limit=2048)
                    if isinstance(item, dict)
                    else None
                )
                fields.append(descriptor)
                local = item.get("localRepresentation") if isinstance(item, dict) else None
                enumeration = local.get("enumeration") if isinstance(local, dict) else None
                descriptor["sdmx_enumeration_ref"] = _safe_text(enumeration, limit=2048)
            dictionary = _dictionary_spec(enumeration, "sdmx_codelist_reference")
            if dictionary is not None:
                dictionaries.append(dictionary)
    measure_list = components.get("measureList")
    if isinstance(measure_list, dict):
        descriptor = _descriptor_field(measure_list.get("primaryMeasure"), len(fields))
        if descriptor is not None:
            primary = measure_list.get("primaryMeasure")
            descriptor["sdmx_component_role"] = "primary_measure"
            descriptor["sdmx_position"] = (
                primary.get("position")
                if isinstance(primary, dict) and isinstance(primary.get("position"), int)
                else None
            )
            descriptor["sdmx_component_type"] = (
                _safe_scalar(primary.get("type")) if isinstance(primary, dict) else None
            )
            descriptor["sdmx_concept_identity_ref"] = (
                _safe_text(primary.get("conceptIdentity"), limit=2048)
                if isinstance(primary, dict)
                else None
            )
            descriptor["sdmx_enumeration_ref"] = None
            fields.append(descriptor)
    return fields, dictionaries


def _family_for_name(name: str) -> str:
    stem = name.casefold()
    if stem == "socrata-public-metadata-registry.jsonl.gz":
        return "current_socrata_metadata_registry"
    if stem == "external-metadata-registry.jsonl.gz":
        return "current_external_metadata_registry"
    if stem in {
        "colombia_canonical_data_registry_v3.xlsx",
        "colombia_canonical_data_registry_v3.xlsx.inspect.ndjson",
        CANONICAL_WORKBOOK_INPUT_NAME,
    }:
        return "colombia_canonical_data_registry_v3"
    if stem in {
        "dane-anda-studies-final.jsonl.gz",
        "dane-anda-studies-repaired.jsonl.gz",
        "dane-anda-studies.jsonl.gz",
        ANDA_SUPPLEMENT_NAME,
    }:
        return "dane_anda"
    mapping = (
        ("dane-cdge-catalog", "dane_cdge"),
        ("dane-cenu-api", "dane_cenu"),
        ("dane-certified-operations", "dane_certified_operations"),
        ("dane-datos-gov-co-datasets", "dane_datos_gov_co"),
        ("dane-geoportal-services", "dane_geoportal"),
        ("dane-national-accounts-embedded", "dane_national_accounts"),
        ("dane-population-certificates", "dane_population_certificates"),
        ("dane-powerbi-viewer-tables", "dane_powerbi"),
        ("dane-sen-catalogs", "dane_sen"),
        ("dane-sieat-historical-catalog", "dane_sieat_historical"),
        ("dane-sieat-terridata-alternate", "dane_sieat_terridata_alternate"),
        ("dane-siep-sdmx-dataflows", "dane_siep_sdmx"),
        ("dane-sipsa-api", "dane_sipsa"),
        ("dane-site-viewer-assets", "dane_site_assets"),
        ("dane-technical-library", "dane_technical_library"),
        ("dane-thematic-downloads", "dane_thematic_downloads"),
        ("colombia-global-source-candidates", "colombia_global_source_candidates"),
        ("colombia-granular-registry-direct-endpoint-verification", "colombia_granular_direct"),
        ("colombia-granular-registry-discovery-seed-verification", "colombia_granular_discovery"),
        ("colombia-granular-registry-socrata-verification", "colombia_granular_socrata"),
        ("colombia-priority-gap-verification", "colombia_priority_gap"),
        ("datos-gov-co-datasets", "datos_gov_co_global_inventory"),
    )
    for prefix, family in mapping:
        if stem.startswith(prefix):
            return family
    return re.sub(r"[^a-z0-9]+", "_", Path(name).stem.casefold()).strip("_") or "unknown"


def _is_current_family(family: str) -> bool:
    return family in {"current_socrata_metadata_registry", "current_external_metadata_registry"}


def _socrata_identity_from_observed_endpoint(
    record: dict[str, Any],
) -> tuple[str, list[str]] | None:
    candidate = next(
        (
            record.get(key)
            for key in ("dataset_id", "id", "record_id", "source_id")
            if record.get(key) is not None
        ),
        None,
    )
    if not isinstance(candidate, str) or not SOCRATA_ID_RE.fullmatch(candidate):
        return None
    observed_urls: list[str] = []
    for field in URL_FIELDS:
        value = record.get(field)
        if isinstance(value, str):
            observed_urls.append(value)
    catalog = record.get("catalog")
    if isinstance(catalog, dict):
        for field in ("permalink", "link", "metadata_endpoint", "rows_endpoint", "url"):
            value = catalog.get(field)
            if isinstance(value, str):
                observed_urls.append(value)
    for value in observed_urls:
        normalized = _canonical_url(value)
        canonical = normalized.get("canonical_url")
        if not isinstance(canonical, str):
            continue
        parts = urlsplit(canonical)
        if parts.hostname not in {"datos.gov.co", "www.datos.gov.co"}:
            continue
        if not any(
            segment == candidate or segment.startswith(f"{candidate}.")
            for segment in parts.path.split("/")
            if segment
        ):
            continue
        return f"www.datos.gov.co:{candidate}", [
            "source_issued_socrata_id+observed_official_host+id_path"
        ]
    return None


def _identity_for(family: str, record: dict[str, Any], ordinal: int) -> tuple[str, list[str]]:
    if family == "current_socrata_metadata_registry":
        external_id = _safe_source_id(record.get("external_id"))
        if external_id is not None:
            return f"www.datos.gov.co:{external_id}", ["current_registry.external_id"]
    if family == "current_external_metadata_registry":
        source = _safe_text(record.get("source_system_id"), limit=256) or "unknown-source"
        external_id = _safe_source_id(record.get("external_id"))
        if external_id is not None:
            return f"{source}:{external_id}", ["current_registry.source_system_id+external_id"]
    if family in {
        "colombia_canonical_data_registry_v3",
        "dane_datos_gov_co",
        "datos_gov_co_global_inventory",
        "colombia_granular_socrata",
    }:
        socrata_identity = _socrata_identity_from_observed_endpoint(record)
        if socrata_identity is not None:
            return socrata_identity
    if family == "dane_anda":
        study_id = _safe_source_id(record.get("study_id"))
        if study_id is not None:
            return f"dane-anda:study:{study_id}", ["source_issued.study_id"]
    if family == "dane_cdge":
        item_id = _safe_source_id(record.get("item_id"))
        if item_id is not None:
            return f"dane-cdge:item:{item_id}", ["source_issued.item_id"]
    if family == "colombia_global_source_candidates":
        source_id = _safe_source_id(record.get("source_id"))
        if source_id is not None:
            return f"priority-public-source-seeds:{source_id}", ["source_issued.source_id"]
    if family == "colombia_granular_direct":
        endpoint_id = _safe_source_id(record.get("endpoint_id"))
        if endpoint_id is not None:
            return f"registry-direct:endpoint:{endpoint_id}", ["source_issued.endpoint_id"]
    if family == "colombia_granular_discovery":
        seed = _safe_identity_token(record.get("discovery_seed", record.get("seed_url")))
        if seed is not None:
            return f"registry-discovery-seed:{seed}", ["source_issued.discovery_seed"]
    if family == "colombia_priority_gap":
        gap_id = _safe_source_id(record.get("id", record.get("row")))
        if gap_id is not None:
            return f"priority-gap:{gap_id}", ["source_issued.id"]
    for key in (
        "dataset_id",
        "record_id",
        "id",
        "source_id",
        "record_id",
        "endpoint_id",
        "table_name",
        "viewer_id",
    ):
        candidate = _safe_source_id(record.get(key))
        if candidate is not None:
            return f"{family}:{key}:{candidate}", [f"source_issued.{key}"]
    return f"{family}:record:{ordinal}", ["input_record_ordinal"]


def _anda_title_claims(record: dict[str, Any]) -> list[dict[str, str]]:
    """Read literal NADA titles, without treating a title or IDNo as semantics."""
    metadata = record.get("metadata")
    study = metadata.get("study_desc") if isinstance(metadata, dict) else None
    statement = study.get("title_statement") if isinstance(study, dict) else None
    if not isinstance(statement, dict):
        return []
    claims = []
    for key in ("title", "alt_title", "translated_title", "idno"):
        value = _safe_text(statement.get(key), limit=4096)
        if value is not None:
            claims.append(
                {"path": f"metadata.study_desc.title_statement.{key}", "value_untrusted": value}
            )
    return claims


def _claim_for(
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    subrecord_path: str | None = None,
) -> dict[str, Any]:
    identity_claims: dict[str, str | int] = {}
    for key in (
        "external_id",
        "source_system_id",
        "dataset_id",
        "study_id",
        "item_id",
        "source_id",
        "endpoint_id",
        "discovery_seed",
        "id",
        "row",
        "viewer_id",
        "table_name",
        "file_id",
    ):
        safe_id = _safe_source_id(record.get(key))
        if safe_id is not None:
            identity_claims[key] = safe_id
    title = None
    for key in (
        "title_untrusted",
        "source_name",
        "live_name",
        "title",
        "table_name",
        "dataset_group",
    ):
        title = _safe_text(record.get(key))
        if title is not None:
            break
    anda_titles = _anda_title_claims(record) if family == "dane_anda" else []
    if title is None:
        title = next(
            (item["value_untrusted"] for item in anda_titles if item["path"].endswith(".title")),
            None,
        )
    kind = None
    for key in ("resource_kind", "record_type", "artifact_type", "asset_type", "format"):
        kind = _safe_text(record.get(key), limit=128)
        if kind is not None:
            break
    provenance: dict[str, str | int] = {}
    for key in (
        "source_workbook_sha256",
        "source_workbook_path",
        "source_row_sha256",
        "sheet_name_untrusted",
        "sheet_row_number",
    ):
        safe_value = _safe_source_id(record.get(key))
        if safe_value is not None:
            provenance[key] = safe_value
    claim = {
        "input": input_label,
        "record_ordinal": ordinal,
        "subrecord_path": subrecord_path,
        "identity_claims": identity_claims,
        "resource_kind_untrusted": kind,
        "title_untrusted": title,
    }
    if provenance:
        claim["workbook_provenance"] = provenance
    if anda_titles:
        claim["study_title_claims"] = anda_titles
    return {key: value for key, value in claim.items() if value is not None}


def _safe_binding(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _safe_binding(item)
            for key, item in value.items()
            if str(key) not in RAW_CONTAINER_KEYS
        }
    if isinstance(value, list):
        return [_safe_binding(item) for item in value[:1000]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return _safe_scalar(value)
    return None


class _Ledger:
    def __init__(self) -> None:
        self.resources: dict[str, dict[str, Any]] = {}
        self.relations: dict[str, dict[str, Any]] = {}
        self.fields: dict[str, dict[str, Any]] = {}
        self.locator_index: defaultdict[str, set[str]] = defaultdict(set)
        self.family_resource_ids: defaultdict[str, set[str]] = defaultdict(set)
        self.family_relation_ids: defaultdict[str, set[str]] = defaultdict(set)
        self.family_field_ids: defaultdict[str, set[str]] = defaultdict(set)
        self.family_inputs: defaultdict[str, set[str]] = defaultdict(set)
        self.family_counts: defaultdict[str, Counter] = defaultdict(Counter)
        self.family_blockers: defaultdict[str, set[str]] = defaultdict(set)
        self.current_ids: set[str] = set()
        self.audit_ids: set[str] = set()

    def resource(self, identity: str, role: str, family: str, kind: str) -> dict[str, Any]:
        existing = self.resources.get(identity)
        if existing is not None:
            return existing
        item = {
            "source_identity": identity,
            "record_role": role,
            "identity_basis": set(),
            "source_families": set(),
            "normalized_resource_kinds": set(),
            "canonical_urls": set(),
            "protocols": set(),
            "url_observations": [],
            "source_claims": [],
            "source_claim_keys": set(),
            "observed_evidence": [],
            "observed_evidence_keys": set(),
            "field_binding_ids": set(),
            "distribution_source_identities": set(),
            "locator_source_identities": set(),
            "reference_source_identities": set(),
            "blocker_codes": set(),
            "observation_count": 0,
            "current_observation_count": 0,
            "audit_observation_count": 0,
            "schema_statuses": Counter(),
            "sample_profile_observations": 0,
            "declared_schema_observations": 0,
            "count_signal_observations": 0,
            "receipt_observations": 0,
        }
        self.resources[identity] = item
        return item

    def observe_resource(
        self,
        identity: str,
        role: str,
        family: str,
        kind: str,
        identity_basis: Iterable[str],
        claim: dict[str, Any],
        record: dict[str, Any],
        input_label: str,
        ordinal: int,
        source_role: str,
        subrecord_path: str | None = None,
        schema_status: str | None = None,
        sample_count: int = 0,
        sample_present: bool = False,
    ) -> dict[str, Any]:
        item = self.resource(identity, role, family, kind)
        item["identity_basis"].update(identity_basis)
        item["source_families"].add(family)
        safe_kind = _safe_text(kind, limit=128)
        if safe_kind:
            item["normalized_resource_kinds"].add(safe_kind)
        claim_key = _canonical_json(claim)
        if claim_key not in item["source_claim_keys"]:
            item["source_claim_keys"].add(claim_key)
            item["source_claims"].append(claim)
        blockers = _error_codes(record)
        item["blocker_codes"].update(blockers)
        flags = _receipt_flags(record)
        counts = _count_presence(record, sample_present, sample_count)
        record_status = (
            record.get("ok")
            if isinstance(record.get("ok"), bool)
            else record.get("verified")
            if isinstance(record.get("verified"), bool)
            else None
        )
        evidence = {
            "input": input_label,
            "record_ordinal": ordinal,
            "subrecord_path": subrecord_path,
            "record_ok": record_status,
            "receipt_presence": flags,
            "field_schema_presence": schema_status or "unavailable",
            "count_presence": counts,
            "blocker_codes": blockers,
            "sample_rows_retained": False,
            "raw_values_retained": False,
        }
        evidence_key = _canonical_json(evidence)
        if evidence_key not in item["observed_evidence_keys"]:
            item["observed_evidence_keys"].add(evidence_key)
            item["observed_evidence"].append(evidence)
        item["observation_count"] += 1
        item[f"{source_role}_observation_count"] += 1
        item["schema_statuses"][schema_status or "unavailable"] += 1
        item["sample_profile_observations"] += bool(sample_present and sample_count)
        item["declared_schema_observations"] += int(
            schema_status in {"metadata_declared", "metadata_declared_and_sample_profiled", "mixed"}
        )
        item["count_signal_observations"] += int(counts["count_signal_present"])
        item["receipt_observations"] += int(
            flags["record_ok_present"]
            or flags["http_status_present"]
            or flags["source_hash_present"]
        )
        self.family_resource_ids[family].add(identity)
        self.family_inputs[family].add(input_label)
        self.family_counts[family]["observations"] += 1
        self.family_counts[family]["blocker_observations"] += int(bool(blockers))
        self.family_blockers[family].update(blockers)
        if source_role == "current":
            self.current_ids.add(identity)
        else:
            self.audit_ids.add(identity)
        return item

    def add_locator(self, item: dict[str, Any], field: str, value: Any) -> dict[str, Any]:
        result = _canonical_url(value)
        observation = {
            "field": field,
            "status": result["status"],
            "protocol": result.get("protocol"),
        }
        if result.get("reason_code"):
            observation["reason_code"] = result["reason_code"]
            item["blocker_codes"].add(result["reason_code"])
        canonical = result.get("canonical_url")
        if canonical:
            item["canonical_urls"].add(canonical)
            item["protocols"].add(result["protocol"])
            self.locator_index[canonical].add(item["source_identity"])
        existing_keys = {_canonical_json(existing) for existing in item["url_observations"]}
        if _canonical_json(observation) not in existing_keys:
            item["url_observations"].append(observation)
        return result

    def add_relation(
        self,
        relation_type: str,
        family: str,
        source_identity: str,
        target_identity: str,
        input_label: str,
        ordinal: int,
        subrecord_path: str | None,
        source_claim: dict[str, Any],
        locator_status: str | None = None,
    ) -> None:
        relation_id = f"relation:{_digest([relation_type, source_identity, target_identity])}"
        item = self.relations.get(relation_id)
        if item is None:
            item = {
                "relation_id": relation_id,
                "relation_type": relation_type,
                "from_source_identity": source_identity,
                "to_source_identity": target_identity,
                "source_claims": [],
                "observed_evidence": [],
                "locator_statuses": set(),
                "review_required": True,
                "semantic_auto_promoted": False,
            }
            if relation_type == "DISTRIBUTION_OF":
                item["dataset_source_identity"] = source_identity
                item["distribution_source_identity"] = target_identity
            elif relation_type == "LAYER_OF":
                item["parent_source_identity"] = source_identity
                item["child_source_identity"] = target_identity
            elif relation_type == "REFERENCES":
                item["source_source_identity"] = source_identity
                item["referenced_source_identity"] = target_identity
            elif relation_type == "SOURCE_LOCATOR_OF":
                item["source_resource_identity"] = source_identity
                item["locator_source_identity"] = target_identity
            elif relation_type == "CANDIDATE_LINK":
                item["candidate_source_identity"] = source_identity
                item["linked_source_identity"] = target_identity
            self.relations[relation_id] = item
        claim_key = _canonical_json(source_claim)
        if claim_key not in {_canonical_json(existing) for existing in item["source_claims"]}:
            item["source_claims"].append(source_claim)
        evidence = {
            "input": input_label,
            "record_ordinal": ordinal,
            "subrecord_path": subrecord_path,
            "locator_status": locator_status,
            "raw_rows_retained": False,
        }
        if _canonical_json(evidence) not in {
            _canonical_json(existing) for existing in item["observed_evidence"]
        }:
            item["observed_evidence"].append(evidence)
        if locator_status:
            item["locator_statuses"].add(locator_status)
        self.family_relation_ids[family].add(relation_id)

    def add_fields(
        self,
        *,
        source_identity: str,
        family: str,
        input_label: str,
        ordinal: int,
        binding_kind: str,
        source_binding: dict[str, Any],
        declared_fields: list[dict[str, Any]],
        sample_rows: list[Any],
        sample_headers: list[Any] | None = None,
        dictionaries: list[dict[str, Any]] | None = None,
    ) -> str:
        declarations = declared_fields
        if not declarations and isinstance(sample_headers, list):
            declarations = _header_descriptors(sample_headers)
        profiles = _profile_fields(declarations, sample_rows, sample_headers)
        fields: list[dict[str, Any]] = []
        for descriptor in declarations:
            field = dict(descriptor)
            field["observed_sample_profile"] = profiles.get(str(field["source_field_key"]))
            fields.append(field)
        if not fields and profiles:
            for position, key in enumerate(sorted(profiles)):
                fields.append(
                    {
                        "position": position,
                        "source_field_id": key,
                        "source_field_key": key,
                        "field_name_untrusted": None,
                        "declared_type_untrusted": None,
                        "alias_untrusted": None,
                        "observed_sample_profile": profiles[key],
                    }
                )
        if fields and profiles:
            schema_status = "metadata_declared_and_sample_profiled"
        elif fields:
            schema_status = "metadata_declared"
        elif profiles:
            schema_status = "sample_profile_only"
        else:
            schema_status = "unavailable"
        safe_dictionaries = []
        for dictionary in dictionaries or []:
            if not isinstance(dictionary, dict):
                continue
            dictionary_id = _safe_source_id(dictionary.get("dictionary_id"))
            if dictionary_id is None:
                continue
            safe_dictionaries.append(
                {
                    "dictionary_id": dictionary_id,
                    "dictionary_kind": _safe_text(dictionary.get("dictionary_kind"), limit=128),
                    "entry_count": dictionary.get("entry_count")
                    if isinstance(dictionary.get("entry_count"), int)
                    else None,
                    "labels_retained": False,
                    "values_retained": False,
                }
            )
        record = {
            "source_identity": source_identity,
            "source_family": family,
            "input": input_label,
            "input_record_ordinal": ordinal,
            "binding_kind": binding_kind,
            "binding_scope": schema_status,
            "source_binding": _safe_binding(source_binding),
            "fields": fields,
            "dictionaries": sorted(
                safe_dictionaries,
                key=lambda item: (str(item["dictionary_kind"]), str(item["dictionary_id"])),
            ),
            "schema_status": schema_status,
            "metadata_declared": bool(fields and declarations),
            "observed_values_profiled": bool(profiles),
            "sample_rows_considered": min(
                3, len(_normalize_sample_rows(sample_rows, sample_headers))
            ),
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "individual_value_hashes_retained": False,
            "semantic_auto_promoted": False,
            "review_required": True,
        }
        binding_id = f"field-binding:{_digest(record)}"
        record["field_binding_id"] = binding_id
        existing = self.fields.get(binding_id)
        if existing is not None and existing != record:
            raise ValueError("SUPPLEMENTAL_FIELD_BINDING_CONFLICT")
        self.fields[binding_id] = record
        resource = self.resources[source_identity]
        resource["field_binding_ids"].add(binding_id)
        self.family_field_ids[family].add(binding_id)
        return binding_id


def _generic_declared_fields(record: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    metadata = record.get("metadata")
    if isinstance(metadata, dict):
        for path, value in (
            ("metadata.columns", metadata.get("columns")),
            ("metadata.fields", metadata.get("fields")),
            (
                "metadata.properties",
                metadata.get("properties")
                if isinstance(metadata.get("properties"), list)
                else None,
            ),
            ("metadata.document_fields", metadata.get("document_fields")),
            ("metadata.operation_fields", metadata.get("operation_fields")),
        ):
            descriptors = _field_descriptors(value)
            if descriptors:
                return descriptors, path
        schema = metadata.get("result_schema")
        if isinstance(schema, dict):
            descriptors = _field_descriptors(schema.get("properties"))
            if descriptors:
                return descriptors, "metadata.result_schema.properties"
        entity_schema = metadata.get("entity_schema")
        if isinstance(entity_schema, dict):
            descriptors = _field_descriptors(entity_schema.get("Properties"))
            if descriptors:
                return descriptors, "metadata.entity_schema.Properties"
        headers = metadata.get("headers")
        if isinstance(headers, list):
            descriptors = _header_descriptors(headers)
            if descriptors:
                return descriptors, "metadata.headers"
    for key in ("fields", "headers"):
        descriptors = (
            _header_descriptors(record.get(key))
            if key == "headers"
            else _field_descriptors(record.get(key))
        )
        if descriptors:
            return descriptors, key
    return [], ""


def _sample_profile_status(
    samples: list[Any], fields: list[dict[str, Any]], headers: list[Any] | None = None
) -> tuple[str, int, bool]:
    present = bool(samples)
    count = len(_normalize_sample_rows(samples[:3], headers))
    if fields and count:
        return "metadata_declared_and_sample_profiled", count, present
    if fields:
        return "metadata_declared", count, present
    if count:
        return "sample_profile_only", count, present
    return "unavailable", count, present


def _add_binding(
    ledger: _Ledger,
    *,
    resource: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    binding_kind: str,
    source_binding: dict[str, Any],
    declared_fields: list[dict[str, Any]],
    sample_rows: list[Any],
    sample_headers: list[Any] | None = None,
    dictionaries: list[dict[str, Any]] | None = None,
) -> str:
    return ledger.add_fields(
        source_identity=resource["source_identity"],
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        binding_kind=binding_kind,
        source_binding=_safe_binding(source_binding),
        declared_fields=declared_fields,
        sample_rows=sample_rows[:3],
        sample_headers=sample_headers,
        dictionaries=dictionaries,
    )


def _add_locator_relation(
    ledger: _Ledger,
    *,
    parent: dict[str, Any],
    family: str,
    record: dict[str, Any],
    input_label: str,
    ordinal: int,
    subrecord_path: str,
    field: str,
    value: Any,
    source_role: str,
    record_claim: dict[str, Any],
) -> None:
    if not isinstance(value, str) or not value.strip():
        return
    normalized = ledger.add_locator(parent, field, value)
    target_kind = "distribution" if field in DISTRIBUTION_FIELDS else "locator"
    digest_source = normalized.get("canonical_url") or value
    locator_digest = _text_digest(digest_source)
    child_identity = f"{parent['source_identity']}:{target_kind}:{field}:sha256:{locator_digest}"
    child = ledger.observe_resource(
        child_identity,
        target_kind,
        family,
        target_kind,
        ["parent_identity+locator_field+full_sha256"],
        {
            "input": input_label,
            "record_ordinal": ordinal,
            "subrecord_path": subrecord_path,
            "locator_field": field,
            "locator_status": normalized["status"],
            "protocol": normalized.get("protocol"),
        },
        record,
        input_label,
        ordinal,
        source_role,
        subrecord_path,
        "unavailable",
        0,
        False,
    )
    ledger.add_locator(child, field, value)
    if target_kind == "distribution":
        parent["distribution_source_identities"].add(child_identity)
        relation_type = "DISTRIBUTION_OF"
    else:
        parent["locator_source_identities"].add(child_identity)
        relation_type = "SOURCE_LOCATOR_OF"
    relation_claim = {
        **record_claim,
        "locator_field": field,
        "locator_status": normalized["status"],
        "protocol": normalized.get("protocol"),
    }
    ledger.add_relation(
        relation_type,
        family,
        parent["source_identity"],
        child_identity,
        input_label,
        ordinal,
        subrecord_path,
        relation_claim,
        normalized["status"],
    )


def _add_generic_record(
    ledger: _Ledger,
    *,
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    source_role: str,
    identity: str,
    identity_basis: list[str],
    kind: str,
    subrecord_path: str | None = None,
    urls: Iterable[tuple[str, Any]] = (),
    binding_kind: str | None = None,
    source_binding: dict[str, Any] | None = None,
    declared_fields: list[dict[str, Any]] | None = None,
    sample_rows: list[Any] | None = None,
    sample_headers: list[Any] | None = None,
    dictionaries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    present, record_samples = _sample_container(record)
    actual_samples = (sample_rows if sample_rows is not None else record_samples)[:3]
    profile_count = len(_normalize_sample_rows(actual_samples, sample_headers))
    fields = declared_fields
    field_path = ""
    if fields is None:
        fields, field_path = _generic_declared_fields(record)
    status, _, _ = _sample_profile_status(actual_samples, fields, sample_headers)
    claim = _claim_for(record, family, input_label, ordinal, subrecord_path)
    resource = ledger.observe_resource(
        identity,
        "resource",
        family,
        kind,
        identity_basis,
        claim,
        record,
        input_label,
        ordinal,
        source_role,
        subrecord_path,
        status,
        profile_count,
        present,
    )
    for field, value in urls:
        if field in URL_FIELDS:
            _add_locator_relation(
                ledger,
                parent=resource,
                family=family,
                record=record,
                input_label=input_label,
                ordinal=ordinal,
                subrecord_path=subrecord_path or "record",
                field=field,
                value=value,
                source_role=source_role,
                record_claim=claim,
            )
    _add_binding(
        ledger,
        resource=resource,
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        binding_kind=binding_kind or f"{family}_schema",
        source_binding={"field_path": field_path, **(source_binding or {})},
        declared_fields=fields or [],
        sample_rows=actual_samples,
        sample_headers=sample_headers,
        dictionaries=dictionaries,
    )
    return resource


def _sdmx_xml_components(payload: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Use the repository's bounded XML parser when a held XML body exists."""

    from cpdi_parsers import inspect_sdmx_structure

    inspection = inspect_sdmx_structure(payload)
    fields: list[dict[str, Any]] = []
    dictionaries: list[dict[str, Any]] = []
    mapping = inspection.mappings[0] if inspection.mappings else None
    if mapping is None:
        return fields, dictionaries, "parser_empty"
    for position, descriptor in enumerate(mapping.fields):
        fields.append(
            {
                "position": position,
                "source_field_id": descriptor.component_id,
                "source_field_key": descriptor.component_id,
                "field_name_untrusted": None,
                "declared_type_untrusted": descriptor.role,
                "alias_untrusted": None,
            }
        )
        reference = descriptor.codelist_ref or descriptor.enumeration_ref
        if reference is not None and reference.id:
            dictionary_id = ":".join(
                part for part in (reference.agency_id, reference.id, reference.version) if part
            )
            entry_count = next(
                (
                    len(codes.codes)
                    for codes in inspection.codelists
                    if codes.reference.id == reference.id
                    and codes.reference.agency_id == reference.agency_id
                    and codes.reference.version == reference.version
                ),
                None,
            )
            dictionary = _dictionary_spec(dictionary_id, "sdmx_codelist_reference", entry_count)
            if dictionary is not None:
                dictionaries.append(dictionary)
    return fields, dictionaries, "parser_resolved_structure_xml"


def _sdmx_xml_payload(record: dict[str, Any], structure: dict[str, Any] | None) -> bytes | None:
    for container in (record, structure if isinstance(structure, dict) else {}):
        for key in ("structure_xml", "structure_xml_bytes", "xml_payload"):
            value = container.get(key)
            if isinstance(value, str) and value.lstrip().startswith("<"):
                return value.encode("utf-8")
            if isinstance(value, (bytes, bytearray, memoryview)):
                return bytes(value)
    return None


def _process_arcgis_child(
    ledger: _Ledger,
    *,
    parent: dict[str, Any],
    family: str,
    record: dict[str, Any],
    child: dict[str, Any],
    child_index: int,
    input_label: str,
    ordinal: int,
    source_role: str,
    binding_kind: str,
) -> None:
    layer_id = _safe_source_id(child.get("id"))
    token = str(layer_id) if layer_id is not None else f"ordinal-{child_index}"
    child_identity = f"{parent['source_identity']}:layer:{token}"
    metadata = child.get("metadata") if isinstance(child.get("metadata"), dict) else {}
    fields = _field_descriptors(metadata.get("fields"))
    samples = child.get("rows") if isinstance(child.get("rows"), list) else []
    sample_count = len(_normalize_sample_rows(samples[:3]))
    child_record = dict(child)
    child_record["record_type"] = "arcgis_child_layer"
    child_claim = _claim_for(
        {**record, **child, "id": layer_id},
        family,
        input_label,
        ordinal,
        f"layers[{child_index}]",
    )
    child_resource = ledger.observe_resource(
        child_identity,
        "resource",
        family,
        "arcgis_child_layer",
        [
            "parent_identity+source_issued.child_layer_id"
            if layer_id is not None
            else "parent_identity+child_ordinal"
        ],
        child_claim,
        child_record,
        input_label,
        ordinal,
        source_role,
        f"layers[{child_index}]",
        "metadata_declared_and_sample_profiled"
        if fields and sample_count
        else "metadata_declared"
        if fields
        else "sample_profile_only"
        if sample_count
        else "unavailable",
        sample_count,
        bool(samples),
    )
    parent["distribution_source_identities"].add(child_identity)
    ledger.add_relation(
        "LAYER_OF",
        family,
        parent["source_identity"],
        child_identity,
        input_label,
        ordinal,
        f"layers[{child_index}]",
        {"child_layer_id": layer_id, "child_name_untrusted": _safe_text(child.get("name"))},
        "observed",
    )
    dictionaries: list[dict[str, Any]] = []
    for field in metadata.get("fields", []) if isinstance(metadata.get("fields"), list) else []:
        if not isinstance(field, dict) or field.get("domain") is None:
            continue
        field_key = field.get("name", field.get("fieldName"))
        dictionary = _dictionary_spec(f"field:{field_key}:domain", "arcgis_domain_declared")
        if dictionary is not None:
            dictionaries.append(dictionary)
    _add_binding(
        ledger,
        resource=child_resource,
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        binding_kind=binding_kind,
        source_binding={
            "child_layer_id": layer_id,
            "child_layer_name_untrusted": _safe_text(child.get("name")),
            "field_path": "metadata.fields",
        },
        declared_fields=fields,
        sample_rows=samples[:3],
        dictionaries=dictionaries,
    )
    for field in ("metadata_url", "rows_endpoint"):
        _add_locator_relation(
            ledger,
            parent=child_resource,
            family=family,
            record=child_record,
            input_label=input_label,
            ordinal=ordinal,
            subrecord_path=f"layers[{child_index}].{field}",
            field=field,
            value=child.get(field),
            source_role=source_role,
            record_claim=child_claim,
        )


def _process_arcgis(
    ledger: _Ledger,
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    source_role: str,
) -> None:
    if family == "dane_cdge":
        identity, basis = _identity_for(family, record, ordinal)
        kind = "cdge_catalog_item"
        urls = (("catalog", record.get("catalog")),)
    else:
        identity = f"dane-geoportal:service:{ordinal}"
        basis = ["input_record_ordinal.service"]
        kind = "arcgis_service"
        urls = (("service_url", record.get("service_url")),)
    resource = _add_generic_record(
        ledger,
        record=record,
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        source_role=source_role,
        identity=identity,
        identity_basis=basis,
        kind=kind,
        urls=urls,
        binding_kind="arcgis_service_metadata",
        declared_fields=[],
        sample_rows=[],
    )
    child_items: list[dict[str, Any]] = []
    if family == "dane_cdge":
        sample = record.get("dataset_samples")
        if isinstance(sample, dict) and isinstance(sample.get("layers"), list):
            child_items.extend(item for item in sample["layers"] if isinstance(item, dict))
    else:
        child_items.extend(item for item in record.get("layers", []) if isinstance(item, dict))
    for index, child in enumerate(child_items):
        _process_arcgis_child(
            ledger,
            parent=resource,
            family=family,
            record=record,
            child=child,
            child_index=index,
            input_label=input_label,
            ordinal=ordinal,
            source_role=source_role,
            binding_kind="arcgis_child_layer_fields",
        )
    metadata = record.get("metadata")
    declared_layers = metadata.get("layers", []) if isinstance(metadata, dict) else []
    for index, child in enumerate(declared_layers if isinstance(declared_layers, list) else []):
        if not isinstance(child, dict) or child.get("id") is None:
            continue
        child_id = _safe_source_id(child.get("id"))
        if child_id is None:
            continue
        expected = f"{identity}:layer:{child_id}"
        if expected not in ledger.resources:
            placeholder = dict(child)
            placeholder["ok"] = False
            _process_arcgis_child(
                ledger,
                parent=resource,
                family=family,
                record=record,
                child=placeholder,
                child_index=index,
                input_label=input_label,
                ordinal=ordinal,
                source_role=source_role,
                binding_kind="arcgis_declared_child_layer_fields",
            )


def _process_generic(
    ledger: _Ledger,
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    source_role: str,
) -> None:
    identity, basis = _identity_for(family, record, ordinal)
    declared_fields, field_path = _generic_declared_fields(record)
    _present, samples = _sample_container(record)
    headers = None
    if isinstance(record.get("headers"), list):
        headers = record["headers"]
    elif isinstance(record.get("metadata"), dict) and isinstance(
        record["metadata"].get("headers"), list
    ):
        headers = record["metadata"]["headers"]
    urls = [(key, record.get(key)) for key in URL_FIELDS if key in record]
    witnesses = record.get("url_witnesses")
    if isinstance(witnesses, list):
        for witness in witnesses[:1000]:
            if not isinstance(witness, dict):
                continue
            field = witness.get("locator_field")
            value = witness.get("canonical_url")
            if field in URL_FIELDS and isinstance(value, str):
                urls.append((field, value))
    dictionaries: list[dict[str, Any]] = []
    metadata = record.get("metadata")
    if isinstance(metadata, dict):
        fields_value = metadata.get("fields")
        if isinstance(fields_value, list):
            for descriptor in fields_value:
                if isinstance(descriptor, dict) and descriptor.get("domain") is not None:
                    field_key = descriptor.get("name", descriptor.get("fieldName"))
                    dictionary = _dictionary_spec(
                        f"field:{field_key}:domain", "arcgis_domain_declared"
                    )
                    if dictionary is not None:
                        dictionaries.append(dictionary)
        query_filters = metadata.get("query_filters")
        variables = query_filters.get("variables") if isinstance(query_filters, dict) else None
        if isinstance(variables, list):
            declared_fields = declared_fields + [
                {
                    "position": len(declared_fields) + index,
                    "source_field_id": _safe_source_id(value),
                    "source_field_key": _safe_source_id(value),
                    "field_name_untrusted": None,
                    "declared_type_untrusted": None,
                    "alias_untrusted": None,
                }
                for index, value in enumerate(variables)
                if _safe_source_id(value) is not None
            ]
    if family == "dane_powerbi":
        binding_kind = "powerbi_table_entity_schema"
    elif family in {"dane_sen", "dane_thematic_downloads"}:
        binding_kind = "tabular_sheet_schema"
    elif family == "dane_cenu":
        binding_kind = "api_result_schema"
    elif family == "dane_datos_gov_co":
        binding_kind = "socrata_columns"
    elif family == "colombia_global_source_candidates":
        binding_kind = "global_candidate_metadata_columns"
    elif family == "colombia_canonical_data_registry_v3":
        binding_kind = "canonical_workbook_metadata"
    elif family.startswith("colombia_granular") or family == "colombia_priority_gap":
        binding_kind = "registry_verification_schema"
    else:
        binding_kind = f"{family}_schema"
    resource = _add_generic_record(
        ledger,
        record=record,
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        source_role=source_role,
        identity=identity,
        identity_basis=basis,
        kind=_safe_text(record.get("resource_kind"), limit=128)
        or _safe_text(record.get("record_type"), limit=128)
        or "unknown",
        urls=urls,
        binding_kind=binding_kind,
        source_binding={"field_path": field_path},
        declared_fields=declared_fields,
        sample_rows=samples,
        sample_headers=headers,
        dictionaries=dictionaries,
    )
    for collection_key in ("candidate_child_links", "actual_access_points"):
        links = record.get(collection_key)
        if not isinstance(links, list):
            continue
        for index, link in enumerate(links[:1000]):
            if isinstance(link, str):
                _add_locator_relation(
                    ledger,
                    parent=resource,
                    family=family,
                    record=record,
                    input_label=input_label,
                    ordinal=ordinal,
                    subrecord_path=f"{collection_key}[{index}]",
                    field="candidate_child_link",
                    value=link,
                    source_role=source_role,
                    record_claim=_claim_for(
                        record, family, input_label, ordinal, f"{collection_key}[{index}]"
                    ),
                )
    sheets = record.get("sheets")
    if isinstance(sheets, list):
        for index, sheet in enumerate(sheets):
            if not isinstance(sheet, dict):
                continue
            sheet_headers = sheet.get("headers") if isinstance(sheet.get("headers"), list) else None
            sheet_rows = sheet.get("rows") if isinstance(sheet.get("rows"), list) else []
            sheet_fields = _header_descriptors(sheet_headers)
            _add_binding(
                ledger,
                resource=resource,
                family=family,
                input_label=input_label,
                ordinal=ordinal,
                binding_kind="tabular_sheet_schema",
                source_binding={
                    "sheet_position": index,
                    "sheet_name_untrusted": _safe_text(sheet.get("name")),
                    "field_path": "sheets[].headers",
                },
                declared_fields=sheet_fields,
                sample_rows=sheet_rows[:3],
                sample_headers=sheet_headers,
            )
    if family == "dane_thematic_downloads" and isinstance(record.get("sheets"), list):
        for index, sheet_name in enumerate(record["sheets"]):
            if isinstance(sheet_name, str):
                _add_binding(
                    ledger,
                    resource=resource,
                    family=family,
                    input_label=input_label,
                    ordinal=ordinal,
                    binding_kind="tabular_sheet_schema",
                    source_binding={
                        "sheet_position": index,
                        "sheet_name_untrusted": _safe_text(sheet_name),
                    },
                    declared_fields=[],
                    sample_rows=[],
                )
    if family == "dane_thematic_downloads" and isinstance(record.get("members"), list):
        for index, member in enumerate(record["members"]):
            if not isinstance(member, dict):
                continue
            member_headers = (
                member.get("headers") if isinstance(member.get("headers"), list) else None
            )
            member_fields = _header_descriptors(member_headers)
            member_rows = member.get("rows") if isinstance(member.get("rows"), list) else []
            _add_binding(
                ledger,
                resource=resource,
                family=family,
                input_label=input_label,
                ordinal=ordinal,
                binding_kind="tabular_member_schema",
                source_binding={
                    "member_position": index,
                    "member_name_untrusted": _safe_text(member.get("name")),
                    "field_path": "members[].headers",
                },
                declared_fields=member_fields,
                sample_rows=member_rows[:3],
                sample_headers=member_headers,
            )


def _sanitize_workbook_input_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """Keep only safe workbook metadata supplied by the bounded extractor."""

    if not isinstance(record, dict):
        return None
    sanitized: dict[str, Any] = {"record_type": "canonical_workbook_row"}
    for key in (
        "source_workbook_sha256",
        "source_workbook_path",
        "source_row_sha256",
        "sheet_name_untrusted",
        "sheet_row_number",
    ):
        value = record.get(key)
        if key == "sheet_row_number":
            if isinstance(value, int) and not isinstance(value, bool):
                sanitized[key] = value
        else:
            safe_value = _safe_text(value, limit=1024)
            if safe_value is not None:
                sanitized[key] = safe_value
    for key in (
        "dataset_id",
        "record_id",
        "id",
        "source_id",
        "endpoint_id",
        "study_id",
        "item_id",
    ):
        safe_value = _safe_source_id(record.get(key))
        if safe_value is not None:
            sanitized[key] = safe_value
    for key in (
        "title_untrusted",
        "source_name",
        "live_name",
        "resource_kind",
        "asset_type",
        "verification_untrusted",
        "status_untrusted",
    ):
        safe_value = _safe_text(record.get(key), limit=512)
        if safe_value is not None:
            sanitized[key] = safe_value
    for key in ("ok", "verified"):
        if isinstance(record.get(key), bool):
            sanitized[key] = record[key]
    if isinstance(record.get("http_status"), int) and not isinstance(record["http_status"], bool):
        sanitized["http_status"] = record["http_status"]

    raw_headers = record.get("metadata_headers", record.get("headers"))
    if isinstance(raw_headers, list):
        sanitized["headers"] = [
            _safe_text(value, limit=512) if isinstance(value, str) and value.strip() else None
            for value in raw_headers
        ]

    url_witnesses: list[dict[str, Any]] = []
    blocker_codes: set[str] = set()
    raw_witnesses = record.get("url_witnesses")
    if isinstance(raw_witnesses, list):
        for witness in raw_witnesses[:1000]:
            if not isinstance(witness, dict):
                continue
            field = witness.get("locator_field")
            if field not in URL_FIELDS:
                field = "url"
            column = _safe_text(witness.get("column_untrusted"), limit=256)
            raw_url = witness.get("canonical_url")
            normalized = _canonical_url(raw_url)
            safe_witness = {
                "locator_field": field,
                "column_untrusted": column,
                "status": normalized["status"],
                "protocol": normalized.get("protocol"),
            }
            if normalized.get("canonical_url"):
                safe_witness["canonical_url"] = normalized["canonical_url"]
            if normalized.get("reason_code"):
                safe_witness["reason_code"] = normalized["reason_code"]
                blocker_codes.add(normalized["reason_code"])
            url_witnesses.append(safe_witness)
    for field in URL_FIELDS:
        value = record.get(field)
        if not isinstance(value, str):
            continue
        normalized = _canonical_url(value)
        if normalized.get("canonical_url"):
            sanitized[field] = normalized["canonical_url"]
        elif normalized.get("reason_code"):
            blocker_codes.add(normalized["reason_code"])
    if url_witnesses:
        sanitized["url_witnesses"] = url_witnesses
    if blocker_codes:
        sanitized["workbook_url_blocker_codes"] = sorted(blocker_codes)
    return sanitized


def _process_record(
    ledger: _Ledger,
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    source_role: str,
    context: dict[str, Any],
) -> None:
    if family == "dane_anda":
        _process_anda(ledger, record, family, input_label, ordinal, source_role)
    elif family == "dane_siep_sdmx":
        _process_sdmx(
            ledger,
            record,
            family,
            input_label,
            ordinal,
            source_role,
            context.setdefault("sdmx_structures", {}),
        )
    elif family in {"dane_cdge", "dane_geoportal"}:
        _process_arcgis(ledger, record, family, input_label, ordinal, source_role)
    else:
        _process_generic(ledger, record, family, input_label, ordinal, source_role)


def _finalize_resource(item: dict[str, Any], ledger: _Ledger) -> dict[str, Any]:
    source_identity = item["source_identity"]
    if item["blocker_codes"]:
        status = "blocked"
    elif source_identity in ledger.current_ids and source_identity in ledger.audit_ids:
        status = "review_required"
    else:
        status = "unknown"
    overlap = []
    if source_identity in ledger.current_ids and source_identity in ledger.audit_ids:
        overlap.append("exact_identity_overlap")
    elif source_identity in ledger.audit_ids:
        overlap.append("new_candidate")
    else:
        overlap.append("current_registry_only")
    locator_only_matches = sorted(
        identity
        for url in item["canonical_urls"]
        for identity in ledger.locator_index[url]
        if identity != source_identity
    )
    if locator_only_matches:
        overlap.append("locator_overlap_only")
    item["overlap_classifications"] = sorted(set(overlap))
    item["locator_only_matches"] = sorted(set(locator_only_matches))
    item["same_locator_distinct_identity"] = bool(locator_only_matches)
    schema_statuses = dict(sorted(item["schema_statuses"].items()))
    return {
        "source_identity": source_identity,
        "record_role": item["record_role"],
        "identity_basis": sorted(item["identity_basis"]),
        "source_families": sorted(item["source_families"]),
        "normalized_resource_kinds": sorted(item["normalized_resource_kinds"]),
        "canonical_urls": sorted(item["canonical_urls"]),
        "protocols": sorted(item["protocols"]),
        "url_observations": sorted(item["url_observations"], key=_canonical_json),
        "source_claims": sorted(item["source_claims"], key=_canonical_json),
        "observed_evidence": sorted(item["observed_evidence"], key=_canonical_json),
        "field_binding_ids": sorted(item["field_binding_ids"]),
        "distribution_source_identities": sorted(item["distribution_source_identities"]),
        "locator_source_identities": sorted(item["locator_source_identities"]),
        "reference_source_identities": sorted(item["reference_source_identities"]),
        "overlap_classifications": item["overlap_classifications"],
        "locator_only_matches": item["locator_only_matches"],
        "same_locator_distinct_identity": item["same_locator_distinct_identity"],
        "status": status,
        "eligibility_status": status,
        "semantic_status": "unknown_unreviewed",
        "review_required": True,
        "auto_queryable": False,
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
        "observation_count": item["observation_count"],
        "receipt_summary": {
            "observation_count": item["observation_count"],
            "observations_with_receipt": item["receipt_observations"],
            "observations_with_blockers": sum(
                bool(e["blocker_codes"]) for e in item["observed_evidence"]
            ),
        },
        "field_schema_summary": {
            "binding_count": len(item["field_binding_ids"]),
            "schema_statuses": schema_statuses,
            "metadata_declared_observations": item["declared_schema_observations"],
            "observed_sample_profile_observations": item["sample_profile_observations"],
        },
        "count_presence_summary": {
            "observation_count": item["observation_count"],
            "observations_with_count_signal": item["count_signal_observations"],
            "observations_with_sample_rows": item["sample_profile_observations"],
        },
        "blocker_codes": sorted(item["blocker_codes"]),
    }


def _finalize_relation(item: dict[str, Any]) -> dict[str, Any]:
    result = dict(item)
    result["source_claims"] = sorted(result["source_claims"], key=_canonical_json)
    result["observed_evidence"] = sorted(result["observed_evidence"], key=_canonical_json)
    result["locator_statuses"] = sorted(result["locator_statuses"])
    return result


def _unique_field_keys(bindings: Iterable[dict[str, Any]]) -> set[str]:
    """Count declared/profiled fields, deduping repeated observation bindings."""

    unique: set[str] = set()
    for binding in bindings:
        source_identity = binding.get("source_identity")
        binding_kind = binding.get("binding_kind")
        source_binding = binding.get("source_binding")
        for field in binding.get("fields", []):
            if not isinstance(field, dict):
                continue
            source_field_id = field.get("source_field_id")
            source_field_key = field.get("source_field_key")
            if source_field_id is None and source_field_key is None:
                continue
            unique.add(
                _digest(
                    {
                        "source_identity": source_identity,
                        "binding_kind": binding_kind,
                        "source_binding": source_binding,
                        "source_field_id": source_field_id,
                        "source_field_key": source_field_key,
                        "position": field.get("position"),
                    }
                )
            )
    return unique


def _node_kind_counts(resources: Iterable[dict[str, Any]]) -> tuple[Counter, Counter]:
    node_roles: Counter = Counter()
    normalized_kinds: Counter = Counter()
    for resource in resources:
        node_roles[resource["record_role"]] += 1
        for kind in resource.get("normalized_resource_kinds", []):
            normalized_kinds[kind] += 1
    return node_roles, normalized_kinds


def _record_count(path: Path) -> int | None:
    if not path.name.endswith(".jsonl.gz"):
        return None
    count = 0
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    count += 1
    except Exception:
        return None
    return count


def _iter_jsonl(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for ordinal, line in enumerate(stream, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError("input_record_not_object")
            yield ordinal, value


def _load_workbook_input(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for _, record in _iter_jsonl(path):
        sanitized = _sanitize_workbook_input_record(record)
        if sanitized is not None:
            rows.append(sanitized)
    return rows


def _discover_inputs(data: Path, audit_root: Path) -> tuple[list[dict[str, Any]], list[Path]]:
    data = data.resolve()
    audit_root = audit_root.resolve()
    candidates: list[tuple[Path, str, str, bool]] = []
    supplement = data / "survey-discovery" / ANDA_SUPPLEMENT_NAME
    if supplement.is_file():
        candidates.append((supplement, "append_only_anda_supplement", "new study IDs only", True))
    for name in CURRENT_REGISTRY_NAMES:
        candidates.append(
            (
                data / name,
                "current_authoritative_registry",
                "current registry source-of-truth input",
                True,
            )
        )
    for name in CURRENT_SUPPORT_NAMES:
        candidates.append(
            (
                data / name,
                "current_supporting_receipt",
                "current manifest/report/override read for provenance",
                False,
            )
        )
    for path in sorted(audit_root.glob("dane-*.jsonl.gz")):
        candidates.append(
            (
                path,
                "audit_inventory",
                "historical DANE inventory; selected unless a final variant supersedes it",
                True,
            )
        )
    for path in sorted(audit_root.glob("colombia-*.jsonl.gz")):
        candidates.append(
            (
                path,
                "audit_inventory",
                "historical Colombia/global registry verification inventory",
                True,
            )
        )
    candidates.append(
        (
            audit_root / "datos-gov-co-datasets.jsonl.gz",
            "audit_inventory",
            "global Socrata inventory explicitly included",
            True,
        )
    )
    for name in AUDIT_SUPPORT_NAMES:
        candidates.append(
            (
                audit_root / name,
                "audit_supporting_receipt",
                "audit manifest/report/workbook read for provenance only",
                False,
            )
        )
    unique: dict[Path, tuple[str, str, bool]] = {}
    for path, role, reason, processable in candidates:
        unique[path.resolve()] = (role, reason, processable)
    paths = sorted(unique)
    anda_names = {
        "dane-anda-studies-final.jsonl.gz",
        "dane-anda-studies-repaired.jsonl.gz",
        "dane-anda-studies.jsonl.gz",
    }
    anda_paths = [path for path in paths if path.name in anda_names]
    selected_anda = next(
        (
            path
            for path in anda_paths
            if path.name == "dane-anda-studies-final.jsonl.gz" and path.exists()
        ),
        None,
    )
    if selected_anda is None:
        selected_anda = next(
            (
                path
                for path in anda_paths
                if path.name == "dane-anda-studies-repaired.jsonl.gz" and path.exists()
            ),
            None,
        )
    if selected_anda is None:
        selected_anda = next(
            (
                path
                for path in anda_paths
                if path.name == "dane-anda-studies.jsonl.gz" and path.exists()
            ),
            None,
        )
    selected_process_paths: list[Path] = []
    dispositions: list[dict[str, Any]] = []
    for path in paths:
        role, _, processable = unique[path]
        exists = path.is_file()
        family = _family_for_name(path.name)
        selected = processable and exists
        disposition = "selected_authoritative" if selected else "supporting_only"
        reason_code = "selected_input"
        superseded_by = None
        if path in anda_paths:
            if selected_anda is not None and path == selected_anda:
                disposition = "selected_authoritative"
                reason_code = (
                    "final_variant_selected"
                    if path.name.endswith("-final.jsonl.gz")
                    else "fallback_variant_selected"
                )
                selected = True
                selected_process_paths.append(path)
            elif exists:
                disposition = "superseded_variant"
                reason_code = "superseded_by_authoritative_anda_variant"
                superseded_by = (
                    _relative_label(selected_anda, data, audit_root) if selected_anda else None
                )
                selected = False
            else:
                disposition = "missing_input"
                reason_code = "variant_not_present"
                selected = False
        elif not exists:
            disposition = "missing_input"
            reason_code = "expected_input_not_present"
        elif not processable:
            disposition = "supporting_only"
            reason_code = "manifest_report_not_record_source"
        elif selected:
            selected_process_paths.append(path)
        linked_input_paths: list[str] = []
        if family == "colombia_canonical_data_registry_v3":
            linked_names = {
                "colombia_canonical_data_registry_v3.xlsx",
                "colombia_canonical_data_registry_v3.xlsx.inspect.ndjson",
                "colombia-granular-registry-verification-report.json",
                "colombia-granular-registry-direct-endpoint-verification.jsonl.gz",
                "colombia-granular-registry-socrata-verification.jsonl.gz",
                "colombia-global-source-candidates.jsonl.gz",
            }
            linked_input_paths = [
                _relative_label(candidate, data, audit_root)
                for candidate in paths
                if candidate != path and candidate.name in linked_names and candidate.exists()
            ]
        disposition_item = {
            "path": _relative_label(path, data, audit_root),
            "sha256": _sha256(path) if exists else None,
            "records": _record_count(path) if exists else None,
            "present": exists,
            "family": family,
            "role": role,
            "selected": selected,
            "disposition": disposition,
            "reason_code": reason_code,
            "superseded_by": superseded_by,
            "linked_input_paths": linked_input_paths,
            "raw_rows_retained": False,
            "raw_values_retained": False,
        }
        dispositions.append(disposition_item)
    if supplement in selected_process_paths:
        # Never let an additive input overwrite a historical study or silently
        # coalesce duplicate IDs. Validate outside the per-record error handler.
        historical_ids = (
            {record.get("study_id") for _, record in _iter_jsonl(selected_anda)}
            if selected_anda is not None
            else set()
        )
        added_ids: set[int] = set()
        for _, record in _iter_jsonl(supplement):
            study_id = record.get("study_id")
            if (
                type(study_id) is not int
                or study_id <= 0
                or study_id in historical_ids
                or study_id in added_ids
            ):
                raise ValueError("ANDA_SUPPLEMENT_NOT_APPEND_ONLY")
            added_ids.add(study_id)
    return dispositions, sorted(set(selected_process_paths))


def _variant_summary(paths: list[Path]) -> list[dict[str, Any]]:
    if len(paths) < 2:
        return []

    authority = next(
        (path for path in paths if path.name == "dane-anda-studies-final.jsonl.gz"), paths[0]
    )

    def by_id(path: Path) -> dict[str, str]:
        result: dict[str, str] = {}
        try:
            for _, record in _iter_jsonl(path):
                result[str(record.get("study_id", "ordinal"))] = _digest(record)
        except Exception:
            return {}
        return result

    final = by_id(authority)
    summaries = []
    for path in paths:
        if path == authority or not path.exists():
            continue
        variant = by_id(path)
        shared = set(final) & set(variant)
        summaries.append(
            {
                "variant": path.name,
                "authority": authority.name,
                "variant_records": len(variant),
                "authority_records": len(final),
                "shared_identity_records": len(shared),
                "changed_shared_records": sum(final[key] != variant[key] for key in shared),
                "variant_only_records": len(set(variant) - set(final)),
                "authority_only_records": len(set(final) - set(variant)),
                "record_hashes_retained": False,
            }
        )
    return summaries


def _coverage_rows(ledger: _Ledger, dispositions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_family: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in dispositions:
        by_family[item["family"]].append(item)
    families = sorted(set(EXPECTED_FAMILIES) | set(ledger.family_inputs) | set(by_family))
    rows: list[dict[str, Any]] = []
    for family in families:
        inputs = sorted(by_family.get(family, []), key=lambda item: item["path"])
        selected_inputs = [item for item in inputs if item["selected"]]
        resource_ids = ledger.family_resource_ids.get(family, set())
        relation_ids = ledger.family_relation_ids.get(family, set())
        field_ids = ledger.family_field_ids.get(family, set())
        present_inputs = [item for item in inputs if item.get("present")]
        supporting_inputs = [
            item for item in present_inputs if item.get("disposition") == "supporting_only"
        ]
        status = (
            "review_required"
            if resource_ids
            else "supporting_only"
            if supporting_inputs
            else "blocked_missing_input"
        )
        schema_counts = Counter()
        receipt_observations = 0
        count_observations = 0
        overlap_counts = Counter()
        family_resources = []
        for identity in resource_ids:
            resource = ledger.resources[identity]
            family_resources.append(resource)
            schema_counts.update(resource["schema_statuses"])
            receipt_observations += resource["receipt_observations"]
            count_observations += resource["count_signal_observations"]
            for classification in _finalize_resource(resource, ledger)["overlap_classifications"]:
                overlap_counts[classification] += 1
        node_roles, normalized_kinds = _node_kind_counts(family_resources)
        unique_field_count = len(
            _unique_field_keys(ledger.fields[field_id] for field_id in field_ids)
        )
        rows.append(
            {
                "source_family": family,
                "input_files": [item["path"] for item in inputs],
                "selected_input_files": [item["path"] for item in selected_inputs],
                "input_records": sum(item["records"] or 0 for item in inputs),
                "input_presence": {
                    "present": len(present_inputs),
                    "selected_authoritative": len(selected_inputs),
                    "supporting_only": len(supporting_inputs),
                    "missing": sum(not item.get("present") for item in inputs),
                },
                "resource_records": len(resource_ids),
                "node_kind_counts": dict(sorted(node_roles.items())),
                "normalized_resource_kind_counts": dict(sorted(normalized_kinds.items())),
                "resource_node_records": node_roles["resource"],
                "distribution_node_records": node_roles["distribution"],
                "locator_node_records": node_roles["locator"],
                "relation_records": len(relation_ids),
                "supplemental_field_records": len(field_ids),
                "field_binding_records": len(field_ids),
                "unique_field_records": unique_field_count,
                "receipt_presence": {
                    "observations_with_receipt": receipt_observations,
                    "observations_with_count_signal": count_observations,
                },
                "field_schema_presence": dict(sorted(schema_counts.items())),
                "overlaps": dict(sorted(overlap_counts.items())),
                "blocker_codes": sorted(ledger.family_blockers.get(family, set())),
                "status": status,
                "source_layer_usable": False,
                "semantic_auto_promoted": False,
                "review_required": True,
                "raw_rows_retained": False,
                "raw_values_retained": False,
            }
        )
    return rows


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
            for row in rows:
                stream.write((_canonical_json(row) + "\n").encode("utf-8"))
                count += 1
    return count


def _artifact_receipt(path: Path, records: int) -> dict[str, Any]:
    return {"sha256": _sha256(path), "records": records}


def _scan_output_privacy(output: Path) -> dict[str, bool]:
    flags = {
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "credentials_retained": False,
    }
    for path in output.glob("*.jsonl.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for line in stream:
                parsed = json.loads(line)
                if any(
                    key in parsed and not isinstance(parsed[key], bool)
                    for key in OUTPUT_RAW_CONTAINER_KEYS
                ):
                    raise ValueError(f"SUPPLEMENTAL_RAW_CONTAINER:{path.name}")
                if EMAIL_RE.search(line) or SECRET_TEXT_RE.search(line):
                    raise ValueError(f"SUPPLEMENTAL_SENSITIVE_LITERAL:{path.name}")
    return flags


def build(data: Path, audit_root: Path, output: Path) -> dict[str, Any]:
    """Build deterministic ledgers without mutating either input tree."""

    data = Path(data)
    audit_root = Path(audit_root)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    dispositions, process_paths = _discover_inputs(data, audit_root)
    workbook_input_path = output / CANONICAL_WORKBOOK_INPUT_NAME
    workbook_rows = _load_workbook_input(workbook_input_path)
    if workbook_input_path.is_file():
        dispositions.append(
            {
                "path": f"generated/{CANONICAL_WORKBOOK_INPUT_NAME}",
                "sha256": _sha256(workbook_input_path),
                "records": len(workbook_rows),
                "present": True,
                "family": "colombia_canonical_data_registry_v3",
                "role": "generated_metadata_extract",
                "selected": True,
                "disposition": "selected_authoritative",
                "reason_code": "safe_workbook_metadata_extract",
                "superseded_by": None,
                "linked_input_paths": [
                    item["path"]
                    for item in dispositions
                    if item["family"] == "colombia_canonical_data_registry_v3" and item["present"]
                ],
                "raw_rows_retained": False,
                "raw_values_retained": False,
            }
        )
    anda_names = {
        "dane-anda-studies-final.jsonl.gz",
        "dane-anda-studies-repaired.jsonl.gz",
        "dane-anda-studies.jsonl.gz",
    }
    anda_paths = [
        path
        for path in [
            *process_paths,
            audit_root / "dane-anda-studies-repaired.jsonl.gz",
            audit_root / "dane-anda-studies.jsonl.gz",
        ]
        if path.name in anda_names and path.exists()
    ]
    variant_summaries = _variant_summary(sorted(set(anda_paths)))
    ledger = _Ledger()
    if workbook_rows:
        workbook_input_label = f"generated/{CANONICAL_WORKBOOK_INPUT_NAME}"
        for ordinal, record in enumerate(workbook_rows, 1):
            try:
                _process_record(
                    ledger,
                    record,
                    "colombia_canonical_data_registry_v3",
                    workbook_input_label,
                    ordinal,
                    "audit",
                    {},
                )
            except Exception:
                ledger.family_blockers["colombia_canonical_data_registry_v3"].add(
                    "record_processing_failure"
                )
                ledger.family_counts["colombia_canonical_data_registry_v3"][
                    "record_processing_failures"
                ] += 1
    for path in process_paths:
        if not path.name.endswith(".jsonl.gz") or not path.exists():
            continue
        family = _family_for_name(path.name)
        source_role = "current" if _is_current_family(family) else "audit"
        input_label = _relative_label(path, data, audit_root)
        context: dict[str, Any] = {}
        try:
            for ordinal, record in _iter_jsonl(path):
                try:
                    _process_record(
                        ledger, record, family, input_label, ordinal, source_role, context
                    )
                except Exception:
                    ledger.family_blockers[family].add("record_processing_failure")
                    ledger.family_counts[family]["record_processing_failures"] += 1
        except Exception:
            ledger.family_blockers[family].add("input_parse_failure")

    resource_rows = [
        _finalize_resource(ledger.resources[key], ledger) for key in sorted(ledger.resources)
    ]
    relation_rows = [_finalize_relation(ledger.relations[key]) for key in sorted(ledger.relations)]
    field_rows = [ledger.fields[key] for key in sorted(ledger.fields)]
    coverage_rows = _coverage_rows(ledger, dispositions)
    disposition_rows = sorted(dispositions, key=lambda item: item["path"])
    artifact_records = {
        "canonical-workbook-metadata.jsonl.gz": _write_jsonl(
            output / "canonical-workbook-metadata.jsonl.gz", workbook_rows
        ),
        "resource-ledger.jsonl.gz": _write_jsonl(
            output / "resource-ledger.jsonl.gz", resource_rows
        ),
        "relation-ledger.jsonl.gz": _write_jsonl(
            output / "relation-ledger.jsonl.gz", relation_rows
        ),
        "supplemental-fields.jsonl.gz": _write_jsonl(
            output / "supplemental-fields.jsonl.gz", field_rows
        ),
        "coverage-ledger.jsonl.gz": _write_jsonl(
            output / "coverage-ledger.jsonl.gz", coverage_rows
        ),
        "input-dispositions.jsonl.gz": _write_jsonl(
            output / "input-dispositions.jsonl.gz", disposition_rows
        ),
    }
    if workbook_input_path.exists():
        artifact_records[CANONICAL_WORKBOOK_INPUT_NAME] = len(workbook_rows)
    privacy = _scan_output_privacy(output)
    input_sha256 = {item["path"]: item["sha256"] for item in disposition_rows if item["sha256"]}
    current_overlap = sum(
        "exact_identity_overlap" in row["overlap_classifications"] for row in resource_rows
    )
    locator_only = sum(
        "locator_overlap_only" in row["overlap_classifications"] for row in resource_rows
    )
    new_candidates = sum("new_candidate" in row["overlap_classifications"] for row in resource_rows)
    status_counts = Counter(row["status"] for row in resource_rows)
    node_roles, normalized_kinds = _node_kind_counts(resource_rows)
    unique_field_count = len(_unique_field_keys(field_rows))
    manifest = {
        "version": VERSION,
        "contract_version": "1.0",
        "resource_ledger_filename": "resource-ledger.jsonl.gz",
        "source_identity_key": "source_identity",
        "resource_ledger": {
            "filename": "resource-ledger.jsonl.gz",
            "source_identity_key": "source_identity",
        },
        "input_sha256": dict(sorted(input_sha256.items())),
        "inputs": disposition_rows,
        "artifacts": {
            name: _artifact_receipt(output / name, artifact_records[name])
            for name in sorted(artifact_records)
        },
        "counts": {
            "records": len(resource_rows),
            "ledger_node_records": len(resource_rows),
            "resource_records": len(resource_rows),
            "node_kind_counts": dict(sorted(node_roles.items())),
            "normalized_resource_kind_counts": dict(sorted(normalized_kinds.items())),
            "resource_node_records": node_roles["resource"],
            "distribution_node_records": node_roles["distribution"],
            "locator_node_records": node_roles["locator"],
            "relation_records": len(relation_rows),
            "supplemental_field_records": len(field_rows),
            "field_binding_records": len(field_rows),
            "unique_field_records": unique_field_count,
            "coverage_records": len(coverage_rows),
            "input_disposition_records": len(disposition_rows),
            "families": {row["source_family"]: row["resource_records"] for row in coverage_rows},
            "overlaps": {
                "exact_identity_overlap": current_overlap,
                "locator_overlap_only": locator_only,
                "new_candidates": new_candidates,
                "same_locator_distinct_identity": sum(
                    row["same_locator_distinct_identity"] for row in resource_rows
                ),
            },
            "statuses": dict(sorted(status_counts.items())),
        },
        "cardinality_basis": {
            "ledger_node_records": (
                "one row per source_identity; includes source resource, distribution, "
                "and locator nodes, and is not a dataset count"
            ),
            "node_kind_counts": "one source_identity counted once by record_role",
            "normalized_resource_kind_counts": (
                "one source_identity counted once per distinct normalized_resource_kind; "
                "merged observations stay one node"
            ),
            "field_binding_records": (
                "one metadata/schema binding receipt; repeated observations can produce "
                "multiple bindings"
            ),
            "unique_field_records": (
                "distinct source_identity plus binding scope plus source field id/key and "
                "position, deduped across binding receipts"
            ),
        },
        "raw_rows_retained": privacy["raw_rows_retained"],
        "raw_values_retained": privacy["raw_values_retained"],
        "raw_pii_retained": privacy["raw_pii_retained"],
        "credentials_retained": privacy["credentials_retained"],
        "semantic_auto_promoted": False,
        "source_claims_untrusted": True,
        "semantic_status": "unknown_unreviewed",
        "acceptance_gate": {
            "status": "metadata_only_review_required",
            "source_layer_usable": False,
            "independent_checks_required": [
                "validate every artifact SHA and record count",
                "validate source_identity uniqueness and relation endpoints",
                "review exact field bindings against source revisions",
                "review semantics, privacy, terms, and bounded retrieval separately",
            ],
        },
        "unresolved_blockers": sorted(
            set(code for codes in ledger.family_blockers.values() for code in codes)
            | {"semantic_review_not_performed", "current_revision_review_not_performed"}
        ),
        "supersession": variant_summaries,
        "validation": {
            "deterministic_sorting": True,
            "artifact_hashes_computed": True,
            "artifact_record_counts_computed": True,
            "input_inventory_read_without_mutation": True,
            "network_used": False,
            "full_data_loads_used": False,
            "raw_scan_passed": True,
        },
    }
    (output / "manifest.json").write_text(_canonical_json(manifest) + "\n", encoding="utf-8")
    return manifest


def _process_anda(
    ledger: _Ledger,
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    source_role: str,
) -> None:
    identity, basis = _identity_for(family, record, ordinal)
    study = _add_generic_record(
        ledger,
        record=record,
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        source_role=source_role,
        identity=identity,
        identity_basis=basis,
        kind="nada_study",
        urls=((key, record.get(key)) for key in ("study_url", "microdata_page", "metadata_url")),
        binding_kind="nada_study_metadata",
        source_binding={
            "study_id": record.get("study_id"),
            "metadata_fields": ["doc_desc", "study_desc"],
        },
        declared_fields=[],
        sample_rows=[],
    )
    metadata = record.get("metadata")
    variable_ids = _nada_variable_ids(metadata)
    if variable_ids:
        _add_binding(
            ledger,
            resource=study,
            family=family,
            input_label=input_label,
            ordinal=ordinal,
            binding_kind="nada_variables",
            source_binding={"study_id": record.get("study_id"), "variable_ids": variable_ids},
            declared_fields=[],
            sample_rows=[],
        )
    files = record.get("data_files")
    if not isinstance(files, list):
        return
    for file_index, data_file in enumerate(files):
        if not isinstance(data_file, dict):
            continue
        file_id = _safe_source_id(data_file.get("file_id"))
        file_token = str(file_id) if file_id is not None else f"ordinal-{file_index}"
        file_identity = f"{identity}:distribution:file:{file_token}"
        file_record = dict(data_file)
        file_record["record_type"] = "nada_file"
        file_record["file_id"] = file_id
        file_claim = _claim_for(
            {**record, **data_file}, family, input_label, ordinal, f"data_files[{file_index}]"
        )
        file_resource = ledger.observe_resource(
            file_identity,
            "distribution",
            family,
            "nada_file",
            ["study_identity+file_id" if file_id is not None else "study_identity+file_ordinal"],
            file_claim,
            file_record,
            input_label,
            ordinal,
            source_role,
            f"data_files[{file_index}]",
            "unavailable",
            0,
            False,
        )
        study["distribution_source_identities"].add(file_identity)
        _add_locator_relation(
            ledger,
            parent=study,
            family=family,
            record=file_record,
            input_label=input_label,
            ordinal=ordinal,
            subrecord_path=f"data_files[{file_index}]",
            field="download_url",
            value=data_file.get("download_url"),
            source_role=source_role,
            record_claim=file_claim,
        )
        members = data_file.get("members")
        if not isinstance(members, list):
            _add_binding(
                ledger,
                resource=file_resource,
                family=family,
                input_label=input_label,
                ordinal=ordinal,
                binding_kind="nada_file_schema",
                source_binding={"study_id": record.get("study_id"), "file_id": file_id},
                declared_fields=[],
                sample_rows=[],
            )
            continue
        for member_index, member in enumerate(members):
            if not isinstance(member, dict):
                continue
            member_name = _safe_text(member.get("name"), limit=512)
            member_token = _text_digest(member_name or f"member-{member_index}")[:24]
            member_identity = f"{file_identity}:member:{member_token}"
            member_record = dict(member)
            member_record["record_type"] = "nada_member"
            headers = member.get("headers") if isinstance(member.get("headers"), list) else None
            labels = (
                member.get("column_labels")
                if isinstance(member.get("column_labels"), dict)
                else None
            )
            fields = _header_descriptors(headers, labels)
            variable_ids = sorted(
                set(variable_ids) | set(_nada_variable_ids(member)),
                key=lambda item: (type(item).__name__, str(item)),
            )
            member_samples = member.get("rows") if isinstance(member.get("rows"), list) else []
            sample_count = len(_normalize_sample_rows(member_samples[:3], headers))
            claim = _claim_for(
                {**record, **data_file, **member, "file_id": file_id},
                family,
                input_label,
                ordinal,
                f"data_files[{file_index}].members[{member_index}]",
            )
            member_resource = ledger.observe_resource(
                member_identity,
                "distribution",
                family,
                "nada_member",
                ["file_identity+member_name_digest"],
                claim,
                member_record,
                input_label,
                ordinal,
                source_role,
                f"data_files[{file_index}].members[{member_index}]",
                "metadata_declared_and_sample_profiled"
                if fields and sample_count
                else "metadata_declared"
                if fields
                else "sample_profile_only"
                if sample_count
                else "unavailable",
                sample_count,
                bool(member_samples),
            )
            file_resource["distribution_source_identities"].add(member_identity)
            _add_binding(
                ledger,
                resource=member_resource,
                family=family,
                input_label=input_label,
                ordinal=ordinal,
                binding_kind="nada_member_fields",
                source_binding={
                    "study_id": record.get("study_id"),
                    "file_id": file_id,
                    "member_name_untrusted": member_name,
                    "variable_ids": variable_ids,
                    "field_path": "data_files[].members[].headers",
                },
                declared_fields=fields,
                sample_rows=member_samples[:3],
                sample_headers=headers,
            )


def _process_sdmx(
    ledger: _Ledger,
    record: dict[str, Any],
    family: str,
    input_label: str,
    ordinal: int,
    source_role: str,
    structures: dict[str, Any],
) -> None:
    if record.get("record_type") == "catalog":
        raw_structures = record.get("structures")
        if isinstance(raw_structures, dict):
            structures.update(raw_structures)
        identity = f"dane-siep-sdmx:catalog:{ordinal}"
        _add_generic_record(
            ledger,
            record=record,
            family=family,
            input_label=input_label,
            ordinal=ordinal,
            source_role=source_role,
            identity=identity,
            identity_basis=["input_record_ordinal.catalog"],
            kind="sdmx_catalog",
            urls=(("source_url", record.get("source")),),
            binding_kind="sdmx_catalog",
            source_binding={
                "structure_reference_count": len(raw_structures)
                if isinstance(raw_structures, dict)
                else 0
            },
            declared_fields=[],
            sample_rows=[],
        )
        return
    identity, basis = _identity_for(family, record, ordinal)
    structure_ref = record.get("structure_ref")
    structure = structures.get(structure_ref) if isinstance(structure_ref, str) else None
    fields, dictionaries = _sdmx_components(structure)
    dsd_status = "inventory_json_structure_present"
    xml_payload = _sdmx_xml_payload(record, structure)
    if xml_payload is not None:
        try:
            fields, dictionaries, dsd_status = _sdmx_xml_components(xml_payload)
        except Exception:
            dsd_status = "structure_xml_present_but_parser_blocked"
    elif structure is None:
        dsd_status = "missing_dsd_for_structure_ref"
    sample_headers = record.get("headers") if isinstance(record.get("headers"), list) else None
    samples = record.get("rows") if isinstance(record.get("rows"), list) else []
    resource = _add_generic_record(
        ledger,
        record=record,
        family=family,
        input_label=input_label,
        ordinal=ordinal,
        source_role=source_role,
        identity=identity,
        identity_basis=basis,
        kind="sdmx_dataflow",
        urls=(("data_url", record.get("data_url")), ("query_url", record.get("query_url"))),
        binding_kind="sdmx_dataflow_structure",
        source_binding={
            "dataset_id": record.get("dataset_id"),
            "structure_ref": structure_ref,
            "dsd_evidence_status": dsd_status,
            "structure_dimensions_codelists_are_source_declarations": True,
        },
        declared_fields=fields,
        sample_rows=samples[:3],
        sample_headers=sample_headers,
        dictionaries=dictionaries,
    )
    if dsd_status in {"missing_dsd_for_structure_ref", "structure_xml_present_but_parser_blocked"}:
        resource["blocker_codes"].add("sdmx_dsd_unresolved")
    if isinstance(structure_ref, str) and structure_ref:
        structure_identity = f"dane-siep-sdmx:structure:{structure_ref}"
        structure_record = {
            "record_type": "sdmx_structure",
            "structure_ref": structure_ref,
            "ok": structure is not None,
        }
        structure_resource = ledger.observe_resource(
            structure_identity,
            "resource",
            family,
            "sdmx_structure",
            ["source_issued.structure_ref"],
            {
                "input": input_label,
                "record_ordinal": ordinal,
                "structure_ref": _safe_source_id(structure_ref),
                "dsd_evidence_status": dsd_status,
            },
            structure_record,
            input_label,
            ordinal,
            source_role,
            "structure_ref",
            "metadata_declared" if fields else "unavailable",
            0,
            False,
        )
        ledger.add_relation(
            "REFERENCES",
            family,
            identity,
            structure_identity,
            input_label,
            ordinal,
            "structure_ref",
            {
                "structure_ref": _safe_source_id(structure_ref),
                "relation_claim": "source_structure_reference",
            },
            "observed" if structure is not None else "missing",
        )
        _add_binding(
            ledger,
            resource=structure_resource,
            family=family,
            input_label=input_label,
            ordinal=ordinal,
            binding_kind="sdmx_structure_components",
            source_binding={"structure_ref": structure_ref, "dsd_evidence_status": dsd_status},
            declared_fields=fields,
            sample_rows=[],
            dictionaries=dictionaries,
        )
        resource["reference_source_identities"].add(structure_identity)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data", type=Path, required=True, help="current native-stack data directory"
    )
    parser.add_argument(
        "--audit-root", type=Path, required=True, help="immutable historical audit checkout"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="assigned supplemental output directory"
    )
    args = parser.parse_args()
    manifest = build(args.data, args.audit_root, args.output)
    print(
        json.dumps(
            {
                "manifest": str((args.output / "manifest.json").resolve()),
                "counts": manifest["counts"],
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
