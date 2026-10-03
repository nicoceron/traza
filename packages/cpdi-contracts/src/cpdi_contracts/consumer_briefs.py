"""One reviewed ENUT topic, exact published cells and immutable private captures.

This registry owns cell identity and meaning. Source values are never calculated
here: P22 supplies the existing source-replayed rows. Canonical row strings retain
their original numeric representation across Python, browser and report reads.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.workflows import CreateWorkRequest

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
Cell = Annotated[str, Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,3}$")]
Number = (
    Annotated[int, Field(strict=True)] | Annotated[float, Field(strict=True, allow_inf_nan=False)]
)
Annex = Literal["comparable_previous_waves_2024_2025", "eight_regions_2024_2025"]
Cohort = Literal["Total", "Hombre", "Mujer"]
Measure = Literal["percent", "minutes_per_participant_day"]
MAX_CELL_BYTES = 16_384
MAX_BRIEF_BYTES = 131_072
CARE_STUDY_ID = "910"
CARE_SHEET = "Cuadro_11"
TOPIC = (
    "Población de 10 años y más, participación y tiempo diario promedio por participante "
    "en actividades de cuidado no remunerado de menores de 5 años del hogar, por sexo"
)
PARTICIPATION = (
    "Participación en actividades de cuidado a menores de 5 años pertenecientes al hogar"
)
DURATION = (
    "Tiempo por participante en actividades de cuidado a menores de 5 años pertenecientes al hogar"
)
REFERENCE_PERIOD = "Día de referencia de la encuesta; recolección septiembre 2024-agosto 2025"
TRANSFORMATION = "Published hh:mm converted exactly to minutes; not a population mean."

# This is the sole cell mapping. API, browser and reports consume its validated
# result rather than inventing cell coordinates or matching translated labels.
COHORT_CELLS = {
    "Total": (("E13", "F13", "G13"), ("Q13", "R13", "S13"), "B13"),
    "Hombre": (("I13", "J13", "K13"), ("U13", "V13", "W13"), "C13"),
    "Mujer": (("M13", "N13", "O13"), ("Y13", "Z13", "AA13"), "D13"),
}
ANNEXES = {
    "comparable_previous_waves_2024_2025": {
        "label": "Anexo comparable con ondas anteriores · total nacional publicado",
        "url": "https://www.dane.gov.co/files/operaciones/ENUT/anex-ENUT-2024-2025-2.xlsx",
        "sha256": "3e211f46557716534f4318bbbab46e288c954a5ad61652b1b67df9668062690b",
    },
    "eight_regions_2024_2025": {
        "label": "Anexo de ocho regiones · total nacional publicado",
        "url": "https://www.dane.gov.co/files/operaciones/ENUT/anex-OchoRegiones-ENUT-2024-2025-2.xlsx",
        "sha256": "1e9563e66baf1b57d975e41a40c288f40a444bbd7165bedc5b7c4794dc4a3fc8",
    },
}
LIMITATIONS = [
    "Celdas publicadas de ENUT 2024\N{EN DASH}2025, para personas de 10 años y más. "
    "El total nacional pertenece exclusivamente al anexo seleccionado; "
    "no se aplica ningún filtro municipal ni se mezclan los dos anexos.",
    "Participación es un porcentaje de la población indicada. El tiempo diario "
    "es un promedio condicionado a participar; no es un promedio de toda la población.",
    "La población se publica en miles de personas. El número de participantes "
    "en las celdas de tiempo no está publicado y no se calcula a partir del porcentaje.",
    "Esta definición de cuidado incluye jugar, leer o contar cuentos y llevar al parque "
    "a menores de cinco años del hogar; no equivale a todas las actividades de cuidado.",
    "No estima demanda, clientes, disposición a pagar, tendencias entre anexos ni "
    "diferencias estadísticamente significativas. Los intervalos publicados se conservan.",
]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConsumerCareRequest(Closed):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    topic: Literal["household-child-under-five-care"]
    annex: Annex
    geography: Literal["national"]
    period: Literal["2024-2025"]
    cohorts: Annotated[list[Cohort], Field(min_length=1, max_length=3)]
    title: Annotated[str, Field(min_length=1, max_length=200)]
    question: Annotated[str, Field(min_length=1, max_length=1000)]

    @model_validator(mode="after")
    def explicit(self) -> Self:
        if (
            len(set(self.cohorts)) != len(self.cohorts)
            or not self.title.strip()
            or not self.question.strip()
        ):
            raise ValueError("CONSUMER_BRIEF_SCOPE_INVALID")
        return self

    def cells(self) -> list[str]:
        return [COHORT_CELLS[cohort][measure][0] for measure in (0, 1) for cohort in self.cohorts]


class CareGeography(Closed):
    level: Literal["national"]
    code: None
    label: Literal["Total nacional"]


class CareCohort(Closed):
    age: None
    label: Cohort
    sex: Literal["Hombre", "Mujer"] | None


class CareInterval(Closed):
    half_width: None
    level: Literal[0.95]
    lower: Number
    upper: Number
    method: Literal["published_bounds"]
    source_cells: Annotated[list[Cell], Field(min_length=2, max_length=2)]
    unit: Measure


class CareDenominator(Closed):
    kind: Literal["population", "participants"]
    label: Text
    published_value: Number | None
    source_cell: Cell | None
    unit: Literal["thousand_persons"]


class CareLocator(Closed):
    sheet: Literal[CARE_SHEET]
    cell: Cell
    notes: Annotated[list[Cell], Field(min_length=1, max_length=20)]
    supporting_cells: Annotated[list[Cell], Field(min_length=1, max_length=20)]


class PublishedCareCell(Closed):
    indicator_id: Annotated[str, Field(pattern=r"^dane-[a-f0-9]{24}$")]
    study_id: Literal[CARE_STUDY_ID]
    family: Literal["ENUT"]
    method: Literal["official_published_estimate"]
    topic: Literal[TOPIC]
    label: Literal[PARTICIPATION, DURATION]
    question: Literal[PARTICIPATION, DURATION]
    period: Literal["2024-2025"]
    reference_period: Literal[REFERENCE_PERIOD]
    population: Text
    geography: CareGeography
    geographic_scope: Annex
    cohort: CareCohort
    unit: Measure
    value: Number
    published_value: Number | Annotated[str, Field(pattern=r"^[0-9]{1,2}:[0-5][0-9]$")]
    confidence_interval: CareInterval
    coefficient_of_variation_percent: Number
    denominator: CareDenominator
    source_url: Annotated[str, Field(max_length=200)]
    source_sha256: Digest
    source_locator: CareLocator
    caveats: Annotated[list[Text], Field(min_length=1, max_length=20)]
    transformation: Literal[TRANSFORMATION] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def meaning(self) -> Self:
        expected = ANNEXES[self.geographic_scope]
        duration = self.unit == "minutes_per_participant_day"
        cells = COHORT_CELLS[self.cohort.label]
        measure = cells[1 if duration else 0]
        population = f"Población de 10 años y más; {self.cohort.label}; Total nacional"
        denominator_label = population + (f" que participa: {DURATION}" if duration else "")
        identity = [self.study_id, self.source_url, self.source_locator.model_dump(mode="json")]
        identity_hash = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[
            :24
        ]
        interval = self.confidence_interval
        if (
            self.source_url != expected["url"]
            or self.source_sha256 != expected["sha256"]
            or self.indicator_id != f"dane-{identity_hash}"
            or self.source_locator.cell != measure[0]
            or interval.source_cells != list(measure[1:])
            or interval.unit != self.unit
            or not 0 <= interval.lower <= self.value <= interval.upper
            or self.coefficient_of_variation_percent < 0
            or self.cohort.sex != (None if self.cohort.label == "Total" else self.cohort.label)
            or self.population != population
            or self.label != (DURATION if duration else PARTICIPATION)
            or self.question != self.label
            or self.denominator.label != denominator_label
            or self.denominator.kind != ("participants" if duration else "population")
            or self.denominator.source_cell != (None if duration else cells[2])
        ):
            raise ValueError("CONSUMER_CELL_BINDING_INVALID")
        if duration:
            if (
                not isinstance(self.published_value, str)
                or not re.fullmatch(r"[0-9]{1,2}:[0-5][0-9]", self.published_value)
                or self.value
                != sum(
                    int(n) * unit
                    for n, unit in zip(self.published_value.split(":"), (60, 1), strict=True)
                )
                or self.denominator.published_value is not None
                or self.transformation != TRANSFORMATION
            ):
                raise ValueError("CONSUMER_PARTICIPANT_MEAN_INVALID")
        elif (
            self.published_value != self.value
            or interval.upper > 100
            or self.denominator.published_value is None
            or self.denominator.published_value <= 0
            or self.transformation is not None
        ):
            raise ValueError("CONSUMER_POPULATION_PERCENT_INVALID")
        return self


class ConsumerCareSnapshot(Closed):
    registry_revision: Digest
    indicator_revision: Digest
    cells_json: Annotated[
        list[Annotated[str, Field(max_length=MAX_CELL_BYTES)]], Field(min_length=2, max_length=6)
    ]
    cells_sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        self.records()
        if canonical_json_hash(self.cells_json) != self.cells_sha256:
            raise ValueError("CONSUMER_CELLS_HASH_INVALID")
        return self

    def records(self) -> list[PublishedCareCell]:
        result = []
        for text in self.cells_json:
            if len(text.encode("utf-8")) > MAX_CELL_BYTES:
                raise ValueError("CONSUMER_CELL_BYTES_EXCEEDED")
            raw = json.loads(text)
            if canonical_json_dumps(raw) != text:
                raise ValueError("CONSUMER_CELL_CANONICAL_INVALID")
            result.append(PublishedCareCell.model_validate(raw))
        return result


class ConsumerCarePreview(Closed):
    schema_version: Literal["consumer-care-brief/1"] = "consumer-care-brief/1"
    tenant_id: Annotated[str, Field(min_length=1, max_length=200)]
    principal_id: Annotated[str, Field(min_length=1, max_length=200)]
    request: ConsumerCareRequest
    snapshot: ConsumerCareSnapshot
    annex_label: Text
    limitations: Annotated[list[Text], Field(max_length=10)]
    sha256: Digest

    @model_validator(mode="after")
    def binding(self) -> Self:
        rows = self.snapshot.records()
        if (
            [row.source_locator.cell for row in rows] != self.request.cells()
            or any(row.geographic_scope != self.request.annex for row in rows)
            or self.annex_label != ANNEXES[self.request.annex]["label"]
            or self.limitations != LIMITATIONS
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
            or len(canonical_json_dumps(self).encode("utf-8")) > MAX_BRIEF_BYTES
        ):
            raise ValueError("CONSUMER_BRIEF_BINDING_INVALID")
        return self

    @classmethod
    def build(cls, request, snapshot, tenant, actor):
        body = dict(
            schema_version="consumer-care-brief/1",
            tenant_id=tenant,
            principal_id=actor,
            request=request.model_dump(mode="json"),
            snapshot=snapshot.model_dump(mode="json"),
            annex_label=ANNEXES[request.annex]["label"],
            limitations=LIMITATIONS,
        )
        return cls(**body, sha256=canonical_json_hash(body))


class CreateConsumerCareWorkRequest(CreateWorkRequest):
    kind: Literal["market"] = "market"
    consumer_brief: ConsumerCareRequest
    preview_sha256: Digest

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            self.title != self.consumer_brief.title
            or self.content.scope.question != self.consumer_brief.question
            or self.content.scope.geography != ANNEXES[self.consumer_brief.annex]["label"]
            or self.market_query
            or self.market_family
            or self.candidate_ids
            or self.opportunity_case_id is not None
        ):
            raise ValueError("CONSUMER_BRIEF_WORK_SCOPE_INVALID")
        return self
