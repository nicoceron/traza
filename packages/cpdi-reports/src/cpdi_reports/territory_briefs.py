"""Deterministic rendering from the exact private department snapshot only."""

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.territory_briefs import DepartmentBriefPreview


def department_brief_report_section(payload: dict) -> dict:
    try:
        brief = DepartmentBriefPreview.model_validate(payload)
    except ValueError:
        raise IntegrityFailure(
            "Department brief failed verification.", code="TERRITORY_BRIEF_INTEGRITY_INVALID"
        ) from None
    entries = [
        {
            "label": "Pregunta, periodo, filtro y límites",
            "text": "\n".join(
                [
                    brief.request.question,
                    f"Periodo seleccionado: {brief.request.period}",
                    f"Filtro de grupos: {brief.request.group_filter or 'Sin filtro'}",
                    *brief.limitations,
                ]
            ),
            "record": {"preview_sha256": brief.sha256},
        }
    ]
    for snapshot in brief.snapshots:
        record = snapshot.record()
        entries.append(
            {
                "label": f"{snapshot.selector.label} · {record.department.name}",
                "text": "\n".join(
                    [
                        f"Receta: {record.recipe.title} · {record.recipe.version}",
                        f"Universo y cobertura: {record.coverage}",
                        *record.recipe.limitations,
                        f"Captura: {record.created_at}; ejecución: {record.run_id}",
                        f"Resultado retenido SHA-256: {snapshot.selector.retained_result_sha256}",
                        f"Registro público SHA-256: {snapshot.result_sha256}",
                        f"Periodos sin grupos: {record.empty_periods or 'Ninguno'}",
                        *[
                            f"Fuente {r.year}: {r.source_url}; "
                            f"capturada {r.retrieved_at}; revisión {r.revision_id}; "
                            f"cuerpo SHA-256 {r.body_sha256}; "
                            f"manifiesto SHA-256 {r.manifest_sha256}; consulta {r.query}"
                            for r in record.evidence
                        ],
                    ]
                ),
                "record": {
                    "department": record.department.code,
                    "result_sha256": snapshot.result_sha256,
                },
            }
        )
    entries.append(
        {
            "label": "Grupos retenidos y comparación exacta",
            "text": "\n".join(
                f"{row.label}: A={row.left if row.left is not None else 'Sin dato'}; "
                f"B={row.right if row.right is not None else 'Sin dato'}; "
                f"B menos A={row.difference if row.difference is not None else 'No comparable'}; "
                f"{row.unit}; {row.status}"
                for row in brief.rows
            )
            or "No hay grupos observados para este periodo y filtro; no equivale a cero.",
            "record": {"period": brief.request.period, "group_filter": brief.request.group_filter},
        }
    )
    return {
        "title": f"Análisis departamental retenido: {brief.request.title}",
        "classification": "private_case_record",
        "entries": entries,
    }
