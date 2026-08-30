#!/usr/bin/env python3
"""Extract catalogs and sample rows from DANE's population-certificate service."""

from __future__ import annotations

import gzip
import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from lxml import html


BASE_URL = "https://sitios.dane.gov.co/certificados-poblacion/"
ENDPOINT = f"{BASE_URL}visor.php"
OUTPUT = Path("dane-population-certificates.jsonl.gz")
UA = "col-data-engine-dane-population-certificates/1.0 (+public-data-extraction)"
FIELDS = [
    "geography_code",
    "geography_name",
    "total_population",
    "municipal_seat_population",
    "populated_centers_and_disperse_rural_population",
    "infant_mortality_rate",
]


def request(url: str, data: dict | None = None):
    body = urlencode(data).encode() if data is not None else None
    req = Request(url, data=body, headers={"User-Agent": UA, "Accept": "*/*"}, method="POST" if body else "GET")
    return urlopen(req, timeout=120)


def option_rows(fragment: str, select_id: str | None = None) -> list[dict]:
    tree = html.fromstring(fragment)
    options = tree.xpath(f'//select[@id="{select_id}"]/option' if select_id else "//option")
    return [
        {"code": str(option.get("value")).strip(), "name": " ".join(option.text_content().split())}
        for option in options
        if option.get("value") and str(option.get("value")).strip()
    ]


def catalogs() -> tuple[list[str], list[dict], list[dict]]:
    with request(BASE_URL) as response:
        document = response.read().decode("utf-8", "replace")
    years = [row["code"] for row in option_rows(document, "vigencia")]
    departments = option_rows(document, "departamento")

    def municipalities(department: dict) -> list[dict]:
        with request(ENDPOINT, {"action": "getMunicipios", "codigo_dane_departamento": department["code"]}) as response:
            fragment = response.read().decode("utf-8", "replace")
        return [dict(row, department_code=department["code"], department_name=department["name"]) for row in option_rows(fragment)]

    municipality_rows = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(municipalities, department) for department in departments]
        for future in as_completed(futures):
            municipality_rows.extend(future.result())
    municipality_rows.sort(key=lambda row: (int(row["department_code"]), int(row["code"])))
    return years, departments, municipality_rows


