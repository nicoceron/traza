"""Reviewed city geo layer specifications and their analytical profiles.

A specification is code, not metadata: the source URL, scope filter, retained
fields, units, value bounds, tile properties and inclusion rules are reviewed
here and hashed into every published manifest. Profiles translate a request
into a closed P06 aggregation and shape the result into labelled totals and
distributions. They never infer values that the source does not publish.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Literal

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.geo_city import (
    GeoCircle,
    GeoCity,
    GeoDistribution,
    GeoDistributionItem,
    GeoFieldDescriptor,
    GeoFilterDescriptor,
    GeoSourceDescriptor,
    GeoStatistic,
    GeoValue,
)
from cpdi_lakehouse import (
    GeoAggregateRequest,
    GeoAggregateResult,
    GeoCategory,
    GeoFilter,
    GeoHistogram,
    GeoLayerColumn,
)

FieldKind = Literal["count", "measure", "category", "date", "hour", "code", "flag"]
H3_RESOLUTIONS = (6, 7, 8, 9, 10)


@dataclass(frozen=True, slots=True)
class CityField:
    source: str
    name: str
    kind: FieldKind
    sql_type: str
    label: str
    unit: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    categories: Mapping[str, str] | None = None
    missing_values: tuple[str | int | float, ...] = ()
    tile: bool = False

    def descriptor(self) -> GeoFieldDescriptor:
        return GeoFieldDescriptor(
            name=self.name,
            source_field=self.source,
            label=self.label,
            kind=self.kind,
            unit=self.unit,
            categories=dict(self.categories) if self.categories else None,
        )


@dataclass(frozen=True, slots=True)
class ArcGisSource:
    service_url: str
    scope_filter: str
    title: str
    publisher: str
    landing_page: str
    terms_url: str | None
    content_period: str
    content_date: date | None
    host_policy_id: str
    page_size: int = 2_000

    def descriptor(self) -> GeoSourceDescriptor:
        return GeoSourceDescriptor(
            title=self.title,
            publisher=self.publisher,
            service_url=self.service_url,
            landing_page=self.landing_page,
            terms_url=self.terms_url,
            scope_filter=self.scope_filter,
            content_period=self.content_period,
            content_date=self.content_date,
        )


@dataclass(frozen=True, slots=True)
class CityLayerSpec:
    layer_id: str
    city: GeoCity
    theme: Literal["population", "buildings", "road_safety", "hazard", "facilities", "land"]
    analytics: Literal["census_blocks", "buildings", "events", "zones", "sites"]
    title: str
    description: str
    geometry_kind: Literal["polygon", "point"]
    source: ArcGisSource
    fields: tuple[CityField, ...]
    tile_layer_name: str
    tile_zooms: tuple[int, ...]
    method_notes: tuple[str, ...]
    max_radius_m: float
    feature_id_limit: int
    event_time_field: str | None = None
    extra: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        names = [item.name for item in self.fields]
        if len(set(names)) != len(names) or not self.tile_zooms:
            raise ContractViolation("City layer spec invalid.", code="GEO_SPEC_INVALID")
        if list(self.tile_zooms) != sorted(set(self.tile_zooms)):
            raise ContractViolation("Tile zooms must ascend.", code="GEO_SPEC_INVALID")

    @property
    def spec_sha256(self) -> str:
        payload = _jsonable(asdict(self))
        payload["city"] = self.city.model_dump(mode="json")
        return canonical_json_hash(payload)

    def field(self, name: str) -> CityField:
        for item in self.fields:
            if item.name == name:
                return item
        raise ContractViolation("Unknown layer field.", code="GEO_FIELD_UNKNOWN")

    def columns(self) -> tuple[GeoLayerColumn, ...]:
        columns = [GeoLayerColumn(item.name, item.sql_type) for item in self.fields]
        if self.geometry_kind == "point":
            columns += [GeoLayerColumn(f"h3_r{r}", "VARCHAR") for r in H3_RESOLUTIONS]
        return tuple(columns)

    def tile_properties(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.fields if item.tile)

    def filters(self) -> tuple[GeoFilterDescriptor, ...]:
        return PROFILES[self.analytics].filters(self)


def _jsonable(value: object) -> object:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    return value


CITIES: dict[str, GeoCity] = {
    # Bounds are generous validation envelopes, not official boundaries: rows are
    # scoped by the source's municipality code; the envelope only rejects
    # geometry that is obviously misplaced.
    "bogota": GeoCity(
        city_id="bogota",
        name="Bogotá D.C.",
        divipola="11001",
        bounds=(-74.50, 3.70, -73.95, 4.87),
        center=(-74.0817, 4.6097),
    ),
    "medellin": GeoCity(
        city_id="medellin",
        name="Medellín",
        divipola="05001",
        bounds=(-75.75, 6.12, -75.42, 6.42),
        center=(-75.5736, 6.2442),
    ),
    "cali": GeoCity(
        city_id="cali",
        name="Santiago de Cali",
        divipola="76001",
        bounds=(-76.76, 3.25, -76.42, 3.56),
        center=(-76.5320, 3.4516),
    ),
    "barranquilla": GeoCity(
        city_id="barranquilla",
        name="Barranquilla",
        divipola="08001",
        bounds=(-74.90, 10.85, -74.72, 11.08),
        center=(-74.7964, 10.9685),
    ),
    "bucaramanga": GeoCity(
        city_id="bucaramanga",
        name="Bucaramanga",
        divipola="68001",
        bounds=(-73.21, 7.03, -73.03, 7.20),
        center=(-73.1198, 7.1193),
    ),
}

_AGE_BANDS = ("0-9", "10-19", "20-29", "30-39", "40-49", "50-59", "60-69", "70-79", "80+")
_CENSUS_TERMS = "https://www.dane.gov.co/index.php/servicios-al-ciudadano/tramites/transparencia-y-acceso-a-la-informacion-publica/terminos-y-condiciones"


def _census_fields() -> tuple[CityField, ...]:
    def count(source: str, name: str, label: str, *, tile: bool = False) -> CityField:
        return CityField(source, name, "count", "INTEGER", label, "personas", 0, 100_000, tile=tile)

    def dwellings(source: str, name: str, label: str) -> CityField:
        return CityField(source, name, "count", "INTEGER", label, "viviendas", 0, 50_000)

    fields = [
        CityField("COD_DANE_A", "block_code", "code", "VARCHAR", "Código de manzana DANE"),
        count("TP27_PERSO", "persons", "Personas", tile=True),
        CityField("TP16_HOG", "households", "count", "INTEGER", "Hogares", "hogares", 0, 50_000),
        dwellings("TVIVIENDA", "dwellings", "Viviendas"),
        count("TP32_1_SEX", "men", "Hombres"),
        count("TP32_2_SEX", "women", "Mujeres"),
    ]
    fields += [
        count(f"TP34_{index}_EDA", f"age_{index}", f"Personas de {band} años")
        for index, band in enumerate(_AGE_BANDS, start=1)
    ]
    fields += [
        count("TP51PRIMAR", "edu_primary", "Primaria"),
        count("TP51SECUND", "edu_secondary", "Secundaria"),
        count("TP51SUPERI", "edu_higher", "Técnica, tecnológica o universitaria"),
        count("TP51POSTGR", "edu_postgraduate", "Posgrado"),
        count("TP51_13_ED", "edu_none", "Ninguno"),
        count("TP51_99_ED", "edu_unknown", "Sin información"),
        dwellings("TP14_1_TIP", "type_house", "Casa"),
        dwellings("TP14_2_TIP", "type_apartment", "Apartamento"),
        dwellings("TP14_3_TIP", "type_room", "Tipo cuarto"),
        dwellings("TP14_4_TIP", "type_indigenous", "Vivienda tradicional indígena"),
        dwellings("TP14_5_TIP", "type_ethnic", "Vivienda tradicional étnica"),
        dwellings("TP14_6_TIP", "type_other", "Otro tipo de vivienda"),
        dwellings("TP15_1_OCU", "occ_present", "Ocupada con personas presentes"),
        dwellings("TP15_2_OCU", "occ_absent", "Ocupada con personas ausentes"),
        dwellings("TP15_3_OCU", "occ_temporary", "Vivienda de uso temporal"),
        dwellings("TP15_4_OCU", "occ_vacant", "Desocupada"),
    ]
    fields += [
        dwellings(f"TP19_EE_E{stratum}", f"stratum_{stratum}", f"Estrato {stratum}")
        for stratum in range(1, 7)
    ]
    fields += [
        dwellings("TP19_EE_E9", "stratum_unknown", "Sin estrato o sin información"),
        dwellings("TP19_EE_1", "electricity_yes", "Con energía eléctrica"),
        dwellings("TP19_ACU_1", "water_yes", "Con acueducto"),
        dwellings("TP19_ALC_1", "sewer_yes", "Con alcantarillado"),
        dwellings("TP19_GAS_1", "gas_yes", "Con gas natural"),
        dwellings("TP19_RECB1", "waste_yes", "Con recolección de basuras"),
        dwellings("TP19_INTE1", "internet_yes", "Con internet"),
    ]
    return tuple(fields)


def census_spec(city: GeoCity) -> CityLayerSpec:
    return CityLayerSpec(
        layer_id=f"{city.city_id}-census-2018",
        city=city,
        theme="population",
        analytics="census_blocks",
        title="Población y vivienda por manzana · CNPV 2018",
        description=(
            "Manzanas censales del Marco Geoestadístico 2018 con los resultados "
            "integrados del Censo Nacional de Población y Vivienda 2018 publicados "
            "por el DANE. Es el conteo censal más reciente por manzana; no es una "
            "estimación de la población actual."
        ),
        geometry_kind="polygon",
        source=ArcGisSource(
            service_url=(
                "https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2018/"
                "Serv_CapaManzanaInt_2018/MapServer/0"
            ),
            scope_filter=f"MPIO_CDPMP='{city.divipola}'",
            title="Manzanas censales con datos integrados CNPV 2018",
            publisher="DANE",
            landing_page="https://geoportal.dane.gov.co/servicios/descarga-y-metadatos/datos-geoestadisticos/",
            terms_url=_CENSUS_TERMS,
            content_period="Censo Nacional de Población y Vivienda 2018",
            content_date=date(2018, 10, 31),
            host_policy_id="geo_dane_geoportal",
        ),
        fields=_census_fields(),
        tile_layer_name="blocks",
        tile_zooms=(11, 12, 13, 14),
        method_notes=(
            "Una manzana entra en la selección cuando su punto interior (punto sobre "
            "la superficie) está dentro del círculo; su población no se reparte por "
            "intersección parcial.",
            "Los conteos son los publicados por el DANE para 2018. Valores negativos "
            "o fuera de rango se tratan como no publicados y se informan como faltantes.",
            "La distribución por estrato corresponde a viviendas con energía "
            "eléctrica según el estrato de la tarifa, tal como lo publica el censo.",
        ),
        max_radius_m=5_000,
        feature_id_limit=20_000,
    )


def buildings_spec(city: GeoCity) -> CityLayerSpec:
    if city.city_id != "bogota":
        raise ContractViolation("Catastro Bogotá covers Bogotá only.", code="GEO_SCOPE_INVALID")
    return CityLayerSpec(
        layer_id="bogota-buildings",
        city=city,
        theme="buildings",
        analytics="buildings",
        title="Construcciones · Catastro Bogotá",
        description=(
            "Huellas de construcción del catastro de Bogotá con número de pisos, "
            "sótanos y altura publicada. Cada registro es una construcción catastral, "
            "no necesariamente un edificio físico distinto."
        ),
        geometry_kind="polygon",
        source=ArcGisSource(
            service_url=(
                "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/"
                "catastro/construccion/MapServer/0"
            ),
            scope_filter="1=1",
            title="Construcción (capa 0)",
            publisher="Unidad Administrativa Especial de Catastro Distrital · IDECA",
            landing_page="https://www.ideca.gov.co/recursos/mapas/construccion",
            terms_url="https://www.ideca.gov.co/recursos/terminos-y-condiciones",
            content_period="Vigencia catastral publicada por IDECA",
            content_date=date(2025, 11, 30),
            host_policy_id="geo_catastro_bogota",
        ),
        fields=(
            CityField("CONCODIGO", "building_code", "code", "VARCHAR", "Identificador catastral"),
            CityField("LOTECODIGO", "lot_code", "code", "VARCHAR", "Código de lote"),
            CityField(
                "CONNPISOS", "floors", "measure", "SMALLINT", "Pisos", "pisos", 1, 150, tile=True
            ),
            CityField(
                "CONNSOTANO", "basements", "measure", "SMALLINT", "Sótanos", "sótanos", 0, 20
            ),
            CityField(
                "CONTSEMIS",
                "semi_basement",
                "flag",
                "SMALLINT",
                "Semisótano",
                categories={"0": "No", "1": "Sí"},
            ),
            CityField(
                "CONMEJORA",
                "improvement",
                "flag",
                "SMALLINT",
                "Mejora sobre predio ajeno",
                categories={"0": "No", "1": "Sí"},
                tile=True,
            ),
            CityField(
                "CONALTURA",
                "height_m",
                "measure",
                "DOUBLE",
                "Altura publicada",
                "m",
                0.5,
                400,
                missing_values=(0,),
                tile=True,
            ),
        ),
        tile_layer_name="buildings",
        tile_zooms=(15,),
        method_notes=(
            "Una construcción entra en la selección cuando su punto interior está "
            "dentro del círculo.",
            "La altura publicada en cero se trata como no publicada. En 3D, las "
            "construcciones sin altura se dibujan con pisos x 3 m y se marcan como "
            "esquemáticas; ese valor no se usa en las estadísticas.",
            "El área construida estimada es huella x pisos publicados; no incluye "
            "sótanos ni mezzanines y no sustituye el área catastral oficial.",
        ),
        max_radius_m=1_500,
        feature_id_limit=30_000,
    )


class Profile:
    def filters(self, spec: CityLayerSpec) -> tuple[GeoFilterDescriptor, ...]:
        return ()

    def request(
        self,
        spec: CityLayerSpec,
        circle: GeoCircle | None,
        filters: Mapping[str, Sequence[str | float]],
    ) -> GeoAggregateRequest:
        raise NotImplementedError

    def shape(
        self, spec: CityLayerSpec, result: GeoAggregateResult
    ) -> tuple[list[GeoValue], list[GeoDistribution], list[GeoStatistic]]:
        raise NotImplementedError


def _parts(
    spec: CityLayerSpec,
    result: GeoAggregateResult,
    name: str,
    label: str,
    unit: str,
    columns: Sequence[str],
    note: str | None = None,
) -> GeoDistribution:
    return GeoDistribution(
        name=name,
        label=label,
        kind="parts",
        unit=unit,
        items=[
            GeoDistributionItem(
                key=column, label=spec.field(column).label, value=result.sums[column] or 0.0
            )
            for column in columns
        ],
        missing=None,
        note=note,
    )


def _range(values: Sequence[str | float]) -> tuple[float, float]:
    try:
        low, high = (float(value) for value in values)
    except ValueError:
        raise ContractViolation("Range filter is invalid.", code="GEO_FILTER_INVALID") from None
    return low, high


def _circle(circle: GeoCircle | None) -> tuple[float, float, float] | None:
    return None if circle is None else (circle.lon, circle.lat, circle.radius_m)


class CensusProfile(Profile):
    SEX = ("men", "women")
    AGE = tuple(f"age_{index}" for index in range(1, 10))
    EDUCATION = (
        "edu_none",
        "edu_primary",
        "edu_secondary",
        "edu_higher",
        "edu_postgraduate",
        "edu_unknown",
    )
    TYPES = tuple(
        f"type_{kind}" for kind in ("house", "apartment", "room", "indigenous", "ethnic", "other")
    )
    OCCUPANCY = ("occ_present", "occ_absent", "occ_temporary", "occ_vacant")
    STRATA = (*(f"stratum_{index}" for index in range(1, 7)), "stratum_unknown")
    SERVICES = (
        "electricity_yes",
        "water_yes",
        "sewer_yes",
        "gas_yes",
        "waste_yes",
        "internet_yes",
    )

    def request(self, spec, circle, filters):
        if filters:
            raise ContractViolation("Census layers take no filters.", code="GEO_FILTER_UNKNOWN")
        return GeoAggregateRequest(
            sums=(
                "persons",
                "households",
                "dwellings",
                "area_m2",
                *self.SEX,
                *self.AGE,
                *self.EDUCATION,
                *self.TYPES,
                *self.OCCUPANCY,
                *self.STRATA,
                *self.SERVICES,
            ),
            circle=_circle(circle),
            id_limit=spec.feature_id_limit if circle else 0,
        )

    def shape(self, spec, result):
        sums = result.sums
        area_km2 = None if sums["area_m2"] is None else sums["area_m2"] / 1_000_000
        persons = sums["persons"]
        density = persons / area_km2 if persons is not None and area_km2 else None
        totals = [
            GeoValue(name="blocks", label="Manzanas", value=result.count, unit="manzanas"),
            GeoValue(name="persons", label="Personas (2018)", value=persons, unit="personas"),
            GeoValue(name="households", label="Hogares", value=sums["households"], unit="hogares"),
            GeoValue(
                name="dwellings", label="Viviendas", value=sums["dwellings"], unit="viviendas"
            ),
            GeoValue(name="area_km2", label="Área de manzanas", value=area_km2, unit="km²"),
            GeoValue(
                name="density",
                label="Densidad sobre área de manzanas",
                value=density,
                unit="personas/km²",
            ),
        ]
        distributions = [
            _parts(spec, result, "sex", "Personas por sexo", "personas", self.SEX),
            _parts(spec, result, "age", "Personas por grupo de edad", "personas", self.AGE),
            _parts(
                spec,
                result,
                "education",
                "Nivel educativo alcanzado",
                "personas",
                self.EDUCATION,
                "Base publicada por el DANE para la pregunta de nivel educativo.",
            ),
            _parts(spec, result, "dwelling_type", "Tipo de vivienda", "viviendas", self.TYPES),
            _parts(
                spec, result, "occupancy", "Condición de ocupación", "viviendas", self.OCCUPANCY
            ),
            _parts(
                spec,
                result,
                "stratum",
                "Estrato de la tarifa de energía",
                "viviendas",
                self.STRATA,
                "Viviendas con energía eléctrica según el estrato reportado.",
            ),
            _parts(
                spec,
                result,
                "services",
                "Viviendas con servicios",
                "viviendas",
                self.SERVICES,
                "Cada barra es un conteo independiente; no son partes de un total.",
            ),
        ]
        return totals, distributions, []


_FLOOR_EDGES = (1, 2, 3, 4, 5, 6, 8, 11, 16, 21, 31, 151)
_FLOOR_LABELS = ("1", "2", "3", "4", "5", "6-7", "8-10", "11-15", "16-20", "21-30", "31+")


class BuildingsProfile(Profile):
    def filters(self, spec):
        return (
            GeoFilterDescriptor(name="floors", label="Pisos", kind="range", minimum=1, maximum=150),
        )

    def request(self, spec, circle, filters):
        unknown = set(filters) - {"floors"}
        if unknown:
            raise ContractViolation("Unknown building filter.", code="GEO_FILTER_UNKNOWN")
        closed = []
        if "floors" in filters:
            low, high = _range(filters["floors"])
            if not 1 <= low <= high <= 150:
                raise ContractViolation("Floor range invalid.", code="GEO_FILTER_INVALID")
            closed.append(GeoFilter("floors", "between", (low, high)))
        return GeoAggregateRequest(
            sums=("area_m2",),
            weighted_sums=(("floor_area_m2", "area_m2", "floors"),),
            stats=("floors", "height_m"),
            histograms=(GeoHistogram("floors_histogram", "floors", _FLOOR_EDGES),),
            categories=(
                GeoCategory("basements", "basements", 8),
                GeoCategory("improvement", "improvement", 3),
            ),
            filters=tuple(closed),
            circle=_circle(circle),
            id_limit=spec.feature_id_limit if circle else 0,
        )

    def shape(self, spec, result):
        floors = result.stats["floors"]
        height = result.stats["height_m"]
        totals = [
            GeoValue(
                name="buildings", label="Construcciones", value=result.count, unit="registros"
            ),
            GeoValue(
                name="footprint_m2", label="Área de huella", value=result.sums["area_m2"], unit="m²"
            ),
            GeoValue(
                name="floor_area_m2",
                label="Área construida estimada",
                value=result.sums["floor_area_m2"],
                unit="m²",
            ),
            GeoValue(
                name="median_floors", label="Pisos (mediana)", value=floors["median"], unit="pisos"
            ),
        ]
        histogram = result.histograms["floors_histogram"]
        distributions = [
            GeoDistribution(
                name="floors",
                label="Construcciones por número de pisos",
                kind="histogram",
                unit="registros",
                items=[
                    GeoDistributionItem(key=label, label=label, value=value)
                    for label, value in zip(_FLOOR_LABELS, histogram, strict=True)
                ],
                missing=floors["missing"],
            ),
            GeoDistribution(
                name="basements",
                label="Construcciones por sótanos",
                kind="category",
                unit="registros",
                items=[
                    GeoDistributionItem(
                        key="unknown" if key is None else key,
                        label="Sin dato" if key is None else f"{key} sótano(s)",
                        value=value,
                    )
                    for key, value in result.categories["basements"]
                ],
            ),
            GeoDistribution(
                name="improvement",
                label="Mejoras sobre predio ajeno",
                kind="category",
                unit="registros",
                items=[
                    GeoDistributionItem(
                        key="unknown" if key is None else key,
                        label={"0": "Construcción", "1": "Mejora"}.get(key or "", "Sin dato"),
                        value=value,
                    )
                    for key, value in result.categories["improvement"]
                ],
            ),
        ]
        statistics = [
            GeoStatistic(
                name=name,
                label=spec.field(name).label,
                unit=spec.field(name).unit,
                count=values["count"],
                missing=values["missing"],
                minimum=values["min"],
                maximum=values["max"],
                mean=values["mean"],
                median=values["median"],
            )
            for name, values in (("floors", floors), ("height_m", height))
        ]
        return totals, distributions, statistics


PROFILES: dict[str, Profile] = {
    "census_blocks": CensusProfile(),
    "buildings": BuildingsProfile(),
}


def layer_specs() -> tuple[CityLayerSpec, ...]:
    """Every reviewed layer, in catalog order."""

    return (
        census_spec(CITIES["bogota"]),
        buildings_spec(CITIES["bogota"]),
        *(
            census_spec(CITIES[city])
            for city in ("medellin", "cali", "barranquilla", "bucaramanga")
        ),
    )


def layer_spec(layer_id: str) -> CityLayerSpec:
    for spec in layer_specs():
        if spec.layer_id == layer_id:
            return spec
    raise ContractViolation("Unknown city layer.", code="GEO_LAYER_UNKNOWN")
