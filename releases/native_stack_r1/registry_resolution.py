#!/usr/bin/env python3
"""Build exact metadata, access, and ontology-disposition coverage receipts.

The live command performs a Socrata Discovery API deep scroll and refreshes only
new or version-changed datasets.  It never writes sample values: response hashes,
row counts, observed types, and hashed field keys are retained instead.

The build command reconciles that live inventory with the frozen 8,387-dataset
audit and the broader evidence catalog.  A review-required or withdrawn state is
an explicit resolution, not a claim that the source is analytically approved.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import polars as pl

CONTRACT_VERSION = "registry-resolution/1.1.0"
REFRESH_CONTRACT_VERSION = "registry-resolution-refresh/1.2.0"
COUNT_CONTRACT_VERSION = "socrata-exact-count/1.0.0"
SOCRATA_CATALOG_URL = "https://api.us.socrata.com/api/catalog/v1"
SOCRATA_DOMAIN = "www.datos.gov.co"
SOCRATA_PAGE_SIZE = 1_000
USER_AGENT = "cpdi-registry-resolution/1.0"

GOVERNED_METADATA_CLAIMS = (
    "description",
    "columns",
    "category",
    "license",
    "attribution",
    "attribution_link",
    "owner",
)
METADATA_CLAIM_DISPOSITIONS = frozenset(
    {"source_claim_present", "source_claim_absent", "unavailable"}
)
METADATA_KEY_DISPOSITIONS = frozenset({"observed_path", "observed_keyset_hash"})
FIELD_DISPOSITIONS = frozenset(
    {"catalog_only", "insufficient_evidence", "privacy_review", "quality_review", "semantic_review"}
)
CANDIDATE_DISPOSITIONS = FIELD_DISPOSITIONS
JOIN_DISPOSITIONS = frozenset({"insufficient_evidence", "review_required"})
CANONICAL_RIGHT_REFERENCES = {
    "divipola_department_code": {
        "reference_id": "ref:divipola:department:code",
        "reference_kind": "divipola_department_code",
    },
    "divipola_department_name": {
        "reference_id": "ref:divipola:department:name",
        "reference_kind": "divipola_department_name",
    },
    "divipola_municipality_code": {
        "reference_id": "ref:divipola:municipality:code",
        "reference_kind": "divipola_municipality_code",
    },
    "divipola_municipality_name": {
        "reference_id": "ref:divipola:municipality:name",
        "reference_kind": "divipola_municipality_name",
    },
    "divipola_population_center_code": {
        "reference_id": "ref:divipola:population_center:code",
        "reference_kind": "divipola_population_center_code",
    },
    "divipola_population_center_name": {
        "reference_id": "ref:divipola:population_center:name",
        "reference_kind": "divipola_population_center_name",
    },
    "generic_identifier": {
        "reference_id": "ref:generic:identifier",
        "reference_kind": "generic_identifier",
    },
}
ASSET_FAMILY_DISPOSITION = "observed_in_evidence_catalog"

_TRANSIENT_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
_PRIVACY_PARTS = frozenset(
    {
        "apellido",
        "cedula",
        "celular",
        "contacto",
        "correo",
        "direccion",
        "documento",
        "email",
        "identificacion",
        "nombre",
        "persona",
        "phone",
        "telefono",
    }
)
_FOUR_BY_FOUR = re.compile(r"^[A-Za-z0-9]{4}-[A-Za-z0-9]{4}$")


def utc_now() -> str:
    """Return an RFC3339 UTC timestamp."""

    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def canonical_json_bytes(value: object) -> bytes:
    """Serialize a JSON value deterministically."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def canonical_hash(value: object) -> str:
    """Return the SHA-256 hash of deterministic JSON."""

    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    """Hash a file without loading it into memory."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parquet_input(root: Path, table_name: str) -> Path:
    """Resolve one immutable audit table without opening an embedded database."""

    candidate = root / f"{table_name}.parquet" if root.is_dir() else root
    if (
        candidate.name != f"{table_name}.parquet"
        or not candidate.is_file()
        or candidate.is_symlink()
    ):
        raise ValueError(f"AUDIT_PARQUET_INPUT_INVALID:{table_name}")
    return candidate.resolve()


def _audit_scan(root: Path, table_name: str) -> pl.LazyFrame:
    """Lazily scan one producer-exported Parquet evidence table."""

    return pl.scan_parquet(_parquet_input(root, table_name))


def read_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    """Yield objects from one gzip JSONL file."""

    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for ordinal, line in enumerate(handle, start=1):
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"JSONL_PARSE_ERROR:{path.name}:{ordinal}") from error
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_RECORD_NOT_OBJECT:{path.name}:{ordinal}")
            yield value


def write_jsonl_gz(path: Path, rows: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
    """Write deterministic gzip JSONL and return its record count and hash."""

    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in rows:
                    text.write(canonical_json_bytes(dict(row)).decode())
                    text.write("\n")
                    count += 1
    return count, sha256_file(path)


def _resource_id(record: Mapping[str, Any]) -> str:
    resource = record.get("resource")
    resource = resource if isinstance(resource, Mapping) else {}
    value = resource.get("id")
    if not isinstance(value, str) or _FOUR_BY_FOUR.fullmatch(value) is None:
        raise ValueError("SOCRATA_CATALOG_ID_INVALID")
    return value.lower()


def deep_scroll_catalog(
    fetch_page: Callable[[str, int], Mapping[str, Any]],
    *,
    page_size: int = SOCRATA_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int]:
    """Enumerate a Socrata catalog with its ID-based deep-scroll protocol."""

    if not 1 <= page_size <= SOCRATA_PAGE_SIZE:
        raise ValueError("SOCRATA_PAGE_SIZE_INVALID")
    scroll_id = "0"
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    reported_total: int | None = None
    previous_id: str | None = None
    while True:
        document = fetch_page(scroll_id, page_size)
        raw_total = document.get("resultSetSize")
        if not isinstance(raw_total, int) or raw_total < 0:
            raise ValueError("SOCRATA_REPORTED_TOTAL_INVALID")
        if reported_total is not None and raw_total != reported_total:
            raise ValueError("SOCRATA_REPORTED_TOTAL_CHANGED_DURING_SCAN")
        reported_total = raw_total
        page = document.get("results")
        if not isinstance(page, list) or len(page) > page_size:
            raise ValueError("SOCRATA_CATALOG_PAGE_INVALID")
        page_ids: list[str] = []
        for raw in page:
            if not isinstance(raw, dict):
                raise ValueError("SOCRATA_CATALOG_RECORD_INVALID")
            dataset_id = _resource_id(raw)
            if dataset_id in seen:
                raise ValueError("SOCRATA_CATALOG_DUPLICATE_ID")
            if previous_id is not None and dataset_id <= previous_id:
                raise ValueError("SOCRATA_DEEP_SCROLL_ORDER_INVALID")
            previous_id = dataset_id
            seen.add(dataset_id)
            page_ids.append(dataset_id)
            rows.append(raw)
        if len(page) < page_size:
            break
        if not page_ids:
            raise ValueError("SOCRATA_DEEP_SCROLL_DID_NOT_ADVANCE")
        scroll_id = page_ids[-1]
    if reported_total is None or len(rows) != reported_total:
        raise ValueError("SOCRATA_CATALOG_RECONCILIATION_FAILED")
    return rows, reported_total


class SocrataHttpClient:
    """Bounded public Socrata reader with optional credentials and safe retries."""

    def __init__(self, *, timeout_seconds: float = 30, attempts: int = 3) -> None:
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        app_token = os.environ.get("SOCRATA_APP_TOKEN", "").strip()
        if app_token:
            headers["X-App-Token"] = app_token
        key_id = os.environ.get("SOCRATA_API_KEY_ID", "").strip()
        key_secret = os.environ.get("SOCRATA_API_KEY_SECRET", "").strip()
        if bool(key_id) != bool(key_secret):
            raise ValueError("SOCRATA_CREDENTIAL_PAIR_INCOMPLETE")
        if key_id and key_secret:
            encoded = base64.b64encode(f"{key_id}:{key_secret}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"
        self._client = httpx.Client(
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
        )
        self._attempts = attempts

    def close(self) -> None:
        """Close the underlying connection pool."""

        self._client.close()

    def get(self, url: str, *, params: Mapping[str, str] | None = None) -> httpx.Response:
        """GET JSON with bounded transient retries."""

        last_error: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                response = self._client.get(url, params=params)
                if response.status_code not in _TRANSIENT_STATUS:
                    return response
                last_error = RuntimeError(f"HTTP_{response.status_code}")
                if attempt == self._attempts:
                    return response
                retry_after = response.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.isdigit() else float(2 ** (attempt - 1))
                time.sleep(min(delay, 30))
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                last_error = error
                if attempt < self._attempts:
                    time.sleep(min(float(2 ** (attempt - 1)), 30))
        if last_error is None:
            raise RuntimeError("SOCRATA_RETRY_STATE_INVALID")
        raise last_error


def _json_response(response: httpx.Response) -> tuple[Any | None, str | None]:
    response_hash = hashlib.sha256(response.content).hexdigest()
    try:
        return response.json(), response_hash
    except json.JSONDecodeError:
        return None, response_hash


def _privacy_signals(field_name: str) -> list[str]:
    parts = set(re.sub(r"[^a-z0-9]+", "_", field_name.casefold()).split("_"))
    return ["potential_personal_field"] if parts.intersection(_PRIVACY_PARTS) else []


def _observed_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "decimal"
    if isinstance(value, str):
        stripped = value.strip()
        if re.fullmatch(r"[-+]?\d+", stripped):
            return "integer_text"
        if re.fullmatch(r"[-+]?(?:\d+\.\d*|\d*\.\d+)", stripped):
            return "decimal_text"
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.*)?", stripped):
            return "date_text"
        return "text"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _sample_profiles(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    keys = sorted({str(key) for row in rows for key in row})
    profiles: list[dict[str, Any]] = []
    for key in keys:
        values = [row.get(key) for row in rows]
        present = [value for value in values if value is not None]
        profiles.append(
            {
                "field_key_sha256": hashlib.sha256(key.encode()).hexdigest(),
                "non_null_values": len(present),
                "observed_types": sorted({_observed_type(value) for value in present}),
                "distinct_values": len({canonical_hash(value) for value in present}),
            }
        )
    return profiles


def _metadata_key_paths(value: Any, prefix: str = "") -> set[str]:
    """Return observed metadata key paths without retaining metadata values."""

    paths: set[str] = set()
    if isinstance(value, Mapping):
        for raw_key in sorted(value, key=str):
            key = str(raw_key)
            path = f"{prefix}.{key}" if prefix else key
            paths.add(path)
            paths.update(_metadata_key_paths(value[raw_key], path))
    elif isinstance(value, list) and prefix:
        array_prefix = f"{prefix}[]"
        for item in value:
            if isinstance(item, (Mapping, list)):
                paths.update(_metadata_key_paths(item, array_prefix))
    return paths


def _metadata_profile(payload: Mapping[str, Any]) -> dict[str, Any]:
    raw_columns = payload.get("columns")
    raw_columns = raw_columns if isinstance(raw_columns, list) else []
    columns: list[dict[str, Any]] = []
    for ordinal, raw in enumerate(raw_columns):
        if not isinstance(raw, Mapping):
            continue
        field_name = str(raw.get("fieldName") or raw.get("name") or f"ordinal:{ordinal}")
        columns.append(
            {
                "field_key_sha256": hashlib.sha256(field_name.encode()).hexdigest(),
                "declared_type": str(raw.get("dataTypeName") or "unknown").casefold(),
                "privacy_signals": _privacy_signals(field_name),
            }
        )

    def present(value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, (list, tuple, dict)):
            return bool(value)
        return True

    missing_claims: list[str] = []
    for claim, aliases in (
        ("description", ("description",)),
        ("columns", ("columns",)),
        ("category", ("category",)),
        ("license", ("license", "licenseId")),
        ("attribution", ("attribution",)),
        ("attribution_link", ("attributionLink", "attribution_link")),
        ("owner", ("owner",)),
    ):
        if not any(present(payload.get(alias)) for alias in aliases):
            missing_claims.append(claim)
    keyset = sorted(str(key) for key in payload)
    key_paths = sorted(_metadata_key_paths(payload))
    return {
        "column_count": len(columns),
        "columns": columns,
        "metadata_key_count": len(keyset),
        "metadata_keyset_sha256": canonical_hash(keyset),
        "metadata_key_path_count": len(key_paths),
        "metadata_key_disposition_coverage": "full_observed_paths",
        "metadata_key_dispositions": [
            {
                "key_hash": hashlib.sha256(path.encode()).hexdigest(),
                "hash_kind": "key_path",
                "disposition": "observed_path",
            }
            for path in key_paths
        ],
        "missing_claims": missing_claims,
    }


def _metadata_key_dispositions(
    profile: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], str]:
    """Normalize full path evidence or retain only an observed aggregate hash."""

    entries = profile.get("metadata_key_dispositions")
    if isinstance(entries, list) and entries:
        normalized = [dict(entry) for entry in entries if isinstance(entry, Mapping)]
        if len(normalized) == len(entries):
            return normalized, "full_observed_paths"
    keyset_hash = profile.get("metadata_keyset_sha256")
    if isinstance(keyset_hash, str) and re.fullmatch(r"[0-9a-f]{64}", keyset_hash):
        return [
            {
                "key_hash": keyset_hash,
                "hash_kind": "keyset",
                "disposition": "observed_keyset_hash",
            }
        ], "observed_keyset_hash_only"
    return [], "unavailable"


def _metadata_claim_dispositions(
    metadata_status: str, missing_claims: Sequence[str]
) -> list[dict[str, str]]:
    """Give every governed claim an explicit source-preserving disposition."""

    missing = set(missing_claims)
    return [
        {
            "claim": claim,
            "disposition": (
                "source_claim_absent"
                if claim in missing
                else "unavailable"
                if metadata_status == "gap"
                else "source_claim_present"
            ),
        }
        for claim in GOVERNED_METADATA_CLAIMS
    ]


def _catalog_profile(payload: Mapping[str, Any]) -> dict[str, Any]:
    resource = payload.get("resource")
    resource = resource if isinstance(resource, Mapping) else {}
    keys = sorted(str(key) for key in resource)
    return {
        "resource_key_count": len(keys),
        "resource_keyset_sha256": canonical_hash(keys),
    }


def _safe_failure(error: Exception) -> dict[str, Any]:
    status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
    return {
        "status": "error",
        "http_status": status,
        "error_type": type(error).__name__,
    }


def _checkpoint_matches(
    record: Mapping[str, Any] | None,
    *,
    catalog_record_sha256: str,
    reasons: Sequence[str],
) -> bool:
    return bool(
        record
        and record.get("catalog_record_sha256") == catalog_record_sha256
        and record.get("refresh_reasons") == sorted(set(reasons))
    )


def _refresh_dataset(
    client: SocrataHttpClient,
    dataset_id: str,
    catalog_record: Mapping[str, Any],
    reasons: Sequence[str],
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    catalog_record_sha256 = canonical_hash(catalog_record)
    reusable = _checkpoint_matches(
        previous,
        catalog_record_sha256=catalog_record_sha256,
        reasons=reasons,
    )
    record: dict[str, Any] = {
        "dataset_id": dataset_id,
        "refresh_contract_version": REFRESH_CONTRACT_VERSION,
        "catalog_record_sha256": catalog_record_sha256,
        "refresh_reasons": sorted(set(reasons)),
        "retrieved_at": utc_now(),
        "raw_sample_values_retained": False,
        "checkpoint_reused": reusable,
    }
    needs_metadata = bool({"new", "metadata_changed"}.intersection(reasons))
    needs_sample = bool({"new", "data_changed", "recheck"}.intersection(reasons))
    if needs_metadata:
        prior_metadata = previous.get("metadata") if reusable and previous else None
        if (
            isinstance(prior_metadata, Mapping)
            and prior_metadata.get("status") == "ok"
            and isinstance(prior_metadata.get("missing_claims"), list)
            and isinstance(prior_metadata.get("metadata_keyset_sha256"), str)
        ):
            record["metadata"] = dict(prior_metadata)
        else:
            try:
                response = client.get(f"https://{SOCRATA_DOMAIN}/api/views/{dataset_id}")
                payload, response_hash = _json_response(response)
                if response.status_code == 200 and isinstance(payload, Mapping):
                    record["metadata"] = {
                        "status": "ok",
                        "http_status": 200,
                        "response_sha256": response_hash,
                        **_metadata_profile(payload),
                    }
                else:
                    record["metadata"] = {
                        "status": "error",
                        "http_status": response.status_code,
                        "response_sha256": response_hash,
                    }
            except Exception as error:
                record["metadata"] = _safe_failure(error)
    else:
        record["metadata"] = {"status": "not_requested"}
    if needs_sample:
        prior_sample = previous.get("sample") if reusable and previous else None
        if isinstance(prior_sample, Mapping) and prior_sample.get("status") == "ok":
            record["sample"] = dict(prior_sample)
        else:
            try:
                response = client.get(
                    f"https://{SOCRATA_DOMAIN}/resource/{dataset_id}.json",
                    params={"$limit": "3", "$order": ":id"},
                )
                payload, response_hash = _json_response(response)
                if (
                    response.status_code == 200
                    and isinstance(payload, list)
                    and all(isinstance(item, Mapping) for item in payload)
                ):
                    sample_rows = [dict(item) for item in payload]
                    record["sample"] = {
                        "status": "ok",
                        "http_status": 200,
                        "response_sha256": response_hash,
                        "row_count": len(sample_rows),
                        "fields": _sample_profiles(sample_rows),
                    }
                else:
                    record["sample"] = {
                        "status": "error",
                        "http_status": response.status_code,
                        "response_sha256": response_hash,
                    }
            except Exception as error:
                record["sample"] = _safe_failure(error)
    else:
        record["sample"] = {"status": "not_requested"}
    record["count"] = {
        "status": "not_requested",
        "disposition": "delegated_to_revision_checked_exact_count_snapshot",
    }
    return record


def _read_checkpoint(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _write_checkpoint(path: Path, record: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(canonical_json_bytes(dict(record)) + b"\n")
    temporary.replace(path)


def _version_token(record: Mapping[str, Any], key: str) -> str | None:
    resource = record.get("resource")
    resource = resource if isinstance(resource, Mapping) else {}
    aliases = {
        "metadata": ("metadata_updated_at", "metadataUpdatedAt", "updatedAt"),
        "data": ("data_updated_at", "dataUpdatedAt"),
    }[key]
    for alias in aliases:
        value = resource.get(alias)
        if isinstance(value, str) and value:
            return value
    return None


def _baseline_catalog_index(path: Path) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for record in read_jsonl_gz(path):
        dataset_id = str(record.get("dataset_id") or "").lower()
        if _FOUR_BY_FOUR.fullmatch(dataset_id) is None or dataset_id in index:
            raise ValueError("SOCRATA_BASELINE_ID_INVALID_OR_DUPLICATE")
        catalog = record.get("catalog")
        if not isinstance(catalog, Mapping):
            raise ValueError("SOCRATA_BASELINE_CATALOG_MISSING")
        complete = bool(
            record.get("ok") is True
            and isinstance(record.get("metadata"), Mapping)
            and isinstance(record.get("rows"), list)
        )
        index[dataset_id] = {
            "catalog": dict(catalog),
            "complete": complete,
            "record_sha256": canonical_hash(record),
            "metadata_sha256": canonical_hash(record.get("metadata")),
            "sample_sha256": canonical_hash(record.get("rows")),
            "sample_row_count": len(record.get("rows") or []),
            "retrieved_at": record.get("retrieved_at"),
            "metadata_profile": _metadata_profile(
                record.get("metadata") if isinstance(record.get("metadata"), Mapping) else {}
            ),
        }
    return index


def scan_live_socrata(
    *,
    baseline_path: Path,
    output_dir: Path,
    recheck_ids: Sequence[str] = (),
    workers: int = 2,
    timeout_seconds: float = 30,
    attempts: int = 3,
) -> dict[str, Any]:
    """Deep-scroll the live catalog and refresh every new/changed/recheck ID."""

    if not 1 <= workers <= 4:
        raise ValueError("SOCRATA_WORKER_BOUND_INVALID")
    if not 5 <= timeout_seconds <= 120:
        raise ValueError("SOCRATA_TIMEOUT_BOUND_INVALID")
    if not 1 <= attempts <= 5:
        raise ValueError("SOCRATA_ATTEMPT_BOUND_INVALID")
    baseline = _baseline_catalog_index(baseline_path)
    client = SocrataHttpClient(timeout_seconds=timeout_seconds, attempts=attempts)

    def fetch_page(scroll_id: str, limit: int) -> Mapping[str, Any]:
        response = client.get(
            SOCRATA_CATALOG_URL,
            params={
                "domains": SOCRATA_DOMAIN,
                "search_context": SOCRATA_DOMAIN,
                "only": "datasets",
                "scroll_id": scroll_id,
                "limit": str(limit),
            },
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping):
            raise ValueError("SOCRATA_CATALOG_RESPONSE_INVALID")
        return payload

    try:
        live_rows, reported_total = deep_scroll_catalog(fetch_page)
        live = {_resource_id(row): row for row in live_rows}
        output_dir.mkdir(parents=True, exist_ok=True)
        live_path = output_dir / "live-socrata-catalog.jsonl.gz"
        live_count, live_hash = write_jsonl_gz(live_path, live_rows)
        reasons_by_id: dict[str, set[str]] = defaultdict(set)
        for dataset_id, record in live.items():
            previous = baseline.get(dataset_id)
            if previous is None:
                reasons_by_id[dataset_id].add("new")
                continue
            prior_catalog = previous["catalog"]
            if _version_token(record, "metadata") != _version_token(prior_catalog, "metadata"):
                reasons_by_id[dataset_id].add("metadata_changed")
            if _version_token(record, "data") != _version_token(prior_catalog, "data"):
                reasons_by_id[dataset_id].add("data_changed")
        for dataset_id in recheck_ids:
            normalized = dataset_id.lower()
            if _FOUR_BY_FOUR.fullmatch(normalized) is None:
                raise ValueError("SOCRATA_RECHECK_ID_INVALID")
            if normalized in live:
                reasons_by_id[normalized].add("recheck")
        refresh_ids = sorted(reasons_by_id)
        refresh_rows: list[dict[str, Any]] = []
        checkpoint_dir = output_dir / "refresh-checkpoint"
        checkpoints = {
            dataset_id: _read_checkpoint(checkpoint_dir / f"{dataset_id}.json")
            for dataset_id in refresh_ids
        }
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    _refresh_dataset,
                    client,
                    dataset_id,
                    live[dataset_id],
                    sorted(reasons_by_id[dataset_id]),
                    checkpoints[dataset_id],
                ): dataset_id
                for dataset_id in refresh_ids
            }
            for future in as_completed(futures):
                record = future.result()
                refresh_rows.append(record)
                dataset_id = str(record["dataset_id"])
                _write_checkpoint(checkpoint_dir / f"{dataset_id}.json", record)
                completed = len(refresh_rows)
                if completed == len(refresh_ids) or completed % 25 == 0:
                    print(
                        f"SOCRATA_REFRESH_PROGRESS {completed}/{len(refresh_ids)}",
                        flush=True,
                    )
        refresh_rows.sort(key=lambda row: str(row["dataset_id"]))
    finally:
        client.close()

    refresh_path = output_dir / "live-socrata-refresh.jsonl.gz"
    refresh_count, refresh_hash = write_jsonl_gz(refresh_path, refresh_rows)
    error_rows = [
        {
            "contract_version": REFRESH_CONTRACT_VERSION,
            "dataset_id": record["dataset_id"],
            "stage": stage,
            "refresh_reasons": record["refresh_reasons"],
            "http_status": value.get("http_status"),
            "error_type": value.get("error_type"),
            "retrieved_at": record["retrieved_at"],
            "raw_response_retained": False,
        }
        for record in refresh_rows
        for stage in ("metadata", "sample", "count")
        if isinstance((value := record.get(stage)), Mapping) and value.get("status") == "error"
    ]
    error_path = output_dir / "live-socrata-errors.jsonl.gz"
    error_count, error_hash = write_jsonl_gz(error_path, error_rows)
    live_ids = {_resource_id(row) for row in live_rows}
    manifest = {
        "contract_version": CONTRACT_VERSION,
        "status": "pass",
        "observed_at": utc_now(),
        "source_root": SOCRATA_CATALOG_URL,
        "source_domain": SOCRATA_DOMAIN,
        "pagination": "resource_id_deep_scroll",
        "reported_total": reported_total,
        "live_count": live_count,
        "baseline_count": len(baseline),
        "added_ids": sorted(live_ids - set(baseline)),
        "withdrawn_ids": sorted(set(baseline) - live_ids),
        "refresh_count": refresh_count,
        "error_count": error_count,
        "error_stage_counts": dict(sorted(Counter(row["stage"] for row in error_rows).items())),
        "checkpoint_reused_count": sum(
            bool(record.get("checkpoint_reused")) for record in refresh_rows
        ),
        "request_policy": {
            "workers": workers,
            "timeout_seconds": timeout_seconds,
            "attempts": attempts,
        },
        "refresh_reason_counts": dict(
            sorted(
                Counter(
                    reason for reasons in reasons_by_id.values() for reason in sorted(reasons)
                ).items()
            )
        ),
        "outputs": {
            live_path.name: {"sha256": live_hash, "records": live_count},
            refresh_path.name: {"sha256": refresh_hash, "records": refresh_count},
            error_path.name: {"sha256": error_hash, "records": error_count},
        },
        "baseline_sha256": sha256_file(baseline_path),
        "raw_sample_values_retained": False,
    }
    manifest_path = output_dir / "live-socrata-manifest.json"
    manifest_path.write_bytes(canonical_json_bytes(manifest) + b"\n")
    return manifest


def _load_unique(path: Path, key: str) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for record in read_jsonl_gz(path):
        value = str(record.get(key) or "")
        if not value or value in index:
            raise ValueError(f"JSONL_KEY_INVALID_OR_DUPLICATE:{path.name}:{key}")
        index[value] = record
    return index


def _canonical_dataset_id(source_dataset_id: str) -> str:
    value = source_dataset_id.casefold().strip()
    if _FOUR_BY_FOUR.fullmatch(value) is None:
        raise ValueError("CANONICAL_SOURCE_DATASET_ID_INVALID")
    return f"datos_gov_co:{value}"


def _candidate_disposition(source: Mapping[str, Any]) -> str:
    """Derive a review-only disposition without treating machine output as approval."""

    declared = source.get("semantic_disposition")
    if declared in CANDIDATE_DISPOSITIONS:
        return str(declared)
    if declared in {"semantic_review_required", "use_case_candidate"}:
        return "semantic_review"
    if declared not in (None, ""):
        raise ValueError("CANDIDATE_SEMANTIC_DISPOSITION_INVALID")
    if source.get("candidate_type") == "privacy_signal":
        return "privacy_review"
    evidence_count = source.get("evidence_count")
    if not isinstance(evidence_count, int) or evidence_count <= 0:
        return "insufficient_evidence"
    if source.get("trust_class") == "source_claim_untrusted":
        return "quality_review"
    return "semantic_review"


def _canonical_candidate_id(
    source: Mapping[str, Any], canonical_dataset: str, canonical_field: str
) -> str:
    source_id = source.get("candidate_id") or source.get("source_candidate_id_untrusted")
    if not isinstance(source_id, str) or not source_id:
        raise ValueError("SOURCE_CANDIDATE_ID_MISSING")
    identity = {
        "source_candidate_id": source_id,
        "dataset_id": canonical_dataset,
        "field_id": canonical_field,
        "candidate_type": source.get("candidate_type"),
        "canonical_value": source.get("canonical_value"),
        "evidence_hash": source.get("evidence_hash"),
    }
    return f"candidate:{canonical_hash(identity)}"


def _canonical_right_reference(value: Any) -> dict[str, str]:
    if isinstance(value, Mapping):
        kind = value.get("reference_kind")
    else:
        kind = value
    if not isinstance(kind, str) or kind not in CANONICAL_RIGHT_REFERENCES:
        raise ValueError("JOIN_RIGHT_REFERENCE_INVALID")
    return dict(CANONICAL_RIGHT_REFERENCES[kind])


def _join_disposition(source: Mapping[str, Any]) -> str:
    declared = source.get("join_disposition")
    if declared in JOIN_DISPOSITIONS:
        return str(declared)
    if declared not in (None, ""):
        raise ValueError("JOIN_DISPOSITION_INVALID")
    tested_count = source.get("tested_count")
    return (
        "review_required"
        if isinstance(tested_count, int) and tested_count > 0
        else "insufficient_evidence"
    )


def _canonical_join_id(
    source: Mapping[str, Any],
    canonical_dataset: str,
    canonical_field: str,
    right_reference: Mapping[str, str],
) -> str:
    source_id = source.get("join_id") or source.get("source_join_id_untrusted")
    if not isinstance(source_id, str) or not source_id:
        raise ValueError("SOURCE_JOIN_ID_MISSING")
    identity = {
        "source_join_id": source_id,
        "left_dataset_id": canonical_dataset,
        "left_field_id": canonical_field,
        "right_reference": dict(right_reference),
        "join_kind": source.get("join_kind"),
        "evidence_hash": source.get("evidence_hash"),
    }
    return f"join:{canonical_hash(identity)}"


def _canonicalize_normalized_outputs(
    *,
    normalized_datasets_path: Path,
    normalized_fields_path: Path,
    semantic_candidates_path: Path,
    joins_path: Path,
    issues_path: Path,
    output_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    """Rewrite every normalized reference to the contract's canonical ID form."""

    output_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, dict[str, Any]] = {}
    dataset_ids: set[str] = set()
    legacy_dataset_mismatches = 0

    def canonical_datasets() -> Iterable[dict[str, Any]]:
        nonlocal legacy_dataset_mismatches
        for source in read_jsonl_gz(normalized_datasets_path):
            source_dataset_id = str(source.get("dataset_id") or "").casefold()
            canonical = _canonical_dataset_id(source_dataset_id)
            if source.get("dataset_id") != canonical:
                legacy_dataset_mismatches += 1
            declared = source.get("canonical_dataset_id")
            if declared is not None and declared != canonical:
                raise ValueError("DECLARED_CANONICAL_DATASET_ID_MISMATCH")
            if canonical in dataset_ids:
                raise ValueError("CANONICAL_DATASET_ID_DUPLICATE")
            dataset_ids.add(canonical)
            yield {
                **source,
                "source_dataset_id": source_dataset_id,
                "legacy_dataset_id": source.get("dataset_id"),
                "dataset_id": canonical,
                "canonical_dataset_id": canonical,
                "contract_version": CONTRACT_VERSION,
                "review_required": True,
                "auto_usable": False,
            }

    filename = "canonical-normalized-datasets.jsonl.gz"
    count, digest = write_jsonl_gz(output_dir / filename, canonical_datasets())
    outputs[filename] = {"records": count, "sha256": digest}

    field_id_map: dict[str, str] = {}
    canonical_field_ids: set[str] = set()

    def canonical_fields() -> Iterable[dict[str, Any]]:
        for source in read_jsonl_gz(normalized_fields_path):
            source_dataset_id = str(source.get("dataset_id") or "").casefold()
            canonical_dataset = _canonical_dataset_id(source_dataset_id)
            if canonical_dataset not in dataset_ids:
                raise ValueError("CANONICAL_FIELD_DATASET_UNKNOWN")
            legacy_field_id = str(source.get("field_id") or "")
            field_key = str(source.get("source_field_key_sha256") or "")
            if not legacy_field_id or re.fullmatch(r"[0-9a-f]{64}", field_key) is None:
                raise ValueError("CANONICAL_FIELD_SOURCE_INVALID")
            canonical_field = f"field:{canonical_dataset}:{field_key}"
            if legacy_field_id in field_id_map or canonical_field in canonical_field_ids:
                raise ValueError("CANONICAL_FIELD_ID_DUPLICATE")
            field_id_map[legacy_field_id] = canonical_field
            canonical_field_ids.add(canonical_field)
            declared_disposition = source.get("semantic_disposition")
            if declared_disposition in FIELD_DISPOSITIONS:
                field_disposition = str(declared_disposition)
            elif declared_disposition in (None, ""):
                field_disposition = _field_disposition(
                    source, candidate_count=0, join_count=0, issue_count=0
                )
            else:
                raise ValueError("CANONICAL_FIELD_DISPOSITION_INVALID")
            yield {
                **source,
                "source_dataset_id": source_dataset_id,
                "legacy_dataset_id": source.get("dataset_id"),
                "dataset_id": canonical_dataset,
                "legacy_field_id": legacy_field_id,
                "field_id": canonical_field,
                "semantic_disposition": field_disposition,
                "contract_version": CONTRACT_VERSION,
                "review_required": True,
                "auto_usable": False,
            }

    filename = "canonical-normalized-fields.jsonl.gz"
    count, digest = write_jsonl_gz(output_dir / filename, canonical_fields())
    outputs[filename] = {"records": count, "sha256": digest}

    reference_gaps = 0

    def canonical_candidates() -> Iterable[dict[str, Any]]:
        nonlocal reference_gaps
        candidate_ids: set[str] = set()
        for source in read_jsonl_gz(semantic_candidates_path):
            source_dataset_id = str(source.get("dataset_id") or "").casefold()
            canonical_dataset = _canonical_dataset_id(source_dataset_id)
            legacy_field_id = str(source.get("field_id") or "")
            canonical_field = field_id_map.get(legacy_field_id) if legacy_field_id else ""
            if canonical_field and not canonical_field.startswith(f"field:{canonical_dataset}:"):
                canonical_field = ""
                reference_gaps += 1
            if canonical_dataset not in dataset_ids or (legacy_field_id and not canonical_field):
                reference_gaps += 1
            candidate_id = _canonical_candidate_id(source, canonical_dataset, canonical_field)
            if candidate_id in candidate_ids:
                raise ValueError("CANONICAL_CANDIDATE_ID_DUPLICATE")
            candidate_ids.add(candidate_id)
            yield {
                **source,
                "source_dataset_id": source_dataset_id,
                "legacy_dataset_id": source.get("dataset_id"),
                "dataset_id": canonical_dataset,
                "legacy_field_id": legacy_field_id,
                "field_id": canonical_field or "",
                "source_candidate_id_untrusted": source.get("source_candidate_id_untrusted")
                or source.get("candidate_id"),
                "candidate_id": candidate_id,
                "canonical_candidate_id": candidate_id,
                "semantic_disposition": _candidate_disposition(source),
                "contract_version": CONTRACT_VERSION,
                "review_required": True,
                "auto_usable": False,
            }

    filename = "canonical-normalized-semantic-candidates.jsonl.gz"
    count, digest = write_jsonl_gz(output_dir / filename, canonical_candidates())
    outputs[filename] = {"records": count, "sha256": digest}

    def canonical_joins() -> Iterable[dict[str, Any]]:
        nonlocal reference_gaps
        join_ids: set[str] = set()
        for source in read_jsonl_gz(joins_path):
            source_dataset_id = str(source.get("left_dataset_id") or "").casefold()
            canonical_dataset = _canonical_dataset_id(source_dataset_id)
            legacy_field_id = str(source.get("left_field_id") or "")
            canonical_field = field_id_map.get(legacy_field_id)
            if canonical_field and not canonical_field.startswith(f"field:{canonical_dataset}:"):
                canonical_field = None
                reference_gaps += 1
            if canonical_dataset not in dataset_ids or canonical_field is None:
                reference_gaps += 1
            right_reference = _canonical_right_reference(source.get("right_reference"))
            if source.get("reviewed") is True:
                raise ValueError("EXPLICIT_JOIN_REVIEW_NOT_ALLOWED")
            join_id = _canonical_join_id(
                source,
                canonical_dataset,
                canonical_field or "",
                right_reference,
            )
            if join_id in join_ids:
                raise ValueError("CANONICAL_JOIN_ID_DUPLICATE")
            join_ids.add(join_id)
            yield {
                **source,
                "source_left_dataset_id": source_dataset_id,
                "legacy_left_dataset_id": source.get("left_dataset_id"),
                "left_dataset_id": canonical_dataset,
                "legacy_left_field_id": legacy_field_id,
                "left_field_id": canonical_field or "",
                "source_join_id_untrusted": source.get("source_join_id_untrusted")
                or source.get("join_id"),
                "join_id": join_id,
                "canonical_join_id": join_id,
                "right_reference": right_reference,
                "join_disposition": _join_disposition(source),
                "reviewed": False,
                "contract_version": CONTRACT_VERSION,
                "review_required": True,
                "auto_usable": False,
            }

    filename = "canonical-normalized-joins.jsonl.gz"
    count, digest = write_jsonl_gz(output_dir / filename, canonical_joins())
    outputs[filename] = {"records": count, "sha256": digest}

    def canonical_issues() -> Iterable[dict[str, Any]]:
        nonlocal reference_gaps
        for source in read_jsonl_gz(issues_path):
            source_dataset_id = str(source.get("dataset_id") or "").casefold()
            canonical_dataset = _canonical_dataset_id(source_dataset_id)
            legacy_field_id = str(source.get("field_id") or "")
            canonical_field = field_id_map.get(legacy_field_id) if legacy_field_id else ""
            if canonical_dataset not in dataset_ids or (legacy_field_id and not canonical_field):
                reference_gaps += 1
            yield {
                **source,
                "source_dataset_id": source_dataset_id,
                "legacy_dataset_id": source.get("dataset_id"),
                "dataset_id": canonical_dataset,
                "legacy_field_id": legacy_field_id,
                "field_id": canonical_field or "",
                "contract_version": CONTRACT_VERSION,
                "review_required": True,
                "auto_usable": False,
            }

    filename = "canonical-normalization-issues.jsonl.gz"
    count, digest = write_jsonl_gz(output_dir / filename, canonical_issues())
    outputs[filename] = {"records": count, "sha256": digest}
    return outputs, {
        "legacy_dataset_id_contract_mismatches": legacy_dataset_mismatches,
        "canonicalized_dataset_records": len(dataset_ids),
        "canonicalized_field_records": len(field_id_map),
        "canonicalized_semantic_candidate_records": outputs[
            "canonical-normalized-semantic-candidates.jsonl.gz"
        ]["records"],
        "canonicalized_join_records": outputs["canonical-normalized-joins.jsonl.gz"]["records"],
        "canonicalized_issue_records": outputs["canonical-normalization-issues.jsonl.gz"][
            "records"
        ],
        "canonicalization_reference_gaps": reference_gaps,
    }