def pdf_text(raw: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf") as source:
        source.write(raw)
        source.flush()
        result = subprocess.run(["pdftotext", "-layout", source.name, "-"], check=True, capture_output=True)
    return result.stdout.decode("utf-8", "replace")


def col_int(value: str) -> int:
    return int(value.replace(".", "").replace(" ", ""))


def col_float(value: str) -> float:
    normalized = value.replace(",", ".")
    if normalized.count(".") > 1:
        head, tail = normalized.rsplit(".", 1)
        normalized = head.replace(".", "") + "." + tail
    return float(normalized)


def parse_certificate(text: str, geography: dict, geography_type: str, year: str, filename: str | None) -> dict:
    code = geography["code"]
    name = geography["name"]
    match = re.search(
        rf"^\s*0?{re.escape(code)}\s+{re.escape(name)}\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.,]+)\s*$",
        text,
        re.MULTILINE | re.IGNORECASE,
    )
    if not match:
        raise ValueError("The certificate table row could not be parsed")
    radicado = re.search(r"\*(\d+)\*", text)
    radicado_date = re.search(r"Fecha Radicado:\s*([^\n]+)", text)
    population_year = re.search(r"Poblaci[oó]n [Pp]royectada?\s+(?:a\s+)?(?:junio\s+30|30\s+de\s+junio)\s+de\s+(\d{4})", text)
    mortality_year = re.search(r"[Mm]ortalidad [Ii]nfantil[\s\S]{0,160}?(\d{4})", text)
    values = match.groups()
    return {
        "geography_type": geography_type,
        "geography_code": code.zfill(2) if geography_type == "department" else code,
        "geography_name": name,
        "department_code": geography.get("department_code", code if geography_type == "department" else None),
        "department_name": geography.get("department_name", name if geography_type == "department" else None),
        "certificate_year": int(year),
        "population_reference_year": int(population_year.group(1)) if population_year else int(year),
        "infant_mortality_reference_year": int(mortality_year.group(1)) if mortality_year else None,
        "total_population": col_int(values[0]),
        "municipal_seat_population": col_int(values[1]),
        "populated_centers_and_disperse_rural_population": col_int(values[2]),
        "infant_mortality_rate": col_float(values[3]),
        "filing_number": radicado.group(1) if radicado else None,
        "filing_date": radicado_date.group(1).strip() if radicado_date else None,
        "pdf_filename": filename,
    }


def certificate_row(geography: dict, geography_type: str, year: str) -> tuple[dict | None, str | None]:
    action = "displayPDFFromDepartamento" if geography_type == "department" else "displayPDFFromMunicipio"
    payload = {"action": action, "codigo_dane_departamento": geography.get("department_code", geography["code"]), "vigencia": year}
    if geography_type == "municipality":
        payload["codigo_dane_municipio"] = geography["code"]
    with request(ENDPOINT, payload) as response:
        token = response.read().decode("utf-8", "replace").strip()
    if token.startswith("No se encontraron"):
        return None, token
    url = f"{ENDPOINT}?{urlencode({'action': 'viewPDF', 'path': token})}"
    with request(url) as response:
        raw = response.read()
        disposition = response.headers.get("Content-Disposition", "")
        filename_match = re.search(r'filename="?([^";]+)', disposition)
    if not raw.startswith(b"%PDF"):
        return None, "The certificate endpoint did not return a PDF"
    try:
        return parse_certificate(pdf_text(raw), geography, geography_type, year, filename_match.group(1) if filename_match else None), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def sample_year(geographies: list[dict], geography_type: str, year: str) -> tuple[list[dict], list[dict]]:
    rows, errors = [], []
    # Three successful certificates satisfy the row sample. For an apparently
    # unpublished year, probe one territory per department before stopping.
    if geography_type == "municipality":
        first_by_department = {}
        for geography in geographies:
            first_by_department.setdefault(geography["department_code"], geography)
        candidates = list(first_by_department.values()) + geographies
    else:
        candidates = geographies
    seen = set()
    max_probes = len(geographies) if geography_type == "department" else min(len(geographies), 80)
    for geography in candidates:
        if geography["code"] in seen:
            continue
        seen.add(geography["code"])
        row, error = certificate_row(geography, geography_type, year)
        if row:
            rows.append(row)
            if len(rows) == 3:
                break
        else:
            errors.append({"geography_code": geography["code"], "geography_name": geography["name"], "error": error})
        if len(seen) >= max_probes:
            break
    return rows, errors


def main() -> None:
    years, departments, municipalities = catalogs()
    records = [
        {
            "record_type": "population_certificate_catalog",
            "dataset_group": "dane_population_certificates",
            "dataset_id": "dane-population-certificates:catalog",
            "source_url": BASE_URL,
            "ok": True,
            "metadata": {
                "title": "Sistema de consulta de Certificados de Población",
                "purpose": "Generate official territorial certificates for planning, resource allocation, projects, administrative or legal procedures, including Law 617 of 2000.",
                "available_years": years,
                "department_count": len(departments),
                "municipality_count": len(municipalities),
                "fields": FIELDS,
                "departments": departments,
                "municipalities": municipalities,
            },
            "rows": municipalities[:3],
        }
    ]
    for year in years:
        for geography_type, geographies in (("department", departments), ("municipality", municipalities)):
            rows, errors = sample_year(geographies, geography_type, year)
            records.append(
                {
                    "record_type": "population_certificate_dataset",
                    "dataset_group": "dane_population_certificates",
                    "dataset_id": f"dane-population-certificates:{geography_type}:{year}",
                    "source_url": BASE_URL,
                    "ok": len(rows) == 3,
                    "metadata": {
                        "title": f"{geography_type.title()} population certificates {year}",
                        "certificate_year": int(year),
                        "geography_type": geography_type,
                        "geography_catalog_count": len(geographies),
                        "fields": FIELDS,
                        "sample_probe_count": len(rows) + len(errors),
                        "sample_success_count": len(rows),
                        "sample_failure_count": len(errors),
                        "sample_failures": errors,
                    },
                    "rows": rows,
                    "error": None if len(rows) == 3 else "Fewer than three certificates were available during the bounded public-service probe",
                }
            )
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(
        json.dumps(
            {
                "datasets": len(records),
                "years": years,
                "departments": len(departments),
                "municipalities": len(municipalities),
                "successful_datasets": sum(record.get("ok") is True for record in records),
                "failed_datasets": sum(record.get("ok") is not True for record in records),
                "sample_rows": sum(len(record.get("rows", [])) for record in records),
                "output": str(OUTPUT.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
