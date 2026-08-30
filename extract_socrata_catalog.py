#!/usr/bin/env python3
"""Export every dataset in a Socrata portal with full metadata and 3 rows.

Credentials are read only from environment variables. The output is JSONL
inside gzip so the job can resume without holding the complete export in RAM.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_DOMAIN = "datos.gov.co"
CATALOG_URL = "https://api.us.socrata.com/api/catalog/v1"
MAX_CATALOG_PAGE = 1000
USER_AGENT = "col-data-engine-socrata-export/1.0"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class SocrataClient:
    def __init__(self, key_id: str, key_secret: str, timeout: int = 90):
        token = base64.b64encode(f"{key_id}:{key_secret}".encode()).decode()
        self.auth_header = f"Basic {token}"
        self.timeout = timeout

    def get_json(self, url: str, attempts: int = 5) -> Any:
        last_error: Exception | None = None
        for attempt in range(attempts):
            request = Request(
                url,
                headers={
                    "Accept": "application/json",
                    "Authorization": self.auth_header,
                    "User-Agent": USER_AGENT,
                },
            )
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read())
            except HTTPError as exc:
                last_error = exc
                # Retry transient throttling and server errors. Keep 4xx
                # errors visible in the final record instead of hiding them.
                if exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                    raise
                retry_after = exc.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else 2**attempt
                time.sleep(min(delay, 60))
            except (URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
                time.sleep(min(2**attempt, 60))
        assert last_error is not None
        raise last_error


def fetch_catalog(client: SocrataClient, domain: str) -> tuple[list[dict[str, Any]], int]:
    """Deep-scroll the portal catalog, which is capped at 10,000 per query."""
    datasets: list[dict[str, Any]] = []
    seen: set[str] = set()
    scroll_id = "0"
    reported_total = 0

    while True:
        params = {
            "domains": domain,
            "search_context": domain,
            "only": "datasets",
            "scroll_id": scroll_id,
            "limit": str(MAX_CATALOG_PAGE),
        }
        payload = client.get_json(f"{CATALOG_URL}?{urlencode(params)}")
        reported_total = max(reported_total, int(payload.get("resultSetSize", 0)))
        page = payload.get("results", [])
        if not page:
            break

        added = 0
        for item in page:
            resource = item.get("resource", {})
            dataset_id = resource.get("id")
            if dataset_id and dataset_id not in seen:
                seen.add(dataset_id)
                datasets.append(item)
                added += 1

        if len(page) < MAX_CATALOG_PAGE or added == 0:
            break
        scroll_id = page[-1].get("resource", {}).get("id")
        if not scroll_id:
            break

    return datasets, reported_total


def fetch_dataset(client: SocrataClient, catalog_item: dict[str, Any], domain: str) -> dict[str, Any]:
    resource = catalog_item.get("resource", {})
    dataset_id = resource.get("id")
    rows_query = urlencode({"$limit": "3", "$order": ":id"})
    metadata_url = f"https://{domain}/api/views/{dataset_id}"
    rows_url = f"https://{domain}/resource/{dataset_id}.json?{rows_query}"
    result: dict[str, Any] = {
        "dataset_id": dataset_id,
        "domain": domain,
        "retrieved_at": utc_now(),
        "catalog": catalog_item,
        "metadata_endpoint": metadata_url,
        "rows_endpoint": rows_url,
    }

    for label, url in (("metadata", metadata_url), ("rows", rows_url)):
        try:
            result[label] = client.get_json(url)
        except Exception as exc:  # preserve partial results and continue
            result[label] = None
            result.setdefault("errors", []).append(
                {
                    "part": label,
                    "type": type(exc).__name__,
                    "message": str(exc),
                }
            )
    result["ok"] = "errors" not in result
    return result


def read_completed(path: Path) -> set[str]:
    if not path.exists():
        return set()
    completed: set[str] = set()
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            dataset_id = record.get("dataset_id")
            if dataset_id:
                completed.add(dataset_id)
    return completed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", default=DEFAULT_DOMAIN)
    parser.add_argument("--output", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--manifest", type=Path, default=Path("datos-gov-co-export-manifest.json"))
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    key_id = os.environ.get("SOCRATA_API_KEY_ID")
    key_secret = os.environ.get("SOCRATA_API_KEY_SECRET")
    if not key_id or not key_secret:
        print("Set SOCRATA_API_KEY_ID and SOCRATA_API_KEY_SECRET.", file=sys.stderr)
        return 2

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    client = SocrataClient(key_id, key_secret)
    catalog, reported_total = fetch_catalog(client, args.domain)
    completed = read_completed(args.output)
    pending = [item for item in catalog if item.get("resource", {}).get("id") not in completed]

    manifest: dict[str, Any] = {
        "domain": args.domain,
        "catalog_endpoint": CATALOG_URL,
        "catalog_filter": {"domains": args.domain, "search_context": args.domain, "only": "datasets"},
        "retrieved_at": utc_now(),
        "catalog_reported_total": reported_total,
        "catalog_dataset_count": len(catalog),
        "already_completed": len(completed),
        "pending_at_start": len(pending),
        "workers": args.workers,
        "output": str(args.output.resolve()),
        "status": "running",
    }
    args.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    write_lock = threading.Lock()
    done = len(completed)
    failures = 0
    mode = "at" if args.output.exists() else "wt"
    with gzip.open(args.output, mode, encoding="utf-8") as output_handle:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            future_map = {
                pool.submit(fetch_dataset, client, item, args.domain): item.get("resource", {}).get("id")
                for item in pending
            }
            for future in as_completed(future_map):
                record = future.result()
                if not record.get("ok"):
                    failures += 1
                with write_lock:
                    output_handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                    output_handle.flush()
                done += 1
                if done % 100 == 0 or done == len(catalog):
                    print(f"completed {done}/{len(catalog)}; failures={failures}", flush=True)

    manifest.update({
        "completed": done,
        "failures_this_run": failures,
        "status": "complete" if done == len(catalog) else "partial",
        "finished_at": utc_now(),
    })
    args.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if done == len(catalog) and failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
