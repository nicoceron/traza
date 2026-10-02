"""Isolated SDP projection semantics and publication; fixture counts are not source facts."""

import copy
import dataclasses
from datetime import UTC, datetime

import pytest

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.geo_city import GeoAcquisition, GeoCircle, GeoLayerManifest
from cpdi_geography import (
    CityGeoService,
    CityLayerStore,
    FeatureStager,
    build_revision,
    layer_specs,
)
from cpdi_geography.city_population import (
    AGE_LABELS,
    AGE_TOTALS,
    TABLE,
    PopulationJoinStager,
    population_spec,
    reviewed_population_rows,
)

NOW = datetime(2026, 10, 2, 12, tzinfo=UTC)


def population_rows():
    values = {
        **{f"Hombres_{age}": 1 for age in AGE_LABELS},
        **{f"Mujeres_{age}": 2 for age in AGE_LABELS},
        **dict.fromkeys(AGE_TOTALS, 3),
        "Total_Hombres": 18,
        "Total_Mujeres": 36,
        "Total": 54,
    }
    return [
        {
            "Departamento": "11",
            "Nombre Departamento": "Bogotá, D.C.",
            "Municipio": "11001",
            "Nombre municipio": "Bogotá, D.C.",
            "Código Localidad": 1,
            "Nombre Localidad": "Isolated",
            "Código UPZ": f"{code:03d}",
            "Nombre UPZ": f"Isolated UPZ {code}",
            "Área": "Cabecera Municipal",
            "AÑO": year,
            **values,
        }
        for year in range(2005, 2036)
        for code in range(1, 113)
    ]


