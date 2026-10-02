"""City geo layers over synthetic test-only features; no source data is invented."""

from __future__ import annotations

import dataclasses
import gzip
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation, DependencyUnavailable, IntegrityFailure, NotFound
from cpdi_contracts.geo_city import GeoAcquisition, GeoCircle, GeoLayerManifest
from cpdi_geography import (
    CityGeoService,
    CityLayerStore,
    FeatureStager,
    build_revision,
    derive_exposure,
    exposure_pairs,
    layer_spec,
    layer_specs,
)

NOW = datetime(2026, 9, 30, 12, tzinfo=UTC)


def block(fid: int, lon: float, lat: float, persons: int, **overrides) -> dict:
    spec = layer_spec("bogota-census-2018")
    properties = {item.source: 0 for item in spec.fields}
    properties["COD_DANE_A"] = f"11001{fid:017d}"
    properties.update(
        TP27_PERSO=persons, TP32_1_SEX=persons // 2, TP32_2_SEX=persons - persons // 2
    )
    properties.update(overrides)
    size = 0.0008
    ring = [[lon, lat], [lon + size, lat], [lon + size, lat + size], [lon, lat + size], [lon, lat]]
    return {
        "id": fid,
        "properties": properties,
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


def acquisition(rows: int) -> GeoAcquisition:
    return GeoAcquisition(
        source_metadata_sha256="a" * 64,
        count_before=rows,
        count_after=rows,
        pages=1,
        page_receipts_sha256="b" * 64,
        retrieved_from=NOW - timedelta(minutes=5),
        retrieved_to=NOW,
    )


def publish(root: Path, features: list[dict], spec=None, now: datetime = NOW) -> GeoLayerManifest:
    spec = spec or layer_spec("bogota-census-2018")
    work = root / ".work" / now.strftime("%H%M%S%f")
    staging = work / "staging.parquet"
    with FeatureStager(spec, staging) as stager:
        stager.add(features)
    manifest, built = build_revision(
        spec,
        staging=staging,
        stager=stager,
        acquisition=acquisition(len(features)),
        work=work / "revision",
        scratch=work / "duck",
        memory_limit_mb=256,
        now=now,
    )
    CityLayerStore(root).publish(manifest, built)
    return manifest


@pytest.fixture
def published(tmp_path: Path) -> tuple[Path, GeoLayerManifest]:
    features = [
        block(1, -74.0800, 4.6100, 120, TP19_EE_E3=30, TP19_EE_E4=10),
        block(2, -74.0790, 4.6110, 80, TP27_PERSO=-1),
        block(3, -74.0500, 4.6500, 300),
        block(4, -74.0801, 4.6101, 40, TP34_1_EDA=None),
    ]
    return tmp_path, publish(tmp_path, features)


def test_every_reviewed_spec_is_unique_and_hashable() -> None:
    ids = [spec.layer_id for spec in layer_specs()]
    assert len(ids) == len(set(ids)) and "bogota-buildings" in ids
    assert all(len(spec.spec_sha256) == 64 for spec in layer_specs())
    # Every active control must be reproducible by the point/polygon renderer.
    for spec in layer_specs():
        assert {item.name for item in spec.filters()} <= set(spec.tile_properties())


def test_stager_accounts_for_missing_and_out_of_range_values(tmp_path: Path) -> None:
    spec = layer_spec("bogota-buildings")
    base = {"CONCODIGO": "A", "LOTECODIGO": "L", "CONNSOTANO": 0, "CONTSEMIS": 0}
    features = [
        {
            "id": 1,
            "properties": {**base, "CONNPISOS": 3, "CONVOLADIZ": 1, "CONMEJORA": 1, "CONALTURA": 0},
            "geometry": None,
        },
        {
            "id": 2,
            "properties": {
                **base,
                "CONNPISOS": 2.5,
                "CONNSOTANO": 99,
                "CONTSEMIS": 7,
                "CONVOLADIZ": 0,
                "CONMEJORA": 0,
                "CONALTURA": -12,
            },
            "geometry": None,
        },
        {
            "id": 3,
            "properties": {
                **base,
                "CONNPISOS": 0,
                "CONVOLADIZ": None,
                "CONMEJORA": 0,
                "CONALTURA": 1.5,
            },
            "geometry": None,
        },
    ]
    with FeatureStager(spec, tmp_path / "s.parquet") as stager:
        stager.add(features)
    # A zero level offset is a real value (ground level), unlike the old metres reading;
    # fractional or zero floors are invalid, never rounded; unpublished stays missing.
    assert stager.missing == {**{name: 0 for name in stager.missing}, "cantilever": 1}
    assert stager.out_of_range == {
        **{name: 0 for name in stager.out_of_range},
        "floors": 2,
        "basements": 1,
        "semi_basement": 1,
        "level_offset": 1,
    }
    with (
        pytest.raises(IntegrityFailure, match="repeated"),
        FeatureStager(spec, tmp_path / "d.parquet") as again,
    ):
        again.add([features[0], features[0]])
    assert not (tmp_path / "d.parquet").exists()


def test_event_fields_derive_hour_weekday_and_month(tmp_path: Path) -> None:
    import pyarrow.parquet as pq

    spec = layer_spec("bogota-crashes")
    day = int(datetime(2026, 9, 27, tzinfo=UTC).timestamp() * 1000)  # a Sunday
    base = {
        "FORMULARIO": "A1",
        "ANO_OCURRENCIA_ACC": 2026,
        "FECHA_OCURRENCIA_ACC": day,
        "GRAVEDAD": "CON HERIDOS",
        "CLASE_ACC": "ATROPELLO",
        "LOCALIDAD": "KENNEDY",
    }
    point = {"type": "Point", "coordinates": [-74.15, 4.63]}
    features = [
        {"id": 1, "properties": {**base, "HORA_OCURRENCIA_ACC": "07:45:00"}, "geometry": point},
        {
            "id": 2,
            "properties": {**base, "HORA_OCURRENCIA_ACC": "sin hora", "GRAVEDAD": "LEVE"},
            "geometry": point,
        },
    ]
    with FeatureStager(spec, tmp_path / "e.parquet") as stager:
        stager.add(features)
    rows = pq.read_table(tmp_path / "e.parquet").to_pylist()
    assert (rows[0]["hour"], rows[0]["weekday"], rows[0]["year_month"]) == (7, 7, "2026-09")
    assert rows[0]["h3_r9"] and rows[0]["severity"] == "CON HERIDOS"
    # Unparseable hours and unknown severities are counted, not guessed.
    assert rows[1]["hour"] is None and rows[1]["severity"] is None
    assert (stager.out_of_range["hour"], stager.out_of_range["severity"]) == (1, 1)


def test_stager_rejects_source_schema_drift(tmp_path: Path) -> None:
    spec = layer_spec("bogota-buildings")
    with (
        pytest.raises(IntegrityFailure, match="schema"),
        FeatureStager(spec, tmp_path / "s.parquet") as stager,
    ):
        stager.add([{"id": 1, "properties": {"CONCODIGO": "A"}, "geometry": None}])


def test_published_manifest_accounts_rows_and_binds_files(published) -> None:
    root, manifest = published
    assert manifest.quality.source_rows == 4 == manifest.quality.retained
    assert manifest.quality.values_out_of_range == {"persons": 1}
    assert manifest.quality.values_missing == {"age_1": 1}
    assert manifest.tiles.tile_count > 0 and manifest.tiles.properties == ["persons"]
    store = CityLayerStore(root)
    assert store.current("bogota-census-2018") == manifest


def test_selection_uses_complete_layer_and_reports_method(published) -> None:
    root, manifest = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    near = service.selection(
        "bogota-census-2018", GeoCircle(lon=-74.0797, lat=4.6104, radius_m=300), {}
    )
    assert near.revision_id == manifest.revision_id and near.count == 3
    assert near.feature_ids == [1, 2, 4]
    totals = {value.name: value.value for value in near.totals}
    # The out-of-range block counts as a block but contributes no persons.
    assert totals["blocks"] == 3 and totals["persons"] == 160
    strata = next(item for item in near.distributions if item.name == "stratum")
    assert {item.key: item.value for item in strata.items}["stratum_3"] == 30
    city = service.selection("bogota-census-2018", None, {})
    assert city.count == 4 and city.feature_ids is None
    with pytest.raises(ContractViolation, match="radius"):
        service.selection("bogota-census-2018", GeoCircle(lon=-74.08, lat=4.61, radius_m=9000), {})
    with pytest.raises(ContractViolation):
        service.selection("bogota-census-2018", None, {"floors": ["1", "2"]})


def test_catalog_tiles_and_unpublished_layers(published) -> None:
    root, manifest = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    catalog = service.catalog()
    assert [layer.layer_id for layer in catalog.layers] == ["bogota-census-2018"]
    assert catalog.cities[0].divipola == "11001"
    with pytest.raises(NotFound):
        service.selection("bogota-buildings", None, {})
    x, y = 4820, 7981
    tile = service.tile("bogota-census-2018", manifest.revision_id, 14, x, y)
    assert tile is not None and gzip.decompress(tile)
    assert service.tile("bogota-census-2018", manifest.revision_id, 14, 0, 0) is None
    assert service.tile("bogota-census-2018", manifest.revision_id, 9, x >> 5, y >> 5) is None
    with pytest.raises(ContractViolation, match="Unknown"):
        service.selection("atlantis-census", None, {})


def test_tampered_files_fail_closed(published) -> None:
    root, manifest = published
    tiles = (
        CityLayerStore(root).revision_dir(manifest.layer_id, manifest.revision_id) / "tiles.mbtiles"
    )
    with tiles.open("r+b") as handle:
        handle.seek(200)
        handle.write(b"\x00\x01")
    os.utime(tiles, ns=(1, 1))
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    catalog = service.catalog()
    # The damaged layer is reported, not served, and does not hide healthy layers.
    assert catalog.layers == [] and [item.layer_id for item in catalog.unavailable] == [
        "bogota-census-2018"
    ]
    assert catalog.unavailable[0].code == "GEO_LAYER_INTEGRITY"
    with pytest.raises(IntegrityFailure):
        service.selection("bogota-census-2018", None, {})


@pytest.mark.parametrize("filename", ["features.parquet", "tiles.mbtiles"])
def test_missing_retained_file_is_reported_without_failing_catalog(published, filename) -> None:
    root, manifest = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    assert len(service.catalog().layers) == 1  # verify, then remove a once-valid file
    (CityLayerStore(root).revision_dir(manifest.layer_id, manifest.revision_id) / filename).unlink()
    catalog = service.catalog()
    assert catalog.layers == []
    assert catalog.unavailable[0].code == "GEO_LAYER_INTEGRITY"
    with pytest.raises(IntegrityFailure):
        service.selection(manifest.layer_id, None, {})


def test_revision_bound_selection_does_not_follow_a_new_publication(published) -> None:
    root, original = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    before = service.selection(original.layer_id, None, {}, revision_id=original.revision_id)
    fresh = publish(root, [block(1, -74.08, 4.61, 99)], now=NOW + timedelta(seconds=1))
    pinned = service.selection(original.layer_id, None, {}, revision_id=original.revision_id)
    assert pinned == before
    latest = service.selection(original.layer_id, None, {})
    assert latest.revision_id == fresh.revision_id and latest.count == 1
    publish(root, [block(1, -74.08, 4.61, 101)], now=NOW + timedelta(seconds=2))
    with pytest.raises(NotFound) as missing:
        service.selection(original.layer_id, None, {}, revision_id=original.revision_id)
    assert missing.value.to_error_detail().code == "GEO_REVISION_UNAVAILABLE"


def test_changed_specification_retires_old_revision(tmp_path: Path) -> None:
    spec = dataclasses.replace(layer_spec("bogota-census-2018"), title="Especificación anterior")
    publish(tmp_path, [block(1, -74.08, 4.61, 10)], spec=spec)
    service = CityGeoService(tmp_path, scratch=tmp_path / "serve", memory_limit_mb=256)
    catalog = service.catalog()
    # Not served, but listed with the reviewed title so the gap is visible until rebuilt.
    assert catalog.layers == []
    assert [
        (item.layer_id, item.city_id, item.title, item.code) for item in catalog.unavailable
    ] == [
        (
            "bogota-census-2018",
            "bogota",
            layer_spec("bogota-census-2018").title,
            "GEO_REVISION_RETIRED",
        )
    ]
    assert [city.city_id for city in catalog.cities] == ["bogota"]
    with pytest.raises(NotFound):
        service.selection("bogota-census-2018", None, {})


def test_publication_retains_previous_revision_and_prunes_older(tmp_path: Path) -> None:
    features = [block(1, -74.08, 4.61, 10)]
    first = publish(tmp_path, features, now=NOW)
    second = publish(tmp_path, features, now=NOW + timedelta(seconds=1))
    third = publish(tmp_path, features, now=NOW + timedelta(seconds=2))
    store = CityLayerStore(tmp_path)
    kept = sorted(
        path.name for path in (store.layer_dir("bogota-census-2018") / "revisions").iterdir()
    )
    assert kept == [second.revision_id, third.revision_id]
    assert store.current("bogota-census-2018") == third and first.revision_id not in kept
    with pytest.raises(ContractViolation, match="already"):
        store.publish(third, tmp_path / "missing")


def square(lon: float, lat: float, size: float) -> dict:
    ring = [[lon, lat], [lon + size, lat], [lon + size, lat + size], [lon, lat + size], [lon, lat]]
    return {"type": "Polygon", "coordinates": [ring]}


def flood(root: Path, now: datetime = NOW + timedelta(seconds=5)) -> GeoLayerManifest:
    return publish(
        root,
        [
            {
                "id": 1,
                "properties": {"categorizacion_amenaza": 3, "clase_suelo": "Urbano"},
                "geometry": square(-74.0802, 4.6098, 0.0015),
            },
            {
                "id": 2,
                "properties": {"categorizacion_amenaza": 1, "clase_suelo": "Urbano"},
                "geometry": square(-74.0810, 4.6090, 0.0040),
            },
        ],
        spec=layer_spec("bogota-hazard-flood"),
        now=now,
    )


def derive(root: Path):
    return derive_exposure(
        CityLayerStore(root),
        layer_spec("bogota-census-2018"),
        layer_spec("bogota-hazard-flood"),
        scratch=root / ".derive",
        now=NOW,
        memory_limit_mb=256,
    )


def exposure_of(service: CityGeoService):
    result = service.selection(
        "bogota-census-2018", GeoCircle(lon=-74.0797, lat=4.6104, radius_m=300), {}
    )
    return result, next(d for d in result.distributions if d.name == "exposure_bogota-hazard-flood")


def test_census_selection_reports_hazard_exposure_bound_to_both_revisions(published) -> None:
    root, census = published
    hazard = flood(root)
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    # Before the pair is derived the gap is stated, never computed per request.
    _, pending = exposure_of(service)
    assert pending.items == [] and pending.note.startswith("Pendiente")
    derivation = derive(root)
    assert (derivation.anchors.revision_id, derivation.zones.revision_id) == (
        census.revision_id,
        hazard.revision_id,
    )
    assert derive(root) == derivation  # idempotent for the same revision pair
    result, exposure = exposure_of(service)
    assert result.related_revisions == {"bogota-hazard-flood": hazard.revision_id}
    by_label = {item.label: item.value for item in exposure.items}
    # Blocks 1 and 4 sit in both zones and count once under the higher category.
    assert by_label["Amenaza alta"] == 160.0
    assert sum(by_label.values()) == 160.0
    zones = service.selection(
        "bogota-hazard-flood", GeoCircle(lon=-74.0797, lat=4.6104, radius_m=300), {}
    )
    shares = {item.label: item.value for item in zones.distributions[0].items}
    assert set(shares) == {"Amenaza alta", "Amenaza baja"} and all(v > 0 for v in shares.values())
    assert next(t for t in zones.totals if t.name == "coverage").value < 100


def test_exposure_pairs_join_census_and_hazard_layers_of_one_city() -> None:
    hazards = {
        spec.layer_id
        for spec in layer_specs()
        if spec.theme == "hazard" and spec.city.city_id == "bogota"
    }
    assert {
        zones.layer_id for _, zones in exposure_pairs(layer_spec("bogota-census-2018"))
    } == hazards
    assert [
        anchors.layer_id for anchors, _ in exposure_pairs(layer_spec("bogota-hazard-flood"))
    ] == ["bogota-census-2018"]
    assert exposure_pairs(layer_spec("cali-census-2018")) == []
    assert exposure_pairs(layer_spec("bogota-crashes")) == []


def test_tampered_exposure_derivation_is_reported_not_served(published) -> None:
    root, _ = published
    flood(root)
    derivation = derive(root)
    store = CityLayerStore(root)
    path = store.exposure_path(derivation.anchors, derivation.zones)
    with path.open("r+b") as handle:
        handle.seek(10)
        handle.write(b"\x00\x01")
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    result, exposure = exposure_of(service)
    assert result.count == 3 and exposure.items == [] and "integridad" in exposure.note


def test_derivations_follow_the_retained_revisions(published) -> None:
    root, _ = published
    first = flood(root, NOW + timedelta(seconds=5))
    old = derive(root)
    store = CityLayerStore(root)
    for offset in (6, 7):
        flood(root, NOW + timedelta(seconds=offset))
    # The first hazard revision is pruned, so its derivation goes with it.
    assert first.revision_id not in {
        path.name for path in (store.layer_dir("bogota-hazard-flood") / "revisions").iterdir()
    }
    assert not store.exposure_path(old.anchors, old.zones).exists()
    assert derive(root).zones.revision_id != first.revision_id


def test_busy_analytics_fail_retryably_instead_of_stacking_budgets(published) -> None:
    import threading

    root, _ = published
    service = CityGeoService(
        root, scratch=root / "serve", memory_limit_mb=256, slot_wait_seconds=0.05
    )
    entered, release = threading.Event(), threading.Event()
    original = service._runtime.aggregate

    def slow(*args, **kwargs):
        entered.set()
        release.wait(5)
        return original(*args, **kwargs)

    service._runtime.aggregate = slow
    worker = threading.Thread(target=lambda: service.selection("bogota-census-2018", None, {}))
    worker.start()
    assert entered.wait(5)
    with pytest.raises(DependencyUnavailable) as busy:
        service.selection("bogota-census-2018", None, {})
    assert busy.value.to_error_detail().code == "GEO_QUERY_BUSY"
    assert busy.value.to_error_detail().retryable
    release.set()
    worker.join(5)


def test_event_selection_filters_and_hexbins(tmp_path: Path) -> None:
    spec = layer_spec("bogota-crashes")
    day = int(datetime(2024, 3, 4, tzinfo=UTC).timestamp() * 1000)

    def crash(fid, lon, hour, severity, year=2024):
        return {
            "id": fid,
            "geometry": {"type": "Point", "coordinates": [lon, 4.63]},
            "properties": {
                "FORMULARIO": f"F{fid}",
                "ANO_OCURRENCIA_ACC": year,
                "FECHA_OCURRENCIA_ACC": day,
                "HORA_OCURRENCIA_ACC": f"{hour:02d}:10:00",
                "GRAVEDAD": severity,
                "CLASE_ACC": "CHOQUE",
                "LOCALIDAD": "KENNEDY",
            },
        }

    publish(
        tmp_path,
        [
            crash(1, -74.1500, 7, "CON HERIDOS"),
            crash(2, -74.1501, 8, "SOLO DANOS"),
            crash(3, -74.1502, 18, "CON MUERTOS"),
            crash(4, -74.1000, 7, "CON HERIDOS", 2019),
        ],
        spec=spec,
    )
    service = CityGeoService(tmp_path, scratch=tmp_path / "serve", memory_limit_mb=256)
    morning = service.selection(
        "bogota-crashes", None, {"hour": ["6", "9"], "year": ["2022", "2026"]}
    )
    assert morning.count == 2
    assert {t.name: t.value for t in morning.totals}["injury"] == 1
    serious = service.hexbins(
        "bogota-crashes",
        resolution=9,
        bbox=(-74.2, 4.6, -74.0, 4.7),
        circle=None,
        filters={"severity": ["CON HERIDOS", "CON MUERTOS"]},
    )
    assert serious.total == 3 and serious.maximum == 2
    publish(
        tmp_path,
        [crash(5, -74.15, 7, "CON HERIDOS")],
        spec=spec,
        now=NOW + timedelta(seconds=1),
    )
    pinned = service.hexbins(
        "bogota-crashes",
        revision_id=serious.revision_id,
        resolution=9,
        bbox=(-74.2, 4.6, -74.0, 4.7),
        circle=None,
        filters={"severity": ["CON HERIDOS", "CON MUERTOS"]},
    )
    assert pinned == serious
    with pytest.raises(ContractViolation):
        service.selection("bogota-crashes", None, {"severity": ["DROP TABLE"]})
    with pytest.raises(ContractViolation):
        service.hexbins(
            "bogota-crashes", resolution=9, bbox=(-76, 3, -72, 6), circle=None, filters={}
        )


def test_exposure_failure_on_one_hazard_layer_does_not_fail_the_census_read(published) -> None:
    from cpdi_contracts import ResourceLimitExceeded

    root, _ = published
    publish(
        root,
        [
            {
                "id": 1,
                "properties": {"categorizacion_amenaza": 3, "clase_suelo": "Urbano"},
                "geometry": square(-74.0802, 4.6098, 0.0015),
            }
        ],
        spec=layer_spec("bogota-hazard-flood"),
        now=NOW + timedelta(seconds=5),
    )
    derive(root)
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)

    def exhausted(*args, **kwargs):
        raise ResourceLimitExceeded("budget", code="GEO_QUERY_RESOURCE_LIMIT")

    service._runtime.tally = exhausted
    result = service.selection(
        "bogota-census-2018", GeoCircle(lon=-74.0797, lat=4.6104, radius_m=300), {}
    )
    exposure = next(d for d in result.distributions if d.name == "exposure_bogota-hazard-flood")
    assert result.count == 3 and exposure.items == [] and "No disponible" in exposure.note


