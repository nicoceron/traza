#!/usr/bin/env python3
"""Extract DANE's public ANDA and Geoportal machine-readable corpora.

The ANDA side exports every study's JSON metadata, public microdata-file
metadata, and samples from each tabular member in those files. The Geoportal
side exports ArcGIS service/layer metadata and up to three feature rows.

The script is resumable at the study/service level and writes compressed JSONL
records. It intentionally does not include credentials: these public DANE
endpoints are accessed with a descriptive User-Agent only.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import math
import os
import re
import shutil
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin
from urllib.request import Request, urlopen

from lxml import html as lxml_html


USER_AGENT = "col-data-engine-dane-export/1.0 (+public-catalog-extraction)"
ANDA_BASE = "https://microdatos.dane.gov.co/index.php/"
GEOPORTAL_BASE = "https://geoportal.dane.gov.co/mparcgis/rest/services/"


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def safe_value(value: Any) -> Any:
    """Make pandas/numpy/date values JSON-compatible without NaN literals."""
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, dict):
        return {str(k): safe_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe_value(v) for v in value]
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return safe_value(item())
        except Exception:
            pass
    return str(value)


class PublicHttp:
    def __init__(self, timeout: int = 180):
        self.timeout = timeout

    def get_bytes(self, url: str, attempts: int = 5) -> bytes:
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
                with urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except HTTPError as exc:
                last = exc
                if exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                    raise
                retry = exc.headers.get("Retry-After")
                time.sleep(float(retry) if retry and retry.isdigit() else min(2**attempt, 60))
            except (URLError, TimeoutError) as exc:
                last = exc
                time.sleep(min(2**attempt, 60))
        assert last is not None
        raise last

    def download(self, url: str, destination: Path, attempts: int = 5) -> int:
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
                total = 0
                with urlopen(request, timeout=self.timeout) as response, destination.open("wb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        total += len(chunk)
                return total
            except HTTPError as exc:
                last = exc
                if exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                    raise
                retry = exc.headers.get("Retry-After")
                time.sleep(float(retry) if retry and retry.isdigit() else min(2**attempt, 60))
            except (URLError, TimeoutError) as exc:
                last = exc
                time.sleep(min(2**attempt, 60))
        assert last is not None
        raise last


def json_get(http: PublicHttp, url: str) -> Any:
    return json.loads(http.get_bytes(url).decode("utf-8"))


def parse_catalog_ids(http: PublicHttp) -> list[int]:
    ids: set[int] = set()
    for page in range(1, 100):
        page_url = f"{ANDA_BASE}catalog/?page={page}"
        document = http.get_bytes(page_url).decode("utf-8", "replace")
        found = {int(x) for x in re.findall(r"index\.php/catalog/(\d+)(?:[\"/?#])", document)}
        if not found:
            break
        ids.update(found)
    return sorted(ids)


def parse_data_files(study_id: int, document: bytes) -> list[dict[str, Any]]:
    tree = lxml_html.fromstring(document)
    files: list[dict[str, Any]] = []
    for resource in tree.xpath('//div[contains(concat(" ", normalize-space(@class), " "), " resource ") and @data-file-type="microdata"]'):
        image = resource.xpath('.//input[@type="image"]')[0:1]
        if not image:
            continue
        image = image[0]
        onclick = image.get("onclick", "")
        match = re.search(r"mostrarModal\(['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)", onclick)
        download_url = match.group(2).strip() if match else ""
        file_name = match.group(1).strip() if match else image.get("title", "")
        file_id_match = re.search(r"/download/(\d+)", download_url)
        if not file_id_match:
            continue
        alt = image.get("alt", "")
        declared = re.search(r"Descargar\s*\[([^]]+)\]", alt)
        label = declared.group(1) if declared else None
        fmt, declared_size = (label.split(",", 1) + [None])[:2] if label and "," in label else (label, None)
        files.append(
            {
                "file_id": file_id_match.group(1),
                "name": file_name,
                "format": fmt.strip() if fmt else None,
                "declared_size": declared_size.strip() if declared_size else None,
                "download_url": download_url,
            }
        )
    return files


def unique_headers(headers: Iterable[Any]) -> list[str]:
    result: list[str] = []
    used: dict[str, int] = {}
    for index, header in enumerate(headers, 1):
        key = str(header or f"column_{index}").strip() or f"column_{index}"
        used[key] = used.get(key, 0) + 1
        result.append(key if used[key] == 1 else f"{key}_{used[key]}")
    return result


def sample_delimited(stream: Any, encoding: str = "utf-8-sig") -> dict[str, Any]:
    text = io.TextIOWrapper(stream, encoding=encoding, errors="replace", newline="")
    first = text.readline()
    if not first:
        return {"format": "delimited", "headers": [], "rows": []}
    choices = [",", ";", "\t", "|"]
    delimiter = max(choices, key=lambda c: first.count(c))
    reader = csv.reader(io.StringIO(first + text.read(1024 * 1024)), delimiter=delimiter)
    values = []
    for row in reader:
        values.append(row)
        if len(values) >= 4:
            break
    headers = unique_headers(values[0] if values else [])
    rows = [dict(zip(headers, row)) for row in values[1:4]]
    return {"format": "delimited", "delimiter": delimiter, "headers": headers, "rows": safe_value(rows)}


def sample_text(stream: Any) -> dict[str, Any]:
    text = io.TextIOWrapper(stream, encoding="utf-8-sig", errors="replace")
    return {"format": "text", "rows": [line.rstrip("\r\n") for _, line in zip(range(3), text)]}


def sample_statistical(stream: Any, extension: str) -> dict[str, Any]:
    try:
        import pyreadstat

        readers = {
            ".dta": pyreadstat.read_dta,
            ".sav": pyreadstat.read_sav,
            ".sas7bdat": pyreadstat.read_sas7bdat,
        }
        reader = readers[extension]
        frame, meta = reader(stream, row_limit=3)
        return {
            "format": extension.lstrip("."),
            "headers": [str(x) for x in frame.columns],
            "rows": safe_value(frame.to_dict(orient="records")),
            "column_labels": safe_value(getattr(meta, "column_names_to_labels", {})),
        }
    except Exception as exc:
        return {"format": extension.lstrip("."), "rows": [], "error": f"{type(exc).__name__}: {exc}"}


def sample_spreadsheet(stream: Any, extension: str) -> dict[str, Any]:
    try:
        import pandas as pd

        frame = pd.read_excel(stream, nrows=3)
        return {"format": extension.lstrip("."), "headers": [str(x) for x in frame.columns], "rows": safe_value(frame.to_dict(orient="records"))}
    except Exception as exc:
        return {"format": extension.lstrip("."), "rows": [], "error": f"{type(exc).__name__}: {exc}"}


def sample_parquet(stream: Any) -> dict[str, Any]:
    try:
        import pandas as pd

        frame = pd.read_parquet(stream, engine="pyarrow").head(3)
        return {"format": "parquet", "headers": [str(x) for x in frame.columns], "rows": safe_value(frame.to_dict(orient="records"))}
    except Exception as exc:
        return {"format": "parquet", "rows": [], "error": f"{type(exc).__name__}: {exc}"}


def sample_nested_zip(stream: Any, member_name: str) -> dict[str, Any]:
    nested: list[dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(stream.read())) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            entry: dict[str, Any] = {"name": member.filename, "size": member.file_size, "compressed_size": member.compress_size}
            try:
                with archive.open(member) as child:
                    entry.update(sample_member(child, member.filename))
            except Exception as exc:
                entry["rows"] = []
                entry["error"] = f"{type(exc).__name__}: {exc}"
            nested.append(entry)
    return {"format": "zip", "members": nested, "rows": []}


def sample_member(stream: Any, member_name: str) -> dict[str, Any]:
    extension = Path(member_name).suffix.lower()
    if extension in {".csv", ".cvs", ".tsv", ".tab", ".dat"}:
        return sample_delimited(stream)
    if extension in {".txt", ".text"}:
        return sample_text(stream)
    if extension in {".dta", ".sav", ".sas7bdat"}:
        return sample_statistical(stream, extension)
    if extension in {".xlsx", ".xlsm", ".xls"}:
        return sample_spreadsheet(stream, extension)
    if extension == ".parquet":
        return sample_parquet(stream)
    if extension == ".zip":
        return sample_nested_zip(stream, member_name)
    if extension in {".json", ".geojson"}:
        raw = stream.read(1024 * 1024).decode("utf-8", "replace")
        try:
            value = json.loads(raw)
            return {"format": extension.lstrip("."), "rows": safe_value(value if isinstance(value, list) else [value])[:3]}
        except json.JSONDecodeError:
            return {"format": extension.lstrip("."), "rows": [raw[:10000]]}
    # Older ANDA packages sometimes omit a data-file extension. Try a small
    # delimited sample before classifying the member as unsupported.
    if not extension:
        raw = stream.read(1024 * 1024)
        try:
            return sample_delimited(io.BytesIO(raw))
        except Exception:
            pass
    return {"format": extension.lstrip("."), "rows": [], "status": "unsupported_tabular_reader"}


def process_data_file(http: PublicHttp, study_id: int, file_info: dict[str, Any], temp_dir: Path) -> dict[str, Any]:
    result = dict(file_info)
    result["retrieved_at"] = now_utc()
    result["members"] = []
    temp_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".zip" if (file_info.get("format") or "").upper() == "ZIP" else Path(file_info.get("name", "data")).suffix
    temp_path = temp_dir / f"dane-{study_id}-{file_info['file_id']}{suffix}"
    try:
        result["downloaded_bytes"] = http.download(file_info["download_url"], temp_path)
        if zipfile.is_zipfile(temp_path):
            with zipfile.ZipFile(temp_path) as archive:
                for member in archive.infolist():
                    if member.is_dir():
                        continue
                    entry: dict[str, Any] = {
                        "name": member.filename,
                        "size": member.file_size,
                        "compressed_size": member.compress_size,
                    }
                    try:
                        with archive.open(member) as stream:
                            entry.update(sample_member(stream, member.filename))
                    except Exception as exc:
                        entry["rows"] = []
                        entry["error"] = f"{type(exc).__name__}: {exc}"
                    result["members"].append(entry)
        else:
            with temp_path.open("rb") as stream:
                result["members"].append({"name": file_info.get("name"), "size": temp_path.stat().st_size, **sample_member(stream, file_info.get("name", "data"))})
        result["ok"] = not any("error" in item for item in result["members"])
    except Exception as exc:
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        temp_path.unlink(missing_ok=True)
    return result


def extract_anda(http: PublicHttp, output: Path, workers: int, temp_dir: Path) -> dict[str, Any]:
    study_ids = parse_catalog_ids(http)
    completed: set[int] = set()
    if output.exists():
        with gzip.open(output, "rt", encoding="utf-8") as handle:
            for line in handle:
                try:
                    completed.add(int(json.loads(line)["study_id"]))
                except (ValueError, KeyError, json.JSONDecodeError):
                    pass

    studies: dict[int, dict[str, Any]] = {}
    file_jobs: list[tuple[int, dict[str, Any]]] = []
    for study_id in study_ids:
        if study_id in completed:
            continue
        study_url = f"{ANDA_BASE}catalog/{study_id}"
        page_url = f"{ANDA_BASE}catalog/{study_id}/get-microdata"
        metadata_url = f"{ANDA_BASE}metadata/export/{study_id}/json"
        try:
            page = http.get_bytes(page_url)
            study = {
                "study_id": study_id,
                "study_url": study_url,
                "microdata_page": page_url,
                "metadata_url": metadata_url,
                "retrieved_at": now_utc(),
                "metadata": json_get(http, metadata_url),
                "data_files": [],
            }
            studies[study_id] = study
            for file_info in parse_data_files(study_id, page):
                file_jobs.append((study_id, file_info))
        except Exception as exc:
            studies[study_id] = {
                "study_id": study_id,
                "study_url": study_url,
                "metadata_url": metadata_url,
                "retrieved_at": now_utc(),
                "metadata": None,
                "data_files": [],
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }

    # Keep the future-to-study mapping separate so completions can arrive in any
    # order while the final JSONL records remain ordered by study ID.
    file_results: dict[int, list[dict[str, Any]]] = {study_id: [] for study_id in studies}
    pending_counts = {study_id: 0 for study_id in studies}
    for study_id, _ in file_jobs:
        pending_counts[study_id] += 1

    mode = "at" if output.exists() else "wt"
    failures = 0
    with gzip.open(output, mode, encoding="utf-8") as handle:
        def write_study(study_id: int) -> None:
            nonlocal failures
            record = studies[study_id]
            record["data_files"] = sorted(file_results[study_id], key=lambda x: int(x["file_id"]))
            record["ok"] = record.get("ok", True) and all(x.get("ok", False) for x in record["data_files"])
            failures += int(not record["ok"])
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            handle.flush()

        for study_id, count in pending_counts.items():
            if count == 0:
                write_study(study_id)

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            future_map = {pool.submit(process_data_file, http, study_id, file_info, temp_dir): study_id for study_id, file_info in file_jobs}
            for future in as_completed(future_map):
                study_id = future_map[future]
                file_results[study_id].append(future.result())
                pending_counts[study_id] -= 1
                if pending_counts[study_id] == 0:
                    write_study(study_id)

    return {"studies": len(study_ids), "new_studies": len(studies), "data_files": len(file_jobs), "failures": failures, "output": str(output.resolve())}


def geo_path(path: str) -> str:
    return "/".join(quote(part, safe="") for part in path.split("/") if part)


def geo_json(http: PublicHttp, path: str) -> Any:
    return json_get(http, GEOPORTAL_BASE + geo_path(path) + "?f=pjson")


def list_geo_services(http: PublicHttp) -> list[tuple[str, str]]:
    root = geo_json(http, "")
    services: list[tuple[str, str]] = []

    def walk(folder: str) -> None:
        listing = geo_json(http, folder)
        for service in listing.get("services", []):
            services.append((service["name"], service["type"]))
        for subfolder in listing.get("folders", []):
            walk(subfolder)

    for folder in root.get("folders", []):
        walk(folder)
    services.extend((x["name"], x["type"]) for x in root.get("services", []))
    return sorted(set(services))


def extract_geo_service(http: PublicHttp, service: tuple[str, str]) -> dict[str, Any]:
    path, service_type = service
    service_url = GEOPORTAL_BASE + geo_path(path) + "/" + quote(service_type, safe="")
    result: dict[str, Any] = {"service_url": service_url, "service_type": service_type, "retrieved_at": now_utc(), "layers": []}
    try:
        metadata = json_get(http, service_url + "?f=pjson")
        result["metadata"] = metadata
        layer_refs = metadata.get("layers", []) + metadata.get("tables", [])
        for ref in layer_refs:
            layer_url = service_url + "/" + str(ref["id"])
            layer: dict[str, Any] = {"id": ref.get("id"), "name": ref.get("name"), "metadata_url": layer_url + "?f=pjson"}
            try:
                layer["metadata"] = json_get(http, layer["metadata_url"])
                query = layer_url + "/query?" + urlencode({"where": "1=1", "outFields": "*", "resultRecordCount": "3", "returnGeometry": "true", "f": "json"})
                layer["rows_endpoint"] = query
                payload = json_get(http, query)
                layer["rows"] = payload.get("features", [])
                if "error" in payload:
                    layer["error"] = payload["error"]
            except Exception as exc:
                layer["rows"] = []
                layer["error"] = f"{type(exc).__name__}: {exc}"
            result["layers"].append(layer)
        result["ok"] = True
    except Exception as exc:
        result["metadata"] = None
        result["layers"] = []
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def extract_geoportal(http: PublicHttp, output: Path, workers: int) -> dict[str, Any]:
    services = list_geo_services(http)
    completed: set[str] = set()
    if output.exists():
        with gzip.open(output, "rt", encoding="utf-8") as handle:
            for line in handle:
                try:
                    completed.add(json.loads(line)["service_url"])
                except (KeyError, json.JSONDecodeError):
                    pass
    pending = [s for s in services if GEOPORTAL_BASE + s[0] + "/" + s[1] not in completed]
    mode = "at" if output.exists() else "wt"
    failures = 0
    with gzip.open(output, mode, encoding="utf-8") as handle, ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for future in as_completed([pool.submit(extract_geo_service, http, s) for s in pending]):
            record = future.result()
            failures += int(not record.get("ok", False))
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            handle.flush()
    return {"services": len(services), "new_services": len(pending), "failures": failures, "output": str(output.resolve())}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", choices=["anda", "geoportal", "all"], default="all")
    parser.add_argument("--anda-output", type=Path, default=Path("dane-anda-studies.jsonl.gz"))
    parser.add_argument("--geoportal-output", type=Path, default=Path("dane-geoportal-services.jsonl.gz"))
    parser.add_argument("--manifest", type=Path, default=Path("dane-export-manifest.json"))
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--temp-dir", type=Path, default=Path("/tmp/dane-extraction"))
    args = parser.parse_args()
    args.temp_dir.mkdir(parents=True, exist_ok=True)
    http = PublicHttp()
    summary: dict[str, Any] = {"started_at": now_utc(), "scope": args.corpus}
    if args.corpus in {"anda", "all"}:
        summary["anda"] = extract_anda(http, args.anda_output, args.workers, args.temp_dir)
    if args.corpus in {"geoportal", "all"}:
        summary["geoportal"] = extract_geoportal(http, args.geoportal_output, args.workers)
    summary["finished_at"] = now_utc()
    args.manifest.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all(v.get("failures", 0) == 0 for v in summary.values() if isinstance(v, dict)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
