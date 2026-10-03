"""Complete independent published evidence groups; no inference or source I/O."""

from cpdi_contracts import IntegrityFailure, canonical_json_dumps
from cpdi_contracts.published_consumer import UNITS, PublishedBrief, question_label


def _denominator(row):
    value = row.get("denominator")
    if not value:
        return row["population"] + "; cantidad no publicada en esta celda; no calculada"
    label = value["label"] + f" ({value['kind']})"
    if value["published_value"] is None:
        return label + "; cantidad no publicada; no calculada"
    unit = "miles de personas" if value["unit"] == "thousand_persons" else value["unit"]
    return label + f"; {value['published_value']} {unit}; celda {value['source_cell']}"


def _interval(row):
    value = row["confidence_interval"]
    if value is None:
        return "No disponible; no calculado"
    unit = UNITS[row["unit"]]
    limits = (
        f"{value['lower']} a {value['upper']} {unit}"
        if value["lower"] is not None
        else "Extremos no publicados; no calculados"
    )
    level = (
        f"{value['level'] * 100}%"
        if value["level"] is not None
        else "No verificado; no se supone 95%"
    )
    half = (
        f"; semiancho publicado {value['half_width']} {unit}"
        if value.get("half_width") is not None
        else ""
    )
    return limits + f"; nivel: {level}" + half


def published_consumer_section(payload: dict) -> dict:
    try:
        brief = PublishedBrief.model_validate(payload)
    except ValueError:
        raise IntegrityFailure(
            "Published brief failed verification.", code="PUBLISHED_BRIEF_INTEGRITY_INVALID"
        ) from None
    entries = [
        {
            "label": "Selección de preguntas publicadas; no constituye una comparación",
            "text": "\n".join([brief.request.question, *brief.limitations]),
            "record": {
                "preview_sha256": brief.sha256,
                "registry_revision": brief.snapshot.registry_revision,
                "source_revisions": brief.snapshot.source_revisions,
            },
        }
    ]
    for cell in brief.snapshot.cells:
        row = cell.record()
        locator = row["source_locator"]
        uncertainty = row.get("uncertainty")
        lines = [
            f"Pregunta publicada: {question_label(row)}",
            f"Valor: {row['value']} {UNITS[row['unit']]}",
            f"Periodo: {row['period']}; "
            f"referencia: {row.get('reference_period') or 'No declarada'}",
            f"Dominio: {row['geography']['label']} ({row['geography']['level']}); "
            f"alcance: {row.get('geographic_scope') or 'El dominio publicado indicado'}",
            f"Población: {row['population']}",
            "Cohorte fuente: " + canonical_json_dumps(row["cohort"]),
            "Denominador: " + _denominator(row),
            "Intervalo publicado: " + _interval(row),
            "Incertidumbre adicional: "
            + (
                canonical_json_dumps(uncertainty)
                if uncertainty
                else f"CVE: {row.get('coefficient_of_variation_percent')}; "
                "desconocidos permanecen nulos"
            ),
            f"Fuente: {row['source_url']}; SHA-256 {row['source_sha256']}",
            f"Hoja: {locator.get('sheet', locator.get('worksheet'))}; celda: {locator['cell']}",
        ]
        if "published_value" in row:
            lines.append(
                f"Valor original: {row['published_value']}; "
                f"transformación: {row.get('transformation') or 'Ninguna'}"
            )
        if row.get("unbound_anda"):
            lines.append(
                "Publicación oficial con identidad propia; "
                "sin estudio ANDA verificado para esta edición."
            )
        if "vintage" in row:
            lines.append(f"Edición: {row['vintage']}; histórico: {row['historical']}")
        entries.append(
            {
                "label": f"{row['family']} · {row['label']}",
                "text": "\n".join([*lines, *row.get("caveats", row.get("limitations", []))]),
                "record": cell.model_dump(mode="json"),
            }
        )
    return {
        "title": brief.request.title,
        "classification": "private_case_record",
        "entries": entries,
    }
