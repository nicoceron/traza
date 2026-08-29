"""Build the release DIVIPOLA reference from retained, observed DANE rows.

The input files are immutable Socrata JSON receipts retained by the source
audit.  Source labels remain assertions; this builder validates literal code
shape, hierarchy, uniqueness, and cross-file agreement before publishing a
reference bundle.  It never invents missing codes or geometry.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SOURCES = {
    "departments": {
        "dataset_id": "vcjz-niiq",
        "filename": "vcjz-niiq.json",
        "sha256": "fdd11f714ddb7db01cb8d97b088aa167177ef0462bf35d960b764587246ea9f9",
        "rows": 33,
        "url": "https://www.datos.gov.co/resource/vcjz-niiq.json?$limit=50000&$order=:id",
    },
    "municipalities": {
        "dataset_id": "gdxc-w37w",
        "filename": "gdxc-w37w.json",
        "sha256": "1028ab04c10a08fa860dd89e621de1eb9246710a56102c915f0988ae9e10d63d",
        "rows": 1122,
        "url": "https://www.datos.gov.co/resource/gdxc-w37w.json?$limit=50000&$order=:id",
    },
    "populated_centers": {
        "dataset_id": "xaxy-8nri",
        "filename": "xaxy-8nri.json",
        "sha256": "c115c05206a35269cba36c99a5006a746a761eeac4a099b5deb60f122a7e460c",
        "rows": 8161,
        "url": "https://www.datos.gov.co/resource/xaxy-8nri.json?$limit=50000&$order=:id",
    },
}


class GeographyBuildError(RuntimeError):
    """A safe deterministic geography release precondition failed."""


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _read_rows(source_root: Path, source: Mapping[str, object]) -> list[dict[str, Any]]:
    path = source_root / str(source["filename"])
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != source["sha256"]:
        raise GeographyBuildError(f"SOURCE_HASH_MISMATCH:{source['dataset_id']}")
    document = json.loads(content)
    if not isinstance(document, list) or len(document) != source["rows"]:
        raise GeographyBuildError(f"SOURCE_ROW_COUNT_MISMATCH:{source['dataset_id']}")
    if not all(isinstance(row, dict) for row in document):
        raise GeographyBuildError(f"SOURCE_ROW_INVALID:{source['dataset_id']}")
    return document


def _required_code(row: Mapping[str, Any], field: str, width: int) -> str:
    value = row.get(field)
    if not isinstance(value, str) or len(value) != width or not value.isdigit():
        raise GeographyBuildError(f"SOURCE_CODE_INVALID:{field}")
    return value


def _required_name(row: Mapping[str, Any], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise GeographyBuildError(f"SOURCE_NAME_INVALID:{field}")
    return value.strip()


def _insert(
    units: dict[str, dict[str, str]],
    *,
    code: str,
    name: str,
    level: str,
    parent_code: str | None = None,
) -> None:
    unit = {
        "geography_id": f"geo-divipola-{code}",
        "code": code,
        "name": name,
        "level": level,
    }
    if parent_code is not None:
        unit["parent_geography_id"] = f"geo-divipola-{parent_code}"
    existing = units.get(code)
    if existing is not None and existing != unit:
        raise GeographyBuildError(f"SOURCE_CODE_CONFLICT:{code}")
    units[code] = unit


def _name_key(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(
        "".join(
            character if character.isalnum() and not unicodedata.combining(character) else " "
            for character in decomposed
        ).split()
    )


def build(source_root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    departments = _read_rows(source_root, SOURCES["departments"])
    municipalities = _read_rows(source_root, SOURCES["municipalities"])
    populated_centers = _read_rows(source_root, SOURCES["populated_centers"])

    units: dict[str, dict[str, str]] = {}
    department_names: dict[str, str] = {}
    municipality_names: dict[str, str] = {}
    review_issues: dict[tuple[str, str, str, str], dict[str, str]] = {}

    for row in departments:
        code = _required_code(row, "codigo_departamento", 2)
        name = _required_name(row, "nombre_departamento")
        _insert(units, code=code, name=name, level="department")
        department_names[code] = name

    for row in municipalities:
        department_code = _required_code(row, "cod_dpto", 2)
        code = _required_code(row, "cod_mpio", 5)
        name = _required_name(row, "nom_mpio")
        department_name = _required_name(row, "dpto")
        if department_code not in department_names:
            raise GeographyBuildError(f"MUNICIPALITY_PARENT_MISSING:{code}")
        if department_names[department_code] != department_name:
            raise GeographyBuildError(f"DEPARTMENT_NAME_CONFLICT:{department_code}")
        if not code.startswith(department_code):
            raise GeographyBuildError(f"MUNICIPALITY_PARENT_CONFLICT:{code}")
        _insert(
            units,
            code=code,
            name=name,
            level="municipality",
            parent_code=department_code,
        )
        municipality_names[code] = name

    for row in populated_centers:
        department_code = _required_code(row, "codigo_departamento", 2)
        municipality_code = _required_code(row, "codigo_municipio", 5)
        code = _required_code(row, "codigo_centro_poblado", 8)
        name = _required_name(row, "nombre_centro_poblado")
        department_name = _required_name(row, "nombre_departamento")
        municipality_name = _required_name(row, "nombre_municipio")
        canonical_department_name = department_names.get(department_code)
        canonical_municipality_name = municipality_names.get(municipality_code)
        if canonical_department_name != department_name:
            if canonical_department_name is None or _name_key(
                canonical_department_name
            ) != _name_key(department_name):
                raise GeographyBuildError(f"CENTER_DEPARTMENT_CONFLICT:{code}")
            issue_key = (
                "department",
                department_code,
                canonical_department_name,
                department_name,
            )
            review_issues[issue_key] = {
                "issue_type": "ACCENT_OR_ORTHOGRAPHY_VARIANT",
                "level": "department",
                "code": department_code,
                "preferred_source_value": canonical_department_name,
                "related_source_value": department_name,
            }
        if canonical_municipality_name != municipality_name:
            if canonical_municipality_name is None or _name_key(
                canonical_municipality_name
            ) != _name_key(municipality_name):
                raise GeographyBuildError(f"CENTER_MUNICIPALITY_CONFLICT:{code}")
            issue_key = (
                "municipality",
                municipality_code,
                canonical_municipality_name,
                municipality_name,
            )
            review_issues[issue_key] = {
                "issue_type": "ACCENT_OR_ORTHOGRAPHY_VARIANT",
                "level": "municipality",
                "code": municipality_code,
                "preferred_source_value": canonical_municipality_name,
                "related_source_value": municipality_name,
            }
        if not municipality_code.startswith(department_code) or not code.startswith(
            municipality_code
        ):
            raise GeographyBuildError(f"CENTER_PARENT_CONFLICT:{code}")
        _insert(
            units,
            code=code,
            name=name,
            level="populated_center",
            parent_code=municipality_code,
        )

    ordered_units = sorted(units.values(), key=lambda item: (len(item["code"]), item["code"]))
    source_set_hash = hashlib.sha256(
        _canonical(
            [
                {
                    "dataset_id": item["dataset_id"],
                    "sha256": item["sha256"],
                    "rows": item["rows"],
                }
                for item in SOURCES.values()
            ]
        )
    ).hexdigest()
    revision_id = f"revision-divipola-source-set-{source_set_hash[:24]}"
    reference = {
        "version": {
            "geography_version_id": "divipola-observed-2024-12-30",
            "scheme": "DIVIPOLA",
            "label": (
                "Observed DANE DIVIPOLA source snapshot "
                "(departments, municipalities, populated centers)"
            ),
            "source_revision_id": revision_id,
            "status": "current",
        },
        "units": ordered_units,
    }
    level_counts = {
        level: sum(1 for item in ordered_units if item["level"] == level)
        for level in ("department", "municipality", "populated_center")
    }
    reference_hash = hashlib.sha256(_canonical(reference)).hexdigest()
    manifest = {
        "contract_version": 1,
        "generated_from_retained_receipts_at": "2026-08-27",
        "metadata_trusted": False,
        "observed_values_validated": True,
        "automatic_geometry_claim": False,
        "source_revision_id": revision_id,
        "source_set_sha256": source_set_hash,
        "reference_sha256": reference_hash,
        "unit_count": len(ordered_units),
        "level_counts": level_counts,
        "review_issues": sorted(
            review_issues.values(), key=lambda item: (item["level"], item["code"])
        ),
        "sources": list(SOURCES.values()),
    }
    return reference, manifest


def write(reference: Mapping[str, Any], manifest: Mapping[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    reference_path = output_dir / "divipola-observed-2024-12-30.json"
    manifest_path = output_dir / "manifest.json"
    reference_path.write_bytes(_canonical(reference) + b"\n")
    manifest_path.write_bytes(_canonical(manifest) + b"\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "data" / "geography",
    )
    args = parser.parse_args(argv)
    reference, manifest = build(args.source_root)
    write(reference, manifest, args.output_dir)
    print(json.dumps(manifest, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
