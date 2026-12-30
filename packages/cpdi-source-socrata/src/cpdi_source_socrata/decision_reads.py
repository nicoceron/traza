"""Closed, privacy-safe aggregate recipes; no caller-provided SQL or source URLs."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from cpdi_contracts import ContractViolation

VERSION = "decision-reads/4"
MAX_GROUPS = 1_000
FIRST_DECISION_YEAR = 2022
LATEST_DECISION_YEAR = 2027


def current_decision_year() -> int:
    return LATEST_DECISION_YEAR


def decision_years(latest_year: int | None = None) -> list[int]:
    ceiling = current_decision_year() if latest_year is None else latest_year
    if type(ceiling) is not int or ceiling < FIRST_DECISION_YEAR:
        raise invalid("DECISION_PARAMETERS_INVALID")
    return list(range(FIRST_DECISION_YEAR, ceiling + 1))


# DANE DIVIPOLA department identity; source labels are explicit, not fuzzy matches.
DEPARTMENTS = dict(
    zip(
        (
            "05 08 11 13 15 17 18 19 20 23 25 27 41 44 47 50 52 54 "
            "63 66 68 70 73 76 81 85 86 88 91 94 95 97 99"
        ).split(),
        [
            "Antioquia",
            "Atlántico",
            "Bogotá",
            "Bolívar",
            "Boyacá",
            "Caldas",
            "Caquetá",
            "Cauca",
            "Cesar",
            "Córdoba",
            "Cundinamarca",
            "Chocó",
            "Huila",
            "La Guajira",
            "Magdalena",
            "Meta",
            "Nariño",
            "Norte de Santander",
            "Quindío",
            "Risaralda",
            "Santander",
            "Sucre",
            "Tolima",
            "Valle del Cauca",
            "Arauca",
            "Casanare",
            "Putumayo",
            "San Andrés, Providencia y Santa Catalina",
            "Amazonas",
            "Guainía",
            "Guaviare",
            "Vaupés",
            "Vichada",
        ],
        strict=True,
    )
)


def invalid(code: str) -> ContractViolation:
    return ContractViolation("La fuente no cumple el contrato de análisis publicado.", code=code)


@dataclass(frozen=True)
class Recipe:
    recipe_id: str
    title: str
    dataset_id: str
    dimensions: tuple[str, ...]
    numbers: tuple[str, ...]
    units: dict[str, str]
    limitations: tuple[str, ...]

    def public(self, *, latest_year: int | None = None) -> dict[str, Any]:
        return {
            "recipe_id": self.recipe_id,
            "title": self.title,
            "dataset_id": self.dataset_id,
            "source_url": self.source_url,
            "version": VERSION,
            "dimensions": list(self.dimensions),
            "numbers": list(self.numbers),
            "units": self.units,
            "limitations": list(self.limitations),
            "status": "bounded_live_read",
            "years": decision_years(latest_year),
        }

    @property
    def source_url(self) -> str:
        return f"https://www.datos.gov.co/d/{self.dataset_id}"


RECIPES = {
    "crop-supply": Recipe(
        "crop-supply",
        "Oferta agrícola · EVA",
        "uejq-wxrr",
        ("crop_code", "crop", "physical_state", "cycle"),
        ("records", "production_tonnes", "harvested_hectares"),
        {
            "records": "filas fuente",
            "production_tonnes": "toneladas",
            "harvested_hectares": "hectáreas",
            "yield_t_ha": "toneladas/hectárea",
        },
        (
            "Producción reportada, no demanda ni ventas; no equivale a una predicción.",
            "No sumar estados físicos o ciclos distintos; se agrupa por año de referencia (a_o).",
            "Según la nota oficial de uejq-wxrr, para cultivos transitorios el área cosechada, "
            "la producción y el rendimiento desde 2022 corresponden a cosechas efectivas de cada "
            "periodo; antes de 2022 corresponden a las siembras del periodo.",
            "Ruptura metodológica en 2022: se retienen los valores, pero se omite la variación "
            "2021-2022 para todos los ciclos sin una correspondencia documentada de sus códigos. "
            "No se infiere una base de siembra o cosecha para los cultivos permanentes.",
            "Rendimiento = producción / área cosechada; denominador cero no es cero rendimiento.",
        ),
    ),
    "tourism-register": Recipe(
        "tourism-register",
        "Registros turísticos · RNT",
        "thwd-ivmp",
        ("category", "registration_status"),
        ("records", "registrations"),
        {"records": "filas fuente", "registrations": "RNT distintos dentro del grupo"},
        (
            "Año de registro, NO stock histórico de establecimientos activos ni demanda turística.",
            "Estado reportado en la consulta; las cohortes no miden aperturas ni ocupación.",
            "Un registro puede aparecer en grupos diferentes; no sumar grupos como total único.",
        ),
    ),
    "public-contracts": Recipe(
        "public-contracts",
        "Contratación pública · SECOP II",
        "jbjy-vk9h",
        ("category",),
        ("records", "contracts", "value_cop"),
        {
            "records": "filas fuente",
            "contracts": "contratos distintos dentro del grupo",
            "value_cop": "COP nominales; solo si no hay IDs duplicados",
        },
        (
            "Valor registrado de contratos firmados, no ingresos del proveedor ni pagos efectivos.",
            "Departamento de la entidad compradora, no lugar de ejecución; etiqueta explícita.",
            "SECOP II no cubre toda la contratación; las revisiones pueden cambiar los valores.",
        ),
    ),
    "procurement-methods": Recipe(
        "procurement-methods",
        "Cómo compra el Estado · SECOP II",
        "jbjy-vk9h",
        ("procurement_method",),
        ("records", "contracts", "value_cop"),
        {
            "records": "filas fuente",
            "contracts": "contratos distintos dentro del grupo",
            "value_cop": "COP nominales; solo si no hay IDs duplicados",
        },
        (
            "Modalidad de contratos firmados; no licitaciones abiertas ni adjudicación futura.",
            "Contratación directa no equivale a irregularidad ni a un juicio de cumplimiento.",
            "Departamento del comprador, no lugar de ejecución; valores nominales, no pagos.",
        ),
    ),
    "procurement-sectors": Recipe(
        "procurement-sectors",
        "Sectores compradores · SECOP II",
        "jbjy-vk9h",
        ("buyer_sector",),
        ("records", "contracts", "value_cop"),
        {
            "records": "filas fuente",
            "contracts": "contratos distintos dentro del grupo",
            "value_cop": "COP nominales; solo si no hay IDs duplicados",
        },
        (
            "Sector del comprador; no CIIU del proveedor ni categoría del producto.",
            "No unir estos nombres con sectores DANE/CIIU sin correspondencia revisada.",
            "Departamento del comprador; contratos y valores nominales, no ventas ni pagos.",
        ),
    ),
}

PROCUREMENT_GROUPS = {
    "public-contracts": ("tipo_de_contrato", "category"),
    "procurement-methods": ("modalidad_de_contratacion", "procurement_method"),
    "procurement-sectors": ("sector", "buyer_sector"),
}


def recipe_request(
    recipe_id: str, department: str, year: int, *, max_year: int | None = None
) -> Recipe:
    if (
        recipe_id not in RECIPES
        or department not in DEPARTMENTS
        or isinstance(year, bool)
        or year not in decision_years(max_year)
    ):
        raise invalid("DECISION_PARAMETERS_INVALID")
    # This source's department labels need a separate verified crosswalk for
    # Bogotá and the archipelago; do not silently assume their spelling.
    return RECIPES[recipe_id]


def query_parameters(
    recipe: Recipe, department: str, year: int, *, max_year: int | None = None
) -> list[tuple[str, str]]:
    ceiling = current_decision_year() if max_year is None else max_year
    if (
        department not in DEPARTMENTS
        or type(year) is not int
        or type(ceiling) is not int
        or not 2021 <= year <= ceiling
    ):
        raise invalid("DECISION_PARAMETERS_INVALID")
    if recipe.recipe_id == "crop-supply":
        dims = "c_digo_del_cultivo,cultivo,estado_f_sico_del_cultivo,ciclo_del_cultivo"
        select = (
            "c_digo_del_cultivo as crop_code,cultivo as crop,"
            "estado_f_sico_del_cultivo as physical_state,ciclo_del_cultivo as cycle,"
            "count(*) as records,sum(producci_n) as production_tonnes,"
            "sum(rea_cosechada) as harvested_hectares,"
            "count(producci_n) as production_count,count(rea_cosechada) as area_count"
        )
        where = f"c_digo_dane_departamento='{department}' AND a_o={year}"
    elif recipe.recipe_id == "tourism-register":
        dims = "categoria,estado_rnt"
        select = (
            "categoria as category,estado_rnt as registration_status,count(*) as records,"
            "count(distinct codigo_rnt) as registrations"
        )
        where = f"cod_dpto={int(department)} AND ano='{year}'"
    elif recipe.recipe_id in PROCUREMENT_GROUPS:
        dims, alias = PROCUREMENT_GROUPS[recipe.recipe_id]
        select = (
            f"{dims} as {alias},count(*) as records,"
            "count(distinct id_contrato) as contracts,sum(valor_del_contrato) as value_cop,"
            "count(valor_del_contrato) as value_count"
        )
        label = "Distrito Capital de Bogotá" if department == "11" else DEPARTMENTS[department]
        where = (
            f"departamento='{label}' AND "
            f"fecha_de_firma >= '{year}-01-01T00:00:00' AND "
            f"fecha_de_firma < '{year + 1}-01-01T00:00:00'"
        )
    else:
        raise invalid("DECISION_RECIPE_UNKNOWN")
    return [
        ("$select", select),
        ("$where", where),
        ("$group", dims),
        ("$order", dims),
        ("$limit", str(MAX_GROUPS + 1)),
    ]


def normalize_rows(recipe: Recipe, payload: object, year: int) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or len(payload) > MAX_GROUPS:
        raise invalid("DECISION_GROUP_BOUND_EXCEEDED")
    rows, seen = [], set()
    completeness = (
        {"production_count": "production_tonnes", "area_count": "harvested_hectares"}
        if recipe.recipe_id == "crop-supply"
        else {"value_count": "value_cop"}
        if recipe.recipe_id in PROCUREMENT_GROUPS
        else {}
    )
    allowed = set(recipe.dimensions + recipe.numbers) | completeness.keys()
    for raw in payload:
        if not isinstance(raw, dict) or set(raw) - allowed:
            raise invalid("DECISION_PROJECTION_SCHEMA_CHANGED")
        row: dict[str, Any] = {"kind": recipe.recipe_id, "year": year}
        for name in recipe.dimensions:
            value = raw.get(name)
            if value is not None and (not isinstance(value, str) or len(value) > 300):
                raise invalid("DECISION_DIMENSION_INVALID")
            row[name] = value
        key = tuple(row[name] for name in recipe.dimensions)
        if key in seen:
            raise invalid("DECISION_DUPLICATE_GRAIN")
        seen.add(key)
        for name in recipe.numbers:
            value = raw.get(name)
            if value is None and name not in {"records", "contracts", "registrations"}:
                row[name] = None
                continue
            try:
                number = float(value)
            except (ValueError, TypeError):
                raise invalid("DECISION_NUMBER_INVALID") from None
            if isinstance(value, bool) or not math.isfinite(number) or number < 0:
                raise invalid("DECISION_NUMBER_INVALID")
            if name in {"records", "contracts", "registrations"}:
                if not number.is_integer() or number > 2**53 - 1:
                    raise invalid("DECISION_COUNT_INVALID")
                row[name] = int(number)
            else:
                row[name] = number
        for distinct in ("contracts", "registrations"):
            if distinct in row and row[distinct] > row["records"]:
                raise invalid("DECISION_DISTINCT_COUNT_INVALID")
        row["warnings"] = []
        for count_field, value_field in completeness.items():
            try:
                count = int(raw[count_field])
            except (KeyError, ValueError, TypeError):
                raise invalid("DECISION_COMPLETENESS_COUNT_INVALID") from None
            if str(count) != str(raw[count_field]) or not 0 <= count <= row["records"]:
                raise invalid("DECISION_COMPLETENESS_COUNT_INVALID")
            row[count_field] = count
            if count != row["records"]:
                row[value_field] = None
                row["warnings"].append(f"INCOMPLETE_{value_field.upper()}_WITHHELD")
        if recipe.recipe_id in PROCUREMENT_GROUPS and row["records"] != row["contracts"]:
            row["value_cop"] = None
            row["warnings"].append("DUPLICATE_OR_MISSING_CONTRACT_ID_VALUE_WITHHELD")
        if recipe.recipe_id == "crop-supply":
            if year in (2021, 2022):
                row["warnings"].append("EVA_2022_METHODOLOGY_BREAK")
            area, tonnes = row["harvested_hectares"], row["production_tonnes"]
            row["yield_t_ha"] = tonnes / area if area and tonnes is not None else None
        rows.append(row)
    return rows


def compare_periods(recipe: Recipe, rows: list[dict[str, Any]], year: int) -> list[dict[str, Any]]:
    # Tourism registration cohorts are not a valid year-over-year stock series.
    if recipe.recipe_id == "tourism-register":
        return []
    previous = {tuple(r[d] for d in recipe.dimensions): r for r in rows if r["year"] == year - 1}
    comparisons = []
    metric = "production_tonnes" if recipe.recipe_id == "crop-supply" else "contracts"
    for row in rows:
        if row["year"] != year:
            continue
        before = (
            previous.get(tuple(row[d] for d in recipe.dimensions))
            if all(row[d] is not None for d in recipe.dimensions)
            else None
        )
        old = before.get(metric) if before else None
        new = row[metric]
        # The exact source's note changes transient-crop basis in 2022. Cycle
        # literals have no reviewed codelist: do not guess which ones are exempt.
        methodology_break = recipe.recipe_id == "crop-supply" and year == 2022
        comparisons.append(
            {
                **{d: row[d] for d in recipe.dimensions},
                "metric": metric,
                "previous_year": year - 1,
                "year": year,
                "previous": old,
                "current": new,
                "change_percent": (
                    (new - old) / old * 100
                    if old and new is not None and not methodology_break
                    else None
                ),
                "comparison_status": "methodology_break"
                if methodology_break
                else "comparable"
                if old and new is not None
                else "missing_or_zero_baseline",
            }
        )
    return comparisons
