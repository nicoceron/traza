"""The reviewed DIVIPOLA reference and label aliases used by retained-table builds.

Labels are matched exactly after accent, case and punctuation folding; there
is no fuzzy matching. The aliases below cover spellings that public sources
use and the DANE reference does not (``Cali`` for ``SANTIAGO DE CALI``). Each
was checked against the 2024-12-30 reference on 2026-10-03 using the labels
SECOP II publishes for buyers and suppliers. A label that names two places
(``San Pedro`` in Antioquia: de Urabá or de los Milagros) is deliberately not
aliased and stays unmatched.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from cpdi_contracts import IntegrityFailure
from cpdi_lakehouse import DivipolaReference

DIVIPOLA_VERSION = "divipola-observed-2024-12-30"
DIVIPOLA_RELATIVE_PATH = "releases/native_stack_r1/data/geography/divipola-observed-2024-12-30.json"
DIVIPOLA_SHA256 = "2b7df26986a02db4c7cb598820bb77ce3d0de77203474a333bf22ceabfd06858"
_MAX_BYTES = 8 * 1024 * 1024

DEPARTMENT_ALIASES: tuple[tuple[str, str], ...] = (
    ("Distrito Capital de Bogotá", "11"),
    ("Bogotá", "11"),
    ("San Andrés, Providencia y Santa Catalina", "88"),
)
MUNICIPALITY_ALIASES: tuple[tuple[str, str], ...] = (
    ("Bogotá", "11001"),
    ("Bogotá DC", "11001"),
    ("Distrito Capital", "11001"),
    ("Cali", "76001"),
    ("Cartagena", "13001"),
    ("Cúcuta", "54001"),
    ("Santafé de Antioquia", "05042"),
    ("San Vicente", "05674"),
    ("San Andrés", "05647"),
    ("Don Matías", "05237"),
    ("Mompós", "13468"),
    ("Güicán", "15332"),
    ("Piendamó", "19548"),
    ("Sotará", "19760"),
    ("López", "19418"),
    ("Manaure", "20443"),
    ("San Andrés Sotavento", "23670"),
    ("Purísima", "23586"),
    ("San Juan de Río Seco", "25662"),
    ("Belén de Bajirá", "27493"),
    ("Cerro San Antonio", "47161"),
    ("Chibolo", "47170"),
    ("Tumaco", "52835"),
    ("Cuaspud", "52224"),
    ("Tolú Viejo", "70823"),
    ("Sincé", "70742"),
    ("Mariquita", "73443"),
    ("Leguízamo", "86573"),
    ("Barranco Minas", "94343"),
)


def load_divipola_reference(repository_root: Path) -> DivipolaReference:
    """Read the reviewed reference file, verify its digest and attach the aliases."""

    path = Path(repository_root) / DIVIPOLA_RELATIVE_PATH
    try:
        raw = path.read_bytes()
    except OSError:
        raise IntegrityFailure(
            "DIVIPOLA reference is unavailable.", code="TABLE_DIVIPOLA_REFERENCE_INVALID"
        ) from None
    if len(raw) > _MAX_BYTES or hashlib.sha256(raw).hexdigest() != DIVIPOLA_SHA256:
        raise IntegrityFailure(
            "DIVIPOLA reference differs from the reviewed file.",
            code="TABLE_DIVIPOLA_REFERENCE_INVALID",
        )
    units = json.loads(raw)["units"]
    return DivipolaReference(
        version=DIVIPOLA_VERSION,
        sha256=DIVIPOLA_SHA256,
        departments=tuple(
            (unit["code"], unit["name"]) for unit in units if unit["level"] == "department"
        ),
        municipalities=tuple(
            (unit["code"], unit["name"]) for unit in units if unit["level"] == "municipality"
        ),
        department_aliases=DEPARTMENT_ALIASES,
        municipality_aliases=MUNICIPALITY_ALIASES,
    )
