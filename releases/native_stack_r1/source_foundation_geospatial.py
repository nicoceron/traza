#!/usr/bin/env python3
"""Build the metadata-only ICDE geospatial source-foundation ledger.

The checked-in external metadata registry is a discovery frontier, not proof
that a dataset, service, or layer is queryable.  This runner keeps that
distinction explicit.  It inventories every ICDE GeoNetwork/geoservice record,
extracts only allowlisted public locators, and optionally performs a small
capability/field-metadata probe through the P07 managed HTTP client.

No response body, row, feature, sample value, credential, or source literal is
written to the output directory.  The live path is opt-in with ``--live-limit``
and is bounded to twenty unique endpoints, one request at a time per host, two
managed attempts, and a two MiB response cap.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import hashlib
import io
import json
import re
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from defusedxml import ElementTree as ET

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HostPolicy,
    RateLimited,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_arcgis import arcgis_external_identity, layer_profile
from cpdi_source_web import canonical_public_url

VERSION = "1.1.0"
CONTRACT_VERSION = f"source-foundation-geospatial/{VERSION}"
RESOURCE_LEDGER_FILENAME = "resource-ledger.jsonl.gz"
RECEIPTS_FILENAME = "validation-receipts.jsonl.gz"
ERRORS_FILENAME = "validation-errors.jsonl.gz"
UNTIMED_RECEIPTS_ARCHIVE_FILENAME = "validation-receipts-untimed.jsonl.gz"
UNTIMED_ERRORS_ARCHIVE_FILENAME = "validation-errors-untimed.jsonl.gz"
CHECKPOINT_FILENAME = "checkpoint.json"
REPORT_FILENAME = "REPORT.md"
ACCEPTANCE_FILENAME = "acceptance-gate.json"
MAX_LIVE_ENDPOINTS = 20
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_METADATA_LINKS_PER_RECORD = 256

ICDE_SOURCES = frozenset({"icde-geonetwork", "icde-geoservices"})
PRIORITY_SEED_SOURCE = "priority-public-source-seeds"
SOURCE_ORDER = {"icde-geonetwork": 0, "icde-geoservices": 1}
ACCESS_KINDS = frozenset({"map_portrayal", "service_query", "data_download"})
CAPABILITY_KINDS = frozenset(
    {
        "metadata_record",
        "documentation",
        "map_portrayal",
        "service_query",
        "data_download",
        "unknown",
    }
)
VALIDATION_STATUSES = frozenset(
    {
        "not_requested",
        "not_selected_due_to_live_limit",
        "not_eligible_host_not_allowlisted",
        "not_eligible_non_data_access",
        "validated_metadata",
        "response_observed_unresolved",
        "upstream_http_error",
        "blocked",
        "not_revalidated_due_to_refresh_scope",
        "preserved_prior_error",
    }
)

# These are exact hostnames, deliberately not suffix or wildcard policies.  A
# caller may add an exact host through --allow-host for a separately reviewed
# run; metadata never expands this set implicitly.
DEFAULT_OFFICIAL_HOSTS = frozenset(
    {
        "geoportal.dane.gov.co",
        "metadatos.icde.gov.co",
        "www.icde.gov.co",
        "mapas.igac.gov.co",
        "serviciosgis.catastrobogota.gov.co",
        "gis.siatac.co",
        "www.geo.cvc.gov.co",
        "srvags.sgc.gov.co",
        "gis.invemar.org.co",
        "sig.sispro.gov.co",
        "sigipse.ipse.gov.co",
        "mapas.parquesnacionales.gov.co",
        "hermes.invias.gov.co",
        "www.igac.gov.co",
        "geoportal.igac.gov.co",
        "www.datos.gov.co",
        "ssiglwps.igac.gov.co",
        "www.colombiaenmapas.gov.co",
        "sigotvg.igac.gov.co",
        "corpoguajira.gov.co",
        "sigotn.igac.gov.co",
        "geocarto.igac.gov.co",
        "www.invias.gov.co",
        "sigeo.mineducacion.gov.co",
        "geoportal.agenciadetierras.gov.co",
        "www.bni.gov.co",
        "www.parquesnacionales.gov.co",
        "metadatos.igac.gov.co",
        "www.icde.org.co",
    }
)

_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_SENSITIVE_QUERY_RE = re.compile(
    r"(?:^|[_-])(api[_-]?key|auth|authorization|credential|password|secret|signature|token)(?:$|[_-])",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"(?i)^(?:https?://|//)")
_URL_KEY_RE = re.compile(
    r"(?i)(?:url|uri|href|link|website|download|endpoint|service|resource|access|overview|ftp|api)"
)
_DATA_EXTENSIONS = frozenset(
    {
        ".7z",
        ".csv",
        ".geojson",
        ".gpkg",
        ".json",
        ".kml",
        ".kmz",
        ".parquet",
        ".rar",
        ".shp",
        ".tif",
        ".tiff",
        ".tsv",
        ".xls",
        ".xlsx",
        ".zip",
    }
)
_DOCUMENT_EXTENSIONS = frozenset({".doc", ".docx", ".pdf", ".ppt", ".pptx", ".txt"})
_CODELIST_HOSTS = frozenset(
    {"standards.iso.org", "www.isotc211.org", "inspire.ec.europa.eu", "data.europa.eu"}
)
_SAFE_QUERY_KEYS = frozenset(
    {
        "f",
        "format",
        "layers",
        "layer",
        "outputformat",
        "request",
        "service",
        "srsname",
        "typename",
        "typenames",
        "version",
    }
)
_FORBIDDEN_OUTPUT_KEYS = frozenset(
    {
        "attributes",
        "feature",
        "features",
        "geometry",
        "literal",
        "raw_row",
        "raw_rows",
        "rows",
        "sample_rows",
        "sample_values",
        "source_metadata",
        "values",
    }
)


class _SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON_OBJECT_REQUIRED:{path.name}")
    return value


def _write_jsonl_gz(path: Path, rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in rows:
                    text.write(canonical_json_dumps(dict(row)))
                    text.write("\n")
                    count += 1
    return {"sha256": _sha256_file(path), "records": count}


def _read_jsonl_gz(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for ordinal, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_RECORD_NOT_OBJECT:{path.name}:{ordinal}")
            rows.append(value)
    return rows


def _read_input_records(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    opener = gzip.open if path.name.endswith(".gz") else Path.open
    with opener(path, "rt", encoding="utf-8") as handle:  # type: ignore[arg-type]
        for ordinal, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"INPUT_JSONL_PARSE_ERROR:{path.name}:{ordinal}") from error
            if not isinstance(value, dict):
                raise ValueError(f"INPUT_RECORD_NOT_OBJECT:{path.name}:{ordinal}")
            rows.append(value)
    return rows


def _resolve_registry_path(data: Path) -> Path:
    data = data.resolve()
    if data.is_file():
        return data
    if not data.is_dir():
        raise FileNotFoundError(f"GEOSPATIAL_INPUT_NOT_FOUND:{data}")
    candidates = [
        data / "external-metadata-registry.jsonl.gz",
        data / "releases/native_stack_r1/data/external-metadata-registry.jsonl.gz",
    ]
    candidates.extend(sorted(data.rglob("external-metadata-registry.jsonl.gz")))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "FULL_ICDE_REGISTRY_REQUIRED: pass the current external-metadata-registry.jsonl.gz"
    )


def _clean_text(value: object, *, limit: int = 256) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip()
    text = _EMAIL_RE.sub("[redacted-email]", text)
    return text[:limit] or None


def _safe_query_items(query: str) -> tuple[list[tuple[str, str]], int]:
    retained: list[tuple[str, str]] = []
    redacted = 0
    for key, value in parse_qsl(query, keep_blank_values=True):
        normalized = key.casefold()
        if _SENSITIVE_QUERY_RE.search(key) or normalized not in _SAFE_QUERY_KEYS:
            redacted += 1
            continue
        retained.append((key, value[:256]))
    return retained, redacted


def _safe_metadata_url(
    value: object, *, base_url: str | None = None
) -> tuple[str | None, str | None]:
    """Return a credential-free, structural URL and a redaction reason."""

    raw = str(value or "").strip()
    if not raw:
        return None, "url_missing"
    absolute = urljoin(base_url or raw, raw)
    try:
        parsed = urlsplit(absolute)
        if parsed.username or parsed.password:
            return None, "url_credentials_forbidden"
        query, redacted_count = _safe_query_items(parsed.query)
        safe = canonical_public_url(
            urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))
        )
    except (ContractViolation, ValueError):
        return None, "url_rejected_by_public_url_policy"
    return safe, "query_parameters_redacted" if redacted_count else None


def _looks_like_url(value: object) -> bool:
    return isinstance(value, str) and bool(_URL_RE.match(value.strip()))


def _iter_url_values(
    value: object, path: tuple[str, ...] = ()
) -> Iterable[tuple[str, tuple[str, ...]]]:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            child_path = (*path, key_text)
            if _looks_like_url(item) and _URL_KEY_RE.search(key_text):
                yield str(item), child_path
            else:
                yield from _iter_url_values(item, child_path)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            if _looks_like_url(item) and (not path or _URL_KEY_RE.search(path[-1])):
                yield str(item), path
            else:
                yield from _iter_url_values(item, path)


def _hint_family(path: tuple[str, ...]) -> str:
    joined = " ".join(path).casefold()
    if "download" in joined or "file" in joined:
        return "download"
    if "wms" in joined or "wmts" in joined or "map" in joined:
        return "map_service"
    if "wfs" in joined or "feature" in joined or "arcgis" in joined:
        return "query_service"
    if "link" in joined or "url" in joined:
        return "linked_resource"
    return "metadata_link"


def _arcgis_identity(url: str) -> dict[str, str | int | None] | None:
    parsed = urlsplit(url)
    segments = [unquote(item) for item in parsed.path.split("/") if item]
    lower = [item.casefold() for item in segments]
    try:
        rest_index = lower.index("rest")
        if lower[rest_index + 1] != "services":
            return None
    except (ValueError, IndexError):
        return None
    service_segments = segments[rest_index + 2 :]
    server_index = next(
        (
            index
            for index, item in enumerate(service_segments)
            if item.casefold() in {"featureserver", "mapserver", "imageserver"}
        ),
        None,
    )
    if server_index is None:
        return None
    service_path = "/".join(service_segments[:server_index])
    server_type = service_segments[server_index]
    if not service_path:
        return None
    host = (parsed.hostname or "").casefold().rstrip(".")
    layer_id: int | None = None
    if len(service_segments) > server_index + 1 and service_segments[server_index + 1].isdigit():
        layer_id = int(service_segments[server_index + 1])
    if layer_id is None:
        identity = arcgis_external_identity(host, "service", service_path, server_type=server_type)
        return {
            "identity_kind": "service",
            "resource_identity": identity,
            "server_type": server_type,
            "service_path": service_path,
            "layer_id": None,
        }
    node_kind = "feature_layer"
    identity = arcgis_external_identity(
        host,
        node_kind,
        service_path,
        server_type=server_type,
        layer_id=layer_id,
    )
    return {
        "identity_kind": "layer",
        "resource_identity": identity,
        "server_type": server_type,
        "service_path": service_path,
        "layer_id": layer_id,
    }


def _ogc_identity(url: str, protocol: str | None = None) -> dict[str, str | None] | None:
    parsed = urlsplit(url)
    path = unquote(parsed.path).rstrip("/")
    lowered = path.casefold()
    protocol_value = (protocol or "").upper()
    if not protocol_value:
        for candidate in ("WFS", "WMS", "WMTS"):
            if candidate.casefold() in lowered:
                protocol_value = candidate
                break
    if not protocol_value or not any(
        token in lowered for token in ("wfs", "wms", "wmts", "geoserver")
    ):
        return None
    host = (parsed.hostname or "").casefold().rstrip(".")
    return {
        "identity_kind": "service",
        "resource_identity": f"{host}:ogc:{protocol_value}:{path}",
        "server_type": protocol_value,
        "service_path": path,
        "layer_id": None,
    }


def classify_service_layer_identity(url: str, protocol: str | None = None) -> dict[str, Any]:
    """Classify a locator as a service or layer without equating it to a dataset."""

    try:
        identity = _arcgis_identity(url) or _ogc_identity(url, protocol)
    except (ContractViolation, ValueError):
        identity = None
    if identity is None:
        return {
            "identity_kind": "resource_locator",
            "resource_identity": None,
            "relation_status": "unknown",
        }
    return {**identity, "relation_status": "review_required"}


def classify_distribution(url: str, *, protocol_hint: str | None = None) -> str:
    """Classify the access shape, never the meaning, of one public locator."""

    parsed = urlsplit(url)
    path = parsed.path.casefold()
    combined = f"{url} {protocol_hint or ''}".casefold()
    extension = "." + path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    if parsed.hostname == "metadatos.icde.gov.co" and "/records/" in path:
        return "metadata_record"
    hostname = (parsed.hostname or "").casefold().rstrip(".")
    if hostname in _CODELIST_HOSTS:
        return "documentation"
    if any(
        token in combined
        for token in (
            "featureserver",
            "wfserver",
            "wfs",
            "featuretype",
            "getfeature",
            "ogc api",
            "/collections",
            "/query",
        )
    ):
        return "service_query"
    if any(
        token in combined for token in ("wmts", "wmserver", "getmap", "imageserver", "mapserver")
    ):
        return "map_portrayal"
    if extension in _DATA_EXTENSIONS or any(
        token in combined for token in ("download", "descarga", "filefordownload", "dataset")
    ):
        return "data_download"
    if extension in _DOCUMENT_EXTENSIONS or any(
        token in combined for token in ("metadata", "documentation", "document", "methodology")
    ):
        return "documentation"
    return "unknown"


def classify_resource_kind(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a conservative record-level class from source identity only."""

    source = str(record.get("source_system_id") or "")
    claimed = _clean_text(record.get("resource_kind"), limit=128) or "unknown"
    if source == "icde-geoservices":
        return {
            "resource_class": "service_locator",
            "identity_kind": "service",
            "source_resource_kind_untrusted": claimed,
            "semantic_status": "unknown",
        }
    if source == "icde-geonetwork":
        return {
            "resource_class": "metadata_record",
            "identity_kind": "metadata_record",
            "source_resource_kind_untrusted": claimed,
            "semantic_status": "unknown",
        }
    return {
        "resource_class": "discovery_seed",
        "identity_kind": "resource_locator",
        "source_resource_kind_untrusted": claimed,
        "semantic_status": "unknown",
    }


