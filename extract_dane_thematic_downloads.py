#!/usr/bin/env python3
"""Extract metadata and first three rows from DANE thematic-page tables."""

from __future__ import annotations

import csv
import gzip
import io
import json
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urljoin, urlparse, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from lxml import html


ROOT = "https://www.dane.gov.co/index.php/estadisticas-por-tema"
UA = "col-data-engine-dane-thematic-downloads/1.0 (+public-data-extraction)"
EXTENSIONS = {".xlsx", ".xls", ".xlsb", ".zip"}


def get(url: str, limit: int = 250_000_000) -> tuple[bytes, str]:
    parts = urlsplit(url)
    encoded_url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment))
    request = Request(encoded_url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urlopen(request, timeout=180) as response:
        return response.read(limit), response.headers.get("Content-Type", "")


def discover() -> dict[str, dict]:
    root_bytes, _ = get(ROOT, 5_000_000)
    root_tree = html.fromstring(root_bytes)
    pages = []
    for anchor in root_tree.xpath("//a[@href]"):
        page = urljoin(ROOT, anchor.get("href"))
        if urlparse(page).netloc == "www.dane.gov.co" and "/estadisticas-por-tema" in page and page not in pages:
            pages.append(page)

    def scan(page: str):
        try:
            body, _ = get(page, 3_000_000)
            tree = html.fromstring(body)
            result = []
            for anchor in tree.xpath("//a[@href]"):
                url = urljoin(page, anchor.get("href"))
                if PurePosixPath(urlparse(url).path.lower()).suffix in EXTENSIONS:
                    result.append((url, " ".join("".join(anchor.itertext()).split()), page, " ".join(tree.xpath("//title/text()"))))
            return result
        except Exception:
            return []

    links = []
    with ThreadPoolExecutor(max_workers=20) as pool:
        for result in pool.map(scan, pages):
            links.extend(result)
    metadata = {}
    for url, label, page, title in links:
        item = metadata.setdefault(url, {"asset_url": url, "source_pages": [], "link_labels": [], "page_titles": []})
        if page not in item["source_pages"]:
            item["source_pages"].append(page)
        if label and label not in item["link_labels"]:
            item["link_labels"].append(label)
        if title and title not in item["page_titles"]:
            item["page_titles"].append(title)
    return metadata


def safe(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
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
    return str(value)


def sample_excel(raw: bytes, extension: str) -> dict:
    import pandas as pd

    # Some DANE links end in .xls while serving an OOXML ZIP workbook.
    actual_extension = ".xlsx" if raw[:2] == b"PK" and extension == ".xls" else extension
    engine = {".xls": "xlrd", ".xlsx": "openpyxl", ".xlsb": "pyxlsb"}[actual_extension]
    book = pd.ExcelFile(io.BytesIO(raw), engine=engine)
    sheets = book.sheet_names
    frame = pd.read_excel(io.BytesIO(raw), sheet_name=sheets[0], nrows=3, engine=engine, header=None)
    rows = safe(frame.where(frame.notna(), None).values.tolist())
    return {"format": actual_extension.lstrip("."), "declared_extension": extension, "sheets": sheets, "first_sheet": sheets[0] if sheets else None, "rows": rows}


def sample_csv(raw: bytes, name: str) -> dict:
    text = raw.decode("utf-8-sig", "replace")
    lines = text.splitlines()
    delimiter = max((",", ";", "\t", "|"), key=lambda x: lines[0].count(x)) if lines else ","
    values = list(csv.reader(io.StringIO("\n".join(lines[:8])), delimiter=delimiter))
    return {"format": "csv", "member": name, "delimiter": delimiter, "rows": values[:3]}


def sample_zip(raw: bytes) -> dict:
    members = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            ext = PurePosixPath(info.filename.lower()).suffix
            item = {"name": info.filename, "size": info.file_size, "compressed_size": info.compress_size}
            if ext in EXTENSIONS - {".zip"} or ext in {".csv", ".tsv"}:
                try:
                    with archive.open(info) as stream:
                        child = stream.read()
                    item.update(sample_excel(child, ext) if ext in EXTENSIONS - {".zip"} else sample_csv(child, info.filename))
                except Exception as exc:
                    item.update({"rows": [], "error": f"{type(exc).__name__}: {exc}"})
            else:
                item.update({"rows": [], "status": "unsupported_zip_member"})
            members.append(item)
    return {"format": "zip", "members": members, "rows": []}


def extract(item: dict) -> dict:
    result = dict(item)
    url = item["asset_url"]
    extension = PurePosixPath(urlparse(url).path.lower()).suffix
    try:
        raw, content_type = get(url)
        result.update({"content_type": content_type, "bytes": len(raw)})
        if extension == ".zip":
            result.update(sample_zip(raw))
        else:
            result.update(sample_excel(raw, extension))
        result["ok"] = True
    except Exception as exc:
        result.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "rows": []})
    return result


def main() -> None:
    inventory = discover()
    results = []
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(extract, item): url for url, item in inventory.items()}
        for future in as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda x: x["asset_url"])
    output = Path("dane-thematic-downloads.jsonl.gz")
    with gzip.open(output, "wt", encoding="utf-8") as handle:
        for result in results:
            handle.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"unique_links": len(inventory), "records": len(results), "output": str(output.resolve())}, indent=2))


if __name__ == "__main__":
    main()
