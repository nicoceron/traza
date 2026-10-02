"""Retained city geo layers: published manifests and bounded analytical reads.

A manifest describes one complete, reconciled source revision of one city layer.
Responses never contain raw source rows; they carry aggregates, feature
identifiers of the retained revision and the exact method used.
"""

from datetime import date
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    model_validator,
)

from cpdi_contracts.canonical import canonical_json_hash

LayerId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{2,63}$")]
CityId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,31}$")]
RevisionId = Annotated[str, Field(pattern=r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=200)]
Bounds = tuple[float, float, float, float]
Theme = Literal["population", "buildings", "road_safety", "hazard", "facilities", "land"]
Analytics = Literal["census_blocks", "population_zones", "buildings", "events", "zones", "sites"]
FieldKind = Literal["count", "measure", "category", "date", "hour", "code", "flag"]


class GeoModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GeoCity(GeoModel):
    city_id: CityId
    name: Label
    divipola: Annotated[str, Field(pattern=r"^[0-9]{5}$")]
    bounds: Bounds
    center: tuple[float, float]


class GeoFieldDescriptor(GeoModel):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
    source_field: Annotated[str, Field(min_length=1, max_length=80)]
    label: Label
    kind: FieldKind
    unit: Annotated[str, Field(max_length=40)] | None = None
    categories: dict[str, Label] | None = None


class GeoSourceDescriptor(GeoModel):
    title: Label
    publisher: Label
    service_url: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=400)]
    landing_page: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=400)]
    terms_url: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=400)] | None
    scope_filter: Annotated[str, Field(max_length=300)]
    content_period: Label
    content_date: date | None


class GeoTileDescriptor(GeoModel):
    layer_name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
    min_zoom: Annotated[int, Field(ge=0, le=20)]
    max_zoom: Annotated[int, Field(ge=0, le=20)]
    properties: list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]]
    tile_count: Annotated[int, Field(ge=0)]
    feature_instances: Annotated[int, Field(ge=0)]
    max_tile_bytes: Annotated[int, Field(ge=0)]
    bytes: Annotated[int, Field(ge=0)]
    sha256: Digest


class GeoFeatureFile(GeoModel):
    row_count: Annotated[int, Field(ge=0)]
    bounds: Bounds | None
    bytes: Annotated[int, Field(ge=0)]
    sha256: Digest


class GeoLayerQuality(GeoModel):
    """Every source row is accounted for: retained or excluded with a reason."""

    source_rows: Annotated[int, Field(ge=0)]
    retained: Annotated[int, Field(ge=0)]
    unparseable_geometry: Annotated[int, Field(ge=0)]
    wrong_geometry_type: Annotated[int, Field(ge=0)]
    collapsed_geometry: Annotated[int, Field(ge=0)]
    outside_city_bounds: Annotated[int, Field(ge=0)]
    repaired_geometry: Annotated[int, Field(ge=0)]
    values_out_of_range: dict[str, Annotated[int, Field(ge=0)]]
    values_missing: dict[str, Annotated[int, Field(ge=0)]]

    @model_validator(mode="after")
    def accounted(self) -> Self:
        excluded = (
            self.unparseable_geometry
            + self.wrong_geometry_type
            + self.collapsed_geometry
            + self.outside_city_bounds
        )
        if self.retained + excluded != self.source_rows:
            raise ValueError("GEO_QUALITY_UNACCOUNTED_ROWS")
        return self


class GeoAcquisition(GeoModel):
    source_metadata_sha256: Digest
    count_before: Annotated[int, Field(ge=0)]
    count_after: Annotated[int, Field(ge=0)]
    pages: Annotated[int, Field(ge=0)]
    page_receipts_sha256: Digest
    retrieved_from: AwareDatetime
    retrieved_to: AwareDatetime

    @model_validator(mode="after")
    def reconciled(self) -> Self:
        if self.count_before != self.count_after:
            raise ValueError("GEO_SOURCE_CHANGED_DURING_ACQUISITION")
        return self


