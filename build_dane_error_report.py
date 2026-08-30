#!/usr/bin/env python3
"""Build a consolidated, machine-readable error report for DANE exports."""

from __future__ import annotations

import collections
import gzip
import json
from pathlib import Path


def classify(error: str) -> str:
    text = error.lower()
    if "exportdatafailed" in text:
        return "non_exportable_powerbi_visual"
    if "no se encontraron archivos pdf" in text:
        return "certificate_not_published_for_territory"
    if "metadata endpoint returned json false" in text:
        return "metadata_endpoint_returned_false"
    if "403" in text or "forbidden" in text:
        return "access_forbidden"
    if "unknown url type: sftp" in text or "404" in text or "not found" in text:
        return "stale_or_unavailable_source"
    if "urlerror" in text or "nodename nor servname" in text or "network is unreachable" in text:
        return "network_or_download_failure"
    if "504" in text or "503" in text or "500" in text or "gateway" in text or "timeout" in text:
        return "remote_server_or_timeout"
    if "pagination is not supported" in text or "invalid or missing input" in text or "unable to complete operation" in text or "capability 'query'" in text:
        return "geoportal_query_rejected"
    if "badzipfile" in text or "not a zip" in text or "encrypted" in text or "compression method" in text:
        return "archive_or_encryption_reader_failure"
    if "readstaterror" in text or "unsupported features" in text or "unable to read" in text:
        return "statistical_file_reader_failure"
    if "xlrderror" in text or "worksheetproperties" in text or "indexerror" in text:
        return "spreadsheet_reader_failure"
    if "unicodeencodeerror" in text:
        return "url_or_encoding_failure"
    if "new-line character" in text:
        return "delimited_file_parse_failure"
    return "other"


def read_jsonl(path: str):
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            yield json.loads(line)


def add(incidents: list[dict], source: str, scope: str, identifier: str, url: str | None, error: str, **context):
    incidents.append({"source": source, "scope": scope, "identifier": identifier, "url": url, "category": classify(error), "error": error, **context})


