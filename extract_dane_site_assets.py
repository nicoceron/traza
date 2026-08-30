#!/usr/bin/env python3
"""Discover and sample public data assets linked by DANE thematic viewers."""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from lxml import html


THEMES_URL = "https://www.dane.gov.co/index.php/estadisticas-por-tema"
ALLOWED_HOSTS = {"sitios.dane.gov.co", "formularios.dane.gov.co", "sen.dane.gov.co"}
UA = "col-data-engine-dane-site-assets/1.0 (+public-viewer-asset-extraction)"
VENDOR_PARTS = ("angular", "bootstrap", "jquery", "c3", "highcharts", "popper", "google", "font", "powerbi")
EXTENSIONS = (".json", ".csv", ".tsv", ".geojson", ".xlsx", ".xls", ".zip")
OUTPUT = Path("dane-site-viewer-assets.jsonl.gz")


def get_bytes(url: str, limit: int = 20_000_000) -> tuple[bytes, str]:
    request = Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urlopen(request, timeout=60) as response:
        return response.read(limit), response.headers.get("Content-Type", "")


def seed_pages() -> list[str]:
    document, _ = get_bytes(THEMES_URL, 5_000_000)
    tree = html.fromstring(document)
    pages = []
    for anchor in tree.xpath("//a[@href]"):
        url = urljoin(THEMES_URL, anchor.get("href"))
        if urlparse(url).netloc in ALLOWED_HOSTS and url not in pages:
            pages.append(url)
    # DANE removes older viewers from the current topic page while their data
    # assets remain live. Preserve every previously discovered official seed.
    if OUTPUT.exists():
        with gzip.open(OUTPUT, "rt", encoding="utf-8") as handle:
            for line in handle:
                for url in json.loads(line).get("source_pages", []):
                    if urlparse(url).netloc in ALLOWED_HOSTS and url not in pages:
                        pages.append(url)
    return pages


def local_scripts(page_url: str, document: bytes) -> list[str]:
    tree = html.fromstring(document)
    scripts = []
    for src in tree.xpath("//script[@src]/@src"):
        url = urljoin(page_url, src)
        path = urlparse(url).path.lower()
        if urlparse(url).netloc in ALLOWED_HOSTS and "/bower_components/" not in path and "/libraries/" not in path and not any(part in path for part in VENDOR_PARTS):
            scripts.append(url)
    return scripts


def candidate_assets(script_url: str, page_url: str, script: str) -> set[str]:
    pattern = r"(?:https?://[^\"'`\s<>]+|(?:\.\.?/|/)?[^\"'`\s<>]+(?:\.json|\.csv|\.tsv|\.geojson|\.xlsx|\.xls|\.zip)(?:\?[^\"'`\s<>]*)?)"
    candidates = set()
    for raw in re.findall(pattern, script, re.IGNORECASE):
        if any(ch in raw for ch in "){};,=\\\n") or len(raw) > 300:
            continue
        if raw.startswith("http"):
            url = raw
        elif raw.startswith("/"):
            url = urljoin(page_url, raw)
        elif raw.startswith("."):
            url = urljoin(script_url, raw)
        else:
            url = urljoin(page_url, raw)
        if urlparse(url).netloc in ALLOWED_HOSTS:
            candidates.add(url)
    return candidates


def parse_csv(raw: bytes) -> dict:
    text = raw.decode("utf-8-sig", "replace")
    lines = text.splitlines()
    if not lines:
        return {"format": "csv", "headers": [], "rows": []}
    delimiter = max((",", ";", "\t", "|"), key=lambda d: lines[0].count(d))
    values = list(csv.reader(io.StringIO("\n".join(lines[:5])), delimiter=delimiter))
    headers = values[0] if values else []
    return {"format": "csv", "delimiter": delimiter, "headers": headers, "rows": [dict(zip(headers, row)) for row in values[1:4]]}


def safe_json(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [safe_json(x) for x in value]
    if isinstance(value, dict):
        return {str(k): safe_json(v) for k, v in value.items()}
    return str(value)


def sample_asset(url: str, source_pages: list[str]) -> dict:
    record = {"asset_url": url, "source_pages": source_pages}
    try:
        raw, content_type = get_bytes(url)
        record.update({"content_type": content_type, "bytes": len(raw)})
        lower = urlparse(url).path.lower()
        if lower.endswith((".json", ".geojson")) or "json" in content_type.lower():
            value = json.loads(raw.decode("utf-8-sig", "replace"))
            record["metadata"] = {"json_type": type(value).__name__, "keys": list(value)[:100] if isinstance(value, dict) else None}
            if isinstance(value, list):
                record["rows"] = safe_json(value[:3])
            elif isinstance(value, dict) and isinstance(value.get("features"), list):
                record["rows"] = safe_json(value["features"][:3])
            elif isinstance(value, dict):
                record["rows"] = safe_json([value])
            else:
                record["rows"] = []
            record["ok"] = True
        elif lower.endswith((".csv", ".tsv")) or "csv" in content_type.lower():
            record.update(parse_csv(raw))
            record["ok"] = True
        else:
            record["metadata"] = {"format": Path(lower).suffix.lstrip(".") or content_type}
            record["rows"] = []
            record["status"] = "unsupported_asset_format"
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return record


def main() -> None:
    pages = seed_pages()
    page_documents = {}
    all_scripts = []
    for page in pages:
        try:
            document, _ = get_bytes(page, 3_000_000)
            page_documents[page] = document
            all_scripts.extend((page, script) for script in local_scripts(page, document))
        except Exception:
            continue

    asset_sources: dict[str, set[str]] = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(get_bytes, script, 20_000_000): (page, script) for page, script in all_scripts}
        for future in as_completed(futures):
            page, script = futures[future]
            try:
                body, _ = future.result()
            except Exception:
                continue
            for asset in candidate_assets(script, page, body.decode("utf-8", "replace")):
                asset_sources.setdefault(asset, set()).add(page)

    assets = sorted(asset_sources)
    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = {pool.submit(sample_asset, asset, sorted(asset_sources[asset])): asset for asset in assets}
        records = [future.result() for future in as_completed(futures)]
    records.sort(key=lambda record: record["asset_url"])

    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"seed_pages": len(pages), "scripts": len(all_scripts), "assets": len(records), "output": str(OUTPUT.resolve())}, indent=2))


if __name__ == "__main__":
    main()
