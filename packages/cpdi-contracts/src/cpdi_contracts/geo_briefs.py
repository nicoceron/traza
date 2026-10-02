"""Closed, bounded geographic captures over retained reviewed city revisions.

P01 owns canonicalization and verification. Source JSON remains exact text so
Python float formatting cannot change an enclosing workflow hash in a browser.
Neither commands nor report rendering accept executable source configuration.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.geo_city import (
    Digest,
    GeoCircle,
    GeoLayerManifest,
    GeoSelection,
    LayerId,
    RevisionId,
)
from cpdi_contracts.workflows import CreateWorkRequest

MAX_MANIFEST_BYTES = 65_536
MAX_SELECTION_BYTES = 262_144
MAX_BRIEF_BYTES = 786_432


class BriefModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class BriefCircle(BriefModel):
    lon: Annotated[Decimal, Field(ge=-180, le=180, allow_inf_nan=False)]
    lat: Annotated[Decimal, Field(ge=-85, le=85, allow_inf_nan=False)]
    radius_m: Annotated[Decimal, Field(ge=10, le=50_000, allow_inf_nan=False)]

    def geo_circle(self) -> GeoCircle:
        return GeoCircle(lon=float(self.lon), lat=float(self.lat), radius_m=float(self.radius_m))


class CityBriefSelection(BriefModel):
    label: Annotated[str, Field(min_length=1, max_length=120)]
    layer_id: LayerId
    revision_id: RevisionId
    circle: BriefCircle | None
    filters: dict[
        str,
        Annotated[
            list[Annotated[str, Field(min_length=1, max_length=80)]],
            Field(min_length=1, max_length=64),
        ],
    ] = Field(default_factory=dict)
    related_revisions: Annotated[dict[LayerId, RevisionId], Field(max_length=4)] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if len(self.filters) > 10 or any(len(key) > 63 for key in self.filters):
            raise ValueError("GEO_BRIEF_FILTERS_INVALID")
        return self


class CityBriefRequest(BriefModel):
    kind: Literal["city"] = "city"
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    selections: Annotated[list[CityBriefSelection], Field(min_length=1, max_length=2)]

    @model_validator(mode="after")
    def explicit_pair(self) -> Self:
        if len(self.selections) == 2:
            first, second = self.selections
            if first.label == second.label or first.model_dump(
                exclude={"label"}
            ) == second.model_dump(exclude={"label"}):
                raise ValueError("GEO_BRIEF_DISTINCT_SELECTIONS_REQUIRED")
        return self


def verified_json(value: str, model: type[BaseModel], maximum: int):
    if len(value.encode("utf-8")) > maximum:
        raise ValueError("GEO_BRIEF_BYTES_EXCEEDED")
    parsed = model.model_validate_json(value)
    if canonical_json_dumps(parsed) != value:
        raise ValueError("GEO_BRIEF_CANONICAL_JSON_INVALID")
    return parsed


class CityBriefSnapshot(BriefModel):
    selector: CityBriefSelection
    manifest_json: Annotated[str, Field(max_length=MAX_MANIFEST_BYTES)]
    selection_json: Annotated[str, Field(max_length=MAX_SELECTION_BYTES)]
    selection_sha256: Digest
    related_manifest_json: Annotated[
        list[Annotated[str, Field(max_length=MAX_MANIFEST_BYTES)]], Field(max_length=4)
    ] = Field(default_factory=list)

    @model_validator(mode="after")
    def binding(self) -> Self:
        manifest, selection, related = self.records()
        requested = self.selector
        circle = None if requested.circle is None else requested.circle.geo_circle()
        if (
            (manifest.layer_id, manifest.revision_id) != (requested.layer_id, requested.revision_id)
            or (selection.layer_id, selection.revision_id)
            != (manifest.layer_id, manifest.revision_id)
            or selection.circle != circle
            or selection.filters != requested.filters
            or selection.related_revisions != requested.related_revisions
            or canonical_json_hash(selection) != self.selection_sha256
            or {item.layer_id: item.revision_id for item in related} != requested.related_revisions
            or len({item.layer_id for item in related}) != len(related)
            or any(item.theme != "hazard" or item.city != manifest.city for item in related)
        ):
            raise ValueError("GEO_BRIEF_BINDING_INVALID")
        if len({item.name for item in selection.totals}) != len(selection.totals):
            raise ValueError("GEO_BRIEF_AMBIGUOUS_TOTALS")
        return self

    def records(self) -> tuple[GeoLayerManifest, GeoSelection, list[GeoLayerManifest]]:
        return (
            verified_json(self.manifest_json, GeoLayerManifest, MAX_MANIFEST_BYTES),
            verified_json(self.selection_json, GeoSelection, MAX_SELECTION_BYTES),
            [
                verified_json(item, GeoLayerManifest, MAX_MANIFEST_BYTES)
                for item in self.related_manifest_json
            ],
        )


class BriefComparisonRow(BriefModel):
    name: str
    label: str
    unit: str | None
    left: str | None
    right: str | None
    difference: str | None
    status: Literal["comparable", "missing_value", "unit_unavailable"]


def compare_city_snapshots(snapshots: list[CityBriefSnapshot]) -> list[BriefComparisonRow]:
    if len(snapshots) != 2:
        return []
    first, left, _ = snapshots[0].records()
    second, right, _ = snapshots[1].records()
    # The first version compares locations within one reviewed layer/edition.
    # Cross-layer/vintage averages and population denominators are not inferred.
    if (
        (first.layer_id, first.revision_id, first.sha256)
        != (second.layer_id, second.revision_id, second.sha256)
        or left.filters != right.filters
        or left.related_revisions != right.related_revisions
        or (left.circle is None) != (right.circle is None)
        or (left.circle and right.circle and left.circle.radius_m != right.circle.radius_m)
        or left.method != right.method
        or [(item.name, item.unit) for item in left.totals]
        != [(item.name, item.unit) for item in right.totals]
    ):
        raise ValueError("GEO_BRIEF_COMPARISON_INCOMPATIBLE")
    rows = [("record_count", "Registros de la capa", "registros", left.count, right.count)]
    rows += [
        (a.name, a.label, a.unit, a.value, b.value)
        for a, b in zip(left.totals, right.totals, strict=True)
    ]
    return [
        BriefComparisonRow(
            name=name,
            label=label,
            unit=unit,
            left=None if a is None else str(a),
            right=None if b is None else str(b),
            difference=None
            if a is None or b is None or unit is None
            else str(Decimal(str(b)) - Decimal(str(a))),
            status="missing_value"
            if a is None or b is None
            else "unit_unavailable"
            if unit is None
            else "comparable",
        )
        for name, label, unit, a, b in rows
    ]


CITY_BRIEF_LIMITS = [
    "Resultado retenido de las selecciones explícitas; no es una estimación de demanda "
    "ni recomendación de inversión.",
    "El círculo y sus filtros no cambian el periodo, universo o método de la fuente.",
    "Los valores ausentes no son cero. Las áreas pueden solaparse; sus totales no deben "
    "sumarse como territorios independientes.",
    "Las proyecciones de UPZ y los censos suman unidades completas por punto interior; "
    "no estiman personas dentro del círculo.",
    "Las revisiones relacionadas se fijan individualmente; no se afirma una captura "
    "atómica de distintas fuentes.",
]


class CityBriefPreview(BriefModel):
    schema_version: Literal["city-brief/1"] = "city-brief/1"
    tenant_id: str
    principal_id: str
    request: CityBriefRequest
    snapshots: Annotated[list[CityBriefSnapshot], Field(min_length=1, max_length=2)]
    comparison: Annotated[list[BriefComparisonRow], Field(max_length=100)]
    limitations: list[str]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            [item.selector for item in self.snapshots] != self.request.selections
            or self.comparison != compare_city_snapshots(self.snapshots)
            or self.limitations != CITY_BRIEF_LIMITS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("GEO_BRIEF_INTEGRITY_INVALID")
        if len(canonical_json_dumps(self).encode("utf-8")) > MAX_BRIEF_BYTES:
            raise ValueError("GEO_BRIEF_BYTES_EXCEEDED")
        return self

    @classmethod
    def build(
        cls, request: CityBriefRequest, snapshots: list[CityBriefSnapshot], tenant: str, actor: str
    ):
        body = dict(
            schema_version="city-brief/1",
            tenant_id=tenant,
            principal_id=actor,
            request=request.model_dump(mode="json"),
            snapshots=[item.model_dump(mode="json") for item in snapshots],
            comparison=[item.model_dump(mode="json") for item in compare_city_snapshots(snapshots)],
            limitations=CITY_BRIEF_LIMITS,
        )
        return cls(**body, sha256=canonical_json_hash(body))


class CreateCityBriefWorkRequest(CreateWorkRequest):
    kind: Literal["market"] = "market"
    city_brief: CityBriefRequest
    preview_sha256: Digest

    @model_validator(mode="after")
    def brief_scope(self) -> Self:
        if (
            self.title != self.city_brief.title
            or self.content.scope.question != self.city_brief.question
            or self.market_query
            or self.market_family
        ):
            raise ValueError("GEO_BRIEF_WORK_SCOPE_MISMATCH")
        return self
