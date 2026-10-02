"""Exact retained DANE profile packs; no R1 serializer or source inference changes.

The thirteen code-reviewed identities below pin the existing normalized projection
and ontology contracts. Original workbook bytes are not available to this lane.
Canonical source JSON stays text so browser numeric formatting cannot rewrite it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from cpdi_contracts import GeographyUnit, GeographyVersion
from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.geo_briefs import MAX_BRIEF_BYTES, BriefModel
from cpdi_contracts.workflows import CreateWorkRequest

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Period = Annotated[str, Field(pattern=r"^[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?$")]
FieldId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")]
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
PROFILE_ARTIFACT_SHA256 = "0586cd8f183240cd78d83574ce2e80a4ca88fd820cbf1f89310695d8d7faf23e"
PROFILE_PROVIDER_VERSION = "dane-decision-backbone-2026-09-04-v2"
PROFILE_GEOGRAPHY_VERSION = "divipola-observed-2024-12-30"
PROFILE_CAPABILITY = "dane_profiles"
MAX_PROFILE_BYTES = 393_216
MAX_PROFILE_ROWS = 2000


@dataclass(frozen=True)
class Projection:
    label: str
    definition_sha256: str
    meaning_sha256: str
    dimension: str | None = None
    dimension_label: str | None = None
    period: str = "period"


# Hashes are the exact retained definition and source_extensions records in the
# reviewed September 4 projection. A new source revision requires explicit review.
PROJECTIONS: dict[str, Projection] = {
    "profile-dane-department-gdp-v2": Projection(
        "PIB departamental",
        "3038bdec2f71b6ffb7dc72e324141fea9d39dc0a7868318344c97f70cc8062de",
        "397be92f5ecf03adb64e1176bf88324c2b917360ba838fb7753289b0f91172c3",
    ),
    "profile-dane-department-gdp-activity-v1": Projection(
        "Valor agregado por actividad departamental",
        "481f16fde09b9b248cef1918c3567128e2189cb265759863c1453d39f2e22d13",
        "1a2804c5eca63f1b52495bb8a2481e10c91e39755f5d1e7ee405560c1bf90c48",
        "activity_code", "activity_name",
    ),
    "profile-dane-department-population-v2": Projection(
        "Proyecciones departamentales de población",
        "1b84f40abd8ef255e2b418826c148c54f1ac7b40405c6794db25da2412ecbe23",
        "fd00083220172f6e2ef8e052768258e40635a10a9a436b3c009b09a3b4f9d9be",
    ),
    "profile-dane-department-cenu-v2": Projection(
        "Unidades económicas CENU 2024",
        "4abb8220f0803cc22207955c2ef27830209891bfa0ae6884b628f4b5a59d206f",
        "1caa012bb9c82ad9c6a95e6189c009437ea09d5e1ea340fc0503624a5e177ee4",
    ),
    "profile-dane-department-poverty-v1": Projection(
        "Pobreza e ingreso departamental publicado",
        "3f73833db15e3e8a2b4c9d104915321507e5b23996ae263d448f53bdc5204a52",
        "7b7bbf97890f6e9999435531cd80599636f215c686b04fd15176ab18bf94456e",
    ),
    "profile-dane-department-capital-ipc-v1": Projection(
        "IPC de la ciudad capital: contexto municipal",
        "e9a457819714607d5aca440767b7ae218d86e28a428295269f9873b2459219fe",
        "e38792080bd71e2df4180bd48065ddd9b5bb13aa7bd471561362de9022809b8f",
    ),
    "profile-dane-municipality-value-added-v1": Projection(
        "Valor agregado municipal, distinto del PIB",
        "a68c4fec1a532f2d1ada91cf1185aa898c5cd2d8a54c925aa584e627d831136f",
        "57fdb8813e47f7f4a5991187345fd0d2ce0e2096b7519a19740f0bd8cd5e7a97",
    ),
    "profile-dane-municipality-ipc-v1": Projection(
        "IPC de la ciudad publicada",
        "0ef7603f717e2b50db58b46d3a9b91a87a3dcd6ece31ea8a349f10e08a90269d",
        "fc2710252bf4e0b086d8a3ec5f1b02b3a52aae14afef189ea12ec5648933e973",
    ),
    "profile-dane-national-geih-comparator-v2": Projection(
        "Mercado laboral GEIH: contexto nacional",
        "ea93a635ec302a0a60512c78dcc9fc64bd956b11ae8c9aaa4c204626c0c9c823",
        "51e691e4332d8427ef923fece19ccb651c047eb5cdbe9a9cc84e29e6d12979b5",
    ),
    "profile-dane-national-ipc-series-v1": Projection(
        "Variación mensual IPC: contexto nacional",
        "3bd174885aea4756596e8b029504060b00beecc4be48c22c86bfab60745448ca",
        "52483be4a1038d8a95ac1557a4803c71ced323a2f3bbf15312744264640cf32b",
    ),
    "profile-dane-national-ipc-snapshot-v1": Projection(
        "IPC nacional: ventanas publicadas",
        "4cc273f87e5673d366c3cc34be72a44fccf8d7371d5fe37dc4b4b0b2ecd918d3",
        "d8fbe519547f78f366c08c19ae3306feb628e2e517071f22f6e0a826d4e569fb",
    ),
    "profile-dane-national-ipc-divisions-v1": Projection(
        "IPC por división de gasto: contexto nacional",
        "702076e544d3640549f19efba018dffc0f308eb76b12a0ec2bcdc5990a644934",
        "c59002b95cf9fbce7daf004b37e1217d0b053e0c5660292ed587167d571c2554",
        "division", "division",
    ),
    "profile-dane-national-sipsa-pulse-v2": Projection(
        "SIPSA: señales seleccionadas de mercados coincidentes",
        "5203498b0ec5cc6b491a772184915a31c9e23071bdde967bbc75e76b832e2366",
        "be65e309d00c013e989c8a6ce32524f21ed73fd1757a21c061a7a0afde16b49b",
        "product", "product", "latest_period",
    ),
}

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
    "department_value_added_share_percent": "Participación en el valor agregado departamental",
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
PROFILE_LIMITATIONS = [
    "Se conserva la proyección agregada exacta, no los archivos originales del DANE. "
    "Sus URL, revisiones y hashes son procedencia registrada; no se verificó la fuente actual.",
    "Cada medida conserva su territorio, periodo, unidad y universo. Los datos ausentes "
    "no son cero ni se sustituyen con otro año, ciudad o promedio nacional.",
    "El contexto nacional y el IPC de capitales se muestran aparte; no son estimaciones locales. "
    "SIPSA describe mercados coincidentes, no un índice nacional ni precios territoriales.",
    "La comparación descriptiva usa A menos B solo con dimensiones compatibles. "
    "No estima demanda, causalidad, significancia estadística ni conveniencia de inversión.",
    "No se suman tasas, participaciones o componentes de volumen encadenado. "
    "Los importes corrientes no miden crecimiento real y GEIH conserva posibles rupturas metodológicas.",
    "Completa significa completa para la selección declarada, no para todos los datos "
    "del DANE. El corte de periodos no demuestra qué información se conocía en esa fecha.",
]


def canonical_record(text: str, maximum: int = MAX_PROFILE_BYTES):
    if len(text.encode()) > maximum:
        raise ValueError("PROFILE_BRIEF_BYTES_EXCEEDED")
    value = json.loads(text)
    if canonical_json_dumps(value) != text:
        raise ValueError("PROFILE_BRIEF_JSON_INVALID")
    return value


def text_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def reviewed_records(projection_id: str, definition_json: str, meaning_json: str):
    spec = PROJECTIONS[projection_id]
    if (
        text_digest(definition_json) != spec.definition_sha256
        or text_digest(meaning_json) != spec.meaning_sha256
    ):
        raise ValueError("PROFILE_BRIEF_CONTRACT_CHANGED")
    return canonical_record(definition_json), canonical_record(meaning_json)


class ProfileMeasure(BriefModel):
    field: FieldId
    label: Text
    unit: Text
    difference_unit: Text
    nullable: bool


def profile_measures(meaning: dict) -> list[ProfileMeasure]:
    return [
        ProfileMeasure(
            field=field["source"], label=FIELD_LABELS[field["source"]],
            unit=UNIT_LABELS[field["unit"]],
            difference_unit="puntos porcentuales"
            if field["unit"].startswith("percent_") else UNIT_LABELS[field["unit"]],
            nullable=field["nullable"],
        )
        for field in meaning["fields"] if field["measure_identity"] is not None
    ]


class ProfileDimension(BriefModel):
    value: Text
    label: Text


class ProfileRowIdentity(BriefModel):
    period: Period
    dimension: Text | None
    sha256: Digest


class ProfileGroupCatalog(BriefModel):
    projection_id: ProjectionId
    label: Text
    serving_scope: Literal["department", "municipality", "national"]
    statistical_scope: Text
    definition_sha256: Digest
    meaning_sha256: Digest
    measures: Annotated[list[ProfileMeasure], Field(min_length=1, max_length=10)]
    periods: Annotated[list[Period], Field(max_length=400)]
    dimensions: Annotated[list[ProfileDimension], Field(max_length=32)]
    available_rows: Annotated[int, Field(ge=0, le=MAX_PROFILE_ROWS)]
    row_identities: Annotated[list[ProfileRowIdentity], Field(max_length=MAX_PROFILE_ROWS)]
    supplement_sha256: Digest

    @model_validator(mode="after")
    def reviewed(self) -> Self:
        spec = PROJECTIONS[self.projection_id]
        if (
            (self.label, self.definition_sha256, self.meaning_sha256)
            != (spec.label, spec.definition_sha256, spec.meaning_sha256)
            or len({m.field for m in self.measures}) != len(self.measures)
            or self.periods != sorted(set(self.periods))
            or len({d.value for d in self.dimensions}) != len(self.dimensions)
            or (bool(self.dimensions) != bool(spec.dimension))
            or self.available_rows != len(self.row_identities)
            or any(r.period not in self.periods or (spec.dimension and r.dimension not in {d.value for d in self.dimensions}) for r in self.row_identities)
        ):
            raise ValueError("PROFILE_BRIEF_CATALOG_INVALID")
        return self


class ProfileCatalog(BriefModel):
    schema_version: Literal["dane-profile-catalog/1"] = "dane-profile-catalog/1"
    provider_version: Literal[PROFILE_PROVIDER_VERSION] = PROFILE_PROVIDER_VERSION
    artifact_sha256: Literal[PROFILE_ARTIFACT_SHA256] = PROFILE_ARTIFACT_SHA256
    geography: GeographyUnit
    geography_version_json: Annotated[str, Field(max_length=65_536)]
    as_of: date | None
    groups: Annotated[list[ProfileGroupCatalog], Field(min_length=1, max_length=13)]
    limitations: list[Text]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        version = GeographyVersion.model_validate(canonical_record(self.geography_version_json, 65_536))
        if (
            self.geography.scheme != "DIVIPOLA"
            or self.geography.level not in {"department", "municipality"}
            or self.geography.geography_version_id != PROFILE_GEOGRAPHY_VERSION
            or version.geography_version_id != self.geography.geography_version_id
            or len({g.projection_id for g in self.groups}) != len(self.groups)
            or any(g.serving_scope not in {self.geography.level, "national"} for g in self.groups)
            or self.limitations != PROFILE_LIMITATIONS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("PROFILE_BRIEF_CATALOG_INVALID")
        return self

    @classmethod
    def build(cls, **values):
        body = dict(schema_version="dane-profile-catalog/1", provider_version=PROFILE_PROVIDER_VERSION,
                    artifact_sha256=PROFILE_ARTIFACT_SHA256, limitations=PROFILE_LIMITATIONS, **values)
        return cls(**body, sha256=canonical_json_hash(body))


class ProfileSelection(BriefModel):
    label: Annotated[str, Field(min_length=1, max_length=120)]
    geography_id: Annotated[str, Field(pattern=r"^geo-divipola-[0-9]{2}(?:[0-9]{3})?$")]
    as_of: date | None
    catalog_sha256: Digest


class ProfileGroupSelection(BriefModel):
    projection_id: ProjectionId
    fields: Annotated[list[FieldId], Field(min_length=1, max_length=10)]
    periods: Annotated[list[Period], Field(min_length=1, max_length=400)]
    dimensions: Annotated[list[Text], Field(max_length=32)]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if any(len(value) != len(set(value)) for value in (self.fields, self.periods, self.dimensions)):
            raise ValueError("PROFILE_BRIEF_SELECTION_DUPLICATE")
        if bool(self.dimensions) != bool(PROJECTIONS[self.projection_id].dimension):
            raise ValueError("PROFILE_BRIEF_DIMENSION_REQUIRED")
        return self


class ProfileBriefRequest(BriefModel):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Text
    selections: Annotated[list[ProfileSelection], Field(min_length=1, max_length=2)]
    groups: Annotated[list[ProfileGroupSelection], Field(min_length=1, max_length=13)]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if (
            len({s.geography_id for s in self.selections}) != len(self.selections)
            or len({s.label for s in self.selections}) != len(self.selections)
            or len({g.projection_id for g in self.groups}) != len(self.groups)
        ):
            raise ValueError("PROFILE_BRIEF_SELECTION_DUPLICATE")
        return self


class ProfileGroupSnapshot(BriefModel):
    projection_id: ProjectionId
    definition_json: Annotated[str, Field(max_length=16_384)]
    meaning_json: Annotated[str, Field(max_length=32_768)]
    rows_json: Annotated[list[Annotated[str, Field(max_length=16_384)]], Field(max_length=MAX_PROFILE_ROWS)]
    rows_sha256: Digest
    supplement_json: Annotated[str, Field(max_length=8192)]

    def records(self):
        definition, meaning = reviewed_records(self.projection_id, self.definition_json, self.meaning_json)
        rows = [canonical_record(row, 16_384) for row in self.rows_json]
        if canonical_json_hash(self.rows_json) != self.rows_sha256:
            raise ValueError("PROFILE_BRIEF_ROWS_INVALID")
        columns = {c["name"]: c for c in definition["columns"]}
        for row in rows:
            if not isinstance(row, dict) or set(row) - set(columns):
                raise ValueError("PROFILE_BRIEF_ROW_INVALID")
            for name, column in columns.items():
                value = row.get(name)
                if value is None and column["nullable"]:
                    continue
                if column["logical_type"] in {"integer", "decimal"}:
                    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not Decimal(str(value)).is_finite():
                        raise ValueError("PROFILE_BRIEF_VALUE_INVALID")
                    if column["logical_type"] == "integer" and not isinstance(value, int):
                        raise ValueError("PROFILE_BRIEF_VALUE_INVALID")
                elif not isinstance(value, str) or not value or len(value) > 2000:
                    raise ValueError("PROFILE_BRIEF_DIMENSION_INVALID")
        supplement = canonical_record(self.supplement_json, 8192)
        if self.projection_id == "profile-dane-national-sipsa-pulse-v2":
            if not isinstance(supplement, dict) or set(supplement) != {
                "comparable_product_count", "latest_observation_count", "latest_period", "method", "unit_caveat"
            }:
                raise ValueError("PROFILE_BRIEF_SIPSA_METHOD_REQUIRED")
        elif supplement != {}:
            raise ValueError("PROFILE_BRIEF_SUPPLEMENT_INVALID")
        return definition, meaning, rows, supplement

    @model_validator(mode="after")
    def integrity(self) -> Self:
        self.records()
        return self


class ProfileSnapshot(BriefModel):
    selector: ProfileSelection
    catalog: ProfileCatalog
    groups: Annotated[list[ProfileGroupSnapshot], Field(max_length=13)]

    @model_validator(mode="after")
    def binding(self) -> Self:
        if (
            self.selector.catalog_sha256 != self.catalog.sha256
            or self.selector.geography_id != self.catalog.geography.geography_id
            or self.selector.as_of != self.catalog.as_of
            or len({g.projection_id for g in self.groups}) != len(self.groups)
            or len(canonical_json_dumps(self).encode()) > MAX_PROFILE_BYTES
        ):
            raise ValueError("PROFILE_BRIEF_SNAPSHOT_INVALID")
        for group in self.groups:
            metadata = next((g for g in self.catalog.groups if g.projection_id == group.projection_id), None)
            definition, meaning, _rows, _supplement = group.records()
            if metadata is None or (
                text_digest(group.supplement_json) != metadata.supplement_sha256
                or metadata.serving_scope != definition["scope"]
                or metadata.statistical_scope != meaning["statistical_scope"]
                or metadata.measures != profile_measures(meaning)
            ):
                raise ValueError("PROFILE_BRIEF_SNAPSHOT_INVALID")
        return self


class ProfileValue(BriefModel):
    field: FieldId
    left: str | None
    right: str | None
    difference: str | None
    status: Literal["comparable", "single_selection", "separate_context", "missing_or_ambiguous", "different_parent_denominator"]


class ProfileComparisonRow(BriefModel):
    projection_id: ProjectionId
    period: Period
    dimension: str | None
    values: Annotated[list[ProfileValue], Field(min_length=1, max_length=10)]


def profile_comparison(request: ProfileBriefRequest, snapshots: list[ProfileSnapshot], national_context: list[ProfileGroupSnapshot]):
    catalogs = [s.catalog for s in snapshots]
    first = catalogs[0]
    if any((c.geography.level, c.geography.geography_version_id, c.artifact_sha256, c.as_of)
           != (first.geography.level, first.geography.geography_version_id, first.artifact_sha256, first.as_of)
           for c in catalogs[1:]):
        raise ValueError("PROFILE_BRIEF_COMPARISON_INCOMPATIBLE")
    output, row_count = [], 0
    for selected in request.groups:
        spec = PROJECTIONS[selected.projection_id]
        sources = [next((g for g in [*s.groups, *national_context] if g.projection_id == selected.projection_id), None) for s in snapshots]
        if any(g is None for g in sources):
            raise ValueError("PROFILE_BRIEF_GROUP_MISSING")
        parsed = [g.records() for g in sources]
        definition, meaning, _, _ = parsed[0]
        for catalog in catalogs:
            meta = next((g for g in catalog.groups if g.projection_id == selected.projection_id), None)
            if meta is None or set(selected.fields) - {m.field for m in meta.measures} or set(selected.periods) - set(meta.periods) or set(selected.dimensions) - {d.value for d in meta.dimensions}:
                raise ValueError("PROFILE_BRIEF_SELECTION_INVALID")
            if meta.serving_scope != definition["scope"] or meta.statistical_scope != meaning["statistical_scope"] or meta.measures != profile_measures(meaning):
                raise ValueError("PROFILE_BRIEF_CONTRACT_CHANGED")
        for catalog, source, (_, _, rows, _) in zip(catalogs, sources, parsed, strict=True):
            meta = next(g for g in catalog.groups if g.projection_id == selected.projection_id)
            expected = sorted(r.sha256 for r in meta.row_identities if r.period in selected.periods and (not spec.dimension or r.dimension in selected.dimensions))
            if sorted(canonical_json_hash(row) for row in rows) != expected or text_digest(source.supplement_json) != meta.supplement_sha256:
                raise ValueError("PROFILE_BRIEF_SOURCE_ROW_MISMATCH")
        if definition["scope"] == "national" and any(sources[0] != g for g in sources[1:]):
            raise ValueError("PROFILE_BRIEF_NATIONAL_BINDING_INVALID")
        maps = []
        for _, _, rows, _ in parsed:
            row_count += len(rows)
            values = {}
            for row in rows:
                period, dimension = row[spec.period], row.get(spec.dimension) if spec.dimension else None
                if period not in selected.periods or (spec.dimension and dimension not in selected.dimensions):
                    raise ValueError("PROFILE_BRIEF_UNSELECTED_ROW")
                key = (period, dimension)
                values[key] = None if key in values else row
            maps.append(values)
        for period in selected.periods:
            for dimension in selected.dimensions if spec.dimension else [None]:
                a = maps[0].get((period, dimension))
                b = maps[1].get((period, dimension)) if len(maps) == 2 else None
                values = []
                for field in selected.fields:
                    left, right = (None if a is None else a.get(field)), (None if b is None else b.get(field))
                    context = definition["scope"] == "national" or selected.projection_id == "profile-dane-department-capital-ipc-v1"
                    parent_mismatch = field == "department_value_added_share_percent" and len(catalogs) == 2 and catalogs[0].geography.parent_geography_id != catalogs[1].geography.parent_geography_id
                    status = "separate_context" if context else "single_selection" if len(maps) == 1 else "different_parent_denominator" if parent_mismatch else "missing_or_ambiguous" if left is None or right is None else "comparable"
                    if definition["scope"] == "national":
                        right = None
                    try:
                        difference = str(Decimal(str(left)) - Decimal(str(right))) if status == "comparable" else None
                    except InvalidOperation as error:
                        raise ValueError("PROFILE_BRIEF_VALUE_INVALID") from error
                    values.append(ProfileValue(field=field, left=None if left is None else str(left), right=None if right is None else str(right), difference=difference, status=status))
                output.append(ProfileComparisonRow(projection_id=selected.projection_id, period=period, dimension=dimension, values=values))
    if row_count > MAX_PROFILE_ROWS:
        raise ValueError("PROFILE_BRIEF_ROWS_EXCEEDED")
    return output


class ProfileBrief(BriefModel):
    schema_version: Literal["dane-profile-brief/1"] = "dane-profile-brief/1"
    tenant_id: Annotated[str, Field(min_length=1, max_length=160)]
    principal_id: Annotated[str, Field(min_length=1, max_length=160)]
    request: ProfileBriefRequest
    snapshots: Annotated[list[ProfileSnapshot], Field(min_length=1, max_length=2)]
    national_context: Annotated[list[ProfileGroupSnapshot], Field(max_length=5)]
    rows: Annotated[list[ProfileComparisonRow], Field(max_length=MAX_PROFILE_ROWS)]
    limitations: list[Text]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        expected_groups = []
        expected_national = []
        for snapshot in self.snapshots:
            metadata = {item.projection_id: item for item in snapshot.catalog.groups}
            if any(group.projection_id not in metadata for group in self.request.groups):
                raise ValueError("PROFILE_BRIEF_GROUP_MISSING")
            expected_groups.append([
                group.projection_id for group in self.request.groups
                if metadata[group.projection_id].serving_scope != "national"
            ])
            expected_national.append([
                group.projection_id for group in self.request.groups
                if metadata[group.projection_id].serving_scope == "national"
            ])
        if (
            [s.selector for s in self.snapshots] != self.request.selections
            or any([g.projection_id for g in snapshot.groups] != expected
                   for snapshot, expected in zip(self.snapshots, expected_groups, strict=True))
            or any([g.projection_id for g in self.national_context] != expected
                   for expected in expected_national)
            or self.rows != profile_comparison(self.request, self.snapshots, self.national_context)
            or self.limitations != PROFILE_LIMITATIONS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
            or len(canonical_json_dumps(self).encode()) > MAX_BRIEF_BYTES
        ):
            raise ValueError("PROFILE_BRIEF_INTEGRITY_INVALID")
        return self

    @classmethod
    def build(cls, request, snapshots, tenant_id, principal_id):
        national = [g for g in snapshots[0].groups if g.records()[0]["scope"] == "national"]
        if any([g for g in snapshot.groups if g.records()[0]["scope"] == "national"] != national for snapshot in snapshots[1:]):
            raise ValueError("PROFILE_BRIEF_NATIONAL_BINDING_INVALID")
        snapshots = [ProfileSnapshot(selector=s.selector, catalog=s.catalog, groups=[g for g in s.groups if g.records()[0]["scope"] != "national"]) for s in snapshots]
        body = dict(schema_version="dane-profile-brief/1", tenant_id=tenant_id, principal_id=principal_id,
                    request=request.model_dump(mode="json"), snapshots=[s.model_dump(mode="json") for s in snapshots],
                    national_context=[g.model_dump(mode="json") for g in national],
                    rows=[r.model_dump(mode="json") for r in profile_comparison(request, snapshots, national)], limitations=PROFILE_LIMITATIONS)
        return cls(**body, sha256=canonical_json_hash(body))


class CreateProfileBriefWorkRequest(CreateWorkRequest):
    kind: Literal["market"] = "market"
    profile_brief: ProfileBriefRequest
    preview_sha256: Digest

    @model_validator(mode="after")
    def binding(self) -> Self:
        if self.title != self.profile_brief.title or self.content.scope.question != self.profile_brief.question or self.market_query or self.market_family or self.candidate_ids or self.opportunity_case_id is not None:
            raise ValueError("PROFILE_BRIEF_WORK_SCOPE_INVALID")
        return self
