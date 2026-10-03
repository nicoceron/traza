"""Reviewed buyer-industry crosswalk from DANE's published CIIU Rev. 4 A.C. (2022).

The section/division/group/class hierarchy is parsed from the detailed structure
(chapter 10) of the pinned official PDF. Only relations that the official
hierarchy or a retained official artifact justifies are ``reviewed``; every other
relation is ``pending_review`` and can never authorize a calculation or join.
DANE's correlative-table index lists no CIIU-UNSPSC correspondence (checked
2026-10-02), so every UNSPSC relation is an unreviewed suggestion.

Requires poppler ``pdftotext``. Ordinary consumers read the retained JSON through
``cpdi_contracts.industry_crosswalk``; this builder only documents and reproduces it.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "packages/cpdi-contracts/src/cpdi_contracts/reviewed/industry-crosswalk-v1.json"
BACKBONE = ROOT / "releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
SOCRATA_METADATA = ROOT / "releases/native_stack_r1/data/socrata-public-metadata-registry.jsonl.gz"
EVA_METADATA = ROOT / "releases/native_stack_r1/data/source-semantics/agriculture/eva-metadata.json"

CIIU_URL = "https://www.dane.gov.co/files/sen/nomenclatura/ciiu/CIIU_Rev_4_AC2022.pdf"
CIIU_SHA256 = "bcd7e8786b0e6159d6237136f03d87e95f195e7c5804d9474740479a00b90914"
CIIU_BYTES = 4_549_725
CIIU_VERSION = "Rev. 4 A.C. 2022"
STRUCTURE_PAGES = (89, 133)
CCE_GUIDE_URL = (
    "https://colombiacompra.gov.co/wp-content/uploads/2025/05/2017-Guia-para-la-codificacion-"
    "de-Bienes-y-Servicios-de-acuerdo-con-el-codigo-estandar-de-productos-y-servicios-de-"
    "Naciones-Unidas-V.14.080-G-CBS-02.pdf"
)
CCE_GUIDE_SHA256 = "a0a4b6ace78d842f039eb77227e7601b83ec539d3be1892df67254e0e943eb0f"
DANE_CORRELATIVES_URL = (
    "https://www.dane.gov.co/index.php/sistema-estadistico-nacional-sen/normas-y-estandares/"
    "nomenclaturas-y-clasificaciones/tablas-correlativas"
)
GDP_ACTIVITY_SHA256 = "9b625ba709ae8516a3849706251799978aa52182dfd91f8983ab72b23253333a"
RNT_METADATA_SHA256 = "ce3cf5066ad423b9abbec39c7037363268c7a4b69284bac12354feec1a950d2d"
EVA_METADATA_SHA256 = "633ee9019ec88de34c83bbe3298dbec44abe5dde7d644e35b9b7649b0db67fdf"
REVIEWED_ON = "2026-10-02"

# DANE's departmental GDP workbook publishes 12 activity blocks; CPDI's owned codes
# (build_dane_market_profile.ACTIVITY_CODES) name the CIIU sections in each block.
GDP_GROUPS = {
    "A": ("A",),
    "B": ("B",),
    "C": ("C",),
    "D+E": ("D", "E"),
    "F": ("F",),
    "G+H+I": ("G", "H", "I"),
    "J": ("J",),
    "K": ("K",),
    "L": ("L",),
    "M+N": ("M", "N"),
    "O+P+Q": ("O", "P", "Q"),
    "R+S+T": ("R", "S", "T"),
}
GDP_NOTES = {
    "O+P+Q": "El título publicado del grupo nombra la sección Q como «servicios sociales»; "
    "la CIIU la titula «asistencia social».",
    "R+S+T": "El título publicado une R y S con «y» en lugar de un punto y coma.",
}

PACKS = [
    {
        "code": "tourism-register",
        "label": "Prestadores turísticos inscritos (RNT)",
        "executable": True,
        "recipe_id": "tourism-register",
        "source_ids": ["socrata:thwd-ivmp"],
        "scope": "Divisiones CIIU 55 (alojamiento) y 79 (agencias de viajes y operadores "
        "turísticos), que el RNT nombra en sus categorías.",
        "limitations": [
            "El RNT cuenta inscripciones por año de registro, no establecimientos activos, "
            "ocupación ni compras.",
            "No todas las clases de las divisiones 55 y 79 se inscriben en el RNT y el RNT "
            "incluye categorías fuera de ellas; no filtra por la clase declarada.",
        ],
        "evidence_ids": ["ciiu-structure", "rnt-metadata"],
    },
    {
        "code": "crop-supply",
        "label": "Producción agrícola municipal (EVA)",
        "executable": True,
        "recipe_id": "crop-supply",
        "source_ids": ["socrata:uejq-wxrr"],
        "scope": "Grupos CIIU 011 (cultivos agrícolas transitorios) y 012 (cultivos agrícolas "
        "permanentes), los ciclos que publica la EVA.",
        "limitations": [
            "Producción reportada por cultivo, no compras de insumos ni ventas de los productores.",
            "No filtra por la clase declarada; agrupa por cultivo, estado físico y ciclo.",
        ],
        "evidence_ids": ["ciiu-structure", "eva-metadata"],
    },
    *(
        {
            "code": code,
            "label": label,
            "executable": False,
            "recipe_id": None,
            "source_ids": [],
            "scope": scope,
            "limitations": [
                "Paquete de la hoja de ruta sin capacidad aprobada: no hay fuente ni cálculo "
                "ejecutable para esta industria."
            ],
            "evidence_ids": ["final-product-plan"],
        }
        for code, label, scope in (
            ("construction", "Construcción (hoja de ruta)", "Sección CIIU F."),
            (
                "energy-utilities",
                "Energía y servicios públicos (hoja de ruta)",
                "Secciones CIIU D y E.",
            ),
            ("education", "Educación (hoja de ruta)", "Sección CIIU P."),
            ("mining-environment", "Minería y ambiente (hoja de ruta)", "Sección CIIU B."),
        )
    ),
]

# Executable pack scopes follow the official hierarchy; they are reviewed. Roadmap
# pack scopes are product proposals and stay pending.
PACK_RELATIONS = [
    ("division", "55", "tourism-register", "reviewed"),
    ("division", "79", "tourism-register", "reviewed"),
    ("group", "011", "crop-supply", "reviewed"),
    ("group", "012", "crop-supply", "reviewed"),
    ("section", "F", "construction", "pending_review"),
    ("section", "D", "energy-utilities", "pending_review"),
    ("section", "E", "energy-utilities", "pending_review"),
    ("section", "P", "education", "pending_review"),
    ("section", "B", "mining-environment", "pending_review"),
]

UNSPSC_TARGETS = {
    "72": "Servicios de edificación, construcción de instalaciones y mantenimiento",
    "80": "Servicios de gestión, servicios profesionales de empresa y servicios administrativos",
    "81": "Servicios basados en ingeniería, investigación y tecnología",
    "86": "Servicios educativos y de formación",
}
# Same activity domain only: never what the buyer purchases. No official table exists.
UNSPSC_RELATIONS = [
    ("division", "41", "72"),
    ("division", "42", "72"),
    ("division", "43", "72"),
    ("division", "69", "80"),
    ("division", "70", "80"),
    ("division", "78", "80"),
    ("division", "82", "80"),
    ("division", "62", "81"),
    ("division", "71", "81"),
    ("division", "72", "81"),
    ("division", "85", "86"),
]

HEADER = re.compile(
    r"^\s*(\|\s*\d+|Clasificación Industrial Internacional Uniforme de todas las actividades "
    r"económicas|Revisión 4 Adaptada para Colombia \(2022\)|DANE, Información para todos|"
    r"División\s+Grupo\s+Clase\s+Descripción|10\. Estructura detallada)\s*$"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fold(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value.casefold())
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).split())


def _text(value: str) -> str:
    return " ".join(value.split())


def structure_text(pdf: Path) -> str:
    if pdf.stat().st_size != CIIU_BYTES or _sha256(pdf) != CIIU_SHA256:
        raise ValueError("CIIU_DOCUMENT_CHANGED")
    first, last = STRUCTURE_PAGES
    pdftotext = shutil.which("pdftotext")
    if pdftotext is None:
        raise RuntimeError("PDFTOTEXT_EXECUTABLE_MISSING")
    return subprocess.run(  # noqa: S603 - executable resolved from the trusted host PATH
        [pdftotext, "-layout", "-f", str(first), "-l", str(last), str(pdf), "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def parse_structure(text: str) -> tuple[list[dict], dict]:
    """Detailed structure only: chapter 9 misprints section I as 51-56."""
    start = text.index("10. Estructura detallada")
    lines = text[start:].replace("\f", "\n").split("\n")
    titles: dict[str, list[str]] = {}
    tokens: list[tuple] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        heading = re.match(r"^\s*Secci[oó]n ([A-U])\s*$", line)
        if heading:
            code = heading.group(1)
            tokens.append(("section", code))
            index += 1
            title: list[str] = []
            while index < len(lines) and lines[index].strip() and not HEADER.match(lines[index]):
                title.append(lines[index].strip())
                index += 1
            titles.setdefault(code, title)
            continue
        tokens.append(("blank",) if HEADER.match(line) or not line.strip() else ("line", line))
        index += 1
    nodes: dict[tuple[str, str], dict] = {}
    section = None
    block: list[str] = []

    def flush() -> None:
        codes: list[tuple[str, str]] = []
        label: list[str] = []
        for item in block:
            division = re.match(r"^\s*División\s+(\d{2})\s*(.*)$", item)
            if division:
                codes.append(("division", division.group(1)))
                label.append(division.group(2))
                continue
            coded = re.match(r"^\s*(\d{3,4})(?:\s+(\d{4}))?(?:\s{2,}(\S.*))?\s*$", item)
            if coded:
                for value in coded.groups()[:2]:
                    if value:
                        codes.append(("group" if len(value) == 3 else "class", value))
                label.append(coded.group(3) or "")
                continue
            label.append(item)
        if block and not codes:
            raise ValueError("CIIU_STRUCTURE_ORPHAN_TEXT")
        for level, code in codes:
            if (level, code) in nodes:
                raise ValueError("CIIU_STRUCTURE_DUPLICATE")
            nodes[(level, code)] = {"section": section, "label": _text(" ".join(label))}
        block.clear()

    for token in tokens:
        if token[0] == "section":
            flush()
            section = token[1]
        elif token[0] == "blank":
            flush()
        else:
            block.append(token[1])
    flush()
    result = [
        {"level": "section", "code": code, "label": _text(" ".join(title)), "parent": None}
        for code, title in sorted(titles.items())
    ]
    for level, parent_length in (("division", None), ("group", 2), ("class", 3)):
        for (kind, code), node in sorted(nodes.items()):
            if kind != level:
                continue
            parent = node["section"] if parent_length is None else code[:parent_length]
            if parent_length and (
                ("division" if parent_length == 2 else "group", parent) not in nodes
                or nodes[("division", code[:2])]["section"] != node["section"]
            ):
                raise ValueError("CIIU_STRUCTURE_PARENT_INVALID")
            if not node["label"]:
                raise ValueError("CIIU_STRUCTURE_LABEL_MISSING")
            result.append({"level": level, "code": code, "label": node["label"], "parent": parent})
    counts = {
        level: sum(1 for item in result if item["level"] == level)
        for level in ("section", "division", "group", "class")
    }
    if counts["section"] != 21 or counts["division"] != 88:
        raise ValueError("CIIU_STRUCTURE_COUNT_CHANGED")
    return result, counts


def _gdp_groups() -> dict[str, str]:
    backbone = json.loads(gzip.decompress(BACKBONE.read_bytes()))
    if backbone["sources"]["departmental_gdp_activity"]["body_sha256"] != GDP_ACTIVITY_SHA256:
        raise ValueError("GDP_ACTIVITY_SOURCE_CHANGED")
    groups: dict[str, str] = {}
    for department in backbone["departments"].values():
        for row in department["gdp_by_activity"]:
            if (
                groups.setdefault(row["activity_code"], row["activity_name"])
                != row["activity_name"]
            ):
                raise ValueError("GDP_ACTIVITY_LABEL_CONFLICT")
    if set(groups) != set(GDP_GROUPS):
        raise ValueError("GDP_ACTIVITY_GROUPS_CHANGED")
    return groups


def _rnt_quotes() -> list[str]:
    with gzip.open(SOCRATA_METADATA, "rt", encoding="utf-8") as handle:
        for line in handle:
            if '"thwd-ivmp"' not in line:
                continue
            metadata = json.loads(line)["source_metadata"]
            if metadata["metadata_response_sha256"] != RNT_METADATA_SHA256:
                raise ValueError("RNT_METADATA_CHANGED")
            view = metadata["literal"]["socrata_view"]
            columns = {item["fieldName"]: item.get("description") for item in view["columns"]}
            return [view["description"].split("\n")[0], columns["categoria"]]
    raise ValueError("RNT_METADATA_MISSING")


def _eva_quote() -> str:
    if _sha256(EVA_METADATA) != EVA_METADATA_SHA256:
        raise ValueError("EVA_METADATA_CHANGED")
    found = re.search(r"Ciclo del cultivo \(transitorio o permanente\)", EVA_METADATA.read_text())
    if not found:
        raise ValueError("EVA_METADATA_CYCLE_MISSING")
    return found.group(0)


def _evidence() -> list[dict]:
    return [
        {
            "evidence_id": "ciiu-structure",
            "kind": "official_document",
            "title": "CIIU Rev. 4 A.C. (2022), capítulos 9 y 10: estructura general y detallada",
            "locator": f"{CIIU_URL}#páginas-{STRUCTURE_PAGES[0]}-{STRUCTURE_PAGES[1]}",
            "sha256": CIIU_SHA256,
            "observed_on": REVIEWED_ON,
            "quotes": [
                "La estructura general del capítulo 9 imprime «51-56» para la sección I; la "
                "estructura detallada asigna la división 51 a la sección H y 55-56 a la I. Se "
                "usa la estructura detallada."
            ],
        },
        {
            "evidence_id": "gdp-activity-groups",
            "kind": "retained_artifact",
            "title": "PIB departamental por actividad económica, 2005-2025pr (12 grupos)",
            "locator": "releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
            "#gdp_by_activity; build_dane_market_profile.ACTIVITY_CODES",
            "sha256": GDP_ACTIVITY_SHA256,
            "observed_on": "2026-09-04",
            "quotes": ["Activity groups follow the DANE 12-group CIIU Rev. 4 A.C. publication."],
        },
        {
            "evidence_id": "rnt-metadata",
            "kind": "retained_artifact",
            "title": "Registro Nacional de Turismo - RNT (thwd-ivmp), metadatos publicados",
            "locator": "releases/native_stack_r1/data/socrata-public-metadata-registry.jsonl.gz"
            "#thwd-ivmp",
            "sha256": RNT_METADATA_SHA256,
            "observed_on": "2026-08-24",
            "quotes": _rnt_quotes(),
        },
        {
            "evidence_id": "eva-metadata",
            "kind": "retained_artifact",
            "title": "Evaluaciones Agropecuarias Municipales - EVA (uejq-wxrr), metadatos",
            "locator": "releases/native_stack_r1/data/source-semantics/agriculture/"
            "eva-metadata.json#ciclo_del_cultivo",
            "sha256": EVA_METADATA_SHA256,
            "observed_on": "2026-09-08",
            "quotes": [_eva_quote()],
        },
        {
            "evidence_id": "cce-unspsc-guide",
            "kind": "official_document",
            "title": "Colombia Compra Eficiente, guía de codificación UNSPSC V.14.080 (G-CBS-02)",
            "locator": CCE_GUIDE_URL,
            "sha256": CCE_GUIDE_SHA256,
            "observed_on": REVIEWED_ON,
            "quotes": [
                "La versión implementada en Colombia es la UNSPSC, V.14.080, traducida al español.",
                "Segmento 86000000 \N{EN DASH} SERVICIOS EDUCATIVOS Y DE FORMACIÓN",
                "Segmento 80000000 \N{EN DASH} SERVICIOS DE GESTIÓN, SERVICIOS PROFESIONALES DE",
            ],
        },
        {
            "evidence_id": "dane-correlatives",
            "kind": "official_index",
            "title": "DANE, tablas correlativas: sin correspondencia CIIU-UNSPSC",
            "locator": DANE_CORRELATIVES_URL,
            "sha256": None,
            "observed_on": REVIEWED_ON,
            "quotes": [
                "El índice publica correlativas CIIU con CPC, CIIU entre revisiones, arancel y "
                "ENPH; ninguna relaciona CIIU con UNSPSC."
            ],
        },
        {
            "evidence_id": "final-product-plan",
            "kind": "repository_document",
            "title": "Plan final de producto: paquetes de fuentes y orden de expansión",
            "locator": "docs/product/FINAL_PRODUCT_PLAN.md#source-packs-and-expansion-order",
            "sha256": None,
            "observed_on": REVIEWED_ON,
            "quotes": ["These are roadmap families, not newly verified integrations."],
        },
    ]


def build(pdf: Path) -> dict:
    nodes, counts = parse_structure(structure_text(pdf))
    by_key = {(item["level"], item["code"]): item for item in nodes}
    groups = _gdp_groups()
    relations: list[dict] = []
    for target, sections in GDP_GROUPS.items():
        exact = len(sections) == 1
        if exact and _fold(groups[target]) != _fold(by_key[("section", sections[0])]["label"]):
            raise ValueError("GDP_ACTIVITY_TITLE_MISMATCH")
        for section in sections:
            relations.append(
                {
                    "relation_id": f"ciiu-{section}--gdp-{target}",
                    "source_level": "section",
                    "source_code": section,
                    "target_scheme": "DANE-PIB-ACTIVIDAD",
                    "target_code": target,
                    "relation": "exact" if exact else "broader",
                    "status": "reviewed",
                    "basis": "official_grouping",
                    "evidence_ids": ["ciiu-structure", "gdp-activity-groups"],
                    "note": GDP_NOTES.get(target, ""),
                }
            )
    for level, code, pack, status in PACK_RELATIONS:
        if (level, code) not in by_key:
            raise ValueError("PACK_SCOPE_UNKNOWN")
        relations.append(
            {
                "relation_id": f"ciiu-{code}--pack-{pack}",
                "source_level": level,
                "source_code": code,
                "target_scheme": "CPDI-PAQUETE-SECTORIAL",
                "target_code": pack,
                "relation": "broader",
                "status": status,
                "basis": "pack_scope" if status == "reviewed" else "roadmap_proposal",
                "evidence_ids": next(item for item in PACKS if item["code"] == pack)[
                    "evidence_ids"
                ],
                "note": "",
            }
        )
    for level, code, segment in UNSPSC_RELATIONS:
        if (level, code) not in by_key:
            raise ValueError("UNSPSC_SOURCE_UNKNOWN")
        relations.append(
            {
                "relation_id": f"ciiu-{code}--unspsc-{segment}",
                "source_level": level,
                "source_code": code,
                "target_scheme": "UNSPSC",
                "target_code": segment,
                "relation": "related",
                "status": "pending_review",
                "basis": "same_activity_domain",
                "evidence_ids": ["cce-unspsc-guide", "dane-correlatives"],
                "note": "Sugerencia por revisar: dominio de actividad, no lo que compra el "
                "comprador.",
            }
        )
    artifact = {
        "schema_version": "industry-crosswalk/1",
        "crosswalk_version": "ciiu-rev4ac2022-cpdi/1",
        "reviewed_on": REVIEWED_ON,
        "source": {
            "scheme": "CIIU",
            "version": CIIU_VERSION,
            "title": "Clasificación Industrial Internacional Uniforme de todas las actividades "
            "económicas, Revisión 4 Adaptada para Colombia (2022)",
            "publisher": "DANE",
            "evidence_id": "ciiu-structure",
            "counts": counts,
        },
        "target_schemes": [
            {
                "scheme": "DANE-PIB-ACTIVIDAD",
                "version": "anex-PIBDep-Activecono-2025pr",
                "title": "Grupos de actividad del PIB departamental (DANE)",
            },
            {
                "scheme": "CPDI-PAQUETE-SECTORIAL",
                "version": "sector-packs/1",
                "title": "Paquetes sectoriales de CPDI",
            },
            {
                "scheme": "UNSPSC",
                "version": "V.14.080",
                "title": "Clasificador de bienes y servicios (Colombia Compra Eficiente)",
            },
        ],
        "targets": [
            *(
                {"scheme": "DANE-PIB-ACTIVIDAD", "code": code, "label": groups[code]}
                for code in GDP_GROUPS
            ),
            *(
                {"scheme": "UNSPSC", "code": code, "label": label}
                for code, label in UNSPSC_TARGETS.items()
            ),
        ],
        "packs": PACKS,
        "nodes": nodes,
        "relations": relations,
        "unmapped": [
            {
                "source_level": "section",
                "source_code": "U",
                "target_scheme": "DANE-PIB-ACTIVIDAD",
                "reason": "Los 12 grupos del PIB departamental no incluyen la sección U.",
            }
        ],
        "evidence": _evidence(),
    }
    canonical = json.dumps(artifact, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    artifact["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return artifact


def render(artifact: dict) -> str:
    return json.dumps(artifact, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="fail if the artifact differs")
    args = parser.parse_args()
    text = render(build(args.pdf))
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != text:
            raise SystemExit("INDUSTRY_CROSSWALK_STALE")
        return
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
