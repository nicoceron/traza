"""Reviewed materialized questions, exact selections and immutable consumer answers.

The registry projects existing source-replayed rows. It never interprets search
text or publisher metadata as a new analytical contract.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.published_indicators import CulturalIndicator, HouseholdIndicator
from cpdi_contracts.workflows import CreateWorkRequest

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
Family = Literal[
    "ECC", "ENUT", "ENLEC", "ENPH", "ENTIC Hogares", "ECV", "EGIT", "EMICRON", "Multipurpose"
]
MAX_CELL_BYTES = 32768
MAX_BRIEF_BYTES = 524288
VERSION = "published-consumer-brief/1"
SCOPE_LABEL = "Dominios publicados de cada celda; no se combinan poblaciones"
FAMILIES = {
    "ECC": ("691",),
    "ENUT": ("910",),
    "ENLEC": ("550",),
    "ENPH": ("566",),
    "ENTIC Hogares": ("909",),
    "ECV": ("905",),
    "EGIT": ("864", "publication-98cf2f8ab1e3a58eb34e2aaf"),
    "EMICRON": ("914",),
    "Multipurpose": ("743",),
}
CULTURAL = frozenset(("ECC", "ENUT", "ENLEC"))
UNITS = {
    "percent": "%",
    "books_per_person": "libros por persona",
    "minutes_per_participant_day": "minutos por participante al día",
    "thousand_COP_per_acquiring_household_month": "miles de COP por hogar adquirente al mes",
    "COP_per_person_day": "COP por persona al día",
    "estimated_microbusinesses": "micronegocios estimados",
    "estimated_persons_occupied": "personas ocupadas estimadas",
    "thousand_COP_nominal_annual": "miles de COP nominales al año",
}
LIMITATIONS = [
    "Cada celda conserva su pregunta, población, dominio, periodo y denominador publicados. "
    "La selección no establece comparabilidad, diferencias significativas ni un total combinado.",
    "No se infiere demanda, clientes, disposición a pagar ni valores para otras geografías. "
    "No se enlazan personas, hogares ni empresas.",
    "La cobertura se limita a las tablas materializadas y verificadas. Una búsqueda de "
    "metadatos o un resultado vacío no produce una estimación.",
    "Los intervalos, márgenes y niveles no publicados o no verificados permanecen desconocidos. "
    "Se conservan las limitaciones de cada fuente y los valores originales.",
]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PublishedSelection(Closed):
    indicator_id: Annotated[str, Field(min_length=1, max_length=200)]
    row_sha256: Digest
    question_id: Digest
    period: Annotated[str, Field(min_length=1, max_length=100)]
    domain_id: Digest
    cohort_id: Digest


class PublishedCell(Closed):
    """The string, not a reserialized float-bearing row, is the evidence owner."""

    row_json: Annotated[str, Field(min_length=1, max_length=MAX_CELL_BYTES)]
    selection: PublishedSelection

    def record(self) -> dict:
        if len(self.row_json.encode("utf-8")) > MAX_CELL_BYTES:
            raise ValueError("PUBLISHED_CELL_BYTES_EXCEEDED")
        raw = json.loads(self.row_json)
        if canonical_json_dumps(raw) != self.row_json:
            raise ValueError("PUBLISHED_CELL_CANONICAL_INVALID")
        return raw

    @model_validator(mode="after")
    def integrity(self) -> Self:
        raw = self.record()
        family = raw.get("family")
        if family not in FAMILIES or raw.get("study_id") not in FAMILIES[family]:
            raise ValueError("PUBLISHED_FAMILY_BINDING_INVALID")
        model = CulturalIndicator if family in CULTURAL else HouseholdIndicator
        model.model_validate(raw)
        source = urlsplit(raw["source_url"])
        if (
            source.scheme != "https"
            or source.netloc != "www.dane.gov.co"
            or source.query
            or source.fragment
        ):
            raise ValueError("PUBLISHED_SOURCE_INVALID")
        if raw["unit"] not in UNITS:
            raise ValueError("PUBLISHED_UNIT_UNREVIEWED")
        if family not in CULTURAL:
            publication = raw["study_id"].startswith("publication-")
            if (
                raw.get("record_type") != ("official_publication" if publication else "anda_study")
                or raw.get("anda_study_id") != (None if publication else raw["study_id"])
                or raw.get("unbound_anda") is not publication
            ):
                raise ValueError("PUBLISHED_STUDY_BINDING_INVALID")
        if self.selection != selection_for(raw, self.row_json):
            raise ValueError("PUBLISHED_SELECTION_BINDING_INVALID")
        return self

    @classmethod
    def from_record(cls, raw: dict):
        text = canonical_json_dumps(raw)
        return cls(row_json=text, selection=selection_for(raw, text))


def question_label(raw: dict) -> str:
    return raw["question"] if raw["family"] in CULTURAL else raw["label"]


def domain_value(raw: dict) -> dict:
    return {"geography": raw["geography"], "geographic_scope": raw.get("geographic_scope")}


def cohort_value(raw: dict) -> dict:
    # A conditional participant mean is distinct from a population percentage,
    # even where the publisher gives both the same sex label.
    denominator = raw.get("denominator")
    return {
        "cohort": raw["cohort"],
        "population": raw["population"],
        "denominator": {key: denominator[key] for key in ("kind", "label", "unit")}
        if denominator
        else None,
        "unit": raw["unit"],
    }


def selection_for(raw: dict, text: str) -> PublishedSelection:
    locator = raw["source_locator"]
    identity = [
        raw["family"],
        raw["source_url"],
        raw["source_sha256"],
        locator.get("sheet", locator.get("worksheet")),
        question_label(raw),
    ]
    return PublishedSelection(
        indicator_id=raw["indicator_id"],
        row_sha256=hashlib.sha256(text.encode()).hexdigest(),
        question_id=canonical_json_hash(identity),
        period=raw["period"],
        domain_id=canonical_json_hash(domain_value(raw)),
        cohort_id=canonical_json_hash(cohort_value(raw)),
    )


class PublishedCatalogQuery(Closed):
    family: Family
    query: Annotated[str, Field(max_length=120)] = ""
    question_id: Digest | None = None
    period: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    domain_id: Digest | None = None
    cohort_id: Digest | None = None
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=25)] = 25


class PublishedFacet(Closed):
    id: Text
    label: Text
    count: Annotated[int, Field(ge=1)]


class PublishedFamily(Closed):
    family: Family
    count: Annotated[int, Field(ge=0)]


class PublishedCatalog(Closed):
    schema_version: Literal["published-consumer-catalog/1"] = "published-consumer-catalog/1"
    request: PublishedCatalogQuery
    registry_revision: Digest
    source_revisions: dict[str, Digest]
    families: Annotated[list[PublishedFamily], Field(min_length=9, max_length=9)]
    questions: Annotated[list[PublishedFacet], Field(max_length=1000)]
    periods: Annotated[list[PublishedFacet], Field(max_length=100)]
    domains: Annotated[list[PublishedFacet], Field(max_length=1000)]
    cohorts: Annotated[list[PublishedFacet], Field(max_length=2000)]
    items: Annotated[list[PublishedCell], Field(max_length=25)]
    total: Annotated[int, Field(ge=0)]
    status: Literal["published_estimates", "no_matching_estimates", "not_materialized"]
    limitations: list[Text]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            len(self.items) > min(self.request.limit, max(0, self.total - self.request.offset))
            or (self.status == "published_estimates") != (self.total > 0)
            or [row.family for row in self.families] != list(FAMILIES)
            or any(cell.record()["family"] != self.request.family for cell in self.items)
            or any(
                getattr(self.request, field) is not None
                and getattr(cell.selection, field) != getattr(self.request, field)
                for cell in self.items
                for field in ("question_id", "period", "domain_id", "cohort_id")
            )
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("PUBLISHED_CATALOG_BINDING_INVALID")
        return self


class PublishedBriefRequest(Closed):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    registry_revision: Digest
    cells: Annotated[list[PublishedSelection], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if (
            not self.title.strip()
            or not self.question.strip()
            or len({c.indicator_id for c in self.cells}) != len(self.cells)
        ):
            raise ValueError("PUBLISHED_SELECTION_INVALID")
        return self


class PublishedSnapshot(Closed):
    registry_revision: Digest
    source_revisions: dict[str, Digest]
    cells: Annotated[list[PublishedCell], Field(min_length=1, max_length=20)]


class PublishedBrief(Closed):
    schema_version: Literal["published-consumer-brief/1"] = VERSION
    tenant_id: Annotated[str, Field(min_length=1, max_length=200)]
    principal_id: Annotated[str, Field(min_length=1, max_length=200)]
    request: PublishedBriefRequest
    snapshot: PublishedSnapshot
    limitations: Annotated[list[Text], Field(min_length=4, max_length=4)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            self.request.registry_revision != self.snapshot.registry_revision
            or self.request.cells != [cell.selection for cell in self.snapshot.cells]
            or self.limitations != LIMITATIONS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
            or len(canonical_json_dumps(self).encode()) > MAX_BRIEF_BYTES
        ):
            raise ValueError("PUBLISHED_BRIEF_BINDING_INVALID")
        return self

    @classmethod
    def build(cls, request, snapshot, tenant, actor):
        body = dict(
            schema_version=VERSION,
            tenant_id=tenant,
            principal_id=actor,
            request=request.model_dump(mode="json"),
            snapshot=snapshot.model_dump(mode="json"),
            limitations=LIMITATIONS,
        )
        return cls(**body, sha256=canonical_json_hash(body))


class CreatePublishedWorkRequest(CreateWorkRequest):
    kind: Literal["market"] = "market"
    published_brief: PublishedBriefRequest
    preview_sha256: Digest

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            self.title != self.published_brief.title
            or self.content.scope.question != self.published_brief.question
            or self.content.scope.geography != SCOPE_LABEL
            or self.market_query
            or self.market_family
            or self.candidate_ids
            or self.opportunity_case_id is not None
        ):
            raise ValueError("PUBLISHED_WORK_SCOPE_INVALID")
        return self
