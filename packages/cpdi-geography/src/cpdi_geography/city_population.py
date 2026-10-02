"""Reviewed SDP 2026 urban projection and exact legacy-UPZ boundary join.

No network/parser/SQL implementation lives here. P22 supplies P08-parsed rows;
P14 validates the closed meaning and joins by the publisher's declared codes.
"""

import math
import re
from collections import Counter
from datetime import date

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.geo_city import GeoPopulationJoin
from cpdi_geography.city_layers import (
    CITIES,
    ArcGisSource,
    CityField,
    CityLayerSpec,
    PopulationTableSpec,
)

AGE_LABELS = (*[f"{age}-{age + 4}" for age in range(0, 85, 5)], "85 y más")
AGE_TOTALS = tuple(f"Total_{age.replace('-', '_')}" for age in AGE_LABELS)
IDENTITY_FIELDS = (
    "Departamento",
    "Nombre Departamento",
    "Municipio",
    "Nombre municipio",
    "Código Localidad",
    "Nombre Localidad",
    "Código UPZ",
    "Nombre UPZ",
    "Área",
    "AÑO",
)
EXPECTED_COLUMNS = (
    *IDENTITY_FIELDS,
    *(f"Hombres_{age}" for age in AGE_LABELS),
    *(f"Mujeres_{age}" for age in AGE_LABELS),
    *AGE_TOTALS,
    "Total_Hombres",
    "Total_Mujeres",
    "Total",
)
TABLE = PopulationTableSpec(
    file_url=(
        "https://datosabiertos.bogota.gov.co/dataset/0f1fb76a-1595-43d5-9257-0abcc3db908a/"
        "resource/96583ea9-9c0b-40c3-9797-156d173eb734/download/"
        "202503_upz_proyeccion_retroproyeccion_poblacion_2005_2035.ods"
    ),
    file_sha256="a7ad5aad19081af63d85bfc5ff80db5d066030d2a06e6a88df71ba9eb2dbe4eb",
    file_bytes=1_954_607,
    landing_page="https://datosabiertos.bogota.gov.co/dataset/proyecciones-y-retroproyecciones-de-poblacion-2005-2035",
    publication_date=date(2025, 5, 14),
)


def population_spec() -> CityLayerSpec:
    def count(source, name, label, tile=False):
        return CityField(
            source, name, "count", "BIGINT", label, "personas", 0, 10_000_000, tile=tile
        )

    return CityLayerSpec(
        layer_id="bogota-population-upz-2026",
        city=CITIES["bogota"],
        theme="population",
        analytics="population_zones",
        title="Población proyectada por UPZ · 2026 · Cabecera Municipal",
        description=(
            "Proyección SDP 2026 para las 112 UPZ de la Cabecera Municipal de Bogotá, "
            "edición marzo 2025. Son zonas estadísticas completas, no población medida "
            "dentro de un círculo. No incluye la población rural del municipio."
        ),
        geometry_kind="polygon",
        source=ArcGisSource(
            service_url=(
                "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/"
                "ordenamientoterritorial/unidadplaneamientozonal/MapServer/0"
            ),
            scope_filter="1=1",
            title="Unidad de Planeamiento Zonal · 112 UPZ históricas",
            publisher="Secretaría Distrital de Planeación · IDECA",
            landing_page="https://www.ideca.gov.co/node/2079",
            terms_url="https://creativecommons.org/licenses/by/4.0/",
            content_period="UPZ históricas, Decreto 190 de 2004; límites publicados por SDP",
            content_date=None,
            host_policy_id="geo_catastro_bogota",
            page_size=2000,
        ),
        fields=(
            CityField("Código UPZ", "upz_code", "code", "VARCHAR", "Código UPZ", tile=True),
            CityField("Nombre UPZ", "upz_name", "category", "VARCHAR", "UPZ", tile=True),
            count("Total", "persons", "Población proyectada 2026 por UPZ completa", True),
            count("Total_Hombres", "men", "Hombres"),
            count("Total_Mujeres", "women", "Mujeres"),
            *(
                count(source, f"age_{index}", age)
                for index, (source, age) in enumerate(zip(AGE_TOTALS, AGE_LABELS, strict=True))
            ),
        ),
        tile_layer_name="population_zones",
        tile_zooms=(10, 11, 12, 13, 14),
        method_notes=(
            "Se suman UPZ completas cuyo punto interior está dentro del círculo. El total "
            "corresponde a esas UPZ; NO estima población dentro del círculo "
            "ni reparte personas por área.",
            "Proyección SDP 2026, Cabecera Municipal de Bogotá, edición marzo 2025: 112 UPZ "
            "históricas. No es el censo 2018 ni el total municipal que incluye población rural.",
            "Unión exacta uno a uno: Código UPZ de la tabla y CODIGO_UPZ del límite, "
            "normalizados como enteros decimales. Sin redistribución a manzanas "
            "ni hogares inferidos.",
            "La tabla publica resultados de fórmulas en caché. Se verifican sumas "
            "por sexo y edad contra cada total publicado antes de la unión.",
        ),
        max_radius_m=5000,
        feature_id_limit=112,
        map_field="persons",
        map_breaks=(0, 25_000, 50_000, 100_000, 200_000, 400_000),
        table_projection=TABLE,
    )


