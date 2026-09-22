"""Human-readable scenario appendix bound to a recomputed private case result."""

from cpdi_contracts import IntegrityFailure
from cpdi_contracts.scenarios import (
    DeliveredCostScenario,
    PaintScenario,
    ScenarioResult,
    evaluate_scenario,
)

_ORIGINS = {
    "assumption": "Supuesto del cliente",
    "customer_record": "Registro del cliente",
    "source_reference": "Referencia de fuente aportada",
    "proxy": "Proxy de fuente; no es una observación del alcance elegido",
}
_UNITS = {
    "m2": "m²",
    "surface_ratio": "m² pintables por m² de área",
    "coats": "capas",
    "m2_per_litre": "m² por litro y capa",
    "fraction": "fracción de cero a uno",
    "rooms": "habitaciones",
    "days": "días",
    "kg_per_occupied_room_night": "kg por habitación-noche ocupada",
    "money": "importe total en la moneda declarada",
    "delivered_units": "unidades entregadas",
}


def scenario_report_section(payload: dict) -> dict:
    """Reject validly rehashed but mathematically altered records before rendering.

    ``record`` retains complete typed data for JSON exports while ``text`` makes
    the frozen HTML/PDF readable. Jinja's existing escaped template remains the
    only renderer; source locators here are text and are never fetched.
    """
    result = ScenarioResult.model_validate(payload)
    if evaluate_scenario(result.request) != result:
        raise IntegrityFailure(
            "Stored scenario does not match its declared calculation.",
            code="SCENARIO_REPORT_RECOMPUTATION_MISMATCH",
        )
    request = result.request
    scope = request.scope
    entries = [
        {
            "label": "Escenario condicionado; no es demanda observada ni pronóstico validado",
            "text": (
                f"Pregunta: {scope.question}\nGeografía: {scope.geography}\n"
                f"Universo: {scope.universe}\nPeriodo: {scope.period_start} a {scope.period_end}\n"
                f"Fecha de corte: {scope.as_of}\nResultado: {result.result} {result.unit}\n"
                f"Fórmula: {result.formula}\nVersión: {result.formula_version}\n"
                f"Precisión: {result.precision}"
            ),
            "record": {
                "scope": scope.model_dump(mode="json"),
                "result": result.result,
                "unit": result.unit,
                "currency": result.currency,
                "formula": result.formula,
                "formula_version": result.formula_version,
            },
        }
    ]
    if isinstance(request, PaintScenario):
        entries.append(
            {
                "label": "Pertinencia del área y etapa",
                "text": f"Base: {request.area_basis}\n"
                f"Justificación y exclusiones: {request.area_eligibility}",
                "record": {
                    "area_basis": request.area_basis,
                    "area_eligibility": request.area_eligibility,
                },
            }
        )
    for key, value in request.all_inputs().items():
        entries.append(
            {
                "label": f"Entrada: {key}",
                "text": (
                    f"Valor: {value.value} {_UNITS[value.unit]}\nOrigen: {_ORIGINS[value.origin]}\n"
                    f"Explicación: {value.explanation}\nReferencia: {value.locator}\n"
                    f"Fuente: {value.source_id or 'No aplica; entrada del cliente'}\n"
                    f"Revisión de fuente: {value.source_revision or 'No aplica'}\n"
                    f"Geografía original: {value.geography}\nUniverso original: {value.universe}\n"
                    f"Vigencia: {value.valid_from} a {value.valid_until}"
                ),
                "record": value.model_dump(mode="json"),
            }
        )
    if isinstance(request, DeliveredCostScenario):
        entries.append(
            {
                "label": "Base del costo entregado",
                "text": (
                    f"Moneda: {request.currency}\nUnidad entregada: {request.delivered_unit}\n"
                    f"Base de entrega: {request.delivery_basis}\n"
                    "Cada importe es un costo total compatible; no se realizaron conversiones."
                ),
            }
        )
        for cost in request.costs:
            entries.append(
                {
                    "label": f"Tratamiento de costo: {cost.cost_id}",
                    "text": (
                        f"Clase: {cost.kind}\nMoneda: {cost.currency}\n"
                        f"Base de entrega: {cost.delivery_basis}\n"
                        f"Base tributaria: {cost.tax_basis}\n"
                        f"Impuesto: {cost.tax_code or 'No aplica'}\n"
                        f"Costos gravados: {', '.join(cost.applies_to) or 'No aplica'}"
                    ),
                    "record": cost.model_dump(mode="json"),
                }
            )
    for row in result.sensitivity:
        entries.append(
            {
                "label": f"Sensibilidad: {row.input_key}; una entrada a la vez",
                "text": (
                    f"Entrada inferior: {row.low_input}; "
                    f"resultado: {row.low_result} {result.unit}\n"
                    f"Entrada superior: {row.high_input}; "
                    f"resultado: {row.high_result} {result.unit}\n"
                    "Se mantuvieron las demás entradas; no es un intervalo de confianza."
                ),
                "record": row.model_dump(mode="json"),
            }
        )
    entries.append(
        {
            "label": "Límites e integridad",
            "text": "\n".join(result.limitations)
            + (f"\nHash de entradas: {result.input_sha256}\nHash de resultado: {result.sha256}"),
            "record": {
                "limitations": result.limitations,
                "input_sha256": result.input_sha256,
                "sha256": result.sha256,
            },
        }
    )
    return {
        "title": f"Escenario: {request.title}",
        "classification": "private_case_record",
        "entries": entries,
    }
