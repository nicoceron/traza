from __future__ import annotations

import json
import math
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cpdi_contracts import ContractViolation, IntegrityFailure
from cpdi_lakehouse import (
    GeoAggregateRequest,
    GeoCategory,
    GeoFilter,
    GeoHexbinRequest,
    GeoHistogram,
    GeoLayerBuildPlan,
    GeoLayerColumn,
    GeoLayerRuntime,
    tile_range,
)

BOUNDS = (-74.2, 4.5, -74.0, 4.7)


def square(lon: float, lat: float, size: float = 0.0005) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [[lon, lat], [lon + size, lat], [lon + size, lat + size], [lon, lat + size], [lon, lat]]
        ],
    }


def stage(path: Path, rows: list[dict], columns: dict[str, pa.DataType]) -> Path:
    table = pa.table(
        {
            "fid": pa.array([row["fid"] for row in rows], pa.int64()),
            **{
                name: pa.array([row.get(name) for row in rows], kind)
                for name, kind in columns.items()
            },
            "geometry_geojson": pa.array(
                [None if row["geometry"] is None else json.dumps(row["geometry"]) for row in rows],
                pa.string(),
            ),
        }
    )
    pq.write_table(table, path)
    return path


@pytest.fixture
def runtime(tmp_path: Path) -> GeoLayerRuntime:
    return GeoLayerRuntime(tmp_path / "duck", memory_limit_mb=256)


@pytest.fixture
def polygons(tmp_path: Path, runtime: GeoLayerRuntime) -> Path:
    bowtie = {
        "type": "Polygon",
        "coordinates": [
            [[-74.1, 4.6], [-74.099, 4.601], [-74.099, 4.6], [-74.1, 4.601], [-74.1, 4.6]]
        ],
    }
    rows = [
        {"fid": 1, "people": 10, "floors": 2, "use": "a", "geometry": square(-74.10, 4.60)},
        {"fid": 2, "people": 20, "floors": 5, "use": "b", "geometry": square(-74.11, 4.61)},
        {"fid": 3, "people": 30, "floors": None, "use": "a", "geometry": bowtie},
        {"fid": 4, "people": 40, "floors": 9, "use": "a", "geometry": None},
        {
            "fid": 5,
            "people": 50,
            "floors": 1,
            "use": "c",
            "geometry": {"type": "Point", "coordinates": [-74.1, 4.6]},
        },
        {"fid": 6, "people": 60, "floors": 3, "use": "a", "geometry": square(-73.5, 4.6)},
        {"fid": 7, "people": 70, "floors": 12, "use": "b", "geometry": square(-74.05, 4.65)},
    ]
    staging = stage(
        tmp_path / "staging.parquet",
        rows,
        {"people": pa.int32(), "floors": pa.int16(), "use": pa.string()},
    )
    result = runtime.build(
        GeoLayerBuildPlan(
            staging=staging,
            destination=tmp_path / "features.parquet",
            geometry_kind="polygon",
            bounds=BOUNDS,
            columns=(
                GeoLayerColumn("people", "INTEGER"),
                GeoLayerColumn("floors", "SMALLINT"),
                GeoLayerColumn("use", "VARCHAR"),
            ),
        )
    )
    # Every staged row is accounted for: retained or excluded with a reason.
    assert result.staged_count == 7
    assert (result.row_count, result.unparseable_geometry, result.wrong_geometry_type) == (4, 1, 1)
    assert result.outside_bounds == 1 and result.repaired_geometry == 1
    assert result.bytes == (tmp_path / "features.parquet").stat().st_size
    return tmp_path / "features.parquet"


def test_build_writes_hilbert_ordered_geoparquet_with_anchors(polygons: Path) -> None:
    table = pq.read_table(polygons)
    assert set(table.column("fid").to_pylist()) == {1, 2, 3, 7}
    assert {"cx", "cy", "xmin", "ymax", "area_m2", "geometry"} <= set(table.column_names)
    assert b"geo" in pq.read_metadata(polygons).metadata
    areas = dict(
        zip(table.column("fid").to_pylist(), table.column("area_m2").to_pylist(), strict=True)
    )
    # 0.0005 degrees at 4.6 N is about 55 m x 55 m in MAGNA-SIRGAS origen nacional.
    assert 2_800 < areas[1] < 3_300