def require(condition, code):
    if not condition:
        raise IntegrityFailure("SDP population projection failed reconciliation.", code=code)


def integer(value, *, code="GEO_POPULATION_VALUE_INVALID", maximum=10_000_000):
    require(not isinstance(value, bool) and isinstance(value, str | int | float), code)
    if isinstance(value, str):
        require(bool(re.fullmatch(r"[0-9]+", value.strip())), code)
    number = float(value)
    require(math.isfinite(number) and number.is_integer() and 0 <= number <= maximum, code)
    return int(number)


def upz_code(value):
    number = integer(value, code="GEO_POPULATION_CODE_INVALID", maximum=999)
    require(number > 0, "GEO_POPULATION_CODE_INVALID")
    return str(number)


def reviewed_population_rows(rows, projection=TABLE):
    """Accept the whole declared edition; return only its exact2026 UPZ rows."""
    require(len(rows) == projection.input_rows, "GEO_POPULATION_ROW_COUNT")
    identities = set()
    years = Counter()
    codes_by_year = {}
    selected = {}
    for row in rows:
        require(set(row) == set(EXPECTED_COLUMNS), "GEO_POPULATION_SCHEMA_CHANGED")
        year = integer(row["AÑO"])
        require(
            2005 <= year <= 2035
            and integer(row["Departamento"]) == 11
            and integer(row["Municipio"]) == 11001
            and row["Área"] == projection.population_scope,
            "GEO_POPULATION_SCOPE_CHANGED",
        )
        code = upz_code(row["Código UPZ"])
        require((year, code) not in identities, "GEO_POPULATION_DUPLICATE")
        identities.add((year, code))
        years[year] += 1
        codes_by_year.setdefault(year, set()).add(code)
        for key in ("Nombre UPZ", "Nombre Localidad", "Nombre municipio", "Nombre Departamento"):
            require(
                isinstance(row[key], str) and 0 < len(row[key].strip()) <= 120,
                "GEO_POPULATION_IDENTITY_INVALID",
            )
        require(1 <= integer(row["Código Localidad"]) <= 20, "GEO_POPULATION_IDENTITY_INVALID")
        counts = {key: integer(row[key]) for key in EXPECTED_COLUMNS[len(IDENTITY_FIELDS) :]}
        for age, total in zip(AGE_LABELS, AGE_TOTALS, strict=True):
            require(
                counts[f"Hombres_{age}"] + counts[f"Mujeres_{age}"] == counts[total],
                "GEO_POPULATION_TOTAL_MISMATCH",
            )
        require(
            sum(counts[f"Hombres_{age}"] for age in AGE_LABELS) == counts["Total_Hombres"]
            and sum(counts[f"Mujeres_{age}"] for age in AGE_LABELS) == counts["Total_Mujeres"]
            and sum(counts[key] for key in AGE_TOTALS) == counts["Total"]
            and counts["Total_Hombres"] + counts["Total_Mujeres"] == counts["Total"],
            "GEO_POPULATION_TOTAL_MISMATCH",
        )
        if year == projection.year:
            selected[code] = {**row, **counts, "Código UPZ": code}
    require(
        set(years) == set(range(2005, 2036))
        and all(value == projection.selected_rows for value in years.values())
        and len(selected) == projection.selected_rows
        and all(codes == set(selected) for codes in codes_by_year.values()),
        "GEO_POPULATION_YEAR_COVERAGE",
    )
    return selected


class PopulationJoinStager:
    """Reconcile each incoming boundary exactly once before ordinary staging."""

    def __init__(self, stager, selected, projection=TABLE):
        self.stager = stager
        self.selected = selected
        self.projection = projection
        self.seen = set()

    @property
    def rows(self):
        return self.stager.rows

    def add(self, features):
        joined = []
        for feature in features:
            props = feature.get("properties") or {}
            code = upz_code(props.get(self.projection.boundary_code_field))
            require(code not in self.seen, "GEO_POPULATION_BOUNDARY_DUPLICATE")
            require(code in self.selected, "GEO_POPULATION_BOUNDARY_UNMATCHED")
            require(
                isinstance(props.get(self.projection.boundary_name_field), str)
                and bool(props[self.projection.boundary_name_field].strip()),
                "GEO_POPULATION_BOUNDARY_NAME_MISSING",
            )
            self.seen.add(code)
            joined.append({**feature, "properties": self.selected[code]})
        return self.stager.add(joined)

    def receipt(self, spec, acquisition, *, digest, size):
        require(self.seen == set(self.selected), "GEO_POPULATION_TABLE_UNMATCHED")
        require(
            spec.table_projection == self.projection
            and digest == self.projection.file_sha256
            and size == self.projection.file_bytes,
            "GEO_POPULATION_FILE_CHANGED",
        )
        return GeoPopulationJoin(
            table_url=self.projection.file_url,
            table_sha256=digest,
            table_bytes=size,
            boundary_source=spec.source.descriptor(),
            boundary_acquisition=acquisition,
        )
