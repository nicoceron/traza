#!/usr/bin/env python3
"""Extract meaningful non-thematic DANE/SEN catalogs and classification tables."""

from __future__ import annotations

import gzip
import io
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from lxml import html


UA = "col-data-engine-dane-sen/1.0 (+public-data-extraction)"
NOMENCLATURE_ROOT = "https://www.dane.gov.co/index.php/sistema-estadistico-nacional-sen/normas-y-estandares/nomenclaturas-y-clasificaciones"
PEN_PAGE = "https://www.dane.gov.co/index.php/sistema-estadistico-nacional-sen/plan-estadistico-nacional"
CONCEPT_BASE = "https://conceptos.dane.gov.co/conceptos/"
CONCEPT_PAGES = ["economica", "social", "demografica", "ambiental", "transversal", "conceptos_catalogo"]
SICODE_DOWNLOADS = {
    "operations": "https://inventariosen.dane.gov.co/reportes/descarga/publicado/ooee/",
    "administrative_records": "https://inventariosen.dane.gov.co/reportes/descarga/publicado/rraa/",
    "unmet_information_demands": "https://inventariosen.dane.gov.co/reportes/descarga/publicado/ddi/",
}
ENTITY_DIRECTORY = "https://inventariosen.dane.gov.co/entities/publish_entities/"
TABULAR_EXTENSIONS = {".xlsx", ".xls", ".xlsb"}


def encoded_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment))


def get(url: str, limit: int = 100_000_000) -> tuple[bytes, str, str | None]:
    request = Request(encoded_url(url), headers={"User-Agent": UA, "Accept": "*/*"})
    with urlopen(request, timeout=120) as response:
        return response.read(limit), response.headers.get("Content-Type", ""), response.headers.get("Content-Disposition")


def clean_text(element) -> str:
    return " ".join(" ".join(element.itertext()).split())


def safe(value):
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, dict):
        return {str(k): safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(v) for v in value]
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return safe(item())
        except Exception:
            pass
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        try:
            return isoformat()
        except Exception:
            pass
    return str(value)


def existing_thematic_assets() -> set[str]:
    output = Path("dane-thematic-downloads.jsonl.gz")
    if not output.exists():
        return set()
    with gzip.open(output, "rt", encoding="utf-8") as handle:
        return {json.loads(line).get("asset_url") for line in handle}


def discover_nomenclature_assets() -> tuple[list[str], dict[str, dict]]:
    pages: list[str] = []
    queue = [NOMENCLATURE_ROOT]
    assets: dict[str, dict] = {}
    while queue and len(pages) < 100:
        page = queue.pop(0)
        if page in pages:
            continue
        pages.append(page)
        try:
            body, _, _ = get(page, 5_000_000)
            tree = html.fromstring(body)
        except Exception:
            continue
        title = " ".join(tree.xpath("//title/text()"))
        for anchor in tree.xpath("//a[@href]"):
            url = urljoin(page, anchor.get("href")).split("#")[0]
            suffix = PurePosixPath(urlsplit(url).path.lower()).suffix
            if suffix in TABULAR_EXTENSIONS:
                item = assets.setdefault(url, {"asset_url": url, "source_pages": [], "link_labels": [], "page_titles": []})
                if page not in item["source_pages"]:
                    item["source_pages"].append(page)
                label = clean_text(anchor)
                if label and label not in item["link_labels"]:
                    item["link_labels"].append(label)
                if title and title not in item["page_titles"]:
                    item["page_titles"].append(title)
            elif urlsplit(url).netloc == "www.dane.gov.co" and "/nomenclaturas-y-clasificaciones" in url and url not in pages and url not in queue:
                queue.append(url)
    return pages, assets


def discover_pen_assets() -> dict[str, dict]:
    body, _, _ = get(PEN_PAGE, 5_000_000)
    tree = html.fromstring(body)
    title = " ".join(tree.xpath("//title/text()"))
    assets = {}
    for anchor in tree.xpath("//a[@href]"):
        url = urljoin(PEN_PAGE, anchor.get("href"))
        if PurePosixPath(urlsplit(url).path.lower()).suffix in TABULAR_EXTENSIONS:
            assets[url] = {"asset_url": url, "source_pages": [PEN_PAGE], "link_labels": [clean_text(anchor)], "page_titles": [title]}
    return assets