def test_build_rejects_repeated_source_identifiers(tmp_path: Path, runtime) -> None:
    staging = stage(
        tmp_path / "dup.parquet",
        [{"fid": 1, "geometry": square(-74.1, 4.6)}, {"fid": 1, "geometry": square(-74.1, 4.6)}],
        {},
    )
    with pytest.raises(IntegrityFailure, match="repeats"):
        runtime.build(GeoLayerBuildPlan(staging, tmp_path / "out.parquet", "polygon", BOUNDS, ()))


def test_circle_aggregation_counts_whole_features_by_anchor(polygons: Path, runtime) -> None:
    result = runtime.aggregate(
        polygons,
        GeoAggregateRequest(
            sums=("people",),
            weighted_sums=(("people_floors", "people", "floors"),),
            stats=("floors",),
            histograms=(GeoHistogram("floor_bins", "floors", (1, 3, 10, 20)),),
            categories=(GeoCategory("uses", "use"),),
            circle=(-74.1, 4.6, 400.0),
            id_limit=10,
        ),
    )
    assert result.count == 2 and result.ids == (1, 3) and not result.ids_truncated
    assert result.sums == {"people": 40.0, "people_floors": 20.0}
    assert result.stats["floors"]["missing"] == 1 and result.stats["floors"]["median"] == 2
    assert result.histograms["floor_bins"] == [1, 0, 0]
    assert result.categories["uses"] == [("a", 2)]


def test_city_totals_filters_and_truncated_identifiers(polygons: Path, runtime) -> None:
    everything = runtime.aggregate(polygons, GeoAggregateRequest(sums=("people",), id_limit=2))
    assert everything.count == 4 and everything.ids == (1, 2) and everything.ids_truncated
    filtered = runtime.aggregate(
        polygons,
        GeoAggregateRequest(
            filters=(GeoFilter("floors", "between", (4, 20)), GeoFilter("use", "in", ("b",)))
        ),
    )
    assert filtered.count == 2
    # Values are bound parameters, never interpolated SQL.
    hostile = runtime.aggregate(
        polygons, GeoAggregateRequest(filters=(GeoFilter("use", "eq", ("a' OR '1'='1",)),))
    )
    assert hostile.count == 0


def test_identifiers_are_validated_before_any_sql(polygons: Path, runtime) -> None:
    with pytest.raises(ContractViolation):
        GeoAggregateRequest(sums=("people; DROP TABLE x",))
    with pytest.raises(ContractViolation):
        runtime.aggregate(polygons, GeoAggregateRequest(sums=("unknown_column",)))
    with pytest.raises(ContractViolation):
        GeoAggregateRequest(circle=(-74.1, 4.6, 5.0))


def test_tiles_cover_every_retained_feature_once_per_intersecting_tile(polygons, runtime) -> None:
    tiles = list(runtime.tiles(polygons, zoom=14, layer_name="blocks", properties=("people",)))
    assert tiles and all(data[:1] and count >= 1 for _, _, data, count in tiles)
    x0, y0, x1, y1 = tile_range((-74.12, 4.59, -74.04, 4.66), 14)
    assert all(x0 <= x <= x1 and y0 <= y <= y1 for x, y, _, _ in tiles)
    assert sum(count for *_, count in tiles) >= 4
    with pytest.raises(ContractViolation):
        list(runtime.tiles(polygons, zoom=14, layer_name="Blocks!", properties=()))


def test_tile_range_matches_slippy_map_convention() -> None:
    n = 1 << 14
    lon, lat = -74.07, 4.61
    x = math.floor((lon + 180) / 360 * n)
    y = math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    assert tile_range((lon, lat, lon, lat), 14) == (x, y, x, y) == (4820, 7981, 4820, 7981)


def test_point_hexbins_respect_filters_and_bbox(tmp_path: Path, runtime) -> None:
    rows = [
        {
            "fid": i,
            "hour": h,
            "h3_r9": cell,
            "geometry": {"type": "Point", "coordinates": [lon, 4.6]},
        }
        for i, (h, cell, lon) in enumerate(
            [
                (8, "89668a2a47bffff", -74.1),
                (8, "89668a2a47bffff", -74.1),
                (22, "89668a2a47bffff", -74.1),
                (9, "89668a2a43bffff", -74.05),
            ],
            start=1,
        )
    ]
    staging = stage(tmp_path / "pts.parquet", rows, {"hour": pa.int16(), "h3_r9": pa.string()})
    out = tmp_path / "points.parquet"
    runtime.build(
        GeoLayerBuildPlan(
            staging,
            out,
            "point",
            BOUNDS,
            (GeoLayerColumn("hour", "SMALLINT"), GeoLayerColumn("h3_r9", "VARCHAR")),
        )
    )
    result = runtime.hexbins(
        out,
        GeoHexbinRequest(
            cell_column="h3_r9",
            bbox=(-74.2, 4.5, -74.0, 4.7),
            filters=(GeoFilter("hour", "between", (6, 12)),),
        ),
    )
    assert result.cells == (("89668a2a47bffff", 2), ("89668a2a43bffff", 1))
    assert result.total == 3 and not result.truncated
    west_only = runtime.hexbins(out, GeoHexbinRequest("h3_r9", (-74.2, 4.5, -74.08, 4.7)))
    assert west_only.total == 3