class GeoPopulationJoin(GeoModel):
    """Exact reviewed SDP table joined one-to-one to its legacy UPZ boundaries."""

    schema_version: Literal["sdp-upz-population-join/1"] = "sdp-upz-population-join/1"
    table_url: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=400)]
    table_sha256: Digest
    table_bytes: Annotated[int, Field(gt=0, le=8 * 1024 * 1024)]
    sheet: Literal["Hoja1"] = "Hoja1"
    projection_year: Literal[2026] = 2026
    population_scope: Literal["Cabecera Municipal"] = "Cabecera Municipal"
    input_rows: Literal[3472] = 3472
    selected_rows: Literal[112] = 112
    matched_rows: Literal[112] = 112
    table_join_field: Literal["Código UPZ"] = "Código UPZ"
    boundary_join_field: Literal["CODIGO_UPZ"] = "CODIGO_UPZ"
    normalization: Literal["decimal_integer_code"] = "decimal_integer_code"
    parser: Literal["P08/spreadsheet/1.0.0"] = "P08/spreadsheet/1.0.0"
    parser_warnings: tuple[Literal["FORMULAS_USE_CACHED_VALUES"]] = ("FORMULAS_USE_CACHED_VALUES",)
    boundary_source: GeoSourceDescriptor
    boundary_acquisition: GeoAcquisition

    @model_validator(mode="after")
    def reconciled(self) -> Self:
        if self.boundary_acquisition.count_after != self.matched_rows:
            raise ValueError("GEO_POPULATION_JOIN_COUNT_MISMATCH")
        return self