def test_tile_compaction_stays_beside_the_layer(tmp_path: Path) -> None:
    """Compaction must not stage a copy in system temp (64 MiB in the refresh Job)."""
    from cpdi_geography import MBTilesWriter

    spec = layer_spec("bogota-census-2018")
    path = tmp_path / "tiles.mbtiles"
    writer = MBTilesWriter(path, spec, spec.city.bounds)
    writer.add(14, 4823, 7934, b"\x1a\x00", 1)
    statements: list[str] = []
    writer._db.set_trace_callback(statements.append)
    writer.close()
    assert [s for s in statements if s.lstrip().upper().startswith("VACUUM")] == [
        f"VACUUM INTO '{path}.compact'"
    ]
    assert sorted(item.name for item in tmp_path.iterdir()) == ["tiles.mbtiles"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM tiles").fetchone() == (1,)


def test_existing_manifest_serialization_omits_population_join(published):
    _root, manifest = published
    payload = manifest.model_dump(mode="json")
    assert "table_join" not in payload
    assert GeoLayerManifest.model_validate(payload).sha256 == manifest.sha256


def test_catalog_resolves_each_pointer_once_and_next_read_observes_publication(
    published, monkeypatch
):
    from collections import Counter

    root, original = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    actual = service._store.current
    calls = Counter()

    def current(layer_id):
        calls[layer_id] += 1
        return actual(layer_id)

    monkeypatch.setattr(service._store, "current", current)
    before = service.catalog()
    assert all(count == 1 for count in calls.values())
    assert before.layers[0].revision_id == original.revision_id
    fresh = publish(root, [block(1, -74.08, 4.61, 99)], now=NOW + timedelta(seconds=1))
    assert service.catalog().layers[0].revision_id == fresh.revision_id


def test_warm_file_proof_cannot_validate_a_different_manifest(published):
    import json

    root, manifest = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    assert service.catalog().layers
    body = manifest.model_dump(mode="json", exclude={"sha256"})
    body["tiles"]["sha256"] = "f" * 64
    changed = GeoLayerManifest.sign(body)
    directory = CityLayerStore(root).revision_dir(manifest.layer_id, manifest.revision_id)
    (directory / "manifest.json").write_text(changed.model_dump_json())
    (directory.parent.parent / "current.json").write_text(
        json.dumps({"revision_id": changed.revision_id, "manifest_sha256": changed.sha256})
    )
    catalog = service.catalog()
    assert catalog.layers == [] and catalog.unavailable[0].code == "GEO_LAYER_INTEGRITY"


def test_changed_file_during_hash_verification_does_not_publish_warm_proof(published, monkeypatch):
    root, _manifest = published
    service = CityGeoService(root, scratch=root / "serve", memory_limit_mb=256)
    verify = service._store.verify

    def changed_after_hash(value, directory):
        verify(value, directory)
        os.utime(directory / "features.parquet", ns=(1, 1))

    monkeypatch.setattr(service._store, "verify", changed_after_hash)
    assert service.catalog().unavailable[0].code == "GEO_LAYER_INTEGRITY"
    assert service._verified == {}
