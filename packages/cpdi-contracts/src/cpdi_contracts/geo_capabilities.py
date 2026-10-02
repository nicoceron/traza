"""Closed serving bindings for the reviewed retained city layers.

This is a capability allowlist, not a copy of source specifications. P14 owns
source meaning and a coverage check requires an exact one-to-one correspondence.
"""

from typing import Literal, get_args

from cpdi_contracts.errors import NotFound

GeoCapabilityId = Literal[
    "geo:bogota-population-upz-2026",
    "geo:bogota-census-2018",
    "geo:bogota-buildings",
    "geo:bogota-crashes",
    "geo:bogota-land-value-2026",
    "geo:bogota-land-use-2026",
    "geo:bogota-stratification",
    "geo:bogota-hazard-flood",
    "geo:bogota-hazard-ponding",
    "geo:bogota-hazard-landslide",
    "geo:bogota-hazard-torrential",
    "geo:bogota-facilities-2025",
    "geo:medellin-census-2018",
    "geo:cali-census-2018",
    "geo:barranquilla-census-2018",
    "geo:bucaramanga-census-2018",
]
GEO_CAPABILITY_IDS: tuple[str, ...] = get_args(GeoCapabilityId)
GEO_LAYER_IDS: tuple[str, ...] = tuple(item.removeprefix("geo:") for item in GEO_CAPABILITY_IDS)


GEO_CAPABILITY_LABELS = dict(
    zip(
        GEO_CAPABILITY_IDS,
        (
            "Bogotá · Población proyectada por UPZ, 2026",
            "Bogotá · Censo de población y vivienda, 2018",
            "Bogotá · Construcciones catastrales",
            "Bogotá · Siniestros viales SIMUR",
            "Bogotá · Valor de referencia del suelo, 2026",
            "Bogotá · Uso económico del suelo, 2026",
            "Bogotá · Estratificación socioeconómica",
            "Bogotá · Amenaza por inundación",
            "Bogotá · Amenaza por encharcamiento",
            "Bogotá · Amenaza por movimientos en masa",
            "Bogotá · Amenaza por avenidas torrenciales",
            "Bogotá · Equipamientos, 2025",
            "Medellín · Censo de población y vivienda, 2018",
            "Cali · Censo de población y vivienda, 2018",
            "Barranquilla · Censo de población y vivienda, 2018",
            "Bucaramanga · Censo de población y vivienda, 2018",
        ),
        strict=True,
    )
)


def geo_capability_id(layer_id: str) -> str:
    if layer_id not in GEO_LAYER_IDS:
        raise NotFound("Reviewed geo layer not found.", code="GEO_LAYER_NOT_FOUND")
    return "geo:" + layer_id


def geo_layer_id(capability_id: str) -> str:
    if capability_id not in GEO_CAPABILITY_IDS:
        raise NotFound("Geo capability not found.", code="CAPABILITY_NOT_FOUND")
    return capability_id.removeprefix("geo:")
