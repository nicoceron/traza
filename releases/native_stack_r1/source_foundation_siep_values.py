#!/usr/bin/env python3
"""Bounded SIEP observation access and official-codelist value profiling.

The assignment is frozen from the held SIEP mapping before any request.  It
contains exactly one dataflow for each held DSD, a small dictionary-backed
SDMX key, and the official period/last-observation query.  The live worker is
single-host and sequential through P07 ``ManagedHttpClient``.  It retains
receipts and aggregate field/type/code-match/grain facts only.

This module deliberately does not claim coverage of all 230 held dataflows or
semantic approval of any indicator, unit, grain, universe, or identifier.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import io
import json
import os
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from urllib.parse import quote
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree as xml
from defusedxml.common import DefusedXmlException

from cpdi_contracts import (
    FetchRequest,
    HostPolicy,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
    fetch_request_fingerprint,
)
from cpdi_ingest import FetchedResponse, HostPolicyRegistry, ManagedHttpClient
from cpdi_source_web import official_profile
from releases.native_stack_r1.source_foundation_acceptance import digest, rows
from releases.native_stack_r1.source_foundation_siep_mapping import (
    OFFICIAL_CODELIST_TARGETS,
    OFFICIAL_METADATA_VERSION,
)

VERSION = "1.0.0"
CONTRACT_VERSION = f"source-foundation-siep-values/{VERSION}"
SOURCE_SYSTEM_ID = "dane-siep-sdmx"
HOST = "siep.dane.gov.co"
HOST_POLICY_ID = "dane-siep-sdmx-v1"
EXPECTED_DSD_COUNT = 10
MAX_FLOW_COUNT = 10
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ATTEMPTS = 2
TOTAL_FETCH_DEADLINE_SECONDS = 90
LAST_N_OBSERVATIONS = 3
START_PERIOD = "2020"
END_PERIOD = "2025"
MAX_OBSERVATION_ROWS = 128
EXPECTED_HELD_FLOW_COUNT = 230
EXPECTED_CODELIST_COUNT = 14
EXPECTED_DICTIONARY_CODE_COUNT = 4104
SDMX_MESSAGE_NAMESPACE = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"
SDMX_GENERIC_NAMESPACE = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/data/generic"
SDMX_COMMON_NAMESPACE = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common"
SDMX_FOOTER_NAMESPACE = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message/footer"
FIELD_CODELIST_REFS = {
    "ACTIVIDAD": "DANE:CL_CIIU(1.1)",
    "OFICIO": "DANE:CL_CUOC(1.0)",
    "NIV_EP": "DANE:CL_NIV_EP(1.0)",
    "EDADES": "DANE:CL_ODS_EDADES(1.6)",
    "FREQ": "DANE:CL_ODS_FREQ(2.0)",
    "LOCAL_GEOGR": "DANE:CL_ODS_LOCAL_GEOGR(1.3)",
    "NIV_EDUC": "DANE:CL_ODS_NIV_EDUC(1.1)",
    "SEXO": "DANE:CL_ODS_SEX(1.3)",
    "LUGAR": "DANE:CL_SIEP_TIPO_LUGAR(1.0)",
    "TAMANO": "DANE:CL_SIEP_TIPO_TAMANO(1.0)",
    "TASA_SV": "DANE:CL_TASA_SV(1.0)",
    "OBS_STATUS": "SDMX:CL_OBS_STATUS(2.2)",
    "UNIT_MEASURE": "DANE:CL_UNIT_MEASURE(1.0)",
    "MEASURE": "DANE:CL_SIEP_INDICADORES(1.1)",
}

ASSIGNMENT_FILENAME = "assignment.json"
CHECKPOINT_FILENAME = "checkpoint.json"
OBSERVATION_PROFILES_FILENAME = "observation-profiles.jsonl.gz"
VALUE_PROFILES_FILENAME = OBSERVATION_PROFILES_FILENAME
RECEIPTS_FILENAME = "receipts.jsonl.gz"
ERRORS_FILENAME = "errors.jsonl.gz"
ERROR_HISTORY_FILENAME = "error-history.jsonl.gz"
RESOURCE_LEDGER_FILENAME = "resource-ledger.jsonl.gz"
REPORT_FILENAME = "REPORT.md"
MANIFEST_FILENAME = "manifest.json"

# The checkout whose data release holds the retained inputs this module reads.
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_RELEASE_DATA_PARTS = ("releases", "native_stack_r1", "data")
# Where the frozen inputs are read from, not part of the frozen request contract.
_INPUT_LOCATOR_KEYS = frozenset({"mapping_path", "codelist_cache_path"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
_RAW_KEYS = frozenset(
    {
        "raw_rows",
        "raw_values",
        "sample_values",
        "sample_records",
        "observed_values",
        "individual_value_hashes",
        "low_entropy_value_hashes",
        "row_values",
    }
)


class Clock(Protocol):
    def now_utc(self) -> datetime: ...


class _SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class _ObservationError(ValueError):
    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


class _FetchFailure(Exception):
    def __init__(
        self,
        code: str,
        *,
        details: Mapping[str, Any] | None = None,
        response: Mapping[str, Any] | None = None,
        retry_after: float | None = None,
        profile: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.details = dict(details or {})
        self.response = dict(response or {})
        self.retry_after = retry_after
        self.profile = dict(profile) if profile is not None else None
        self.stage = "observation_data"
        super().__init__(code)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"JSON_INPUT_INVALID:{path.name}") from error


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".part",
            delete=False,
        ) as handle:
            temporary_name = handle.name
            handle.write(canonical_json_dumps(value))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def _write_text_atomic(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".part",
            delete=False,
        ) as handle:
            temporary_name = handle.name
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def _write_rows_atomic(path: Path, records: Iterable[Mapping[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    count = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".part", delete=False
        ) as raw:
            temporary_name = raw.name
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
                for record in records:
                    compressed.write((canonical_json_dumps(dict(record)) + "\n").encode("utf-8"))
                    count += 1
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(temporary_name, path)
        temporary_name = None
        return count
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def _read_jsonl_gz(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        result = []
        for ordinal, line in enumerate(stream, start=1):
            if not line.endswith("\n") or not line.strip():
                raise ValueError(f"JSONL_FRAMING:{path.name}:{ordinal}")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_OBJECT_REQUIRED:{path.name}:{ordinal}")
            result.append(value)
        return result


def input_locator(path: Path, *, root: Path = REPOSITORY_ROOT) -> str:
    """Record an input file by a locator that names the same file in any checkout.

    A file in the checkout's data release is recorded by its repository-relative
    POSIX path, as the other source-foundation producers record their inputs.
    Anything else, such as an isolated test fixture, keeps its absolute path.
    """

    resolved = path.resolve(strict=False)
    repository = root.resolve(strict=False)
    if resolved.is_relative_to(repository.joinpath(*_RELEASE_DATA_PARTS)):
        return resolved.relative_to(repository).as_posix()
    return resolved.as_posix()


def resolve_input_locator(
    locator: str, *, base: Path | None = None, root: Path = REPOSITORY_ROOT
) -> Path:
    """Return the file a recorded input locator names in this checkout.

    A locator in the data release (``releases/native_stack_r1/data/...``) resolves
    under ``root``. Assignments and manifests written before locators were
    repository-relative record the producing machine's absolute path instead;
    only its tail from ``releases/native_stack_r1/data`` names the retained file,
    so that tail resolves under ``root`` too, never the foreign directory. Other
    absolute paths are used as recorded, and other relative ones resolve against
    ``base`` (the declaring artifact's directory, ``root`` by default). The
    recorded SHA-256 pins, not the location, bind the content.
    """

    path = PurePosixPath(locator)
    width = len(_RELEASE_DATA_PARTS)
    starts = range(len(path.parts) - width, 0, -1) if path.is_absolute() else (0,)
    for start in starts:
        if path.parts[start : start + width] == _RELEASE_DATA_PARTS:
            return root.joinpath(*path.parts[start:])
    if path.is_absolute():
        return Path(locator)
    return (root if base is None else base) / locator


def _input_pin(path: Path, *, output_dir: Path, records: int | None = None) -> dict[str, Any]:
    """Pin a real source artifact without pinning the current component manifest."""

    resolved = path.resolve(strict=False)
    if resolved.name == MANIFEST_FILENAME:
        raise ValueError("SIEP_INPUT_PIN_ROOT_MANIFEST_FORBIDDEN")
    if not resolved.is_file():
        raise ValueError(f"SIEP_INPUT_PIN_MISSING:{resolved}")
    actual_records = len(_read_jsonl_gz(resolved)) if resolved.name.endswith(".jsonl.gz") else None
    if records is not None and actual_records != records:
        raise ValueError(f"SIEP_INPUT_PIN_RECORD_COUNT_MISMATCH:{resolved.name}")
    try:
        location = str(resolved.relative_to(output_dir.resolve()))
    except ValueError:
        location = input_locator(resolved)
    return {
        "path": location,
        "sha256": digest(resolved),
        "records": actual_records,
    }


def _input_pins(output_dir: Path, assignment: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return only the frozen assignment and actual cached mapping/dictionary files."""

    output = output_dir.resolve(strict=False)
    cache_path = resolve_input_locator(str(assignment["codelist_cache_path"]))
    mapping_path = resolve_input_locator(str(assignment["mapping_path"]))
    pins: dict[str, dict[str, Any]] = {
        "assignment": _input_pin(output / ASSIGNMENT_FILENAME, output_dir=output),
        "held_mapping_artifact": _input_pin(
            mapping_path,
            output_dir=output,
            records=int(assignment["mapping_records"]),
        ),
        "official_codelist_cache": _input_pin(cache_path, output_dir=output),
    }
    # The 4,104-code JSONL is a useful independently addressable cache artifact
    # when present; it is optional for small fixture assignments.
    dictionary_artifact = cache_path.parent / "official-codelist-mappings.jsonl.gz"
    if dictionary_artifact.is_file():
        pins["official_codelist_mappings_artifact"] = _input_pin(
            dictionary_artifact,
            output_dir=output,
            records=EXPECTED_DICTIONARY_CODE_COUNT,
        )
    return pins


def _validate_input_pins(
    output_dir: Path, manifest: Mapping[str, Any], assignment: Mapping[str, Any]
) -> None:
    pins = manifest.get("input_pins")
    if not isinstance(pins, Mapping):
        raise ValueError("SIEP_VALUES_INPUT_PINS_INVALID")
    required = {"assignment", "held_mapping_artifact", "official_codelist_cache"}
    if not required <= set(pins):
        raise ValueError("SIEP_VALUES_INPUT_PINS_INCOMPLETE")
    output = output_dir.resolve(strict=False)
    for name, declaration in pins.items():
        if not isinstance(name, str) or not isinstance(declaration, Mapping):
            raise ValueError("SIEP_VALUES_INPUT_PIN_INVALID")
        location = declaration.get("path")
        expected = declaration.get("sha256")
        if (
            not isinstance(location, str)
            or not isinstance(expected, str)
            or not _SHA256_RE.fullmatch(expected)
        ):
            raise ValueError(f"SIEP_VALUES_INPUT_PIN_SHAPE:{name}")
        path = resolve_input_locator(location, base=output).resolve(strict=False)
        if path.name == MANIFEST_FILENAME or not path.is_file():
            raise ValueError(f"SIEP_VALUES_INPUT_PIN_PATH:{name}")
        if digest(path) != expected:
            raise ValueError(f"SIEP_VALUES_INPUT_PIN_HASH:{name}")
        actual_records = len(_read_jsonl_gz(path)) if path.name.endswith(".jsonl.gz") else None
        if declaration.get("records") != actual_records:
            raise ValueError(f"SIEP_VALUES_INPUT_PIN_RECORDS:{name}")
    assignment_pin = pins["assignment"]
    assignment_path = resolve_input_locator(str(assignment_pin["path"]), base=output)
    if assignment_path.resolve(strict=False) != (output / ASSIGNMENT_FILENAME).resolve(
        strict=False
    ):
        raise ValueError("SIEP_VALUES_ASSIGNMENT_INPUT_PIN_INVALID")
    if assignment_pin.get("sha256") != digest(output / ASSIGNMENT_FILENAME):
        raise ValueError("SIEP_VALUES_ASSIGNMENT_INPUT_PIN_HASH")
    if assignment.get("assignment_sha256") != manifest.get("assignment_sha256"):
        raise ValueError("SIEP_VALUES_MANIFEST_ASSIGNMENT_MISMATCH")
    compatibility = mapping_compatibility(assignment)
    if manifest.get("mapping_compatibility") not in (None, compatibility):
        raise ValueError("SIEP_VALUES_MAPPING_COMPATIBILITY_MISMATCH")
    if compatibility["mapping_changed"] and manifest.get("mapping_compatibility") != compatibility:
        raise ValueError("SIEP_VALUES_MAPPING_REBINDING_RECEIPT_REQUIRED")


def _compact_codelist_ref(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("SIEP_CODELIST_REFERENCE_MISSING")
    return value.rsplit("=", 1)[-1]


def _safe_id(value: object, code: str) -> str:
    if not isinstance(value, str) or not value or _SAFE_ID_RE.fullmatch(value) is None:
        raise ValueError(code)
    return value


def _validate_no_raw_content(value: object) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in _RAW_KEYS and child not in (None, [], {}):
                raise ValueError(f"SIEP_VALUES_RAW_CONTENT:{key}")
            _validate_no_raw_content(child)
    elif isinstance(value, list):
        for child in value:
            _validate_no_raw_content(child)


def load_official_codelist_cache(path: Path, *, require_complete: bool = True) -> dict[str, Any]:
    """Load and fail closed on the exact cached public dictionaries."""

    cache = _read_json(path)
    if not isinstance(cache, Mapping):
        raise ValueError("SIEP_CODELIST_CACHE_OBJECT_REQUIRED")
    if cache.get("version") != OFFICIAL_METADATA_VERSION:
        raise ValueError("SIEP_CODELIST_CACHE_VERSION_MISMATCH")
    if cache.get("source_system_id") != SOURCE_SYSTEM_ID:
        raise ValueError("SIEP_CODELIST_CACHE_SOURCE_MISMATCH")
    codelists = cache.get("codelists")
    if not isinstance(codelists, Mapping):
        raise ValueError("SIEP_CODELIST_CACHE_CODELISTS_INVALID")
    expected_refs = set(OFFICIAL_CODELIST_TARGETS)
    if require_complete and set(codelists) != expected_refs:
        raise ValueError("SIEP_CODELIST_CACHE_SCOPE_MISMATCH")
    normalized: dict[str, dict[str, Any]] = {}
    total_codes = 0
    for codelist_ref, metadata in sorted(codelists.items()):
        if codelist_ref not in expected_refs or not isinstance(metadata, Mapping):
            raise ValueError("SIEP_CODELIST_CACHE_ENTRY_INVALID")
        target = OFFICIAL_CODELIST_TARGETS[codelist_ref]
        reference = metadata.get("official_reference")
        expected_agency = target.get("agency", "DANE")
        if not isinstance(reference, Mapping) or (
            reference.get("agency_id"),
            reference.get("id"),
            reference.get("version"),
        ) != (expected_agency, target["id"], target["version"]):
            raise ValueError(f"SIEP_CODELIST_REFERENCE_MISMATCH:{codelist_ref}")
        codes = metadata.get("codes")
        if not isinstance(codes, list) or len(codes) != metadata.get("entry_count"):
            raise ValueError(f"SIEP_CODELIST_CACHE_CODES_INVALID:{codelist_ref}")
        code_ids: set[str] = set()
        for code in codes:
            if not isinstance(code, Mapping):
                raise ValueError("SIEP_CODELIST_CACHE_CODE_INVALID")
            code_id = code.get("id")
            if not isinstance(code_id, str) or not code_id or code_id in code_ids:
                raise ValueError(f"SIEP_CODELIST_CACHE_CODE_ID_INVALID:{codelist_ref}")
            code_ids.add(code_id)
        normalized[codelist_ref] = {
            "official_reference": {
                "agency_id": reference["agency_id"],
                "id": reference["id"],
                "version": reference["version"],
            },
            "entry_count": len(code_ids),
            "code_ids": frozenset(code_ids),
        }
        total_codes += len(code_ids)
    if require_complete and (
        len(normalized) != EXPECTED_CODELIST_COUNT or total_codes != EXPECTED_DICTIONARY_CODE_COUNT
    ):
        raise ValueError("SIEP_CODELIST_CACHE_COUNT_MISMATCH")
    return {
        "version": cache["version"],
        "source_system_id": cache["source_system_id"],
        "sha256": digest(path),
        "codelists": normalized,
        "codelist_count": len(normalized),
        "code_count": total_codes,
    }


def _official_profile_summary() -> dict[str, Any]:
    profile = official_profile(SOURCE_SYSTEM_ID)
    if profile.host != HOST or profile.host_policy_id != HOST_POLICY_ID:
        raise ValueError("SIEP_OFFICIAL_PROFILE_HOST_MISMATCH")
    template = next(
        (template for template in profile.query_templates if template.name == "period-window"),
        None,
    )
    if template is None:
        raise ValueError("SIEP_PERIOD_QUERY_TEMPLATE_MISSING")
    return {
        "profile_id": profile.profile_id,
        "source_system_id": profile.source_system_id,
        "host": profile.host,
        "host_policy_id": profile.host_policy_id,
        "discovery_url": profile.discovery_url,
        "endpoint_kind": profile.endpoint_kind,
        "format": profile.format,
        "query_template": template.name,
        "media_types": list(profile.media_types),
    }


def _key_code(field_id: str, dataset_id: str, codes: set[str]) -> str:
    if field_id == "FREQ" and "A" in codes:
        return "A"
    if field_id == "LOCAL_GEOGR" and "00" in codes:
        return "00"
    if field_id == "MEASURE":
        preferred: str | None = None
        if dataset_id.startswith("DANE:M_DEUE_"):
            family = "EE" if dataset_id.startswith("DANE:M_DEUE_EE_") else "EA"
            if "_NE_" in dataset_id:
                preferred = f"M_DEUE_UE_NE_{family}"
            elif "_PO_" in dataset_id:
                preferred = f"M_DEUE_PO_{family}"
            elif "_TS_" in dataset_id:
                preferred = f"M_DEUE_UE_TS_{family}"
            else:
                preferred = f"M_DEUE_UE_{family}"
        elif dataset_id.startswith("DANE:M_EMICRON_UE_"):
            preferred = (
                "M_EMICRON_UE_VA"
                if "_VA_" in dataset_id
                else "M_EMICRON_UE_VI"
                if "_VI_" in dataset_id
                else "M_EMICRON_UE"
            )
        elif dataset_id.startswith("DANE:M_GEIH_"):
            token = dataset_id.removeprefix("DANE:M_GEIH_").split("_", 1)[0]
            preferred = {"CP": "M_GEIH_PO_CP", "IN": "M_GEIH_PO_IN"}.get(token)
            if preferred is None:
                preferred = {
                    "PO": "M_GEIH_PO",
                    "PP": "M_GEIH_PO_PP",
                    "RS": "M_GEIH_PO_RS",
                    "SS": "M_GEIH_PO_SS",
                }.get(token)
        if preferred in codes:
            return preferred
    for preferred in ("_T", "_TY", "00"):
        if preferred in codes:
            return preferred
    if not codes:
        raise ValueError(f"SIEP_KEY_CODE_DICTIONARY_EMPTY:{field_id}")
    return sorted(codes)[0]


def _request_query() -> list[tuple[str, str]]:
    profile = official_profile(SOURCE_SYSTEM_ID)
    template = next(
        template for template in profile.query_templates if template.name == "period-window"
    )
    return [
        *template.render({"start_period": START_PERIOD, "end_period": END_PERIOD}),
        ("lastNObservations", str(LAST_N_OBSERVATIONS)),
    ]


def _fallback_query() -> list[tuple[str, str]]:
    """One bounded last-observation discovery query for an empty selected key."""

    return [
        ("startPeriod", END_PERIOD),
        ("endPeriod", END_PERIOD),
        ("lastNObservations", "1"),
    ]


def _data_url(reference: Mapping[str, str], key: str) -> str:
    agency = quote(reference["agency_id"], safe="._-")
    flow = quote(reference["id"], safe="._-")
    version = quote(reference["version"], safe="._-")
    encoded_key = ".".join(quote(part, safe="._-") for part in key.split("."))
    return f"https://{HOST}/nsi-jax-ws/rest/data/{agency},{flow},{version}/{encoded_key}"


def _mapping_rows(path: Path) -> list[dict[str, Any]]:
    values = list(rows(path))
    if len(values) != EXPECTED_HELD_FLOW_COUNT:
        raise ValueError("SIEP_HELD_DATAFLOW_COUNT_MISMATCH")
    return values


def freeze_assignment(
    mapping_path: Path,
    cache_path: Path,
    destination: Path | None,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Freeze ten deterministic flow requests without network access."""

    cache = load_official_codelist_cache(cache_path)
    mapping = _mapping_rows(mapping_path)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in mapping:
        dsd_ref = row.get("structure_ref")
        if not isinstance(dsd_ref, str) or not dsd_ref:
            raise ValueError("SIEP_DSD_REFERENCE_MISSING")
        grouped.setdefault(dsd_ref, []).append(row)
    if len(grouped) != EXPECTED_DSD_COUNT:
        raise ValueError("SIEP_DSD_COUNT_MISMATCH")
    query = _request_query()
    fallback_query = _fallback_query()
    selected: list[dict[str, Any]] = []
    for ordinal, dsd_ref in enumerate(sorted(grouped), start=1):
        held = sorted(grouped[dsd_ref], key=lambda row: str(row.get("source_identity", "")))
        row = held[0]
        source_identity = _safe_id(row.get("source_identity"), "SIEP_SOURCE_IDENTITY_INVALID")
        dataset_id = _safe_id(row.get("source_dataset_id"), "SIEP_DATASET_ID_INVALID")
        reference = row.get("source_dataflow_reference")
        if not isinstance(reference, Mapping) or set(reference) != {"agency_id", "id", "version"}:
            raise ValueError("SIEP_DATAFLOW_REFERENCE_INVALID")
        reference = {
            "agency_id": _safe_id(reference.get("agency_id"), "SIEP_AGENCY_ID_INVALID"),
            "id": _safe_id(reference.get("id"), "SIEP_FLOW_ID_INVALID"),
            "version": _safe_id(reference.get("version"), "SIEP_FLOW_VERSION_INVALID"),
        }
        if reference["agency_id"] != "DANE":
            raise ValueError("SIEP_DATAFLOW_AGENCY_INVALID")
        dimensions = row.get("dimension_field_keys")
        time_field = row.get("time_field_key", "TIME_PERIOD")
        measure_field = row.get("primary_measure_field_key", "OBS_VALUE")
        attributes = row.get("attribute_field_keys", [])
        if (
            not isinstance(dimensions, list)
            or not dimensions
            or not isinstance(time_field, str)
            or not isinstance(measure_field, str)
            or not isinstance(attributes, list)
        ):
            raise ValueError("SIEP_FLOW_FIELDS_INVALID")
        key_codes: list[dict[str, str]] = []
        for field_id in dimensions:
            if not isinstance(field_id, str) or field_id not in FIELD_CODELIST_REFS:
                raise ValueError("SIEP_DIMENSION_FIELD_MISSING")
            codelist_ref = FIELD_CODELIST_REFS[field_id]
            dictionary = cache["codelists"].get(codelist_ref)
            if dictionary is None:
                raise ValueError(f"SIEP_DIMENSION_CODELIST_MISSING:{codelist_ref}")
            selected_code = _key_code(field_id, dataset_id, set(dictionary["code_ids"]))
            key_codes.append(
                {
                    "field_id": field_id,
                    "codelist_ref": codelist_ref,
                    "code": selected_code,
                }
            )
        key = ".".join(item["code"] for item in key_codes)
        url = _data_url(reference, key)
        request_material = {
            "source_identity": source_identity,
            "dsd_ref": dsd_ref,
            "url": url,
            "query": query,
        }
        flow_id = f"siep-values-flow:{canonical_json_hash(request_material)}"
        historical = row.get("source_resource_status")
        selected.append(
            {
                "assignment_ordinal": ordinal,
                "flow_id": flow_id,
                "source_identity": source_identity,
                "source_dataset_id": dataset_id,
                "dataflow_reference": dict(reference),
                "dsd_ref": dsd_ref,
                "structure_identity": row.get("structure_identity"),
                "dimension_field_keys": list(dimensions),
                "key_codes": key_codes,
                "sdmx_key": key,
                "request_url": url,
                "query": [list(pair) for pair in query],
                "fallback_request_url": _data_url(reference, "all"),
                "fallback_query": [list(pair) for pair in fallback_query],
                "time_field_key": time_field,
                "primary_measure_field_key": measure_field,
                "attribute_field_keys": list(attributes),
                "field_candidates": [
                    {
                        "source_field_id": field_id,
                        "source_role": (
                            "dimension"
                            if field_id in dimensions
                            else "time_dimension"
                            if field_id == time_field
                            else "primary_measure"
                            if field_id == measure_field
                            else "attribute"
                        ),
                        "source_codelist_ref": FIELD_CODELIST_REFS.get(field_id),
                    }
                    for field_id in [*dimensions, time_field, measure_field, *attributes]
                    if isinstance(field_id, str)
                ],
                "historical_source_resource_status": {
                    key: historical.get(key)
                    for key in (
                        "access_status",
                        "current_revision_verified",
                        "structure_status",
                        "source_revision_sha256",
                        "whole_resource_usable",
                        "unresolved",
                    )
                    if isinstance(historical, Mapping) and key in historical
                },
            }
        )
    selected.sort(key=lambda item: item["assignment_ordinal"])
    assignment_body = {
        "contract_version": CONTRACT_VERSION,
        "assignment_status": "frozen_before_fetch",
        "source_system_id": SOURCE_SYSTEM_ID,
        "selection_scope": "one held dataflow per each of 10 DSDs",
        "held_dataflow_count": EXPECTED_HELD_FLOW_COUNT,
        "flow_count": len(selected),
        "dsd_count": len({item["dsd_ref"] for item in selected}),
        "mapping_path": input_locator(mapping_path),
        "mapping_sha256": digest(mapping_path),
        "mapping_records": len(mapping),
        "codelist_cache_path": input_locator(cache_path),
        "codelist_cache_sha256": cache["sha256"],
        "codelist_count": cache["codelist_count"],
        "dictionary_code_count": cache["code_count"],
        "official_profile": _official_profile_summary(),
        "bounds": {
            "host": HOST,
            "host_policy_id": HOST_POLICY_ID,
            "workers": 1,
            "requests_per_second": 1.0,
            "max_attempts": MAX_ATTEMPTS,
            "max_response_bytes": MAX_RESPONSE_BYTES,
            "total_timeout_seconds": TOTAL_FETCH_DEADLINE_SECONDS,
            "last_n_observations": LAST_N_OBSERVATIONS,
            "start_period": START_PERIOD,
            "end_period": END_PERIOD,
        },
        "flows": selected,
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "value_hashes_retained": False,
        "semantic_approval_status": "not_approved",
    }
    assignment = {
        **assignment_body,
        "assignment_sha256": canonical_json_hash(assignment_body["flows"]),
    }
    _validate_assignment(assignment)
    if destination is None:
        return assignment
    if destination.exists() and not overwrite:
        existing = load_assignment(destination)
        if existing["assignment_sha256"] != assignment["assignment_sha256"]:
            raise ValueError("SIEP_ASSIGNMENT_ALREADY_FROZEN")
        return existing
    _write_json_atomic(destination, assignment)
    return assignment


def mapping_compatibility(assignment: Mapping[str, Any]) -> dict[str, Any]:
    """Rebind refreshed catalog evidence only if the full frozen request contract is identical."""
    current = freeze_assignment(
        resolve_input_locator(str(assignment["mapping_path"])),
        resolve_input_locator(str(assignment["codelist_cache_path"])),
        None,
    )
    # The inputs' content stays bound by codelist_cache_sha256 and the rebindable
    # mapping_sha256; their locators only say where this checkout reads them.
    for key in (set(current) | set(assignment)) - _INPUT_LOCATOR_KEYS:
        if key != "mapping_sha256" and current.get(key) != assignment.get(key):
            raise ValueError(f"SIEP_VALUES_MAPPING_CONTRACT_CHANGED:{key}")
    return {
        "original_mapping_sha256": assignment["mapping_sha256"],
        "current_mapping_sha256": current["mapping_sha256"],
        "mapping_changed": current["mapping_sha256"] != assignment["mapping_sha256"],
        "frozen_assignment_preserved": True,
        "all_selected_flow_contracts_identical": True,
        "network_used": False,
    }


def _validate_assignment(value: Mapping[str, Any]) -> None:
    if value.get("contract_version") != CONTRACT_VERSION:
        raise ValueError("SIEP_ASSIGNMENT_CONTRACT_VERSION_MISMATCH")
    if value.get("assignment_status") != "frozen_before_fetch":
        raise ValueError("SIEP_ASSIGNMENT_NOT_FROZEN")
    flows = value.get("flows")
    if not isinstance(flows, list) or len(flows) != MAX_FLOW_COUNT:
        raise ValueError("SIEP_ASSIGNMENT_FLOW_COUNT_MISMATCH")
    if value.get("flow_count") != MAX_FLOW_COUNT or value.get("dsd_count") != EXPECTED_DSD_COUNT:
        raise ValueError("SIEP_ASSIGNMENT_COUNTS_INVALID")
    if value.get("assignment_sha256") != canonical_json_hash(flows):
        raise ValueError("SIEP_ASSIGNMENT_HASH_MISMATCH")
    flow_ids = [item.get("flow_id") for item in flows if isinstance(item, Mapping)]
    dsd_refs = [item.get("dsd_ref") for item in flows if isinstance(item, Mapping)]
    if len(flow_ids) != MAX_FLOW_COUNT or len(set(flow_ids)) != MAX_FLOW_COUNT:
        raise ValueError("SIEP_ASSIGNMENT_FLOW_IDS_INVALID")
    if len(dsd_refs) != EXPECTED_DSD_COUNT or len(set(dsd_refs)) != EXPECTED_DSD_COUNT:
        raise ValueError("SIEP_ASSIGNMENT_DSD_IDS_INVALID")
    if value.get("raw_rows_retained") is not False or value.get("raw_values_retained") is not False:
        raise ValueError("SIEP_ASSIGNMENT_RETENTION_INVALID")
    for flow in flows:
        if not isinstance(flow, Mapping):
            raise ValueError("SIEP_ASSIGNMENT_FLOW_INVALID")
        _safe_id(flow.get("flow_id"), "SIEP_ASSIGNMENT_FLOW_ID_INVALID")
        _safe_id(flow.get("source_identity"), "SIEP_ASSIGNMENT_SOURCE_ID_INVALID")
        for query_name in ("query", "fallback_query"):
            query = flow.get(query_name)
            if (
                not isinstance(query, list)
                or len(query) != 3
                or any(
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not all(isinstance(item, str) for item in pair)
                    for pair in query
                )
                or [pair[0] for pair in query]
                != [
                    "startPeriod",
                    "endPeriod",
                    "lastNObservations",
                ]
            ):
                raise ValueError(f"SIEP_ASSIGNMENT_{query_name.upper()}_INVALID")
        if not isinstance(flow.get("sdmx_key"), str) or not flow["sdmx_key"]:
            raise ValueError("SIEP_ASSIGNMENT_KEY_INVALID")


def load_assignment(path: Path) -> dict[str, Any]:
    value = _read_json(path)
    if not isinstance(value, Mapping):
        raise ValueError("SIEP_ASSIGNMENT_OBJECT_REQUIRED")
    _validate_assignment(value)
    return dict(value)


def _host_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id=HOST_POLICY_ID,
        allowed_schemes={"https"},
        allowed_hosts={HOST},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1.0,
        burst=1,
        connect_timeout_seconds=15.0,
        read_timeout_seconds=45.0,
        max_response_bytes=MAX_RESPONSE_BYTES,
        retryable_status_codes={408, 425, 429, 500, 502, 503, 504},
        max_attempts=MAX_ATTEMPTS,
        user_agent=f"cpdi-native-stack/source-foundation-siep-values/{VERSION}",
    )


def _request(flow: Mapping[str, Any], *, fallback: bool = False) -> FetchRequest:
    stage = "observation_fallback" if fallback else "observation_data"
    query_name = "fallback_query" if fallback else "query"
    url_name = "fallback_request_url" if fallback else "request_url"
    query = flow[query_name]
    return FetchRequest(
        source_system_id=SOURCE_SYSTEM_ID,
        asset_id=f"siep-values:{flow['flow_id']}:{stage}",
        url=flow[url_name],
        method="GET",
        query=[(str(pair[0]), str(pair[1])) for pair in query],
        headers={
            "Accept": (
                "application/vnd.sdmx.genericdata+xml;version=2.1, "
                "application/vnd.sdmx.data+csv;version=2.0.0, application/xml, text/csv"
            )
        },
        host_policy_id=HOST_POLICY_ID,
        expected_content_types=list(official_profile(SOURCE_SYSTEM_ID).media_types),
        max_response_bytes=MAX_RESPONSE_BYTES,
        idempotency_key="siep-values-"
        + canonical_json_hash({"flow_id": flow["flow_id"], "stage": stage, "query": query}),
    )


def _request_sha256(request: FetchRequest) -> str:
    return fetch_request_fingerprint(request).hex_digest


def _response_summary(response: FetchedResponse) -> dict[str, Any]:
    return {
        "request_url": str(response.observation.request_url),
        "final_url": str(response.observation.final_url),
        "status_code": response.observation.status_code,
        "retrieved_at": response.observation.retrieved_at.isoformat(),
        "duration_ms": response.observation.duration_ms,
        "selected_headers": dict(response.observation.selected_headers),
        "body_sha256": response.sha256.hex_digest,
        "response_bytes": response.size_bytes,
        "detected_content_type": response.detected_content_type,
        "classification": response.classification,
        "warning_codes": list(response.warning_codes),
    }


def _safe_error_details(error: BaseException) -> tuple[str, dict[str, Any]]:
    detail = getattr(error, "to_error_detail", None)
    if callable(detail):
        try:
            envelope = detail()
            return str(envelope.code), dict(envelope.details)
        except Exception:
            return type(error).__name__, {"detail_decode_failed": True}
    code = getattr(error, "code", None)
    return (str(code) if isinstance(code, str) and code else type(error).__name__), {}


def _retry_after(error: BaseException) -> float | None:
    _code, details = _safe_error_details(error)
    value = details.get("retry_after_seconds")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


class _Accumulator:
    def __init__(
        self, flow: Mapping[str, Any], dictionaries: Mapping[str, Mapping[str, Any]]
    ) -> None:
        self.flow = flow
        self.expected = [
            *flow["dimension_field_keys"],
            flow["time_field_key"],
            flow["primary_measure_field_key"],
            *flow["attribute_field_keys"],
        ]
        self.expected = list(dict.fromkeys(self.expected))
        self.dictionary: dict[str, frozenset[str]] = {}
        for field in flow["field_candidates"]:
            ref = field.get("source_codelist_ref")
            if isinstance(ref, str) and ref in dictionaries:
                self.dictionary[field["source_field_id"]] = dictionaries[ref]["code_ids"]
        self.stats: dict[str, dict[str, Any]] = {
            field: {
                "source_field_key": field,
                "observed_count": 0,
                "non_null_count": 0,
                "null_count": 0,
                "type_counts": Counter(),
                "dictionary_code_match_count": 0,
                "dictionary_code_unmatched_count": 0,
                "dictionary_code_observed_count": 0,
                "codelist_ref": next(
                    (
                        item.get("source_codelist_ref")
                        for item in flow["field_candidates"]
                        if item.get("source_field_id") == field
                    ),
                    None,
                ),
            }
            for field in self.expected
        }
        self.rows = 0
        self.series_keys: set[tuple[object, ...]] = set()
        self.grain_keys: set[tuple[object, ...]] = set()
        self.series_counts: Counter[tuple[object, ...]] = Counter()
        self.row_cap_hit = False

    @staticmethod
    def _type_of(field: str, value: object) -> str:
        if value is None:
            return "null"
        if field == "OBS_VALUE":
            try:
                Decimal(str(value))
            except (InvalidOperation, ValueError):
                return "string"
            return "number"
        return "string"

    def add(self, row: Mapping[str, object]) -> bool:
        if self.rows >= MAX_OBSERVATION_ROWS:
            self.row_cap_hit = True
            return False
        self.rows += 1
        for field in self.expected:
            value = row.get(field)
            stat = self.stats[field]
            stat["observed_count"] += 1
            stat["type_counts"][self._type_of(field, value)] += 1
            if value is None or value == "":
                stat["null_count"] += 1
                continue
            stat["non_null_count"] += 1
            if field in self.dictionary:
                stat["dictionary_code_observed_count"] += 1
                if str(value) in self.dictionary[field]:
                    stat["dictionary_code_match_count"] += 1
                else:
                    stat["dictionary_code_unmatched_count"] += 1
        series = tuple(row.get(field) for field in self.flow["dimension_field_keys"])
        grain = (*series, row.get(self.flow["time_field_key"]))
        self.series_keys.add(series)
        self.grain_keys.add(grain)
        self.series_counts[series] += 1
        return True

    def result(self) -> dict[str, Any]:
        field_profiles: list[dict[str, Any]] = []
        for field in self.expected:
            stat = self.stats[field]
            observed = stat["dictionary_code_observed_count"]
            matched = stat["dictionary_code_match_count"]
            ratio = round(matched / observed, 6) if observed else None
            unresolved: list[str] = []
            if stat["observed_count"] == 0:
                unresolved.append("expected_field_missing")
            if stat["dictionary_code_unmatched_count"]:
                unresolved.append("observed_code_not_in_official_dictionary")
            field_profiles.append(
                {
                    "source_field_key": stat["source_field_key"],
                    "codelist_ref": stat["codelist_ref"],
                    "observed_count": stat["observed_count"],
                    "non_null_count": stat["non_null_count"],
                    "null_count": stat["null_count"],
                    "observed_type_counts": dict(sorted(stat["type_counts"].items())),
                    "dictionary_code_observed_count": observed,
                    "dictionary_code_match_count": matched,
                    "dictionary_code_unmatched_count": stat["dictionary_code_unmatched_count"],
                    "dictionary_code_match_ratio": ratio,
                    "unresolved": unresolved,
                }
            )
        series_max = max(self.series_counts.values(), default=0)
        if self.row_cap_hit:
            bound_status = "cap_not_access_success"
        elif not self.rows:
            bound_status = "empty_success_not_fully_mapped"
        elif len(self.series_keys) == 1 and series_max <= LAST_N_OBSERVATIONS:
            bound_status = "single_series_last_n_bound_observed"
        else:
            bound_status = "last_n_bound_not_confirmed"
        bounded_success = bound_status == "single_series_last_n_bound_observed"
        unit = next(
            (item for item in field_profiles if item["source_field_key"] == "UNIT_MEASURE"), None
        )
        unit_validation = "unknown"
        if unit is not None and unit["dictionary_code_observed_count"]:
            unit_validation = (
                "exact_dictionary_membership"
                if unit["dictionary_code_unmatched_count"] == 0
                else "unresolved_missing_official_codes"
            )
        return {
            "schema_version": "source-foundation-siep-observation-profile/1",
            "flow_id": self.flow["flow_id"],
            "source_identity": self.flow["source_identity"],
            "source_dataset_id": self.flow["source_dataset_id"],
            "dsd_ref": self.flow["dsd_ref"],
            "status": "bounded_profile_capped" if self.row_cap_hit else "profile_complete",
            "access_success": bounded_success,
            "bounded_access_status": bound_status,
            "observation_presence": "observed_rows" if self.rows else "empty_success",
            "rows_observed": self.rows,
            "field_profiles": field_profiles,
            "grain_observation": {
                "candidate_key_fields": [
                    *self.flow["dimension_field_keys"],
                    self.flow["time_field_key"],
                ],
                "scope": "bounded_response_only",
                "rows_observed": self.rows,
                "series_count_observed": len(self.series_keys),
                "distinct_candidate_keys": len(self.grain_keys),
                "duplicate_candidate_key_rows": max(0, self.rows - len(self.grain_keys)),
                "candidate_key_unique_in_bounded_rows": self.rows == len(self.grain_keys),
                "last_n_observations_requested": LAST_N_OBSERVATIONS,
                "last_n_bound_status": bound_status,
            },
            "semantics": {
                "meaning": "unknown_pending_semantic_review",
                "unit": "unknown",
                "unit_code_validation": unit_validation,
                "grain": "bounded_candidate_key_observation_only",
                "identifier": "unknown",
            },
            "semantic_approval_status": "not_approved",
            "review_required": True,
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "raw_pii_retained": False,
            "value_hashes_retained": False,
        }


def _generic_value_map(element: Any) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for child in list(element):
        if child.tag is None:
            continue
        name = str(child.tag).rsplit("}", 1)[-1]
        if name == "Value":
            identifier = child.attrib.get("id")
            if identifier:
                result[identifier] = child.attrib.get("value")
    return result


def _tag_parts(tag: object) -> tuple[str, str]:
    value = str(tag)
    if value.startswith("{") and "}" in value:
        namespace, local = value[1:].split("}", 1)
        return namespace, local
    return "", value


def _validate_response_identity(root: Any, flow: Mapping[str, Any]) -> None:
    reference = flow["dataflow_reference"]
    expected_dataflow = str(reference["id"])
    expected_agency = str(reference["agency_id"])
    expected_version = str(reference["version"])
    expected_dsd = str(flow["dsd_ref"]).split(":", 2)[-1]
    expected_structure_ids = {
        expected_dsd,
        str(flow["dsd_ref"]),
        str(flow.get("structure_identity")),
        f"{expected_agency}_{expected_dataflow}_{expected_version.replace('.', '_')}",
    }
    for element in root.iter():
        _namespace, local = _tag_parts(element.tag)
        folded = local.casefold()
        if folded in {"dataflow", "dataflowref", "dataflowreference", "structureusage", "ref"}:
            identifier = next(
                (
                    element.attrib.get(key)
                    for key in ("id", "ID", "dataflowID", "dataflowId")
                    if element.attrib.get(key) is not None
                ),
                None,
            )
            agency = next(
                (
                    element.attrib.get(key)
                    for key in ("agencyID", "agencyId", "agency")
                    if element.attrib.get(key) is not None
                ),
                None,
            )
            version = next(
                (
                    element.attrib.get(key)
                    for key in ("version", "versionID", "versionId")
                    if element.attrib.get(key) is not None
                ),
                None,
            )
            if identifier is not None and str(identifier) != expected_dataflow:
                raise _ObservationError("SDMX_DATAFLOW_ID_MISMATCH")
            if agency is not None and str(agency) != expected_agency:
                raise _ObservationError("SDMX_DATAFLOW_AGENCY_MISMATCH")
            if version is not None and str(version) != expected_version:
                raise _ObservationError("SDMX_DATAFLOW_VERSION_MISMATCH")
        if folded == "structure":
            structure_id = element.attrib.get("structureID") or element.attrib.get("id")
            if structure_id is not None and str(structure_id) not in expected_structure_ids:
                raise _ObservationError("SDMX_DSD_ID_MISMATCH")


def _validate_xml_envelope(payload: bytes, flow: Mapping[str, Any]) -> Any:
    try:
        root = xml.fromstring(payload)
    except (DefusedXmlException, ParseError, OSError) as error:
        raise _ObservationError("SDMX_DATA_XML_INVALID") from error
    root_namespace, root_local = _tag_parts(root.tag)
    error_names = {"error", "errors", "errormessage", "errortext"}
    if root_local.casefold() in error_names:
        raise _ObservationError("SDMX_DATA_ERROR_MESSAGE")
    if root_namespace != SDMX_MESSAGE_NAMESPACE or root_local not in {"GenericData", "DataSet"}:
        raise _ObservationError("SDMX_DATA_ROOT_INVALID")
    allowed_namespaces = {
        "",
        SDMX_MESSAGE_NAMESPACE,
        SDMX_GENERIC_NAMESPACE,
        SDMX_COMMON_NAMESPACE,
        SDMX_FOOTER_NAMESPACE,
    }
    data_sets = []
    for element in root.iter():
        namespace, local = _tag_parts(element.tag)
        if namespace not in allowed_namespaces:
            raise _ObservationError("SDMX_DATA_NAMESPACE_INVALID")
        if local.casefold() in error_names:
            raise _ObservationError("SDMX_DATA_ERROR_MESSAGE")
        if local == "DataSet" and namespace in {"", SDMX_MESSAGE_NAMESPACE, SDMX_GENERIC_NAMESPACE}:
            data_sets.append(element)
    if not data_sets:
        raise _ObservationError("SDMX_DATASET_REQUIRED")
    _validate_response_identity(root, flow)
    return root


def _parse_xml(
    payload: bytes, flow: Mapping[str, Any], dictionaries: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    _validate_xml_envelope(payload, flow)
    accumulator = _Accumulator(flow, dictionaries)
    stack: list[str] = []
    series: dict[str, str | None] = {}
    series_attributes: dict[str, str | None] = {}
    dataset_attributes: dict[str, str | None] = {}
    obs_attributes: dict[str, str | None] = {}
    try:
        stream = io.BytesIO(payload)
        for event, element in xml.iterparse(stream, events=("start", "end")):
            name = str(element.tag).rsplit("}", 1)[-1]
            if event == "start":
                stack.append(name)
                if name == "Series":
                    series = {
                        key: value
                        for key, value in element.attrib.items()
                        if not key.startswith("{")
                    }
                    series_attributes = {}
                elif name == "Obs":
                    obs_attributes = {
                        key: value
                        for key, value in element.attrib.items()
                        if not key.startswith("{")
                    }
                continue
            parent = stack[-2] if len(stack) > 1 else None
            if name == "SeriesKey":
                series.update(_generic_value_map(element))
            elif name == "Attributes":
                values = _generic_value_map(element)
                if parent == "Obs":
                    obs_attributes.update(values)
                elif parent == "Series":
                    series_attributes.update(values)
                else:
                    dataset_attributes.update(values)
            elif name == "Obs":
                row: dict[str, object] = {
                    **dataset_attributes,
                    **series,
                    **series_attributes,
                    **obs_attributes,
                }
                for child in list(element):
                    child_name = str(child.tag).rsplit("}", 1)[-1]
                    if child_name == "ObsDimension":
                        row[flow["time_field_key"]] = child.attrib.get("value")
                    elif child_name == "ObsValue":
                        row[flow["primary_measure_field_key"]] = child.attrib.get("value")
                if not accumulator.add(row):
                    break
                obs_attributes = {}
                element.clear()
            elif name == "Series":
                series = {}
                series_attributes = {}
                element.clear()
            if stack:
                stack.pop()
    except (DefusedXmlException, ParseError, OSError) as error:
        raise _ObservationError("SDMX_DATA_XML_INVALID") from error
    return accumulator.result()


def _parse_csv(
    payload: bytes, flow: Mapping[str, Any], dictionaries: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    try:
        text = io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8", newline="")
        reader = csv.DictReader(text)
        headers = reader.fieldnames
        if not headers or len(set(headers)) != len(headers):
            raise _ObservationError("SDMX_DATA_CSV_HEADERS_INVALID")
        required_headers = {
            *flow["dimension_field_keys"],
            flow["time_field_key"],
            flow["primary_measure_field_key"],
        }
        if not required_headers <= set(headers):
            raise _ObservationError("SDMX_DATA_CSV_REQUIRED_FIELD_MISSING")
        accumulator = _Accumulator(flow, dictionaries)
        for row in reader:
            if not accumulator.add({key: value or None for key, value in row.items() if key}):
                break
        return accumulator.result()
    except UnicodeError as error:
        raise _ObservationError("SDMX_DATA_CSV_ENCODING_INVALID") from error
    except csv.Error as error:
        raise _ObservationError("SDMX_DATA_CSV_INVALID") from error


def _empty_profile(flow: Mapping[str, Any]) -> dict[str, Any]:
    accumulator = _Accumulator(flow, {})
    profile = accumulator.result()
    profile["bounded_access_status"] = "empty_success_not_fully_mapped"
    profile["access_success"] = False
    profile["observation_presence"] = "empty_success"
    return profile


def parse_observation_body(
    payload: bytes,
    flow: Mapping[str, Any],
    dictionaries: Mapping[str, Mapping[str, Any]],
    *,
    content_type: str | None = None,
) -> dict[str, Any]:
    """Parse one bounded SDMX data body into aggregate-only evidence."""

    if len(payload) > MAX_RESPONSE_BYTES:
        raise _ObservationError("RESPONSE_TOO_LARGE")
    if not payload:
        return _empty_profile(flow)
    media_type = (content_type or "").split(";", 1)[0].casefold()
    if media_type and media_type not in {
        "text/csv",
        "application/vnd.sdmx.data+csv",
        "application/vnd.sdmx.genericdata+xml",
        "application/xml",
        "text/xml",
    }:
        raise _ObservationError("SDMX_CONTENT_TYPE_UNSUPPORTED")
    if media_type in {
        "text/csv",
        "application/vnd.sdmx.data+csv",
    } or not payload.lstrip().startswith(b"<"):
        return parse_csv_body(payload, flow, dictionaries)
    return _parse_xml(payload, flow, dictionaries)


def parse_csv_body(
    payload: bytes,
    flow: Mapping[str, Any],
    dictionaries: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    return _parse_csv(payload, flow, dictionaries)


class _RetryRecorder:
    def __init__(self, checkpoint: Callable[[], None] | None = None) -> None:
        self.checkpoint = checkpoint
        self.events: list[dict[str, Any]] = []

    async def __call__(self, delay_seconds: float) -> None:
        self.events.append(
            {"delay_seconds": round(float(delay_seconds), 6), "kind": "managed_retry_wait"}
        )
        if self.checkpoint is not None:
            self.checkpoint()
        await asyncio.sleep(delay_seconds)


class SiepValuesRunner:
    """Checkpointed, single-host worker for the frozen SIEP assignment."""

    def __init__(
        self,
        *,
        client: Any,
        assignment: Mapping[str, Any],
        output_dir: Path,
        dictionaries: Mapping[str, Mapping[str, Any]],
        clock: Clock | None = None,
        retry_failures: bool = False,
    ) -> None:
        _validate_assignment(assignment)
        self.client = client
        self.assignment = dict(assignment)
        self.flows = list(assignment["flows"])
        self.output_dir = Path(output_dir).resolve(strict=False)
        self.scratch_dir = self.output_dir / ".scratch"
        self.checkpoint_path = self.output_dir / CHECKPOINT_FILENAME
        self.dictionaries = dictionaries
        self.clock = clock or _SystemClock()
        self.retry_failures = retry_failures
        self.assignment_sha256 = str(assignment["assignment_sha256"])
        self.flow_ids = [str(flow["flow_id"]) for flow in self.flows]
        self.configuration_sha256 = canonical_json_hash(
            {
                "contract_version": CONTRACT_VERSION,
                "assignment_sha256": self.assignment_sha256,
                "bounds": assignment["bounds"],
            }
        )
        self.checkpoint: dict[str, Any] | None = None
        self.active_flow_id: str | None = None

    def _timestamp(self) -> str:
        return self.clock.now_utc().astimezone(UTC).isoformat()

    def _persist(self) -> None:
        if self.checkpoint is None:
            raise RuntimeError("SIEP_CHECKPOINT_NOT_INITIALIZED")
        self.checkpoint["updated_at"] = self._timestamp()
        _write_json_atomic(self.checkpoint_path, self.checkpoint)

    def _state(self, flow_id: str) -> dict[str, Any]:
        if self.checkpoint is None:
            raise RuntimeError("SIEP_CHECKPOINT_NOT_INITIALIZED")
        value = self.checkpoint["flows"].get(flow_id)
        if not isinstance(value, dict):
            value = dict(value or {})
            self.checkpoint["flows"][flow_id] = value
        return value

    def _initialize(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        if self.checkpoint_path.exists():
            existing = _read_json(self.checkpoint_path)
            if not isinstance(existing, Mapping):
                raise ValueError("SIEP_CHECKPOINT_OBJECT_REQUIRED")
            if (
                existing.get("assignment_sha256") != self.assignment_sha256
                or existing.get("configuration_sha256") != self.configuration_sha256
                or existing.get("flow_ids") != self.flow_ids
            ):
                raise ValueError("SIEP_CHECKPOINT_INPUT_MISMATCH")
            raw_flows = existing.get("flows")
            if not isinstance(raw_flows, Mapping):
                raise ValueError("SIEP_CHECKPOINT_FLOWS_INVALID")
            self.checkpoint = dict(existing)
            self.checkpoint["flows"] = {str(key): dict(value) for key, value in raw_flows.items()}
            self.checkpoint.setdefault("retry_waits", [])
        else:
            self.checkpoint = {
                "schema_version": "source-foundation-siep-values-checkpoint/1",
                "assignment_sha256": self.assignment_sha256,
                "configuration_sha256": self.configuration_sha256,
                "flow_ids": self.flow_ids,
                "flows": {},
                "retry_waits": [],
                "host_deferred_until": None,
                "updated_at": self._timestamp(),
            }
        for flow_id in self.flow_ids:
            state = self._state(flow_id)
            state.setdefault("status", "pending")
            state.setdefault("attempts", [])
            state.setdefault("historical_errors", [])
        self._persist()

    def _request_context(self, request: FetchRequest) -> RunContext:
        token = self.assignment_sha256[:24]
        return RunContext(
            trace_id=f"siep-values-{token}",
            pipeline_run_id=f"siep-values-{token}",
            package_id="P25",
            idempotency_key=request.idempotency_key,
            requested_by="source_foundation_siep_values",
        )

    def _attempt_started(
        self, flow: Mapping[str, Any], request_sha256: str, *, fallback: bool
    ) -> dict[str, Any]:
        state = self._state(flow["flow_id"])
        attempts = state.setdefault("attempts", [])
        stage = "observation_fallback" if fallback else "observation_data"
        query_name = "fallback_query" if fallback else "query"
        url_name = "fallback_request_url" if fallback else "request_url"
        attempt = {
            "flow_id": flow["flow_id"],
            "stage": stage,
            "request_sha256": request_sha256,
            "attempt": len(attempts) + 1,
            "request_url": flow[url_name],
            "query": flow[query_name],
            "status": "started",
            "started_at": self._timestamp(),
        }
        attempts.append(attempt)
        self._persist()
        return attempt

    def _attempt_finished(
        self,
        attempt: dict[str, Any],
        *,
        status: str,
        response: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> None:
        attempt["status"] = status
        attempt["finished_at"] = self._timestamp()
        attempt["scratch_removed"] = True
        if response:
            attempt.update(
                {
                    "status_code": response.get("status_code"),
                    "body_sha256": response.get("body_sha256"),
                    "response_bytes": response.get("response_bytes"),
                    "detected_content_type": response.get("detected_content_type"),
                    "classification": response.get("classification"),
                }
            )
        if error:
            attempt["error"] = dict(error)
        self._persist()

    def _cleanup_spool(self) -> None:
        if self.scratch_dir.exists():
            for path in self.scratch_dir.glob("*.part"):
                if path.is_file() or path.is_symlink():
                    path.unlink(missing_ok=True)

    async def _fetch_once(self, flow: Mapping[str, Any], *, fallback: bool) -> dict[str, Any]:
        request = _request(flow, fallback=fallback)
        request_sha256 = _request_sha256(request)
        stage = "observation_fallback" if fallback else "observation_data"
        attempt = self._attempt_started(flow, request_sha256, fallback=fallback)
        fetched: FetchedResponse | None = None
        try:
            fetched = await self.client.fetch(request, self._request_context(request))
            response = _response_summary(fetched)
            if fetched.classification == "empty" and response["status_code"] < 400:
                profile = _empty_profile(flow)
            elif fetched.classification == "error_body" or response["status_code"] >= 400:
                failure = _FetchFailure("HTTP_ERROR_BODY", response=response)
                failure.stage = stage
                raise failure
            elif fetched.classification != "expected_data":
                failure = _FetchFailure("UNSUPPORTED_RESPONSE", response=response)
                failure.stage = stage
                raise failure
            else:
                payload = fetched.local_spool_path.read_bytes()
                profile = parse_observation_body(
                    payload,
                    flow,
                    self.dictionaries,
                    content_type=fetched.detected_content_type,
                )
            profile["current_receipt"] = response
            profile["historical_evidence"] = flow["historical_source_resource_status"]
            _validate_no_raw_content(profile)
            self._attempt_finished(attempt, status="succeeded", response=response)
            return profile
        except _FetchFailure as failure:
            failure.stage = stage
            error = self._failure_dict(flow, request_sha256, failure)
            self._attempt_finished(attempt, status="failed", response=failure.response, error=error)
            raise
        except asyncio.CancelledError:
            error = {"safe_code": "FETCH_CANCELLED", "request_sha256": request_sha256}
            self._attempt_finished(attempt, status="cancelled", error=error)
            raise
        except Exception as error:
            code, details = _safe_error_details(error)
            retry_after = _retry_after(error)
            failure = _FetchFailure(code, details=details, retry_after=retry_after)
            failure.stage = stage
            safe = self._failure_dict(flow, request_sha256, failure)
            self._attempt_finished(attempt, status="failed", error=safe)
            raise failure from error
        finally:
            if fetched is not None:
                fetched.local_spool_path.unlink(missing_ok=True)
            self._cleanup_spool()
            if attempt.get("status") in {"succeeded", "failed", "cancelled"}:
                attempt["scratch_removed"] = True
                self._persist()

    async def _fetch(self, flow: Mapping[str, Any]) -> dict[str, Any]:
        try:
            primary = await self._fetch_once(flow, fallback=False)
        except _FetchFailure as primary_failure:
            if (
                primary_failure.code != "HTTP_ERROR_BODY"
                or primary_failure.response.get("status_code") != 404
            ):
                raise
            try:
                fallback = await self._fetch_once(flow, fallback=True)
            except _FetchFailure as fallback_failure:
                fallback_failure.details["primary_failure"] = {
                    "safe_code": primary_failure.code,
                    "response": dict(primary_failure.response),
                }
                raise
            fallback["fallback_used"] = True
            fallback["fallback_reason"] = "primary_selected_key_http_404"
            fallback["primary_failure"] = {
                "safe_code": primary_failure.code,
                "response": dict(primary_failure.response),
            }
            _validate_no_raw_content(fallback)
            return fallback
        if primary.get("observation_presence") != "empty_success":
            return primary
        fallback = await self._fetch_once(flow, fallback=True)
        fallback["fallback_used"] = True
        fallback["fallback_reason"] = "selected_key_empty"
        fallback["primary_receipt"] = primary.get("current_receipt")
        if fallback.get("observation_presence") == "empty_success":
            fallback["status"] = "bounded_profile_empty_selection"
            fallback["access_success"] = False
            fallback["bounded_access_status"] = "empty_selected_key_unobserved"
            fallback["semantics"]["grain"] = "selected_key_unobserved_after_bounded_fallback"
        _validate_no_raw_content(fallback)
        return fallback

    def _failure_dict(
        self, flow: Mapping[str, Any], request_sha256: str, failure: _FetchFailure
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "flow_id": flow["flow_id"],
            "source_identity": flow["source_identity"],
            "stage": failure.stage,
            "safe_code": failure.code,
            "request_sha256": request_sha256,
            "access_success": False,
        }
        if failure.details:
            result["details"] = dict(failure.details)
        if failure.response:
            result["response"] = dict(failure.response)
        if failure.retry_after is not None:
            result["retry_after_seconds"] = failure.retry_after
            result["deferred_until"] = (
                (self.clock.now_utc() + timedelta(seconds=failure.retry_after))
                .astimezone(UTC)
                .isoformat()
            )
        if failure.code == "RESPONSE_TOO_LARGE":
            result["bounded_access_status"] = "byte_cap_not_access_success"
        return result

    def _retry_allowed(self, state: Mapping[str, Any]) -> bool:
        if state.get("status") in {"complete"}:
            return False
        return self.retry_failures or state.get("status") in {"pending", "running"}

    @staticmethod
    def _fallback_only_needed(state: Mapping[str, Any]) -> bool:
        error = state.get("error")
        attempts = state.get("attempts")
        response = error.get("response") if isinstance(error, Mapping) else None
        return (
            isinstance(error, Mapping)
            and error.get("safe_code") == "HTTP_ERROR_BODY"
            and isinstance(response, Mapping)
            and response.get("status_code") == 404
            and isinstance(attempts, list)
            and len(attempts) >= MAX_ATTEMPTS
            and not any(
                isinstance(item, Mapping) and item.get("stage") == "observation_fallback"
                for item in attempts
            )
        )

    def _move_current_error_to_history(self, state: dict[str, Any]) -> None:
        error = state.get("error")
        if isinstance(error, Mapping):
            state.setdefault("historical_errors", []).append(dict(error))
        state.pop("error", None)

    async def _run_fallback_only(self, flow: Mapping[str, Any]) -> None:
        state = self._state(flow["flow_id"])
        primary_error = dict(state.get("error", {}))
        self._move_current_error_to_history(state)
        state["status"] = "running"
        self.active_flow_id = flow["flow_id"]
        self._persist()
        try:
            profile = await self._fetch_once(flow, fallback=True)
            profile["fallback_used"] = True
            profile["fallback_reason"] = "primary_selected_key_http_404"
            profile["primary_failure"] = primary_error
            _validate_no_raw_content(profile)
            state["profile"] = profile
            state["receipt"] = profile.get("current_receipt")
            state["status"] = "complete" if profile["access_success"] else "capped"
            if profile["access_success"]:
                state.pop("error", None)
            else:
                state["error"] = {
                    "flow_id": flow["flow_id"],
                    "source_identity": flow["source_identity"],
                    "stage": "observation_fallback",
                    "safe_code": "OBSERVATION_ROW_CAP"
                    if profile["bounded_access_status"] == "cap_not_access_success"
                    else "SDMX_QUERY_BOUND_NOT_CONFIRMED",
                    "access_success": False,
                    "bounded_access_status": profile["bounded_access_status"],
                    "primary_failure": primary_error,
                }
            self._persist()
        except _FetchFailure as failure:
            request = _request(flow, fallback=True)
            error = self._failure_dict(flow, _request_sha256(request), failure)
            error.setdefault("details", {})["primary_failure"] = primary_error
            state["status"] = "failed"
            state["error"] = error
            self._persist()
        finally:
            self.active_flow_id = None

    async def _run_flow(self, flow: Mapping[str, Any]) -> None:
        state = self._state(flow["flow_id"])
        if state.get("status") == "complete":
            return
        if self.retry_failures and self._fallback_only_needed(state):
            await self._run_fallback_only(flow)
            return
        if state.get("status") == "capped" and not self.retry_failures:
            return
        if state.get("status") in {"failed", "deferred", "capped"} and not self.retry_failures:
            return
        self._move_current_error_to_history(state)
        state["status"] = "running"
        self.active_flow_id = flow["flow_id"]
        self._persist()
        try:
            profile = await self._fetch(flow)
            state["profile"] = profile
            state["receipt"] = profile.get("current_receipt")
            state["status"] = "capped" if not profile["access_success"] else "complete"
            if not profile["access_success"]:
                state["error"] = {
                    "flow_id": flow["flow_id"],
                    "source_identity": flow["source_identity"],
                    "stage": "observation_data",
                    "safe_code": "OBSERVATION_ROW_CAP"
                    if profile["bounded_access_status"] == "cap_not_access_success"
                    else "SDMX_QUERY_BOUND_NOT_CONFIRMED",
                    "access_success": False,
                    "bounded_access_status": profile["bounded_access_status"],
                }
            else:
                state.pop("error", None)
            self._persist()
        except _FetchFailure as failure:
            fallback = failure.stage == "observation_fallback"
            error = self._failure_dict(
                flow, _request_sha256(_request(flow, fallback=fallback)), failure
            )
            state["status"] = "failed"
            state["error"] = error
            retry_after = failure.retry_after
            if failure.code == "HTTP_RETRY_DEFERRED" and retry_after is not None:
                deadline = (
                    (self.clock.now_utc() + timedelta(seconds=retry_after))
                    .astimezone(UTC)
                    .isoformat()
                )
                self.checkpoint["host_deferred_until"] = deadline
            self._persist()
        finally:
            self.active_flow_id = None

    def _host_deadline(self) -> datetime | None:
        if self.checkpoint is None:
            return None
        value = self.checkpoint.get("host_deferred_until")
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else None

    def _defer_remaining(self, deadline: str, *, code: str = "HOST_RETRY_DEFERRED") -> None:
        for flow in self.flows:
            state = self._state(flow["flow_id"])
            if state.get("status") in {"complete", "capped", "failed", "deferred"}:
                continue
            state["status"] = "deferred"
            state["error"] = {
                "flow_id": flow["flow_id"],
                "source_identity": flow["source_identity"],
                "stage": "observation_data",
                "safe_code": code,
                "access_success": False,
                "deferred_until": deadline,
                "status": "unattempted_deferred",
            }
            self._persist()

    def _mark_timeout(self) -> None:
        for flow in self.flows:
            state = self._state(flow["flow_id"])
            if state.get("status") in {"complete", "capped", "failed", "deferred"}:
                continue
            state["status"] = "failed"
            state["error"] = {
                "flow_id": flow["flow_id"],
                "source_identity": flow["source_identity"],
                "stage": "observation_data",
                "safe_code": "FETCH_TOTAL_DEADLINE",
                "access_success": False,
            }
            self._persist()

    async def run_async(self) -> dict[str, Any]:
        self._initialize()
        try:
            try:
                async with asyncio.timeout(TOTAL_FETCH_DEADLINE_SECONDS):
                    for flow in self.flows:
                        deadline = self._host_deadline()
                        if deadline is not None and self.clock.now_utc() < deadline:
                            self._defer_remaining(deadline.astimezone(UTC).isoformat())
                            break
                        await self._run_flow(flow)
                        error = self._state(flow["flow_id"]).get("error")
                        if (
                            isinstance(error, Mapping)
                            and error.get("safe_code") == "HTTP_RETRY_DEFERRED"
                        ):
                            deadline = self.checkpoint.get("host_deferred_until")
                            if isinstance(deadline, str):
                                self._defer_remaining(deadline)
                            break
            except TimeoutError:
                self._mark_timeout()
        finally:
            self._cleanup_spool()
            self._persist()
            self._finalize()
        return _read_json(self.output_dir / MANIFEST_FILENAME)

    def _records(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        profiles: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        history: list[dict[str, Any]] = []
        for flow in self.flows:
            state = self._state(flow["flow_id"])
            profile = state.get("profile")
            if isinstance(profile, Mapping):
                profiles.append(dict(profile))
            error = state.get("error")
            if isinstance(error, Mapping):
                errors.append(
                    {
                        "flow_id": flow["flow_id"],
                        "source_identity": flow["source_identity"],
                        "historical_source_resource_status": flow[
                            "historical_source_resource_status"
                        ],
                        "current_error": dict(error),
                        "historical_errors": list(state.get("historical_errors", [])),
                    }
                )
            for prior in state.get("historical_errors", []):
                if isinstance(prior, Mapping):
                    history.append(
                        {
                            "flow_id": flow["flow_id"],
                            "source_identity": flow["source_identity"],
                            "error_scope": "historical",
                            "error": dict(prior),
                        }
                    )
        profiles.sort(key=lambda item: item["flow_id"])
        errors.sort(key=lambda item: item["flow_id"])
        history.sort(key=lambda item: (item["flow_id"], str(item["error"].get("safe_code", ""))))
        return profiles, errors, history

    def _ledger(self) -> list[dict[str, Any]]:
        result = []
        for flow in self.flows:
            state = self._state(flow["flow_id"])
            profile = state.get("profile")
            error = state.get("error")
            result.append(
                {
                    "flow_id": flow["flow_id"],
                    "source_identity": flow["source_identity"],
                    "source_dataset_id": flow["source_dataset_id"],
                    "dsd_ref": flow["dsd_ref"],
                    "status": state.get("status"),
                    "current_access_status": (
                        profile.get("bounded_access_status")
                        if isinstance(profile, Mapping)
                        else "not_accessed"
                    ),
                    "current_error_code": error.get("safe_code")
                    if isinstance(error, Mapping)
                    else None,
                    "historical_access_status": flow["historical_source_resource_status"].get(
                        "access_status"
                    ),
                    "historical_current_revision_verified": flow[
                        "historical_source_resource_status"
                    ].get("current_revision_verified"),
                    "profile_present": isinstance(profile, Mapping),
                    "semantic_approval_status": "not_approved",
                    "raw_rows_retained": False,
                    "raw_values_retained": False,
                    "value_hashes_retained": False,
                }
            )
        return result

    def _report(
        self, profiles: Sequence[Mapping[str, Any]], errors: Sequence[Mapping[str, Any]]
    ) -> str:
        successful = sum(bool(profile.get("access_success")) for profile in profiles)
        rows_observed = sum(int(profile.get("rows_observed", 0)) for profile in profiles)
        lines = [
            "# SIEP bounded observation values report",
            "",
            "This sidecar validates exactly one held dataflow for each of the 10 held DSDs.",
            "It does not claim access or semantic completion for all 230 held dataflows.",
            "",
            f"- Host: `{HOST}` through P07 `{HOST_POLICY_ID}`",
            "- Worker: 1 sequential host worker at 1 request/second",
            f"- Response cap: `{MAX_RESPONSE_BYTES}` bytes; attempts: `{MAX_ATTEMPTS}`",
            f"- Query: `{START_PERIOD}` to `{END_PERIOD}`, "
            f"last `{LAST_N_OBSERVATIONS}` observations",
            "- Empty/404 fallback: at most one `/all` key with 2025 and last-one observation; "
            "the same byte/row caps apply.",
            f"- Profiles: `{successful}` bounded access successes; "
            f"rows observed: `{rows_observed}`",
            f"- Current errors/deferred flows: `{len(errors)}`",
            "- Historical source status is retained separately from current observation access.",
            "- Meaning, units, grain, identifiers, formulas, and universes remain review-only.",
            "",
            "## Current errors",
            "",
        ]
        if errors:
            lines.extend(
                f"- `{error['source_identity']}`: `{error['current_error'].get('safe_code')}`"
                for error in errors
            )
        else:
            lines.append("- None")
        lines.extend(
            [
                "",
                "## Retention",
                "",
                "- Raw rows, raw values, PII, and individual or low-entropy value hashes: "
                "not retained.",
                "- Temporary P07 spools are removed after every request and on cancellation.",
                "- Official codelist membership is dictionary evidence, not semantic approval.",
                "",
            ]
        )
        return "\n".join(lines)

    def _finalize(self) -> None:
        compatibility = mapping_compatibility(self.assignment)
        if self.checkpoint is None:
            raise RuntimeError("SIEP_CHECKPOINT_NOT_INITIALIZED")
        profiles, errors, history = self._records()
        assignment_path = self.output_dir / ASSIGNMENT_FILENAME
        _write_json_atomic(assignment_path, self.assignment)
        profile_path = self.output_dir / OBSERVATION_PROFILES_FILENAME
        receipt_rows = [
            attempt
            for flow in self.flows
            for attempt in self._state(flow["flow_id"]).get("attempts", [])
            if isinstance(attempt, Mapping)
        ]
        receipt_rows.sort(key=lambda item: (item.get("flow_id", ""), item.get("attempt", 0)))
        _write_rows_atomic(profile_path, profiles)
        _write_rows_atomic(self.output_dir / RECEIPTS_FILENAME, receipt_rows)
        _write_rows_atomic(self.output_dir / ERRORS_FILENAME, errors)
        _write_rows_atomic(self.output_dir / ERROR_HISTORY_FILENAME, history)
        ledger = self._ledger()
        _write_rows_atomic(self.output_dir / RESOURCE_LEDGER_FILENAME, ledger)
        _write_text_atomic(
            self.output_dir / REPORT_FILENAME,
            self._report(profiles, errors),
        )
        self._persist()
        fallback_receipt_count = sum(
            1 for attempt in receipt_rows if attempt.get("stage") == "observation_fallback"
        )
        alternatives_exhausted = all(
            self._state(flow["flow_id"]).get("status") == "complete"
            or any(
                isinstance(attempt, Mapping) and attempt.get("stage") == "observation_fallback"
                for attempt in self._state(flow["flow_id"]).get("attempts", [])
            )
            for flow in self.flows
        )
        statuses = Counter(item["status"] for item in ledger)
        coverage = {
            "expected_flows": MAX_FLOW_COUNT,
            "attempted_flows": sum(
                bool(self._state(flow["flow_id"]).get("attempts")) for flow in self.flows
            ),
            "access_successful_flows": sum(
                bool(profile.get("access_success")) for profile in profiles
            ),
            "profiled_flows": len(profiles),
            "capped_flows": statuses.get("capped", 0),
            "failed_flows": statuses.get("failed", 0),
            "deferred_flows": statuses.get("deferred", 0),
            "rows_observed": sum(int(profile.get("rows_observed", 0)) for profile in profiles),
            "bounded_fallback_attempts": fallback_receipt_count,
            "bounded_alternatives_exhausted": alternatives_exhausted,
        }
        artifact_paths = [
            assignment_path,
            profile_path,
            self.output_dir / RECEIPTS_FILENAME,
            self.output_dir / ERRORS_FILENAME,
            self.output_dir / ERROR_HISTORY_FILENAME,
            self.output_dir / RESOURCE_LEDGER_FILENAME,
            self.output_dir / REPORT_FILENAME,
            self.checkpoint_path,
        ]
        artifact_records = {
            path.name: (
                sum(1 for _ in _read_jsonl_gz(path)) if path.name.endswith(".jsonl.gz") else None
            )
            for path in artifact_paths
        }
        artifacts = {
            path.name: {"sha256": digest(path), "records": artifact_records[path.name]}
            for path in artifact_paths
        }
        input_pins = _input_pins(self.output_dir, self.assignment)
        manifest = {
            "schema_version": "source-foundation-siep-values-manifest/1",
            "version": CONTRACT_VERSION,
            "source_system_id": SOURCE_SYSTEM_ID,
            "assignment_sha256": self.assignment_sha256,
            "selection_scope": "exactly one held dataflow per each of 10 DSDs",
            "held_dataflow_count": EXPECTED_HELD_FLOW_COUNT,
            "flow_ids": self.flow_ids,
            "coverage": coverage,
            "bounded_alternatives": {
                "max_per_flow": 1,
                "fallback_query": {
                    "key": "all",
                    "startPeriod": END_PERIOD,
                    "endPeriod": END_PERIOD,
                    "lastNObservations": 1,
                },
                "attempted": fallback_receipt_count,
                "exhausted": alternatives_exhausted,
            },
            "status_counts": dict(sorted(statuses.items())),
            "dictionary": {
                "cache_sha256": self.assignment["codelist_cache_sha256"],
                "codelist_count": self.assignment["codelist_count"],
                "code_count": self.assignment["dictionary_code_count"],
            },
            "official_profile": self.assignment["official_profile"],
            "bounds": self.assignment["bounds"],
            "artifacts": artifacts,
            "input_pins": input_pins,
            "mapping_compatibility": compatibility,
            "validation": "PASS"
            if coverage["access_successful_flows"] == MAX_FLOW_COUNT
            else "PARTIAL",
            "semantic_approval_status": "not_approved",
            "review_required": True,
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "raw_pii_retained": False,
            "value_hashes_retained": False,
            "semantic_auto_promoted": False,
            "resource_ledger_required": False,
            "scratch_remaining": any(self.scratch_dir.glob("*.part")),
            "generated_at": self._timestamp(),
        }
        _validate_no_raw_content(manifest)
        _write_json_atomic(self.output_dir / MANIFEST_FILENAME, manifest)


def _load_assignment_and_dictionary(
    output: Path, cache: Path | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    assignment = load_assignment(output / ASSIGNMENT_FILENAME)
    cache_path = cache or resolve_input_locator(str(assignment["codelist_cache_path"]))
    dictionaries = load_official_codelist_cache(cache_path)
    if dictionaries["sha256"] != assignment["codelist_cache_sha256"]:
        raise ValueError("SIEP_ASSIGNMENT_CODELIST_CACHE_HASH_MISMATCH")
    return assignment, dictionaries


async def _run_live_async(
    assignment: Mapping[str, Any],
    output: Path,
    dictionaries: Mapping[str, Mapping[str, Any]],
    *,
    client: Any | None = None,
    clock: Clock | None = None,
    retry_failures: bool = False,
) -> dict[str, Any]:
    owned = client is None
    recorder = _RetryRecorder()
    if client is None:
        client = ManagedHttpClient(
            HostPolicyRegistry([_host_policy()]),
            output / ".scratch",
            clock=clock or _SystemClock(),
            sleep=recorder,
        )
    runner = SiepValuesRunner(
        client=client,
        assignment=assignment,
        output_dir=output,
        dictionaries=dictionaries["codelists"],
        clock=clock,
        retry_failures=retry_failures,
    )
    recorder.checkpoint = runner._persist
    try:
        return await runner.run_async()
    finally:
        if owned:
            await client.close()


def run_live(
    assignment_path: Path,
    output_dir: Path,
    *,
    cache_path: Path | None = None,
    client: Any | None = None,
    clock: Clock | None = None,
    retry_failures: bool = False,
) -> dict[str, Any]:
    assignment = load_assignment(assignment_path)
    cache = cache_path or resolve_input_locator(str(assignment["codelist_cache_path"]))
    dictionaries = load_official_codelist_cache(cache)
    if dictionaries["sha256"] != assignment["codelist_cache_sha256"]:
        raise ValueError("SIEP_ASSIGNMENT_CODELIST_CACHE_HASH_MISMATCH")
    return asyncio.run(
        _run_live_async(
            assignment,
            output_dir,
            dictionaries,
            client=client,
            clock=clock,
            retry_failures=retry_failures,
        )
    )


def independent_validate(output_dir: Path) -> dict[str, Any]:
    """Validate existing artifacts without network access or source writes."""

    output = Path(output_dir)
    assignment = load_assignment(output / ASSIGNMENT_FILENAME)
    manifest = _read_json(output / MANIFEST_FILENAME)
    if not isinstance(manifest, Mapping):
        raise ValueError("SIEP_VALUES_MANIFEST_OBJECT_REQUIRED")
    if not isinstance(manifest.get("version"), str) or not manifest["version"]:
        raise ValueError("SIEP_VALUES_MANIFEST_VERSION_INVALID")
    for flag in ("raw_rows_retained", "semantic_auto_promoted", "resource_ledger_required"):
        if manifest.get(flag) is not False:
            raise ValueError(f"SIEP_VALUES_MANIFEST_{flag.upper()}_INVALID")
    if manifest.get("assignment_sha256") != assignment["assignment_sha256"]:
        raise ValueError("SIEP_VALUES_MANIFEST_ASSIGNMENT_MISMATCH")
    _validate_input_pins(output, manifest, assignment)
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, Mapping):
        raise ValueError("SIEP_VALUES_MANIFEST_ARTIFACTS_INVALID")
    for name, declaration in artifacts.items():
        if not isinstance(name, str) or not isinstance(declaration, Mapping):
            raise ValueError("SIEP_VALUES_MANIFEST_ARTIFACT_INVALID")
        path = (output / name).resolve(strict=False)
        if not path.is_relative_to(output.resolve()) or not path.is_file():
            raise ValueError("SIEP_VALUES_ARTIFACT_PATH_INVALID")
        expected = declaration.get("sha256")
        if (
            not isinstance(expected, str)
            or not _SHA256_RE.fullmatch(expected)
            or digest(path) != expected
        ):
            raise ValueError(f"SIEP_VALUES_ARTIFACT_HASH_MISMATCH:{name}")
        actual_records = len(_read_jsonl_gz(path)) if name.endswith(".jsonl.gz") else None
        if declaration.get("records") != actual_records:
            raise ValueError(f"SIEP_VALUES_ARTIFACT_RECORD_COUNT_MISMATCH:{name}")
    profiles = _read_jsonl_gz(output / OBSERVATION_PROFILES_FILENAME)
    errors = _read_jsonl_gz(output / ERRORS_FILENAME)
    ledger = _read_jsonl_gz(output / RESOURCE_LEDGER_FILENAME)
    expected_ids = [flow["flow_id"] for flow in assignment["flows"]]
    if [row.get("flow_id") for row in ledger] != expected_ids:
        raise ValueError("SIEP_VALUES_LEDGER_COVERAGE_INVALID")
    for value in [assignment, manifest, profiles, errors, ledger]:
        _validate_no_raw_content(value)
    for profile in profiles:
        if (
            profile.get("access_success") is False
            and profile.get("bounded_access_status") == "cap_not_access_success"
        ):
            if profile.get("status") != "bounded_profile_capped":
                raise ValueError("SIEP_VALUES_CAP_STATUS_INVALID")
        if profile.get("semantics", {}).get("unit") != "unknown":
            raise ValueError("SIEP_VALUES_UNIT_SEMANTIC_APPROVAL")
        if profile.get("semantic_approval_status") != "not_approved":
            raise ValueError("SIEP_VALUES_SEMANTIC_APPROVAL_FLAG")
    return {
        "status": "pass",
        "manifest_sha256": digest(output / MANIFEST_FILENAME),
        "assignment_sha256": assignment["assignment_sha256"],
        "hashes": {name: declaration["sha256"] for name, declaration in sorted(artifacts.items())},
        "counts": {
            "expected_flows": len(expected_ids),
            "profile_rows": len(profiles),
            "error_rows": len(errors),
            "ledger_rows": len(ledger),
            "access_successful_flows": sum(bool(row.get("access_success")) for row in profiles),
        },
    }


def _default_paths() -> tuple[Path, Path, Path]:
    base = Path(__file__).resolve().parent / "data" / "source-foundation"
    mapping = base / "siep-mapping" / "dataflow-mapping-candidates.jsonl.gz"
    cache = base / "siep-mapping" / "official-codelist-metadata-cache.json"
    output = base / "siep-values"
    return mapping, cache, output


def main(argv: Sequence[str] | None = None) -> int:
    default_mapping, default_cache, default_output = _default_paths()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", type=Path, default=default_mapping)
    parser.add_argument("--cache", type=Path, default=default_cache)
    parser.add_argument("--output", type=Path, default=default_output)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--finalize-only", action="store_true")
    parser.add_argument("--refresh-assignment", action="store_true")
    parser.add_argument("--retry-failures", action="store_true")
    args = parser.parse_args(argv)
    if args.finalize_only:
        if args.live or args.refresh_assignment or args.retry_failures or args.validate_only:
            parser.error("--finalize-only cannot be combined with execution or assignment changes")
        assignment = load_assignment(args.output / ASSIGNMENT_FILENAME)
        mapping_compatibility(assignment)
        checkpoint = _read_json(args.output / CHECKPOINT_FILENAME)
        if set(checkpoint["flows"]) != {flow["flow_id"] for flow in assignment["flows"]}:
            raise ValueError("SIEP_FINALIZATION_CHECKPOINT_COVERAGE_MISMATCH")
        if any(
            state.get("status") not in {"complete", "capped", "failed", "deferred"}
            for state in checkpoint["flows"].values()
        ):
            raise ValueError("SIEP_FINALIZATION_REQUIRES_TERMINAL_CHECKPOINT")
        dictionaries = load_official_codelist_cache(args.cache)
        runner = SiepValuesRunner(
            client=None,
            assignment=assignment,
            output_dir=args.output,
            dictionaries=dictionaries["codelists"],
        )
        runner._initialize()
        runner._finalize()
        print(canonical_json_dumps(independent_validate(args.output)))
        return 0
    if args.validate_only:
        result = independent_validate(args.output)
        print(canonical_json_dumps(result))
        return 0
    assignment_path = args.output / ASSIGNMENT_FILENAME
    if assignment_path.exists() and not args.refresh_assignment:
        assignment = load_assignment(assignment_path)
        dictionaries = load_official_codelist_cache(args.cache)
        if dictionaries["sha256"] != assignment["codelist_cache_sha256"]:
            raise ValueError("SIEP_ASSIGNMENT_CODELIST_CACHE_HASH_MISMATCH")
    else:
        assignment = freeze_assignment(args.mapping, args.cache, assignment_path, overwrite=True)
        dictionaries = load_official_codelist_cache(args.cache)
    if args.live:
        manifest = run_live(
            assignment_path,
            args.output,
            cache_path=args.cache,
            retry_failures=args.retry_failures,
        )
        result = {
            "manifest": str((args.output / MANIFEST_FILENAME).resolve()),
            "counts": manifest["coverage"],
            "validation": manifest["validation"],
            "assignment_sha256": assignment["assignment_sha256"],
            "manifest_sha256": digest(args.output / MANIFEST_FILENAME),
        }
    else:
        result = {
            "assignment": str(assignment_path.resolve()),
            "assignment_sha256": assignment["assignment_sha256"],
            "flow_count": assignment["flow_count"],
            "dsd_count": assignment["dsd_count"],
            "dictionary_code_count": dictionaries["code_count"],
            "network_used": False,
        }
    print(canonical_json_dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