class GeoLayerManifest(GeoModel):
    schema_version: Literal["city-geo-layer/1"] = "city-geo-layer/1"
    layer_id: LayerId
    revision_id: RevisionId
    spec_sha256: Digest
    city: GeoCity
    theme: Theme
    analytics: Analytics
    title: Label
    description: Annotated[str, Field(min_length=1, max_length=1200)]
    geometry_kind: Literal["polygon", "point"]
    source: GeoSourceDescriptor
    fields: list[GeoFieldDescriptor]
    acquisition: GeoAcquisition
    table_join: GeoPopulationJoin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    features: GeoFeatureFile
    tiles: GeoTileDescriptor
    quality: GeoLayerQuality
    method_notes: list[Annotated[str, Field(min_length=1, max_length=600)]]
    built_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self, info: ValidationInfo) -> Self:
        signing = bool(info.context and info.context.get("signing"))
        if not signing and (
            canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("GEO_MANIFEST_HASH_MISMATCH")
        if self.quality.source_rows != self.acquisition.count_after:
            raise ValueError("GEO_MANIFEST_COUNT_MISMATCH")
        if self.analytics == "population_zones":
            if (
                self.table_join is None
                or self.features.row_count != self.table_join.matched_rows
                or self.table_join.boundary_acquisition != self.acquisition
                or self.source.service_url != self.table_join.table_url
                or self.quality.values_missing
                or self.quality.values_out_of_range
            ):
                raise ValueError("GEO_POPULATION_JOIN_INVALID")
        elif self.table_join is not None:
            raise ValueError("GEO_POPULATION_JOIN_UNEXPECTED")
        if self.features.row_count != self.quality.retained:
            raise ValueError("GEO_MANIFEST_RETAINED_MISMATCH")
        return self

    @classmethod
    def sign(cls, body: dict[str, Any]) -> Self:
        """Validate an unsigned body, then bind the hash of its serialized form."""

        unsigned = cls.model_validate({**body, "sha256": "0" * 64}, context={"signing": True})
        payload = unsigned.model_dump(mode="json", exclude={"sha256"})
        return cls.model_validate({**payload, "sha256": canonical_json_hash(payload)})


class GeoRevisionRef(GeoModel):
    layer_id: LayerId
    revision_id: RevisionId
    manifest_sha256: Digest


class GeoExposureDerivation(GeoModel):
    """Anchors of one census revision assigned to one hazard revision's zones.

    Derived once per revision pair when either side is published; serving only
    tallies it. The assignment file is bound by hash to both exact revisions.
    """

    schema_version: Literal["city-geo-exposure/1"]
    anchors: GeoRevisionRef
    zones: GeoRevisionRef
    category: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
    precedence: Annotated[list[Label], Field(min_length=1, max_length=32)]
    anchor_count: Annotated[int, Field(ge=0)]
    assigned: Annotated[int, Field(ge=0)]
    sha256: Digest
    bytes: Annotated[int, Field(ge=0)]
    built_at: AwareDatetime

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.assigned > self.anchor_count or len(set(self.precedence)) != len(self.precedence):
            raise ValueError("assignment counts or precedence are inconsistent")
        return self


class GeoLayerSummary(GeoModel):
    layer_id: LayerId
    revision_id: RevisionId
    city_id: CityId
    theme: Theme
    analytics: Analytics
    title: Label
    description: str
    geometry_kind: Literal["polygon", "point"]
    source: GeoSourceDescriptor
    table_join: GeoPopulationJoin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    retrieved_to: AwareDatetime
    row_count: Annotated[int, Field(ge=0)]
    bounds: Bounds | None
    tiles: GeoTileDescriptor
    fields: list[GeoFieldDescriptor]
    quality: GeoLayerQuality
    method_notes: list[str]
    filters: list["GeoFilterDescriptor"]
    map_field: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
    map_breaks: list[float]


class GeoFilterDescriptor(GeoModel):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
    label: Label
    kind: Literal["range", "set"]
    minimum: float | None = None
    maximum: float | None = None
    options: dict[str, Label] | None = None
    default: Annotated[str, Field(max_length=400)] | None = None


class GeoUnavailableLayer(GeoModel):
    """A reviewed layer with a published revision that cannot be served; others stay served.

    ``GEO_REVISION_RETIRED``: built from a specification that has since changed and
    awaits a rebuild. Any other code: the published revision failed verification.
    """

    layer_id: LayerId
    city_id: CityId
    title: Label
    code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,80}$")]
    customer_message: Annotated[str, Field(max_length=300)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class GeoCatalog(GeoModel):
    cities: list[GeoCity]
    layers: list[GeoLayerSummary]
    unavailable: list[GeoUnavailableLayer]


class GeoCircle(GeoModel):
    lon: Annotated[float, Field(ge=-180, le=180)]
    lat: Annotated[float, Field(ge=-85, le=85)]
    radius_m: Annotated[float, Field(ge=10, le=50_000)]


class GeoValue(GeoModel):
    name: str
    label: Label
    value: float | None
    unit: str | None = None


class GeoDistributionItem(GeoModel):
    key: str
    label: Label
    value: float


class GeoDistribution(GeoModel):
    name: str
    label: Label
    kind: Literal["parts", "histogram", "category"]
    unit: str | None = None
    items: list[GeoDistributionItem]
    missing: float | None = None
    note: Annotated[str, Field(max_length=400)] | None = None


class GeoStatistic(GeoModel):
    name: str
    label: Label
    unit: str | None = None
    count: Annotated[int, Field(ge=0)]
    missing: Annotated[int, Field(ge=0)]
    minimum: float | None
    maximum: float | None
    mean: float | None
    median: float | None


class GeoSelection(GeoModel):
    layer_id: LayerId
    revision_id: RevisionId
    circle: GeoCircle | None
    filters: dict[str, list[str | float]]
    count: Annotated[int, Field(ge=0)]
    totals: list[GeoValue]
    distributions: list[GeoDistribution]
    statistics: list[GeoStatistic]
    feature_ids: list[int] | None
    feature_ids_truncated: bool
    method: Annotated[str, Field(min_length=1, max_length=600)]
    related_revisions: dict[LayerId, RevisionId] = Field(default_factory=dict)


class GeoHexbins(GeoModel):
    layer_id: LayerId
    revision_id: RevisionId
    resolution: Annotated[int, Field(ge=5, le=10)]
    bbox: Bounds
    circle: GeoCircle | None
    filters: dict[str, list[str | float]]
    cells: list[tuple[Annotated[str, Field(pattern=r"^[0-9a-f]{15}$")], int]]
    total: Annotated[int, Field(ge=0)]
    maximum: Annotated[int, Field(ge=0)]
    truncated: bool


GeoLayerSummary.model_rebuild()
