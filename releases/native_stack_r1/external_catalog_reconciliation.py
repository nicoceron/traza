#!/usr/bin/env python3
"""Harvest and reconcile Colombia's external public metadata frontier.

This release-owned runner keeps the platform metadata-first:

* ICDE GeoNetwork records are harvested through the documented POST search API.
* ICDE's public geoservice catalogue is enumerated without fetching feature rows.
* The reviewed 72-source gap registry is rechecked and direct candidates are
  classified, with bounded HEAD verification where an exact existing receipt is
  unavailable.
* Cross-source exact locators are linked, while title equality remains a manual
  review candidate and never becomes an automatic merge.

Raw responses are temporary P07 spools.  Outputs retain hashes, bounded source
metadata, request receipts, and explicit errors only.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from defusedxml import ElementTree as ET

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HashRef,
    HostPolicy,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_web import (
    ICDE_GEONETWORK_SEARCH_URL,
    ICDE_GEOSERVICE_CATALOG_URL,
    ICDE_SOURCE_DESCRIPTORS,
    canonical_public_url,
    extract_external_candidates,
    geonetwork_search_body,
    normalized_title_key,
    parse_geonetwork_search_page,
    parse_icde_geoservice_page,
    scoped_candidate,
)

CONTRACT_VERSION = "external-catalog-reconciliation/1.0.0"
USER_AGENT = "cpdi-external-catalog-reconciliation/1.0"
GEONETWORK_PAGE_SIZE = 100
GEOSERVICE_PAGE_SIZE = 100
SEED_RESPONSE_LIMIT = 4 * 1024 * 1024
SEED_CANDIDATE_LIMIT = 5_000
SEED_VERIFY_PER_SOURCE = 3
DIRECT_CANDIDATE_KINDS = frozenset(
    {"api_or_catalog", "data_download", "geoservice", "socrata_dataset"}
)
REVIEWED_MACHINE_CANDIDATE_KINDS = DIRECT_CANDIDATE_KINDS | {
    "access_gated_interface",
    "related_machine_interface",
}


class _SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def canonical_json_bytes(value: object) -> bytes:
    return canonical_json_dumps(value).encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for ordinal, line in enumerate(handle, start=1):
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"JSONL_PARSE_ERROR:{path.name}:{ordinal}") from error
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_RECORD_NOT_OBJECT:{path.name}:{ordinal}")
            yield value


def write_jsonl_gz(path: Path, rows: Iterable[Mapping[str, Any]]) -> dict[str, object]:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in rows:
                    text.write(canonical_json_dumps(dict(row)))
                    text.write("\n")
                    count += 1
    return {"path": str(path), "records": count, "sha256": sha256_file(path)}


def _error_record(*, phase: str, target: str, error: Exception) -> dict[str, object]:
    if isinstance(error, ContractViolation):
        detail = error.to_error_detail().model_dump(mode="json")
        code = str(detail["code"])
        message = str(detail["safe_message"])
        retryable = bool(detail["retryable"])
    else:
        code = type(error).__name__
        message = str(error)[:1_000]
        retryable = False
    return {
        "phase": phase,
        "target": target,
        "error_code": code,
        "safe_message": message,
        "retryable": retryable,
    }


def _policy(
    policy_id: str,
    hosts: set[str],
    *,
    methods: set[str],
    max_bytes: int,
    attempts: int = 2,
    read_timeout: float = 20,
) -> HostPolicy:
    return HostPolicy(
        host_policy_id=policy_id,
        allowed_schemes={"http", "https"},
        allowed_hosts=hosts,
        allowed_redirect_hosts=hosts,
        allowed_methods=methods,
        retryable_methods=methods,
        max_concurrency=2,
        requests_per_second=2,
        burst=4,
        connect_timeout_seconds=8,
        read_timeout_seconds=read_timeout,
        max_response_bytes=max_bytes,
        retryable_status_codes={408, 425, 429, 500, 502, 503, 504},
        max_attempts=attempts,
        user_agent=USER_AGENT,
    )


def _host_group(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def _host_variants(host: str) -> set[str]:
    group = _host_group(host)
    return {group, f"www.{group}"}


def _build_policies(
    urls: Sequence[str], *, include_icde: bool
) -> tuple[list[HostPolicy], dict[str, str]]:
    policies: list[HostPolicy] = []
    lookup: dict[str, str] = {}
    if include_icde:
        fixed = (
            _policy(
                "icde-geonetwork-v1",
                {"metadatos.icde.gov.co"},
                methods={"GET", "POST"},
                max_bytes=16 * 1024 * 1024,
                attempts=3,
                read_timeout=60,
            ),
            _policy(
                "icde-public-catalog-v1",
                {"icde.gov.co", "www.icde.gov.co"},
                methods={"GET", "HEAD"},
                max_bytes=8 * 1024 * 1024,
                attempts=3,
                read_timeout=45,
            ),
            _policy(
                "icde-developer-probe-v1",
                {"am-icde-prod01.developer.azure-api.net"},
                methods={"GET", "HEAD"},
                max_bytes=1024 * 1024,
                attempts=1,
                read_timeout=10,
            ),
        )
        for item in fixed:
            policies.append(item)
            lookup.update({host: item.host_policy_id for host in item.allowed_hosts})

    groups: dict[str, set[str]] = defaultdict(set)
    for url in urls:
        host = (urlsplit(url).hostname or "").casefold().rstrip(".")
        if not host or host in lookup:
            continue
        group = _host_group(host)
        groups[group].update(_host_variants(host))
    for group, hosts in sorted(groups.items()):
        available = {host for host in hosts if host not in lookup}
        if not available:
            continue
        policy_id = f"external-{hashlib.sha256(group.encode()).hexdigest()[:16]}"
        item = _policy(
            policy_id,
            available,
            methods={"GET", "HEAD"},
            max_bytes=SEED_RESPONSE_LIMIT,
            attempts=2,
        )
        policies.append(item)
        lookup.update({host: policy_id for host in item.allowed_hosts})
    return policies, lookup


def _request(
    *,
    source: str,
    url: str,
    policy_id: str,
    method: str = "GET",
    query: list[tuple[str, str]] | None = None,
    expected: list[str] | None = None,
    max_bytes: int | None = None,
    json_body: dict[str, object] | None = None,
    extra_headers: Mapping[str, str] | None = None,
) -> FetchRequest:
    body_bytes = canonical_json_bytes(json_body) if json_body is not None else None
    request_headers = {"Accept": ", ".join(expected or ["*/*"]), **(extra_headers or {})}
    fingerprint = canonical_json_hash(
        [source, url, method, query or [], json_body, sorted(request_headers.items())]
    )
    return FetchRequest(
        source_system_id=source,
        asset_id=f"discovery-{source}",
        url=url,
        method=method,
        query=query or [],
        headers=request_headers,
        host_policy_id=policy_id,
        expected_content_types=expected or [],
        max_response_bytes=max_bytes,
        idempotency_key=f"external-{fingerprint}",
        json_body=json_body,
        json_body_sha256=(
            HashRef(hex_digest=hashlib.sha256(body_bytes).hexdigest()) if body_bytes else None
        ),
        json_body_size_bytes=len(body_bytes) if body_bytes else None,
    )


async def _fetch_bytes(
    client: ManagedHttpClient,
    request: FetchRequest,
    context: RunContext,
    *,
    phase: str,
) -> tuple[bytes, dict[str, object]]:
    fetched = await client.fetch(request, context)
    receipt = {
        "phase": phase,
        "source_system_id": str(request.source_system_id),
        "method": request.method,
        "request_url": str(fetched.observation.request_url),
        "final_url": str(fetched.observation.final_url),
        "status_code": fetched.observation.status_code,
        "retrieved_at": fetched.observation.retrieved_at.isoformat(),
        "duration_ms": fetched.observation.duration_ms,
        "selected_headers": fetched.observation.selected_headers,
        "redirect_chain": [
            item.model_dump(mode="json") for item in fetched.observation.redirect_chain
        ],
        "body_sha256": fetched.sha256.hex_digest,
        "size_bytes": fetched.size_bytes,
        "classification": fetched.classification,
        "warning_codes": fetched.warning_codes,
    }
    try:
        return fetched.local_spool_path.read_bytes(), receipt
    finally:
        fetched.local_spool_path.unlink(missing_ok=True)


def _require_success(receipt: Mapping[str, Any], phase: str) -> None:
    status = int(receipt["status_code"])
    if status >= 400:
        raise RuntimeError(f"{phase}:HTTP_{status}")


async def _harvest_geonetwork(
    client: ManagedHttpClient,
    context: RunContext,
    policy_lookup: Mapping[str, str],
    receipts: list[dict[str, object]],
) -> tuple[list[dict[str, object]], int]:
    records: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    seen_cursors: set[str] = set()
    cursor: str | None = None
    exact_total: int | None = None
    while exact_total is None or len(records) < exact_total:
        body = geonetwork_search_body(
            page_size=GEONETWORK_PAGE_SIZE,
            search_after=cursor,
            track_total_hits=True,
        )
        request = _request(
            source="icde-geonetwork",
            url=ICDE_GEONETWORK_SEARCH_URL,
            policy_id=policy_lookup["metadatos.icde.gov.co"],
            method="POST",
            expected=["application/json"],
            max_bytes=16 * 1024 * 1024,
            json_body=body,
        )
        payload, receipt = await _fetch_bytes(
            client, request, context, phase="icde_geonetwork_search"
        )
        receipt["page_ordinal"] = len(receipts) + 1
        receipts.append(receipt)
        _require_success(receipt, "ICDE_GEONETWORK_SEARCH")
        document = json.loads(payload)
        if not isinstance(document, Mapping):
            raise ValueError("ICDE_GEONETWORK_DOCUMENT_NOT_OBJECT")
        page, total, next_cursor = parse_geonetwork_search_page(document)
        if exact_total is None:
            exact_total = total
        elif total != exact_total:
            raise ValueError("ICDE_GEONETWORK_TOTAL_CHANGED")
        if not page and len(records) < exact_total:
            raise ValueError("ICDE_GEONETWORK_PAGINATION_STALLED")
        for record in page:
            external_id = str(record["external_id"])
            if external_id in seen_ids:
                raise ValueError(f"ICDE_GEONETWORK_DUPLICATE_UUID:{external_id}")
            seen_ids.add(external_id)
            records.append(record)
        if next_cursor is None:
            if len(records) != exact_total:
                raise ValueError("ICDE_GEONETWORK_CURSOR_MISSING")
            break
        if next_cursor in seen_cursors:
            raise ValueError("ICDE_GEONETWORK_CURSOR_REPEATED")
        seen_cursors.add(next_cursor)
        cursor = next_cursor
        print(f"GeoNetwork: {len(records)}/{exact_total}", flush=True)
    if exact_total is None:
        raise ValueError("ICDE_GEONETWORK_TOTAL_MISSING")
    if len(records) != exact_total:
        raise ValueError("ICDE_GEONETWORK_EXACT_COVERAGE_FAILED")
    return records, exact_total


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


async def _independent_icde_counts(
    client: ManagedHttpClient,
    context: RunContext,
    policy_lookup: Mapping[str, str],
    receipts: list[dict[str, object]],
    errors: list[dict[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    csw_query = [
        ("SERVICE", "CSW"),
        ("VERSION", "2.0.2"),
        ("REQUEST", "GetRecords"),
        ("resultType", "hits"),
        ("elementSetName", "brief"),
        ("maxRecords", "1"),
    ]
    try:
        request = _request(
            source="icde-geonetwork",
            url="https://metadatos.icde.gov.co/geonetwork/srv/eng/csw",
            policy_id=policy_lookup["metadatos.icde.gov.co"],
            query=csw_query,
            expected=["application/xml", "text/xml"],
            max_bytes=1024 * 1024,
        )
        payload, receipt = await _fetch_bytes(client, request, context, phase="icde_csw_count")
        receipts.append(receipt)
        _require_success(receipt, "ICDE_CSW_COUNT")
        root = ET.fromstring(payload)
        search_results = next(
            item for item in root.iter() if _xml_local_name(item.tag) == "SearchResults"
        )
        result["csw_exact_count"] = int(search_results.attrib["numberOfRecordsMatched"])
    except Exception as error:
        errors.append(
            _error_record(
                phase="icde_csw_count",
                target="https://metadatos.icde.gov.co/geonetwork/srv/eng/csw",
                error=error,
            )
        )

    sitemap_urls: list[str] = []
    try:
        request = _request(
            source="icde-geonetwork",
            url="https://metadatos.icde.gov.co/geonetwork/srv/api/sitemap",
            policy_id=policy_lookup["metadatos.icde.gov.co"],
            query=[("format", "xml"), ("doc", "0")],
            expected=["application/xml", "text/xml"],
            max_bytes=1024 * 1024,
        )
        payload, receipt = await _fetch_bytes(client, request, context, phase="icde_sitemap_index")
        receipts.append(receipt)
        _require_success(receipt, "ICDE_SITEMAP_INDEX")
        root = ET.fromstring(payload)
        for item in root.iter():
            if _xml_local_name(item.tag) == "loc" and item.text:
                url = canonical_public_url(item.text.strip())
                if urlsplit(url).hostname != "metadatos.icde.gov.co":
                    raise ValueError("ICDE_SITEMAP_EXTERNAL_HOST")
                sitemap_urls.append(url)
        if not sitemap_urls:
            raise ValueError("ICDE_SITEMAP_CHILDREN_MISSING")
        counts: list[int] = []
        for url in sitemap_urls:
            child_request = _request(
                source="icde-geonetwork",
                url=url,
                policy_id=policy_lookup["metadatos.icde.gov.co"],
                expected=["application/xml", "text/xml"],
                max_bytes=4 * 1024 * 1024,
            )
            child, child_receipt = await _fetch_bytes(
                client, child_request, context, phase="icde_sitemap_page"
            )
            receipts.append(child_receipt)
            _require_success(child_receipt, "ICDE_SITEMAP_PAGE")
            child_root = ET.fromstring(child)
            counts.append(
                sum(1 for item in child_root.iter() if _xml_local_name(item.tag) == "url")
            )
        result["sitemap_page_counts"] = counts
        result["sitemap_exact_count"] = sum(counts)
    except Exception as error:
        errors.append(
            _error_record(
                phase="icde_sitemap_count",
                target="https://metadatos.icde.gov.co/geonetwork/srv/api/sitemap",
                error=error,
            )
        )
    return result


async def _probe_known_icde_failures(
    client: ManagedHttpClient,
    context: RunContext,
    policy_lookup: Mapping[str, str],
    receipts: list[dict[str, object]],
    errors: list[dict[str, object]],
) -> None:
    oai_url = "https://metadatos.icde.gov.co/geonetwork/srv/api/oaipmh"
    try:
        request = _request(
            source="icde-geonetwork",
            url=oai_url,
            policy_id=policy_lookup["metadatos.icde.gov.co"],
            query=[("verb", "ListRecords"), ("metadataPrefix", "oai_dc")],
            expected=["application/xml", "text/xml"],
            max_bytes=1024 * 1024,
        )
        payload, receipt = await _fetch_bytes(client, request, context, phase="icde_oai_probe")
        receipts.append(receipt)
        root = ET.fromstring(payload)
        oai_error = next(
            (item for item in root.iter() if _xml_local_name(item.tag) == "error"), None
        )
        if oai_error is not None:
            errors.append(
                {
                    "phase": "icde_oai_probe",
                    "target": oai_url,
                    "error_code": str(oai_error.attrib.get("code") or "OAI_ERROR"),
                    "safe_message": " ".join((oai_error.text or "").split())[:1_000],
                    "retryable": False,
                    "http_status": receipt["status_code"],
                }
            )
    except Exception as error:
        errors.append(_error_record(phase="icde_oai_probe", target=oai_url, error=error))

    developer_url = "https://am-icde-prod01.developer.azure-api.net/apis"
    try:
        request = _request(
            source="icde-developer-portal",
            url=developer_url,
            policy_id=policy_lookup["am-icde-prod01.developer.azure-api.net"],
            expected=["text/html", "application/json"],
            max_bytes=1024 * 1024,
        )
        _, receipt = await _fetch_bytes(
            client, request, context, phase="icde_developer_portal_probe"
        )
        receipts.append(receipt)
        if int(receipt["status_code"]) >= 400:
            errors.append(
                {
                    "phase": "icde_developer_portal_probe",
                    "target": developer_url,
                    "error_code": f"HTTP_{receipt['status_code']}",
                    "safe_message": "ICDE developer portal did not return a successful response.",
                    "retryable": int(receipt["status_code"]) >= 500,
                }
            )
    except Exception as error:
        errors.append(
            _error_record(phase="icde_developer_portal_probe", target=developer_url, error=error)
        )


async def _harvest_geoservices(
    client: ManagedHttpClient,
    context: RunContext,
    policy_lookup: Mapping[str, str],
    receipts: list[dict[str, object]],
) -> tuple[list[dict[str, object]], int]:
    entries: list[dict[str, object]] = []
    exact_total: int | None = None
    page = 0
    while exact_total is None or page < math.ceil(exact_total / GEOSERVICE_PAGE_SIZE):
        page_url = f"{ICDE_GEOSERVICE_CATALOG_URL}?page=%2C{page}"
        request = _request(
            source="icde-geoservices",
            url=page_url,
            policy_id=policy_lookup["www.icde.gov.co"],
            expected=["text/html"],
            max_bytes=8 * 1024 * 1024,
        )
        payload, receipt = await _fetch_bytes(
            client, request, context, phase="icde_geoservice_catalog"
        )
        receipt["page_ordinal"] = page
        receipts.append(receipt)
        _require_success(receipt, "ICDE_GEOSERVICE_CATALOG")
        parsed, reported_total = parse_icde_geoservice_page(
            payload.decode("utf-8", errors="replace"), page_url=page_url
        )
        if reported_total is None:
            raise ValueError(f"ICDE_GEOSERVICE_TOTAL_MISSING:{page}")
        if exact_total is None:
            exact_total = reported_total
        elif reported_total != exact_total:
            raise ValueError("ICDE_GEOSERVICE_TOTAL_CHANGED")
        expected_page_count = min(GEOSERVICE_PAGE_SIZE, exact_total - len(entries))
        if len(parsed) != expected_page_count:
            raise ValueError(
                f"ICDE_GEOSERVICE_PAGE_COUNT_MISMATCH:{page}:{len(parsed)}:{expected_page_count}"
            )
        for item in parsed:
            item["catalog_ordinal"] = len(entries) + 1
            entries.append(item)
        page += 1
        print(f"ICDE geoservices: {len(entries)}/{exact_total}", flush=True)
    if exact_total is None:
        raise ValueError("ICDE_GEOSERVICE_TOTAL_MISSING")
    if len(entries) != exact_total:
        raise ValueError("ICDE_GEOSERVICE_EXACT_COVERAGE_FAILED")
    return entries, exact_total


def _safe_seed_metadata(seed: Mapping[str, Any]) -> dict[str, object]:
    keys = (
        "row",
        "id",
        "ecosystem",
        "sector",
        "organization",
        "source_system",
        "access_class",
        "priority",
        "status",
        "verified_at",
    )
    return {
        **{key: seed.get(key) for key in keys},
        "superseded_url": seed.get("superseded_url"),
        "recovery_reason": seed.get("recovery_reason"),
    }


def _candidate_public_fields(candidate: Mapping[str, Any]) -> dict[str, object]:
    keys = (
        "canonical_url",
        "kind",
        "score",
        "socrata_dataset_id",
        "http_method",
        "access_requirement",
        "fingerprint_sha256",
        "original_kind",
        "eligibility",
        "eligibility_reason",
        "review_required",
    )
    return scoped_candidate(
        {
            **{key: candidate.get(key) for key in keys},
            "candidate_origin": candidate.get("candidate_origin") or "live_seed_page",
        }
    )


def _reviewed_override_candidates(seed: Mapping[str, Any]) -> list[dict[str, object]]:
    raw_candidates = seed.get("recovery_direct_candidates")
    if not isinstance(raw_candidates, list):
        return []
    candidates: list[dict[str, object]] = []
    for raw in raw_candidates:
        if not isinstance(raw, Mapping):
            raise ValueError("RECOVERY_CANDIDATE_INVALID")
        url = canonical_public_url(str(raw.get("url") or ""))
        kind = str(raw.get("kind") or "")
        if kind not in REVIEWED_MACHINE_CANDIDATE_KINDS:
            raise ValueError(f"RECOVERY_CANDIDATE_KIND_INVALID:{kind}")
        score = {
            "socrata_dataset": 100,
            "geoservice": 95,
            "data_download": 90,
            "api_or_catalog": 85,
            "access_gated_interface": 75,
            "related_machine_interface": 55,
        }[kind]
        http_method = str(raw.get("http_method") or "GET").upper()
        if http_method not in {"GET", "HEAD", "POST"}:
            raise ValueError(f"RECOVERY_CANDIDATE_METHOD_INVALID:{http_method}")
        candidates.append(
            {
                "canonical_url": url,
                "kind": kind,
                "score": score,
                "socrata_dataset_id": raw.get("socrata_dataset_id"),
                "http_method": http_method,
                "access_requirement": raw.get("access_requirement") or "public",
                "fingerprint_sha256": hashlib.sha256(url.encode()).hexdigest(),
                "candidate_origin": "reviewed_recovery_override",
            }
        )
    return candidates


def _merge_candidates(
    discovered: Sequence[Mapping[str, Any]], reviewed: Sequence[Mapping[str, Any]]
) -> list[dict[str, object]]:
    by_url: dict[str, dict[str, object]] = {}
    for raw in [*discovered, *reviewed]:
        item = _candidate_public_fields(raw)
        url = str(item["canonical_url"])
        prior = by_url.get(url)
        if prior is None or int(item["score"] or 0) > int(prior["score"] or 0):
            by_url[url] = item
    return sorted(
        by_url.values(),
        key=lambda item: (-int(item["score"] or 0), str(item["canonical_url"])),
    )


def _seed_relevance(seed: Mapping[str, Any], candidates: Sequence[Mapping[str, Any]]) -> str:
    priority = str(seed.get("priority") or "").upper()
    direct = any(str(item.get("kind")) in DIRECT_CANDIDATE_KINDS for item in candidates)
    if priority in {"P0", "P1"} and direct:
        return "high_priority_direct_access"
    if direct:
        return "direct_access_review"
    if any(str(item.get("kind")) == "access_gated_interface" for item in candidates):
        return "access_gated_review"
    if any(str(item.get("kind")) == "related_machine_interface" for item in candidates):
        return "related_machine_interface_review"
    if "META" in str(seed.get("access_class") or "").upper():
        return "metadata_catalog_only"
    return "landing_or_lookup_only"


async def _resolve_seed(
    seed: Mapping[str, Any],
    client: ManagedHttpClient,
    context: RunContext,
    policy_lookup: Mapping[str, str],
    receipts: list[dict[str, object]],
    errors: list[dict[str, object]],
) -> dict[str, object]:
    raw_url = str(seed.get("url") or "")
    base = _safe_seed_metadata(seed)
    try:
        url = canonical_public_url(raw_url)
        host = urlsplit(url).hostname or ""
        request = _request(
            source="priority-public-source-seeds",
            url=url,
            policy_id=policy_lookup[host],
            expected=[],
            max_bytes=SEED_RESPONSE_LIMIT,
        )
        payload, receipt = await _fetch_bytes(
            client, request, context, phase="priority_seed_resolution"
        )
        receipt["seed_id"] = seed.get("id")
        receipts.append(receipt)
        status = int(receipt["status_code"])
        candidates: list[dict[str, object]] = []
        if status < 400 and receipt["classification"] in {"document", "expected_data"}:
            extracted = extract_external_candidates(
                payload.decode("utf-8", errors="replace"),
                base_url=str(receipt["final_url"]),
                max_links=SEED_CANDIDATE_LIMIT,
            )
            candidates = _merge_candidates(extracted, _reviewed_override_candidates(seed))
        else:
            candidates = _merge_candidates([], _reviewed_override_candidates(seed))
        direct_count = sum(
            1 for item in candidates if str(item.get("kind")) in DIRECT_CANDIDATE_KINDS
        )
        access_gated_count = sum(
            1 for item in candidates if item.get("kind") == "access_gated_interface"
        )
        related_count = sum(
            1 for item in candidates if item.get("kind") == "related_machine_interface"
        )
        if status >= 400:
            if direct_count:
                resolution = "resolved_recovery_candidates_source_http_error"
            elif access_gated_count:
                resolution = "resolved_access_gated_candidates_source_http_error"
            elif related_count:
                resolution = "resolved_related_candidates_source_http_error"
            else:
                resolution = "http_error"
            errors.append(
                {
                    "phase": "priority_seed_resolution",
                    "target": url,
                    "seed_id": seed.get("id"),
                    "error_code": f"HTTP_{status}",
                    "safe_message": "Seed page did not return a successful response.",
                    "retryable": status >= 500 or status == 429,
                }
            )
        elif direct_count:
            resolution = "resolved_direct_candidates"
        elif access_gated_count:
            resolution = "resolved_access_gated_candidates"
        elif related_count:
            resolution = "resolved_related_machine_candidates"
        elif candidates:
            resolution = "resolved_landing_links_only"
        else:
            resolution = "reachable_no_links"
        result = {
            **base,
            "url": url,
            "final_url": receipt["final_url"],
            "resolution_status": resolution,
            "http_status": status,
            "response_sha256": receipt["body_sha256"],
            "response_size_bytes": receipt["size_bytes"],
            "candidate_count": len(candidates),
            "direct_candidate_count": direct_count,
            "access_gated_candidate_count": access_gated_count,
            "related_candidate_count": related_count,
            "relevance": _seed_relevance(seed, candidates),
            "candidates": candidates,
            "review_required": True,
            "auto_queryable": False,
            "raw_rows_retained": False,
            "raw_pii_retained": False,
        }
        result["record_sha256"] = canonical_json_hash(result)
        return result
    except Exception as error:
        errors.append(
            {
                **_error_record(phase="priority_seed_resolution", target=raw_url, error=error),
                "seed_id": seed.get("id"),
            }
        )
        reviewed = _reviewed_override_candidates(seed)
        direct_count = sum(
            1 for item in reviewed if str(item.get("kind")) in DIRECT_CANDIDATE_KINDS
        )
        access_gated_count = sum(
            1 for item in reviewed if item.get("kind") == "access_gated_interface"
        )
        related_count = sum(
            1 for item in reviewed if item.get("kind") == "related_machine_interface"
        )
        if direct_count:
            resolution = "resolved_recovery_candidates_source_unreachable"
        elif access_gated_count:
            resolution = "resolved_access_gated_candidates_source_unreachable"
        elif related_count:
            resolution = "resolved_related_candidates_source_unreachable"
        else:
            resolution = "blocked"
        result = {
            **base,
            "url": raw_url,
            "final_url": None,
            "resolution_status": resolution,
            "http_status": None,
            "response_sha256": None,
            "response_size_bytes": None,
            "candidate_count": len(reviewed),
            "direct_candidate_count": direct_count,
            "access_gated_candidate_count": access_gated_count,
            "related_candidate_count": related_count,
            "relevance": _seed_relevance(seed, reviewed),
            "candidates": reviewed,
            "review_required": True,
            "auto_queryable": False,
            "raw_rows_retained": False,
            "raw_pii_retained": False,
        }
        result["record_sha256"] = canonical_json_hash(result)
        return result


async def _resolve_seeds(
    seeds: Sequence[Mapping[str, Any]],
    client: ManagedHttpClient,
    context: RunContext,
    policy_lookup: Mapping[str, str],
    receipts: list[dict[str, object]],
    errors: list[dict[str, object]],
) -> list[dict[str, object]]:
    semaphore = asyncio.Semaphore(10)
    completed = 0

    async def bounded(seed: Mapping[str, Any]) -> dict[str, object]:
        nonlocal completed
        async with semaphore:
            result = await _resolve_seed(seed, client, context, policy_lookup, receipts, errors)
            completed += 1
            print(f"Priority seeds: {completed}/{len(seeds)}", flush=True)
            return result

    resolved = await asyncio.gather(*(bounded(seed) for seed in seeds))
    return sorted(resolved, key=lambda item: int(item.get("id") or 0))


def _candidate_urls_for_verification(
    seeds: Sequence[Mapping[str, Any]],
) -> list[str]:
    urls: set[str] = set()
    for seed in seeds:
        candidates = seed.get("candidates")
        if not isinstance(candidates, list):
            continue
        selected = [
            item
            for item in candidates
            if isinstance(item, Mapping)
            and str(item.get("kind")) in REVIEWED_MACHINE_CANDIDATE_KINDS
        ][:SEED_VERIFY_PER_SOURCE]
        urls.update(str(item["canonical_url"]) for item in selected)
    return sorted(urls)


def _one_hop_seed_pages(
    seeds: Sequence[Mapping[str, Any]],
) -> dict[str, set[int]]:
    pages: dict[str, set[int]] = defaultdict(set)
    for seed in seeds:
        seed_id = int(seed.get("id") or 0)
        seed_url = str(seed.get("url") or "")
        candidates = seed.get("candidates")
        if not isinstance(candidates, list):
            continue
        selected = [
            item
            for item in candidates
            if isinstance(item, Mapping)
            and item.get("kind") == "data_landing_page"
            and item.get("canonical_url") != seed_url
        ][:3]
        for item in selected:
            pages[str(item["canonical_url"])].add(seed_id)
    return dict(pages)


async def _crawl_seed_landing_pages(
    seeds: list[dict[str, object]],
    context: RunContext,
    spool_dir: Path,
    receipts: list[dict[str, object]],
    errors: list[dict[str, object]],
) -> None:
    pages = _one_hop_seed_pages(seeds)
    if not pages:
        return
    policies, lookup = _build_policies(sorted(pages), include_icde=False)
    client = ManagedHttpClient(
        HostPolicyRegistry(policies), spool_dir, clock=_SystemClock(), max_redirects=4
    )
    additions: dict[int, list[dict[str, object]]] = defaultdict(list)
    semaphore = asyncio.Semaphore(10)

    async def crawl(url: str, seed_ids: set[int]) -> None:
        async with semaphore:
            try:
                host = urlsplit(url).hostname or ""
                request = _request(
                    source="priority-public-source-one-hop",
                    url=url,
                    policy_id=lookup[host],
                    expected=["text/html"],
                    max_bytes=2 * 1024 * 1024,
                )
                payload, receipt = await _fetch_bytes(
                    client, request, context, phase="priority_seed_one_hop"
                )
                receipts.append(receipt)
                status = int(receipt["status_code"])
                if status >= 400:
                    errors.append(
                        {
                            "phase": "priority_seed_one_hop",
                            "target": url,
                            "error_code": f"HTTP_{status}",
                            "safe_message": "One-hop landing page did not return successfully.",
                            "retryable": status >= 500 or status == 429,
                        }
                    )
                    return
                extracted = extract_external_candidates(
                    payload.decode("utf-8", errors="replace"),
                    base_url=str(receipt["final_url"]),
                    max_links=SEED_CANDIDATE_LIMIT,
                )
                useful = [
                    {**item, "candidate_origin": "one_hop_seed_crawl"}
                    for item in extracted
                    if str(item.get("kind")) in DIRECT_CANDIDATE_KINDS
                ]
                for seed_id in seed_ids:
                    additions[seed_id].extend(useful)
            except Exception as error:
                errors.append(_error_record(phase="priority_seed_one_hop", target=url, error=error))

    try:
        await asyncio.gather(*(crawl(url, seed_ids) for url, seed_ids in pages.items()))
    finally:
        await client.close()
    for seed in seeds:
        seed_id = int(seed.get("id") or 0)
        current = seed.get("candidates")
        current = current if isinstance(current, list) else []
        merged = _merge_candidates(current, additions.get(seed_id, []))
        direct_count = sum(1 for item in merged if str(item.get("kind")) in DIRECT_CANDIDATE_KINDS)
        access_gated_count = sum(
            1 for item in merged if item.get("kind") == "access_gated_interface"
        )
        related_count = sum(1 for item in merged if item.get("kind") == "related_machine_interface")
        seed["candidates"] = merged
        seed["candidate_count"] = len(merged)
        seed["direct_candidate_count"] = direct_count
        seed["access_gated_candidate_count"] = access_gated_count
        seed["related_candidate_count"] = related_count
        seed["relevance"] = _seed_relevance(seed, merged)
        if direct_count and seed.get("resolution_status") in {
            "reachable_no_links",
            "resolved_landing_links_only",
        }:
            seed["resolution_status"] = "resolved_direct_candidates_one_hop"
        seed_without_hash = {key: value for key, value in seed.items() if key != "record_sha256"}
        seed["record_sha256"] = canonical_json_hash(seed_without_hash)


async def _verify_candidate_urls(
    seeds: list[dict[str, object]],
    context: RunContext,
    spool_dir: Path,
    receipts: list[dict[str, object]],
    errors: list[dict[str, object]],
    existing_locators: Mapping[str, Mapping[str, Any]],
    socrata_ids: set[str],
) -> None:
    urls = _candidate_urls_for_verification(seeds)
    if not urls:
        return
    policies, lookup = _build_policies(urls, include_icde=False)
    client = ManagedHttpClient(
        HostPolicyRegistry(policies), spool_dir, clock=_SystemClock(), max_redirects=4
    )
    results: dict[str, dict[str, object]] = {}
    semaphore = asyncio.Semaphore(12)

    async def verify(url: str) -> None:
        candidates = [
            item
            for seed in seeds
            for item in (seed.get("candidates") or [])
            if isinstance(item, Mapping) and item.get("canonical_url") == url
        ]
        if url in existing_locators:
            results[url] = {
                "status": "verified_existing_locator",
                "existing_asset_id": existing_locators[url].get("asset_id"),
                "existing_family": existing_locators[url].get("family"),
            }
            return
        socrata_id = next(
            (
                str(item["socrata_dataset_id"])
                for item in candidates
                if item.get("socrata_dataset_id")
            ),
            None,
        )
        if socrata_id and socrata_id in socrata_ids:
            results[url] = {
                "status": "verified_existing_socrata_catalog",
                "socrata_dataset_id": socrata_id,
            }
            return
        required_methods = {str(item.get("http_method") or "GET").upper() for item in candidates}
        if required_methods == {"POST"}:
            results[url] = {
                "status": "post_required_not_probed",
                "required_method": "POST",
            }
            return
        async with semaphore:
            host = urlsplit(url).hostname or ""
            head_status: int | None = None
            head_error_code: str | None = None
            try:
                request = _request(
                    source="priority-public-source-candidates",
                    url=url,
                    policy_id=lookup[host],
                    method="HEAD",
                    expected=[],
                    max_bytes=64 * 1024,
                )
                _, receipt = await _fetch_bytes(
                    client, request, context, phase="priority_candidate_head"
                )
                receipts.append(receipt)
                head_status = int(receipt["status_code"])
                if 200 <= head_status < 400:
                    results[url] = {
                        "status": "reachable",
                        "verification_method": "HEAD",
                        "http_status": head_status,
                        "final_url": receipt["final_url"],
                        "selected_headers": receipt["selected_headers"],
                    }
                    return
                if head_status in {401, 403}:
                    results[url] = {
                        "status": "authentication_required",
                        "verification_method": "HEAD",
                        "http_status": head_status,
                        "final_url": receipt["final_url"],
                        "selected_headers": receipt["selected_headers"],
                    }
                    return
            except Exception as head_error:
                head_error_code = str(
                    _error_record(phase="priority_candidate_head", target=url, error=head_error)[
                        "error_code"
                    ]
                )

            try:
                request = _request(
                    source="priority-public-source-candidates",
                    url=url,
                    policy_id=lookup[host],
                    method="GET",
                    expected=[],
                    max_bytes=64 * 1024,
                    extra_headers={"Range": "bytes=0-65535"},
                )
                _, receipt = await _fetch_bytes(
                    client, request, context, phase="priority_candidate_get_fallback"
                )
                receipts.append(receipt)
                status = int(receipt["status_code"])
                if 200 <= status < 400:
                    disposition = "reachable_get_fallback"
                elif status in {401, 403}:
                    disposition = "authentication_required_get_fallback"
                elif status == 405:
                    disposition = "method_not_supported"
                elif status == 404:
                    disposition = "not_found"
                else:
                    disposition = "http_error"
                results[url] = {
                    "status": disposition,
                    "verification_method": "GET_RANGE_FALLBACK",
                    "http_status": status,
                    "head_http_status": head_status,
                    "head_error_code": head_error_code,
                    "final_url": receipt["final_url"],
                    "selected_headers": receipt["selected_headers"],
                }
                if disposition in {"not_found", "http_error"}:
                    errors.append(
                        {
                            "phase": "priority_candidate_get_fallback",
                            "target": url,
                            "error_code": f"HTTP_{status}",
                            "safe_message": (
                                "Candidate endpoint failed bounded HEAD and GET verification."
                            ),
                            "retryable": status >= 500 or status == 429,
                        }
                    )
            except Exception as get_error:
                detail = _error_record(
                    phase="priority_candidate_get_fallback", target=url, error=get_error
                )
                if detail["error_code"] == "RESPONSE_TOO_LARGE":
                    results[url] = {
                        "status": "reachable_range_ignored",
                        "verification_method": "GET_RANGE_FALLBACK",
                        "head_http_status": head_status,
                        "head_error_code": head_error_code,
                        "bounded_error_code": detail["error_code"],
                    }
                else:
                    results[url] = {
                        "status": "blocked",
                        "head_http_status": head_status,
                        "head_error_code": head_error_code,
                        "error_code": detail["error_code"],
                    }
                    errors.append(detail)

    try:
        await asyncio.gather(*(verify(url) for url in urls))
    finally:
        await client.close()
    for seed in seeds:
        for candidate in seed.get("candidates") or []:
            if not isinstance(candidate, dict):
                continue
            verification = results.get(str(candidate.get("canonical_url")))
            if verification is not None:
                candidate["verification"] = verification


def _load_existing_evidence(
    cross_source_path: Path, socrata_path: Path
) -> tuple[
    dict[str, dict[str, Any]],
    set[str],
    dict[str, list[str]],
    dict[str, str],
]:
    locators: dict[str, dict[str, Any]] = {}
    for row in read_jsonl_gz(cross_source_path):
        claim = row.get("source_external_id_claim")
        if not isinstance(claim, str) or not claim.startswith(("http://", "https://")):
            continue
        try:
            url = canonical_public_url(claim)
        except (ContractViolation, ValueError):
            continue
        locators.setdefault(url, row)
    socrata_ids: set[str] = set()
    titles: dict[str, list[str]] = defaultdict(list)
    title_by_id: dict[str, str] = {}
    for row in read_jsonl_gz(socrata_path):
        resource = row.get("resource")
        if not isinstance(resource, Mapping):
            continue
        dataset_id = resource.get("id")
        if not isinstance(dataset_id, str):
            continue
        dataset_id = dataset_id.casefold()
        socrata_ids.add(dataset_id)
        title = resource.get("name")
        title_key = normalized_title_key(title)
        if title_key:
            titles[title_key].append(dataset_id)
            title_by_id[dataset_id] = str(title)
    return locators, socrata_ids, dict(titles), title_by_id


def _apply_recovery_overrides(
    seeds: Sequence[Mapping[str, Any]], overrides_path: Path
) -> list[dict[str, Any]]:
    if not overrides_path.is_file():
        return [dict(item) for item in seeds]
    document = json.loads(overrides_path.read_text(encoding="utf-8"))
    if not isinstance(document, Mapping) or not isinstance(document.get("overrides"), list):
        raise ValueError("RECOVERY_OVERRIDES_INVALID")
    by_id: dict[int, Mapping[str, Any]] = {}
    for raw in document["overrides"]:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("seed_id"), int):
            raise ValueError("RECOVERY_OVERRIDE_INVALID")
        seed_id = int(raw["seed_id"])
        if seed_id in by_id:
            raise ValueError(f"RECOVERY_OVERRIDE_DUPLICATE:{seed_id}")
        by_id[seed_id] = raw
    known_ids = {int(item["id"]) for item in seeds}
    if not set(by_id).issubset(known_ids):
        raise ValueError("RECOVERY_OVERRIDE_UNKNOWN_SEED")
    recovered: list[dict[str, Any]] = []
    for original in seeds:
        seed = dict(original)
        override = by_id.get(int(seed["id"]))
        if override is None:
            recovered.append(seed)
            continue
        replacement = override.get("replacement_url")
        if replacement:
            seed["superseded_url"] = canonical_public_url(str(seed["url"]))
            seed["url"] = canonical_public_url(str(replacement))
        seed["recovery_reason"] = str(override.get("reason") or "reviewed_live_recovery")
        direct = override.get("direct_candidates") or []
        if not isinstance(direct, list):
            raise ValueError(f"RECOVERY_OVERRIDE_CANDIDATES_INVALID:{seed['id']}")
        seed["recovery_direct_candidates"] = direct
        recovered.append(seed)
    return recovered


def _seed_asset(seed: Mapping[str, Any]) -> dict[str, object]:
    seed_id = str(seed.get("id"))
    title = " — ".join(
        item
        for item in (str(seed.get("organization") or ""), str(seed.get("source_system") or ""))
        if item
    )
    metadata = {
        "trust_status": "reviewed_seed_untrusted_labels",
        "seed": {
            key: seed.get(key)
            for key in (
                "ecosystem",
                "sector",
                "organization",
                "source_system",
                "priority",
                "status",
                "superseded_url",
                "recovery_reason",
            )
        },
        "resolution": {
            "status": seed.get("resolution_status"),
            "http_status": seed.get("http_status"),
            "final_url": seed.get("final_url"),
            "response_sha256": seed.get("response_sha256"),
            "candidate_count": seed.get("candidate_count"),
            "direct_candidate_count": seed.get("direct_candidate_count"),
            "access_gated_candidate_count": seed.get("access_gated_candidate_count"),
            "related_candidate_count": seed.get("related_candidate_count"),
            "relevance": seed.get("relevance"),
            "candidates": list(seed.get("candidates") or [])[:50],
        },
        "review_required": True,
        "auto_queryable": False,
        "countability": "non_countable",
        "countability_reason": "discovery_seed_record",
        "exact_count": None,
        "exact_count_evidence_sha256": None,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
    }
    identity = {
        "source_system_id": "priority-public-source-seeds",
        "external_id": f"priority-seed:{seed_id}",
        "url": seed.get("url"),
        "metadata": metadata,
    }
    return {
        "source_system_id": identity["source_system_id"],
        "external_id": identity["external_id"],
        "canonical_url": seed.get("url"),
        "resource_kind": "public_source_seed",
        "title_untrusted": title or None,
        "access_class": str(seed.get("access_class") or "UNKNOWN_REVIEW_REQUIRED"),
        "source_metadata": metadata,
        "fingerprint_sha256": canonical_json_hash(identity),
        "review_required": True,
        "auto_queryable": False,
        "materialization_tier": 0,
    }


def _reconcile_assets(
    geonetwork: Sequence[Mapping[str, Any]],
    geoservices: Sequence[Mapping[str, Any]],
    seeds: Sequence[Mapping[str, Any]],
    existing_locators: Mapping[str, Mapping[str, Any]],
    socrata_titles: Mapping[str, list[str]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    input_assets = [dict(item) for item in geonetwork]
    input_assets.extend(dict(item) for item in geoservices)
    input_assets.extend(_seed_asset(item) for item in seeds)
    resolved: list[dict[str, object]] = []
    candidates: list[dict[str, object]] = []
    seen_identity: dict[tuple[str, str], str] = {}
    seen_url: dict[str, tuple[str, str]] = {}
    listing_pages: dict[tuple[str, str], list[str]] = defaultdict(list)
    for item in input_assets:
        source_id = str(item["source_system_id"])
        external_id = str(item["external_id"])
        identity = (source_id, external_id)
        url = canonical_public_url(str(item["canonical_url"]))
        item_metadata = item.get("source_metadata")
        catalog_page = (
            item_metadata.get("catalog_page") if isinstance(item_metadata, Mapping) else None
        )
        if isinstance(catalog_page, str):
            listing_pages[identity].append(catalog_page)
        if identity in seen_identity:
            candidates.append(
                {
                    "candidate_kind": "duplicate_source_identity",
                    "left_source_system_id": source_id,
                    "left_external_id": external_id,
                    "right_external_id": seen_identity[identity],
                    "match_basis": "exact_source_external_id",
                    "review_required": True,
                    "auto_merge": False,
                }
            )
            continue
        seen_identity[identity] = external_id
        metadata = dict(item.get("source_metadata") or {})
        dedupe: dict[str, object] = {
            "canonical_asset_key": f"url:{hashlib.sha256(url.encode()).hexdigest()[:32]}",
            "disposition": "new_source_identity",
            "review_required": True,
            "auto_merge": False,
        }
        existing = existing_locators.get(url)
        existing_match_basis = "canonical_url"
        seed_metadata = metadata.get("seed")
        superseded_url = (
            seed_metadata.get("superseded_url") if isinstance(seed_metadata, Mapping) else None
        )
        if existing is None and isinstance(superseded_url, str):
            try:
                existing = existing_locators.get(canonical_public_url(superseded_url))
            except (ContractViolation, ValueError):
                existing = None
            if existing is not None:
                existing_match_basis = "superseded_canonical_url"
        if existing is not None:
            dedupe.update(
                {
                    "disposition": "exact_existing_locator",
                    "existing_asset_id": existing.get("asset_id"),
                    "existing_family": existing.get("family"),
                    "match_basis": existing_match_basis,
                }
            )
            candidates.append(
                {
                    "candidate_kind": "exact_existing_locator",
                    "left_source_system_id": source_id,
                    "left_external_id": external_id,
                    "right_asset_id": existing.get("asset_id"),
                    "right_family": existing.get("family"),
                    "match_basis": existing_match_basis,
                    "review_required": True,
                    "auto_merge": False,
                }
            )
        elif url in seen_url:
            prior_source, prior_external_id = seen_url[url]
            dedupe.update(
                {
                    "disposition": "exact_frontier_locator",
                    "existing_source_system_id": prior_source,
                    "existing_external_id": prior_external_id,
                }
            )
            candidates.append(
                {
                    "candidate_kind": "exact_frontier_locator",
                    "left_source_system_id": source_id,
                    "left_external_id": external_id,
                    "right_source_system_id": prior_source,
                    "right_external_id": prior_external_id,
                    "match_basis": "canonical_url",
                    "review_required": True,
                    "auto_merge": False,
                }
            )
        else:
            seen_url[url] = identity
        title_key = normalized_title_key(item.get("title_untrusted"))
        title_matches = sorted(socrata_titles.get(title_key or "", []))[:25]
        if title_matches:
            candidates.append(
                {
                    "candidate_kind": "exact_normalized_title_review",
                    "left_source_system_id": source_id,
                    "left_external_id": external_id,
                    "right_socrata_dataset_ids": title_matches,
                    "match_basis": "normalized_title_only",
                    "review_required": True,
                    "auto_merge": False,
                }
            )
            dedupe["title_review_candidate_count"] = len(title_matches)
        metadata["dedupe"] = dedupe
        item["canonical_url"] = url
        item["source_metadata"] = metadata
        item["review_required"] = True
        item["auto_queryable"] = False
        item["materialization_tier"] = 0
        resolved.append(item)
    for item in resolved:
        identity = (str(item["source_system_id"]), str(item["external_id"]))
        pages = listing_pages.get(identity)
        if not pages:
            continue
        metadata = dict(item.get("source_metadata") or {})
        metadata["source_listing_occurrences"] = len(pages)
        metadata["duplicate_listing_occurrences"] = len(pages) - 1
        metadata["source_listing_pages"] = pages
        item["source_metadata"] = metadata
    return resolved, candidates


def _registry_sources(seeds: Sequence[Mapping[str, Any]]) -> list[dict[str, object]]:
    sources = [item.model_dump(mode="json") for item in ICDE_SOURCE_DESCRIPTORS]
    seed_urls = sorted({str(item.get("url")) for item in seeds if item.get("url")})
    sources.append(
        {
            "contract_version": "1.0",
            "source_system_id": "priority-public-source-seeds",
            "code": "priority_public_source_seeds",
            "display_name": "Reviewed Colombian public-source discovery frontier",
            "source_kind": "federated_metadata_seed",
            "base_urls": seed_urls,
            "authoritative_scope": (
                "Discovery and access evidence only; target data remains owned by each provider"
            ),
            "default_access_class": "UNKNOWN_REVIEW_REQUIRED",
            "connector_version": "1.0.0",
            "supported_resource_kinds": ["public_source_seed"],
        }
    )
    return sources


def _build_registry_manifest(
    assets: Sequence[Mapping[str, Any]],
    sources: Sequence[Mapping[str, Any]],
    *,
    evidence: Mapping[str, Any],
    generated_at: str,
    assets_artifact: Mapping[str, Any],
    errors_artifact: Mapping[str, Any],
) -> dict[str, object]:
    counts = {
        "sources": len(sources),
        "assets": len(assets),
        "by_source": dict(
            sorted(Counter(str(item["source_system_id"]) for item in assets).items())
        ),
    }
    invariants = {
        "metadata_only": True,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
        "all_review_required": True,
        "all_auto_queryable_false": True,
        "all_materialization_tier_zero": True,
    }
    stable_core = {
        "contract_version": CONTRACT_VERSION,
        "sources": list(sources),
        "assets": {
            "path": Path(str(assets_artifact["path"])).name,
            "records": assets_artifact["records"],
            "sha256": assets_artifact["sha256"],
        },
        "errors": {
            "path": Path(str(errors_artifact["path"])).name,
            "records": errors_artifact["records"],
            "sha256": errors_artifact["sha256"],
        },
        "evidence": dict(evidence),
        "counts": counts,
        "invariants": invariants,
    }
    return {
        **stable_core,
        "generated_at": generated_at,
        "registry_sha256": canonical_json_hash(stable_core),
    }


def _annotate_error_dispositions(
    errors: list[dict[str, object]], seeds: Sequence[Mapping[str, Any]]
) -> None:
    seed_status = {int(item["id"]): str(item.get("resolution_status") or "") for item in seeds}
    for error in errors:
        phase = str(error.get("phase") or "")
        code = str(error.get("error_code") or "")
        blocks_catalog = False
        blocks_direct_access = False
        if phase == "icde_oai_probe":
            disposition = "upstream_optional_protocol_unsupported"
        elif phase == "icde_developer_portal_probe":
            disposition = "upstream_optional_developer_host_unavailable"
        elif phase == "priority_seed_resolution":
            status = seed_status.get(int(error.get("seed_id") or 0), "")
            if status.startswith("resolved_"):
                disposition = "source_landing_failure_with_reviewed_recovery"
                blocks_direct_access = status.startswith("resolved_access_gated")
            else:
                disposition = "source_landing_unresolved"
                blocks_catalog = True
                blocks_direct_access = True
        elif phase == "priority_seed_one_hop":
            disposition = "optional_discovered_link_unavailable"
        elif phase.startswith("priority_candidate_"):
            if code == "HTTP_404":
                disposition = "stale_or_method_specific_candidate"
            elif code == "REDIRECT_HOST_NOT_ALLOWED":
                disposition = "candidate_redirect_outside_approved_host"
            else:
                disposition = "bounded_candidate_verification_unavailable"
            blocks_direct_access = True
        else:
            disposition = "upstream_observation_failure"
        error["disposition"] = disposition
        error["blocks_catalog_coverage"] = blocks_catalog
        error["blocks_direct_access"] = blocks_direct_access


def _write_report(path: Path, manifest: Mapping[str, Any]) -> None:
    counts = manifest["counts"]
    failures = manifest["errors_by_code"]
    lines = [
        "# External catalog reconciliation",
        "",
        f"Generated: {manifest['generated_at']}",
        "",
        "## Exact coverage",
        "",
        f"- ICDE GeoNetwork records: {counts['icde_geonetwork_records']}",
        f"- Independent CSW count: {counts.get('icde_csw_exact_count')}",
        f"- Independent sitemap count: {counts.get('icde_sitemap_exact_count')}",
        f"- ICDE geoservice catalogue entries: {counts['icde_geoservice_entries']}",
        f"- Priority source seeds: {counts['priority_seeds']}",
        f"- Resolved metadata assets: {counts['resolved_assets']}",
        f"- Dedupe/review candidates: {counts['dedupe_candidates']}",
        f"- Catalog-coverage-blocking errors: {counts['blocking_catalog_errors']}",
        "",
        "## Boundaries",
        "",
        (
            "No feature rows or dataset payloads were retained. GeoNetwork "
            "contact/user-account fields are excluded. All new assets are tier 0, "
            "review-required, and not auto-queryable. Exact URL equality creates "
            "provenance links, while title equality remains review-only."
        ),
        "",
        "## Errors",
        "",
    ]
    if failures:
        lines.extend(f"- {code}: {count}" for code, count in sorted(failures.items()))
    else:
        lines.append("- None")
    lines.extend(["", "## Error dispositions", ""])
    dispositions = manifest.get("error_dispositions") or {}
    if dispositions:
        lines.extend(f"- {name}: {count}" for name, count in sorted(dispositions.items()))
    else:
        lines.append("- None")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def _run(args: argparse.Namespace) -> dict[str, object]:
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    spool_dir = output_dir / "spool"
    original_seed_rows = list(read_jsonl_gz(args.seed_registry.resolve()))
    seed_rows = _apply_recovery_overrides(
        original_seed_rows, args.recovery_overrides.resolve(strict=False)
    )
    if len(seed_rows) != 72:
        raise ValueError(f"PRIORITY_SEED_COUNT_MISMATCH:{len(seed_rows)}")
    seed_urls = [canonical_public_url(str(item["url"])) for item in seed_rows]
    policies, policy_lookup = _build_policies(seed_urls, include_icde=True)
    client = ManagedHttpClient(
        HostPolicyRegistry(policies), spool_dir, clock=_SystemClock(), max_redirects=4
    )
    context = RunContext(
        trace_id="external-catalog-reconciliation",
        pipeline_run_id=f"external-catalog-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
        package_id="P25",
        idempotency_key=f"external-catalog-{args.run_id}",
        requested_by="release-runner",
    )
    receipts: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    generated_at = utc_now()
    try:
        geonetwork, geonetwork_total = await _harvest_geonetwork(
            client, context, policy_lookup, receipts
        )
        independent_counts = await _independent_icde_counts(
            client, context, policy_lookup, receipts, errors
        )
        await _probe_known_icde_failures(client, context, policy_lookup, receipts, errors)
        geoservices, geoservice_total = await _harvest_geoservices(
            client, context, policy_lookup, receipts
        )
        seeds = await _resolve_seeds(seed_rows, client, context, policy_lookup, receipts, errors)
    finally:
        await client.close()

    await _crawl_seed_landing_pages(seeds, context, spool_dir, receipts, errors)

    existing_locators, socrata_ids, socrata_titles, _ = _load_existing_evidence(
        args.cross_source_registry.resolve(), args.socrata_registry.resolve()
    )
    if not args.skip_candidate_verification:
        await _verify_candidate_urls(
            seeds,
            context,
            spool_dir,
            receipts,
            errors,
            existing_locators,
            socrata_ids,
        )
    resolved_assets, dedupe_candidates = _reconcile_assets(
        geonetwork, geoservices, seeds, existing_locators, socrata_titles
    )
    sources = _registry_sources(seeds)
    evidence = {
        "cross_source_registry_sha256": sha256_file(args.cross_source_registry.resolve()),
        "socrata_registry_sha256": sha256_file(args.socrata_registry.resolve()),
        "priority_seed_registry_sha256": sha256_file(args.seed_registry.resolve()),
        "icde_geonetwork_exact_count": geonetwork_total,
        "icde_geoservice_listing_exact_count": geoservice_total,
        **independent_counts,
    }
    if args.recovery_overrides.is_file():
        evidence["recovery_overrides_sha256"] = sha256_file(args.recovery_overrides.resolve())

    artifacts = {
        "icde_geonetwork": write_jsonl_gz(output_dir / "icde-geonetwork.jsonl.gz", geonetwork),
        "icde_geoservices": write_jsonl_gz(output_dir / "icde-geoservices.jsonl.gz", geoservices),
        "priority_seed_resolutions": write_jsonl_gz(
            output_dir / "priority-seed-resolutions.jsonl.gz", seeds
        ),
        "resolved_assets": write_jsonl_gz(output_dir / "resolved-assets.jsonl.gz", resolved_assets),
        "dedupe_candidates": write_jsonl_gz(
            output_dir / "dedupe-candidates.jsonl.gz", dedupe_candidates
        ),
        "request_receipts": write_jsonl_gz(output_dir / "request-receipts.jsonl.gz", receipts),
    }
    _annotate_error_dispositions(errors, seeds)
    errors_path = output_dir / "errors.jsonl"
    errors_body = "".join(canonical_json_dumps(item) + "\n" for item in errors)
    errors_path.write_text(errors_body, encoding="utf-8")
    artifacts["errors"] = {
        "path": str(errors_path),
        "records": len(errors),
        "sha256": sha256_file(errors_path),
    }
    registry_errors_path = args.registry_errors_output.resolve()
    registry_errors_path.parent.mkdir(parents=True, exist_ok=True)
    registry_errors_path.write_text(errors_body, encoding="utf-8")
    registry_errors_artifact = {
        "path": str(registry_errors_path),
        "records": len(errors),
        "sha256": sha256_file(registry_errors_path),
    }
    artifacts["external_metadata_errors"] = registry_errors_artifact
    registry_artifact = write_jsonl_gz(args.registry_output.resolve(), resolved_assets)
    registry = _build_registry_manifest(
        resolved_assets,
        sources,
        evidence=evidence,
        generated_at=generated_at,
        assets_artifact=registry_artifact,
        errors_artifact=registry_errors_artifact,
    )
    registry_manifest_path = args.registry_manifest_output.resolve()
    registry_manifest_path.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    artifacts["external_metadata_registry"] = registry_artifact
    artifacts["external_metadata_manifest"] = {
        "path": str(registry_manifest_path),
        "records": 1,
        "sha256": sha256_file(registry_manifest_path),
    }
    error_codes = Counter(str(item["error_code"]) for item in errors)
    error_dispositions = Counter(str(item["disposition"]) for item in errors)
    seed_statuses = Counter(str(item["resolution_status"]) for item in seeds)
    candidate_verifications = Counter(
        str(verification.get("status"))
        for seed in seeds
        for candidate in seed.get("candidates") or []
        if isinstance(candidate, Mapping)
        and isinstance((verification := candidate.get("verification")), Mapping)
    )
    counts = {
        "icde_geonetwork_records": len(geonetwork),
        "icde_geoservice_entries": len(geoservices),
        "priority_seeds": len(seeds),
        "resolved_assets": len(resolved_assets),
        "dedupe_candidates": len(dedupe_candidates),
        "request_receipts": len(receipts),
        "errors": len(errors),
        "blocking_catalog_errors": sum(
            1 for item in errors if item.get("blocks_catalog_coverage") is True
        ),
        "icde_csw_exact_count": independent_counts.get("csw_exact_count"),
        "icde_sitemap_exact_count": independent_counts.get("sitemap_exact_count"),
    }
    manifest: dict[str, object] = {
        "contract_version": CONTRACT_VERSION,
        "generated_at": generated_at,
        "run_id": args.run_id,
        "counts": counts,
        "seed_resolution_statuses": dict(sorted(seed_statuses.items())),
        "candidate_verification_statuses": dict(sorted(candidate_verifications.items())),
        "errors_by_code": dict(sorted(error_codes.items())),
        "error_dispositions": dict(sorted(error_dispositions.items())),
        "evidence": evidence,
        "registry_sha256": registry["registry_sha256"],
        "artifacts": artifacts,
        "invariants": registry["invariants"],
    }
    manifest["manifest_sha256"] = canonical_json_hash(manifest)
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _write_report(output_dir / "RECONCILIATION_REPORT.md", manifest)
    return manifest


def _parser() -> argparse.ArgumentParser:
    root = Path(__file__).resolve().parents[2]
    default_seed = root.parent / "col-data-engine" / "colombia-priority-gap-verification.jsonl.gz"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=root / "artifacts" / "external-catalog-reconciliation-20260831",
    )
    parser.add_argument("--seed-registry", type=Path, default=default_seed)
    parser.add_argument(
        "--recovery-overrides",
        type=Path,
        default=(
            root
            / "releases"
            / "native_stack_r1"
            / "data"
            / "priority-source-recovery-overrides.json"
        ),
    )
    parser.add_argument(
        "--cross-source-registry",
        type=Path,
        default=(
            root
            / "artifacts"
            / "registry-resolution-20260830"
            / "bundle"
            / "cross-source-asset-resolution.jsonl.gz"
        ),
    )
    parser.add_argument(
        "--socrata-registry",
        type=Path,
        default=(
            root / "artifacts" / "registry-resolution-20260830" / "live-socrata-catalog.jsonl.gz"
        ),
    )
    parser.add_argument(
        "--registry-output",
        type=Path,
        default=(
            root / "releases" / "native_stack_r1" / "data" / "external-metadata-registry.jsonl.gz"
        ),
    )
    parser.add_argument(
        "--registry-manifest-output",
        type=Path,
        default=(
            root / "releases" / "native_stack_r1" / "data" / "external-metadata-manifest.json"
        ),
    )
    parser.add_argument(
        "--registry-errors-output",
        type=Path,
        default=(root / "releases" / "native_stack_r1" / "data" / "external-metadata-errors.jsonl"),
    )
    parser.add_argument("--run-id", default="20260831")
    parser.add_argument("--skip-candidate-verification", action="store_true")
    return parser


def main() -> None:
    manifest = asyncio.run(_run(_parser().parse_args()))
    print(json.dumps(manifest["counts"], sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
