#!/usr/bin/env python3
"""Extract the public SIEP SDMX catalog and three observations per dataflow."""

from __future__ import annotations

import csv
import gzip
import io
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote
from urllib.request import Request, urlopen
from pathlib import Path


BASE = "https://siep.dane.gov.co/nsi-jax-ws/rest"
UA = "col-data-engine-dane-siep-sdmx/1.0 (+public-data-extraction)"
JSON_ACCEPT = "application/vnd.sdmx.structure+json;version=1.0"
CSV_ACCEPT = "text/csv"


def fetch_json(url: str) -> dict:
    req = Request(url, headers={"Accept": JSON_ACCEPT, "User-Agent": UA})
    with urlopen(req, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))


def flow_catalog() -> tuple[list[dict], dict[str, dict]]:
    payload = fetch_json(f"{BASE}/dataflow/all/all/latest")
    flows = payload.get("data", {}).get("dataflows", [])
    structures: dict[str, dict] = {}
    for flow in flows:
        ref = flow.get("structure", "")
        if ":" not in ref or "=" not in ref:
            continue
        agency, tail = ref.rsplit("=", 1)[-1].split(":", 1)
        structure_id, version = tail.rsplit("(", 1)
        version = version.rstrip(")")
        key = f"{agency}:{structure_id}:{version}"
        structures.setdefault(key, {"agency": agency, "id": structure_id, "version": version})
    return flows, structures


def sample_rows(flow: dict) -> dict:
    agency = flow["agencyID"]
    flow_id = flow["id"]
    version = flow["version"]
    url = f"{BASE}/data/{quote(agency)},{quote(flow_id)},{quote(version)}/all"
    record = {
        "dataset_id": f"{agency}:{flow_id}:{version}",
        "data_url": url,
        "metadata": flow,
        "format": "csv",
    }
    try:
        last_error = None
        raw = b""
        content_type = ""
        used_url = url
        # A few SDMX flows fail on an unrestricted server-side query. Retry with
        # a bounded recent period, then with the standard observation limiter.
        for candidate in (url, f"{url}?startPeriod=2023&endPeriod=2023", f"{url}?startPeriod=2024&endPeriod=2024", f"{url}?firstNObservations=3"):
            try:
                req = Request(candidate, headers={"Accept": CSV_ACCEPT, "User-Agent": UA})
                with urlopen(req, timeout=120) as response:
                    raw = response.read()
                    content_type = response.headers.get("Content-Type", "")
                used_url = candidate
                break
            except Exception as exc:
                last_error = exc
        if not raw:
            raise last_error or RuntimeError("empty response")
        text = raw.decode("utf-8-sig", "replace")
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for row in reader:
            rows.append(dict(row))
            if len(rows) == 3:
                break
        record.update({"ok": True, "query_url": used_url, "content_type": content_type, "bytes": len(raw), "headers": reader.fieldnames or [], "rows": rows})
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "headers": [], "rows": []})
    return record


def main() -> None:
    flows, structure_refs = flow_catalog()
    structures = {}
    for key, ref in structure_refs.items():
        try:
            url = f"{BASE}/datastructure/{quote(ref['agency'])}/{quote(ref['id'])}/{quote(ref['version'])}"
            structures[key] = {"url": url, "metadata": fetch_json(url)}
        except Exception as exc:
            structures[key] = {"error": f"{type(exc).__name__}: {exc}", "metadata": None}

    records = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(sample_rows, flow) for flow in flows]
        for future in as_completed(futures):
            records.append(future.result())
    records.sort(key=lambda x: x["dataset_id"])
    for record in records:
        flow = record["metadata"]
        ref = flow.get("structure", "")
        if "=" in ref:
            agency, tail = ref.rsplit("=", 1)[-1].split(":", 1)
            sid, version = tail.rsplit("(", 1)
            key = f"{agency}:{sid}:{version.rstrip(')')}"
            record["structure_ref"] = key

    output = Path("dane-siep-sdmx-dataflows.jsonl.gz")
    with gzip.open(output, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"record_type": "catalog", "source": f"{BASE}/dataflow/all/all/latest", "dataflow_count": len(flows), "structures": structures}, ensure_ascii=False, separators=(",", ":")) + "\n")
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    summary = {"dataflows": len(records), "successful_data_queries": sum(r.get("ok") is True for r in records), "failed_data_queries": sum(r.get("ok") is not True for r in records), "structures": len(structures), "sample_rows": sum(len(r.get("rows", [])) for r in records), "output": str(output.resolve())}
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
