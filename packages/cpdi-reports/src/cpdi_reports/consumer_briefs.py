"""Fetch-free ENUT appendix from one exact, typed private evidence snapshot."""

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.consumer_briefs import ConsumerCarePreview


def consumer_brief_report_section(payload: dict) -> dict:
    try:
        brief = ConsumerCarePreview.model_validate(payload)
    except ValueError:
        raise IntegrityFailure(
            "Published care brief failed verification.", code="CONSUMER_BRIEF_INTEGRITY_INVALID"
        ) from None
    entries = [
        {
            "label": "Pregunta, universo y límites",
            "text": "\n".join(
                [
                    brief.request.question,
                    brief.annex_label,
                    f"Periodo: {brief.request.period}; "
                    f"cohortes: {', '.join(brief.request.cohorts)}",
                    *brief.limitations,
                ]
            ),
            "record": {
                "preview_sha256": brief.sha256,
                "registry_revision": brief.snapshot.registry_revision,
                "indicator_revision": brief.snapshot.indicator_revision,
                "cells_sha256": brief.snapshot.cells_sha256,
            },
        }
    ]
    for row in brief.snapshot.records():
        participation = row.unit == "percent"
        unit_label = "%" if participation else "minutos por participante y día"
        denominator = (
            f"{row.denominator.published_value} miles de personas; "
            f"celda {row.denominator.source_cell}"
            if row.denominator.published_value is not None
            else "Número de participantes no publicado; no se ha calculado"
        )
        interval = row.confidence_interval
        entries.append(
            {
                "label": f"{row.cohort.label} · {row.label}",
                "text": "\n".join(
                    [
                        f"Estimación publicada: {row.published_value}"
                        + (" %" if participation else " hh:mm"),
                        *(
                            []
                            if participation
                            else [f"Conversión exacta: {row.value} minutos por participante y día"]
                        ),
                        f"Intervalo publicado del 95%: "
                        f"{interval.lower} a {interval.upper} {unit_label}",
                        f"CVE publicado: {row.coefficient_of_variation_percent} %",
                        f"Población: {row.population}; denominador: {denominator}",
                        row.reference_period,
                        f"Dominio: {brief.annex_label}",
                        f"Fuente: {row.source_url}; SHA-256 {row.source_sha256}",
                        f"Hoja: {row.source_locator.sheet}; celda: {row.source_locator.cell}",
                        *row.caveats,
                    ]
                ),
                "record": {
                    "indicator_id": row.indicator_id,
                    "source_locator": row.source_locator.model_dump(mode="json"),
                },
            }
        )
    return {
        "title": f"Cuidado y uso del tiempo: {brief.request.title}",
        "classification": "private_case_record",
        "entries": entries,
    }
