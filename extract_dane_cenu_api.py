#!/usr/bin/env python3
"""Extract CENU public API metadata and three-row samples for every module variable."""

from __future__ import annotations

import gzip
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen


APP_URL = "https://censoeconomiconacionalurbano.dane.gov.co/resultados/"
API_ROOT = "https://censoeconomiconacionalurbano.dane.gov.co/backend"
OPENAPI_URL = f"{API_ROOT}/openapi.json"
OUTPUT = Path("dane-cenu-api.jsonl.gz")
UA = "col-data-engine-dane-cenu/1.0 (+public-data-extraction)"


def request_json(url: str, payload: dict | None = None):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode() if payload is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if body:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method="POST" if body else "GET")
    with urlopen(request, timeout=240) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def request_text(url: str) -> str:
    with urlopen(Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"}), timeout=240) as response:
        return response.read().decode("utf-8", "replace")


def sample_static_asset(url: str) -> dict:
    record = {
        "record_type": "cenu_static_dataset",
        "dataset_group": "dane_cenu_2024",
        "dataset_id": f"cenu-static:{url.removeprefix(APP_URL)}",
        "source_url": url,
    }
    try:
        value = request_json(url)
        if isinstance(value, list):
            rows = value[:3]
            metadata = {"json_type": "list", "row_count": len(value)}
        elif isinstance(value, dict) and isinstance(value.get("features"), list):
            rows = value["features"][:3]
            metadata = {"json_type": "FeatureCollection", "row_count": len(value["features"]), "keys": list(value)}
        elif isinstance(value, dict):
            rows = [value]
            metadata = {"json_type": "dict", "keys": list(value)}
        else:
            rows = []
            metadata = {"json_type": type(value).__name__}
        record.update({"ok": True, "metadata": metadata, "rows": rows})
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "metadata": {}, "rows": []})
    return record


def flatten_geography(value: dict) -> list[dict]:
    rows = []
    for department in value.get("departments", []):
        for municipality in department.get("municipalities", []):
            rows.append(
                {
                    "department_id": department.get("id"),
                    "department_name": department.get("name"),
                    "department_information": department.get("information"),
                    "municipality_id": municipality.get("id"),
                    "municipality_name": municipality.get("name"),
                    "municipality_information": municipality.get("information"),
                    "economic_units_count": municipality.get("economic_units_count"),
                }
            )
    return rows


