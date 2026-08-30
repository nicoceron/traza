#!/usr/bin/env python3
"""Inventory the public SIPSA wholesale-price API and sample its dimensions."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen


BASE = "https://sen.dane.gov.co/variacionPrecioMayoristaSipsa_ws/rest/SipsaServices"
UA = "col-data-engine-dane-sipsa-api/1.0 (+public-data-extraction)"


def request_json(method: str, path: str, payload: dict | None = None) -> tuple[object, str]:
    url = f"{BASE}/{path.lstrip('/')}"
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json", "User-Agent": UA}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method=method)
    with urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode("utf-8")), url


def record(name: str, method: str, path: str, purpose: str, payload: dict | None = None) -> dict:
    try:
        value, url = request_json(method, path, payload)
        if isinstance(value, list):
            rows = value[:3]
            keys = sorted({key for row in value if isinstance(row, dict) for key in row})
            count = len(value)
        elif isinstance(value, dict):
            rows = [value]
            keys = sorted(value)
            count = 1
        else:
            rows, keys, count = [], [], 0
        return {"dataset_id": f"SIPSA:{name}", "source_url": url, "method": method, "request_body": payload, "purpose": purpose, "ok": True, "response_type": type(value).__name__, "response_count": count, "headers": keys, "rows": rows}
    except Exception as exc:
        return {"dataset_id": f"SIPSA:{name}", "source_url": f"{BASE}/{path.lstrip('/')}", "method": method, "request_body": payload, "purpose": purpose, "ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []}


def main() -> None:
    records = []
    departments = record("departments", "GET", "selectAllDptos/", "Department dimension")
    records.append(departments)

    dept_rows = departments.get("rows", [])
    department_code = str((dept_rows[0] if dept_rows else {}).get("COD_DEP", "05"))
    cities = record("cities_by_department", "GET", f"selectAllCitiesByDpto/{quote(department_code)}", "City dimension for the first returned department")
    records.append(cities)

    city_rows = cities.get("rows", [])
    city_code = str((city_rows[0] if city_rows else {}).get("COD_MUN", "05001"))
    products = record("products_by_city", "GET", f"selectAllProductsByCity/{quote(city_code)}", "Product dimension for the first returned city")
    records.append(products)

    product_rows = products.get("rows", [])
    product_code = str((product_rows[0] if product_rows else {}).get("COD_ART", "6101"))
    payload = {"depcod": department_code, "codmun": city_code, "codart": product_code, "archivoCsv": f"{city_code}{product_code}", "fechaIni": "20240101", "fechaFin": "20241231", "tipoReporte": "day"}
    records.append(record("daily_product_series", "POST", "selectAllInfoProduct/", "Parameterized daily wholesale-price series; representative first department/city/product and 2024 date range", payload))

    output = Path("dane-sipsa-api.jsonl.gz")
    with gzip.open(output, "wt", encoding="utf-8") as handle:
        for item in records:
            handle.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"endpoint_records": len(records), "successful": sum(r.get("ok") for r in records), "sample_rows": sum(len(r.get("rows", [])) for r in records), "output": str(output.resolve()), "coverage_note": "SIPSA is parameterized by department, city, product, date range, and report type; this is endpoint/schema inventory plus a representative series, not every Cartesian query."}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
