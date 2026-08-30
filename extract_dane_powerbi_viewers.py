#!/usr/bin/env python3
"""Extract metadata and three sample rows from DANE's public Power BI viewers."""

from __future__ import annotations

import gzip
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen


VIEWERS = {
    "edi_edid_2023": {
        "page_url": "https://sitios.dane.gov.co/EDI_EDID2023/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiYjBhNWQ4Y2UtMjNhZS00YThmLTkwZGItMDVlMmQ1ZjAzMGI0IiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
    "edi_edid_2024": {
        "page_url": "https://sitios.dane.gov.co/EDI_EDID2024/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiMDVkMTA5NzQtYzRmMS00NjIwLTg1NGQtNzJlNTJjZjIxMTUwIiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
    "edi_edid_2025": {
        "page_url": "https://sitios.dane.gov.co/EDI_EDID2025/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiMGEzMDAxODAtNGZkOC00MDI3LTljZjMtODBkYmQyMjQyNzQzIiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
    "national_accounts_retropolation": {
        "page_url": "https://sitios.dane.gov.co/retropolacion-cn/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiYmUyNTlkNTgtOTQzOC00MzhkLWE3NGQtOGZjYmZlZWMyMzcxIiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
    "environmental_input_output_simulator": {
        "page_url": "https://sitios.dane.gov.co/simulador-mip-ea/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiNDMwYzczNjYtNTEzZS00Zjk0LTg1NmMtZWQ5MDdhMWFkYjY5IiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
    "tourism": {
        "page_url": "https://sitios.dane.gov.co/turismo/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiZDEzMWU0ZWItYmI0Ny00YzZjLWFiZDEtMDA1NmFlNGZkMjQzIiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
    "migration": {
        "page_url": "https://sitios.dane.gov.co/visor-migracion-desagregacion/",
        "report_url": "https://app.powerbi.com/view?r=eyJrIjoiMTE2N2ZmYmQtNzlmMC00MDVkLThjMTctNjAwM2U3YjllN2JkIiwidCI6IjBkMWRlMzRkLWFmNDktNGJmNS1iOGVlLTNjM2M0NGNlNzk0MiIsImMiOjR9",  # gitleaks:allow -- public DANE publish-to-web URL
    },
}
OUTPUT = Path("dane-powerbi-viewer-tables.jsonl.gz")
UA = "col-data-engine-dane-powerbi/1.0 (+public-data-extraction)"
MAX_SAMPLE_COLUMNS = 25


def decode_response(raw: bytes, content_encoding: str | None) -> bytes:
    if content_encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    return raw


def request_bytes(url: str, headers: dict | None = None, data: bytes | None = None) -> bytes:
    merged = {"User-Agent": UA, "Accept": "application/json,*/*", **(headers or {})}
    last_error = None
    for attempt in range(3):
        request = Request(url, headers=merged, data=data, method="POST" if data is not None else "GET")
        try:
            with urlopen(request, timeout=180) as response:
                return decode_response(response.read(), response.headers.get("Content-Encoding"))
        except OSError as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.75 * (attempt + 1))
    raise last_error


def report_descriptor(report_url: str) -> tuple[str, str]:
    document = request_bytes(report_url).decode("utf-8", "replace")
    match = re.search(r"var resourceDescriptor = JSON.parse\('(.*?)'\);", document)
    cluster = re.search(r"var resolvedClusterUri = '([^']+)'", document)
    if not match or not cluster:
        raise ValueError("Power BI public resource descriptor or cluster was not found")
    descriptor = json.loads(match.group(1).replace('\\"', '"'))
    api_root = cluster.group(1).replace("-redirect.", "-api.").replace("global-", "").rstrip("/")
    return descriptor["k"], api_root


def api_headers(resource_key: str, *, post: bool = False) -> dict[str, str]:
    result = {
        "ActivityId": str(uuid.uuid4()),
        "RequestId": str(uuid.uuid4()),
        "X-PowerBI-ResourceKey": resource_key,
    }
    if post:
        result["Content-Type"] = "application/json;charset=UTF-8"
    return result


def get_json(url: str, resource_key: str) -> dict:
    return json.loads(request_bytes(url, api_headers(resource_key)))


def visible_columns(entity: dict) -> list[dict]:
    return [prop for prop in entity.get("Properties", []) if prop.get("Column") is not None and not prop.get("Hidden")]


def query_payload(model: dict, entity: dict, columns: list[dict]) -> dict:
    source = "t"
    selects = [
        {
            "Column": {"Expression": {"SourceRef": {"Source": source}}, "Property": column["Name"]},
            "Name": f"{entity['Name']}.{column['Name']}",
        }
        for column in columns
    ]
    query = {"Version": 2, "From": [{"Name": source, "Entity": entity["Name"], "Type": 0}], "Select": selects}
    command = {
        "SemanticQueryDataShapeCommand": {
            "Query": query,
            "Binding": {
                "Primary": {"Groupings": [{"Projections": list(range(len(selects)))}]},
                "DataReduction": {"DataVolume": 3, "Primary": {"Window": {"Count": 3}}},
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
                "ApplicationContext": {"DatasetId": model.get("dbName")},
            }
        ],
        "cancelQueries": [],
        "modelId": model["id"],
    }


def decode_rows(response: dict, column_types: dict[str, int]) -> tuple[list[dict], dict]:
    result_wrapper = response["results"][0]
    if result_wrapper.get("result", {}).get("error"):
        raise ValueError(json.dumps(result_wrapper["result"]["error"], ensure_ascii=False))
    result = result_wrapper["result"]["data"]
    select_names = {
        item["Value"]: item["Name"].split(".", 1)[-1]
        for item in result.get("descriptor", {}).get("Select", [])
        if item.get("Value") and item.get("Name")
    }
    datasets = result.get("dsr", {}).get("DS", [])
    if not datasets or not datasets[0].get("PH") or not datasets[0]["PH"][0].get("DM0"):
        return [], result.get("metrics", {})
    dataset = datasets[0]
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
            encoded_name = column.get("N")
            if encoded_name in encoded:
                value = encoded[encoded_name]
            elif repeated & (1 << index):
                value = previous[index]
            elif nulls & (1 << index):
                value = None
            else:
                value = values[cursor]
                cursor += 1
                dictionary_name = column.get("DN")
                if dictionary_name and isinstance(value, int):
                    value = dictionaries[dictionary_name][value]
            decoded.append(value)
        previous = decoded
        rows.append(dict(zip(names, decoded)))
    return rows[:3], result.get("metrics", {})


def table_record(viewer_id: str, viewer: dict, api_root: str, resource_key: str, model: dict, entity: dict) -> dict:
    columns = visible_columns(entity)
    selected = columns[:MAX_SAMPLE_COLUMNS]
    record = {
        "record_type": "powerbi_table",
        "dataset_group": "dane_public_powerbi_viewers",
        "dataset_id": f"powerbi:{model.get('dbName')}:{entity['Name']}",
        "viewer_id": viewer_id,
        "source_url": viewer["page_url"],
        "report_url": viewer["report_url"],
        "model_id": model["id"],
        "table_name": entity["Name"],
        "metadata": {
            "entity_schema": entity,
            "visible_column_count": len(columns),
            "sampled_columns": [column["Name"] for column in selected],
            "sample_column_limit": MAX_SAMPLE_COLUMNS,
        },
    }
    try:
        payload = json.dumps(query_payload(model, entity, selected), ensure_ascii=False, separators=(",", ":")).encode()
        response = json.loads(request_bytes(f"{api_root}/public/reports/querydata?synchronous=true", api_headers(resource_key, post=True), payload))
        rows, metrics = decode_rows(response, {column["Name"]: column.get("DataType") for column in selected})
        record.update({"ok": True, "rows": rows})
        record["metadata"]["query_metrics"] = metrics
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return record


def extract_viewer(viewer_id: str, viewer: dict) -> list[dict]:
    try:
        resource_key, api_root = report_descriptor(viewer["report_url"])
        models = get_json(f"{api_root}/public/reports/{resource_key}/modelsAndExploration?preferReadOnlySession=true", resource_key)
        conceptual = get_json(f"{api_root}/public/reports/{resource_key}/conceptualschema", resource_key)
    except Exception as exc:
        return [{"record_type": "powerbi_model", "dataset_group": "dane_public_powerbi_viewers", "dataset_id": f"powerbi:{viewer_id}", "viewer_id": viewer_id, "source_url": viewer["page_url"], "report_url": viewer["report_url"], "ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []}]

    records = []
    schemas_by_model = {item["modelId"]: item["schema"] for item in conceptual.get("schemas", [])}
    for model in models.get("models", []):
        schema = schemas_by_model.get(model["id"], {"Entities": []})
        entities = [
            entity
            for entity in schema.get("Entities", [])
            if not entity.get("Private")
            and not entity["Name"].startswith(("DateTable", "LocalDate"))
            and visible_columns(entity)
        ]
        records.append(
            {
                "record_type": "powerbi_model",
                "dataset_group": "dane_public_powerbi_viewers",
                "dataset_id": f"powerbi:{model.get('dbName')}",
                "viewer_id": viewer_id,
                "source_url": viewer["page_url"],
                "report_url": viewer["report_url"],
                "ok": True,
                "metadata": {"model": model, "table_count": len(entities), "tables": [entity["Name"] for entity in entities]},
                "rows": [],
            }
        )
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(table_record, viewer_id, viewer, api_root, resource_key, model, entity) for entity in entities]
            records.extend(future.result() for future in as_completed(futures))
    return records


def main() -> None:
    records = []
    for viewer_id, viewer in VIEWERS.items():
        records.extend(extract_viewer(viewer_id, viewer))
    records.sort(key=lambda item: (item.get("viewer_id", ""), item.get("record_type", ""), item.get("table_name", "")))
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    tables = [record for record in records if record["record_type"] == "powerbi_table"]
    print(json.dumps({"viewers": len(VIEWERS), "model_records": sum(r["record_type"] == "powerbi_model" for r in records), "table_records": len(tables), "successful_tables": sum(r.get("ok") is True for r in tables), "failed_tables": sum(r.get("ok") is not True for r in tables), "sample_rows": sum(len(r.get("rows", [])) for r in tables), "output": str(OUTPUT.resolve())}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
