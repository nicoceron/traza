#!/usr/bin/env python3
"""Extract TerriData catalogs and samples as a live, non-DANE SIEAT alternative."""

from __future__ import annotations

import csv
import gzip
import io
import json
import tempfile
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


PORTAL_URL = "https://terridata.dnp.gov.co/"
SERVICE_BASE = "https://terridata.dnp.gov.co/tdtservice/FITService.svc/rest"
WSDL_URL = "https://terridata.dnp.gov.co/TDTService/FITService.svc?singleWsdl"
FULL_ARCHIVE_URL = "https://terridata.dnp.gov.co/assets/docs/txt/dimensiones/TerriData.txt.zip"
OUTPUT = Path("dane-sieat-terridata-alternate.jsonl.gz")
UA = "col-data-engine-terridata/1.0 (+public-data-extraction)"


def fetch(url: str):
    request = Request(url, headers={"User-Agent": UA, "Accept": "application/json,*/*"})
    with urlopen(request, timeout=180) as response:
        return response.read(), response.headers.get("Content-Type", "")


def catalog_record(name: str, endpoint: str) -> dict:
    url = f"{SERVICE_BASE}/{endpoint}"
    record = {
        "record_type": "rest_catalog",
        "dataset_group": "sieat_live_alternate_non_dane",
        "dataset_id": f"terridata:{name}",
        "source_url": url,
        "owner": "Departamento Nacional de Planeación (DNP)",
        "dane_owned": False,
    }
    try:
        raw, content_type = fetch(url)
        rows = json.loads(raw)
        record.update({"ok": True, "metadata": {"portal_url": PORTAL_URL, "wsdl_url": WSDL_URL, "content_type": content_type, "row_count": len(rows), "headers": sorted({key for row in rows for key in row})}, "rows": rows[:3]})
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        record.update({"ok": False, "error": f"HTTPError {exc.code}: {detail[:1000]}", "rows": []})
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return record


def complete_database_record() -> dict:
    record = {
        "record_type": "compressed_delimited_database",
        "dataset_group": "sieat_live_alternate_non_dane",
        "dataset_id": "terridata:complete-database",
        "source_url": FULL_ARCHIVE_URL,
        "owner": "Departamento Nacional de Planeación (DNP)",
        "dane_owned": False,
    }
    try:
        request = Request(FULL_ARCHIVE_URL, headers={"User-Agent": UA, "Accept": "*/*"})
        with tempfile.NamedTemporaryFile(suffix=".zip") as temporary:
            with urlopen(request, timeout=300) as response:
                content_type = response.headers.get("Content-Type", "")
                while chunk := response.read(1024 * 1024):
                    temporary.write(chunk)
            temporary.flush()
            compressed_bytes = temporary.tell()
            with zipfile.ZipFile(temporary.name) as archive:
                member = archive.infolist()[0]
                with archive.open(member) as binary:
                    text = io.TextIOWrapper(binary, encoding="utf-8-sig", newline="")
                    reader = csv.DictReader(text, delimiter="|")
                    rows = [next(reader) for _ in range(3)]
                with archive.open(member) as binary:
                    line_count = 0
                    while chunk := binary.read(8 * 1024 * 1024):
                        line_count += chunk.count(b"\n")
            record.update(
                {
                    "ok": True,
                    "metadata": {
                        "portal_url": PORTAL_URL,
                        "content_type": content_type,
                        "archive_format": "zip",
                        "member_name": member.filename,
                        "compressed_bytes": compressed_bytes,
                        "uncompressed_bytes": member.file_size,
                        "row_count": max(0, line_count - 1),
                        "headers": reader.fieldnames,
                        "delimiter": "|",
                        "coverage_note": "Live DNP territorial database. It is a functional alternate for SIEAT-style territorial indicators, but it is not the lost DANE SIEAT database and must not be counted as DANE-owned data.",
                    },
                    "rows": rows,
                }
            )
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return record


def main() -> None:
    records = [
        catalog_record("dimensions", "busqueda/dimensiones"),
        catalog_record("variables", "busqueda/variables"),
        catalog_record("entities", "busqueda/entidades"),
        complete_database_record(),
    ]
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"records": len(records), "successful_records": sum(r.get("ok") is True for r in records), "failed_records": sum(r.get("ok") is not True for r in records), "sample_rows": sum(len(r.get("rows", [])) for r in records), "output": str(OUTPUT.resolve())}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