def _source_identity(record: Mapping[str, Any], safe_url: str | None) -> str:
    source = str(record.get("source_system_id") or "unknown-source")
    external_id = _clean_text(record.get("external_id"), limit=256)
    if external_id:
        return f"{source}:{external_id}"
    if safe_url:
        return f"{source}:url:{hashlib.sha256(safe_url.encode()).hexdigest()[:32]}"
    return (
        f"{source}:ordinal:{hashlib.sha256(canonical_json_dumps(record).encode()).hexdigest()[:32]}"
    )


def _source_scope(source: str) -> str:
    if source in ICDE_SOURCES:
        return "icde"
    if source == PRIORITY_SEED_SOURCE:
        return "priority_public_source_seed"
    return "out_of_scope"


def _distribution_row(
    *,
    source_identity: str,
    url: str,
    kind: str,
    source: str,
    evidence: str,
    protocol_hint: str | None,
    host_allowlisted: bool,
    redaction_reason: str | None = None,
) -> dict[str, Any]:
    identity = classify_service_layer_identity(url, protocol_hint)
    endpoint_key = canonical_json_hash({"url": url, "kind": kind})
    live_eligible = host_allowlisted and kind in ACCESS_KINDS and urlsplit(url).scheme == "https"
    return {
        "source_identity": source_identity,
        "url": url,
        "host": urlsplit(url).hostname,
        "kind": kind,
        "protocol_hint_untrusted": _clean_text(protocol_hint, limit=80),
        "evidence": evidence,
        "identity_kind": identity.get("identity_kind"),
        "resource_identity": identity.get("resource_identity"),
        "relation_status": identity.get("relation_status", "review_required"),
        "capability_basis": "locator_shape_or_source_protocol_untrusted",
        "access_status": "unvalidated",
        "semantic_status": "unknown",
        "review_required": True,
        "semantic_auto_promoted": False,
        "live_endpoint_key": endpoint_key if live_eligible else None,
        "live_validation_status": (
            "not_requested" if live_eligible else "not_eligible_host_not_allowlisted"
        ),
        "field_metadata_status": "unknown",
        "redaction_reason": redaction_reason,
        "raw_rows_retained": False,
    }


def _record_links(
    record: Mapping[str, Any], *, source_identity: str, official_hosts: set[str]
) -> tuple[list[dict[str, Any]], Counter[str], dict[str, int]]:
    source = str(record.get("source_system_id") or "")
    source_metadata = record.get("source_metadata")
    literal = source_metadata.get("literal") if isinstance(source_metadata, Mapping) else None
    normalized = source_metadata.get("normalized") if isinstance(source_metadata, Mapping) else None
    metadata_links: list[tuple[str, str | None, str]] = []
    canonical_raw = record.get("canonical_url")
    if _looks_like_url(canonical_raw):
        metadata_links.append((str(canonical_raw), "canonical_url", "catalog_locator"))
    if isinstance(literal, Mapping):
        for raw_url, path in _iter_url_values(literal):
            metadata_links.append((raw_url, _hint_family(path), "source_metadata_locator"))
    if source == "icde-geoservices" and isinstance(normalized, Mapping):
        protocol = normalized.get("protocol")
    else:
        protocol = None
    rows_by_url: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    stats = {
        "links_observed": 0,
        "links_retained": 0,
        "links_redacted": 0,
        "links_unallowlisted": 0,
        "links_over_bound": 0,
    }
    for raw_url, hint, evidence in metadata_links:
        stats["links_observed"] += 1
        safe_url, redaction_reason = _safe_metadata_url(raw_url, base_url=str(canonical_raw or ""))
        if safe_url is None:
            stats["links_redacted"] += 1
            continue
        host = (urlsplit(safe_url).hostname or "").casefold().rstrip(".")
        kind = classify_distribution(safe_url, protocol_hint=str(protocol or hint or ""))
        counts[kind] += 1
        if host not in official_hosts:
            stats["links_unallowlisted"] += 1
            continue
        prior = rows_by_url.get(safe_url)
        candidate = _distribution_row(
            source_identity=source_identity,
            url=safe_url,
            kind=kind,
            source=source,
            evidence=evidence,
            protocol_hint=str(protocol or hint or "") or None,
            host_allowlisted=True,
            redaction_reason=redaction_reason,
        )
        if prior is None or _distribution_rank(kind) > _distribution_rank(str(prior["kind"])):
            rows_by_url[safe_url] = candidate
    if len(rows_by_url) > MAX_METADATA_LINKS_PER_RECORD:
        stats["links_over_bound"] = len(rows_by_url) - MAX_METADATA_LINKS_PER_RECORD
        retained = sorted(
            rows_by_url.values(),
            key=lambda item: (-_distribution_rank(str(item["kind"])), item["url"]),
        )[:MAX_METADATA_LINKS_PER_RECORD]
    else:
        retained = sorted(
            rows_by_url.values(),
            key=lambda item: (-_distribution_rank(str(item["kind"])), item["url"]),
        )
    stats["links_retained"] = len(retained)
    return retained, counts, stats


def _distribution_rank(kind: str) -> int:
    return {
        "service_query": 60,
        "data_download": 55,
        "map_portrayal": 50,
        "metadata_record": 30,
        "documentation": 20,
        "unknown": 10,
    }.get(kind, 0)


