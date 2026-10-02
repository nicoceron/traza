"""Render exact DANE case evidence without reading the provider or a workbook."""

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.profile_briefs import ProfileBrief


PROFILE_ROW_STATUS_LABELS = {
    "comparable": "Comparación descriptiva compatible",
    "single_selection": "Una selección",
    "separate_context": "Contexto separado; sin diferencia territorial",
    "missing_or_ambiguous": "Dato ausente o clave ambigua; no comparable",
    "different_parent_denominator": "Departamentos de referencia distintos; no comparable",
}


def profile_brief_section(payload):
    try:
        brief = ProfileBrief.model_validate(payload)
    except (ValueError, StopIteration):
        raise IntegrityFailure("Retained DANE evidence failed verification.", code="PROFILE_BRIEF_INTEGRITY_INVALID") from None
    entries = [{
        "label": "Pregunta, territorios y límites de procedencia",
        "text": "\n".join([
            brief.request.question,
            *[f"{'A' if i == 0 else 'B'}: {s.selector.label}; {s.catalog.geography.name}; DIVIPOLA {s.catalog.geography.code}; {s.catalog.geography.level}; versión {s.catalog.geography.geography_version_id}" for i, s in enumerate(brief.snapshots)],
            *brief.limitations,
            "SHA-256 de la proyección retenida: " + brief.snapshots[0].catalog.artifact_sha256,
            "SHA-256 de la vista revisada: " + brief.sha256,
        ]),
        "record": {"preview_sha256": brief.sha256},
    }]
    first = brief.snapshots[0]
    groups = {g.projection_id: g for g in [*first.groups, *brief.national_context]}
    for selected in brief.request.groups:
        catalog = next(g for g in first.catalog.groups if g.projection_id == selected.projection_id)
        _definition, meaning, _rows, supplement = groups[selected.projection_id].records()
        measures = {m.field: m for m in catalog.measures}
        rows = [r for r in brief.rows if r.projection_id == selected.projection_id]
        sources = [
            f"{s['title']}; {s['url']}; procedencia registrada {s['retrieved_on']}; "
            f"revisión {s['source_revision_id']}; SHA-256 registrado del cuerpo {s['body_sha256']}"
            for s in meaning["sources"]
        ]
        values = []
        for row in rows:
            for value in row.values:
                measure = measures[value.field]
                values.append(
                    f"{row.period}; {row.dimension or 'Sin dimensión adicional'}; {measure.label}: "
                    f"A={value.left if value.left is not None else 'Sin dato'}; "
                    f"B={value.right if value.right is not None else 'Sin dato o no aplicable'}; "
                    f"{measure.unit}; A menos B={value.difference if value.difference is not None else 'No comparable'} "
                    f"{measure.difference_unit}; {PROFILE_ROW_STATUS_LABELS[value.status]}"
                )
        entries.append({
            "label": catalog.label,
            "text": "\n".join([
                f"Alcance estadístico retenido: {catalog.statistical_scope}",
                "Periodos elegidos: " + ", ".join(selected.periods),
                *meaning["warnings"], *meaning["provider_caveats"],
                *(f"{key}: {value}" for key, value in supplement.items()),
                *sources, *values,
            ]),
            "record": {"projection_id": selected.projection_id, "definition_sha256": catalog.definition_sha256,
                       "meaning_sha256": catalog.meaning_sha256, "rows": [r.model_dump(mode="json") for r in rows]},
        })
    return {"title": f"Perfil económico retenido: {brief.request.title}", "classification": "private_case_record", "entries": entries}