def sample_workbook(item: dict, dataset_group: str) -> dict:
    import pandas as pd

    result = {**item, "record_type": "workbook", "dataset_group": dataset_group}
    url = item["asset_url"]
    try:
        raw, content_type, disposition = get(url)
        declared = PurePosixPath(urlsplit(url).path.lower()).suffix
        actual = ".xlsx" if raw[:2] == b"PK" else declared
        engine = {".xlsx": "openpyxl", ".xls": "xlrd", ".xlsb": "pyxlsb"}.get(actual)
        if engine is None:
            raise ValueError(f"unsupported workbook extension {actual}")
        book = pd.ExcelFile(io.BytesIO(raw), engine=engine)
        sheets = []
        for sheet_name in book.sheet_names:
            try:
                frame = pd.read_excel(io.BytesIO(raw), sheet_name=sheet_name, nrows=3, engine=engine)
                sheets.append({"name": sheet_name, "headers": [str(x) for x in frame.columns], "rows": safe(frame.to_dict(orient="records"))})
            except Exception as exc:
                sheets.append({"name": sheet_name, "headers": [], "rows": [], "error": f"{type(exc).__name__}: {exc}"})
        result.update({"ok": True, "content_type": content_type, "content_disposition": disposition, "bytes": len(raw), "declared_extension": declared, "format": actual.lstrip("."), "sheet_count": len(sheets), "sheets": sheets})
    except Exception as exc:
        result.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "sheets": []})
    return result


def concept_record(name: str) -> dict:
    url = CONCEPT_BASE + name
    record = {"record_type": "html_table", "dataset_group": "standardized_concepts", "dataset_id": f"concepts:{name}", "source_url": url}
    try:
        body, content_type, _ = get(url, 10_000_000)
        tree = html.fromstring(body)
        headers = [clean_text(x) for x in tree.xpath("//table//tr[1]/th")]
        rows = []
        for row in tree.xpath("//table//tr[td]"):
            cells = [clean_text(x) for x in row.xpath("./td")]
            links = [urljoin(url, x) for x in row.xpath(".//a[@href]/@href")]
            values = dict(zip(headers, cells))
            values["links"] = links
            rows.append(values)
        record.update({"ok": True, "content_type": content_type, "metadata": {"title": " ".join(tree.xpath("//title/text()")), "row_count": len(rows), "headers": headers}, "rows": rows[:3]})
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return record


def entity_directory_record() -> dict:
    record = {"record_type": "html_table", "dataset_group": "sen_entity_directory", "dataset_id": "sicode:entities", "source_url": ENTITY_DIRECTORY}
    try:
        body, content_type, _ = get(ENTITY_DIRECTORY, 10_000_000)
        tree = html.fromstring(body)
        headers = [clean_text(x) for x in tree.xpath("//table//tr[1]/th")]
        rows = []
        for row in tree.xpath("//table//tr[td]"):
            cells = [clean_text(x) for x in row.xpath("./td")]
            values = dict(zip(headers, cells)) if headers else {f"column_{i + 1}": value for i, value in enumerate(cells)}
            values["links"] = [urljoin(ENTITY_DIRECTORY, x) for x in row.xpath(".//a[@href]/@href")]
            rows.append(values)
        record.update({"ok": True, "content_type": content_type, "metadata": {"row_count": len(rows), "headers": headers}, "rows": rows[:3]})
    except Exception as exc:
        record.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return record


def main() -> None:
    nomenclature_pages, nomenclature_assets = discover_nomenclature_assets()
    existing = existing_thematic_assets()
    missing_nomenclature = {url: item for url, item in nomenclature_assets.items() if url not in existing}
    pen_assets = discover_pen_assets()
    workbook_jobs = [(item, "nomenclatures_and_crosswalks") for item in missing_nomenclature.values()]
    workbook_jobs += [(item, "national_statistical_plan") for item in pen_assets.values()]
    workbook_jobs += [({"asset_url": url, "source_pages": ["https://inventariosen.dane.gov.co/"], "link_labels": [name], "page_titles": ["SICODE public inventory"]}, "sicode_inventory") for name, url in SICODE_DOWNLOADS.items()]

    records = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(sample_workbook, item, group) for item, group in workbook_jobs]
        for future in as_completed(futures):
            records.append(future.result())
    records.extend(concept_record(name) for name in CONCEPT_PAGES)
    records.append(entity_directory_record())
    records.sort(key=lambda item: (item.get("dataset_group", ""), item.get("asset_url", item.get("dataset_id", ""))))

    output = Path("dane-sen-catalogs.jsonl.gz")
    with gzip.open(output, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    summary = {
        "nomenclature_pages_crawled": len(nomenclature_pages),
        "nomenclature_assets_discovered": len(nomenclature_assets),
        "nomenclature_assets_already_present": len(set(nomenclature_assets) & existing),
        "new_nomenclature_assets": len(missing_nomenclature),
        "pen_workbooks": len(pen_assets),
        "sicode_workbooks": len(SICODE_DOWNLOADS),
        "concept_datasets": len(CONCEPT_PAGES),
        "entity_directories": 1,
        "records": len(records),
        "successful_records": sum(r.get("ok") is True for r in records),
        "failed_records": sum(r.get("ok") is not True for r in records),
        "sample_rows": sum(len(sheet.get("rows", [])) for r in records for sheet in r.get("sheets", [])) + sum(len(r.get("rows", [])) for r in records),
        "output": str(output.resolve()),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