def _ontology_evidence(path: Path) -> dict[str, dict[str, Any]]:
    rows = (
        _audit_scan(path, "evidence")
        .filter(pl.col("subject_object_id").str.starts_with("dataset:socrata:"))
        .select(
            "subject_object_id",
            "status",
            "response_sha256",
            "rows_observed",
            "raw_values_retained",
            "observed_at",
        )
        .sort("subject_object_id")
        .collect()
        .iter_rows()
    )
    result: dict[str, dict[str, Any]] = {}
    for subject, status, response_hash, rows_observed, raw_retained, observed_at in rows:
        dataset_id = str(subject).rsplit(":", 1)[-1]
        if dataset_id in result:
            raise ValueError("ONTOLOGY_EVIDENCE_DUPLICATE")
        result[dataset_id] = {
            "status": status,
            "response_sha256": response_hash,
            "rows_observed": rows_observed,
            "raw_values_retained": raw_retained,
            "observed_at": (
                observed_at.isoformat() if hasattr(observed_at, "isoformat") else str(observed_at)
            ),
        }
    return result


def _ontology_policy_corrections(
    path: Path, *, resolved_dataset_ids: set[str]
) -> tuple[list[dict[str, Any]], int]:
    """Override legacy source-observation objects that were marked auto-usable."""

    rows = (
        _audit_scan(path, "objects")
        .filter(
            (pl.col("object_type") == "Dataset")
            & (pl.col("trust_class") == "source_observation")
            & pl.col("auto_usable")
        )
        .select("object_id", "object_type", "layer", "state", "trust_class")
        .sort("object_id")
        .collect()
        .iter_rows()
    )
    corrections: list[dict[str, Any]] = []
    unresolved = 0
    for object_id, object_type, layer, state, trust_class in rows:
        dataset_id = str(object_id).rsplit(":", 1)[-1].casefold()
        covered = dataset_id in resolved_dataset_ids
        unresolved += not covered
        corrections.append(
            {
                "contract_version": CONTRACT_VERSION,
                "object_id": str(object_id),
                "dataset_id": _canonical_dataset_id(dataset_id),
                "source_dataset_id": dataset_id,
                "object_type": object_type,
                "layer": layer,
                "legacy_state": state,
                "legacy_trust_class": trust_class,
                "legacy_auto_usable": True,
                "authoritative_auto_usable": False,
                "authoritative_review_required": True,
                "correction_code": "SOURCE_OBSERVATION_REQUIRES_REVIEW",
                "resolution_ledger_covered": covered,
            }
        )
    return corrections, unresolved