def main() -> None:
    openapi = request_json(OPENAPI_URL)
    request_schema = openapi["components"]["schemas"]["FlexibleQueryRequest"]
    module_variables = request_schema.get("x-module-variables", {})
    modules = list(request_schema["properties"]["module"]["enum"])
    universes = request_json(f"{API_ROOT}/api/v1/structural/modules-universes")
    records = [
        {
            "record_type": "cenu_openapi",
            "dataset_group": "dane_cenu_2024",
            "dataset_id": "cenu-api:openapi",
            "source_url": OPENAPI_URL,
            "ok": True,
            "metadata": {
                "openapi": openapi,
                "privacy_rule": "Municipalities with 30 or fewer economic units are suppressed (null) by DANE's statistical anonymization policy.",
                "module_count": len(modules),
                "declared_variable_count": sum(len(value) for value in module_variables.values()),
            },
            "rows": [{"module": module, **universes[module]} for module in modules[:3]],
        },
        {
            "record_type": "cenu_module_universes",
            "dataset_group": "dane_cenu_2024",
            "dataset_id": "cenu-api:module-universes",
            "source_url": f"{API_ROOT}/api/v1/structural/modules-universes",
            "ok": True,
            "metadata": {"modules": universes, "module_count": len(universes)},
            "rows": [{"module": module, **value} for module, value in list(universes.items())[:3]],
        },
    ]

    for module in modules:
        declared = module_variables.get(module, [])
        variables = [item["field"] for item in declared]
        response = request_json(
            f"{API_ROOT}/api/v1/structural/general",
            {"module": module, "variables": variables, "granularity": "country"},
        )
        returned = response.get("pais", {}).get("variables", {})
        declared_by_name = {item["field"]: item for item in declared}
        for variable, result in returned.items():
            records.append(
                {
                    "record_type": "cenu_module_variable",
                    "dataset_group": "dane_cenu_2024",
                    "dataset_id": f"cenu-api:{module}:{variable}",
                    "source_url": f"{API_ROOT}/api/v1/structural/general",
                    "ok": True,
                    "metadata": {
                        "module": module,
                        "module_universe": response.get("module_total_count"),
                        "variable": variable,
                        "declared_variable": variable in declared_by_name,
                        "aliases": declared_by_name.get(variable, {}).get("aliases"),
                        "total_count": result.get("total_count"),
                        "total_value": result.get("total_value"),
                        "average": result.get("average"),
                        "returned_value_count": len(result.get("values", [])),
                        "query_filters": response.get("filtros_aplicados"),
                        "result_schema": openapi["components"]["schemas"]["VariableResult"],
                    },
                    "rows": result.get("values", [])[:3],
                }
            )

    def geography_record(module: str) -> dict:
        url = f"{API_ROOT}/api/v1/geography/departments-municipalities?{urlencode({'module': module})}"
        record = {
            "record_type": "cenu_module_geography",
            "dataset_group": "dane_cenu_2024",
            "dataset_id": f"cenu-api:{module}:geography",
            "source_url": url,
        }
        try:
            value = request_json(url)
            rows = flatten_geography(value)
            record.update(
                {
                    "ok": True,
                    "metadata": {
                        "module": module,
                        "country_information": value.get("information"),
                        "department_count": len(value.get("departments", [])),
                        "municipality_count": len(rows),
                        "row_definition": "One municipality with department and demographic metadata plus module-specific economic unit count.",
                    },
                    "rows": rows[:3],
                }
            )
        except Exception as exc:
            record.update({"ok": False, "metadata": {"module": module}, "rows": [], "error": f"{type(exc).__name__}: {exc}"})
        return record

    with ThreadPoolExecutor(max_workers=5) as pool:
        records.extend(future.result() for future in as_completed([pool.submit(geography_record, module) for module in modules]))

    map_counts = request_json(f"{API_ROOT}/api/v1/structural/map-count-departments")
    map_rows = map_counts if isinstance(map_counts, list) else [{"department_id": key, "economic_units_count": value} for key, value in map_counts.items()]
    records.append(
        {
            "record_type": "cenu_department_counts",
            "dataset_group": "dane_cenu_2024",
            "dataset_id": "cenu-api:department-counts",
            "source_url": f"{API_ROOT}/api/v1/structural/map-count-departments",
            "ok": True,
            "metadata": {"row_count": len(map_rows), "raw_type": type(map_counts).__name__},
            "rows": map_rows[:3],
        }
    )

    app_document = request_text(APP_URL)
    script_match = re.search(r'<script[^>]+src="([^"]*assets/index-[^"]+\.js)"', app_document)
    if not script_match:
        raise ValueError("CENU application bundle was not found")
    script_url = urljoin(APP_URL, script_match.group(1))
    application = request_text(script_url)
    static_paths = sorted(set(re.findall(r"data/[A-Za-z0-9_./-]+\.(?:json|geojson)", application)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        records.extend(future.result() for future in as_completed([pool.submit(sample_static_asset, f"{APP_URL}{path}") for path in static_paths]))

    records.sort(key=lambda record: record["dataset_id"])
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(
        json.dumps(
            {
                "datasets": len(records),
                "modules": len(modules),
                "declared_variables": sum(len(value) for value in module_variables.values()),
                "variable_datasets": sum(record["record_type"] == "cenu_module_variable" for record in records),
                "geography_datasets": sum(record["record_type"] == "cenu_module_geography" for record in records),
                "static_datasets": sum(record["record_type"] == "cenu_static_dataset" for record in records),
                "successful_datasets": sum(record.get("ok") is True for record in records),
                "failed_datasets": sum(record.get("ok") is not True for record in records),
                "sample_rows": sum(len(record.get("rows", [])) for record in records),
                "module_universes": universes,
                "output": str(OUTPUT.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