def main() -> None:
    incidents: list[dict] = []

    for study in read_jsonl("dane-anda-studies-final.jsonl.gz"):
        sid = str(study.get("study_id"))
        if study.get("metadata") is False:
            add(incidents, "ANDA", "metadata", sid, study.get("metadata_url"), "metadata endpoint returned JSON false")
        if study.get("error"):
            add(incidents, "ANDA", "study", sid, study.get("study_url"), study["error"])
        for data_file in study.get("data_files", []):
            if data_file.get("error"):
                add(incidents, "ANDA", "file", f"{sid}:{data_file.get('file_id')}", data_file.get("download_url"), data_file["error"], name=data_file.get("name"), declared_size=data_file.get("declared_size"))
            for member in data_file.get("members", []):
                if member.get("error"):
                    add(incidents, "ANDA", "member", f"{sid}:{data_file.get('file_id')}:{member.get('name')}", data_file.get("download_url"), member["error"], name=member.get("name"), size=member.get("size"))

    for service in read_jsonl("dane-geoportal-services.jsonl.gz"):
        if service.get("error"):
            add(incidents, "Geoportal", "service", service.get("service_url", ""), service.get("service_url"), service["error"])
        for layer in service.get("layers", []):
            if layer.get("error"):
                add(incidents, "Geoportal", "layer", f"{service.get('service_url')}#{layer.get('id')}", layer.get("metadata_url"), str(layer["error"]), name=layer.get("name"))

    for record in read_jsonl("dane-site-viewer-assets.jsonl.gz"):
        if record.get("error"):
            add(incidents, "DANE viewer assets", "asset", record.get("asset_url", ""), record.get("asset_url"), record["error"], source_pages=record.get("source_pages", []))

    for record in read_jsonl("dane-thematic-downloads.jsonl.gz"):
        if record.get("error"):
            add(incidents, "DANE thematic downloads", "download", record.get("asset_url", ""), record.get("asset_url"), record["error"], source_pages=record.get("source_pages", []), link_labels=record.get("link_labels", []))
        for member in record.get("members", []):
            if member.get("error"):
                add(incidents, "DANE thematic downloads", "archive_member", f"{record.get('asset_url')}#{member.get('name')}", record.get("asset_url"), member["error"], name=member.get("name"))

    for record in list(read_jsonl("dane-siep-sdmx-dataflows.jsonl.gz"))[1:]:
        if record.get("error"):
            add(incidents, "SIEP SDMX", "dataflow", record.get("dataset_id", ""), record.get("data_url"), record["error"], name=record.get("metadata", {}).get("name"))

    for record in read_jsonl("dane-sipsa-api.jsonl.gz"):
        if record.get("error"):
            add(incidents, "SIPSA API", "endpoint", record.get("dataset_id", ""), record.get("source_url"), record["error"])

    for record in read_jsonl("dane-sieat-terridata-alternate.jsonl.gz"):
        if record.get("error"):
            add(incidents, "TerriData alternate", "endpoint", record.get("dataset_id", ""), record.get("source_url"), record["error"], dane_owned=False)

    for record in read_jsonl("dane-powerbi-viewer-tables.jsonl.gz"):
        if record.get("error"):
            add(incidents, "DANE public Power BI viewers", record.get("record_type", "record"), record.get("dataset_id", ""), record.get("report_url"), record["error"], viewer_id=record.get("viewer_id"), table_name=record.get("table_name"))

    for record in read_jsonl("dane-national-accounts-embedded.jsonl.gz"):
        if record.get("error"):
            add(incidents, "National accounts embedded viewer", "visual", record.get("dataset_id", ""), record.get("source_url"), record["error"], page=record.get("metadata", {}).get("page_display_name"), visual_type=record.get("metadata", {}).get("visual_type"))

    for record in read_jsonl("dane-technical-library.jsonl.gz"):
        if record.get("error"):
            add(incidents, "DANE technical library", record.get("record_type", "record"), record.get("dataset_id", ""), record.get("source_url"), record["error"])

    for record in read_jsonl("dane-population-certificates.jsonl.gz"):
        if record.get("error"):
            add(incidents, "Population certificates", record.get("record_type", "record"), record.get("dataset_id", ""), record.get("source_url"), record["error"])
        for failure in record.get("metadata", {}).get("sample_failures", []):
            add(incidents, "Population certificates", "sample_certificate", f"{record.get('dataset_id')}:{failure.get('geography_code')}", record.get("source_url"), failure.get("error", "unknown certificate failure"), geography_name=failure.get("geography_name"))

    for record in read_jsonl("dane-cenu-api.jsonl.gz"):
        if record.get("error"):
            add(incidents, "CENU public API", record.get("record_type", "record"), record.get("dataset_id", ""), record.get("source_url"), record["error"])

    summary = {
        "generated_from": [
            "dane-anda-studies-final.jsonl.gz",
            "dane-geoportal-services.jsonl.gz",
            "dane-site-viewer-assets.jsonl.gz",
            "dane-thematic-downloads.jsonl.gz",
            "dane-siep-sdmx-dataflows.jsonl.gz",
            "dane-sipsa-api.jsonl.gz",
            "dane-sen-catalogs.jsonl.gz",
            "dane-certified-operations.jsonl.gz",
            "dane-sieat-historical-catalog.jsonl.gz",
            "dane-sieat-terridata-alternate.jsonl.gz",
            "dane-powerbi-viewer-tables.jsonl.gz",
            "dane-national-accounts-embedded.jsonl.gz",
            "dane-technical-library.jsonl.gz",
            "dane-population-certificates.jsonl.gz",
            "dane-cenu-api.jsonl.gz",
        ],
        "incident_count": len(incidents),
        "by_source": dict(collections.Counter(x["source"] for x in incidents)),
        "by_category": dict(collections.Counter(x["category"] for x in incidents)),
        "by_source_and_category": {
            source: dict(collections.Counter(x["category"] for x in incidents if x["source"] == source))
            for source in sorted({x["source"] for x in incidents})
        },
        "external_portal_probes": [
            {"portal": "Censo Económico Nacional Urbano root", "url": "https://censoeconomiconacionalurbano.dane.gov.co/", "observed": "HTTP 200 maintenance page", "recovered_alternate": "The official /resultados/ application and /backend/openapi.json API are live. Extracted all 5 modules, 72 returned variables, 5 geography datasets, and 12 static JSON/GeoJSON datasets."},
            {"portal": "Sistema de Información Wayúu homepage", "url": "https://siwayuu.dane.gov.co/", "observed": "legacy branded homepage redirects to HTTP and showed maintenance/timeouts", "recovered_alternate": "The official sitios.dane.gov.co/visor-wayuu data assets are live; the refreshed viewer-asset export recovered every previously timed-out Wayuu JSON asset."},
            {"portal": "Redatam / systema59", "url": "https://systema59.dane.gov.co/bincol/RpWebEngine.exe/Portal?BASE=ELYC", "observed": "DANE-hosted endpoint returned HTTP 500", "recovered_alternate": "The DANE CNPV 2018 microdata and metadata are already captured from ANDA, and CEPAL's official Redatam catalog provides a working online processor for DANE 2018 and 2005 census data plus vital statistics."},
            {"portal": "IPC Pentaho query", "url": "https://apps.dane.gov.co/pentaho/api/repos/%3Apublic%3AIPC%3AIPCV7.wcdf/generatedContent", "observed": "HTTP 500", "recovered_alternate": "Current and historical IPC workbooks are captured through DANE thematic downloads; the failed Pentaho interface is not the only access route."},
            {"portal": "Poverty and living conditions viewer", "url": "https://sitios.dane.gov.co/Pobreza_y_condiciones_de_vida/", "observed": "Frontend is live, but sitios-api.dane.gov.co/condiciones-vida has no public DNS and the DANE proxy reports an expired backend TLS certificate", "recovered_alternate": "Poverty and living-conditions workbooks, microdata, and SDMX series are already represented in thematic downloads, ANDA, and SIEP where published; the custom viewer backend itself remains broken."},
            {"portal": "Stale current-topic viewer links", "url": "https://www.dane.gov.co/index.php/estadisticas-por-tema", "observed": "habitantes-calle-2018, retropolacion, and sinidel-regional viewer URLs return HTTP 404", "recovered_alternate": "Related census, national-accounts, and labor-demand data remain represented in ANDA, thematic downloads, SDMX, or the working replacement retropolacion-cn viewer."},
            {"portal": "Sistema de Información Estadística de Apoyo Territorial (SIEAT)", "url": "https://www.dane.gov.co/sieat/index.php/catalogo-de-indicadores", "observed": "public URL returns HTTP 404; the other published application link targets private address 192.168.1.114 and timed out", "recovered_alternate": "Official 2009 DANE publication yielded 60 named DANE-module indicators and 33 territorial thematic hierarchy rows. DANE reported 511 identified indicators, so 451 indicator names and the live values remain unrecovered."},
        ],
        "incidents": incidents,
    }
    output = Path("dane-error-report.json")
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown = ["# DANE extraction error report", "", f"Total recorded incidents: **{len(incidents)}**", "", "## By source", "", "| Source | Incidents |", "|---|---:|"]
    for source, count in sorted(summary["by_source"].items()):
        markdown.append(f"| {source} | {count} |")
    markdown += ["", "## By category", "", "| Category | Incidents |", "|---|---:|"]
    for category, count in sorted(summary["by_category"].items(), key=lambda item: (-item[1], item[0])):
        markdown.append(f"| {category} | {count} |")
    markdown += ["", "## External portal probes", ""]
    for probe in summary["external_portal_probes"]:
        markdown.append(f"- **{probe['portal']}** — [{probe['url']}]({probe['url']}) — {probe['observed']}")
        if probe.get("recovered_alternate"):
            markdown.append(f"  - Alternate recovery: {probe['recovered_alternate']}")
    markdown += ["", "The JSON file contains every incident with source scope, identifier, URL, category, and original error text.", ""]
    Path("dane-error-report.md").write_text("\n".join(markdown), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("incident_count", "by_source", "by_category", "by_source_and_category")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