def _refresh_ok(record: Mapping[str, Any] | None, part: str) -> bool:
    if record is None:
        return False
    value = record.get(part)
    return isinstance(value, Mapping) and value.get("status") == "ok"


def _socrata_resolution_rows(
    baseline: Mapping[str, Mapping[str, Any]],
    live: Mapping[str, Mapping[str, Any]],
    refresh: Mapping[str, Mapping[str, Any]],
    metadata_snapshots: Mapping[str, Mapping[str, Any]],
    count_receipts: Mapping[str, Mapping[str, Any]],
    normalized: Mapping[str, Mapping[str, Any]],
    ontology: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for dataset_id in sorted(set(baseline) | set(live)):
        current = dataset_id in live
        previous = baseline.get(dataset_id)
        current_catalog = live.get(dataset_id)
        refreshed = refresh.get(dataset_id)
        metadata_snapshot = metadata_snapshots.get(dataset_id)
        count_receipt = count_receipts.get(dataset_id)
        normalized_record = normalized.get(dataset_id)
        ontology_record = ontology.get(dataset_id)
        prior_evidence_status = (
            str(normalized_record.get("evidence_status") or "unknown")
            if normalized_record
            else "unknown"
        )
        data_same = bool(
            previous
            and current_catalog
            and _version_token(previous["catalog"], "data")
            == _version_token(current_catalog, "data")
        )
        if not current:
            metadata_status = "historical_complete" if previous and previous["complete"] else "gap"
            sample_status = metadata_status
            access_state = "withdrawn_from_live_catalog"
        else:
            metadata_status = (
                "current_source_snapshot" if isinstance(metadata_snapshot, Mapping) else "gap"
            )
            sample_status = (
                "refreshed"
                if _refresh_ok(refreshed, "sample")
                else "current_version_unchanged"
                if previous and previous["complete"] and data_same
                else "gap"
            )
            access_state = (
                "live_queryable"
                if _refresh_ok(refreshed, "sample")
                else "recently_queryable_current_version"
                if sample_status == "current_version_unchanged"
                else "blocked"
            )
        if normalized_record is not None:
            ontology_disposition = str(
                normalized_record.get("semantic_disposition") or "review_required"
            )
            ontology_status = "normalized_snapshot"
        elif current and _refresh_ok(refreshed, "metadata") and _refresh_ok(refreshed, "sample"):
            ontology_disposition = "semantic_review_required"
            ontology_status = "live_delta_structurally_profiled"
        elif not current and previous is not None:
            ontology_disposition = "historical_catalog_only"
            ontology_status = "withdrawn"
        else:
            ontology_disposition = "insufficient_evidence"
            ontology_status = "gap"
        recovery_required = current and prior_evidence_status in {"partial", "blocked"}
        count_available = bool(
            current
            and isinstance(count_receipt, Mapping)
            and count_receipt.get("contract_version") == COUNT_CONTRACT_VERSION
            and count_receipt.get("status") == "exact"
            and isinstance(count_receipt.get("row_count"), int)
            and not isinstance(count_receipt.get("row_count"), bool)
            and int(count_receipt["row_count"]) >= 0
            and isinstance(count_receipt.get("count_response_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", str(count_receipt["count_response_sha256"]))
            and count_receipt.get("revision_disposition")
            == "count_observed_at_or_after_catalog_data_revision"
        )
        recovery_complete = bool(_refresh_ok(refreshed, "sample"))
        if current and isinstance(metadata_snapshot, Mapping):
            raw_metadata = metadata_snapshot.get("metadata")
            metadata_profile = (
                _metadata_profile(raw_metadata) if isinstance(raw_metadata, Mapping) else {}
            )
        elif _refresh_ok(refreshed, "metadata"):
            metadata_profile = dict(refreshed.get("metadata", {}))
        elif previous:
            metadata_profile = dict(previous.get("metadata_profile", {}))
        else:
            metadata_profile = {}
        catalog_profile = _catalog_profile(
            current_catalog
            if isinstance(current_catalog, Mapping)
            else previous.get("catalog", {})
            if previous
            else {}
        )
        missing_metadata_claims = sorted(metadata_profile.get("missing_claims") or [])
        metadata_key_dispositions, metadata_key_disposition_coverage = _metadata_key_dispositions(
            metadata_profile
        )
        resolved = (
            metadata_status != "gap"
            and sample_status != "gap"
            and access_state != "blocked"
            and ontology_status != "gap"
            and (not recovery_required or recovery_complete)
            and (not current or count_available)
        )
        rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "dataset_id": _canonical_dataset_id(dataset_id),
                "source_dataset_id": dataset_id,
                "current": current,
                "inventory_state": "current" if current else "withdrawn",
                "metadata_status": metadata_status,
                "metadata_evidence_sha256": (
                    metadata_snapshot.get("metadata_response_sha256")
                    if current and isinstance(metadata_snapshot, Mapping)
                    else refreshed.get("metadata", {}).get("response_sha256")
                    if _refresh_ok(refreshed, "metadata")
                    else previous.get("metadata_sha256")
                    if previous
                    else None
                ),
                "metadata_key_count": metadata_profile.get("metadata_key_count"),
                "metadata_keyset_sha256": metadata_profile.get("metadata_keyset_sha256"),
                "metadata_column_count": metadata_profile.get("column_count"),
                "metadata_missing_claims": missing_metadata_claims,
                "metadata_claim_dispositions": _metadata_claim_dispositions(
                    metadata_status, missing_metadata_claims
                ),
                "metadata_key_path_count": metadata_profile.get("metadata_key_path_count"),
                "metadata_key_disposition_coverage": metadata_key_disposition_coverage,
                "metadata_key_dispositions": metadata_key_dispositions,
                "metadata_completeness": (
                    "source_payload_present_with_explicit_claim_absences"
                    if missing_metadata_claims
                    else "source_payload_present"
                    if metadata_status != "gap"
                    else "unavailable"
                ),
                **catalog_profile,
                "sample_status": sample_status,
                "sample_evidence_sha256": (
                    refreshed.get("sample", {}).get("response_sha256")
                    if _refresh_ok(refreshed, "sample")
                    else previous.get("sample_sha256")
                    if previous
                    else None
                ),
                "access_state": access_state,
                "evidence_status": (
                    "complete_live_recheck"
                    if recovery_required and recovery_complete
                    else prior_evidence_status
                    if normalized_record
                    else "live_delta"
                    if current
                    else "historical"
                ),
                "row_count": count_receipt.get("row_count") if count_available else None,
                "count_observed_at": (
                    count_receipt.get("count_observed_at") if count_available else None
                ),
                "count_evidence_sha256": (
                    count_receipt.get("count_response_sha256") if count_available else None
                ),
                "count_evidence_source": (
                    count_receipt.get("count_evidence_source") if count_available else None
                ),
                "countability": "countable" if current else "not_applicable_withdrawn",
                "countability_reason": (
                    "current_socrata_dataset_resource"
                    if current
                    else "withdrawn_from_current_catalog"
                ),
                "count_status": (
                    "exact" if count_available else "unavailable" if current else "not_applicable"
                ),
                "count_error_type": (
                    None if count_available or not current else "EXACT_COUNT_MISSING_OR_STALE"
                ),
                "count_resolution": (
                    "exact_count_observed"
                    if count_available
                    else "exact_count_missing"
                    if current
                    else "not_applicable_withdrawn"
                ),
                "ontology_status": ontology_status,
                "ontology_disposition": ontology_disposition,
                "candidate_domains": normalized_record.get("domains", [])
                if normalized_record
                else [],
                "candidate_entity_types": normalized_record.get("entity_types", [])
                if normalized_record
                else [],
                "candidate_geographic_grains": normalized_record.get("geographic_grains", [])
                if normalized_record
                else [],
                "candidate_temporal_grains": normalized_record.get("temporal_grains", [])
                if normalized_record
                else [],
                "candidate_decision_uses": normalized_record.get("decision_uses", [])
                if normalized_record
                else [],
                "ontology_evidence_status": ontology_record.get("status")
                if ontology_record
                else None,
                "privacy_disposition": (
                    normalized_record.get("privacy_level")
                    if normalized_record
                    else "review_required"
                ),
                "review_required": True,
                "auto_usable": False,
                "resolution_status": "resolved" if resolved else "gap",
            }
        )
    return rows