def _ledger_row(
    record: Mapping[str, Any], ordinal: int, official_hosts: set[str]
) -> dict[str, Any]:
    catalog_record_sha256 = canonical_json_hash(record)
    candidate_url, url_redaction = _safe_metadata_url(record.get("canonical_url"))
    canonical_url = candidate_url
    if candidate_url is not None:
        candidate_host = (urlsplit(candidate_url).hostname or "").casefold().rstrip(".")
        if candidate_host not in official_hosts:
            canonical_url = None
            url_redaction = "host_not_allowlisted"
    identity = _source_identity(record, canonical_url)
    classification = classify_resource_kind(record)
    distributions: list[dict[str, Any]] = []
    distribution_counts: Counter[str] = Counter()
    link_stats = {
        "links_observed": 0,
        "links_retained": 0,
        "links_redacted": 0,
        "links_unallowlisted": 0,
        "links_over_bound": 0,
    }
    source = str(record.get("source_system_id") or "")
    if source in ICDE_SOURCES or source == PRIORITY_SEED_SOURCE:
        distributions, distribution_counts, link_stats = _record_links(
            record, source_identity=identity, official_hosts=official_hosts
        )
    if source in ICDE_SOURCES:
        distribution_discovery_status = "registry_links_scanned"
    elif source == PRIORITY_SEED_SOURCE:
        distribution_discovery_status = "seed_descriptor_retained_unresolved"
    else:
        distribution_discovery_status = "out_of_scope_unresolved"
    row = {
        "record_ordinal": ordinal,
        "source_identity": identity,
        "source_identity_key": "source_identity",
        "catalog_record_sha256": catalog_record_sha256,
        "source_system_id": str(record.get("source_system_id") or "unknown-source"),
        "source_scope": _source_scope(source),
        "external_id": _clean_text(record.get("external_id"), limit=512),
        "canonical_url": canonical_url,
        "canonical_url_redaction": url_redaction,
        "title_untrusted": _clean_text(record.get("title_untrusted"), limit=512),
        **classification,
        "review_status": "review_required",
        "access_status": "unvalidated",
        "distribution_discovery_status": distribution_discovery_status,
        "distribution_discovery_review_required": True,
        "distributions": distributions,
        "distribution_counts": dict(sorted(distribution_counts.items())),
        "link_summary": link_stats,
        "semantic_status": "unknown",
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
    }
    return row


