"""Retained DANE economic-profile packs: one closed registry, capture DTOs and comparison.

The thirteen code-reviewed projections pin the September 4 aggregate release and its
exact ontology source extensions. The original DANE workbooks are not retained, so a
pack proves the projection bytes, definition and recorded provenance only. Source rows
stay canonical JSON text so browser number formatting cannot rewrite them, and the
single A-minus-B calculation below serves preview, saved views and reports alike.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from cpdi_contracts import (
    ContractViolation,
    GeographyUnit,
    GeographyVersion,
    ResourceLimitExceeded,
)
from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.geo_briefs import MAX_BRIEF_BYTES, BriefModel
from cpdi_contracts.workflows import CreateWorkRequest

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Period = Annotated[str, Field(pattern=r"^[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?$")]
FieldId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")]
DimensionValue = Annotated[str, Field(min_length=1, max_length=300)]
GeographyId = Annotated[str, Field(pattern=r"^geo-divipola-[0-9]{2}(?:[0-9]{3})?$")]
Scope = Literal["department", "municipality", "national"]
ProjectionId = Literal[
    "profile-dane-department-gdp-v2",
    "profile-dane-department-gdp-activity-v1",
    "profile-dane-department-population-v2",
    "profile-dane-department-cenu-v2",
    "profile-dane-department-poverty-v1",
    "profile-dane-department-capital-ipc-v1",
    "profile-dane-municipality-value-added-v1",
    "profile-dane-municipality-ipc-v1",
    "profile-dane-national-geih-comparator-v2",
    "profile-dane-national-ipc-series-v1",
    "profile-dane-national-ipc-snapshot-v1",
    "profile-dane-national-ipc-divisions-v1",
    "profile-dane-national-sipsa-pulse-v2",
]
# One territory's state for a selected period and dimension; absence is never zero.
Availability = Literal["observed", "no_selected_period", "not_published_for_scope", "ambiguous_key"]
ValueStatus = Literal[
    "comparable",
    "single_selection",
    "separate_context",
    "not_comparable",
    "different_parent_denominator",
    "different_basis",
]

PROFILE_SCHEMA_VERSION = "dane-profile-brief/1"
PROFILE_SOURCE_IDENTITY = "dane:dane-profile-brief/1"
PROFILE_CAPABILITY = "dane_profiles"
PROFILE_ARTIFACT_SHA256 = "0586cd8f183240cd78d83574ce2e80a4ca88fd820cbf1f89310695d8d7faf23e"
PROFILE_PROVIDER_VERSION = "dane-decision-backbone-2026-09-04-v2"
PROFILE_GEOGRAPHY_VERSION = "divipola-observed-2024-12-30"
MAX_PROFILE_ROWS = 2000
MAX_SNAPSHOT_BYTES = 393_216
MAX_COMPARISON_ROWS = 4000
MAX_CONTRACT_BYTES = 16_384
MAX_ROW_BYTES = 4096
MAX_GEOGRAPHY_BYTES = 8192
SHARE_OF_PARENT = "department_value_added_share_percent"
_DEPARTMENT_ID_LENGTH = len("geo-divipola-00")


@dataclass(frozen=True)
class Projection:
    label: str
    scope: Scope
    definition_sha256: str
    meaning_sha256: str
    fields: tuple[str, ...]
    # Context is shown per territory but never differenced, ranked or attributed.
    context: bool = False
    period: str = "period"
    dimension: str | None = None
    dimension_label: str | None = None
    # Row columns that must agree before two observations can be subtracted.
    basis: tuple[str, ...] = ()


# Hashes are the exact canonical retained definition and ontology source extension.
# Any change to either, or to the artifact, requires a new reviewed registry entry.
PROJECTIONS: dict[str, Projection] = {
    "profile-dane-department-gdp-v2": Projection(
        "PIB departamental",
        "department",
        "3038bdec2f71b6ffb7dc72e324141fea9d39dc0a7868318344c97f70cc8062de",
        "397be92f5ecf03adb64e1176bf88324c2b917360ba838fb7753289b0f91172c3",
        (
            "current_price_cop_billions",
            "chained_volume_cop_billions",
            "annual_real_growth_percent",
            "current_price_per_capita_cop",
        ),
    ),
    "profile-dane-department-gdp-activity-v1": Projection(
        "Valor agregado por actividad departamental",
        "department",
        "481f16fde09b9b248cef1918c3567128e2189cb265759863c1453d39f2e22d13",
        "1a2804c5eca63f1b52495bb8a2481e10c91e39755f5d1e7ee405560c1bf90c48",
        (
            "current_price_cop_billions",
            "chained_volume_cop_billions",
            "annual_real_growth_percent",
            "department_gdp_share_percent",
        ),
        dimension="activity_code",
        dimension_label="activity_name",
    ),
    "profile-dane-department-population-v2": Projection(
        "Proyecciones departamentales de población",
        "department",
        "1b84f40abd8ef255e2b418826c148c54f1ac7b40405c6794db25da2412ecbe23",
        "fd00083220172f6e2ef8e052768258e40635a10a9a436b3c009b09a3b4f9d9be",
        ("total_population", "urban_population", "rural_population"),
    ),
    "profile-dane-department-cenu-v2": Projection(
        "Unidades económicas CENU 2024",
        "department",
        "4abb8220f0803cc22207955c2ef27830209891bfa0ae6884b628f4b5a59d206f",
        "1caa012bb9c82ad9c6a95e6189c009437ea09d5e1ea340fc0503624a5e177ee4",
        ("business_unit_count", "business_units_per_1000_people"),
        basis=("population_denominator_period", "period_basis"),
    ),
    "profile-dane-department-poverty-v1": Projection(
        "Pobreza e ingreso departamental publicado",
        "department",
        "3f73833db15e3e8a2b4c9d104915321507e5b23996ae263d448f53bdc5204a52",
        "7b7bbf97890f6e9999435531cd80599636f215c686b04fd15176ab18bf94456e",
        (
            "monetary_poverty_percent",
            "extreme_poverty_percent",
            "gini",
            "per_capita_income_cop",
        ),
    ),
    "profile-dane-department-capital-ipc-v1": Projection(
        "IPC de la ciudad capital: contexto municipal",
        "department",
        "e9a457819714607d5aca440767b7ae218d86e28a428295269f9873b2459219fe",
        "e38792080bd71e2df4180bd48065ddd9b5bb13aa7bd471561362de9022809b8f",
        ("monthly_variation_percent",),
        context=True,
    ),
    "profile-dane-municipality-value-added-v1": Projection(
        "Valor agregado municipal, distinto del PIB",
        "municipality",
        "a68c4fec1a532f2d1ada91cf1185aa898c5cd2d8a54c925aa584e627d831136f",
        "57fdb8813e47f7f4a5991187345fd0d2ce0e2096b7519a19740f0bd8cd5e7a97",
        (
            "current_price_cop_billions",
            "primary_activity_cop_billions",
            "secondary_activity_cop_billions",
            "tertiary_activity_cop_billions",
            SHARE_OF_PARENT,
        ),
    ),
    "profile-dane-municipality-ipc-v1": Projection(
        "IPC de la ciudad publicada",
        "municipality",
        "0ef7603f717e2b50db58b46d3a9b91a87a3dcd6ece31ea8a349f10e08a90269d",
        "fc2710252bf4e0b086d8a3ec5f1b02b3a52aae14afef189ea12ec5648933e973",
        ("monthly_variation_percent",),
    ),
    "profile-dane-national-geih-comparator-v2": Projection(
        "Mercado laboral GEIH: contexto nacional",
        "national",
        "ea93a635ec302a0a60512c78dcc9fc64bd956b11ae8c9aaa4c204626c0c9c823",
        "51e691e4332d8427ef923fece19ccb651c047eb5cdbe9a9cc84e29e6d12979b5",
        ("participation_rate_percent", "employment_rate_percent", "unemployment_rate_percent"),
        context=True,
    ),
    "profile-dane-national-ipc-series-v1": Projection(
        "Variación mensual IPC: contexto nacional",
        "national",
        "3bd174885aea4756596e8b029504060b00beecc4be48c22c86bfab60745448ca",
        "52483be4a1038d8a95ac1557a4803c71ced323a2f3bbf15312744264640cf32b",
        ("monthly_variation_percent",),
        context=True,
    ),
    "profile-dane-national-ipc-snapshot-v1": Projection(
        "IPC nacional: ventanas publicadas",
        "national",
        "4cc273f87e5673d366c3cc34be72a44fccf8d7371d5fe37dc4b4b0b2ecd918d3",
        "d8fbe519547f78f366c08c19ae3306feb628e2e517071f22f6e0a826d4e569fb",
        (
            "monthly_variation_percent",
            "year_to_date_variation_percent",
            "annual_variation_percent",
        ),
        context=True,
    ),
    "profile-dane-national-ipc-divisions-v1": Projection(
        "IPC por división de gasto: contexto nacional",
        "national",
        "702076e544d3640549f19efba018dffc0f308eb76b12a0ec2bcdc5990a644934",
        "c59002b95cf9fbce7daf004b37e1217d0b053e0c5660292ed587167d571c2554",
        (
            "weight_percent",
            "monthly_variation_percent",
            "year_to_date_variation_percent",
            "annual_variation_percent",
            "annual_contribution_points",
        ),
        context=True,
        dimension="division",
        dimension_label="division",
    ),
    "profile-dane-national-sipsa-pulse-v2": Projection(
        "SIPSA: señales seleccionadas de mercados coincidentes",
        "national",
        "5203498b0ec5cc6b491a772184915a31c9e23071bdde967bbc75e76b832e2366",
        "be65e309d00c013e989c8a6ce32524f21ed73fd1757a21c061a7a0afde16b49b",
        ("median_market_change_percent", "comparable_markets"),
        context=True,
        period="latest_period",
        dimension="product",
        dimension_label="product",
    ),
}
SIPSA_PROJECTION = "profile-dane-national-sipsa-pulse-v2"
SIPSA_METHOD_KEYS = frozenset(
    {
        "comparable_product_count",
        "latest_observation_count",
        "latest_period",
        "method",
        "unit_caveat",
    }
)

UNIT_LABELS = {
    "COP_1e9_chained_volume": "miles de millones COP, volumen encadenado",
    "COP_1e9_current_prices": "miles de millones COP corrientes",
    "COP_per_person_current_prices": "COP corrientes por persona",
    "coefficient_0_1": "coeficiente entre 0 y 1",
    "economic_units": "unidades económicas",
    "economic_units_per_1000_projected_people": "unidades por 1.000 residentes proyectados",
    "matched_markets": "mercados con ambas observaciones",
    "percent_median_matched_market_change": "% de cambio: mediana de mercados coincidentes",
    "percent_month_over_month": "% mensual",
    "percent_population": "% de población",
    "percent_rate": "%",
    "percent_real_growth": "% de crecimiento real",
    "percent_share": "% de participación",
    "percent_twelve_month": "% anual",
    "percent_weight": "% de ponderación",
    "percent_year_to_date": "% año corrido",
    "percentage_points": "puntos porcentuales",
    "projected_people": "personas proyectadas",
}
# Rates and shares differ in percentage points; every other difference keeps its unit.
DIFFERENCE_UNITS = {
    **UNIT_LABELS,
    **dict.fromkeys(
        (
            "percent_median_matched_market_change",
            "percent_month_over_month",
            "percent_population",
            "percent_rate",
            "percent_real_growth",
            "percent_share",
            "percent_twelve_month",
            "percent_weight",
            "percent_year_to_date",
        ),
        "puntos porcentuales",
    ),
    "coefficient_0_1": "diferencia del coeficiente",
}
FIELD_LABELS = {
    "current_price_cop_billions": "Valor a precios corrientes",
    "chained_volume_cop_billions": "Valor en volumen encadenado",
    "annual_real_growth_percent": "Crecimiento real publicado",
    "current_price_per_capita_cop": "PIB por habitante a precios corrientes",
    "department_gdp_share_percent": "Participación en el PIB del propio departamento",
    "total_population": "Población proyectada total",
    "urban_population": "Población proyectada en cabeceras municipales",
    "rural_population": "Población proyectada en centros poblados y rural disperso",
    "business_unit_count": "Unidades económicas CENU",
    "business_units_per_1000_people": "Densidad sobre población proyectada",
    "monetary_poverty_percent": "Pobreza monetaria",
    "extreme_poverty_percent": "Pobreza monetaria extrema",
    "gini": "Coeficiente de Gini",
    "per_capita_income_cop": "Ingreso por persona de la unidad de gasto",
    "monthly_variation_percent": "Variación mensual",
    "primary_activity_cop_billions": "Valor agregado de actividades primarias",
    "secondary_activity_cop_billions": "Valor agregado de actividades secundarias",
    "tertiary_activity_cop_billions": "Valor agregado de actividades terciarias",
    SHARE_OF_PARENT: "Participación en el valor agregado de su departamento",
    "participation_rate_percent": "Tasa global de participación",
    "employment_rate_percent": "Tasa de ocupación",
    "unemployment_rate_percent": "Tasa de desocupación",
    "year_to_date_variation_percent": "Variación del año corrido",
    "annual_variation_percent": "Variación anual",
    "weight_percent": "Ponderación",
    "annual_contribution_points": "Contribución a la variación anual",
    "median_market_change_percent": "Mediana no ponderada de cambios por mercado",
    "comparable_markets": "Mercados con ambos meses observados",
}
STATUS_LABELS = {
    "comparable": "Comparación descriptiva compatible",
    "single_selection": "Una sola selección",
    "separate_context": "Contexto separado; sin diferencia territorial",
    "not_comparable": "Sin par de valores disponibles; no comparable",
    "different_parent_denominator": "Departamentos de referencia distintos; no se resta",
    "different_basis": "Base de denominador o producto distinta; no se resta",
}
STATE_LABELS = {
    "observed": "Observación publicada",
    "no_selected_period": "Sin observación para este periodo o dimensión",
    "not_published_for_scope": "No publicado para este territorio",
    "ambiguous_key": "Clave duplicada; no se elige un valor",
}
PROFILE_LIMITATIONS = [
    "Se conserva la proyección agregada exacta, no los archivos originales del DANE. "
    "Sus URL, revisiones y hashes son procedencia registrada; no se verificó la fuente "
    "actual.",
    "Cada medida conserva su territorio, periodo, unidad y universo. Los datos ausentes "
    "no son cero ni se sustituyen con otro año, ciudad o promedio nacional.",
    "El contexto nacional y el IPC de capitales se muestran aparte; no son estimaciones "
    "locales. SIPSA describe mercados coincidentes, no un índice nacional ni precios "
    "territoriales.",
    "La comparación descriptiva usa A menos B solo con dimensiones compatibles. "
    "No estima demanda, causalidad, significancia estadística ni conveniencia de inversión.",
    "No se suman tasas, participaciones ni componentes de volumen encadenado. Los importes "
    "corrientes no miden crecimiento real y la GEIH conserva posibles rupturas "
    "metodológicas.",
    "Completa significa completa para la selección declarada, no para todos los datos "
    "del DANE. El corte de periodos no demuestra qué información se conocía en esa fecha.",
]
_PERIODS = {"year": re.compile(r"^[0-9]{4}$"), "month": re.compile(r"^[0-9]{4}-(?:0[1-9]|1[0-2])$")}
_BOUND_CODES = ("PROFILE_BRIEF_ROWS_EXCEEDED", "PROFILE_BRIEF_BYTES_EXCEEDED")


def profile_failure(error: ValueError) -> ContractViolation:
    """The one public mapping of a refused capture; a bound never truncates a selection."""

    if any(code in str(error) for code in _BOUND_CODES):
        return ResourceLimitExceeded(
            "The selected profile exceeds the retained evidence bounds; choose fewer "
            "periods or groups.",
            code="PROFILE_BRIEF_BOUND_EXCEEDED",
        )
    return ContractViolation(
        "The selected profile groups, periods or territories are not compatible.",
        code="PROFILE_BRIEF_SELECTION_INVALID",
    )


def geography_level(geography_id: str) -> str:
    return "department" if len(geography_id) == _DEPARTMENT_ID_LENGTH else "municipality"


def expected_groups(level: str) -> list[str]:
    """All projections served at one DIVIPOLA level, in registry order."""

    return [key for key, spec in PROJECTIONS.items() if spec.scope in {level, "national"}]


def canonical_text(text: str, maximum: int):
    if len(text.encode("utf-8")) > maximum:
        raise ValueError("PROFILE_BRIEF_BYTES_EXCEEDED")
    value = json.loads(text)
    if canonical_json_dumps(value) != text:
        raise ValueError("PROFILE_BRIEF_JSON_INVALID")
    return value


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reviewed_contract(projection_id: str, definition_json: str, meaning_json: str):
    """Exact reviewed definition and meaning; both hashes are checked before parsing."""

    spec = PROJECTIONS[projection_id]
    if (text_sha256(definition_json), text_sha256(meaning_json)) != (
        spec.definition_sha256,
        spec.meaning_sha256,
    ):
        raise ValueError("PROFILE_BRIEF_CONTRACT_CHANGED")
    return (
        canonical_text(definition_json, MAX_CONTRACT_BYTES),
        canonical_text(meaning_json, MAX_CONTRACT_BYTES),
    )


class ProfileMeasure(BriefModel):
    field: FieldId
    label: Text
    unit: Text
    difference_unit: Text
    nullable: bool


def profile_measures(meaning: dict) -> list[ProfileMeasure]:
    return [
        ProfileMeasure(
            field=item["source"],
            label=FIELD_LABELS[item["source"]],
            unit=UNIT_LABELS[item["unit"]],
            difference_unit=DIFFERENCE_UNITS[item["unit"]],
            nullable=item["nullable"],
        )
        for item in meaning["fields"]
        if item["measure_identity"] is not None
    ]


class ProfileDimension(BriefModel):
    value: DimensionValue
    label: Text


def _key_order(key: tuple[str, str | None]) -> tuple[str, str]:
    return key[0], key[1] or ""


class ProfileGroupCatalog(BriefModel):
    """Reviewed descriptor of one projection for one territory, before any selection."""

    projection_id: ProjectionId
    label: Text
    serving_scope: Scope
    statistical_scope: Text
    definition_sha256: Digest
    meaning_sha256: Digest
    supplement_sha256: Digest
    measures: Annotated[list[ProfileMeasure], Field(min_length=1, max_length=10)]
    periods: Annotated[list[Period], Field(max_length=400)]
    dimensions: Annotated[list[ProfileDimension], Field(max_length=32)]
    # This territory's observation keys; none at all means "not published here".
    observations: Annotated[
        list[tuple[Period, DimensionValue | None]], Field(max_length=MAX_PROFILE_ROWS)
    ]

    @model_validator(mode="after")
    def reviewed(self) -> Self:
        spec = PROJECTIONS[self.projection_id]
        values = [item.value for item in self.dimensions]
        if (
            (self.label, self.serving_scope, self.definition_sha256, self.meaning_sha256)
            != (spec.label, spec.scope, spec.definition_sha256, spec.meaning_sha256)
            or tuple(item.field for item in self.measures) != spec.fields
            or self.periods != sorted(set(self.periods))
            or values != sorted(set(values))
            # A cutoff before any observation leaves a dimensioned group with no options.
            or (bool(values) if spec.dimension is None else bool(self.periods) and not values)
            or self.observations != sorted(self.observations, key=_key_order)
            or any(
                period not in self.periods
                or (dimension is None) != (spec.dimension is None)
                or (dimension is not None and dimension not in values)
                for period, dimension in self.observations
            )
        ):
            raise ValueError("PROFILE_BRIEF_CATALOG_INVALID")
        return self


class ProfileCatalog(BriefModel):
    schema_version: Literal["dane-profile-catalog/1"] = "dane-profile-catalog/1"
    provider_version: Literal[PROFILE_PROVIDER_VERSION] = PROFILE_PROVIDER_VERSION
    artifact_sha256: Literal[PROFILE_ARTIFACT_SHA256] = PROFILE_ARTIFACT_SHA256
    geography: GeographyUnit
    geography_version_json: Annotated[str, Field(min_length=2, max_length=MAX_GEOGRAPHY_BYTES)]
    as_of: date | None
    groups: Annotated[list[ProfileGroupCatalog], Field(min_length=7, max_length=11)]
    limitations: list[Text]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        version = GeographyVersion.model_validate(
            canonical_text(self.geography_version_json, MAX_GEOGRAPHY_BYTES)
        )
        if (
            self.geography.scheme != "DIVIPOLA"
            or self.geography.level != geography_level(self.geography.geography_id)
            or self.geography.geography_version_id != PROFILE_GEOGRAPHY_VERSION
            or version.geography_version_id != PROFILE_GEOGRAPHY_VERSION
            or [item.projection_id for item in self.groups] != expected_groups(self.geography.level)
            or self.limitations != PROFILE_LIMITATIONS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("PROFILE_BRIEF_CATALOG_INVALID")
        return self

    def group(self, projection_id: str) -> ProfileGroupCatalog:
        for item in self.groups:
            if item.projection_id == projection_id:
                return item
        raise ValueError("PROFILE_BRIEF_SELECTION_INVALID")

    @classmethod
    def build(cls, **values):
        body = dict(
            schema_version="dane-profile-catalog/1",
            provider_version=PROFILE_PROVIDER_VERSION,
            artifact_sha256=PROFILE_ARTIFACT_SHA256,
            limitations=PROFILE_LIMITATIONS,
            **values,
        )
        return cls(**body, sha256=canonical_json_hash(body))


class ProfileSelection(BriefModel):
    label: Annotated[str, Field(min_length=1, max_length=120)]
    geography_id: GeographyId
    as_of: date | None
    catalog_sha256: Digest


class ProfileGroupSelection(BriefModel):
    """Explicit fields, periods and dimensions; nothing defaults to a latest year."""

    projection_id: ProjectionId
    fields: Annotated[list[FieldId], Field(min_length=1, max_length=10)]
    periods: Annotated[list[Period], Field(min_length=1, max_length=400)]
    dimensions: Annotated[list[DimensionValue], Field(max_length=32)]

    @model_validator(mode="after")
    def canonical(self) -> Self:
        spec = PROJECTIONS[self.projection_id]
        if (
            self.fields != [field for field in spec.fields if field in self.fields]
            or len(set(self.fields)) != len(self.fields)
            or self.periods != sorted(set(self.periods))
            or self.dimensions != sorted(set(self.dimensions))
            or bool(self.dimensions) != (spec.dimension is not None)
        ):
            raise ValueError("PROFILE_BRIEF_SELECTION_INVALID")
        return self


class ProfileBriefRequest(BriefModel):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Text
    selections: Annotated[list[ProfileSelection], Field(min_length=1, max_length=2)]
    groups: Annotated[list[ProfileGroupSelection], Field(min_length=1, max_length=11)]

    @model_validator(mode="after")
    def explicit_scope(self) -> Self:
        levels = {geography_level(item.geography_id) for item in self.selections}
        chosen = [item.projection_id for item in self.groups]
        if (
            len(levels) != 1
            or len({item.geography_id for item in self.selections}) != len(self.selections)
            or len({item.label for item in self.selections}) != len(self.selections)
            or len({item.as_of for item in self.selections}) != 1
            or chosen != [key for key in expected_groups(levels.pop()) if key in chosen]
        ):
            raise ValueError("PROFILE_BRIEF_SELECTION_INVALID")
        return self


def _typed(value, logical_type: str) -> bool:
    if logical_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if logical_type == "decimal":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if logical_type in _PERIODS:
        return isinstance(value, str) and bool(_PERIODS[logical_type].fullmatch(value))
    return logical_type == "string" and isinstance(value, str) and 0 < len(value) <= 1000


class ProfileGroupSnapshot(BriefModel):
    projection_id: ProjectionId
    definition_json: Annotated[str, Field(min_length=2, max_length=MAX_CONTRACT_BYTES)]
    meaning_json: Annotated[str, Field(min_length=2, max_length=MAX_CONTRACT_BYTES)]
    supplement_json: Annotated[str, Field(min_length=2, max_length=MAX_CONTRACT_BYTES)]
    rows_json: Annotated[
        list[Annotated[str, Field(min_length=2, max_length=MAX_ROW_BYTES)]],
        Field(max_length=MAX_PROFILE_ROWS),
    ]
    rows_sha256: Digest

    def contract(self) -> tuple[dict, dict]:
        return reviewed_contract(self.projection_id, self.definition_json, self.meaning_json)

    def supplement(self) -> dict:
        value = canonical_text(self.supplement_json, MAX_CONTRACT_BYTES)
        if self.projection_id != SIPSA_PROJECTION:
            if value != {}:
                raise ValueError("PROFILE_BRIEF_SUPPLEMENT_INVALID")
        elif (
            set(value) != SIPSA_METHOD_KEYS
            or not all(
                _typed(value[key], "integer")
                for key in ("comparable_product_count", "latest_observation_count")
            )
            or not _typed(value["latest_period"], "month")
            or not all(_typed(value[key], "string") for key in ("method", "unit_caveat"))
        ):
            raise ValueError("PROFILE_BRIEF_SIPSA_METHOD_REQUIRED")
        return value

    def rows(self) -> list[dict]:
        """Validated source rows; each numeric token is parsed exactly as a Decimal."""

        definition, _meaning = self.contract()
        columns = {item["name"]: item for item in definition["columns"]}
        if canonical_json_hash(self.rows_json) != self.rows_sha256:
            raise ValueError("PROFILE_BRIEF_ROWS_INVALID")
        parsed = []
        for text in self.rows_json:
            row = canonical_text(text, MAX_ROW_BYTES)
            # A missing nullable key and an explicit null both remain unavailable.
            if (
                not isinstance(row, dict)
                or set(row) - set(columns)
                or any(
                    not (row.get(name) is None and column["nullable"])
                    and not _typed(row.get(name), column["logical_type"])
                    for name, column in columns.items()
                )
            ):
                raise ValueError("PROFILE_BRIEF_ROW_INVALID")
            parsed.append(json.loads(text, parse_float=Decimal))
        return parsed

    def indexed(self) -> dict[tuple[str, str | None], list[dict]]:
        spec = PROJECTIONS[self.projection_id]
        index: dict[tuple[str, str | None], list[dict]] = {}
        for row in self.rows():
            key = (row[spec.period], row[spec.dimension] if spec.dimension else None)
            index.setdefault(key, []).append(row)
        return index

    def keys(self) -> list[tuple[str, str | None]]:
        return sorted(
            (key for key, rows in self.indexed().items() for _row in rows), key=_key_order
        )

    @model_validator(mode="after")
    def integrity(self) -> Self:
        self.supplement()
        self.rows()
        return self


def _matches(catalog: ProfileGroupCatalog, group: ProfileGroupSnapshot) -> bool:
    """A captured group agrees with the territory descriptor it was reviewed under."""

    definition, meaning = group.contract()
    spec = PROJECTIONS[group.projection_id]
    return (
        catalog.projection_id == group.projection_id
        and definition["metric_version_id"] == meaning["metric_version_id"] == group.projection_id
        and definition["scope"] == meaning["serving_scope"] == spec.scope
        and meaning["statistical_scope"] == catalog.statistical_scope
        and meaning["provider_artifact_sha256"] == PROFILE_ARTIFACT_SHA256
        and meaning["geography_version_id"] == PROFILE_GEOGRAPHY_VERSION
        and catalog.measures == profile_measures(meaning)
        and text_sha256(group.supplement_json) == catalog.supplement_sha256
        and set(group.keys()) <= set(catalog.observations)
    )


class ProfileSnapshot(BriefModel):
    selector: ProfileSelection
    catalog: ProfileCatalog
    groups: Annotated[list[ProfileGroupSnapshot], Field(max_length=11)]

    @model_validator(mode="after")
    def binding(self) -> Self:
        names = [item.projection_id for item in self.groups]
        if (
            self.selector.catalog_sha256 != self.catalog.sha256
            or self.selector.geography_id != self.catalog.geography.geography_id
            or self.selector.as_of != self.catalog.as_of
            or names
            != [key for key in expected_groups(self.catalog.geography.level) if key in names]
            or not all(
                _matches(self.catalog.group(item.projection_id), item) for item in self.groups
            )
        ):
            raise ValueError("PROFILE_BRIEF_SNAPSHOT_INVALID")
        if len(canonical_json_dumps(self).encode("utf-8")) > MAX_SNAPSHOT_BYTES:
            raise ValueError("PROFILE_BRIEF_BYTES_EXCEEDED")
        return self


class ProfileValue(BriefModel):
    field: FieldId
    left: str | None
    right: str | None
    difference: str | None
    status: ValueStatus


class ProfileRow(BriefModel):
    projection_id: ProjectionId
    period: Period
    dimension: DimensionValue | None
    left_state: Availability
    right_state: Availability | None
    values: Annotated[list[ProfileValue], Field(min_length=1, max_length=10)]


def _observation(catalog: ProfileGroupCatalog, index: dict, key) -> tuple[str, dict | None]:
    if not catalog.observations:
        return "not_published_for_scope", None
    rows = index.get(key, [])
    if not rows:
        return "no_selected_period", None
    if len(rows) > 1:
        return "ambiguous_key", None
    return "observed", rows[0]


def _number(row: dict | None, field: str) -> Decimal | None:
    value = None if row is None else row.get(field)
    return None if value is None else Decimal(value)


def _value(spec: Projection, field: str, sides, parents_differ: bool) -> ProfileValue:
    left_row = sides[0][1]
    right_row = sides[1][1] if len(sides) == 2 else None
    left, right = _number(left_row, field), _number(right_row, field)
    if spec.context:
        status = "separate_context"
    elif len(sides) == 1:
        status = "single_selection"
    elif field == SHARE_OF_PARENT and parents_differ:
        # Shares of different departmental totals are retained, never subtracted.
        status = "different_parent_denominator"
    elif left is None or right is None:
        status = "not_comparable"
    elif any(left_row.get(name) != right_row.get(name) for name in spec.basis):
        status = "different_basis"
    else:
        status = "comparable"
    difference = None
    if status == "comparable":
        with localcontext() as exact:
            exact.prec = 60
            difference = str(left - right)
    return ProfileValue(
        field=field,
        left=None if left is None else str(left),
        right=None if right is None else str(right),
        difference=difference,
        status=status,
    )


def profile_rows(
    request: ProfileBriefRequest,
    snapshots: list[ProfileSnapshot],
    national_context: list[ProfileGroupSnapshot],
) -> list[ProfileRow]:
    """The single A-minus-B owner. National context is evaluated once, without a B side."""

    first = snapshots[0].catalog
    if any(
        (item.catalog.geography.level, item.catalog.geography.geography_version_id)
        != (first.geography.level, first.geography.geography_version_id)
        or item.catalog.as_of != first.as_of
        for item in snapshots[1:]
    ):
        raise ValueError("PROFILE_BRIEF_COMPARISON_INCOMPATIBLE")
    parents_differ = len(snapshots) == 2 and (
        snapshots[0].catalog.geography.parent_geography_id
        != snapshots[1].catalog.geography.parent_geography_id
    )
    national = {item.projection_id: item for item in national_context}
    local = [{group.projection_id: group for group in item.groups} for item in snapshots]
    output = []
    for selected in request.groups:
        key, spec = selected.projection_id, PROJECTIONS[selected.projection_id]
        sources = (
            [(first, national.get(key))]
            if spec.scope == "national"
            else [
                (item.catalog, groups.get(key))
                for item, groups in zip(snapshots, local, strict=True)
            ]
        )
        if any(group is None for _catalog, group in sources):
            raise ValueError("PROFILE_BRIEF_SELECTION_INVALID")
        indexes = [(catalog.group(key), group.indexed()) for catalog, group in sources]
        for period in selected.periods:
            for dimension in selected.dimensions or [None]:
                sides = [
                    _observation(catalog, index, (period, dimension)) for catalog, index in indexes
                ]
                output.append(
                    ProfileRow(
                        projection_id=selected.projection_id,
                        period=period,
                        dimension=dimension,
                        left_state=sides[0][0],
                        right_state=sides[1][0] if len(sides) == 2 else None,
                        values=[
                            _value(spec, field, sides, parents_differ) for field in selected.fields
                        ],
                    )
                )
                if len(output) > MAX_COMPARISON_ROWS:
                    raise ValueError("PROFILE_BRIEF_ROWS_EXCEEDED")
    return output


def selected_keys(catalog: ProfileGroupCatalog, selected: ProfileGroupSelection) -> list:
    """The exact observation keys a complete capture of this selection contains."""

    if not set(selected.periods) <= set(catalog.periods) or not set(selected.dimensions) <= {
        item.value for item in catalog.dimensions
    }:
        raise ValueError("PROFILE_BRIEF_SELECTION_INVALID")
    return [
        (period, dimension)
        for period, dimension in catalog.observations
        if period in selected.periods and (dimension is None or dimension in selected.dimensions)
    ]


class ProfileBrief(BriefModel):
    schema_version: Literal["dane-profile-brief/1"] = PROFILE_SCHEMA_VERSION
    tenant_id: Annotated[str, Field(min_length=1, max_length=160)]
    principal_id: Annotated[str, Field(min_length=1, max_length=160)]
    request: ProfileBriefRequest
    snapshots: Annotated[list[ProfileSnapshot], Field(min_length=1, max_length=2)]
    national_context: Annotated[list[ProfileGroupSnapshot], Field(max_length=5)]
    rows: Annotated[list[ProfileRow], Field(max_length=MAX_COMPARISON_ROWS)]
    limitations: list[Text]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        national = [
            item.projection_id
            for item in self.request.groups
            if PROJECTIONS[item.projection_id].scope == "national"
        ]
        local = [
            item.projection_id for item in self.request.groups if item.projection_id not in national
        ]
        if (
            [item.selector for item in self.snapshots] != self.request.selections
            or any(
                [group.projection_id for group in item.groups] != local for item in self.snapshots
            )
            or [item.projection_id for item in self.national_context] != national
            or not all(
                _matches(item.catalog.group(group.projection_id), group)
                for item in self.snapshots
                for group in self.national_context
            )
        ):
            raise ValueError("PROFILE_BRIEF_INTEGRITY_INVALID")
        occurrences = 0
        for item in self.snapshots:
            captured = {
                group.projection_id: group for group in [*item.groups, *self.national_context]
            }
            for selected in self.request.groups:
                group = captured[selected.projection_id]
                # Complete within the declared selection: no unselected or missing row.
                if group.keys() != selected_keys(item.catalog.group(group.projection_id), selected):
                    raise ValueError("PROFILE_BRIEF_ROWS_INVALID")
                occurrences += len(group.rows_json)
        if occurrences > MAX_PROFILE_ROWS:
            raise ValueError("PROFILE_BRIEF_ROWS_EXCEEDED")
        if (
            self.rows != profile_rows(self.request, self.snapshots, self.national_context)
            or self.limitations != PROFILE_LIMITATIONS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("PROFILE_BRIEF_INTEGRITY_INVALID")
        if len(canonical_json_dumps(self).encode("utf-8")) > MAX_BRIEF_BYTES:
            raise ValueError("PROFILE_BRIEF_BYTES_EXCEEDED")
        return self

    @classmethod
    def build(cls, request, captured: list[ProfileSnapshot], tenant_id: str, principal_id: str):
        """Retain byte-identical national context once, outside both territories."""

        def national(item):
            return [g for g in item.groups if PROJECTIONS[g.projection_id].scope == "national"]

        context = national(captured[0])
        if any(national(item) != context for item in captured[1:]):
            raise ValueError("PROFILE_BRIEF_NATIONAL_BINDING_INVALID")
        snapshots = [
            ProfileSnapshot(
                selector=item.selector,
                catalog=item.catalog,
                groups=[g for g in item.groups if g not in context],
            )
            for item in captured
        ]
        body = dict(
            schema_version=PROFILE_SCHEMA_VERSION,
            tenant_id=tenant_id,
            principal_id=principal_id,
            request=request.model_dump(mode="json"),
            snapshots=[item.model_dump(mode="json") for item in snapshots],
            national_context=[item.model_dump(mode="json") for item in context],
            rows=[row.model_dump(mode="json") for row in profile_rows(request, snapshots, context)],
            limitations=PROFILE_LIMITATIONS,
        )
        return cls(**body, sha256=canonical_json_hash(body))


def profile_scope_label(brief: ProfileBrief) -> str:
    """The saved case geography names exactly the reviewed territories, A then B."""

    return " · ".join(
        f"{item.catalog.geography.name} ({item.catalog.geography.code})" for item in brief.snapshots
    )


class CreateProfileBriefWorkRequest(CreateWorkRequest):
    kind: Literal["market"] = "market"
    profile_brief: ProfileBriefRequest
    preview_sha256: Digest

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            self.title != self.profile_brief.title
            or self.content.scope.question != self.profile_brief.question
            or self.market_query
            or self.market_family
            or self.candidate_ids
            or self.opportunity_case_id is not None
        ):
            raise ValueError("PROFILE_BRIEF_WORK_SCOPE_INVALID")
        return self