def _field_disposition(
    field: Mapping[str, Any], *, candidate_count: int, join_count: int, issue_count: int
) -> str:
    privacy = field.get("privacy_signals")
    quality = field.get("quality_flags")
    non_null = field.get("non_null_values")
    observed = str(field.get("observed_type") or "unknown").casefold()
    roles = field.get("roles")
    if isinstance(privacy, list) and privacy:
        return "privacy_review"
    if not isinstance(non_null, int) or non_null <= 0:
        return "insufficient_evidence"
    if (
        issue_count
        or (isinstance(quality, list) and quality)
        or observed in {"mixed", "unknown", "empty"}
    ):
        return "quality_review"
    if candidate_count or join_count or (isinstance(roles, list) and roles):
        return "semantic_review"
    return "catalog_only"


def _field_rows(
    *,
    normalized_fields_path: Path,
    semantic_candidates_path: Path,
    joins_path: Path,
    issues_path: Path,
    current_ids: set[str],
    refresh: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    candidate_counts: Counter[str] = Counter()
    join_counts: Counter[str] = Counter()
    issue_counts: Counter[str] = Counter()
    candidate_mappings: dict[str, list[dict[str, Any]]] = defaultdict(list)
    join_mappings: dict[str, list[dict[str, Any]]] = defaultdict(list)
    issue_types: dict[str, set[str]] = defaultdict(set)
    for record in read_jsonl_gz(semantic_candidates_path):
        field_id = str(record.get("field_id") or "")
        if field_id:
            candidate_counts[field_id] += 1
            candidate_mappings[field_id].append(
                {
                    "candidate_id": record.get("candidate_id"),
                    "candidate_type": record.get("candidate_type"),
                    "canonical_value": record.get("canonical_value"),
                    "confidence": record.get("confidence"),
                    "semantic_disposition": _candidate_disposition(record),
                    "trust_class": record.get("trust_class"),
                    "review_required": True,
                }
            )
    for record in read_jsonl_gz(joins_path):
        field_id = str(record.get("left_field_id") or "")
        if field_id:
            join_counts[field_id] += 1
            join_mappings[field_id].append(
                {
                    "join_id": record.get("join_id"),
                    "join_kind": record.get("join_kind"),
                    "right_reference": _canonical_right_reference(record.get("right_reference")),
                    "observed_match_ratio": record.get("observed_match_ratio"),
                    "confidence": record.get("confidence"),
                    "join_disposition": _join_disposition(record),
                    "reviewed": False,
                    "review_required": True,
                }
            )
    for record in read_jsonl_gz(issues_path):
        field_id = str(record.get("field_id") or "")
        if field_id:
            issue_counts[field_id] += 1
            issue_types[field_id].add(str(record.get("issue_type") or "unknown"))

    replaced_ids = {
        dataset_id
        for dataset_id, record in refresh.items()
        if _refresh_ok(record, "metadata")
        and (
            "new" in record.get("refresh_reasons", [])
            or "metadata_changed" in record.get("refresh_reasons", [])
        )
    }
    rows: list[dict[str, Any]] = []
    for field in read_jsonl_gz(normalized_fields_path):
        dataset_id = str(field.get("dataset_id") or "")
        if dataset_id in replaced_ids:
            continue
        field_id = str(field.get("field_id") or "")
        if not dataset_id or not field_id:
            raise ValueError("NORMALIZED_FIELD_ID_MISSING")
        field_key = str(field.get("source_field_key_sha256") or "")
        if re.fullmatch(r"[0-9a-f]{64}", field_key) is None:
            raise ValueError("NORMALIZED_FIELD_KEY_INVALID")
        candidate_count = candidate_counts[field_id]
        join_count = join_counts[field_id]
        issue_count = issue_counts[field_id]
        rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "dataset_id": _canonical_dataset_id(dataset_id),
                "source_dataset_id": dataset_id,
                "field_id": (f"field:{_canonical_dataset_id(dataset_id)}:{field_key}"),
                "legacy_field_id": field_id,
                "field_key_sha256": field.get("source_field_key_sha256"),
                "current": dataset_id in current_ids,
                "source": "normalized_snapshot",
                "observed_type": field.get("observed_type"),
                "non_null_values": field.get("non_null_values"),
                "privacy_signal_count": len(field.get("privacy_signals") or []),
                "quality_flag_count": len(field.get("quality_flags") or []),
                "semantic_candidate_count": candidate_count,
                "candidate_mappings": sorted(candidate_mappings[field_id], key=canonical_hash),
                "join_candidate_count": join_count,
                "join_candidates": sorted(join_mappings[field_id], key=canonical_hash),
                "issue_count": issue_count,
                "issue_types": sorted(issue_types[field_id]),
                "semantic_disposition": _field_disposition(
                    field,
                    candidate_count=candidate_count,
                    join_count=join_count,
                    issue_count=issue_count,
                ),
                "review_required": True,
                "auto_usable": False,
                "evidence_hash": field.get("evidence_hash"),
            }
        )

    for dataset_id in sorted(replaced_ids):
        record = refresh[dataset_id]
        metadata = record.get("metadata")
        sample = record.get("sample")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        sample = sample if isinstance(sample, Mapping) else {}
        sample_by_key = {
            str(item.get("field_key_sha256")): item
            for item in sample.get("fields", [])
            if isinstance(item, Mapping)
        }
        for ordinal, column in enumerate(metadata.get("columns", [])):
            if not isinstance(column, Mapping):
                continue
            field_key = str(column.get("field_key_sha256") or "")
            profile = sample_by_key.get(field_key, {})
            observed_types = profile.get("observed_types") or []
            observed_type = (
                observed_types[0]
                if len(observed_types) == 1
                else "mixed"
                if observed_types
                else "unknown"
            )
            field_id = f"field:{dataset_id}:{field_key}"
            synthetic = {
                "privacy_signals": column.get("privacy_signals") or [],
                "quality_flags": [],
                "non_null_values": int(profile.get("non_null_values") or 0),
                "observed_type": observed_type,
                "roles": [],
            }
            rows.append(
                {
                    "contract_version": CONTRACT_VERSION,
                    "dataset_id": _canonical_dataset_id(dataset_id),
                    "source_dataset_id": dataset_id,
                    "field_id": f"field:{_canonical_dataset_id(dataset_id)}:{field_key}",
                    "legacy_field_id": field_id,
                    "field_key_sha256": field_key,
                    "field_ordinal": ordinal,
                    "current": dataset_id in current_ids,
                    "source": "live_delta_profile",
                    "declared_type": column.get("declared_type"),
                    "observed_type": observed_type,
                    "non_null_values": synthetic["non_null_values"],
                    "privacy_signal_count": len(synthetic["privacy_signals"]),
                    "quality_flag_count": 0,
                    "semantic_candidate_count": 0,
                    "candidate_mappings": [],
                    "join_candidate_count": 0,
                    "join_candidates": [],
                    "issue_count": 0,
                    "issue_types": [],
                    "semantic_disposition": _field_disposition(
                        synthetic, candidate_count=0, join_count=0, issue_count=0
                    ),
                    "review_required": True,
                    "auto_usable": False,
                    "evidence_hash": canonical_hash(
                        {
                            "metadata": record.get("metadata", {}).get("response_sha256"),
                            "sample": record.get("sample", {}).get("response_sha256"),
                            "field_key_sha256": field_key,
                        }
                    ),
                }
            )
    rows.sort(key=lambda row: (str(row["dataset_id"]), str(row["field_id"])))
    if len({str(row["field_id"]) for row in rows}) != len(rows):
        raise ValueError("FIELD_LEDGER_DUPLICATE_ID")
    return rows


