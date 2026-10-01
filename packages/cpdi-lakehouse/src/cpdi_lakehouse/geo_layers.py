"""DuckDB-owned execution for retained city geo layers.

P14 decides *what* a layer means (fields, units, inclusion rules). This module
only executes typed plans: it builds a Hilbert-ordered GeoParquet file from a
typed staging file, renders Mapbox Vector Tiles per zoom, and answers bounded
circle / H3 aggregations over the retained file. Identifiers come from the
caller's typed specification and are validated against the file schema; all
values are bound parameters. Nothing here fetches or writes outside the paths
it is given.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import duckdb
import pyarrow.parquet as pq

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    IntegrityFailure,
    ResourceLimitExceeded,
)

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_LAYER_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_EARTH_RADIUS_M = 6_371_008.8
_WEB_MERCATOR_WIDTH_M = 40_075_016.685578488
_SQL_TYPES = frozenset({"BIGINT", "INTEGER", "SMALLINT", "DOUBLE", "VARCHAR", "DATE"})
GeometryKind = Literal["polygon", "point"]


def _identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ContractViolation("Geo column identifier is invalid.", code="GEO_IDENTIFIER_INVALID")
    return f'"{value}"'


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tile_range(bounds: tuple[float, float, float, float], zoom: int) -> tuple[int, int, int, int]:
    """XYZ (x0, y0, x1, y1) inclusive range covering WGS84 bounds at a zoom."""

    if not 0 <= zoom <= 20:
        raise ContractViolation("Tile zoom is outside 0-20.", code="GEO_TILE_ZOOM_INVALID")
    n = 1 << zoom

    def x_of(lon: float) -> int:
        return min(n - 1, max(0, math.floor((lon + 180.0) / 360.0 * n)))

    def y_of(lat: float) -> int:
        lat = max(-85.05112878, min(85.05112878, lat))
        rad = math.radians(lat)
        return min(n - 1, max(0, math.floor((1 - math.asinh(math.tan(rad)) / math.pi) / 2 * n)))

    return x_of(bounds[0]), y_of(bounds[3]), x_of(bounds[2]), y_of(bounds[1])


@dataclass(frozen=True, slots=True)
class GeoLayerColumn:
    name: str
    sql_type: str

    def __post_init__(self) -> None:
        _identifier(self.name)
        if self.sql_type not in _SQL_TYPES or self.name in {
            "fid",
            "geometry",
            "geometry_geojson",
            "cx",
            "cy",
            "xmin",
            "ymin",
            "xmax",
            "ymax",
            "area_m2",
            "hilbert",
        }:
            raise ContractViolation("Geo column type is invalid.", code="GEO_COLUMN_INVALID")


@dataclass(frozen=True, slots=True)
class GeoLayerBuildPlan:
    """Staging Parquet (``fid``, typed columns, ``geometry_geojson``) to GeoParquet."""

    staging: Path
    destination: Path
    geometry_kind: GeometryKind
    bounds: tuple[float, float, float, float]
    columns: tuple[GeoLayerColumn, ...]
    row_group_size: int = 16_384

    def __post_init__(self) -> None:
        if self.geometry_kind not in ("polygon", "point"):
            raise ContractViolation("Geometry kind is invalid.", code="GEO_GEOMETRY_KIND_INVALID")
        west, south, east, north = self.bounds
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ContractViolation("Layer bounds are invalid.", code="GEO_BOUNDS_INVALID")
        if not 1_024 <= self.row_group_size <= 131_072:
            raise ContractViolation("Row group size invalid.", code="GEO_ROW_GROUP_INVALID")
        if len({column.name for column in self.columns}) != len(self.columns):
            raise ContractViolation("Duplicate geo column.", code="GEO_COLUMN_DUPLICATE")


@dataclass(frozen=True, slots=True)
class GeoLayerBuildResult:
    row_count: int
    staged_count: int
    unparseable_geometry: int
    wrong_geometry_type: int
    collapsed_geometry: int
    repaired_geometry: int
    outside_bounds: int
    bounds: tuple[float, float, float, float] | None
    sha256: str
    bytes: int


@dataclass(frozen=True, slots=True)
class GeoFilter:
    """Closed predicate over one validated column; values are bound parameters."""

    column: str
    op: Literal["between", "in", "eq"]
    values: tuple[Any, ...]

    def __post_init__(self) -> None:
        _identifier(self.column)
        expected = {"between": 2, "eq": 1}.get(self.op)
        if self.op not in ("between", "in", "eq") or (
            expected is not None and len(self.values) != expected
        ):
            raise ContractViolation("Geo filter is invalid.", code="GEO_FILTER_INVALID")
        if self.op == "in" and not 1 <= len(self.values) <= 64:
            raise ContractViolation("Geo filter set size invalid.", code="GEO_FILTER_INVALID")


@dataclass(frozen=True, slots=True)
class GeoHistogram:
    name: str
    column: str
    edges: tuple[float, ...]

    def __post_init__(self) -> None:
        _identifier(self.name)
        _identifier(self.column)
        if len(self.edges) < 2 or list(self.edges) != sorted(set(self.edges)):
            raise ContractViolation("Histogram edges invalid.", code="GEO_HISTOGRAM_INVALID")


@dataclass(frozen=True, slots=True)
class GeoCategory:
    """Rows per category, or the sum of ``weight`` per category when given."""

    name: str
    column: str
    limit: int = 24
    weight: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.name)
        _identifier(self.column)
        if self.weight is not None:
            _identifier(self.weight)
        if not 1 <= self.limit <= 64:
            raise ContractViolation("Category limit invalid.", code="GEO_CATEGORY_INVALID")


@dataclass(frozen=True, slots=True)
class GeoAggregateRequest:
    """Circle-or-city aggregation over one retained layer file."""

    sums: tuple[str, ...] = ()
    weighted_sums: tuple[tuple[str, str, str], ...] = ()
    stats: tuple[str, ...] = ()
    histograms: tuple[GeoHistogram, ...] = ()
    categories: tuple[GeoCategory, ...] = ()
    filters: tuple[GeoFilter, ...] = ()
    circle: tuple[float, float, float] | None = None
    id_limit: int = 0

    def __post_init__(self) -> None:
        for name in (*self.sums, *self.stats, *(n for item in self.weighted_sums for n in item)):
            _identifier(name)
        names = [*self.sums, *(item[0] for item in self.weighted_sums)]
        if len(set(names)) != len(names):
            raise ContractViolation("Duplicate sum name.", code="GEO_MEASURE_DUPLICATE")
        if self.circle is not None:
            lon, lat, radius = self.circle
            if not (-180 <= lon <= 180 and -85 <= lat <= 85 and 10 <= radius <= 50_000):
                raise ContractViolation("Circle is invalid.", code="GEO_CIRCLE_INVALID")
        if not 0 <= self.id_limit <= 50_000:
            raise ContractViolation("Identifier limit invalid.", code="GEO_ID_LIMIT_INVALID")


@dataclass(frozen=True, slots=True)
class GeoAggregateResult:
    count: int
    sums: dict[str, float | None]
    stats: dict[str, dict[str, float | int | None]]
    histograms: dict[str, list[int]]
    categories: dict[str, list[tuple[str | None, float]]]
    ids: tuple[int, ...] | None
    ids_truncated: bool


@dataclass(frozen=True, slots=True)
class GeoHexbinRequest:
    cell_column: str
    bbox: tuple[float, float, float, float]
    filters: tuple[GeoFilter, ...] = ()
    circle: tuple[float, float, float] | None = None
    max_cells: int = 20_000

    def __post_init__(self) -> None:
        _identifier(self.cell_column)
        west, south, east, north = self.bbox
        if not (-180 <= west < east <= 180 and -85 <= south < north <= 85):
            raise ContractViolation("Hexbin bbox invalid.", code="GEO_BBOX_INVALID")
        if not 1 <= self.max_cells <= 50_000:
            raise ContractViolation("Hexbin cell limit invalid.", code="GEO_HEXBIN_INVALID")


@dataclass(frozen=True, slots=True)
class GeoHexbinResult:
    cells: tuple[tuple[str, int], ...]
    total: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class GeoZoneRequest:
    """Exact circle-intersection areas of zone polygons, by category and value."""

    category: str | None = None
    value: str | None = None
    value_edges: tuple[float, ...] = ()
    circle: tuple[float, float, float] | None = None

    def __post_init__(self) -> None:
        for name in (self.category, self.value):
            if name is not None:
                _identifier(name)
        if self.value_edges and (
            len(self.value_edges) < 2 or list(self.value_edges) != sorted(set(self.value_edges))
        ):
            raise ContractViolation("Value edges invalid.", code="GEO_HISTOGRAM_INVALID")
        if self.circle is not None:
            GeoAggregateRequest(circle=self.circle)


@dataclass(frozen=True, slots=True)
class GeoZoneResult:
    area_m2: float
    reference_area_m2: float | None
    features: int
    unmeasured: int
    categories: tuple[tuple[str | None, float, int], ...]
    value_mean_by_area: float | None
    value_min: float | None
    value_max: float | None
    value_histogram_area: tuple[float, ...]


def _precedence(values: tuple[str, ...]) -> None:
    if not 1 <= len(values) <= 32 or len(set(values)) != len(values):
        raise ContractViolation("Zone precedence invalid.", code="GEO_OVERLAY_INVALID")


@dataclass(frozen=True, slots=True)
class GeoAssignmentPlan:
    """Assign every anchor to its highest-precedence covering zone, once per revision pair.

    The result depends only on the two retained files, so it is derived when either
    is published and serving reads it instead of repeating point-in-polygon work.
    """

    anchors: Path
    zones: Path
    category: str
    precedence: tuple[str, ...]
    destination: Path

    def __post_init__(self) -> None:
        _identifier(self.category)
        _precedence(self.precedence)


@dataclass(frozen=True, slots=True)
class GeoAssignmentResult:
    anchors: int
    assigned: int
    sha256: str
    bytes: int


@dataclass(frozen=True, slots=True)
class GeoTallyRequest:
    """Sum anchor measures by their assigned zone category, optionally within a circle."""

    precedence: tuple[str, ...]
    sums: tuple[str, ...]
    circle: tuple[float, float, float] | None = None

    def __post_init__(self) -> None:
        _precedence(self.precedence)
        for name in self.sums:
            _identifier(name)
        if self.circle is not None:
            GeoAggregateRequest(circle=self.circle)


@dataclass(frozen=True, slots=True)
class GeoTallyResult:
    """Rows in precedence order; category ``None`` = anchors outside every zone."""

    rows: tuple[tuple[str | None, int, dict[str, float | None]], ...]


@dataclass(slots=True)
class _Where:
    clauses: list[str] = field(default_factory=list)
    parameters: list[Any] = field(default_factory=list)

    def sql(self) -> str:
        return " AND ".join(self.clauses) if self.clauses else "TRUE"


class GeoLayerRuntime:
    """Bounded DuckDB connections for build-time and serving-time geo work."""

    def __init__(
        self, temporary_directory: Path, *, memory_limit_mb: int = 1_024, threads: int = 1
    ) -> None:
        if not 128 <= memory_limit_mb <= 8_192 or not 1 <= threads <= 8:
            raise ContractViolation("Geo runtime limits invalid.", code="GEO_RUNTIME_INVALID")
        self._temporary_directory = Path(temporary_directory)
        self._memory_limit_mb = memory_limit_mb
        self._threads = threads

    @contextmanager
    def _connection(self, *, spatial: bool) -> Iterator[duckdb.DuckDBPyConnection]:
        self._temporary_directory.mkdir(parents=True, exist_ok=True)
        connection = duckdb.connect(
            config={
                "memory_limit": f"{self._memory_limit_mb}MB",
                "threads": self._threads,
                "temp_directory": str(self._temporary_directory),
                "enable_external_access": True,
            }
        )
        try:
            if spatial:
                try:
                    connection.execute("LOAD spatial")
                except duckdb.Error:
                    raise DependencyUnavailable(
                        "The pinned DuckDB spatial extension is unavailable.",
                        code="SPATIAL_EXTENSION_UNAVAILABLE",
                    ) from None
            yield connection
        except duckdb.OutOfMemoryException:
            # Exhausting the bounded budget is a typed limit, never an unhandled 500.
            raise ResourceLimitExceeded(
                "The geo query exceeded its memory budget.", code="GEO_QUERY_RESOURCE_LIMIT"
            ) from None
        finally:
            connection.close()

    @staticmethod
    def _schema(path: Path) -> dict[str, str]:
        try:
            schema = pq.read_schema(path)
        except (OSError, ValueError):
            raise IntegrityFailure(
                "Retained geo layer file is unreadable.", code="GEO_LAYER_UNREADABLE"
            ) from None
        return {name: str(schema.field(name).type) for name in schema.names}

    def build(self, plan: GeoLayerBuildPlan) -> GeoLayerBuildResult:
        staged = self._schema(plan.staging)
        required = {"fid", "geometry_geojson", *(column.name for column in plan.columns)}
        if not required <= set(staged):
            raise ContractViolation(
                "Staging file lacks declared columns.", code="GEO_STAGING_SCHEMA_INVALID"
            )
        west, south, east, north = plan.bounds
        attributes = ", ".join(
            f"CAST({_identifier(column.name)} AS {column.sql_type}) AS {_identifier(column.name)}"
            for column in plan.columns
        )
        attribute_names = ", ".join(_identifier(column.name) for column in plan.columns)
        attribute_prefix = f"{attribute_names}, " if attribute_names else ""
        if plan.geometry_kind == "polygon":
            # MakeValid may return collections; keep only the polygonal part.
            shape = (
                "ST_CollectionExtract(CASE WHEN ST_IsValid(raw_geom) THEN raw_geom "
                "ELSE ST_MakeValid(raw_geom) END, 3)"
            )
            wanted = "ST_GeometryType(raw_geom) IN ('POLYGON', 'MULTIPOLYGON')"
            anchor = "ST_PointOnSurface(geom)"
            area = "ST_Area(ST_Transform(geom, 'EPSG:4326', 'EPSG:9377', always_xy := true))"
        else:
            shape = "raw_geom"
            wanted = "ST_GeometryType(raw_geom) = 'POINT'"
            anchor = "geom"
            area = "NULL::DOUBLE"
        destination = plan.destination.resolve(strict=False)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self._connection(spatial=True) as connection:
            connection.execute(
                "CREATE TEMP TABLE parsed AS SELECT CAST(fid AS BIGINT) AS fid, "
                + (f"{attributes}, " if attributes else "")
                + "TRY(ST_GeomFromGeoJSON(geometry_geojson)) AS raw_geom "
                "FROM read_parquet(?)",
                [str(plan.staging)],
            )
            staged_count, duplicate_ids = connection.execute(
                "SELECT count(*), count(*) - count(DISTINCT fid) FROM parsed"
            ).fetchone()
            if duplicate_ids:
                raise IntegrityFailure(
                    "Staging file repeats source identifiers.", code="GEO_DUPLICATE_FEATURE"
                )
            connection.execute(
                "CREATE TEMP TABLE shaped AS SELECT fid, "  # noqa: S608
                + attribute_prefix
                + f"{shape} AS geom, NOT ST_IsValid(raw_geom) AS repaired FROM parsed "
                f"WHERE raw_geom IS NOT NULL AND NOT ST_IsEmpty(raw_geom) AND {wanted}"
            )
            unparseable, wrong_type = connection.execute(
                "SELECT count(*) FILTER (WHERE raw_geom IS NULL OR ST_IsEmpty(raw_geom)), "  # noqa: S608
                f"count(*) FILTER (WHERE raw_geom IS NOT NULL AND NOT ST_IsEmpty(raw_geom) "
                f"AND NOT ({wanted})) FROM parsed"
            ).fetchone()
            # Each stage holds a full copy of the city's geometry; release the previous
            # one as soon as it is accounted so large polygon layers stay within budget.
            connection.execute("DROP TABLE parsed")
            connection.execute(
                "CREATE TEMP TABLE anchored AS SELECT *, "  # noqa: S608
                f"ST_X({anchor}) AS cx, ST_Y({anchor}) AS cy FROM shaped "
                "WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)"
            )
            (collapsed,) = connection.execute(
                "SELECT count(*) FROM shaped WHERE geom IS NULL OR ST_IsEmpty(geom)"
            ).fetchone()
            connection.execute("DROP TABLE shaped")
            repaired, outside = connection.execute(
                "SELECT count(*) FILTER (WHERE repaired), "
                "count(*) FILTER (WHERE NOT (cx BETWEEN ? AND ? AND cy BETWEEN ? AND ?)) "
                "FROM anchored",
                [west, east, south, north],
            ).fetchone()
            connection.execute(
                "COPY (SELECT fid, "  # noqa: S608
                + attribute_prefix
                + "cx, cy, ST_XMin(geom) AS xmin, ST_YMin(geom) AS ymin, "
                "ST_XMax(geom) AS xmax, ST_YMax(geom) AS ymax, "
                f"{area} AS area_m2, geom AS geometry FROM anchored "
                "WHERE cx BETWEEN $west AND $east AND cy BETWEEN $south AND $north "
                "ORDER BY ST_Hilbert(cx, cy, {'min_x': $west, 'min_y': $south, "
                "'max_x': $east, 'max_y': $north}::BOX_2D), fid) "
                f"TO '{_path_literal(destination)}' "
                f"(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {plan.row_group_size})",
                {"west": west, "east": east, "south": south, "north": north},
            )
            row_count, xmin, ymin, xmax, ymax = connection.execute(
                "SELECT count(*), min(xmin), min(ymin), max(xmax), max(ymax) FROM read_parquet(?)",
                [str(destination)],
            ).fetchone()
        return GeoLayerBuildResult(
            row_count=int(row_count),
            staged_count=int(staged_count),
            unparseable_geometry=int(unparseable),
            wrong_geometry_type=int(wrong_type),
            collapsed_geometry=int(collapsed),
            repaired_geometry=int(repaired),
            outside_bounds=int(outside),
            bounds=None if row_count == 0 else (xmin, ymin, xmax, ymax),
            sha256=_file_sha256(destination),
            bytes=destination.stat().st_size,
        )

    def tiles(
        self,
        dataset: Path,
        *,
        zoom: int,
        layer_name: str,
        properties: Sequence[str],
        strip_columns: int = 4,
        extent: int = 4096,
        buffer: int = 64,
    ) -> Iterator[tuple[int, int, bytes, int]]:
        """Yield ``(x, y, mvt_bytes, feature_count)`` for every non-empty XYZ tile."""

        if not _LAYER_NAME.fullmatch(layer_name) or not 1 <= strip_columns <= 64:
            raise ContractViolation("Tile request invalid.", code="GEO_TILE_REQUEST_INVALID")
        schema = self._schema(dataset)
        for name in properties:
            if name not in schema:
                raise ContractViolation("Tile property missing.", code="GEO_TILE_PROPERTY_MISSING")
        props = "".join(
            f"'{name}': {_mvt_value(_identifier(name), schema[name])}, " for name in properties
        )
        n = 1 << zoom
        with self._connection(spatial=True) as connection:
            row = connection.execute(
                "SELECT min(xmin), min(ymin), max(xmax), max(ymax) FROM read_parquet(?)",
                [str(dataset)],
            ).fetchone()
            if row[0] is None:
                return
            x0, _, x1, _ = tile_range(tuple(row), zoom)
            tile_x = f"floor((%s + 180.0) / 360.0 * {n})::INTEGER"
            tile_y = (
                "floor((1 - ln(tan(radians(least(%s, 85.05112878))) + "
                f"1 / cos(radians(least(%s, 85.05112878)))) / pi()) / 2 * {n})::INTEGER"
            )
            for start in range(x0, x1 + 1, strip_columns):
                stop = min(x1, start + strip_columns - 1)
                west = start / n * 360.0 - 180.0
                east = (stop + 1) / n * 360.0 - 180.0
                cursor = connection.execute(
                    "WITH f AS (SELECT fid, "
                    + "".join(f"{_identifier(name)}, " for name in properties)
                    # One tile unit of tolerance: generalization below display resolution.
                    + "ST_Simplify(ST_Transform(geometry, 'EPSG:4326', 'EPSG:3857', "
                    "always_xy := true), $tolerance) AS web, "
                    + (tile_x % "xmin")
                    + " AS tx0, "
                    + (tile_x % "xmax")
                    + " AS tx1, "
                    + (tile_y % ("ymax", "ymax"))
                    + " AS ty0, "
                    + (tile_y % ("ymin", "ymin"))
                    + " AS ty1 FROM read_parquet($path) WHERE xmax >= $west AND xmin <= $east), "
                    "t AS (SELECT f.*, tx, ty FROM f, "
                    "generate_series(greatest(tx0, $start), least(tx1, $stop)) AS gx(tx), "
                    "generate_series(ty0, ty1) AS gy(ty)), "
                    "g AS (SELECT tx, ty, fid, "
                    + ", ".join(_identifier(name) for name in properties)
                    + (", " if properties else "")
                    + "ST_AsMVTGeom(web, ST_Extent(ST_TileEnvelope("
                    "$zoom, tx::INTEGER, ty::INTEGER)), $extent, $buffer, true) AS geom FROM t) "
                    "SELECT tx, ty, ST_AsMVT({'fid': fid, "
                    + props
                    + "'geom': geom}, $layer, $extent, 'geom', 'fid'), count(*) "
                    "FROM g WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) "
                    "GROUP BY tx, ty ORDER BY tx, ty",
                    {
                        "path": str(dataset),
                        "west": west,
                        "east": east,
                        "start": start,
                        "stop": stop,
                        "zoom": zoom,
                        "extent": extent,
                        "buffer": buffer,
                        "layer": layer_name,
                        "tolerance": _WEB_MERCATOR_WIDTH_M / n / extent,
                    },
                )
                while batch := cursor.fetchmany(256):
                    for tx, ty, blob, count in batch:
                        yield int(tx), int(ty), bytes(blob), int(count)

    @staticmethod
    def _where(
        schema: dict[str, str],
        filters: Sequence[GeoFilter],
        circle: tuple[float, float, float] | None,
    ) -> _Where:
        where = _Where()
        for item in filters:
            if item.column not in schema:
                raise ContractViolation("Filter column missing.", code="GEO_FILTER_COLUMN_MISSING")
            column = _identifier(item.column)
            if item.op == "between":
                where.clauses.append(f"{column} BETWEEN ? AND ?")
            elif item.op == "eq":
                where.clauses.append(f"{column} = ?")
            else:
                where.clauses.append(f"{column} IN ({', '.join('?' for _ in item.values)})")
            where.parameters.extend(item.values)
        if circle is not None:
            lon, lat, radius = circle
            # Bounding box on the anchor first so Hilbert-ordered row groups prune.
            dlat = math.degrees(radius / _EARTH_RADIUS_M)
            dlon = dlat / max(math.cos(math.radians(lat)), 1e-6)
            where.clauses.append(
                "cx BETWEEN ? AND ? AND cy BETWEEN ? AND ? AND "
                f"2 * {_EARTH_RADIUS_M} * asin(sqrt(pow(sin(radians(cy - ?) / 2), 2) + "
                "cos(radians(?)) * cos(radians(cy)) * pow(sin(radians(cx - ?) / 2), 2))) <= ?"
            )
            where.parameters.extend(
                [lon - dlon, lon + dlon, lat - dlat, lat + dlat, lat, lat, lon, radius]
            )
        return where

    def aggregate(self, dataset: Path, request: GeoAggregateRequest) -> GeoAggregateResult:
        schema = self._schema(dataset)
        for name in (
            *request.sums,
            *(column for item in request.weighted_sums for column in item[1:]),
            *request.stats,
            *(h.column for h in request.histograms),
            *(c.column for c in request.categories),
            *(c.weight for c in request.categories if c.weight),
        ):
            if name not in schema:
                raise ContractViolation("Measure column missing.", code="GEO_MEASURE_MISSING")
        where = self._where(schema, request.filters, request.circle)
        source = f"FROM read_parquet(?) WHERE {where.sql()}"
        parameters = [str(dataset), *where.parameters]
        with self._connection(spatial=False) as connection:
            selects = ["count(*)"]
            selects += [f"sum({_identifier(name)})" for name in request.sums]
            selects += [
                f"sum({_identifier(left)} * {_identifier(right)})"
                for _, left, right in request.weighted_sums
            ]
            selects += [
                f"count({_identifier(name)}), min({_identifier(name)}), "
                f"max({_identifier(name)}), avg({_identifier(name)}), "
                f"median({_identifier(name)})"
                for name in request.stats
            ]
            row = connection.execute(
                f"SELECT {', '.join(selects)} {source}",
                parameters,
            ).fetchone()
            count = int(row[0])
            names = [*request.sums, *(item[0] for item in request.weighted_sums)]
            sums = {
                name: (None if value is None else float(value))
                for name, value in zip(names, row[1 : 1 + len(names)], strict=True)
            }
            stats: dict[str, dict[str, float | int | None]] = {}
            offset = 1 + len(names)
            for name in request.stats:
                known, low, high, mean, median = row[offset : offset + 5]
                stats[name] = {
                    "count": int(known),
                    "missing": count - int(known),
                    "min": _number(low),
                    "max": _number(high),
                    "mean": _number(mean),
                    "median": _number(median),
                }
                offset += 5
            histograms: dict[str, list[int]] = {}
            for histogram in request.histograms:
                column = _identifier(histogram.column)
                cases = ", ".join(
                    f"count(*) FILTER (WHERE {column} >= ? AND {column} < ?)"
                    for _ in histogram.edges[:-1]
                )
                bounds = [
                    value
                    for pair in zip(histogram.edges[:-1], histogram.edges[1:], strict=True)
                    for value in pair
                ]
                histograms[histogram.name] = [
                    int(value)
                    for value in connection.execute(
                        f"SELECT {cases} {source}",
                        [*bounds, *parameters],
                    ).fetchone()
                ]
            categories: dict[str, list[tuple[str | None, float]]] = {}
            for category in request.categories:
                column = _identifier(category.column)
                measure = f"sum({_identifier(category.weight)})" if category.weight else "count(*)"
                categories[category.name] = [
                    (None if value is None else str(value), float(total or 0))
                    for value, total in connection.execute(
                        f"SELECT {column}, {measure} AS total {source} "
                        f"GROUP BY {column} ORDER BY total DESC, {column} LIMIT ?",
                        [*parameters, category.limit],
                    ).fetchall()
                ]
            ids: tuple[int, ...] | None = None
            truncated = False
            if request.id_limit:
                rows = connection.execute(
                    f"SELECT fid {source} ORDER BY fid LIMIT ?",
                    [*parameters, request.id_limit + 1],
                ).fetchall()
                truncated = len(rows) > request.id_limit
                ids = tuple(int(value) for (value,) in rows[: request.id_limit])
        return GeoAggregateResult(
            count=count,
            sums=sums,
            stats=stats,
            histograms=histograms,
            categories=categories,
            ids=ids,
            ids_truncated=truncated,
        )

    def zones(self, dataset: Path, request: GeoZoneRequest) -> GeoZoneResult:
        schema = self._schema(dataset)
        for name in (request.category, request.value):
            if name is not None and name not in schema:
                raise ContractViolation("Zone column missing.", code="GEO_MEASURE_MISSING")
        category = _identifier(request.category) if request.category else "NULL"
        value = _identifier(request.value) if request.value else "NULL::DOUBLE"
        parameters: list[Any] = [str(dataset)]
        if request.circle is None:
            hits = f"SELECT {category} AS cat, {value} AS val, area_m2 AS a FROM read_parquet(?)"  # noqa: S608
            reference = None
        else:
            lon, lat, radius = request.circle
            dlat = math.degrees(radius / _EARTH_RADIUS_M)
            dlon = dlat / max(math.cos(math.radians(lat)), 1e-6)
            # Areas are measured in MAGNA-SIRGAS origen nacional (EPSG:9377) against a true
            # metric circle; TRY keeps one unmeasurable polygon from failing the whole read.
            hits = (
                f"SELECT {category} AS cat, {value} AS val, TRY(ST_Area(ST_Intersection("  # noqa: S608
                "ST_Transform(geometry, 'EPSG:4326', 'EPSG:9377', always_xy := true), c.g))) AS a "
                "FROM read_parquet(?), (SELECT ST_Buffer(ST_Transform(ST_Point(?, ?), "
                "'EPSG:4326', 'EPSG:9377', always_xy := true), ?, 32) AS g) c "
                "WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?"
            )
            parameters += [lon, lat, radius, lon - dlon, lon + dlon, lat - dlat, lat + dlat]
            reference = math.pi * radius * radius
        with self._connection(spatial=request.circle is not None) as connection:
            connection.execute(f"CREATE TEMP TABLE hits AS {hits}", parameters)
            area, features, unmeasured, mean, low, high = connection.execute(
                "SELECT coalesce(sum(a) FILTER (WHERE a > 0), 0), count(*) FILTER (WHERE a > 0), "
                "count(*) FILTER (WHERE a IS NULL), sum(val * a) FILTER (WHERE a > 0 AND val "
                "IS NOT NULL) / nullif(sum(a) FILTER (WHERE a > 0 AND val IS NOT NULL), 0), "
                "min(val) FILTER (WHERE a > 0), max(val) FILTER (WHERE a > 0) FROM hits"
            ).fetchone()
            categories = (
                tuple(
                    (None if key is None else str(key), float(total), int(count))
                    for key, total, count in connection.execute(
                        "SELECT cat, sum(a), count(*) FROM hits WHERE a > 0 "
                        "GROUP BY cat ORDER BY sum(a) DESC, cat"
                    ).fetchall()
                )
                if request.category
                else ()
            )
            histogram: tuple[float, ...] = ()
            if request.value_edges:
                bins = ", ".join(
                    "coalesce(sum(a) FILTER (WHERE val >= ? AND val < ?), 0)"
                    for _ in request.value_edges[:-1]
                )
                bounds = [
                    edge
                    for pair in zip(request.value_edges[:-1], request.value_edges[1:], strict=True)
                    for edge in pair
                ]
                histogram = tuple(
                    float(total)
                    for total in connection.execute(
                        f"SELECT {bins} FROM hits WHERE a > 0",  # noqa: S608
                        bounds,
                    ).fetchone()
                )
        return GeoZoneResult(
            area_m2=float(area),
            reference_area_m2=reference,
            features=int(features),
            unmeasured=int(unmeasured),
            categories=categories,
            value_mean_by_area=_number(mean),
            value_min=_number(low),
            value_max=_number(high),
            value_histogram_area=histogram,
        )

    def assign(self, plan: GeoAssignmentPlan) -> GeoAssignmentResult:
        """Write ``(fid, category)`` for every anchor inside a zone, ordered by ``fid``."""

        anchor_schema, zone_schema = self._schema(plan.anchors), self._schema(plan.zones)
        if not {"fid", "cx", "cy"} <= set(anchor_schema) or plan.category not in zone_schema:
            raise ContractViolation("Assignment column missing.", code="GEO_MEASURE_MISSING")
        category = _identifier(plan.category)
        destination = plan.destination.resolve(strict=False)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self._connection(spatial=True) as connection:
            connection.execute(
                "COPY (WITH z AS (SELECT list_position($precedence, "  # noqa: S608
                f"CAST({category} AS VARCHAR)) AS r, xmin, ymin, xmax, ymax, geometry "
                "FROM read_parquet($zones)), hit AS (SELECT p.fid, min(z.r) AS r "
                "FROM read_parquet($anchors) p JOIN z ON p.cx BETWEEN z.xmin AND z.xmax "
                "AND p.cy BETWEEN z.ymin AND z.ymax AND z.r IS NOT NULL "
                "AND ST_Contains(z.geometry, ST_Point(p.cx, p.cy)) GROUP BY p.fid) "
                "SELECT fid, $precedence[r] AS category FROM hit ORDER BY fid) "
                f"TO '{_path_literal(destination)}' (FORMAT parquet, COMPRESSION zstd)",
                {
                    "precedence": list(plan.precedence),
                    "zones": str(plan.zones),
                    "anchors": str(plan.anchors),
                },
            )
            (anchors,) = connection.execute(
                "SELECT count(*) FROM read_parquet(?)", [str(plan.anchors)]
            ).fetchone()
            (assigned,) = connection.execute(
                "SELECT count(*) FROM read_parquet(?)", [str(destination)]
            ).fetchone()
        return GeoAssignmentResult(
            anchors=int(anchors),
            assigned=int(assigned),
            sha256=_file_sha256(destination),
            bytes=destination.stat().st_size,
        )

    def tally(self, anchors: Path, assignments: Path, request: GeoTallyRequest) -> GeoTallyResult:
        """Sum anchor measures by assigned category; no geometry is read."""

        anchor_schema, assignment_schema = self._schema(anchors), self._schema(assignments)
        if any(name not in anchor_schema for name in request.sums) or not {
            "fid",
            "category",
        } <= set(assignment_schema):
            raise ContractViolation("Tally column missing.", code="GEO_MEASURE_MISSING")
        where = self._where(anchor_schema, (), request.circle)
        sums = "".join(f", sum(p.{_identifier(name)})" for name in request.sums)
        measures = "".join(f", {_identifier(name)}" for name in request.sums)
        with self._connection(spatial=False) as connection:
            rows = connection.execute(
                f"WITH p AS (SELECT fid{measures} FROM read_parquet(?) "  # noqa: S608
                f"WHERE {where.sql()}) SELECT a.category, count(*){sums} FROM p "
                "LEFT JOIN read_parquet(?) a USING (fid) GROUP BY a.category "
                "ORDER BY list_position(?, a.category) NULLS LAST",
                [str(anchors), *where.parameters, str(assignments), list(request.precedence)],
            ).fetchall()
        if any(row[0] is not None and row[0] not in request.precedence for row in rows):
            raise IntegrityFailure(
                "Zone assignment holds an unknown category.", code="GEO_ASSIGNMENT_INVALID"
            )
        return GeoTallyResult(
            rows=tuple(
                (
                    row[0],
                    int(row[1]),
                    {
                        name: _number(value)
                        for name, value in zip(request.sums, row[2:], strict=True)
                    },
                )
                for row in rows
            )
        )

    def hexbins(self, dataset: Path, request: GeoHexbinRequest) -> GeoHexbinResult:
        schema = self._schema(dataset)
        if request.cell_column not in schema:
            raise ContractViolation("Cell column missing.", code="GEO_CELL_COLUMN_MISSING")
        where = self._where(schema, request.filters, request.circle)
        west, south, east, north = request.bbox
        cell = _identifier(request.cell_column)
        with self._connection(spatial=False) as connection:
            rows = connection.execute(
                f"SELECT {cell}, count(*) FROM read_parquet(?) "  # noqa: S608
                f"WHERE {where.sql()} AND cx BETWEEN ? AND ? AND cy BETWEEN ? AND ? "
                f"AND {cell} IS NOT NULL GROUP BY {cell} ORDER BY count(*) DESC, {cell} LIMIT ?",
                [
                    str(dataset),
                    *where.parameters,
                    west,
                    east,
                    south,
                    north,
                    request.max_cells + 1,
                ],
            ).fetchall()
        truncated = len(rows) > request.max_cells
        cells = tuple((str(value), int(total)) for value, total in rows[: request.max_cells])
        return GeoHexbinResult(
            cells=cells, total=sum(total for _, total in cells), truncated=truncated
        )


def _mvt_value(column: str, arrow_type: str) -> str:
    """MVT properties accept only VARCHAR, INTEGER, BIGINT, FLOAT, DOUBLE and BOOLEAN."""

    if arrow_type in ("int8", "int16", "uint8", "uint16"):
        return f"CAST({column} AS INTEGER)"
    if arrow_type == "date32[day]":
        return f"CAST({column} AS VARCHAR)"
    return column


def _number(value: Any) -> float | int | None:
    if value is None:
        return None
    return value if isinstance(value, int) else float(value)


def _path_literal(path: Path) -> str:
    text = str(path)
    if "'" in text or "\n" in text:
        raise ContractViolation("Output path is unsafe.", code="GEO_OUTPUT_PATH_INVALID")
    return text