def _sort_records(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    def key(record: Mapping[str, Any]) -> tuple[Any, ...]:
        source = str(record.get("source_system_id") or "")
        ordinal = record.get("catalog_ordinal")
        ordinal_value = (
            ordinal if isinstance(ordinal, int) and not isinstance(ordinal, bool) else 10**12
        )
        return (
            SOURCE_ORDER.get(source, 99),
            ordinal_value,
            str(record.get("external_id") or ""),
            str(record.get("canonical_url") or ""),
        )

    return [dict(record) for record in sorted(records, key=key)]


def _endpoint_plan(ledger: Sequence[Mapping[str, Any]], limit: int) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for row in ledger:
        for distribution in row.get("distributions", []):
            if not isinstance(distribution, Mapping):
                continue
            endpoint_key = distribution.get("live_endpoint_key")
            if not isinstance(endpoint_key, str):
                continue
            unique.setdefault(
                endpoint_key,
                {
                    "endpoint_key": endpoint_key,
                    "url": distribution.get("url"),
                    "kind": distribution.get("kind"),
                    "host": distribution.get("host"),
                    "source_identity": distribution.get("source_identity"),
                    "protocol_hint_untrusted": distribution.get("protocol_hint_untrusted"),
                },
            )
    ordered = sorted(
        unique.values(),
        key=lambda item: (str(item.get("host")), str(item.get("url")), str(item.get("kind"))),
    )
    for index, item in enumerate(ordered):
        item["selection_status"] = "selected" if index < limit else "not_selected_due_to_live_limit"
    return ordered


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _is_iso_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _timestamp_text(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value:
        return value
    raise ValueError("FETCH_OBSERVATION_TIMESTAMP_MISSING")


def _is_timed_outcome(record: Mapping[str, Any], *, receipt: bool = False) -> bool:
    required = (
        record.get("timed_validation") is True
        and isinstance(record.get("receipt_id"), str)
        and bool(record.get("receipt_id"))
        and _is_sha256(record.get("request_identity_sha256"))
        and _is_iso_timestamp(record.get("started_at"))
        and _is_iso_timestamp(record.get("ended_at"))
    )
    if not required:
        return False
    return not receipt or _is_iso_timestamp(record.get("retrieved_at"))


def _validation_window(
    receipts: Sequence[Mapping[str, Any]], errors: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    timed = [
        item
        for item in (*receipts, *errors)
        if _is_timed_outcome(item, receipt="error_code" not in item)
    ]
    started = sorted(str(item["started_at"]) for item in timed)
    ended = sorted(str(item["ended_at"]) for item in timed)
    retrieved = sorted(
        str(item["retrieved_at"]) for item in receipts if _is_timed_outcome(item, receipt=True)
    )
    return {
        "started_at": started[0] if started else None,
        "ended_at": ended[-1] if ended else None,
        "retrieved_at_min": retrieved[0] if retrieved else None,
        "retrieved_at_max": retrieved[-1] if retrieved else None,
        "timed_outcome_count": len(timed),
    }


def _request_identity_hash(request: FetchRequest) -> str:
    """Hash the effective public request, excluding host-policy bookkeeping."""

    return canonical_json_hash(
        {
            "source_system_id": request.source_system_id,
            "asset_id": request.asset_id,
            "url": str(request.url),
            "method": request.method,
            "query": list(request.query),
            "headers": dict(sorted(request.headers.items())),
            "expected_content_types": list(request.expected_content_types),
            "max_response_bytes": request.max_response_bytes,
        }
    )


def _archive_untimed_history(
    output: Path,
    receipts: Sequence[Mapping[str, Any]],
    errors: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    """Append exact historical records once; never add fields to old records."""

    archived_counts: dict[str, int] = {}
    for filename, incoming in (
        (UNTIMED_RECEIPTS_ARCHIVE_FILENAME, receipts),
        (UNTIMED_ERRORS_ARCHIVE_FILENAME, errors),
    ):
        path = output / filename
        prior = _read_jsonl_gz(path) if path.is_file() else []
        seen = {canonical_json_hash(row) for row in prior}
        combined = list(prior)
        for row in incoming:
            if _is_timed_outcome(row, receipt=filename == UNTIMED_RECEIPTS_ARCHIVE_FILENAME):
                continue
            row_hash = canonical_json_hash(row)
            if row_hash not in seen:
                combined.append(dict(row))
                seen.add(row_hash)
        _write_jsonl_gz(path, combined)
        archived_counts[filename] = len(combined)
    return archived_counts


def _refresh_endpoint_plan(
    ledger: Sequence[Mapping[str, Any]],
    historical_receipts: Sequence[Mapping[str, Any]],
    timed_outcomes: Sequence[Mapping[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    """Select only historical successful endpoints whose request identity is unchanged."""

    current = {
        str(item["endpoint_key"]): dict(item)
        for item in _endpoint_plan(ledger, MAX_LIVE_ENDPOINTS)
        if isinstance(item.get("endpoint_key"), str)
    }
    timed_request_ids = {
        (str(item.get("endpoint_key")), str(item.get("request_identity_sha256")))
        for item in timed_outcomes
        if _is_timed_outcome(item)
    }
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for prior in historical_receipts:
        if str(prior.get("status")) != "validated_metadata":
            continue
        endpoint_key = str(prior.get("endpoint_key") or "")
        endpoint = current.get(endpoint_key)
        if endpoint is None or endpoint_key in seen:
            continue
        if endpoint.get("url") != prior.get("url") or endpoint.get("kind") != prior.get("kind"):
            # A changed locator/classification is a new request identity, not a
            # reason to re-key the old evidence.
            continue
        current_request_id = _request_identity_hash(
            _request_for_endpoint(endpoint, "source-foundation-refresh")
        )
        if (endpoint_key, current_request_id) in timed_request_ids:
            continue
        endpoint["selection_status"] = "selected"
        selected.append(endpoint)
        seen.add(endpoint_key)
        if len(selected) == limit:
            break
    return selected


def _host_policy(host: str, index: int) -> HostPolicy:
    return HostPolicy(
        host_policy_id=f"source-foundation-geospatial-{index:02d}",
        allowed_schemes={"https"},
        allowed_hosts={host},
        allowed_redirect_hosts={host},
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        connect_timeout_seconds=8,
        read_timeout_seconds=30,
        max_response_bytes=MAX_RESPONSE_BYTES,
        retryable_status_codes={408, 425, 429, 500, 502, 503, 504},
        max_attempts=2,
        user_agent="cpdi-source-foundation-geospatial/1.0",
    )


def _request_for_endpoint(endpoint: Mapping[str, Any], policy_id: str) -> FetchRequest:
    url = str(endpoint["url"])
    parsed = urlsplit(url)
    query, _ = _safe_query_items(parsed.query)
    kind = str(endpoint.get("kind") or "")
    protocol = str(endpoint.get("protocol_hint_untrusted") or "").upper()
    for candidate, markers in (
        ("WFS", ("wfserver", "/wfs", "getfeature")),
        ("WMS", ("wmserver", "/wms", "getmap")),
        ("WMTS", ("wmtserver", "/wmts", "gettile")),
    ):
        if protocol not in {"WFS", "WMS", "WMTS"} and any(
            marker in url.casefold() for marker in markers
        ):
            protocol = candidate
            break
    if _arcgis_identity(url) is not None and not any(key.casefold() == "f" for key, _ in query):
        query.append(("f", "pjson"))
    elif kind in {"map_portrayal", "service_query"} and protocol in {"WMS", "WFS", "WMTS"}:
        existing = {key.casefold() for key, _ in query}
        if "service" not in existing:
            query.append(("service", protocol))
        if "request" not in existing:
            query.append(("request", "GetCapabilities"))
    base_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    fingerprint = canonical_json_hash([endpoint["endpoint_key"], base_url, query])
    return FetchRequest(
        source_system_id="icde-geospatial-audit",
        asset_id=f"source-foundation:{str(endpoint['endpoint_key'])[:32]}",
        url=base_url,
        method="GET",
        query=query,
        headers={"Accept": "application/json, application/xml, text/csv, */*"},
        host_policy_id=policy_id,
        expected_content_types=[],
        max_response_bytes=MAX_RESPONSE_BYTES,
        idempotency_key=f"source-foundation-{fingerprint}",
    )


def _safe_selected_headers(headers: Mapping[str, str]) -> dict[str, str]:
    allowed = {"content-type", "content-length", "etag", "last-modified", "retry-after"}
    return {
        str(key).lower(): _clean_text(value, limit=256) or ""
        for key, value in headers.items()
        if str(key).lower() in allowed
    }


def _safe_redirects(value: object) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return result
    for item in value:
        if isinstance(item, Mapping):
            url, _ = _safe_metadata_url(item.get("url"))
            location, _ = (
                _safe_metadata_url(item.get("location")) if item.get("location") else (None, None)
            )
            result.append(
                {"status_code": item.get("status_code"), "url": url, "location": location}
            )
    return result


def _local_name(tag: object) -> str:
    text = str(tag)
    return text.rsplit("}", 1)[-1].casefold()


def _bounded_names(values: Iterable[object], limit: int = 100) -> list[str]:
    names = sorted(
        {_clean_text(value, limit=256) for value in values if _clean_text(value, limit=256)}
    )
    return names[:limit]


def _summarize_json(payload: object, url: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        return {
            "payload_shape": type(payload).__name__,
            "actual_capabilities_observed": False,
            "field_metadata_status": "unknown",
            "field_count": 0,
            "fields": [],
            "warning_codes": ["JSON_METADATA_OBJECT_REQUIRED"],
        }
    keys = sorted(str(key) for key in payload)
    arcgis = _arcgis_identity(url)
    if arcgis is not None or "fields" in payload or "objectIdField" in payload:
        profile = layer_profile(payload, service_url=url)
        fields = [
            {
                "name": _clean_text(field.name, limit=256),
                "field_type": _clean_text(field.field_type, limit=128),
                "nullable": field.nullable,
            }
            for field in profile.fields
        ]
        return {
            "payload_shape": "arcgis_metadata_object",
            "top_level_keys": keys[:100],
            "actual_capabilities_observed": True,
            "capabilities": list(profile.capabilities),
            "query_formats": list(profile.query_formats),
            "supports_pagination": profile.supports_pagination,
            "supports_order_by": profile.supports_order_by,
            "object_id_field": _clean_text(profile.object_id_field, limit=256),
            "geometry_type": _clean_text(profile.geometry_type, limit=128),
            "source_crs": _clean_text(profile.source_crs, limit=64),
            "crs_warning_codes": list(profile.crs_warning_codes),
            "field_metadata_status": "observed" if fields else "not_observed",
            "field_count": len(fields),
            "fields": fields,
            "warning_codes": [],
            "raw_rows_retained": False,
        }
    return {
        "payload_shape": "json_object",
        "top_level_keys": keys[:100],
        "actual_capabilities_observed": bool(
            any(
                key.casefold() in {"capabilities", "operationsmetadata", "layers", "featuretypes"}
                for key in keys
            )
        ),
        "field_metadata_status": "unknown",
        "field_count": 0,
        "fields": [],
        "warning_codes": ["JSON_CAPABILITY_PROFILE_UNSUPPORTED"],
        "raw_rows_retained": False,
    }


def _summarize_xml(payload: bytes) -> dict[str, Any]:
    try:
        root = ET.fromstring(payload)
    except (ET.ParseError, ValueError):
        return {
            "payload_shape": "xml_invalid",
            "actual_capabilities_observed": False,
            "field_metadata_status": "unknown",
            "field_count": 0,
            "fields": [],
            "warning_codes": ["XML_CAPABILITY_PARSE_FAILED"],
            "raw_rows_retained": False,
        }
    elements = list(root.iter())
    root_name = _local_name(root.tag)
    layer_names: list[str] = []
    feature_type_names: list[str] = []
    fields: list[dict[str, Any]] = []
    operations: set[str] = set()
    for element in elements:
        name = _local_name(element.tag)
        if name in {"layer", "featuretype", "coverage", "collection"}:
            child_values = {
                _local_name(child.tag): child.text.strip()
                for child in list(element)
                if child.text and child.text.strip()
            }
            if name == "featuretype" and child_values.get("name"):
                feature_type_names.append(child_values["name"])
            elif child_values.get("name"):
                layer_names.append(child_values["name"])
        if name in {
            "operation",
            "getfeature",
            "getmap",
            "getcapabilities",
            "describeFeatureType".casefold(),
        }:
            operations.add(name)
        if name == "element":
            attrs = {str(key).casefold(): str(value) for key, value in element.attrib.items()}
            if attrs.get("name"):
                fields.append(
                    {
                        "name": _clean_text(attrs["name"], limit=256),
                        "field_type": _clean_text(attrs.get("type"), limit=128),
                        "nullable": None,
                    }
                )
    return {
        "payload_shape": "xml_capabilities",
        "root_element": root_name,
        "actual_capabilities_observed": True,
        "capability_element_count": len(elements),
        "layer_names": _bounded_names(layer_names),
        "feature_type_names": _bounded_names(feature_type_names),
        "operations": sorted(operations),
        "field_metadata_status": "observed" if fields else "not_exposed_by_capabilities",
        "field_count": len(fields),
        "fields": fields[:100],
        "warning_codes": [],
        "raw_rows_retained": False,
    }


def _summarize_csv(payload: bytes) -> dict[str, Any]:
    try:
        text = payload[: 64 * 1024].decode("utf-8-sig", errors="replace")
        first_line = text.splitlines()[0] if text.splitlines() else ""
        fields = next(csv.reader([first_line])) if first_line else []
    except (csv.Error, UnicodeError):
        fields = []
    safe_fields = [
        {"name": _clean_text(value, limit=256), "field_type": None, "nullable": None}
        for value in fields[:100]
    ]
    return {
        "payload_shape": "delimited_header",
        "actual_capabilities_observed": True,
        "field_metadata_status": "observed" if safe_fields else "unknown",
        "field_count": len(safe_fields),
        "fields": safe_fields,
        "warning_codes": [],
        "raw_rows_retained": False,
    }


def _summarize_payload(payload: bytes, content_type: str | None, url: str) -> dict[str, Any]:
    media_type = (content_type or "").split(";", 1)[0].casefold()
    stripped = payload.lstrip()
    if media_type.endswith("json") or stripped.startswith((b"{", b"[")):
        try:
            return _summarize_json(json.loads(payload.decode("utf-8")), url)
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    if media_type.endswith("xml") or stripped.startswith(b"<"):
        return _summarize_xml(payload)
    if media_type in {"text/csv", "text/tab-separated-values", "text/plain"} or urlsplit(
        url
    ).path.casefold().endswith((".csv", ".tsv")):
        return _summarize_csv(payload)
    return {
        "payload_shape": "bounded_binary_or_document",
        "actual_capabilities_observed": False,
        "field_metadata_status": "unknown",
        "field_count": 0,
        "fields": [],
        "warning_codes": ["CAPABILITY_FORMAT_UNSUPPORTED"],
        "raw_rows_retained": False,
    }


def _error_detail(error: Exception) -> tuple[str, str, bool, dict[str, Any]]:
    if isinstance(error, ContractViolation):
        detail = error.to_error_detail()
        return detail.code, detail.safe_message, detail.retryable, dict(detail.details)
    if isinstance(error, ResourceLimitExceeded):
        return "RESPONSE_TOO_LARGE", "Response exceeded the two MiB audit cap.", False, {}
    if isinstance(error, RateLimited):
        return "RATE_LIMITED", "Source rate limit persisted after bounded retries.", True, {}
    if isinstance(error, RetryableOperationFailure):
        return (
            "FETCH_RETRIES_EXHAUSTED",
            "Managed source fetch failed after bounded retries.",
            True,
            {},
        )
    return type(error).__name__.upper(), "Managed source validation failed.", False, {}


def _safe_error_details(errors: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for error in errors:
        endpoint_key = error.get("endpoint_key")
        if not isinstance(endpoint_key, str):
            continue
        details = error.get("error_details")
        safe = {
            "error_code": error.get("error_code"),
            "error_details": dict(details) if isinstance(details, Mapping) else {},
            "timed_validation": _is_timed_outcome(error),
        }
        request_identity = error.get("request_identity_sha256")
        if _is_sha256(request_identity):
            safe["request_identity_sha256"] = request_identity
        deferred_until = error.get("deferred_until")
        if isinstance(deferred_until, str) and deferred_until:
            safe["deferred_until"] = deferred_until
        result[endpoint_key] = safe
    return result


def _deferred_until(code: str, details: Mapping[str, Any], ended_at: str) -> str | None:
    if code != "HTTP_RETRY_DEFERRED":
        return None
    seconds = details.get("retry_after_seconds")
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 60:
        return None
    try:
        return (datetime.fromisoformat(ended_at) + timedelta(seconds=float(seconds))).isoformat()
    except ValueError:
        return None


async def _run_live_validation(
    endpoints: Sequence[Mapping[str, Any]],
    *,
    output: Path,
    input_sha256: str,
    existing_receipts: list[dict[str, Any]],
    existing_errors: list[dict[str, Any]],
    checkpoint: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    selected = [item for item in endpoints if item.get("selection_status") == "selected"]
    completed = set(str(item) for item in checkpoint.get("completed_endpoints", []))
    receipts = list(existing_receipts)
    errors = list(existing_errors)
    receipt_keys = {str(item.get("endpoint_key")) for item in receipts}
    error_keys = {str(item.get("endpoint_key")) for item in errors}
    hosts = sorted({str(item.get("host")) for item in selected if item.get("host")})
    policies = [_host_policy(host, index) for index, host in enumerate(hosts)]
    policy_lookup = {
        host: policy.host_policy_id for host, policy in zip(hosts, policies, strict=True)
    }
    checkpoint["input_sha256"] = input_sha256
    checkpoint["selected_endpoint_keys"] = [str(item["endpoint_key"]) for item in selected]
    checkpoint["max_attempts"] = 2
    checkpoint["max_response_bytes"] = MAX_RESPONSE_BYTES
    checkpoint["safe_error_details_by_endpoint"] = _safe_error_details(errors)
    checkpoint["validation_window"] = _validation_window(receipts, errors)
    checkpoint["status"] = "partial" if selected else "not_requested"
    with tempfile.TemporaryDirectory(prefix="geospatial-spool-", dir=output) as spool_dir:
        clock = _SystemClock()
        client = ManagedHttpClient(HostPolicyRegistry(policies), Path(spool_dir), clock=clock)
        context = RunContext(
            trace_id="source-foundation-geospatial",
            pipeline_run_id=f"source-foundation-geospatial-{input_sha256[:16]}",
            package_id="P25",
            idempotency_key=f"source-foundation-geospatial-{input_sha256[:16]}",
            requested_by="release-runner",
        )
        try:
            for endpoint in selected:
                endpoint_key = str(endpoint["endpoint_key"])
                if (
                    endpoint_key in completed
                    or endpoint_key in receipt_keys
                    or endpoint_key in error_keys
                ):
                    completed.add(endpoint_key)
                    continue
                host = str(endpoint.get("host") or "")
                safe_url = str(endpoint.get("url") or "")
                request = _request_for_endpoint(endpoint, policy_lookup[host])
                request_identity_sha256 = _request_identity_hash(request)
                started_at = clock.now_utc().isoformat()
                receipt_id = "source-foundation-geospatial:" + canonical_json_hash(
                    {
                        "endpoint_key": endpoint_key,
                        "request_identity_sha256": request_identity_sha256,
                        "started_at": started_at,
                    }
                )
                base_receipt = {
                    "receipt_id": receipt_id,
                    "endpoint_key": endpoint_key,
                    "source_identity": endpoint.get("source_identity"),
                    "url": safe_url,
                    "kind": endpoint.get("kind"),
                    "method": "GET",
                    "request_identity_sha256": request_identity_sha256,
                    "started_at": started_at,
                    "ended_at": None,
                    "retrieved_at": None,
                    "timed_validation": True,
                    "attempt": "unknown",
                    "attempts_allowed": 2,
                    "managed_fetch_call_count": 1,
                    "http_attempt_count": "unknown",
                    "retry_after_honored_by_managed_client": True,
                    "raw_rows_retained": False,
                    "semantic_auto_promoted": False,
                }
                try:
                    fetched = await client.fetch(request, context)
                    try:
                        payload = fetched.local_spool_path.read_bytes()
                    finally:
                        fetched.local_spool_path.unlink(missing_ok=True)
                    summary = _summarize_payload(payload, fetched.detected_content_type, safe_url)
                    final_url, final_url_redaction = _safe_metadata_url(
                        str(fetched.observation.final_url)
                    )
                    status = (
                        "validated_metadata"
                        if summary.get("actual_capabilities_observed") is True
                        else "response_observed_unresolved"
                    )
                    ended_at = clock.now_utc().isoformat()
                    receipts.append(
                        {
                            **base_receipt,
                            "status": status,
                            "ended_at": ended_at,
                            "retrieved_at": _timestamp_text(fetched.observation.retrieved_at),
                            "http_status": fetched.observation.status_code,
                            "final_url": final_url,
                            "final_url_redaction": final_url_redaction,
                            "selected_headers": _safe_selected_headers(
                                fetched.observation.selected_headers
                            ),
                            "redirect_chain": _safe_redirects(fetched.observation.redirect_chain),
                            "response_sha256": fetched.sha256.hex_digest,
                            "response_size_bytes": fetched.size_bytes,
                            "content_type": _clean_text(fetched.detected_content_type, limit=128),
                            "classification": fetched.classification,
                            "warning_codes": fetched.warning_codes
                            + list(summary.get("warning_codes", [])),
                            "capability_evidence": summary,
                            "field_metadata_status": summary.get(
                                "field_metadata_status", "unknown"
                            ),
                            "review_required": True,
                            "semantic_status": "unknown",
                        }
                    )
                    receipt_keys.add(endpoint_key)
                except Exception as error:
                    code, message, retryable, error_details = _error_detail(error)
                    ended_at = clock.now_utc().isoformat()
                    deferred_until = _deferred_until(code, error_details, ended_at)
                    error_row = {
                        **base_receipt,
                        "status": "blocked",
                        "ended_at": ended_at,
                        "error_code": code,
                        "safe_message": message,
                        "error_details": error_details,
                        "retryable": retryable,
                    }
                    if deferred_until is not None:
                        error_row["deferred_until"] = deferred_until
                    errors.append(error_row)
                    error_keys.add(endpoint_key)
                completed.add(endpoint_key)
                checkpoint["completed_endpoints"] = sorted(completed)
                checkpoint["pending_endpoint_keys"] = sorted(
                    set(str(item["endpoint_key"]) for item in selected) - completed
                )
                checkpoint["safe_error_details_by_endpoint"] = _safe_error_details(errors)
                checkpoint["validation_window"] = _validation_window(receipts, errors)
                checkpoint["status"] = (
                    "complete" if not checkpoint["pending_endpoint_keys"] else "partial"
                )
                _write_jsonl_gz(output / RECEIPTS_FILENAME, receipts)
                _write_jsonl_gz(output / ERRORS_FILENAME, errors)
                _write_json(output / CHECKPOINT_FILENAME, checkpoint)
            checkpoint["pending_endpoint_keys"] = sorted(
                set(str(item["endpoint_key"]) for item in selected) - completed
            )
            checkpoint["status"] = (
                "complete" if not checkpoint["pending_endpoint_keys"] else "partial"
            )
            checkpoint["safe_error_details_by_endpoint"] = _safe_error_details(errors)
            checkpoint["validation_window"] = _validation_window(receipts, errors)
            _write_jsonl_gz(output / RECEIPTS_FILENAME, receipts)
            _write_jsonl_gz(output / ERRORS_FILENAME, errors)
            _write_json(output / CHECKPOINT_FILENAME, checkpoint)
        finally:
            await client.close()
    return receipts, errors, checkpoint


def _apply_validation_statuses(
    ledger: list[dict[str, Any]],
    endpoints: Sequence[Mapping[str, Any]],
    receipts: Sequence[Mapping[str, Any]],
    errors: Sequence[Mapping[str, Any]],
    live_limit: int,
    *,
    refresh_scope: bool = False,
    preserved_prior_error_keys: Sequence[str] = (),
) -> None:
    selection = {str(item["endpoint_key"]): str(item.get("selection_status")) for item in endpoints}
    outcome: dict[str, str] = {}
    preserved = set(preserved_prior_error_keys)
    for receipt in receipts:
        outcome[str(receipt.get("endpoint_key"))] = str(receipt.get("status") or "blocked")
    for error in errors:
        endpoint_key = str(error.get("endpoint_key"))
        if endpoint_key not in preserved:
            outcome[endpoint_key] = "blocked"
    for row in ledger:
        for distribution in row.get("distributions", []):
            if not isinstance(distribution, dict):
                continue
            endpoint_key = distribution.get("live_endpoint_key")
            if not isinstance(endpoint_key, str):
                continue
            if live_limit == 0 and endpoint_key not in outcome:
                distribution["live_validation_status"] = "not_requested"
            elif endpoint_key in preserved:
                distribution["live_validation_status"] = "preserved_prior_error"
            elif selection.get(endpoint_key) != "selected":
                distribution["live_validation_status"] = (
                    "not_revalidated_due_to_refresh_scope"
                    if refresh_scope
                    else "not_selected_due_to_live_limit"
                )
            else:
                distribution["live_validation_status"] = outcome.get(endpoint_key, "not_requested")
            distribution["access_status"] = (
                "validated_metadata"
                if distribution["live_validation_status"] == "validated_metadata"
                else "unvalidated"
            )


def _count_artifact(path: Path) -> int:
    if path.name.endswith(".jsonl.gz"):
        return len(_read_jsonl_gz(path))
    return 1


def _scan_output_safety(value: object) -> tuple[set[str], bool]:
    keys: set[str] = set()
    has_email = False
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            keys.add(key_text)
            child_keys, child_email = _scan_output_safety(item)
            keys.update(child_keys)
            has_email = has_email or child_email
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            child_keys, child_email = _scan_output_safety(item)
            keys.update(child_keys)
            has_email = has_email or child_email
    elif isinstance(value, str):
        has_email = _EMAIL_RE.search(value) is not None
        if _SENSITIVE_QUERY_RE.search(value):
            # Query keys can be safely present in the code's vocabulary, but
            # a retained URL/value pair is never allowed in an artifact.
            has_email = has_email or "?credential-like-query"
    return keys, bool(has_email)


def validate_artifacts(
    output: Path,
    manifest: Mapping[str, Any] | None = None,
    *,
    require_acceptance_gate: bool = True,
) -> dict[str, Any]:
    """Independently validate hashes, counts, coverage, and privacy flags."""

    output = output.resolve()
    actual_manifest = (
        dict(manifest) if manifest is not None else _read_json(output / "manifest.json")
    )
    failures: list[str] = []
    for key in (
        "version",
        "contract_version",
        "input_sha256",
        "input_records",
        "resource_ledger_filename",
        "source_identity_key",
        "artifacts",
        "counts",
        "raw_rows_retained",
        "semantic_auto_promoted",
        "timed_receipts_required",
        "live_validation_mode",
    ):
        if key not in actual_manifest:
            failures.append(f"manifest_missing:{key}")
    if actual_manifest.get("version") != VERSION:
        failures.append("manifest_version_mismatch")
    if actual_manifest.get("contract_version") != CONTRACT_VERSION:
        failures.append("manifest_contract_version_mismatch")
    if actual_manifest.get("raw_rows_retained") is not False:
        failures.append("raw_rows_retained_not_false")
    if actual_manifest.get("semantic_auto_promoted") is not False:
        failures.append("semantic_auto_promoted_not_false")
    if actual_manifest.get("timed_receipts_required") is not True:
        failures.append("timed_receipts_required_not_true")
    manifest_window = actual_manifest.get("validation_window")
    if not isinstance(manifest_window, Mapping):
        failures.append("manifest_validation_window_missing")
        manifest_window = {}
    for window_key in (
        "started_at",
        "ended_at",
        "retrieved_at_min",
        "retrieved_at_max",
        "timed_outcome_count",
    ):
        if window_key not in manifest_window:
            failures.append(f"manifest_validation_window_missing:{window_key}")
    for window_key in ("started_at", "ended_at", "retrieved_at_min", "retrieved_at_max"):
        value = manifest_window.get(window_key)
        if value is not None and not _is_iso_timestamp(value):
            failures.append(f"manifest_validation_window_timestamp_invalid:{window_key}")
    artifacts = actual_manifest.get("artifacts")
    if not isinstance(artifacts, Mapping):
        failures.append("artifacts_not_object")
        artifacts = {}
    for filename, claim in artifacts.items():
        if (
            not isinstance(filename, str)
            or Path(filename).name != filename
            or ".." in Path(filename).parts
        ):
            failures.append(f"artifact_filename_unsafe:{filename}")
            continue
        path = output / filename
        if not path.is_file():
            failures.append(f"artifact_missing:{filename}")
            continue
        if not isinstance(claim, Mapping):
            failures.append(f"artifact_claim_not_object:{filename}")
            continue
        if claim.get("sha256") != _sha256_file(path):
            failures.append(f"artifact_hash_mismatch:{filename}")
        if claim.get("records") != _count_artifact(path):
            failures.append(f"artifact_record_count_mismatch:{filename}")
    ledger_name = str(actual_manifest.get("resource_ledger_filename") or "")
    ledger_path = output / ledger_name
    ledger: list[dict[str, Any]] = []
    if ledger_path.is_file():
        try:
            ledger = _read_jsonl_gz(ledger_path)
        except (OSError, ValueError, json.JSONDecodeError):
            failures.append("resource_ledger_unreadable")
    else:
        failures.append("resource_ledger_missing")
    receipt_rows: list[dict[str, Any]] = []
    receipt_path = output / RECEIPTS_FILENAME
    if receipt_path.is_file():
        try:
            receipt_rows = _read_jsonl_gz(receipt_path)
        except (OSError, ValueError, json.JSONDecodeError):
            failures.append("validation_receipts_unreadable")
    for receipt in receipt_rows:
        if not _is_timed_outcome(receipt, receipt=True):
            failures.append("active_receipt_not_timed")
        if receipt.get("attempt") != "unknown":
            failures.append("active_receipt_http_attempt_not_unknown")
        if receipt.get("http_attempt_count") != "unknown":
            failures.append("active_receipt_http_attempt_count_not_unknown")
        if receipt.get("managed_fetch_call_count") != 1:
            failures.append("active_receipt_managed_call_count_invalid")
        _, receipt_has_email = _scan_output_safety(receipt)
        if receipt_has_email:
            failures.append("validation_receipt_sensitive_content")

    archived_receipt_rows: list[dict[str, Any]] = []
    archived_error_rows: list[dict[str, Any]] = []
    for filename in (UNTIMED_RECEIPTS_ARCHIVE_FILENAME, UNTIMED_ERRORS_ARCHIVE_FILENAME):
        archive_path = output / filename
        if not archive_path.is_file():
            continue
        try:
            archive_rows = _read_jsonl_gz(archive_path)
        except (OSError, ValueError, json.JSONDecodeError):
            failures.append(f"{filename}:unreadable")
            continue
        if filename == UNTIMED_RECEIPTS_ARCHIVE_FILENAME:
            archived_receipt_rows = archive_rows
        else:
            archived_error_rows = archive_rows
        for archived in archive_rows:
            if archived.get("timed_validation") is True:
                failures.append(f"{filename}:timed_record_in_archive")
            _, archived_has_email = _scan_output_safety(archived)
            if archived_has_email:
                failures.append(f"{filename}:sensitive_content")

    error_rows: list[dict[str, Any]] = []
    error_path = output / ERRORS_FILENAME
    if error_path.is_file():
        try:
            error_rows = _read_jsonl_gz(error_path)
        except (OSError, ValueError, json.JSONDecodeError):
            failures.append("validation_errors_unreadable")
    for error in error_rows:
        details = error.get("error_details")
        if not isinstance(details, Mapping):
            failures.append("validation_error_details_not_object")
            continue
        if error.get("timed_validation") is True:
            if not _is_timed_outcome(error):
                failures.append("active_error_not_timed")
            if error.get("attempt") != "unknown":
                failures.append("active_error_http_attempt_not_unknown")
            if error.get("http_attempt_count") != "unknown":
                failures.append("active_error_http_attempt_count_not_unknown")
            if error.get("managed_fetch_call_count") != 1:
                failures.append("active_error_managed_call_count_invalid")
        _, error_has_email = _scan_output_safety(error)
        if error_has_email:
            failures.append("validation_error_sensitive_content")
        if error.get("error_code") == "HTTP_RETRY_DEFERRED":
            if set(details) != {"status_code", "attempt", "retry_after_seconds"}:
                failures.append("retry_deferral_details_invalid")
            elif (
                not isinstance(details.get("status_code"), int)
                or not isinstance(details.get("attempt"), int)
                or not isinstance(details.get("retry_after_seconds"), (int, float))
                or float(details["retry_after_seconds"]) <= 60
            ):
                failures.append("retry_deferral_details_unsafe")
            if _is_timed_outcome(error) and not _is_iso_timestamp(error.get("deferred_until")):
                failures.append("retry_deferral_deferred_until_missing")
    checkpoint_path = output / CHECKPOINT_FILENAME
    if checkpoint_path.is_file():
        try:
            checkpoint_value = _read_json(checkpoint_path)
            if checkpoint_value.get("safe_error_details_by_endpoint", {}) != _safe_error_details(
                error_rows
            ):
                failures.append("checkpoint_error_details_mismatch")
            if checkpoint_value.get("validation_window") != manifest_window:
                failures.append("checkpoint_validation_window_mismatch")
        except (OSError, ValueError, json.JSONDecodeError):
            failures.append("checkpoint_unreadable")
    identities: set[str] = set()
    distribution_counts: Counter[str] = Counter()
    by_source: Counter[str] = Counter()
    by_scope: Counter[str] = Counter()
    for row in ledger:
        identity = row.get("source_identity")
        if not isinstance(identity, str) or not identity:
            failures.append("resource_identity_missing")
        elif identity in identities:
            failures.append(f"resource_identity_duplicate:{identity}")
        else:
            identities.add(identity)
        catalog_hash = row.get("catalog_record_sha256")
        if not isinstance(catalog_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", catalog_hash):
            failures.append(f"catalog_record_hash_invalid:{identity}")
        if row.get("source_identity_key") != "source_identity":
            failures.append(f"source_identity_key_invalid:{identity}")
        if row.get("distribution_discovery_review_required") is not True:
            failures.append(f"distribution_discovery_review_missing:{identity}")
        source_scope = str(row.get("source_scope") or "")
        by_scope[source_scope] += 1
        if source_scope != _source_scope(str(row.get("source_system_id") or "")):
            failures.append(f"source_scope_invalid:{identity}")
        if row.get("raw_rows_retained") is not False or row.get("raw_pii_retained") is not False:
            failures.append(f"ledger_privacy_flag:{identity}")
        if (
            row.get("semantic_auto_promoted") is not False
            or row.get("semantic_status") != "unknown"
        ):
            failures.append(f"ledger_semantic_flag:{identity}")
        keys, has_email = _scan_output_safety(row)
        forbidden = keys & _FORBIDDEN_OUTPUT_KEYS
        if forbidden:
            failures.append(f"ledger_forbidden_keys:{sorted(forbidden)}")
        if has_email:
            failures.append(f"ledger_email_or_sensitive_query:{identity}")
        by_source[str(row.get("source_system_id"))] += 1
        for distribution in row.get("distributions", []):
            if not isinstance(distribution, Mapping):
                failures.append(f"distribution_not_object:{identity}")
                continue
            kind = str(distribution.get("kind"))
            distribution_counts[kind] += 1
            if kind not in CAPABILITY_KINDS:
                failures.append(f"distribution_kind_invalid:{kind}")
            if distribution.get("raw_rows_retained") is not False:
                failures.append(f"distribution_raw_rows:{identity}")
            if distribution.get("semantic_auto_promoted") is not False:
                failures.append(f"distribution_semantic_promotion:{identity}")
            if distribution.get("live_validation_status") not in VALIDATION_STATUSES:
                failures.append(f"distribution_validation_status:{identity}")
    counts = actual_manifest.get("counts")
    if isinstance(counts, Mapping):
        if counts.get("resource_ledger_records") != len(ledger):
            failures.append("manifest_ledger_count_mismatch")
        if counts.get("by_source") != dict(sorted(by_source.items())):
            failures.append("manifest_source_count_mismatch")
        expected_icde_total = by_source.get("icde-geonetwork", 0) + by_source.get(
            "icde-geoservices", 0
        )
        if counts.get("icde_total_records") != expected_icde_total:
            failures.append("manifest_icde_total_mismatch")
        if counts.get("priority_public_source_seed_records") != by_source.get(
            PRIORITY_SEED_SOURCE, 0
        ):
            failures.append("manifest_priority_seed_count_mismatch")
        expected_by_scope = {
            "icde": expected_icde_total,
            "priority_public_source_seed": by_source.get(PRIORITY_SEED_SOURCE, 0),
            "out_of_scope": len(ledger)
            - expected_icde_total
            - by_source.get(PRIORITY_SEED_SOURCE, 0),
        }
        if counts.get("by_scope") != expected_by_scope:
            failures.append("manifest_scope_count_mismatch")
        if counts.get("live_errors") != len(error_rows):
            failures.append("manifest_live_error_count_mismatch")
        if counts.get("live_receipts_timed") != len(receipt_rows):
            failures.append("manifest_timed_receipt_count_mismatch")
        if counts.get("live_untimed_receipts_active") != sum(
            1 for row in receipt_rows if not _is_timed_outcome(row, receipt=True)
        ):
            failures.append("manifest_active_untimed_receipt_count_mismatch")
        if counts.get("live_http_attempts") != "unknown":
            failures.append("manifest_http_attempts_not_unknown")
        live_attempts = counts.get("live_attempts")
        if (
            not isinstance(live_attempts, Mapping)
            or live_attempts.get("http_attempts") != "unknown"
        ):
            failures.append("manifest_live_attempts_http_count_not_unknown")
        expected_unique_endpoints = {
            str(row.get("endpoint_key"))
            for row in (*receipt_rows, *error_rows, *archived_receipt_rows, *archived_error_rows)
            if isinstance(row.get("endpoint_key"), str)
        }
        if counts.get("live_unique_endpoints") != len(expected_unique_endpoints):
            failures.append("manifest_unique_endpoint_count_mismatch")
        expected_timed_outcomes = len(receipt_rows) + sum(
            1 for row in error_rows if _is_timed_outcome(row)
        )
        if manifest_window.get("timed_outcome_count") != expected_timed_outcomes:
            failures.append("manifest_validation_window_count_mismatch")
        if expected_timed_outcomes and (
            manifest_window.get("started_at") is None or manifest_window.get("ended_at") is None
        ):
            failures.append("manifest_validation_window_bounds_missing")
    if require_acceptance_gate:
        gate = actual_manifest.get("acceptance_gate")
        gate_path = output / ACCEPTANCE_FILENAME
        if not isinstance(gate, Mapping) or gate.get("status") != "pass":
            failures.append("acceptance_gate_not_pass")
        if not gate_path.is_file():
            failures.append("acceptance_gate_file_missing")
    return {
        "status": "pass" if not failures else "fail",
        "checks": {
            "artifacts_verified": not any(item.startswith("artifact_") for item in failures),
            "ledger_records_verified": not any(
                item.startswith(("resource_", "ledger_", "distribution_")) for item in failures
            ),
            "coverage_counts_verified": not any(
                item.endswith("count_mismatch") or item.endswith("total_mismatch")
                for item in failures
            ),
            "privacy_flags_verified": not any(
                "privacy" in item or "email" in item or "forbidden" in item for item in failures
            ),
            "semantic_promotion_blocked": actual_manifest.get("semantic_auto_promoted") is False,
        },
        "failures": failures,
        "resource_ledger_filename": actual_manifest.get("resource_ledger_filename"),
        "source_identity_key": actual_manifest.get("source_identity_key"),
        "raw_rows_retained": False,
        "semantic_auto_promoted": False,
    }


def _report(manifest: Mapping[str, Any]) -> str:
    counts = manifest["counts"]
    lines = [
        "# Geospatial source-foundation audit",
        "",
        f"Contract version: `{manifest['contract_version']}`",
        "",
        "## Coverage",
        "",
        f"- Input registry records (all retained scopes): {counts['input_records']}",
        f"- ICDE source records (GeoNetwork + geoservices): {counts['icde_total_records']}",
        f"- ICDE GeoNetwork records: {counts['icde_geonetwork_records']}",
        f"- ICDE geoservice records: {counts['icde_geoservice_records']}",
        f"- Priority public-source seed records (outside ICDE total): "
        f"{counts['priority_public_source_seed_records']}",
        f"- Other out-of-scope discovery records retained as unresolved: "
        f"{counts['other_out_of_scope_records']}",
        f"- Resource ledger records: {counts['resource_ledger_records']}",
        "",
        "## Access-shape classification",
        "",
    ]
    for kind, count in sorted(counts["distribution_counts"].items()):
        lines.append(f"- {kind}: {count}")
    lines.extend(
        [
            "",
            "## Live validation",
            "",
            f"- Timed refresh endpoint scope: {counts['live_endpoints_selected']}",
            f"- Unique endpoint outcomes retained: {counts['live_unique_endpoints']}",
            f"- Timed capability receipts: {counts['live_validated_metadata']}",
            f"- Unresolved responses: {counts['live_unresolved_responses']}",
            f"- Preserved prior errors: {counts['live_preserved_errors']}",
            f"- Timed errors: {counts['live_timed_errors']}",
            f"- Managed fetch calls: {counts['live_managed_fetch_calls']}",
            "- Intermediate HTTP attempt count: unknown (P07 retry attempts are internal).",
            f"- Timed validation window: {manifest['validation_window']['started_at']}"
            f" to {manifest['validation_window']['ended_at']}",
            f"- Observed response timestamp range: "
            f"{manifest['validation_window']['retrieved_at_min']}"
            f" to {manifest['validation_window']['retrieved_at_max']}",
            "- Default state is unvalidated; no HEAD-only result is called data access.",
            "- ArcGIS metadata uses layer_profile; OGC responses use capabilities/XML metadata.",
            "",
            "## Review boundaries",
            "",
            "- Titles, descriptions, protocols, fields, resource kinds, and links remain "
            "untrusted.",
            "- Priority seeds stay unresolved descriptors and are outside the ICDE total.",
            "- Services, layers, metadata records, and datasets stay separate; no "
            "service=dataset relation.",
            "- Bounding boxes and geometry metadata are not statistical granularity or "
            "geography joins.",
            "- No rows, feature payloads, raw literals, credentials, or automatic promotion "
            "are retained.",
            "",
            "## Artifacts",
            "",
            f"- Resource ledger: `{manifest['resource_ledger_filename']}`",
            f"- Source identity key: `{manifest['source_identity_key']}`",
            f"- Untimed receipt archive: `{UNTIMED_RECEIPTS_ARCHIVE_FILENAME}`",
            f"- Untimed error archive: `{UNTIMED_ERRORS_ARCHIVE_FILENAME}`",
            f"- Acceptance gate: `{ACCEPTANCE_FILENAME}`",
            "",
        ]
    )
    return "\n".join(lines)


def build(
    data: Path,
    output: Path,
    *,
    live_limit: int = 0,
    allow_hosts: Sequence[str] = (),
    refresh_untimed: bool = False,
) -> dict[str, Any]:
    """Build or resume the metadata-only source-foundation audit."""

    if not 0 <= live_limit <= MAX_LIVE_ENDPOINTS:
        raise ValueError(f"LIVE_LIMIT_MUST_BE_BETWEEN_0_AND_{MAX_LIVE_ENDPOINTS}")
    if refresh_untimed and live_limit == 0:
        raise ValueError("REFRESH_UNTIMED_REQUIRES_LIVE_LIMIT")
    registry_path = _resolve_registry_path(data)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    input_sha256 = _sha256_file(registry_path)
    source_records = _sort_records(_read_input_records(registry_path))
    official_hosts = set(DEFAULT_OFFICIAL_HOSTS) | {
        host.casefold().rstrip(".") for host in allow_hosts if host.strip()
    }
    ledger = [
        _ledger_row(record, ordinal, official_hosts)
        for ordinal, record in enumerate(source_records, start=1)
    ]
    checkpoint_path = output / CHECKPOINT_FILENAME
    previous_checkpoint: dict[str, Any] = {}
    if checkpoint_path.is_file():
        try:
            candidate = _read_json(checkpoint_path)
            if (
                candidate.get("input_sha256") == input_sha256
                and candidate.get("version") == VERSION
            ):
                previous_checkpoint = candidate
        except (OSError, ValueError, json.JSONDecodeError):
            previous_checkpoint = {}
    receipts_path = output / RECEIPTS_FILENAME
    errors_path = output / ERRORS_FILENAME
    active_receipts = _read_jsonl_gz(receipts_path) if receipts_path.is_file() else []
    active_errors = _read_jsonl_gz(errors_path) if errors_path.is_file() else []
    timed_receipts = [row for row in active_receipts if _is_timed_outcome(row, receipt=True)]
    untimed_receipts = [row for row in active_receipts if not _is_timed_outcome(row, receipt=True)]
    untimed_errors = [row for row in active_errors if not _is_timed_outcome(row)]
    archive_receipt_path = output / UNTIMED_RECEIPTS_ARCHIVE_FILENAME
    archive_error_path = output / UNTIMED_ERRORS_ARCHIVE_FILENAME
    if refresh_untimed:
        _archive_untimed_history(output, untimed_receipts, untimed_errors)
    archived_receipts = (
        _read_jsonl_gz(archive_receipt_path) if archive_receipt_path.is_file() else []
    )
    archived_errors = _read_jsonl_gz(archive_error_path) if archive_error_path.is_file() else []
    if refresh_untimed:
        historical_receipts = archived_receipts
        existing_receipts = list(timed_receipts)
        existing_errors = list(active_errors)
        endpoints = _refresh_endpoint_plan(
            ledger,
            historical_receipts,
            [
                *existing_receipts,
                *[row for row in existing_errors if _is_timed_outcome(row)],
            ],
            live_limit,
        )
    else:
        existing_receipts = list(active_receipts)
        existing_errors = list(active_errors)
        all_endpoints = _endpoint_plan(ledger, MAX_LIVE_ENDPOINTS)
        timed_keys = {
            str(item.get("endpoint_key"))
            for item in (*timed_receipts, *[row for row in active_errors if _is_timed_outcome(row)])
        }
        if live_limit > 0 and timed_keys:
            # Once an endpoint has a timed outcome, an ordinary resume only
            # replays its persisted state; it never expands into new endpoints.
            endpoints = [item for item in all_endpoints if item["endpoint_key"] in timed_keys]
            for item in endpoints:
                item["selection_status"] = "selected"
        else:
            endpoints = _endpoint_plan(ledger, live_limit)
    preserved_prior_error_keys = tuple(
        str(row.get("endpoint_key")) for row in existing_errors if not _is_timed_outcome(row)
    )
    validation_window = _validation_window(existing_receipts, existing_errors)
    checkpoint = {
        "version": VERSION,
        "contract_version": CONTRACT_VERSION,
        "input_sha256": input_sha256,
        "source_identity_key": "source_identity",
        "resource_ledger_filename": RESOURCE_LEDGER_FILENAME,
        "live_limit": live_limit,
        "max_unique_endpoints": MAX_LIVE_ENDPOINTS,
        "refresh_untimed": refresh_untimed,
        "timed_receipts_required": True,
        "completed_endpoints": (
            [] if refresh_untimed else previous_checkpoint.get("completed_endpoints", [])
        ),
        "selected_endpoint_keys": [str(item["endpoint_key"]) for item in endpoints],
        "pending_endpoint_keys": [],
        "safe_error_details_by_endpoint": _safe_error_details(existing_errors),
        "validation_window": validation_window,
        "status": previous_checkpoint.get("status", "not_requested"),
        "preserved_prior_error_endpoint_keys": sorted(set(preserved_prior_error_keys)),
        "raw_rows_retained": False,
        "semantic_auto_promoted": False,
    }
    existing_keys = {
        str(item.get("endpoint_key")) for item in (*existing_receipts, *existing_errors)
    }
    checkpoint["completed_endpoints"] = sorted(
        set(str(item) for item in checkpoint.get("completed_endpoints", [])) | existing_keys
    )
    if live_limit > 0 and endpoints:
        existing_receipts, existing_errors, checkpoint = asyncio.run(
            _run_live_validation(
                endpoints,
                output=output,
                input_sha256=input_sha256,
                existing_receipts=existing_receipts,
                existing_errors=existing_errors,
                checkpoint=checkpoint,
            )
        )
        _write_jsonl_gz(output / RECEIPTS_FILENAME, existing_receipts)
        _write_jsonl_gz(output / ERRORS_FILENAME, existing_errors)
        _write_json(output / CHECKPOINT_FILENAME, checkpoint)
    else:
        _write_jsonl_gz(output / RECEIPTS_FILENAME, existing_receipts)
        _write_jsonl_gz(output / ERRORS_FILENAME, existing_errors)
        checkpoint["status"] = (
            "complete" if existing_receipts or existing_errors else "not_requested"
        )
        checkpoint["pending_endpoint_keys"] = []
        checkpoint["safe_error_details_by_endpoint"] = _safe_error_details(existing_errors)
        checkpoint["validation_window"] = _validation_window(existing_receipts, existing_errors)
        _write_json(output / CHECKPOINT_FILENAME, checkpoint)
    _apply_validation_statuses(
        ledger,
        endpoints,
        existing_receipts,
        existing_errors,
        live_limit,
        refresh_scope=refresh_untimed,
        preserved_prior_error_keys=preserved_prior_error_keys,
    )
    ledger_artifact = _write_jsonl_gz(output / RESOURCE_LEDGER_FILENAME, ledger)
    receipt_artifact = {"sha256": _sha256_file(receipts_path), "records": len(existing_receipts)}
    error_artifact = {"sha256": _sha256_file(errors_path), "records": len(existing_errors)}
    checkpoint_artifact = {"sha256": _sha256_file(checkpoint_path), "records": 1}
    archive_artifacts: dict[str, dict[str, Any]] = {}
    if archive_receipt_path.is_file():
        archive_artifacts[UNTIMED_RECEIPTS_ARCHIVE_FILENAME] = {
            "sha256": _sha256_file(archive_receipt_path),
            "records": len(archived_receipts),
        }
    if archive_error_path.is_file():
        archive_artifacts[UNTIMED_ERRORS_ARCHIVE_FILENAME] = {
            "sha256": _sha256_file(archive_error_path),
            "records": len(archived_errors),
        }
    by_source = Counter(str(row["source_system_id"]) for row in ledger)
    distribution_counts: Counter[str] = Counter()
    for row in ledger:
        distribution_counts.update(
            str(item["kind"]) for item in row.get("distributions", []) if isinstance(item, Mapping)
        )
    live_statuses = Counter(
        str(item.get("status")) for item in (*existing_receipts, *existing_errors)
    )
    timed_active_outcomes = [
        item
        for item in (*existing_receipts, *existing_errors)
        if _is_timed_outcome(item, receipt="receipt_id" in item and "error_code" not in item)
    ]
    live_endpoint_keys = {
        str(item.get("endpoint_key"))
        for item in (*existing_receipts, *existing_errors, *archived_receipts, *archived_errors)
        if isinstance(item.get("endpoint_key"), str)
    }
    managed_fetch_calls = sum(
        1 for item in timed_active_outcomes if item.get("managed_fetch_call_count") == 1
    )
    preserved_error_count = sum(1 for item in existing_errors if not _is_timed_outcome(item))
    timed_error_count = sum(1 for item in existing_errors if _is_timed_outcome(item))
    active_timed_receipt_count = sum(
        1 for item in existing_receipts if _is_timed_outcome(item, receipt=True)
    )
    refresh_scope_count = (
        len(
            {
                str(item.get("endpoint_key"))
                for item in archived_receipts
                if str(item.get("status")) == "validated_metadata"
                and isinstance(item.get("endpoint_key"), str)
            }
        )
        if refresh_untimed
        else sum(1 for item in endpoints if item.get("selection_status") == "selected")
    )
    counts: dict[str, Any] = {
        "input_records": len(source_records),
        "resource_ledger_records": len(ledger),
        "icde_geonetwork_records": by_source.get("icde-geonetwork", 0),
        "icde_geoservice_records": by_source.get("icde-geoservices", 0),
        "out_of_scope_records": len(ledger)
        - sum(by_source.get(source, 0) for source in ICDE_SOURCES),
        "by_source": dict(sorted(by_source.items())),
        "distribution_counts": dict(sorted(distribution_counts.items())),
        "distribution_discovery_status_counts": dict(
            Counter(str(row["distribution_discovery_status"]) for row in ledger)
        ),
        "links_observed": sum(int(row["link_summary"]["links_observed"]) for row in ledger),
        "links_retained": sum(int(row["link_summary"]["links_retained"]) for row in ledger),
        "links_redacted": sum(int(row["link_summary"]["links_redacted"]) for row in ledger),
        "links_unallowlisted": sum(
            int(row["link_summary"]["links_unallowlisted"]) for row in ledger
        ),
        "live_endpoints_selected": refresh_scope_count,
        "live_unique_endpoints": len(live_endpoint_keys),
        "live_attempts": {
            "managed_fetch_calls": managed_fetch_calls,
            "http_attempts": "unknown",
        },
        "live_managed_fetch_calls": managed_fetch_calls,
        "live_http_attempts": "unknown",
        "live_receipts_timed": active_timed_receipt_count,
        "live_untimed_receipts_active": len(existing_receipts) - active_timed_receipt_count,
        "live_untimed_receipts_archived": len(archived_receipts),
        "live_validated_metadata": live_statuses.get("validated_metadata", 0),
        "live_unresolved_responses": live_statuses.get("response_observed_unresolved", 0),
        "live_errors": len(existing_errors),
        "live_preserved_errors": preserved_error_count,
        "live_timed_errors": timed_error_count,
    }
    icde_total_records = sum(by_source.get(source, 0) for source in ICDE_SOURCES)
    priority_seed_records = by_source.get(PRIORITY_SEED_SOURCE, 0)
    other_out_of_scope_records = len(ledger) - icde_total_records - priority_seed_records
    counts.update(
        {
            "icde_total_records": icde_total_records,
            "priority_public_source_seed_records": priority_seed_records,
            "other_out_of_scope_records": other_out_of_scope_records,
            "by_scope": {
                "icde": icde_total_records,
                "priority_public_source_seed": priority_seed_records,
                "out_of_scope": other_out_of_scope_records,
            },
        }
    )
    manifest: dict[str, Any] = {
        "version": VERSION,
        "contract_version": CONTRACT_VERSION,
        "input_records": [
            {"path": str(registry_path), "sha256": input_sha256, "records": len(source_records)}
        ],
        "input_sha256": input_sha256,
        "resource_ledger_filename": RESOURCE_LEDGER_FILENAME,
        "source_identity_key": "source_identity",
        "live_validation_mode": "timed_refresh" if refresh_untimed else "bounded_live_or_offline",
        "timed_receipts_required": True,
        "refresh_untimed": refresh_untimed,
        "validation_window": _validation_window(existing_receipts, existing_errors),
        "untimed_archive": {
            "receipt_filename": UNTIMED_RECEIPTS_ARCHIVE_FILENAME,
            "error_filename": UNTIMED_ERRORS_ARCHIVE_FILENAME,
            "receipt_records": len(archived_receipts),
            "error_records": len(archived_errors),
            "timestamps_invented": False,
            "historical_http_attempt_count": "unknown",
            "historical_request_identity": "preserved_as_recorded; missing remains unknown",
        },
        "official_host_allowlist": sorted(official_hosts),
        "artifacts": {
            RESOURCE_LEDGER_FILENAME: ledger_artifact,
            RECEIPTS_FILENAME: receipt_artifact,
            ERRORS_FILENAME: error_artifact,
            CHECKPOINT_FILENAME: checkpoint_artifact,
            **archive_artifacts,
        },
        "counts": counts,
        "raw_rows_retained": False,
        "semantic_auto_promoted": False,
        "invariants": {
            "metadata_only": True,
            "raw_rows_retained": False,
            "raw_pii_retained": False,
            "semantic_auto_promoted": False,
            "joins_review_gated": True,
            "services_are_not_datasets": True,
            "bounding_boxes_are_not_statistical_granularity": True,
            "priority_seed_scope_retained": True,
            "priority_seeds_are_not_icde_records": True,
            "live_limit_max": MAX_LIVE_ENDPOINTS,
            "max_response_bytes": MAX_RESPONSE_BYTES,
            "max_attempts": 2,
            "max_concurrency_per_host": 1,
            "http_attempt_count_instrumented": False,
            "untimed_history_preserved": True,
        },
    }
    report_path = output / REPORT_FILENAME
    report_path.write_text(_report(manifest), encoding="utf-8")
    manifest["artifacts"][REPORT_FILENAME] = {"sha256": _sha256_file(report_path), "records": 1}
    # Validate the producer artifacts before writing the final acceptance gate.
    primary_gate = validate_artifacts(
        output,
        {**manifest, "acceptance_gate": {"status": "pass"}},
        require_acceptance_gate=False,
    )
    gate = {
        "version": VERSION,
        "contract_version": CONTRACT_VERSION,
        "status": primary_gate["status"],
        "checks": primary_gate["checks"],
        "failures": primary_gate["failures"],
        "validated_artifacts": dict(manifest["artifacts"]),
        "resource_ledger_filename": RESOURCE_LEDGER_FILENAME,
        "source_identity_key": "source_identity",
        "raw_rows_retained": False,
        "semantic_auto_promoted": False,
    }
    _write_json(output / ACCEPTANCE_FILENAME, gate)
    manifest["artifacts"][ACCEPTANCE_FILENAME] = {
        "sha256": _sha256_file(output / ACCEPTANCE_FILENAME),
        "records": 1,
    }
    manifest["acceptance_gate"] = gate
    manifest_path = output / "manifest.json"
    _write_json(manifest_path, manifest)
    final_gate = validate_artifacts(output, manifest)
    if final_gate["status"] != "pass":
        gate = {
            **gate,
            "status": "fail",
            "failures": final_gate["failures"],
            "checks": final_gate["checks"],
        }
        _write_json(output / ACCEPTANCE_FILENAME, gate)
        manifest["acceptance_gate"] = gate
        manifest["artifacts"][ACCEPTANCE_FILENAME] = {
            "sha256": _sha256_file(output / ACCEPTANCE_FILENAME),
            "records": 1,
        }
        _write_json(manifest_path, manifest)
        raise ValueError(
            "GEOSPATIAL_ACCEPTANCE_GATE_FAILED:" + ",".join(final_gate["failures"][:8])
        )
    return _read_json(manifest_path)


def _parser() -> argparse.ArgumentParser:
    root = Path(__file__).resolve().parents[2]
    default_data = (
        root / "releases" / "native_stack_r1" / "data" / "external-metadata-registry.jsonl.gz"
    )
    default_output = (
        root / "releases" / "native_stack_r1" / "data" / "source-foundation" / "geospatial"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=default_data)
    parser.add_argument("--output", type=Path, default=default_output)
    parser.add_argument("--live-limit", type=int, default=0)
    parser.add_argument(
        "--refresh-untimed",
        action="store_true",
        help="Revalidate only previously successful untimed endpoints; never add new endpoints.",
    )
    parser.add_argument(
        "--allow-host", action="append", default=[], help="Add one exact reviewed HTTPS host."
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        manifest = build(
            args.data,
            args.output,
            live_limit=args.live_limit,
            allow_hosts=args.allow_host,
            refresh_untimed=args.refresh_untimed,
        )
        gate = validate_artifacts(args.output, manifest)
    except (FileNotFoundError, ValueError, OSError) as error:
        print(json.dumps({"status": "blocked", "error": str(error)}, sort_keys=True))
        return 2
    if gate["status"] != "pass":
        print(json.dumps(gate, sort_keys=True))
        return 2
    print(
        json.dumps(
            {"status": "pass", "counts": manifest["counts"], "acceptance_gate": gate},
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