def _asset_rows(
    evidence_catalog_path: Path,
    *,
    live: Mapping[str, Mapping[str, Any]],
    baseline_ids: set[str],
    refresh: Mapping[str, Mapping[str, Any]],
    count_receipts: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    assets = _audit_scan(evidence_catalog_path, "assets").select(
        "asset_id",
        "family",
        "role",
        "record_kind",
        "record_sha256",
        "source_external_id_claim",
        "evidence_locator",
        "table_count",
        "observed_row_count",
        "evidence_status",
    )
    asset_ids = assets.select("asset_id")
    graph_nodes = (
        _audit_scan(evidence_catalog_path, "graph_nodes")
        .select(pl.col("node_id").alias("asset_id"))
        .join(asset_ids, on="asset_id", how="semi")
        .unique()
        .group_by("asset_id")
        .agg(pl.len().alias("graph_node_count"))
    )
    graph_edges = (
        pl.concat(
            (
                _audit_scan(evidence_catalog_path, "graph_edges").select(
                    pl.col("from_node").alias("asset_id"), "edge_id"
                ),
                _audit_scan(evidence_catalog_path, "graph_edges").select(
                    pl.col("to_node").alias("asset_id"), "edge_id"
                ),
            )
        )
        .join(asset_ids, on="asset_id", how="semi")
        .unique(subset=("asset_id", "edge_id"))
        .group_by("asset_id")
        .agg(pl.len().alias("graph_edge_count"))
    )
    assertions = (
        _audit_scan(evidence_catalog_path, "semantic_assertions")
        .select(pl.col("subject_id").alias("asset_id"), "assertion_id")
        .join(asset_ids, on="asset_id", how="semi")
        .group_by("asset_id")
        .agg(pl.col("assertion_id").n_unique().alias("semantic_assertion_count"))
    )
    issues = (
        _audit_scan(evidence_catalog_path, "issues")
        .select(pl.col("subject_id").alias("asset_id"), "issue_id")
        .join(asset_ids, on="asset_id", how="semi")
        .group_by("asset_id")
        .agg(pl.col("issue_id").n_unique().alias("issue_count"))
    )
    captured_frame = (
        assets.join(graph_nodes, on="asset_id", how="left")
        .join(graph_edges, on="asset_id", how="left")
        .join(assertions, on="asset_id", how="left")
        .join(issues, on="asset_id", how="left")
        .with_columns(
            pl.col(
                "graph_node_count",
                "graph_edge_count",
                "semantic_assertion_count",
                "issue_count",
            ).fill_null(0)
        )
        .sort("asset_id")
        .collect(engine="streaming")
    )
    captured = captured_frame.iter_rows()
    rows: list[dict[str, Any]] = []
    seen_socrata: set[str] = set()
    for (
        asset_id,
        family,
        role,
        record_kind,
        record_hash,
        external_id,
        locator,
        table_count,
        observed_rows,
        evidence_status,
        graph_nodes,
        graph_edges,
        assertion_count,
        issue_count,
    ) in captured:
        dataset_id = str(external_id or "").lower()
        is_socrata = family == "datos_gov_co_socrata" and _FOUR_BY_FOUR.fullmatch(dataset_id)
        if is_socrata:
            seen_socrata.add(dataset_id)
        current = not is_socrata or dataset_id in live
        count_receipt = count_receipts.get(dataset_id) if is_socrata and current else None
        exact_current_count = bool(
            isinstance(count_receipt, Mapping)
            and count_receipt.get("status") == "exact"
            and isinstance(count_receipt.get("row_count"), int)
        )
        rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "asset_id": asset_id,
                "family": family,
                "role": role,
                "record_kind": record_kind,
                "source_external_id_claim": external_id,
                "current": current,
                "inventory_state": "current" if current else "withdrawn",
                "metadata_receipt": (
                    "evidence_receipt_present"
                    if isinstance(record_hash, str)
                    and len(record_hash) == 64
                    and isinstance(locator, str)
                    and bool(locator)
                    else "unavailable"
                ),
                "metadata_receipt_disposition": (
                    "hash_and_locator_observed"
                    if isinstance(record_hash, str)
                    and len(record_hash) == 64
                    and isinstance(locator, str)
                    and bool(locator)
                    else "receipt_unavailable"
                ),
                "record_sha256": record_hash,
                "evidence_status": evidence_status,
                "observed_row_count": (
                    count_receipt.get("row_count") if exact_current_count else observed_rows
                ),
                "row_count_disposition": (
                    "exact_current_source_count"
                    if exact_current_count
                    else "historical_evidence_observation"
                    if is_socrata
                    else "captured_asset_observation"
                ),
                "row_count_evidence_sha256": (
                    count_receipt.get("count_response_sha256") if exact_current_count else None
                ),
                "table_count": table_count,
                "graph_node_count": graph_nodes,
                "graph_edge_count": graph_edges,
                "semantic_assertion_count": assertion_count,
                "issue_count": issue_count,
                "ontology_disposition": (
                    "semantic_candidates_review_required"
                    if assertion_count
                    else "structural_ontology_only"
                ),
                "review_required": True,
                "auto_usable": False,
            }
        )
    missing_socrata = sorted((set(live) | baseline_ids) - seen_socrata)
    for dataset_id in missing_socrata:
        current = dataset_id in live
        catalog = live.get(dataset_id)
        refreshed = refresh.get(dataset_id)
        count_receipt = count_receipts.get(dataset_id) if current else None
        exact_current_count = bool(
            isinstance(count_receipt, Mapping)
            and count_receipt.get("status") == "exact"
            and isinstance(count_receipt.get("row_count"), int)
        )
        record_hash = canonical_hash(catalog) if catalog else None
        metadata_complete = bool(
            (current and _refresh_ok(refreshed, "metadata"))
            or (not current and dataset_id in baseline_ids)
        )
        rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "asset_id": f"asset:socrata:datos.gov.co:{dataset_id}",
                "family": "datos_gov_co_socrata",
                "role": "dataset_catalog",
                "record_kind": "dataset",
                "source_external_id_claim": dataset_id,
                "current": current,
                "inventory_state": "current" if current else "withdrawn",
                "metadata_receipt": (
                    "evidence_receipt_present"
                    if isinstance(record_hash, str) and len(record_hash) == 64
                    else "unavailable"
                ),
                "metadata_receipt_disposition": (
                    "metadata_refresh_observed"
                    if metadata_complete
                    else "catalog_hash_only"
                    if isinstance(record_hash, str) and len(record_hash) == 64
                    else "receipt_unavailable"
                ),
                "record_sha256": record_hash,
                "evidence_status": "live_delta" if current else "historical_snapshot",
                "observed_row_count": (
                    count_receipt.get("row_count") if exact_current_count else None
                ),
                "row_count_disposition": (
                    "exact_current_source_count"
                    if exact_current_count
                    else "historical_evidence_observation"
                    if not current
                    else "exact_count_unavailable"
                ),
                "row_count_evidence_sha256": (
                    count_receipt.get("count_response_sha256") if exact_current_count else None
                ),
                "table_count": 1,
                "graph_node_count": 1,
                "graph_edge_count": 0,
                "semantic_assertion_count": 0,
                "issue_count": 0,
                "ontology_disposition": "structural_ontology_only",
                "review_required": True,
                "auto_usable": False,
            }
        )
    rows.sort(key=lambda row: str(row["asset_id"]))
    if len({str(row["asset_id"]) for row in rows}) != len(rows):
        raise ValueError("ASSET_LEDGER_DUPLICATE_ID")
    return rows, captured_frame.height


