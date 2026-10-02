"""Fetch-free rendering of a validated, immutable geographic brief."""

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.geo_briefs import CityBriefPreview


def _value(value, unit):
    return "Sin dato" if value is None else f"{value} {unit or '(unidad no declarada)'}"


def city_brief_report_section(payload: dict) -> dict:
    try:
        brief = CityBriefPreview.model_validate(payload)
    except ValueError:
        raise IntegrityFailure(
            "Retained geographic brief failed verification.", code="GEO_BRIEF_INTEGRITY_INVALID"
        ) from None
    entries = [
        {
            "label": "Pregunta, alcance y límites",
            "text": "\n".join([brief.request.question, *brief.limitations]),
            "record": {"question": brief.request.question, "limitations": brief.limitations},
        }
    ]
    for snapshot in brief.snapshots:
        manifest, selected, related = snapshot.records()
        circle = snapshot.selector.circle
        area = (
            "Toda la capa de la ciudad"
            if circle is None
            else f"Centro ({circle.lon}, {circle.lat}); radio {circle.radius_m} m"
        )
        entries.append(
            {
                "label": f"{snapshot.selector.label} · {manifest.city.name} · {manifest.title}",
                "text": "\n".join(
                    [
                        area,
                        f"Método: {selected.method}",
                        *manifest.method_notes,
                        f"Periodo: {manifest.source.content_period}",
                        f"Fuente: {manifest.source.publisher} · {manifest.source.title}",
                        f"Publicación: {manifest.source.landing_page}",
                        f"Filtros: {snapshot.selector.filters or 'Sin filtros'}",
                        f"Registros seleccionados: {selected.count}",
                        f"Revisión: {manifest.revision_id}; manifiesto SHA-256: {manifest.sha256}",
                        f"Captura fuente: {manifest.acquisition.retrieved_to.isoformat()}",
                        f"Resultado SHA-256: {snapshot.selection_sha256}",
                        *[
                            f"{item.label}: {_value(item.value, item.unit)}"
                            for item in selected.totals
                        ],
                        f"Valores ausentes en la capa: {manifest.quality.values_missing}",
                        f"Valores fuera de rango: {manifest.quality.values_out_of_range}",
                        *[
                            f"Dependencia: {item.layer_id} · {item.revision_id} · "
                            f"manifiesto SHA-256: {item.sha256}"
                            for item in related
                        ],
                    ]
                ),
                # The complete manifest/result bytes occur once, in the normal
                # retained-evidence section, rather than duplicating large JSON.
                "record": {
                    "label": snapshot.selector.label,
                    "layer_id": manifest.layer_id,
                    "revision_id": manifest.revision_id,
                    "manifest_sha256": manifest.sha256,
                    "selection_sha256": snapshot.selection_sha256,
                },
            }
        )
        for statistic in selected.statistics:
            entries.append(
                {
                    "label": f"{snapshot.selector.label} · {statistic.label}",
                    "text": "\n".join(
                        [
                            f"Con dato: {statistic.count}; sin dato: {statistic.missing}",
                            f"Mínimo: {_value(statistic.minimum, statistic.unit)}",
                            f"Máximo: {_value(statistic.maximum, statistic.unit)}",
                            f"Media: {_value(statistic.mean, statistic.unit)}",
                            f"Mediana: {_value(statistic.median, statistic.unit)}",
                        ]
                    ),
                    "record": {
                        "name": statistic.name,
                        "selection_sha256": snapshot.selection_sha256,
                    },
                }
            )
        for distribution in selected.distributions:
            missing = distribution.missing if distribution.missing is not None else "No declarado"
            entries.append(
                {
                    "label": f"{snapshot.selector.label} · {distribution.label}",
                    "text": "\n".join(
                        [
                            distribution.note or "Distribución en el alcance seleccionado.",
                            *[
                                f"{item.label}: {_value(item.value, distribution.unit)}"
                                for item in distribution.items
                            ],
                            f"Ausentes: {missing}",
                        ]
                    ),
                    "record": {
                        "name": distribution.name,
                        "selection_sha256": snapshot.selection_sha256,
                    },
                }
            )
    if brief.comparison:
        label = f"{brief.request.selections[1].label} menos {brief.request.selections[0].label}"
        entries.append(
            {
                "label": label,
                "text": "\n".join(
                    f"{row.label}: A={_value(row.left, row.unit)}; "
                    f"B={_value(row.right, row.unit)}; "
                    f"diferencia={_value(row.difference, row.unit)}"
                    for row in brief.comparison
                ),
                "record": {"rows": [row.model_dump(mode="json") for row in brief.comparison]},
            }
        )
    return {
        "title": f"Análisis geográfico retenido: {brief.request.title}",
        "classification": "private_case_record",
        "entries": entries,
    }
