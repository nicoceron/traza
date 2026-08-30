#!/usr/bin/env python3
"""Extract the public DANE/SEN certified statistical-operations Power BI dataset."""

from __future__ import annotations

import gzip
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen


REPORT_URL = "https://app.powerbi.com/view?r=eyJrIjoiNTc3N2JhY2ItMmU3YS00ODQxLWI1MDItYjhiMGZjOTEwMjI3IiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9"  # gitleaks:allow -- public DANE publish-to-web URL
VIEWER_URL = "https://sitios.dane.gov.co/OperacionesCertificadas/"
API_ROOT = "https://wabi-south-central-us-api.analysis.windows.net"
RESOURCE_KEY = "5777bacb-2e7a-4841-b502-b8b0fc910227"  # gitleaks:allow -- public Power BI resource identifier
MODEL_ID = 10280955
DATASET_ID = "d1d5040e-da31-4bfc-8db2-793eaf4b548b"
REPORT_ID = "e8392417-afe8-4aa5-bbb9-12ccf3ac0cff"
ENTITY = "operaciones"
FIELDS = [
    "CódigoEvaluación",
    "Entidad SEN",
    "Operación Estadística",
    "Tipo de Operación Estadística",
    "Norma",
    "Fechacertificación",
    "Vigencia",
    "Enlace",
    "esta_vigente",
    "Área Temática",
    "Año evaluación",
]
DATE_FIELDS = {"Fechacertificación", "Vigencia"}
OUTPUT = Path("dane-certified-operations.jsonl.gz")


def headers(*, post: bool = False) -> dict[str, str]:
    result = {
        "Accept": "application/json",
        "ActivityId": str(uuid.uuid4()),
        "RequestId": str(uuid.uuid4()),
        "X-PowerBI-ResourceKey": RESOURCE_KEY,
        "User-Agent": "col-data-engine-certified-operations/1.0 (+public-data-extraction)",
    }
    if post:
        result["Content-Type"] = "application/json;charset=UTF-8"
    return result


def get_json(url: str) -> dict:
    with urlopen(Request(url, headers=headers()), timeout=120) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw)


def query_payload(current_only: bool) -> dict:
    selects = []
    for field in FIELDS:
        item = {
            "Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": field},
            "Name": f"{ENTITY}.{field}",
        }
        selects.append(item)
    query = {
        "Version": 2,
        "From": [{"Name": "o", "Entity": ENTITY, "Type": 0}],
        "Select": selects,
        "OrderBy": [
            {
                "Direction": 2,
                "Expression": {"Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "Vigencia"}},
            }
        ],
    }
    if current_only:
        query["Where"] = [
            {
                "Condition": {
                    "In": {
                        "Expressions": [
                            {"Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "esta_vigente"}}
                        ],
                        "Values": [[{"Literal": {"Value": "'Sí'"}}]],
                    }
                }
            }
        ]
    command = {
        "SemanticQueryDataShapeCommand": {
            "Query": query,
            "Binding": {
                "Primary": {"Groupings": [{"Projections": list(range(len(FIELDS)))}]},
                "DataReduction": {"DataVolume": 6, "Primary": {"Window": {"Count": 10000}}},
                "Version": 1,
            },
            "ExecutionMetricsKind": 1,
        }
    }
    return {
        "version": "1.0.0",
        "queries": [
            {
                "Query": {"Commands": [command]},
                "QueryId": "",
                "ApplicationContext": {"DatasetId": DATASET_ID, "Sources": [{"ReportId": REPORT_ID}]},
            }
        ],
        "cancelQueries": [],
        "modelId": MODEL_ID,
    }


def post_query(current_only: bool) -> dict:
    body = json.dumps(query_payload(current_only), ensure_ascii=False, separators=(",", ":")).encode()
    request = Request(f"{API_ROOT}/public/reports/querydata?synchronous=true", data=body, headers=headers(post=True), method="POST")
    with urlopen(request, timeout=120) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw)


def iso_date(value):
    if not isinstance(value, (int, float)):
        return value
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()


def decode_rows(response: dict) -> tuple[list[dict], dict]:
    result = response["results"][0]["result"]["data"]
    select_names = {
        item["Value"]: item["Name"].split(".", 1)[-1]
        for item in result.get("descriptor", {}).get("Select", [])
        if item.get("Value") and item.get("Name")
    }
    dataset = result["dsr"]["DS"][0]
    matrix = dataset["PH"][0]["DM0"]
    schema = matrix[0].get("S", [])
    dictionaries = dataset.get("ValueDicts", {})
    names = [select_names.get(item["N"], item["N"]) for item in schema]
    previous = [None] * len(schema)
    rows = []
    for encoded in matrix:
        values = encoded.get("C", [])
        repeated = encoded.get("R", 0)
        nulls = encoded.get("Ø", 0)
        cursor = 0
        decoded = []
        for index, column in enumerate(schema):
            if repeated & (1 << index):
                value = previous[index]
            elif nulls & (1 << index):
                value = None
            else:
                value = values[cursor]
                cursor += 1
                dictionary_name = column.get("DN")
                if dictionary_name and isinstance(value, int):
                    value = dictionaries[dictionary_name][value]
            field = names[index]
            if field in DATE_FIELDS:
                value = iso_date(value)
            decoded.append(value)
        previous = decoded
        rows.append(dict(zip(names, decoded)))
    metrics = result.get("metrics", {})
    return rows, metrics


def main() -> None:
    models = get_json(f"{API_ROOT}/public/reports/{RESOURCE_KEY}/modelsAndExploration?preferReadOnlySession=true")
    conceptual = get_json(f"{API_ROOT}/public/reports/{RESOURCE_KEY}/conceptualschema")
    model = next(item for item in models["models"] if item["id"] == MODEL_ID)
    entity_schema = next(
        entity
        for schema in conceptual["schemas"]
        if schema["modelId"] == MODEL_ID
        for entity in schema["schema"]["Entities"]
        if entity["Name"] == ENTITY
    )
    all_rows, all_metrics = decode_rows(post_query(False))
    current_rows, current_metrics = decode_rows(post_query(True))
    record = {
        "record_type": "powerbi_public_dataset",
        "dataset_group": "sen_certified_statistical_operations",
        "dataset_id": f"powerbi:{DATASET_ID}:{ENTITY}",
        "source_url": VIEWER_URL,
        "report_url": REPORT_URL,
        "ok": True,
        "metadata": {
            "title": model.get("displayName"),
            "model_id": MODEL_ID,
            "dataset_id": DATASET_ID,
            "report_id": REPORT_ID,
            "resource_key": RESOURCE_KEY,
            "last_refresh_time": model.get("LastRefreshTime"),
            "next_refresh_time": model.get("NextRefreshTime"),
            "size_mb": model.get("sizeInMBs"),
            "entity": ENTITY,
            "properties": entity_schema.get("Properties", []),
            "row_count": len(all_rows),
            "current_row_count": len(current_rows),
            "current_definition": "esta_vigente = Sí",
            "all_query_metrics": all_metrics,
            "current_query_metrics": current_metrics,
        },
        "rows": all_rows[:3],
        "current_rows": current_rows[:3],
    }
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(
        json.dumps(
            {
                "datasets": 1,
                "rows": len(all_rows),
                "current_rows": len(current_rows),
                "sample_rows": len(record["rows"]),
                "current_sample_rows": len(record["current_rows"]),
                "last_refresh_time": model.get("LastRefreshTime"),
                "output": str(OUTPUT.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
