"""Reviewed city geo layer specifications and their analytical profiles.

A specification is code, not metadata: the source URL, scope filter, retained
fields, units, value bounds, tile properties and inclusion rules are reviewed
here and hashed into every published manifest. Profiles run one closed P06
operation for a request and shape the result into labelled totals and
distributions. They never infer values that the source does not publish.

Field meanings follow each publisher's data dictionary (see the verification
record in docs/geo/SOURCES_2026_09_30.md). Notably, Catastro's CONALTURA is a
vertical level offset in floors, not a height in metres.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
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
    GeoCategory,
    GeoFilter,
    GeoHistogram,
    GeoLayerColumn,
    GeoLayerRuntime,
    GeoZoneRequest,
)

FieldKind = Literal["count", "measure", "category", "date", "hour", "code", "flag"]
Transform = Literal["hour_of_text", "weekday_of_date", "year_month_of_date"]
H3_RESOLUTIONS = (6, 7, 8, 9, 10)
_CC_BY = "https://creativecommons.org/licenses/by/4.0/"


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
    transform: Transform | None = None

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
    # Server-side generalization tolerance for very dense source geometry.
    max_allowable_offset_m: float | None = None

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
class PopulationTableSpec:
    file_url: str
    file_sha256: str
    file_bytes: int
    landing_page: str
    publication_date: date
    year: int = 2026
    sheet: str = "Hoja1"
    input_rows: int = 3472
    selected_rows: int = 112
    population_scope: str = "Cabecera Municipal"
    boundary_code_field: str = "CODIGO_UPZ"
    boundary_name_field: str = "NOMBRE"

    def descriptor(self) -> GeoSourceDescriptor:
        return GeoSourceDescriptor(
            title="Proyecciones y retroproyecciones de población por UPZ, edición marzo 2025",
            publisher="Secretaría Distrital de Planeación (SDP)",
            service_url=self.file_url,
            landing_page=self.landing_page,
            terms_url=_CC_BY,
            scope_filter="Municipio 11001; Área=Cabecera Municipal; AÑO=2026;112 UPZ",
            content_period=(
                "Proyección 2026, Cabecera Municipal; edición marzo 2025; "
                f"publicación {self.publication_date.isoformat()}"
            ),
            content_date=None,
        )


@dataclass(frozen=True, slots=True)
class CityLayerSpec:
    layer_id: str
    city: GeoCity
    theme: Literal["population", "buildings", "road_safety", "hazard", "facilities", "land"]
    analytics: Literal["census_blocks", "population_zones", "buildings", "events", "zones", "sites"]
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
    map_field: str
    map_breaks: tuple[float, ...] = ()
    zone_category: str | None = None
    zone_value: str | None = None
    zone_value_edges: tuple[float, ...] = ()
    hazard_precedence: tuple[str, ...] = ()
    extra: Mapping[str, str] = field(default_factory=dict)
    table_projection: PopulationTableSpec | None = None

    def __post_init__(self) -> None:
        names = [item.name for item in self.fields]
        if len(set(names)) != len(names) or not self.tile_zooms:
            raise ContractViolation("City layer spec invalid.", code="GEO_SPEC_INVALID")
        if list(self.tile_zooms) != sorted(set(self.tile_zooms)):
            raise ContractViolation("Tile zooms must ascend.", code="GEO_SPEC_INVALID")
        if self.map_field not in names or self.map_field not in self.tile_properties():
            raise ContractViolation("Map field must be a tile property.", code="GEO_SPEC_INVALID")

    @property
    def spec_sha256(self) -> str:
        payload = _jsonable(asdict(self))
        if self.table_projection is None:
            payload.pop("table_projection")
        else:
            payload["table_projection"]["descriptor"] = (
                self.table_projection.descriptor().model_dump(mode="json")
            )
        payload["city"] = self.city.model_dump(mode="json")
        return canonical_json_hash(payload)

    def source_fields(self) -> tuple[str, ...]:
        if self.table_projection:
            return (
                self.table_projection.boundary_code_field,
                self.table_projection.boundary_name_field,
            )
        return tuple(item.source for item in self.fields)

    def source_structure(self):
        from cpdi_contracts.geo_refresh import GeoRequiredStructure

        return GeoRequiredStructure(
            required_fields=sorted(set(self.source_fields())),
            geometry_type="esriGeometryPolygon"
            if self.geometry_kind == "polygon"
            else "esriGeometryPoint",
        )

    def source_descriptor(self) -> GeoSourceDescriptor:
        return (
            self.table_projection.descriptor()
            if self.table_projection
            else self.source.descriptor()
        )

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
_DANE_TERMS = "https://geoportal.dane.gov.co/acerca-del-geoportal/licencia-y-condiciones-de-uso/"
_CATASTRO = "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services"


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
            terms_url=_DANE_TERMS,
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
            "La exposición a amenazas asigna cada manzana a la categoría más alta del "
            "polígono de amenaza que contiene su punto interior (POT Decreto 555 de 2021).",
        ),
        max_radius_m=5_000,
        feature_id_limit=20_000,
        map_field="persons",
        map_breaks=(0, 50, 150, 400, 900),
    )


def buildings_spec(city: GeoCity) -> CityLayerSpec:
    if city.city_id != "bogota":
        raise ContractViolation("Catastro Bogotá covers Bogotá only.", code="GEO_SCOPE_INVALID")
    flag = {"0": "No", "1": "Sí"}
    return CityLayerSpec(
        layer_id="bogota-buildings",
        city=city,
        theme="buildings",
        analytics="buildings",
        title="Construcciones · Catastro Bogotá",
        description=(
            "Bloques de construcción del catastro de Bogotá con número de pisos, "
            "sótanos, voladizos y nivel de arranque. Cada registro es un bloque "
            "catastral (un edificio puede tener varios), no un edificio físico único."
        ),
        geometry_kind="polygon",
        source=ArcGisSource(
            service_url=f"{_CATASTRO}/catastro/construccion/MapServer/0",
            scope_filter="1=1",
            title="Construcción (capa 0)",
            publisher="Unidad Administrativa Especial de Catastro Distrital · IDECA",
            landing_page="https://datosabiertos.bogota.gov.co/dataset/construccion",
            terms_url=_CC_BY,
            content_period="Capa catastral en línea, vigente a la fecha de consulta",
            content_date=None,
            host_policy_id="geo_catastro_bogota",
        ),
        fields=(
            CityField("CONCODIGO", "building_code", "code", "VARCHAR", "Identificador catastral"),
            CityField("LOTECODIGO", "lot_code", "code", "VARCHAR", "Código de lote"),
            CityField(
                "CONNPISOS", "floors", "measure", "SMALLINT", "Pisos", "pisos", 1, 150, tile=True
            ),
            CityField(
                "CONALTURA",
                "level_offset",
                "measure",
                "DOUBLE",
                "Nivel de arranque del bloque",
                "pisos",
                -10,
                10,
                tile=True,
            ),
            CityField(
                "CONNSOTANO", "basements", "measure", "SMALLINT", "Sótanos", "sótanos", 0, 20
            ),
            CityField(
                "CONTSEMIS", "semi_basement", "flag", "SMALLINT", "Semisótano", categories=flag
            ),
            CityField(
                "CONVOLADIZ",
                "cantilever",
                "flag",
                "SMALLINT",
                "Voladizo",
                categories=flag,
                tile=True,
            ),
            CityField(
                "CONMEJORA",
                "improvement",
                "flag",
                "SMALLINT",
                "Mejora sobre predio ajeno",
                categories=flag,
                tile=True,
            ),
        ),
        tile_layer_name="buildings",
        tile_zooms=(15,),
        method_notes=(
            "Un bloque entra en la selección cuando su punto interior está dentro del círculo.",
            "La altura 3D es esquemática: (nivel de arranque + pisos) x 3 m. El catastro "
            "no publica alturas en metros; CONALTURA es un desplazamiento en pisos (por "
            "ejemplo, un voladizo que arranca en el piso 1).",
            "El área construida estimada es huella x pisos publicados; no incluye sótanos "
            "ni mezzanines y no sustituye el área catastral oficial.",
            "Cero pisos se trata como valor no válido para un bloque construido y se "
            "informa como fuera de rango.",
        ),
        max_radius_m=1_500,
        feature_id_limit=30_000,
        map_field="floors",
        map_breaks=(1, 3, 6, 11, 21),
    )


_SEVERITY = {"CON MUERTOS": "Con muertos", "CON HERIDOS": "Con heridos", "SOLO DANOS": "Solo daños"}
_CRASH_CLASS = {
    "CHOQUE": "Choque",
    "ATROPELLO": "Atropello",
    "CAIDA DE OCUPANTE": "Caída de ocupante",
    "VOLCAMIENTO": "Volcamiento",
    "INCENDIO": "Incendio",
    "AUTOLESION": "Autolesión",
    "OTRO": "Otro",
}
_WEEKDAYS = {
    "1": "Lunes",
    "2": "Martes",
    "3": "Miércoles",
    "4": "Jueves",
    "5": "Viernes",
    "6": "Sábado",
    "7": "Domingo",
}


def bogota_crashes_spec(city: GeoCity) -> CityLayerSpec:
    return CityLayerSpec(
        layer_id="bogota-crashes",
        city=city,
        theme="road_safety",
        analytics="events",
        title="Siniestros viales · SIMUR Bogotá",
        description=(
            "Siniestros viales registrados por la Secretaría Distrital de Movilidad "
            "(SIGAT/SIMUR), un registro por formulario IPAT, con fecha, hora, "
            "gravedad y clase. Fuente actualizada diariamente."
        ),
        geometry_kind="point",
        source=ArcGisSource(
            service_url=(
                "https://sig.simur.gov.co/arcgis/rest/services/Accidentalidad/"
                "WSAcidentalidad_Publico/FeatureServer/0"
            ),
            scope_filter="ANO_OCURRENCIA_ACC >= 2015",
            title="Siniestro (WSAcidentalidad_Publico)",
            publisher="Secretaría Distrital de Movilidad · SIMUR",
            landing_page="https://datos.movilidadbogota.gov.co/",
            terms_url=None,
            content_period="Siniestros registrados desde 2015, con actualización diaria",
            content_date=None,
            host_policy_id="geo_simur",
        ),
        fields=(
            CityField("FORMULARIO", "form_id", "code", "VARCHAR", "Formulario IPAT"),
            CityField("FECHA_OCURRENCIA_ACC", "occurred_on", "date", "DATE", "Fecha"),
            CityField(
                "ANO_OCURRENCIA_ACC",
                "year",
                "measure",
                "SMALLINT",
                "Año",
                None,
                2000,
                2100,
                tile=True,
            ),
            CityField(
                "FECHA_OCURRENCIA_ACC",
                "weekday",
                "category",
                "SMALLINT",
                "Día de la semana",
                categories=_WEEKDAYS,
                transform="weekday_of_date",
            ),
            CityField(
                "FECHA_OCURRENCIA_ACC",
                "year_month",
                "code",
                "VARCHAR",
                "Mes",
                transform="year_month_of_date",
            ),
            CityField(
                "HORA_OCURRENCIA_ACC",
                "hour",
                "hour",
                "SMALLINT",
                "Hora",
                "hora",
                0,
                23,
                transform="hour_of_text",
                tile=True,
            ),
            CityField(
                "GRAVEDAD",
                "severity",
                "category",
                "VARCHAR",
                "Gravedad",
                categories=_SEVERITY,
                tile=True,
            ),
            CityField(
                "CLASE_ACC",
                "crash_class",
                "category",
                "VARCHAR",
                "Clase",
                categories=_CRASH_CLASS,
                tile=True,
            ),
            CityField("LOCALIDAD", "locality", "code", "VARCHAR", "Localidad"),
        ),
        tile_layer_name="events",
        tile_zooms=(14,),
        method_notes=(
            "Los conteos son registros de siniestros (un formulario IPAT por siniestro), "
            "no víctimas ni riesgo; cada hexágono H3 suma los siniestros cuyo punto cae en él.",
            "Desde 2023 los siniestros con solo daños casi no se registran (12.557 en 2022 "
            "frente a 1.115 en 2023). Para comparar años use solo siniestros con heridos "
            "o muertos.",
            "La ubicación es la publicada por la Secretaría de Movilidad; no se corrige ni se "
            "desplaza. La fuente no declara licencia en su servicio: consulte condiciones "
            "antes de redistribuir.",
        ),
        max_radius_m=3_000,
        feature_id_limit=0,
        map_field="severity",
    )


def _zone_spec(
    layer_id: str,
    *,
    theme: Literal["land", "hazard"],
    title: str,
    description: str,
    service: str,
    scope: str,
    publisher: str,
    landing: str,
    terms: str | None,
    period: str,
    content_date: date | None,
    host: str,
    fields: tuple[CityField, ...],
    category: str | None,
    value: str | None,
    edges: tuple[float, ...] = (),
    breaks: tuple[float, ...] = (),
    notes: tuple[str, ...] = (),
    precedence: tuple[str, ...] = (),
    page_size: int = 2_000,
    max_allowable_offset_m: float | None = None,
) -> CityLayerSpec:
    return CityLayerSpec(
        layer_id=layer_id,
        city=CITIES["bogota"],
        theme=theme,
        analytics="zones",
        title=title,
        description=description,
        geometry_kind="polygon",
        source=ArcGisSource(
            service_url=service,
            scope_filter=scope,
            title=title,
            publisher=publisher,
            landing_page=landing,
            terms_url=terms,
            content_period=period,
            content_date=content_date,
            host_policy_id=host,
            page_size=page_size,
            max_allowable_offset_m=max_allowable_offset_m,
        ),
        fields=fields,
        tile_layer_name="zones",
        tile_zooms=(11, 12, 13, 14),
        method_notes=(
            "Las áreas se calculan como la intersección exacta de cada polígono con el "
            "círculo, en MAGNA-SIRGAS origen nacional (EPSG:9377).",
            *notes,
        ),
        max_radius_m=5_000,
        feature_id_limit=0,
        map_field=category or value or fields[0].name,
        map_breaks=breaks,
        zone_category=category,
        zone_value=value,
        zone_value_edges=edges,
        hazard_precedence=precedence,
    )


def land_value_spec() -> CityLayerSpec:
    return _zone_spec(
        "bogota-land-value-2026",
        theme="land",
        title="Valor de referencia del suelo por manzana · 2026",
        description=(
            "Mediana del valor comercial por metro cuadrado de terreno en cada manzana "
            "(valor de referencia de Catastro Bogotá, vigencia 2026)."
        ),
        service=f"{_CATASTRO}/catastro/valorreferencia/MapServer/0",
        scope="ANO = DATE '2026-01-01'",
        publisher="Unidad Administrativa Especial de Catastro Distrital · IDECA",
        landing="https://datosabiertos.bogota.gov.co/dataset/valor-de-referencia-por-metro-cuadrado-de-terreno",
        terms=_CC_BY,
        period="Vigencia catastral 2026",
        content_date=date(2026, 1, 1),
        host="geo_catastro_bogota",
        fields=(
            CityField("MANCODIGO", "block_code", "code", "VARCHAR", "Manzana catastral"),
            CityField(
                "V_REF",
                "value_cop_m2",
                "measure",
                "DOUBLE",
                "Valor de referencia del terreno",
                "COP/m²",
                1,
                200_000_000,
                tile=True,
            ),
        ),
        category=None,
        value="value_cop_m2",
        edges=(0, 500_000, 1_000_000, 2_000_000, 3_000_000, 5_000_000, 8_000_000, 200_000_001),
        breaks=(0, 1_000_000, 2_000_000, 3_000_000, 5_000_000, 8_000_000),
        notes=(
            "El valor medio se pondera por el área de cada manzana dentro del círculo; "
            "es una referencia catastral, no un precio de transacción.",
        ),
    )


def land_use_spec() -> CityLayerSpec:
    uses = {
        name: name
        for name in (
            "Residencial",
            "Comercio y oficinas",
            "Dotacional",
            "Industrial",
            "Bodegas",
            "Depósitos y parqueaderos",
            "Otros",
        )
    }
    return _zone_spec(
        "bogota-land-use-2026",
        theme="land",
        title="Uso económico predominante por manzana · 2026",
        description=(
            "Grupo de uso económico con mayor área construida en cada manzana, según "
            "Catastro Bogotá (vigencia 2026)."
        ),
        service=f"{_CATASTRO}/catastro/usopredominante/MapServer/0",
        scope="ANO = DATE '2026-01-01'",
        publisher="Unidad Administrativa Especial de Catastro Distrital · IDECA",
        landing="https://datosabiertos.bogota.gov.co/dataset/uso-predominante-por-manzana",
        terms=_CC_BY,
        period="Vigencia catastral 2026",
        content_date=date(2026, 1, 1),
        host="geo_catastro_bogota",
        fields=(
            CityField("MANCODIGO", "block_code", "code", "VARCHAR", "Manzana catastral"),
            CityField(
                "GRUPOUSOECON",
                "use_group",
                "category",
                "VARCHAR",
                "Uso predominante",
                categories=uses,
                tile=True,
            ),
        ),
        category="use_group",
        value=None,
    )


def stratification_spec() -> CityLayerSpec:
    strata = {
        "1": "Estrato 1",
        "2": "Estrato 2",
        "3": "Estrato 3",
        "4": "Estrato 4",
        "5": "Estrato 5",
        "6": "Estrato 6",
        "0": "Sin estrato",
        "9": "Sin estrato",
        "7": "Sin información",
    }
    return _zone_spec(
        "bogota-stratification",
        theme="land",
        title="Estratificación socioeconómica por manzana",
        description=(
            "Estrato asignado a cada manzana por la Secretaría Distrital de Planeación "
            "según los actos administrativos vigentes."
        ),
        service=f"{_CATASTRO}/ordenamientoterritorial/estratificacion/MapServer/1",
        scope="1=1",
        publisher="Secretaría Distrital de Planeación · IDECA",
        landing="https://datosabiertos.bogota.gov.co/dataset/estratificacion-socioeconomica-urbana",
        terms=_CC_BY,
        period="Actos de estratificación vigentes (republicados en noviembre de 2025)",
        content_date=None,
        host="geo_catastro_bogota",
        fields=(
            CityField("CODIGO_MANZANA", "block_code", "code", "VARCHAR", "Manzana"),
            CityField(
                "ESTRATO",
                "stratum",
                "category",
                "VARCHAR",
                "Estrato",
                categories=strata,
                tile=True,
            ),
        ),
        category="stratum",
        value=None,
        notes=(
            "Los códigos 0 y 9 de la fuente significan «sin estrato» y se muestran juntos; "
            "el código 7 significa «sin información».",
        ),
    )


_HAZARD_LEVELS = {
    "3": "Amenaza alta",
    "2": "Amenaza media",
    "1": "Amenaza baja",
    "13": "Área no zonificable",
}
_SIRE = "https://app10.sire.gov.co/server/rest/services/Z_Normativo_Vigente"


def hazard_spec(key: str, title: str, service: str) -> CityLayerSpec:
    return _zone_spec(
        f"bogota-hazard-{key}",
        theme="hazard",
        title=f"Amenaza por {title} · POT 2021",
        description=(
            f"Zonificación normativa de amenaza por {title} del Plan de Ordenamiento "
            "Territorial de Bogotá (Decreto 555 de 2021), elaborada por el IDIGER."
        ),
        service=f"{_SIRE}/{service}",
        scope="1=1",
        publisher="IDIGER · Secretaría Distrital de Planeación",
        landing="https://datosabiertos.bogota.gov.co/dataset/amenazas-pot-bogota",
        terms=_CC_BY,
        period="Plan de Ordenamiento Territorial, Decreto 555 de 2021",
        content_date=date(2021, 12, 29),
        host="geo_sire_idiger",
        fields=(
            CityField(
                "categorizacion_amenaza",
                "level",
                "category",
                "VARCHAR",
                "Categoría de amenaza",
                categories=_HAZARD_LEVELS,
                tile=True,
            ),
            CityField("clase_suelo", "land_class", "code", "VARCHAR", "Clase de suelo"),
        ),
        category="level",
        value=None,
        notes=(
            "Las geometrías se leen del visor normativo del IDIGER (SIRE); la misma capa se "
            "publica con licencia CC BY 4.0 en el portal de datos abiertos de Bogotá.",
            "Es zonificación de amenaza normativa, no un pronóstico ni un evento ocurrido.",
            "El servidor generaliza los bordes con una tolerancia de 0,25 m: la fuente publica "
            "vértices a escala de centímetros que no cambian áreas ni asignaciones a esa escala.",
        ),
        precedence=("3", "2", "1", "13"),
        max_allowable_offset_m=0.25,
        # SIRE answers 1,000-row pages of these detailed polygons with a gateway error.
        page_size=200,
    )


def facilities_spec() -> CityLayerSpec:
    city = CITIES["bogota"]
    return CityLayerSpec(
        layer_id="bogota-facilities-2025",
        city=city,
        theme="facilities",
        analytics="sites",
        title="Equipamientos · DANE 2025",
        description=(
            "Equipamientos (educación, salud, culto, recreación, administración, "
            "seguridad y otros) identificados en la cartografía del Marco "
            "Geoestadístico Nacional 2025."
        ),
        geometry_kind="point",
        source=ArcGisSource(
            service_url=(
                "https://geoportal.dane.gov.co/mparcgis/rest/services/Equipamientos/"
                "Serv_Equipamientos_MGN_2025/FeatureServer/1"
            ),
            scope_filter=f"mpio_cdpmp='{city.divipola}'",
            title="Equipamientos MGN 2025",
            publisher="DANE",
            landing_page="https://geoportal.dane.gov.co/servicios/descarga-y-metadatos/datos-geoestadisticos/",
            terms_url=_DANE_TERMS,
            content_period="Marco Geoestadístico Nacional 2025",
            content_date=date(2025, 12, 31),
            host_policy_id="geo_dane_geoportal",
        ),
        fields=(
            CityField("utop_texto", "name", "code", "VARCHAR", "Nombre"),
            CityField("ngrup", "group", "category", "VARCHAR", "Grupo", tile=True),
            CityField("nsubgrup", "subgroup", "category", "VARCHAR", "Subgrupo"),
            CityField("nitem", "item", "code", "VARCHAR", "Tipo"),
        ),
        tile_layer_name="sites",
        tile_zooms=(12,),
        method_notes=(
            "Un equipamiento entra en la selección cuando su punto está dentro del círculo.",
            "Es un símbolo cartográfico de la edición 2025; no confirma operación, "
            "capacidad ni horario del establecimiento.",
        ),
        max_radius_m=5_000,
        feature_id_limit=10_000,
        map_field="group",
    )


class Profile:
    def filters(self, spec: CityLayerSpec) -> tuple[GeoFilterDescriptor, ...]:
        return ()

    def closed_filters(
        self, spec: CityLayerSpec, filters: Mapping[str, Sequence[str | float]]
    ) -> tuple[GeoFilter, ...]:
        """Translate declared filters into closed P06 predicates; reject anything else."""

        declared = {item.name: item for item in self.filters(spec)}
        unknown = set(filters) - set(declared)
        if unknown:
            raise ContractViolation("Unknown layer filter.", code="GEO_FILTER_UNKNOWN")
        closed = []
        for name, values in filters.items():
            descriptor = declared[name]
            if descriptor.kind == "range":
                low, high = _range(values)
                if not descriptor.minimum <= low <= high <= descriptor.maximum:
                    raise ContractViolation("Range filter invalid.", code="GEO_FILTER_INVALID")
                closed.append(GeoFilter(name, "between", (low, high)))
            else:
                chosen = tuple(str(value) for value in values)
                if not chosen or set(chosen) - set(descriptor.options or {}):
                    raise ContractViolation("Set filter invalid.", code="GEO_FILTER_INVALID")
                closed.append(GeoFilter(name, "in", chosen))
        return tuple(closed)

    def run(
        self,
        runtime: GeoLayerRuntime,
        dataset: Path,
        spec: CityLayerSpec,
        circle: GeoCircle | None,
        filters: Mapping[str, Sequence[str | float]],
    ) -> SelectionOutcome:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class SelectionOutcome:
    count: int
    totals: list[GeoValue]
    distributions: list[GeoDistribution]
    statistics: list[GeoStatistic]
    ids: tuple[int, ...] | None = None
    ids_truncated: bool = False


def _range(values: Sequence[str | float]) -> tuple[float, float]:
    try:
        low, high = (float(value) for value in values)
    except ValueError:
        raise ContractViolation("Range filter is invalid.", code="GEO_FILTER_INVALID") from None
    return low, high


def _circle(circle: GeoCircle | None) -> tuple[float, float, float] | None:
    return None if circle is None else (circle.lon, circle.lat, circle.radius_m)


def _parts(
    spec: CityLayerSpec,
    sums: Mapping[str, float | None],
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
                key=column, label=spec.field(column).label, value=sums[column] or 0.0
            )
            for column in columns
        ],
        note=note,
    )


def _categorized(
    spec: CityLayerSpec,
    column: str,
    rows: Sequence[tuple[str | None, float]],
    *,
    name: str,
    label: str,
    unit: str,
    order: Sequence[str] | None = None,
) -> GeoDistribution:
    labels = spec.field(column).categories or {}
    merged: dict[str, float] = {}
    for key, value in rows:
        text = "Sin dato" if key is None else labels.get(key, key)
        merged[text] = merged.get(text, 0.0) + value
    keys = list(merged)
    if order is not None:
        ranked = [labels.get(key, key) for key in order]
        keys = sorted(keys, key=lambda text: ranked.index(text) if text in ranked else len(ranked))
    return GeoDistribution(
        name=name,
        label=label,
        kind="category",
        unit=unit,
        items=[GeoDistributionItem(key=text, label=text, value=merged[text]) for text in keys],
    )


def _statistic(
    spec: CityLayerSpec, name: str, values: Mapping[str, float | int | None]
) -> GeoStatistic:
    item = spec.field(name)
    return GeoStatistic(
        name=name,
        label=item.label,
        unit=item.unit,
        count=int(values["count"] or 0),
        missing=int(values["missing"] or 0),
        minimum=values["min"],
        maximum=values["max"],
        mean=values["mean"],
        median=values["median"],
    )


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

    def run(self, runtime, dataset, spec, circle, filters):
        self.closed_filters(spec, filters)
        result = runtime.aggregate(
            dataset,
            GeoAggregateRequest(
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
            ),
        )
        sums = result.sums
        area_km2 = None if sums["area_m2"] is None else sums["area_m2"] / 1_000_000
        persons = sums["persons"]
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
                value=persons / area_km2 if persons is not None and area_km2 else None,
                unit="personas/km²",
            ),
        ]
        distributions = [
            _parts(spec, sums, "sex", "Personas por sexo", "personas", self.SEX),
            _parts(spec, sums, "age", "Personas por grupo de edad", "personas", self.AGE),
            _parts(
                spec,
                sums,
                "education",
                "Nivel educativo alcanzado",
                "personas",
                self.EDUCATION,
                "Base publicada por el DANE para la pregunta de nivel educativo.",
            ),
            _parts(spec, sums, "dwelling_type", "Tipo de vivienda", "viviendas", self.TYPES),
            _parts(spec, sums, "occupancy", "Condición de ocupación", "viviendas", self.OCCUPANCY),
            _parts(
                spec,
                sums,
                "stratum",
                "Estrato de la tarifa de energía",
                "viviendas",
                self.STRATA,
                "Viviendas con energía eléctrica según el estrato reportado.",
            ),
            _parts(
                spec,
                sums,
                "services",
                "Viviendas con servicios",
                "viviendas",
                self.SERVICES,
                "Cada barra es un conteo independiente; no son partes de un total.",
            ),
        ]
        return SelectionOutcome(
            result.count, totals, distributions, [], result.ids, result.ids_truncated
        )


class PopulationZonesProfile(Profile):
    """Whole statistical zones; no circle population or area apportionment."""

    def run(self, runtime, dataset, spec, circle, filters):
        self.closed_filters(spec, filters)
        age = tuple(item.name for item in spec.fields if item.name.startswith("age_"))
        result = runtime.aggregate(
            dataset,
            GeoAggregateRequest(
                sums=("persons", "men", "women", *age),
                circle=_circle(circle),
                id_limit=spec.feature_id_limit if circle else 0,
            ),
        )
        scope = "UPZ completas seleccionadas" if circle else "112 UPZ · Cabecera Municipal"
        totals = [
            GeoValue(name="zones", label="UPZ completas", value=result.count, unit="UPZ"),
            GeoValue(
                name="persons",
                label="Población proyectada 2026 de UPZ completas",
                value=result.sums["persons"],
                unit="personas",
            ),
            GeoValue(
                name="men",
                label="Hombres proyectados 2026",
                value=result.sums["men"],
                unit="personas",
            ),
            GeoValue(
                name="women",
                label="Mujeres proyectadas 2026",
                value=result.sums["women"],
                unit="personas",
            ),
        ]
        distributions = [
            _parts(
                spec,
                result.sums,
                "sex",
                "Proyección 2026 por sexo · UPZ completas",
                "personas",
                ("men", "women"),
                scope,
            ),
            _parts(
                spec,
                result.sums,
                "age",
                "Proyección 2026 por edad · UPZ completas",
                "personas",
                age,
                scope,
            ),
        ]
        return SelectionOutcome(
            result.count, totals, distributions, [], result.ids, result.ids_truncated
        )


_FLOOR_EDGES = (1, 2, 3, 4, 5, 6, 8, 11, 16, 21, 31, 151)
_FLOOR_LABELS = ("1", "2", "3", "4", "5", "6-7", "8-10", "11-15", "16-20", "21-30", "31+")


class BuildingsProfile(Profile):
    def filters(self, spec):
        return (
            GeoFilterDescriptor(name="floors", label="Pisos", kind="range", minimum=1, maximum=150),
        )

    def run(self, runtime, dataset, spec, circle, filters):
        result = runtime.aggregate(
            dataset,
            GeoAggregateRequest(
                sums=("area_m2",),
                weighted_sums=(("floor_area_m2", "area_m2", "floors"),),
                stats=("floors",),
                histograms=(GeoHistogram("floors_histogram", "floors", _FLOOR_EDGES),),
                categories=(
                    GeoCategory("basements", "basements", 8),
                    GeoCategory("cantilever", "cantilever", 3),
                    GeoCategory("improvement", "improvement", 3),
                ),
                filters=self.closed_filters(spec, filters),
                circle=_circle(circle),
                id_limit=spec.feature_id_limit if circle else 0,
            ),
        )
        floors = result.stats["floors"]
        totals = [
            GeoValue(
                name="buildings",
                label="Bloques de construcción",
                value=result.count,
                unit="registros",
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
        distributions = [
            GeoDistribution(
                name="floors",
                label="Bloques por número de pisos",
                kind="histogram",
                unit="registros",
                items=[
                    GeoDistributionItem(key=label, label=label, value=value)
                    for label, value in zip(
                        _FLOOR_LABELS, result.histograms["floors_histogram"], strict=True
                    )
                ],
                missing=floors["missing"],
            ),
            GeoDistribution(
                name="basements",
                label="Bloques por número de sótanos",
                kind="category",
                unit="registros",
                items=[
                    GeoDistributionItem(
                        key="unknown" if key is None else key,
                        label="Sin dato" if key is None else f"{key} sótano(s)",
                        value=value,
                    )
                    for key, value in sorted(
                        result.categories["basements"],
                        key=lambda row: (row[0] is None, int(row[0] or 0)),
                    )
                ],
            ),
            _categorized(
                spec,
                "cantilever",
                result.categories["cantilever"],
                name="cantilever",
                label="Voladizos",
                unit="registros",
                order=("1", "0"),
            ),
            _categorized(
                spec,
                "improvement",
                result.categories["improvement"],
                name="improvement",
                label="Mejoras sobre predio ajeno",
                unit="registros",
                order=("1", "0"),
            ),
        ]
        return SelectionOutcome(
            result.count,
            totals,
            distributions,
            [_statistic(spec, "floors", floors)],
            result.ids,
            result.ids_truncated,
        )


class EventsProfile(Profile):
    def filters(self, spec):
        this_year = datetime.now(UTC).year
        return (
            GeoFilterDescriptor(
                name="year",
                label="Años",
                kind="range",
                minimum=2015,
                maximum=this_year,
                default=f"2022,{this_year}",
            ),
            GeoFilterDescriptor(
                name="hour", label="Hora del día", kind="range", minimum=0, maximum=23
            ),
            GeoFilterDescriptor(
                name="severity",
                label="Gravedad",
                kind="set",
                options=dict(spec.field("severity").categories or {}),
            ),
            GeoFilterDescriptor(
                name="crash_class",
                label="Clase",
                kind="set",
                options=dict(spec.field("crash_class").categories or {}),
            ),
        )

    def run(self, runtime, dataset, spec, circle, filters):
        closed = self.closed_filters(spec, filters)
        this_year = datetime.now(UTC).year
        result = runtime.aggregate(
            dataset,
            GeoAggregateRequest(
                histograms=(
                    GeoHistogram("hours", "hour", tuple(range(25))),
                    GeoHistogram("years", "year", tuple(range(2015, this_year + 2))),
                ),
                categories=(
                    GeoCategory("severity", "severity", 8),
                    GeoCategory("crash_class", "crash_class", 12),
                    GeoCategory("weekday", "weekday", 8),
                    GeoCategory("locality", "locality", 24),
                ),
                filters=closed,
                circle=_circle(circle),
            ),
        )
        severity = {key: value for key, value in result.categories["severity"]}
        totals = [
            GeoValue(name="events", label="Siniestros", value=result.count, unit="siniestros"),
            GeoValue(
                name="fatal",
                label="Con muertos",
                value=severity.get("CON MUERTOS", 0),
                unit="siniestros",
            ),
            GeoValue(
                name="injury",
                label="Con heridos",
                value=severity.get("CON HERIDOS", 0),
                unit="siniestros",
            ),
            GeoValue(
                name="damage",
                label="Solo daños",
                value=severity.get("SOLO DANOS", 0),
                unit="siniestros",
            ),
        ]
        hours = result.histograms["hours"]
        distributions = [
            GeoDistribution(
                name="hour",
                label="Siniestros por hora",
                kind="histogram",
                unit="siniestros",
                items=[
                    GeoDistributionItem(key=str(h), label=f"{h:02d}", value=hours[h])
                    for h in range(24)
                ],
            ),
            _categorized(
                spec,
                "weekday",
                result.categories["weekday"],
                name="weekday",
                label="Por día de la semana",
                unit="siniestros",
                order=tuple(_WEEKDAYS),
            ),
            _categorized(
                spec,
                "severity",
                result.categories["severity"],
                name="severity",
                label="Por gravedad",
                unit="siniestros",
                order=tuple(_SEVERITY),
            ),
            _categorized(
                spec,
                "crash_class",
                result.categories["crash_class"],
                name="crash_class",
                label="Por clase",
                unit="siniestros",
            ),
            GeoDistribution(
                name="year",
                label="Siniestros por año",
                kind="histogram",
                unit="siniestros",
                items=[
                    GeoDistributionItem(key=str(year), label=str(year), value=value)
                    for year, value in zip(
                        range(2015, this_year + 1), result.histograms["years"], strict=True
                    )
                ],
                note="Desde 2023 casi no se registran siniestros con solo daños.",
            ),
            _categorized(
                spec,
                "locality",
                result.categories["locality"],
                name="locality",
                label="Por localidad",
                unit="siniestros",
            ),
        ]
        return SelectionOutcome(result.count, totals, distributions, [])


class ZonesProfile(Profile):
    def run(self, runtime, dataset, spec, circle, filters):
        self.closed_filters(spec, filters)
        result = runtime.zones(
            dataset,
            GeoZoneRequest(
                category=spec.zone_category,
                value=spec.zone_value,
                value_edges=spec.zone_value_edges,
                circle=_circle(circle),
            ),
        )
        hectares = result.area_m2 / 10_000
        totals = [
            GeoValue(name="zones", label="Polígonos", value=result.features, unit="polígonos"),
            GeoValue(name="area_ha", label="Área cubierta", value=hectares, unit="ha"),
        ]
        if result.reference_area_m2:
            totals.append(
                GeoValue(
                    name="coverage",
                    label="Cobertura del círculo",
                    value=100 * result.area_m2 / result.reference_area_m2,
                    unit="%",
                )
            )
        distributions: list[GeoDistribution] = []
        if spec.zone_category:
            distributions.append(
                _categorized(
                    spec,
                    spec.zone_category,
                    [(key, area / 10_000) for key, area, _ in result.categories],
                    name="area_by_category",
                    label=f"Área por {spec.field(spec.zone_category).label.lower()}",
                    unit="ha",
                    order=spec.hazard_precedence
                    or tuple(spec.field(spec.zone_category).categories or ()),
                )
            )
        if spec.zone_value:
            item = spec.field(spec.zone_value)
            totals.append(
                GeoValue(
                    name="value_mean",
                    label=f"{item.label} (media ponderada por área)",
                    value=result.value_mean_by_area,
                    unit=item.unit,
                )
            )
            edges = spec.zone_value_edges
            distributions.append(
                GeoDistribution(
                    name="area_by_value",
                    label=f"Área por rango de {item.label.lower()}",
                    kind="histogram",
                    unit="ha",
                    items=[
                        GeoDistributionItem(
                            key=str(low),
                            label=_money_range(low, high, last=index == len(edges) - 2),
                            value=area / 10_000,
                        )
                        for index, (low, high, area) in enumerate(
                            zip(edges[:-1], edges[1:], result.value_histogram_area, strict=True)
                        )
                    ],
                )
            )
        return SelectionOutcome(result.features, totals, distributions, [])


def _money_range(low: float, high: float, *, last: bool) -> str:
    def millions(value: float) -> str:
        return f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".") + " M"

    return f"{millions(low)}+" if last else f"{millions(low)}-{millions(high)}"


class SitesProfile(Profile):
    def run(self, runtime, dataset, spec, circle, filters):
        self.closed_filters(spec, filters)
        result = runtime.aggregate(
            dataset,
            GeoAggregateRequest(
                categories=(
                    GeoCategory("group", "group", 24),
                    GeoCategory("subgroup", "subgroup", 24),
                ),
                circle=_circle(circle),
                id_limit=spec.feature_id_limit if circle else 0,
            ),
        )
        totals = [GeoValue(name="sites", label="Equipamientos", value=result.count, unit="sitios")]
        distributions = [
            _categorized(
                spec,
                "group",
                result.categories["group"],
                name="group",
                label="Por grupo",
                unit="sitios",
            ),
            _categorized(
                spec,
                "subgroup",
                result.categories["subgroup"],
                name="subgroup",
                label="Por subgrupo",
                unit="sitios",
            ),
        ]
        return SelectionOutcome(
            result.count, totals, distributions, [], result.ids, result.ids_truncated
        )


PROFILES: dict[str, Profile] = {
    "census_blocks": CensusProfile(),
    "population_zones": PopulationZonesProfile(),
    "buildings": BuildingsProfile(),
    "events": EventsProfile(),
    "zones": ZonesProfile(),
    "sites": SitesProfile(),
}


def layer_specs() -> tuple[CityLayerSpec, ...]:
    """Every reviewed layer, in catalog order."""

    from cpdi_geography.city_population import population_spec

    bogota = CITIES["bogota"]
    return (
        population_spec(),
        census_spec(bogota),
        buildings_spec(bogota),
        bogota_crashes_spec(bogota),
        land_value_spec(),
        land_use_spec(),
        stratification_spec(),
        hazard_spec("flood", "inundación", "AmenazaRiesgo_Inundacion_POT/FeatureServer/3"),
        hazard_spec("ponding", "encharcamiento", "Amenaza_Encharcamiento_POT/FeatureServer/0"),
        hazard_spec(
            "landslide", "movimientos en masa", "AmenazaRiesgo_Movimientos_Masa_POT/FeatureServer/2"
        ),
        hazard_spec(
            "torrential",
            "avenidas torrenciales",
            "AmenazaRiesgo_Avenidas_Torrenciales_POT/FeatureServer/2",
        ),
        facilities_spec(),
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