def test_zone_areas_are_exact_circle_intersections(polygons: Path, runtime) -> None:
    from cpdi_lakehouse import GeoZoneRequest

    whole = runtime.zones(polygons, GeoZoneRequest(category="use", value="people"))
    assert whole.features == 4 and whole.reference_area_m2 is None
    assert {key for key, *_ in whole.categories} == {"a", "b"}
    inside = runtime.zones(
        polygons,
        GeoZoneRequest(
            category="use", value="people", value_edges=(0, 15, 100), circle=(-74.1, 4.6, 400.0)
        ),
    )
    full = next(area for key, area, _ in whole.categories if key == "a")
    # Square 1 lies fully inside; the repaired bowtie too; both are use "a".
    assert inside.categories[0][0] == "a" and abs(inside.categories[0][1] - full) / full < 0.02
    assert inside.reference_area_m2 == pytest.approx(3.14159 * 400**2, rel=1e-4)
    assert len(inside.value_histogram_area) == 2
    corner = runtime.zones(polygons, GeoZoneRequest(category="use", circle=(-74.1, 4.6, 20.0)))
    # A 20 m circle on the shared corner: a quarter of it falls in square 1 and the
    # repaired bowtie's triangle adds its own share; neither exceeds the circle.
    assert corner.features == 2 and 300 < corner.area_m2 < corner.reference_area_m2


def test_assignment_records_each_anchor_once_under_its_highest_precedence_zone(
    tmp_path: Path, runtime
) -> None:
    from cpdi_lakehouse import GeoAssignmentPlan, GeoTallyRequest

    anchors = stage(
        tmp_path / "anchors.parquet",
        [
            {
                "fid": 1,
                "persons": 10,
                "geometry": {"type": "Point", "coordinates": [-74.1001, 4.6001]},
            },
            {
                "fid": 2,
                "persons": 20,
                "geometry": {"type": "Point", "coordinates": [-74.0999, 4.6002]},
            },
            {"fid": 3, "persons": 40, "geometry": {"type": "Point", "coordinates": [-74.05, 4.65]}},
        ],
        {"persons": pa.int32()},
    )
    zones = stage(
        tmp_path / "zones.parquet",
        [
            {"fid": 1, "level": "1", "geometry": square(-74.1003, 4.5998, 0.0010)},
            {"fid": 2, "level": "3", "geometry": square(-74.1002, 4.5999, 0.0003)},
        ],
        {"level": pa.string()},
    )
    for staging, name, kind, columns in (
        (anchors, "a.parquet", "point", (GeoLayerColumn("persons", "INTEGER"),)),
        (zones, "z.parquet", "polygon", (GeoLayerColumn("level", "VARCHAR"),)),
    ):
        runtime.build(GeoLayerBuildPlan(staging, tmp_path / name, kind, BOUNDS, columns))
    assigned = runtime.assign(
        GeoAssignmentPlan(
            anchors=tmp_path / "a.parquet",
            zones=tmp_path / "z.parquet",
            category="level",
            precedence=("3", "2", "1"),
            destination=tmp_path / "assigned.parquet",
        )
    )
    assert (assigned.anchors, assigned.assigned) == (3, 2)
    assert pq.read_table(tmp_path / "assigned.parquet").to_pylist() == [
        {"fid": 1, "category": "3"},
        {"fid": 2, "category": "1"},
    ]
    result = runtime.tally(
        tmp_path / "a.parquet",
        tmp_path / "assigned.parquet",
        GeoTallyRequest(precedence=("3", "2", "1"), sums=("persons",)),
    )
    # Anchor 1 lies in both zones and counts once, under the higher-precedence "3".
    assert result.rows == (
        ("3", 1, {"persons": 10}),
        ("1", 1, {"persons": 20}),
        (None, 1, {"persons": 40}),
    )


