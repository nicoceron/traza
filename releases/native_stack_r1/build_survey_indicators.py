#!/usr/bin/env python3
"""Bounded official DANE annex retrieval and aggregate-only survey release builder.

Raw public workbooks are scratch inputs, never release outputs. No microdata,
survey weights, inferred estimates, or authenticated/captcha downloads are used.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import posixpath
import re
import tempfile
import zipfile
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from defusedxml import ElementTree as ET

from cpdi_contracts import FetchRequest, HostPolicy, RunContext
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_web.survey_indicators import (
    LIMITATIONS,
    STUDIES,
    VERSION,
    Grid,
    address,
    enlec_books,
    enut_table,
    load_registry,
    percent_table,
)

PAGES = {
    "ECC": "https://www.dane.gov.co/index.php/estadisticas-por-tema/cultura/consumo-cultural",
    "ENUT": "https://www.dane.gov.co/index.php/estadisticas-por-tema/pobreza-y-condiciones-de-vida/encuesta-nacional-del-uso-del-tiempo-enut",
    "ENLEC": "https://www.dane.gov.co/index.php/estadisticas-por-tema/cultura/encuesta-nacional-de-lectura-enlec",
}
MAX_BYTES = 24 * 1024 * 1024
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data/survey-indicators"
DEFAULT_REGISTRY = DEFAULT_OUTPUT.parent / "survey-discovery/studies.jsonl.gz"
REGISTRY_PATH = "releases/native_stack_r1/data/survey-discovery/studies.jsonl.gz"
EXPECTED_STUDIES = {
    "691": ("DANE-DIMPE-ECC-2020", "Encuesta de Consumo Cultural - ECC - 2020", "2020"),
    "910": (
        "DANE-DIMPE-ENUT-2024-2025",
        "Encuesta Nacional de Uso del Tiempo - ENUT - 2024-2025",
        "2024-2025",
    ),
    "550": ("DANE-DIMPE-ENLEC-2017", "Encuesta Nacional de Lectura - ENLEC - 2017", "2017"),
}


def study_bindings(registry: Path = DEFAULT_REGISTRY) -> dict:
    """Bind exact ANDA idno/title waves to a hash-verified discovery generation."""
    raw = registry.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    manifest = json.loads((registry.parent / "manifest.json").read_text())
    declaration = manifest.get("artifacts", manifest.get("files", {})).get(registry.name, {})
    if (
        manifest.get("schema_version") != "survey-discovery/1"
        or declaration.get("sha256") != digest
    ):
        raise ValueError("SURVEY_BINDING_REGISTRY_HASH")
    selected, seen = [], set()
    records = gzip.decompress(raw).splitlines()
    if len(records) != declaration.get("records"):
        raise ValueError("SURVEY_BINDING_REGISTRY_COUNT")
    for ordinal, line in enumerate(records, 1):
        row = json.loads(line)
        sid = str(row["study_id"])
        if sid not in EXPECTED_STUDIES:
            continue
        if sid in seen:
            raise ValueError("SURVEY_BINDING_DUPLICATE_STUDY")
        seen.add(sid)
        idno, title, _period = EXPECTED_STUDIES[sid]
        if (
            row.get("idno_untrusted") != idno
            or row.get("title_untrusted") != title
            or row.get("wave_claims", {}).get("idno") != idno
        ):
            raise ValueError("SURVEY_BINDING_STUDY_WAVE_MISMATCH")
        metadata_url = f"https://microdatos.dane.gov.co/index.php/metadata/export/{sid}/json"
        if row.get("metadata_url") != metadata_url:
            raise ValueError("SURVEY_BINDING_METADATA_OWNER")
        provenance = row.get("provenance", {})
        if (
            not provenance.get("input")
            or not provenance.get("input_role")
            or not re.fullmatch(r"[a-f0-9]{64}", provenance.get("input_sha256", ""))
            or type(provenance.get("record_ordinal")) is not int
            or provenance["record_ordinal"] < 1
        ):
            raise ValueError("SURVEY_BINDING_PROVENANCE")
        selected.append(
            {
                "study_id": sid,
                "idno": idno,
                "title": title,
                "registry_record_ordinal": ordinal,
                "registry_provenance": provenance,
                "metadata_url": metadata_url,
            }
        )
    if seen != set(EXPECTED_STUDIES):
        raise ValueError("SURVEY_BINDING_MISSING_STUDY")
    return {
        "version": VERSION,
        "registry_sha256": digest,
        "registry_path": REGISTRY_PATH,
        "bindings": selected,
        "unbound": [],
    }


def binding_blob(rows, registry: Path = DEFAULT_REGISTRY) -> bytes:
    bindings = study_bindings(registry)
    if {row["study_id"] for row in rows} != set(EXPECTED_STUDIES):
        raise ValueError("SURVEY_BINDING_INDICATOR_COVERAGE")
    for row in rows:
        if row["period"] != EXPECTED_STUDIES[row["study_id"]][2]:
            raise ValueError("SURVEY_BINDING_INDICATOR_PERIOD")
    return (json.dumps(bindings, ensure_ascii=False, indent=2) + "\n").encode()


def bind_existing_release(output: Path, registry: Path = DEFAULT_REGISTRY):
    """Offline binding-only replay: no workbook access or indicator payload writes."""
    rows = load_registry(output)["rows"]
    blob = binding_blob(rows, registry)
    manifest = json.loads((output / "manifest.json").read_text())
    manifest["files"]["study-bindings.json"] = {
        "sha256": hashlib.sha256(blob).hexdigest(),
        "records": len(EXPECTED_STUDIES),
    }
    (output / "study-bindings.json").write_bytes(blob)
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    load_registry(output)
    return manifest


class Clock:
    def now_utc(self):
        return datetime.now(UTC)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.extend(value for key, value in attrs if key == "href" and value)

    def handle_data(self, data):
        self.text.append(data)


def annex_links(study: str, page: str) -> list[str]:
    parser = Links()
    parser.feed(page)
    urls = []
    for href in parser.links:
        url = urljoin(PAGES[study], href)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != "www.dane.gov.co" or parts.query:
            continue
        path = parts.path.lower()
        if not path.endswith((".xls", ".xlsx")):
            continue
        if study == "ECC" and "2020" in path:
            urls.append(url)
        elif study == "ENUT" and ("2024-2025" in path or "departamental-2025" in path):
            urls.append(url)
        elif study == "ENLEC" and "2017" in path:
            urls.append(url)
    urls = list(dict.fromkeys(urls))
    if not urls or len(urls) > 25:
        raise ValueError(f"ANNEX_DISCOVERY_BOUND: {study}: {len(urls)}")
    return urls


async def retrieve(scratch: Path) -> dict:
    """Public same-origin downloads through P07; persist receipts, not payloads, in release."""
    policy = HostPolicy(
        host_policy_id="dane-survey-annexes-v1",
        allowed_schemes={"https"},
        allowed_hosts={"www.dane.gov.co"},
        allowed_redirect_hosts={"www.dane.gov.co"},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        connect_timeout_seconds=10,
        read_timeout_seconds=45,
        max_response_bytes=MAX_BYTES,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=2,
        user_agent="CPDI-SurveyIndicators/1.0 (public aggregate verification)",
    )
    client = ManagedHttpClient(HostPolicyRegistry([policy]), scratch / "spool", clock=Clock())
    context = RunContext(
        trace_id="survey-annex-build",
        pipeline_run_id="survey-annex-build",
        package_id="P07",
        idempotency_key="survey-annex-build-v1",
        requested_by="build_survey_indicators",
    )
    manifest = {
        "retrieved_at": datetime.now(UTC).isoformat(),
        "sources": [],
        "pages": [],
        "errors": [],
    }

    async def fetch(study, url, page=False):
        used = sum(s["size_bytes"] for s in manifest["sources"] + manifest["pages"])
        if used >= 64 * 1024 * 1024 or len(manifest["sources"]) >= 30:
            raise ValueError("SURVEY_ACQUISITION_TOTAL_BOUND")
        identity = hashlib.sha256(url.encode()).hexdigest()
        request = FetchRequest(
            source_system_id=f"dane-{study.lower()}",
            asset_id=identity,
            url=url,
            host_policy_id=policy.host_policy_id,
            expected_content_types=["text/html"]
            if page
            else [
                "application/vnd.ms-excel",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/octet-stream",
            ],
            max_response_bytes=min(MAX_BYTES, 64 * 1024 * 1024 - used),
            idempotency_key=identity,
        )
        async with asyncio.timeout(65):
            response = await client.fetch(request, context)
        if response.observation.status_code != 200 or (
            not page and response.classification not in {"expected_data", "document"}
        ):
            response.local_spool_path.unlink(missing_ok=True)
            raise ValueError(f"SOURCE_HTTP_OR_CONTENT_ERROR_{response.observation.status_code}")
        target = scratch / (f"{study}.html" if page else Path(urlsplit(url).path).name)
        response.local_spool_path.replace(target)
        receipt = {
            "study": study,
            "url": url,
            "sha256": response.sha256.hex_digest,
            "size_bytes": response.size_bytes,
            "file": target.name,
            "observation": response.observation.model_dump(mode="json"),
        }
        manifest["pages" if page else "sources"].append(receipt)
        print(json.dumps({"downloaded": target.name, "bytes": response.size_bytes}), flush=True)
        return target

    try:
        for study, url in PAGES.items():
            try:
                page = await fetch(study, url, True)
                urls = annex_links(study, page.read_text(errors="replace"))
            except Exception as exc:
                manifest["errors"].append(
                    {
                        "study": study,
                        "url": url,
                        "error": type(exc).__name__,
                        "code": getattr(exc, "code", None),
                    }
                )
                continue
            for annex in urls:
                try:
                    await fetch(study, annex)
                except Exception as exc:
                    error = {
                        "study": study,
                        "url": annex,
                        "error": type(exc).__name__,
                        "code": getattr(exc, "code", None),
                    }
                    manifest["errors"].append(error)
                    print(json.dumps(error), flush=True)
    finally:
        await client.close()
        (scratch / "retrieval.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        )
    return manifest


def read_grids(path: Path) -> dict[str, Grid]:
    """Read cached published cells, preserving absolute A1 locations.

    Legacy XLS uses the existing build-time fastexcel reader (not a runtime
    dependency). XLSX reads the cached OOXML values directly, avoiding conversion
    of durations to dates or loss of precision in mixed string/numeric columns.
    No workbook is authored or recalculated.
    """
    if path.suffix == ".xls":
        import fastexcel

        book = fastexcel.read_excel(path)
        grids = {}
        for sheet in book.sheet_names:
            if not sheet.startswith("Cuadro_"):
                continue
            table = book.load_sheet(
                sheet, header_row=None, skip_rows=0, dtypes="string", eager=True
            )
            cells = {
                address(r, c): value
                for r, row in enumerate(table.to_pylist(), 1)
                for c, value in enumerate(row.values(), 1)
                if value is not None
            }
            grids[sheet] = Grid(sheet, cells)
        return grids
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as book:
        if sum(info.file_size for info in book.infolist()) > 128 * 1024 * 1024:
            raise ValueError("SURVEY_WORKBOOK_EXPANSION_BOUND")
        strings = []
        if "xl/sharedStrings.xml" in book.namelist():
            root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            strings = ["".join(e.itertext()) for si in root.findall("s:si", ns) for e in [si]]
        root = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        targets = {
            r.attrib["Id"]: posixpath.normpath(posixpath.join("xl", r.attrib["Target"]))
            for r in root
        }
        root = ET.fromstring(book.read("xl/workbook.xml"))
        grids = {}
        for sheet in root.findall("s:sheets/s:sheet", ns):
            name = sheet.attrib["name"]
            if not name.startswith("Cuadro_"):
                continue
            target = targets[
                sheet.attrib[
                    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
                ]
            ].lstrip("/")
            if not target.startswith("xl/"):
                raise ValueError("SURVEY_WORKBOOK_RELATIONSHIP")
            xml = ET.fromstring(book.read(target))
            cells = {}
            for cell in xml.findall("s:sheetData/s:row/s:c", ns):
                value = cell.find("s:v", ns)
                kind = cell.attrib.get("t")
                if kind == "inlineStr":
                    v = "".join(t.text or "" for t in cell.findall("s:is//s:t", ns))
                elif value is None or value.text is None:
                    continue
                elif kind == "s":
                    v = strings[int(value.text)]
                elif kind in {"e", "b"}:
                    v = f"UNSUPPORTED_CELL:{value.text}"
                elif kind == "str":
                    v = value.text
                else:
                    v = float(value.text)
                cells[cell.attrib["r"]] = v
            grids[name] = Grid(name, cells)
    return grids


def selected_tables(source, grids):
    """Explicit reviewed table families; unmatched layouts are documented gaps."""
    name = source["file"]
    if source["study"] == "ECC":
        limit = 3
        if "formacion-practica" in name:
            limit = 4
        elif "12_mas" in name and "lectura" in name:
            limit = 9
        elif "videos-videojuegos" in name:
            limit = 4
        elif "menores-5_" in name:
            limit = 1
        return [s for s in grids if int(s.split("_")[1]) <= limit]
    if source["study"] == "ENUT":
        return [f"Cuadro_{n}" for n in [2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18]]
    if "lectura-" in name:
        return [f"Cuadro_{n}" for n in [1, 3, 5, 7, 9, 11, 12, 14, 15, 16]]
    if "escritura" in name:
        return ["Cuadro_1", "Cuadro_3", "Cuadro_4"]
    if "bibliotecas" in name:
        return ["Cuadro_1", "Cuadro_3"]
    return ["Cuadro_1", "Cuadro_3", "Cuadro_5", "Cuadro_7"]


def verify_headlines(rows, retrieval, scratch):
    """Independent published-page controls, never replacement indicator values."""
    controls = [
        ("ECC", "12_mas_2020-presentaciones-espectaculos.xls", "Cuadro_1", "D16", "11,8"),
        ("ECC", "12_mas_2020-presentaciones-espectaculos.xls", "Cuadro_1", "D22", "20,6"),
        ("ECC", "12_mas_2020-presentaciones-espectaculos.xls", "Cuadro_1", "D28", "7,1"),
        ("ECC", "12_mas_2020-presentaciones-espectaculos.xls", "Cuadro_1", "D34", "17,0"),
        ("ENUT", "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "I13", "55,9"),
        ("ENUT", "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "M13", "34,2"),
        ("ENUT", "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "AG13", "65,2"),
        ("ENUT", "anex-ENUT-2024-2025-2.xlsx", "Cuadro_2", "AK13", "89,8"),
        ("ENLEC", "lectura-enlec-2017.xlsx", "Cuadro_7", "B21", "5,1"),
        ("ENLEC", "lectura-enlec-2017.xlsx", "Cuadro_3", "D37", "51,7"),
    ]
    pages = {}
    for page in retrieval["pages"]:
        raw = (scratch / page["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != page["sha256"]:
            raise ValueError("SURVEY_CONTROL_PAGE_HASH")
        parser = Links()
        parser.feed(raw.decode())
        pages[page["study"]] = (page, " ".join(" ".join(parser.text).split()))
    output = []
    for family, filename, sheet, cell, token in controls:
        page, text = pages[family]
        matches = [
            row
            for row in rows
            if row["source_url"].endswith(filename)
            and row["source_locator"]["sheet"] == sheet
            and row["source_locator"]["cell"] == cell
        ]
        if (
            len(matches) != 1
            or token not in text
            or round(matches[0]["value"], 1) != float(token.replace(",", "."))
        ):
            raise ValueError(f"SURVEY_OFFICIAL_HEADLINE_MISMATCH:{family}:{cell}")
        row = matches[0]
        pos = text.index(token)
        output.append(
            {
                "indicator_id": row["indicator_id"],
                "label": row["label"],
                "cohort": row["cohort"],
                "page_url": page["url"],
                "page_sha256": page["sha256"],
                "page_excerpt": text[max(0, pos - 60) : pos + 60],
                "published_token": token,
                "annex_value": row["value"],
                "rounding_decimals": 1,
                "source_url": row["source_url"],
                "source_sha256": row["source_sha256"],
                "source_locator": row["source_locator"],
                "status": "matched",
            }
        )
    return output


def build(scratch: Path, output: Path, registry: Path = DEFAULT_REGISTRY):
    retrieval = json.loads((scratch / "retrieval.json").read_text())
    rows, sources, errors, coverage, evidence = [], [], list(retrieval["errors"]), [], []
    for source in retrieval["sources"]:
        path = scratch / source["file"]
        if path.parent.resolve() != scratch.resolve():
            raise ValueError("SURVEY_SCRATCH_PATH")
        if hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
            raise ValueError("SURVEY_DOWNLOADED_SOURCE_HASH")
        if source["observation"]["status_code"] != 200:
            errors.append(
                {
                    "study": source["study"],
                    "url": source["url"],
                    "status_code": source["observation"]["status_code"],
                    "error": "SOURCE_HTTP_ERROR",
                }
            )
            continue
        grids = read_grids(path)
        selected = selected_tables(source, grids)
        entry = {
            "source_url": source["url"],
            "study_id": STUDIES[source["study"]],
            "family": source["study"],
            "available_tables": list(grids),
            "materialized_tables": [],
            "unmaterialized_tables": [],
        }
        for name, grid in grids.items():
            if name not in selected:
                entry["unmaterialized_tables"].append(
                    {"sheet": name, "reason": "outside_reviewed_layout_scope"}
                )
                continue
            topic = (
                re.sub(r"^anexos_ecc_(?:12_mas|5a11|menores-5)_2020-", "", source["file"])
                .removesuffix(".xls")
                .removesuffix(".xlsx")
            )
            if source["study"] == "ENUT":
                parsed = enut_table(source, grid, grid.text(6, 1))
            elif (
                source["study"] == "ENLEC"
                and "lectura-" in source["file"]
                and name in {"Cuadro_7", "Cuadro_9"}
            ):
                parsed = enlec_books(source, grid)
            else:
                parsed = percent_table(source, grid, topic)
            if not parsed:
                entry["unmaterialized_tables"].append(
                    {"sheet": name, "reason": "unsupported_published_layout"}
                )
                continue
            entry["materialized_tables"].append({"sheet": name, "records": len(parsed)})
            selected_cells = set()
            for row in parsed:
                loc = row["source_locator"]
                selected_cells.update([loc["cell"], *loc["supporting_cells"], *loc["notes"]])
                if row["confidence_interval"]:
                    selected_cells.update(row["confidence_interval"]["source_cells"])
            evidence.append(
                {
                    "source_url": source["url"],
                    "source_sha256": source["sha256"],
                    "sheet": name,
                    "cells": {cell: grid.cells.get(cell) for cell in sorted(selected_cells)},
                }
            )
            rows.extend(parsed)
        coverage.append(entry)
        sources.append(source)
        print(json.dumps({"parsed": source["file"], "total_rows": len(rows)}), flush=True)
    if set(row["family"] for row in rows) != set(STUDIES):
        raise ValueError("SURVEY_REQUIRED_FAMILY_MISSING")
    controls = verify_headlines(rows, retrieval, scratch)
    output.mkdir(parents=True, exist_ok=True)
    blobs = {
        "indicators.jsonl.gz": gzip.compress(
            (
                "\n".join(
                    json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    for row in rows
                )
                + "\n"
            ).encode(),
            mtime=0,
        ),
        "evidence.json.gz": gzip.compress(
            json.dumps(
                {"version": VERSION, "tables": evidence},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode(),
            mtime=0,
        ),
        "acquisition.json": (
            json.dumps(
                {
                    "version": VERSION,
                    "transport": "P07 ManagedHttpClient",
                    "retrieved_at": retrieval["retrieved_at"],
                    "sources": sources,
                    "pages": retrieval["pages"],
                    "errors": errors,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        ).encode(),
        "headline-controls.json": (
            json.dumps({"version": VERSION, "controls": controls}, ensure_ascii=False, indent=2)
            + "\n"
        ).encode(),
        "study-bindings.json": binding_blob(rows, registry),
    }
    counts = {
        "indicators.jsonl.gz": len(rows),
        "evidence.json.gz": len(evidence),
        "acquisition.json": len(sources),
        "headline-controls.json": len(controls),
        "study-bindings.json": len(EXPECTED_STUDIES),
    }
    manifest = {
        "version": VERSION,
        "status": "partial_verified_published_aggregates",
        "complete": False,
        "files": {
            name: {"sha256": hashlib.sha256(blob).hexdigest(), "records": counts[name]}
            for name, blob in blobs.items()
        },
        "studies": [
            {
                "study_id": id,
                "family": family,
                "records": sum(row["study_id"] == id for row in rows),
            }
            for family, id in STUDIES.items()
        ],
        "limitations": LIMITATIONS,
        "coverage": coverage,
        "errors": errors,
    }
    # Validate a staged generation before exposing the manifest. Historical receipts
    # and foundation artifacts are never inputs or outputs of this builder.
    with tempfile.TemporaryDirectory(prefix="survey-validated-") as staging:
        stage = Path(staging)
        for name, blob in blobs.items():
            (stage / name).write_bytes(blob)
        (stage / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        )
        load_registry(stage)
        for name, blob in blobs.items():
            (output / name).write_bytes(blob)
        (output / "manifest.json").write_bytes((stage / "manifest.json").read_bytes())
    print(
        json.dumps({"output": str(output), "studies": manifest["studies"], "errors": errors}),
        flush=True,
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, help="Explicit raw-input directory outside Git")
    parser.add_argument("--retrieve", action="store_true")
    parser.add_argument("--build", action="store_true")
    parser.add_argument(
        "--bind-studies", action="store_true", help="Bind existing rows; no downloads"
    )
    parser.add_argument("--study-registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if (args.retrieve or args.build) and args.scratch is None:
        parser.error("--scratch is required for retrieval or workbook builds")
    if args.scratch is not None:
        args.scratch.mkdir(parents=True, exist_ok=True)
    if args.retrieve:
        asyncio.run(retrieve(args.scratch))
    if args.build:
        build(args.scratch, args.output, args.study_registry)
    if args.bind_studies:
        bind_existing_release(args.output, args.study_registry)


if __name__ == "__main__":
    main()
