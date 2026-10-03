"""One inseparable historical planning result, including all source limitations."""

from cpdi_contracts.renewal_reviews import RenewalReview

TITLE = "Hipótesis de renovación sin confirmar"
OUTCOMES = {
    "review_potential_renewal": "Revisar posible renovación — hipótesis sin confirmar",
    "outside_planning_window": "Fecha publicada fuera del horizonte declarado",
    "insufficient_evidence": "Evidencia insuficiente para la hipótesis",
}


def renewal_report_section(reviews):
    retained = [RenewalReview.model_validate(item.model_dump(mode="json")) for item in reviews]
    paragraphs = []
    for review in retained:
        preview = review.preview
        source, request, outcome = preview.proof, preview.request, preview.evaluation
        row, selected = source.row, request.selection
        paragraphs.append(
            "\n".join(
                [
                    f"Contrato publicado: {row.record_id}; fila: {row.source_row_id}.",
                    f"Comprador observado: {row.buyer_name}; "
                    f"identificador: {row.buyer_identifier}.",
                    f"Resultado: {OUTCOMES[outcome.outcome]}. Motivo: {outcome.reason}.",
                    f"Planificación declarada: {request.planning_date}; "
                    f"horizonte: {request.horizon_days} días.",
                    f"Firma publicada: {row.reference_date or 'no publicada'}.",
                    f"Fin de responsabilidades publicado: {row.end_date or 'no publicado'}.",
                    f"Estado literal sin interpretación: {row.source_status or 'no publicado'}.",
                    f"Publicación consultada: {source.responses[1].retrieved_at}; "
                    f"revisión exportada: {source.source_revision}.",
                    "Actualización de fila en Socrata (no versión de modificación): "
                    f"{source.source_updated_at}.",
                    f"Prueba: {source.proof_id}; fila SHA-256: {source.row_sha256}.",
                    f"Consulta SHA-256: {source.query_sha256}; "
                    f"esquema SHA-256: {source.schema_sha256}.",
                    f"Evidencia original: {selected.evidence_id}; "
                    f"SHA-256: {selected.evidence_sha256}.",
                    f"Caso base: revisión {selected.expected_revision}; "
                    f"SHA-256: {selected.work_sha256}.",
                    f"Autor: {preview.principal_id}; registro: {review.recorded_at}.",
                    f"Razón del analista: {review.rationale}",
                    f"Enlace oficial publicado: {row.source_url or 'no disponible'}.",
                    *preview.limitations,
                ]
            )
        )
    return {
        "title": TITLE,
        "classification": "private_case_record",
        "entries": [
            {
                "label": (
                    "Hipótesis histórica, evidencia y regla declarada completas; "
                    "no licitación abierta"
                ),
                "text": "\n\n".join(paragraphs),
                "record": [item.model_dump(mode="json") for item in retained],
            }
        ],
    }
