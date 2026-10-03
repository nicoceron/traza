"""Deterministic rendering from a saved DANE profile pack; no provider or workbook read."""

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.profile_briefs import (
    PROJECTIONS,
    STATE_LABELS,
    STATUS_LABELS,
    ProfileBrief,
)

UNAVAILABLE = "Valor no disponible en la fila publicada"


def _side(value, state):
    if value is not None:
        return value
    return UNAVAILABLE if state == "observed" else STATE_LABELS[state]


def _capital_city(group) -> str:
    rows = group.rows()
    return (
        f"{rows[0]['city_name']} ({rows[0]['municipality_code']})"
        if rows
        else "sin ciudad capital publicada"
    )


def profile_brief_section(payload: dict) -> dict:
    try:
        brief = ProfileBrief.model_validate(payload)
    except ValueError:
        raise IntegrityFailure(
            "Retained DANE profile failed verification.", code="PROFILE_BRIEF_INTEGRITY_INVALID"
        ) from None
    first = brief.snapshots[0]
    pair = len(brief.snapshots) == 2
    groups = [*brief.national_context, *(g for item in brief.snapshots for g in item.groups)]
    caveats = sorted({caveat for g in groups for caveat in g.contract()[1]["provider_caveats"]})
    entries = [
        {
            "label": "Pregunta, territorios y límites de procedencia",
            "text": "\n".join(
                [
                    brief.request.question,
                    *[
                        f"{'B' if index else 'A'}: {item.selector.label}; "
                        f"{item.catalog.geography.name}; DIVIPOLA {item.catalog.geography.code}; "
                        f"nivel {item.catalog.geography.level}; "
                        f"versión {item.catalog.geography.geography_version_id}"
                        for index, item in enumerate(brief.snapshots)
                    ],
                    "Corte de periodos: "
                    + (first.catalog.as_of.isoformat() if first.catalog.as_of else "sin corte"),
                    "Comparación: A menos B, solo para medidas compatibles.",
                    *brief.limitations,
                    *caveats,
                    f"Proyección retenida: {first.catalog.provider_version}; "
                    f"SHA-256 {first.catalog.artifact_sha256}",
                    f"SHA-256 de la vista revisada: {brief.sha256}",
                ]
            ),
            "record": {
                "preview_sha256": brief.sha256,
                "artifact_sha256": first.catalog.artifact_sha256,
                "catalog_sha256": [item.catalog.sha256 for item in brief.snapshots],
            },
        }
    ]
    for selected in brief.request.groups:
        key, spec = selected.projection_id, PROJECTIONS[selected.projection_id]
        catalog = first.catalog.group(key)
        captured = (
            [next(g for g in brief.national_context if g.projection_id == key)]
            if spec.scope == "national"
            else [
                next(g for g in item.groups if g.projection_id == key) for item in brief.snapshots
            ]
        )
        _definition, meaning = captured[0].contract()
        measures = {item.field: item for item in catalog.measures}
        labels = {item.value: item.label for item in catalog.dimensions}
        if spec.scope == "national":
            scope = "Contexto nacional o de mercados coincidentes; una sola serie, sin atribución."
        elif key == "profile-dane-department-capital-ipc-v1":
            scope = "Contexto de la ciudad capital, no del departamento: " + "; ".join(
                f"{'B' if index else 'A'} = {_capital_city(group)}"
                for index, group in enumerate(captured)
            )
        else:
            scope = "Observaciones del nivel geográfico seleccionado."
        values = []
        for row in brief.rows:
            if row.projection_id != key:
                continue
            where = row.period + (f"; {labels[row.dimension]}" if row.dimension else "")
            for value in row.values:
                measure = measures[value.field]
                text = (
                    f"{where}; {measure.label}: "
                    f"A={_side(value.left, row.left_state)}"
                    + (
                        f"; B={_side(value.right, row.right_state)}"
                        if pair and row.right_state is not None
                        else ""
                    )
                    + f"; {measure.unit}"
                )
                if value.difference is not None:
                    text += f"; A menos B={value.difference} {measure.difference_unit}"
                values.append(f"{text}; {STATUS_LABELS[value.status]}")
        supplement = captured[0].supplement()
        entries.append(
            {
                "label": catalog.label,
                "text": "\n".join(
                    [
                        scope,
                        f"Alcance estadístico retenido: {catalog.statistical_scope}",
                        "Periodos elegidos: " + ", ".join(selected.periods),
                        *(
                            [
                                "Dimensiones elegidas: "
                                + "; ".join(map(labels.get, selected.dimensions))
                            ]
                            if selected.dimensions
                            else []
                        ),
                        *meaning["warnings"],
                        *(f"{key}: {supplement[key]}" for key in sorted(supplement)),
                        *(
                            f"Fuente: {source['title']}; {source['url']}; registrada "
                            f"{source['retrieved_on']}; revisión {source['source_revision_id']}; "
                            f"SHA-256 registrado del cuerpo {source['body_sha256']}"
                            for source in meaning["sources"]
                        ),
                        f"Definición SHA-256 {catalog.definition_sha256}; "
                        f"contrato SHA-256 {catalog.meaning_sha256}",
                        *values,
                    ]
                ),
                # The complete rows occur once, in the normal retained-evidence section.
                "record": {
                    "projection_id": key,
                    "definition_sha256": catalog.definition_sha256,
                    "meaning_sha256": catalog.meaning_sha256,
                    "rows_sha256": [group.rows_sha256 for group in captured],
                },
            }
        )
    return {
        "title": f"Perfil económico retenido: {brief.request.title}",
        "classification": "private_case_record",
        "entries": entries,
    }