def _family_coverage_rows(asset_rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Reconcile observed asset-family labels without asserting live reachability."""

    family_counts: dict[str, Counter[str]] = defaultdict(Counter)
    for asset in asset_rows:
        family = asset.get("family")
        record_kind = asset.get("record_kind")
        if not isinstance(family, str) or not family:
            raise ValueError("ASSET_FAMILY_LABEL_MISSING")
        family_counts[family][str(record_kind)] += 1
    rows: list[dict[str, Any]] = []
    for family in sorted(family_counts):
        rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "family_id": f"family:{hashlib.sha256(family.encode()).hexdigest()}",
                "family_label": family,
                "asset_count": sum(family_counts[family].values()),
                "record_kind_counts": dict(sorted(family_counts[family].items())),
                "family_disposition": ASSET_FAMILY_DISPOSITION,
                "live_reachability": "not_asserted",
                "review_required": True,
                "auto_usable": False,
            }
        )
    return rows


def _write_cross_source_field_ontology(
    evidence_catalog_path: Path, output_path: Path
) -> tuple[int, str, dict[str, int], int]:
    """Write an explicit disposition for every captured cross-source column."""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    assertions = _audit_scan(evidence_catalog_path, "semantic_assertions")
    privacy_text = pl.concat_str(
        pl.col("predicate").fill_null(""),
        pl.col("object_id").fill_null(""),
        separator=" ",
    ).str.to_lowercase()
    assertion_rollup = (
        assertions.group_by("subject_id")
        .agg(
            pl.len().alias("semantic_assertion_count"),
            privacy_text.str.contains("pii|personal").sum().alias("privacy_assertion_count"),
            pl.col("object_id").drop_nulls().unique().sort().alias("candidate_object_ids"),
        )
        .rename({"subject_id": "column_id"})
    )
    issue_rollup = (
        _audit_scan(evidence_catalog_path, "issues")
        .group_by("subject_id")
        .agg(
            pl.len().alias("issue_count"),
            pl.col("code").drop_nulls().unique().sort().alias("issue_codes"),
        )
        .rename({"subject_id": "column_id"})
    )
    empty_strings = pl.lit([], dtype=pl.List(pl.String))
    relation = (
        _audit_scan(evidence_catalog_path, "columns")
        .join(
            _audit_scan(evidence_catalog_path, "tables").select("table_id", "asset_id"),
            on="table_id",
            how="inner",
        )
        .join(
            _audit_scan(evidence_catalog_path, "assets").select(
                "asset_id", "family", pl.col("role").alias("asset_role"), "record_kind"
            ),
            on="asset_id",
            how="inner",
        )
        .join(assertion_rollup, on="column_id", how="left")
        .join(issue_rollup, on="column_id", how="left")
        .with_columns(
            pl.col(
                "semantic_assertion_count",
                "privacy_assertion_count",
                "issue_count",
            ).fill_null(0),
            pl.col("candidate_object_ids").fill_null(empty_strings),
            pl.col("issue_codes").fill_null(empty_strings),
            pl.col("observed_value_fingerprint").alias("evidence_hash"),
        )
        .with_columns(
            pl.when(pl.col("privacy_assertion_count") > 0)
            .then(pl.lit("privacy_review"))
            .when(pl.col("observed_non_null_count") == 0)
            .then(pl.lit("insufficient_evidence"))
            .when(
                (pl.col("issue_count") > 0)
                | pl.col("observed_type").is_in(("mixed", "unknown", "null"))
            )
            .then(pl.lit("quality_review"))
            .when(pl.col("semantic_assertion_count") > 0)
            .then(pl.lit("semantic_review"))
            .otherwise(pl.lit("catalog_only"))
            .alias("semantic_disposition"),
            pl.lit(True).alias("review_required"),
            pl.lit(False).alias("auto_usable"),
            pl.lit(CONTRACT_VERSION).alias("contract_version"),
        )
        .select(
            "column_id",
            "asset_id",
            "family",
            "asset_role",
            "record_kind",
            "ordinal",
            "observed_type",
            "observed_non_null_count",
            "observed_distinct_count",
            "inference_confidence",
            "evidence_status",
            "evidence_hash",
            "semantic_assertion_count",
            "privacy_assertion_count",
            "candidate_object_ids",
            "issue_count",
            "issue_codes",
            "semantic_disposition",
            "review_required",
            "auto_usable",
            "contract_version",
        )
        .sort("column_id")
        .collect(engine="streaming")
    )
    source_column_count = int(
        _audit_scan(evidence_catalog_path, "columns").select(pl.len()).collect().item()
    )
    count = relation.height
    disposition_rows = (
        relation.group_by("semantic_disposition").len().sort("semantic_disposition").iter_rows()
    )
    validation_gaps = relation.filter(
        pl.col("semantic_disposition").is_null()
        | (pl.col("semantic_disposition") == "")
        | (pl.col("review_required") != True)  # noqa: E712 - Polars expression
        | (pl.col("auto_usable") != False)  # noqa: E712 - Polars expression
    ).height
    if count != source_column_count:
        validation_gaps += abs(count - source_column_count)
    relation.write_parquet(output_path, compression="zstd")
    return (
        count,
        sha256_file(output_path),
        {str(key): int(value) for key, value in disposition_rows},
        validation_gaps,
    )


def _report(manifest: Mapping[str, Any]) -> str:
    counts = manifest["counts"]
    legacy_corrections = counts["legacy_ontology_policy_conflicts"]
    unresolved_corrections = counts["unresolved_ontology_policy_conflicts"]
    legacy_id_mismatches = counts["legacy_dataset_id_contract_mismatches"]
    metadata_absences = counts["current_datasets_with_source_metadata_absences"]
    exact_counts = counts["current_exact_count_records"]
    exact_count_gaps = counts["current_exact_count_gaps"]
    metadata_records = counts["current_source_metadata_records"]
    metadata_gaps = counts["current_source_metadata_gaps"]
    return f"""# National registry resolution acceptance

Status: **{manifest["status"].upper()}**

Observed at: `{manifest["observed_at"]}`

## Exact denominators

- Current Socrata datasets: {counts["socrata_current"]}
- Frozen Socrata baseline: {counts["socrata_baseline"]}
- Added since baseline: {counts["socrata_added"]}
- Withdrawn since baseline: {counts["socrata_withdrawn"]}
- Captured cross-source assets: {counts["broad_assets_captured"]}
- Current cross-source union after Socrata delta: {counts["broad_assets_current_union"]}
- Historical cross-source union after Socrata delta: {counts["broad_assets_historical_union"]}
- Distinct cross-source asset families: {counts["cross_source_asset_families"]}
- Priority source-portfolio entries remain a separate acceptance denominator: 19
- Field ontology dispositions: {counts["field_dispositions"]}
- Captured cross-source column dispositions: {counts["cross_source_column_dispositions"]}

## Acceptance assertions

- Current metadata/sample/access/ontology resolution gaps: {counts["current_resolution_gaps"]}
- Dataset metadata-claim disposition gaps: {counts["metadata_claim_disposition_gaps"]}
- Observed metadata-key disposition gaps: {counts["metadata_key_disposition_gaps"]}
- Current source metadata payloads: {metadata_records}
- Current source metadata payload gaps: {metadata_gaps}
- Current datasets whose source omits one or more governed optional claims: {metadata_absences}
- Current datasets with an exact row count: {exact_counts}
- Current exact row-count gaps: {exact_count_gaps}
- Current field-disposition gaps: {counts["current_field_disposition_gaps"]}
- Cross-source metadata receipt gaps: {counts["asset_metadata_gaps"]}
- Cross-source ontology-disposition gaps: {counts["asset_ontology_gaps"]}
- Cross-source column-disposition gaps: {counts["cross_source_column_disposition_gaps"]}
- Cross-source family-coverage gaps: {counts["cross_source_family_coverage_gaps"]}
- Legacy Dataset objects corrected from source-observation auto-use: {legacy_corrections}
- Unresolved legacy ontology-policy conflicts: {unresolved_corrections}
- Legacy normalized dataset IDs corrected to canonical form: {legacy_id_mismatches}
- Canonicalized dataset records: {counts["canonicalized_dataset_records"]}
- Canonicalized field records: {counts["canonicalized_field_records"]}
- Canonicalized semantic candidates: {counts["canonicalized_semantic_candidate_records"]}
- Canonicalized joins: {counts["canonicalized_join_records"]}
- Canonicalized issues: {counts["canonicalized_issue_records"]}
- Canonicalized child-reference gaps: {counts["canonicalization_reference_gaps"]}

An omitted optional claim is not a missing metadata record: the complete source payload is
preserved and the source omission is explicit. A sample never substitutes for an exact row
count. `resolved` still does not mean that a review-required semantic candidate is approved,
that metadata-only assets are row-queryable, or that withdrawn assets are still live. No
field, join, dataset, or asset is auto-usable here.
"""


def build_resolution_bundle(
    *,
    baseline_path: Path,
    live_catalog_path: Path,
    live_refresh_path: Path,
    metadata_snapshot_path: Path,
    count_receipts_path: Path,
    normalized_datasets_path: Path,
    normalized_fields_path: Path,
    semantic_candidates_path: Path,
    joins_path: Path,
    normalization_issues_path: Path,
    evidence_catalog_path: Path,
    ontology_path: Path,
    output_dir: Path,
    observed_at: str,
    live_reported_total: int,
) -> dict[str, Any]:
    """Build deterministic dataset, field, and cross-source resolution ledgers."""

    baseline = _baseline_catalog_index(baseline_path)
    live_records = list(read_jsonl_gz(live_catalog_path))
    live = {_resource_id(record): record for record in live_records}
    if len(live) != len(live_records) or len(live) != live_reported_total:
        raise ValueError("LIVE_CATALOG_DENOMINATOR_MISMATCH")
    refresh = _load_unique(live_refresh_path, "dataset_id")
    metadata_snapshots = _load_unique(metadata_snapshot_path, "source_dataset_id")
    count_receipts = _load_unique(count_receipts_path, "dataset_id")
    if set(metadata_snapshots) != set(live):
        raise ValueError("METADATA_SNAPSHOT_DENOMINATOR_MISMATCH")
    if set(count_receipts) != set(live):
        raise ValueError("COUNT_RECEIPT_DENOMINATOR_MISMATCH")
    for dataset_id, record in metadata_snapshots.items():
        metadata = record.get("metadata")
        receipt = count_receipts[dataset_id]
        if (
            record.get("contract_version") != "socrata-registry-snapshot/1.0.0"
            or record.get("dataset_id") != _canonical_dataset_id(dataset_id)
            or record.get("metadata_status") != "current_revision_snapshot"
            or not isinstance(metadata, Mapping)
            or not re.fullmatch(r"[0-9a-f]{64}", str(record.get("metadata_response_sha256") or ""))
            or record.get("count_status") != "exact"
            or record.get("row_count") != receipt.get("row_count")
            or record.get("count_response_sha256") != receipt.get("count_response_sha256")
            or record.get("sample_rows_included") is not False
        ):
            raise ValueError(f"METADATA_SNAPSHOT_RECORD_INVALID:{dataset_id}")
    normalized = _load_unique(normalized_datasets_path, "dataset_id")
    ontology = _ontology_evidence(ontology_path)
    dataset_rows = _socrata_resolution_rows(
        baseline,
        live,
        refresh,
        metadata_snapshots,
        count_receipts,
        normalized,
        ontology,
    )
    ontology_corrections, unresolved_ontology_corrections = _ontology_policy_corrections(
        ontology_path,
        resolved_dataset_ids={str(row["source_dataset_id"]) for row in dataset_rows},
    )
    field_rows = _field_rows(
        normalized_fields_path=normalized_fields_path,
        semantic_candidates_path=semantic_candidates_path,
        joins_path=joins_path,
        issues_path=normalization_issues_path,
        current_ids=set(live),
        refresh=refresh,
    )
    asset_rows, captured_asset_count = _asset_rows(
        evidence_catalog_path,
        live=live,
        baseline_ids=set(baseline),
        refresh=refresh,
        count_receipts=count_receipts,
    )
    family_rows = _family_coverage_rows(asset_rows)
    family_dispositions = Counter(row["family_disposition"] for row in family_rows)
    canonical_outputs, canonical_counts = _canonicalize_normalized_outputs(
        normalized_datasets_path=normalized_datasets_path,
        normalized_fields_path=normalized_fields_path,
        semantic_candidates_path=semantic_candidates_path,
        joins_path=joins_path,
        issues_path=normalization_issues_path,
        output_dir=output_dir,
    )
    cross_source_fields_path = output_dir / "cross-source-field-ontology.parquet"
    (
        cross_source_column_count,
        cross_source_fields_hash,
        cross_source_dispositions,
        cross_source_column_gaps,
    ) = _write_cross_source_field_ontology(evidence_catalog_path, cross_source_fields_path)

    current_dataset_rows = [row for row in dataset_rows if row["current"]]
    current_field_rows = [row for row in field_rows if row["current"]]
    current_asset_rows = [row for row in asset_rows if row["current"]]
    counts = {
        "socrata_baseline": len(baseline),
        "socrata_current": len(live),
        "socrata_added": len(set(live) - set(baseline)),
        "socrata_withdrawn": len(set(baseline) - set(live)),
        "socrata_historical_union": len(set(live) | set(baseline)),
        "current_resolution_gaps": sum(
            row["resolution_status"] != "resolved" for row in current_dataset_rows
        ),
        "metadata_claim_disposition_gaps": sum(
            len(row.get("metadata_claim_dispositions", [])) != len(GOVERNED_METADATA_CLAIMS)
            or len(
                {
                    item.get("claim")
                    for item in row.get("metadata_claim_dispositions", [])
                    if isinstance(item, Mapping)
                }
            )
            != len(GOVERNED_METADATA_CLAIMS)
            or any(
                item.get("claim") not in GOVERNED_METADATA_CLAIMS
                or item.get("disposition") not in METADATA_CLAIM_DISPOSITIONS
                for item in row.get("metadata_claim_dispositions", [])
                if isinstance(item, Mapping)
            )
            for row in dataset_rows
        ),
        "metadata_key_disposition_gaps": sum(
            row.get("metadata_key_disposition_coverage") == "unavailable"
            and row.get("metadata_status") != "gap"
            for row in dataset_rows
        ),
        "current_datasets_with_source_metadata_absences": sum(
            bool(row["metadata_missing_claims"]) for row in current_dataset_rows
        ),
        "current_source_metadata_records": sum(
            row["metadata_status"] == "current_source_snapshot" for row in current_dataset_rows
        ),
        "current_source_metadata_gaps": sum(
            row["metadata_status"] != "current_source_snapshot" for row in current_dataset_rows
        ),
        "current_exact_count_records": sum(
            row["count_resolution"] == "exact_count_observed" for row in current_dataset_rows
        ),
        "current_exact_count_gaps": sum(
            row["count_resolution"] != "exact_count_observed" for row in current_dataset_rows
        ),
        "dataset_resolution_records": len(dataset_rows),
        "field_dispositions": len(field_rows),
        "current_field_dispositions": len(current_field_rows),
        "current_field_disposition_gaps": sum(
            not row.get("semantic_disposition") for row in current_field_rows
        ),
        "broad_assets_captured": captured_asset_count,
        "broad_assets_current_union": len(current_asset_rows),
        "broad_assets_historical_union": len(asset_rows),
        "asset_metadata_gaps": sum(
            row["metadata_receipt"] != "evidence_receipt_present" for row in asset_rows
        ),
        "asset_ontology_gaps": sum(not row["ontology_disposition"] for row in asset_rows),
        "cross_source_column_dispositions": cross_source_column_count,
        "cross_source_column_disposition_gaps": cross_source_column_gaps,
        "cross_source_asset_families": len(family_rows),
        "cross_source_family_coverage_records": len(family_rows),
        "cross_source_family_coverage_gaps": 0,
        "legacy_ontology_policy_conflicts": len(ontology_corrections),
        "unresolved_ontology_policy_conflicts": unresolved_ontology_corrections,
        **canonical_counts,
    }
    status = (
        "pass"
        if counts["current_resolution_gaps"] == 0
        and counts["current_source_metadata_gaps"] == 0
        and counts["current_exact_count_gaps"] == 0
        and counts["metadata_claim_disposition_gaps"] == 0
        and counts["metadata_key_disposition_gaps"] == 0
        and counts["current_field_disposition_gaps"] == 0
        and counts["asset_metadata_gaps"] == 0
        and counts["asset_ontology_gaps"] == 0
        and counts["cross_source_column_disposition_gaps"] == 0
        and counts["unresolved_ontology_policy_conflicts"] == 0
        and counts["canonicalization_reference_gaps"] == 0
        and counts["cross_source_family_coverage_gaps"] == 0
        else "fail"
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, dict[str, Any]] = dict(canonical_outputs)
    for filename, rows in (
        ("socrata-dataset-resolution.jsonl.gz", dataset_rows),
        ("field-ontology-dispositions.jsonl.gz", field_rows),
        ("cross-source-asset-resolution.jsonl.gz", asset_rows),
        ("cross-source-family-coverage.jsonl.gz", family_rows),
        ("ontology-policy-corrections.jsonl.gz", ontology_corrections),
    ):
        count, digest = write_jsonl_gz(output_dir / filename, rows)
        outputs[filename] = {"records": count, "sha256": digest}
    outputs[cross_source_fields_path.name] = {
        "records": cross_source_column_count,
        "sha256": cross_source_fields_hash,
    }
    manifest: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "status": status,
        "observed_at": observed_at,
        "counts": counts,
        "current_source_metadata_absence_counts": dict(
            sorted(
                Counter(
                    claim
                    for row in current_dataset_rows
                    for claim in row["metadata_missing_claims"]
                ).items()
            )
        ),
        "policies": {
            "metadata_names_trusted": False,
            "semantic_candidates_auto_promoted": False,
            "joins_auto_promoted": False,
            "fields_auto_usable": False,
            "assets_auto_usable": False,
            "withdrawn_is_explicit_resolution": True,
            "metadata_only_is_not_row_queryable": True,
            "exact_count_required_for_every_current_dataset": True,
            "sample_is_never_count_evidence": True,
            "current_full_source_metadata_required": True,
            "family_live_reachability_asserted": False,
            "family_coverage_separate_from_priority_portfolio": True,
        },
        "inputs": {
            **{
                path.name: sha256_file(path)
                for path in (
                    baseline_path,
                    live_catalog_path,
                    live_refresh_path,
                    metadata_snapshot_path,
                    count_receipts_path,
                    normalized_datasets_path,
                    normalized_fields_path,
                    semantic_candidates_path,
                    joins_path,
                    normalization_issues_path,
                )
            },
            **{
                f"evidence-catalog/{name}.parquet": sha256_file(
                    _parquet_input(evidence_catalog_path, name)
                )
                for name in (
                    "assets",
                    "columns",
                    "graph_edges",
                    "graph_nodes",
                    "issues",
                    "semantic_assertions",
                    "tables",
                )
            },
            **{
                f"ontology/{name}.parquet": sha256_file(_parquet_input(ontology_path, name))
                for name in ("evidence", "objects")
            },
        },
        "outputs": outputs,
        "cross_source_column_dispositions": cross_source_dispositions,
        "cross_source_family_dispositions": dict(sorted(family_dispositions.items())),
    }
    (output_dir / "manifest.json").write_bytes(canonical_json_bytes(manifest) + b"\n")
    (output_dir / "REGISTRY_RESOLUTION_REPORT.md").write_text(_report(manifest), encoding="utf-8")
    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("scan-socrata", help="Refresh the live Socrata denominator.")
    live.add_argument("--baseline", type=Path, required=True)
    live.add_argument("--output-dir", type=Path, required=True)
    live.add_argument("--recheck-id", action="append", default=[])
    live.add_argument(
        "--recheck-normalized",
        type=Path,
        default=None,
        help="Recheck every dataset whose normalized evidence_status is not complete.",
    )
    live.add_argument("--workers", type=int, default=2)
    live.add_argument("--timeout-seconds", type=float, default=30)
    live.add_argument("--attempts", type=int, default=3)
    build = commands.add_parser("build", help="Build all resolution ledgers.")
    for name in (
        "baseline",
        "live-catalog",
        "live-refresh",
        "metadata-snapshot",
        "count-receipts",
        "normalized-datasets",
        "normalized-fields",
        "semantic-candidates",
        "joins",
        "normalization-issues",
        "evidence-catalog",
        "ontology",
        "output-dir",
    ):
        build.add_argument(f"--{name}", type=Path, required=True)
    build.add_argument("--observed-at", required=True)
    build.add_argument("--live-reported-total", type=int, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "scan-socrata":
        recheck_ids = list(args.recheck_id)
        if args.recheck_normalized is not None:
            recheck_ids.extend(
                str(record.get("dataset_id"))
                for record in read_jsonl_gz(args.recheck_normalized)
                if record.get("evidence_status") != "complete"
            )
        result = scan_live_socrata(
            baseline_path=args.baseline,
            output_dir=args.output_dir,
            recheck_ids=sorted(set(recheck_ids)),
            workers=args.workers,
            timeout_seconds=args.timeout_seconds,
            attempts=args.attempts,
        )
    else:
        result = build_resolution_bundle(
            baseline_path=args.baseline,
            live_catalog_path=args.live_catalog,
            live_refresh_path=args.live_refresh,
            metadata_snapshot_path=args.metadata_snapshot,
            count_receipts_path=args.count_receipts,
            normalized_datasets_path=args.normalized_datasets,
            normalized_fields_path=args.normalized_fields,
            semantic_candidates_path=args.semantic_candidates,
            joins_path=args.joins,
            normalization_issues_path=args.normalization_issues,
            evidence_catalog_path=args.evidence_catalog,
            ontology_path=args.ontology,
            output_dir=args.output_dir,
            observed_at=args.observed_at,
            live_reported_total=args.live_reported_total,
        )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