def boundary_features():
    features = []
    for index in range(112):
        # Separate test-only zones; tiny circles select one whole zone, not prorated persons.
        lon, lat, step = -74.1 + (index % 14) * 0.002, 4.6 + (index // 14) * 0.002, 0.001
        ring = [
            [lon, lat],
            [lon + step, lat],
            [lon + step, lat + step],
            [lon, lat + step],
            [lon, lat],
        ]
        features.append(
            {
                "id": index + 1,
                "properties": {"CODIGO_UPZ": str(index + 1), "NOMBRE": f"UPZ {index + 1}"},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )
    return features


def acquisition():
    return GeoAcquisition(
        source_metadata_sha256="a" * 64,
        count_before=112,
        count_after=112,
        pages=1,
        page_receipts_sha256="b" * 64,
        retrieved_from=NOW,
        retrieved_to=NOW,
    )


def build_population(root, *, invalid_geometry=False):
    spec = population_spec()
    boundaries = boundary_features()
    if invalid_geometry:
        boundaries[0]["geometry"] = None
    with FeatureStager(spec, root / "staging.parquet") as stager:
        join = PopulationJoinStager(stager, reviewed_population_rows(population_rows()))
        join.add(boundaries)
        receipt = join.receipt(spec, acquisition(), digest=TABLE.file_sha256, size=TABLE.file_bytes)
    return build_revision(
        spec,
        staging=root / "staging.parquet",
        stager=stager,
        acquisition=acquisition(),
        table_join=receipt,
        work=root / "revision",
        scratch=root / "duck",
        memory_limit_mb=256,
        now=NOW,
    )


def test_exact_edition_filters_year_and_reconciles_all_sex_age_totals():
    selected = reviewed_population_rows(population_rows())
    assert len(selected) == 112 and set(selected) == {str(i) for i in range(1, 113)}
    assert sum(row["Total"] for row in selected.values()) == 112 * 54
    assert {row["AÑO"] for row in selected.values()} == {2026}


@pytest.mark.parametrize(
    "fault,code",
    [
        ("duplicate", "GEO_POPULATION_DUPLICATE"),
        ("missing", "GEO_POPULATION_ROW_COUNT"),
        ("null", "GEO_POPULATION_VALUE_INVALID"),
        ("negative", "GEO_POPULATION_VALUE_INVALID"),
        ("fractional", "GEO_POPULATION_VALUE_INVALID"),
        ("subtotal", "GEO_POPULATION_TOTAL_MISMATCH"),
        ("scope", "GEO_POPULATION_SCOPE_CHANGED"),
        ("municipality", "GEO_POPULATION_SCOPE_CHANGED"),
        ("schema", "GEO_POPULATION_SCHEMA_CHANGED"),
        ("code", "GEO_POPULATION_CODE_INVALID"),
        ("changed_code", "GEO_POPULATION_YEAR_COVERAGE"),
    ],
)
def test_invalid_source_values_and_partitions_abort(fault, code):
    rows = population_rows()
    if fault == "duplicate":
        rows[0] = copy.deepcopy(rows[1])
    elif fault == "missing":
        rows.pop()
    elif fault == "null":
        rows[0]["Total"] = None
    elif fault == "negative":
        rows[0]["Total"] = -1
    elif fault == "fractional":
        rows[0]["Total"] = 1.5
    elif fault == "subtotal":
        rows[0]["Total_Hombres"] += 1
    elif fault == "scope":
        rows[0]["Área"] = "Resto"
    elif fault == "municipality":
        rows[0]["Municipio"] = "05001"
    elif fault == "schema":
        rows[0]["extra"] = 0
    elif fault == "code":
        rows[0]["Código UPZ"] = "001a"
    else:
        rows[0]["Código UPZ"] = "999"
    with pytest.raises(IntegrityFailure) as error:
        reviewed_population_rows(rows)
    assert error.value.to_error_detail().code == code


@pytest.mark.parametrize(
    "fault,code",
    [
        ("duplicate", "GEO_POPULATION_BOUNDARY_DUPLICATE"),
        ("foreign", "GEO_POPULATION_BOUNDARY_UNMATCHED"),
        ("missing", "GEO_POPULATION_TABLE_UNMATCHED"),
        ("null", "GEO_POPULATION_CODE_INVALID"),
    ],
)
def test_join_requires_exact_one_to_one_codes(tmp_path, fault, code):
    features = boundary_features()
    if fault == "duplicate":
        features[1]["properties"]["CODIGO_UPZ"] = "001"
    elif fault == "foreign":
        features[1]["properties"]["CODIGO_UPZ"] = "999"
    elif fault == "missing":
        features.pop()
    else:
        features[1]["properties"]["CODIGO_UPZ"] = None
    with FeatureStager(population_spec(), tmp_path / "stage.parquet") as stager:
        join = PopulationJoinStager(stager, reviewed_population_rows(population_rows()))
        with pytest.raises(IntegrityFailure) as error:
            join.add(features)
            join.receipt(
                population_spec(), acquisition(), digest=TABLE.file_sha256, size=TABLE.file_bytes
            )
        assert error.value.to_error_detail().code == code


def test_dropped_geometry_prevents_publishing_partial_population(tmp_path):
    with pytest.raises(IntegrityFailure) as error:
        build_population(tmp_path, invalid_geometry=True)
    assert error.value.to_error_detail().code == "GEO_POPULATION_JOIN_INVALID"
    assert not (tmp_path / "revision" / "manifest.json").exists()


def test_retained_population_catalog_selection_and_provenance(tmp_path):
    manifest, built = build_population(tmp_path)
    CityLayerStore(tmp_path / "geo").publish(manifest, built)
    service = CityGeoService(tmp_path / "geo", scratch=tmp_path / "queries", memory_limit_mb=256)
    layer = service.catalog().layers[0]
    assert layer.analytics == "population_zones"
    assert layer.source.service_url == TABLE.file_url
    assert layer.table_join.boundary_source.service_url.endswith(
        "unidadplaneamientozonal/MapServer/0"
    )
    assert layer.table_join.parser_warnings == ("FORMULAS_USE_CACHED_VALUES",)
    all_zones = service.selection(layer.layer_id, None, {}, revision_id=layer.revision_id)
    assert all_zones.count == 112 and all_zones.totals[1].value == 112 * 54
    assert "Cabecera Municipal" in all_zones.method
    circle = service.selection(layer.layer_id, GeoCircle(lon=-74.0995, lat=4.6005, radius_m=10), {})
    assert circle.count == 1 and circle.totals[1].value == 54
    assert "NO estima población dentro del círculo" in circle.method
    assert not circle.related_revisions and {d.name for d in circle.distributions} == {"age", "sex"}
    tampered = manifest.model_dump(mode="json")
    tampered["table_join"]["table_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        GeoLayerManifest.model_validate(tampered)
    changed = dataclasses.replace(
        population_spec(), table_projection=dataclasses.replace(TABLE, file_sha256="c" * 64)
    )
    assert changed.spec_sha256 != population_spec().spec_sha256


LEGACY_HASHES = {
    "barranquilla-census-2018": "b3d9f54f07304568db8d9895ada6ed2861b996a38fcdb689dc98fac49b4d86d6",
    "bogota-buildings": "ff60472b2bd309407318b1313b695564c426df5984dc78676653fec8a736cde7",
    "bogota-census-2018": "e5685715f2af9953944cfb1320e5166d5b0439fe084a3e6f09af53442b8139ed",
    "bogota-crashes": "90d8298de9509f1c16b17eb950e0ee23d282b6650876aa4804691456c75646f1",
    "bogota-facilities-2025": "b9eb9314a98c60708205e0666360ae18aedcae590540a36ab1586dbe7f7534af",
    "bogota-hazard-flood": "3c791b828f0817817941eefe23b435d0394dacf0ebb7b563046a0a293b6ef7d5",
    "bogota-hazard-landslide": "1ecd87cadc6d7ce952648f6fd24b1d07519410dc093dfe306e7ac84b8120955a",
    "bogota-hazard-ponding": "fc14124bc0ddf1b3f62f6a4304f128283749d85123167191c1e6c4c84dfb148f",
    "bogota-hazard-torrential": "e6a07732c0c011be47d47cca4ffb88008968daee725c7655e605828c902482a8",
    "bogota-land-use-2026": "4a805778c983c1d0664af22f2050a8fbc9133239f86999758baefc287c7fbaf6",
    "bogota-land-value-2026": "2d3f73d3dca8b0833e9c58fdd6d307ac62f7f626eea7a3c2aaf1f35235e1881d",
    "bogota-stratification": "6d49afd6125b407ce0e03a89ea3463595b53cb3149f867cfb8b1add221fd9731",
    "bucaramanga-census-2018": "73b4089bfd76fcd3f7e59c0a313e182e6ae8e1d8924ec6d6ea56e9514699f842",
    "cali-census-2018": "24a69ca69743c4b787d682a4d90010053e1bf77ac16ffe7d64bdff0d2a7accac",
    "medellin-census-2018": "dcf2848bc39afa2b0d5753aa62ca1f196ca9b280e9b3ff0f44117757c50d3fad",
}


def test_every_existing_spec_retains_its_pre_projection_hash():
    current = {spec.layer_id: spec.spec_sha256 for spec in layer_specs()}
    assert {name: current[name] for name in LEGACY_HASHES} == LEGACY_HASHES
