#!/usr/bin/env python3
"""Extract DANE's public technical-document inventory for statistical operations."""

from __future__ import annotations

import gzip
import html
import json
import re
from pathlib import Path
from urllib.request import Request, urlopen


SOURCE_URL = "https://bibliotecadoctecnica.dane.gov.co/inventario/buscador"
OUTPUT = Path("dane-technical-library.jsonl.gz")
UA = "col-data-engine-dane-technical-library/1.0 (+public-data-extraction)"
OPERATION_FIELDS = [
    "sigla",
    "direccion_tecnica",
    "fuente_datos",
    "nombre",
    "descripcion",
    "tema",
    "tema_id",
    "tematica",
    "tematica_id",
    "number_documentos",
    "id_operation",
    "scale",
]
DOCUMENT_FIELDS = ["nombre", "actualizado", "formato", "path", "name"]


def fetch_html() -> str:
    request = Request(SOURCE_URL, headers={"User-Agent": UA, "Accept": "text/html"})
    with urlopen(request, timeout=180) as response:
        return response.read().decode("utf-8", "replace")


def decode_js_string(value: str) -> str:
    try:
        value = json.loads(f'"{value}"')
    except json.JSONDecodeError:
        value = value.replace(r'\"', '"').replace(r"\'", "'").replace(r"\\", "\\")
    return html.unescape(value).strip()


def string_field(block: str, field: str) -> str | None:
    match = re.search(rf'"{re.escape(field)}"\s*:\s*"((?:\\.|[^"\\])*)"', block)
    return decode_js_string(match.group(1)) if match else None


def parse_operations(document: str) -> list[dict]:
    marker = "var operaciones = {"
    if marker not in document:
        raise ValueError("The public inventory no longer contains its operaciones catalog")
    parts = re.split(r'\n {16}"oe_(\d+)"\s*:\s*\{', document[document.index(marker) :])
    operations = []
    for index in range(1, len(parts), 2):
        operation_id, block = parts[index], parts[index + 1]
        operation_prefix = block.split('"documentos"', 1)[0]
        metadata = {field: string_field(operation_prefix, field) for field in OPERATION_FIELDS}
        metadata["id_operation"] = metadata.get("id_operation") or operation_id
        documents_section = block.split('"documentos"', 1)[1].split('"html"', 1)[0] if '"documentos"' in block else ""
        documents = []
        for match in re.finditer(r'\n {28}"(\d+)"\s*:\s*\{(.*?)\n {28}\},?', documents_section, re.DOTALL):
            doc_id, doc_block = match.groups()
            row = {"document_id": doc_id}
            row.update({field: string_field(doc_block, field) for field in DOCUMENT_FIELDS})
            documents.append(row)
        metadata["document_count_extracted"] = len(documents)
        metadata["document_count_declared"] = int(metadata.get("number_documentos") or 0)
        operations.append({"metadata": metadata, "documents": documents})
    return operations


def main() -> None:
    operations = parse_operations(fetch_html())
    document_count = sum(len(item["documents"]) for item in operations)
    records = [
        {
            "record_type": "technical_library_catalog",
            "dataset_group": "dane_technical_document_inventory",
            "dataset_id": "dane-technical-library:catalog",
            "source_url": SOURCE_URL,
            "ok": True,
            "metadata": {
                "title": "Inventario de documentación de operaciones estadísticas DANE",
                "purpose": "Catalogar objetivos, responsables, temas, fuentes y documentos metodológicos de las operaciones estadísticas del DANE.",
                "operation_count": len(operations),
                "document_count": document_count,
                "operation_fields": OPERATION_FIELDS,
                "document_fields": ["document_id", *DOCUMENT_FIELDS],
                "technical_directorates": sorted({item["metadata"]["direccion_tecnica"] for item in operations if item["metadata"].get("direccion_tecnica")}),
                "themes": sorted({item["metadata"]["tematica"] for item in operations if item["metadata"].get("tematica")}),
                "topics": sorted({item["metadata"]["tema"] for item in operations if item["metadata"].get("tema")}),
            },
            "rows": [item["metadata"] for item in operations[:3]],
        }
    ]
    for item in operations:
        metadata = item["metadata"]
        records.append(
            {
                "record_type": "statistical_operation_metadata",
                "dataset_group": "dane_technical_document_inventory",
                "dataset_id": f"dane-technical-library:operation:{metadata['id_operation']}",
                "source_url": SOURCE_URL,
                "ok": metadata["document_count_declared"] == metadata["document_count_extracted"],
                "metadata": metadata,
                "rows": item["documents"][:3],
                "error": None if metadata["document_count_declared"] == metadata["document_count_extracted"] else "Declared and extracted document counts differ",
            }
        )
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    mismatches = [record for record in records if record.get("ok") is not True]
    print(
        json.dumps(
            {
                "datasets": len(records),
                "operations": len(operations),
                "documents": document_count,
                "sample_rows": sum(len(record.get("rows", [])) for record in records),
                "document_count_mismatches": len(mismatches),
                "output": str(OUTPUT.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