def test_small_integer_properties_are_valid_mvt_values(polygons: Path, runtime) -> None:
    tiles = list(
        runtime.tiles(polygons, zoom=14, layer_name="blocks", properties=("floors", "use"))
    )
    assert tiles and sum(count for *_, count in tiles) >= 4


def test_polygons_that_collapse_during_repair_are_counted_not_dropped(
    tmp_path: Path, runtime
) -> None:
    spike = {
        "type": "Polygon",
        "coordinates": [[[-74.1, 4.6], [-74.09, 4.6], [-74.1, 4.6], [-74.1, 4.6]]],
    }
    staging = stage(
        tmp_path / "c.parquet",
        [{"fid": 1, "geometry": spike}, {"fid": 2, "geometry": square(-74.1, 4.6)}],
        {},
    )
    result = runtime.build(
        GeoLayerBuildPlan(staging, tmp_path / "out.parquet", "polygon", BOUNDS, ())
    )
    accounted = (
        result.row_count
        + result.unparseable_geometry
        + result.wrong_geometry_type
        + result.collapsed_geometry
        + result.outside_bounds
    )
    assert accounted == result.staged_count == 2 and result.row_count == 1


def test_tally_under_a_circle_counts_only_anchors_inside_it(tmp_path: Path, runtime) -> None:
    from cpdi_lakehouse import GeoAssignmentPlan, GeoTallyRequest

    anchors = stage(
        tmp_path / "a.parquet",
        [
            {
                "fid": i,
                "persons": 10,
                "geometry": {"type": "Point", "coordinates": [-74.1 + i * 1e-4, 4.6]},
            }
            for i in range(1, 4)
        ]
        + [{"fid": 9, "persons": 5, "geometry": {"type": "Point", "coordinates": [-74.0, 4.7]}}],
        {"persons": pa.int32()},
    )
    zones = stage(
        tmp_path / "z.parquet",
        [
            {"fid": 1, "level": "3", "geometry": square(-74.1005, 4.5995, 0.002)},
            {"fid": 2, "level": "1", "geometry": square(-74.01, 4.69, 0.02)},
        ],
        {"level": pa.string()},
    )
    runtime.build(
        GeoLayerBuildPlan(
            anchors,
            tmp_path / "ap.parquet",
            "point",
            BOUNDS,
            (GeoLayerColumn("persons", "INTEGER"),),
        )
    )
    runtime.build(
        GeoLayerBuildPlan(
            zones, tmp_path / "zp.parquet", "polygon", BOUNDS, (GeoLayerColumn("level", "VARCHAR"),)
        )
    )
    runtime.assign(
        GeoAssignmentPlan(
            tmp_path / "ap.parquet", tmp_path / "zp.parquet", "level", ("3", "1"), tmp_path / "x"
        )
    )
    whole = runtime.tally(
        tmp_path / "ap.parquet", tmp_path / "x", GeoTallyRequest(("3", "1"), ("persons",))
    )
    near = runtime.tally(
        tmp_path / "ap.parquet",
        tmp_path / "x",
        GeoTallyRequest(("3", "1"), ("persons",), circle=(-74.0998, 4.6, 200.0)),
    )
    assert whole.rows == (("3", 3, {"persons": 30}), ("1", 1, {"persons": 5}))
    assert near.rows == (("3", 3, {"persons": 30}),)


def test_tally_rejects_an_assignment_with_an_unknown_category(tmp_path: Path, runtime) -> None:
    from cpdi_lakehouse import GeoTallyRequest

    anchors = stage(
        tmp_path / "a.parquet",
        [{"fid": 1, "persons": 1, "geometry": {"type": "Point", "coordinates": [-74.1, 4.6]}}],
        {"persons": pa.int32()},
    )
    runtime.build(
        GeoLayerBuildPlan(
            anchors,
            tmp_path / "ap.parquet",
            "point",
            BOUNDS,
            (GeoLayerColumn("persons", "INTEGER"),),
        )
    )
    pq.write_table(pa.table({"fid": [1], "category": ["9"]}), tmp_path / "forged.parquet")
    with pytest.raises(IntegrityFailure):
        runtime.tally(
            tmp_path / "ap.parquet", tmp_path / "forged.parquet", GeoTallyRequest(("3",), ())
        )
