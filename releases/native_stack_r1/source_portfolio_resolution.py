#!/usr/bin/env python3
"""Produce a bounded live-resolution receipt for every released source family."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

CONTRACT_VERSION = "source-portfolio-resolution/1.0.0"
USER_AGENT = "cpdi-source-portfolio-resolution/1.0"
MAX_RESPONSE_BYTES = 65_536
TRANSIENT_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _canonical(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in rows:
                    text.write(_canonical(dict(row)).decode())
                    text.write("\n")
                    count += 1
    return count, _sha256(path)


def _load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON_OBJECT_REQUIRED:{path.name}")
    return value


class BoundedProbe:
    """Read only a capped response prefix and retain no body bytes."""

    def __init__(self, *, timeout_seconds: float = 20, attempts: int = 2) -> None:
        self._client = httpx.Client(
            headers={
                "Accept": "*/*",
                "User-Agent": USER_AGENT,
            },
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
        )
        self._attempts = attempts

    def close(self) -> None:
        self._client.close()

    def __call__(self, url: str) -> dict[str, Any]:
        for attempt in range(1, self._attempts + 1):
            try:
                request_headers = (
                    {"Range": f"bytes=0-{MAX_RESPONSE_BYTES - 1}"} if attempt == 1 else {}
                )
                with self._client.stream("GET", url, headers=request_headers) as response:
                    digest = hashlib.sha256()
                    observed = 0
                    truncated = False
                    for chunk in response.iter_bytes():
                        remaining = MAX_RESPONSE_BYTES - observed
                        if remaining <= 0:
                            truncated = True
                            break
                        selected = chunk[:remaining]
                        digest.update(selected)
                        observed += len(selected)
                        if len(chunk) > remaining:
                            truncated = True
                            break
                    receipt = {
                        "status": "ok",
                        "http_status": response.status_code,
                        "final_host": response.url.host,
                        "content_type": response.headers.get("content-type"),
                        "etag": response.headers.get("etag"),
                        "last_modified": response.headers.get("last-modified"),
                        "observed_bytes": observed,
                        "response_prefix_sha256": digest.hexdigest(),
                        "response_truncated": truncated,
                        "raw_response_retained": False,
                    }
                if receipt["http_status"] not in TRANSIENT_STATUS or attempt == self._attempts:
                    return receipt
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                if attempt == self._attempts:
                    return {
                        "status": "error",
                        "http_status": None,
                        "error_type": type(error).__name__,
                        "raw_response_retained": False,
                    }
            time.sleep(min(2 ** (attempt - 1), 5))
        raise RuntimeError("SOURCE_PROBE_RETRY_STATE_INVALID")


def _successful(receipt: Mapping[str, Any] | None) -> bool:
    status = receipt.get("http_status") if receipt else None
    return isinstance(status, int) and 200 <= status < 400


def _primary_url(record: Mapping[str, Any], prior: Mapping[str, Any] | None) -> str:
    for value in (
        record.get("discovery_url"),
        prior.get("url") if prior else None,
        record.get("documentation_url"),
    ):
        if isinstance(value, str) and value.startswith("https://"):
            return value
    endpoints = record.get("endpoints")
    if isinstance(endpoints, list):
        for value in endpoints:
            if isinstance(value, str) and value.startswith("https://") and "{" not in value:
                return value
    raise ValueError(f"SOURCE_PRIMARY_URL_MISSING:{record.get('portfolio_id')}")


def _fallback_urls(prior: Mapping[str, Any] | None) -> list[str]:
    if prior is None:
        return []
    values: list[Any] = []
    fallback = prior.get("fallback")
    if isinstance(fallback, str):
        values.append(fallback)
    fallbacks = prior.get("fallbacks")
    if isinstance(fallbacks, list):
        values.extend(fallbacks)
    return [
        value
        for value in values
        if isinstance(value, str) and value.startswith("https://") and "{" not in value
    ]


def _disposition(
    declared_status: str,
    primary: Mapping[str, Any],
    fallback: Mapping[str, Any] | None,
) -> str:
    if "human_package_import" in declared_status:
        return "human_interaction_required"
    if declared_status.startswith("lookup_only"):
        return "lookup_only" if _successful(primary) else "lookup_temporarily_unavailable"
    if _successful(primary):
        return "live_reachable"
    if _successful(fallback):
        return "fallback_reachable"
    http_status = primary.get("http_status")
    if http_status in {401, 403}:
        return "blocked_source_side"
    return "degraded_explicit"


def resolve_portfolio(
    *,
    portfolio_path: Path,
    prior_receipt_path: Path,
    output_dir: Path,
    probe: Callable[[str], dict[str, Any]],
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Resolve every portfolio record to reachable, fallback, human, lookup, or degraded."""

    portfolio_document = _load_object(portfolio_path)
    prior_document = _load_object(prior_receipt_path)
    portfolio = portfolio_document.get("source_portfolio")
    prior_rows = prior_document.get("results")
    if not isinstance(portfolio, list) or not isinstance(prior_rows, list):
        raise ValueError("SOURCE_PORTFOLIO_SHAPE_INVALID")
    observation_time = observed_at or _now()
    prior_by_id = {
        str(row.get("portfolio_id")): row
        for row in prior_rows
        if isinstance(row, Mapping) and row.get("portfolio_id")
    }
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in portfolio:
        if not isinstance(raw, Mapping):
            raise ValueError("SOURCE_PORTFOLIO_RECORD_INVALID")
        portfolio_id = str(raw.get("portfolio_id") or "")
        if not portfolio_id or portfolio_id in seen:
            raise ValueError("SOURCE_PORTFOLIO_ID_INVALID_OR_DUPLICATE")
        seen.add(portfolio_id)
        prior = prior_by_id.get(portfolio_id)
        primary_url = _primary_url(raw, prior)
        primary = probe(primary_url)
        fallback_url: str | None = None
        fallback: dict[str, Any] | None = None
        if not _successful(primary):
            for candidate in _fallback_urls(prior):
                candidate_receipt = probe(candidate)
                if fallback is None:
                    fallback_url = candidate
                    fallback = candidate_receipt
                if _successful(candidate_receipt):
                    fallback_url = candidate
                    fallback = candidate_receipt
                    break
        declared_status = str(raw.get("status") or "")
        disposition = _disposition(declared_status, primary, fallback)
        rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "portfolio_id": portfolio_id,
                "source_system_id": raw.get("source_system_id"),
                "authority_untrusted": raw.get("authority"),
                "access_mode": raw.get("access_mode"),
                "declared_status": declared_status,
                "primary_url": primary_url,
                "primary_receipt": primary,
                "fallback_url": fallback_url,
                "fallback_receipt": fallback,
                "resolution_disposition": disposition,
                "resolution_status": "resolved",
                "metadata_names_trusted": False,
                "raw_response_retained": False,
                "observed_at": observation_time,
            }
        )
    rows.sort(key=lambda row: str(row["portfolio_id"]))
    missing_prior = sorted(seen - set(prior_by_id))
    extra_prior = sorted(set(prior_by_id) - seen)
    gaps = sum(
        not row.get("source_system_id")
        or not row.get("access_mode")
        or not row.get("primary_url")
        or not row.get("resolution_disposition")
        for row in rows
    )
    output_path = output_dir / "source-family-resolution.jsonl.gz"
    count, digest = _write_jsonl(output_path, rows)
    dispositions = dict(sorted(Counter(row["resolution_disposition"] for row in rows).items()))
    manifest = {
        "contract_version": CONTRACT_VERSION,
        "status": (
            "pass"
            if count == len(portfolio) and not missing_prior and not extra_prior and gaps == 0
            else "fail"
        ),
        "observed_at": observation_time,
        "counts": {
            "portfolio_records": len(portfolio),
            "resolution_records": count,
            "resolution_gaps": gaps,
            "missing_prior_receipts": len(missing_prior),
            "extra_prior_receipts": len(extra_prior),
        },
        "dispositions": dispositions,
        "missing_prior_portfolio_ids": missing_prior,
        "extra_prior_portfolio_ids": extra_prior,
        "inputs": {
            portfolio_path.name: _sha256(portfolio_path),
            prior_receipt_path.name: _sha256(prior_receipt_path),
        },
        "outputs": {output_path.name: {"records": count, "sha256": digest}},
        "policies": {
            "blocked_or_human_is_explicitly_resolved": True,
            "resolved_does_not_mean_row_queryable": True,
            "raw_response_retained": False,
            "metadata_names_trusted": False,
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "manifest.json").write_bytes(_canonical(manifest) + b"\n")
    (output_dir / "SOURCE_PORTFOLIO_REPORT.md").write_text(
        "# Source portfolio live resolution\n\n"
        f"Status: **{manifest['status'].upper()}**\n\n"
        f"Portfolio records: {len(portfolio)}\n\n"
        f"Resolution gaps: {gaps}\n\n"
        f"Dispositions: `{json.dumps(dispositions, sort_keys=True)}`\n\n"
        "A blocked, human-only, lookup-only, fallback, or degraded source is resolved when "
        "that access condition has a bounded receipt. It is not claimed as bulk-queryable.\n",
        encoding="utf-8",
    )
    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portfolio", type=Path, required=True)
    parser.add_argument("--prior-receipt", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout-seconds", type=float, default=20)
    parser.add_argument("--attempts", type=int, default=2)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not 5 <= args.timeout_seconds <= 60 or not 1 <= args.attempts <= 4:
        raise ValueError("SOURCE_PROBE_BOUNDS_INVALID")
    probe = BoundedProbe(timeout_seconds=args.timeout_seconds, attempts=args.attempts)
    try:
        manifest = resolve_portfolio(
            portfolio_path=args.portfolio,
            prior_receipt_path=args.prior_receipt,
            output_dir=args.output_dir,
            probe=probe,
        )
    finally:
        probe.close()
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0 if manifest["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
