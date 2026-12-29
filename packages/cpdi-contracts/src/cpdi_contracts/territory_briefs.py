"""Finite department briefs over immutable, source-owned aggregate recipes."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, Field, model_validator

from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.decision_reads import DecisionRecord, Digest, RecipeId
from cpdi_contracts.geo_briefs import MAX_BRIEF_BYTES, BriefModel, verified_json
from cpdi_contracts.workflows import CreateWorkRequest

MAX_RESULT_BYTES = 393_216
_BOGOTA = ZoneInfo("America/Bogota")


def _not_future_year(value: int) -> int:
    if value > max(2025, datetime.now(_BOGOTA).year):
        raise ValueError("TERRITORY_BRIEF_YEAR_FUTURE")
    return value


class DepartmentBriefSelection(BriefModel):
    label: Annotated[str, Field(min_length=1, max_length=120)]
    recipe_id: RecipeId
    department: Annotated[str, Field(pattern=r"^[0-9]{2}$")]
    year: Annotated[int, Field(ge=2022), AfterValidator(_not_future_year)]
    run_id: Annotated[str, Field(pattern=r"^decision-[a-f0-9]{32}$")]
    retained_result_sha256: Digest


class DepartmentBriefRequest(BriefModel):
    kind: Literal["department"] = "department"
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    period: Annotated[int, Field(ge=2021), AfterValidator(_not_future_year)]
    group_filter: Annotated[str, Field(max_length=200)] = ""
    selections: Annotated[list[DepartmentBriefSelection], Field(min_length=1, max_length=2)]

    @model_validator(mode="after")
    def scope(self) -> Self:
        if any(self.period not in {item.year - 1, item.year} for item in self.selections):
            raise ValueError("TERRITORY_BRIEF_PERIOD_INVALID")
        if len(self.selections) == 2:
            first, second = self.selections
            if first.department == second.department or first.label == second.label:
                raise ValueError("TERRITORY_BRIEF_DISTINCT_SELECTIONS_REQUIRED")
        return self


class DepartmentBriefSnapshot(BriefModel):
    selector: DepartmentBriefSelection
    result_json: Annotated[str, Field(max_length=MAX_RESULT_BYTES)]
    result_sha256: Digest

    def record(self) -> DecisionRecord:
        return verified_json(self.result_json, DecisionRecord, MAX_RESULT_BYTES)

    @model_validator(mode="after")
    def binding(self) -> Self:
        value, selector = self.record(), self.selector
        if (value.recipe.recipe_id, value.department.code, value.year, value.run_id) != (
            selector.recipe_id,
            selector.department,
            selector.year,
            selector.run_id,
        ) or canonical_json_hash(value) != self.result_sha256:
            raise ValueError("TERRITORY_BRIEF_BINDING_INVALID")
        return self


class DepartmentBriefRow(BriefModel):
    dimensions: list[str | None]
    label: str
    metric: str
    unit: str
    left: str | None
    right: str | None
    difference: str | None
    status: Literal["comparable", "single_selection", "missing_or_ambiguous_group"]


def department_brief_rows(
    request: DepartmentBriefRequest, snapshots: list[DepartmentBriefSnapshot]
):
    values = [snapshot.record() for snapshot in snapshots]
    first = values[0]
    if any(value.recipe != first.recipe or value.year != first.year for value in values[1:]):
        raise ValueError("TERRITORY_BRIEF_COMPARISON_INCOMPATIBLE")
    metric = (
        "production_tonnes"
        if first.recipe.recipe_id == "crop-supply"
        else "registrations"
        if first.recipe.recipe_id == "tourism-register"
        else "contracts"
    )
    dimensions = first.recipe.dimensions
    term = request.group_filter.casefold()
    maps = []
    for value in values:
        selected = {}
        for row in value.rows:
            key = tuple(getattr(row, dimension) for dimension in dimensions)
            if row.year == request.period and (
                not term or any(term in (part or "").casefold() for part in key)
            ):
                selected[key] = getattr(row, metric)
        maps.append(selected)
    keys = sorted(set().union(*(mapping.keys() for mapping in maps)), key=canonical_json_dumps)
    rows = []
    for key in keys:
        left = maps[0].get(key)
        right = maps[1].get(key) if len(maps) == 2 else None
        comparable = len(maps) == 2 and None not in key and left is not None and right is not None
        rows.append(
            DepartmentBriefRow(
                dimensions=list(key),
                label=" · ".join(part if part is not None else "Sin etiqueta" for part in key),
                metric=metric,
                unit=first.recipe.units[metric],
                left=None if left is None else str(left),
                right=None if right is None else str(right),
                difference=str(Decimal(str(right)) - Decimal(str(left))) if comparable else None,
                status="comparable"
                if comparable
                else "single_selection"
                if len(maps) == 1
                else "missing_or_ambiguous_group",
            )
        )
    return rows


DEPARTMENT_BRIEF_LIMITS = [
    "Solo se conserva la receta agregada y sus dos periodos originales; "
    "el contexto DANE dinámico no forma parte de esta captura.",
    "El periodo y el filtro textual Unicode casefold se aplican a "
    "grupos de la receta, no a personas ni empresas individuales.",
    "Ausencias y claves ambiguas no son cero; no se suman grupos como un total territorial único.",
    "Se conserva la unidad y el universo de la receta; no se calcula demanda, "
    "ingreso de proveedores, causalidad ni recomendación de inversión.",
    "Las capturas de los departamentos tienen fechas independientes; "
    "no son una instantánea atómica de la fuente.",
]


class DepartmentBriefPreview(BriefModel):
    schema_version: Literal["department-brief/1"] = "department-brief/1"
    tenant_id: str
    principal_id: str
    request: DepartmentBriefRequest
    snapshots: Annotated[list[DepartmentBriefSnapshot], Field(min_length=1, max_length=2)]
    rows: Annotated[list[DepartmentBriefRow], Field(max_length=2000)]
    limitations: list[str]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            [item.selector for item in self.snapshots] != self.request.selections
            or self.rows != department_brief_rows(self.request, self.snapshots)
            or self.limitations != DEPARTMENT_BRIEF_LIMITS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
            or len(canonical_json_dumps(self).encode()) > MAX_BRIEF_BYTES
        ):
            raise ValueError("TERRITORY_BRIEF_INTEGRITY_INVALID")
        return self

    @classmethod
    def build(cls, request, snapshots, tenant_id, principal_id):
        body = dict(
            schema_version="department-brief/1",
            tenant_id=tenant_id,
            principal_id=principal_id,
            request=request.model_dump(mode="json"),
            snapshots=[s.model_dump(mode="json") for s in snapshots],
            rows=[row.model_dump(mode="json") for row in department_brief_rows(request, snapshots)],
            limitations=DEPARTMENT_BRIEF_LIMITS,
        )
        return cls(**body, sha256=canonical_json_hash(body))


class CreateDepartmentBriefWorkRequest(CreateWorkRequest):
    kind: Literal["market"] = "market"
    department_brief: DepartmentBriefRequest
    preview_sha256: Digest

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            self.title != self.department_brief.title
            or self.content.scope.question != self.department_brief.question
            or self.market_query
            or self.market_family
        ):
            raise ValueError("TERRITORY_BRIEF_WORK_SCOPE_INVALID")
        return self
