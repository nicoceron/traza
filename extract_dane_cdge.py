#!/usr/bin/env python3
"""Export the public DANE Centro de Datos Geoestadísticos Search API catalog."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BASE = "https://cdge.dane.gov.co/api/search/v1"
UA = "col-data-engine-dane-cdge-export/1.0 (+public-catalog-extraction)"


def get_json(url: str) -> dict:
    request = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8"))


def all_items(collection: str) -> list[dict]:
    url = f"{BASE}/collections/{collection}/items?limit=100"
    items: list[dict] = []
    while url:
        page = get_json(url)
        items.extend(page.get("features", []))
        url = next((link.get("href") for link in page.get("links", []) if link.get("rel") == "next"), "")
    return items


def sample_feature_service(url: str) -> dict:
    result: dict = {"service_url": url, "metadata": None, "layers": []}
    try:
        service_url = url.rstrip("/")
        result["metadata"] = get_json(service_url + "?f=pjson")
        refs = result["metadata"].get("layers", []) + result["metadata"].get("tables", [])
        for ref in refs:
            layer_url = f"{service_url}/{ref['id']}"
            layer = {"id": ref.get("id"), "name": ref.get("name"), "metadata": get_json(layer_url + "?f=pjson")}
            query = layer_url + "/query?" + urlencode({"where": "1=1", "outFields": "*", "resultRecordCount": "3", "returnGeometry": "true", "f": "json"})
            payload = get_json(query)
            layer["rows_endpoint"] = query
            layer["rows"] = payload.get("features", [])
            if "error" in payload:
                layer["error"] = payload["error"]
            result["layers"].append(layer)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def main() -> None:
    output = Path("dane-cdge-catalog.jsonl.gz")
    items = all_items("all")
    dataset_ids = {item["id"] for item in all_items("dataset")}
    dataset_samples = {}
    for item in items:
        if item["id"] not in dataset_ids:
            continue
        properties = item.get("properties", {})
        url = properties.get("url")
        dataset_samples[item["id"]] = sample_feature_service(url) if url else {"error": "dataset URL missing"}

    with gzip.open(output, "wt", encoding="utf-8") as handle:
        for item in items:
            record = {
                "catalog": "https://cdge.dane.gov.co/api/search/v1/collections/all/items",
                "item_id": item.get("id"),
                "metadata": item,
            }
            if item.get("id") in dataset_samples:
                record["dataset_samples"] = dataset_samples[item["id"]]
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"items": len(items), "datasets": len(dataset_ids), "output": str(output.resolve())}, indent=2))


if __name__ == "__main__":
    main()
