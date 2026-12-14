"""P09 closed public-buyer projections; no IO, joins, money or supplier fields.

Reviewed source schema: 2026-09-11. SoQL behavior follows the official docs:
https://dev.socrata.com/docs/datatypes/text.html (case and quote escaping)
https://dev.socrata.com/docs/functions/like.html (literal substring pattern)
https://dev.socrata.com/docs/system-fields.html (:id is not the published ID)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.opportunities import (
    DATE_BASES,
    SOURCES,
    BuyerObservation,
    BuyerScope,
    BuyerSnapshot,
    observation_id,
    snapshot_id,
)
from cpdi_source_socrata.decision_reads import DEPARTMENTS
from cpdi_source_socrata.view_metadata import SocrataMetadataError, parse_view_metadata

VERSION = "buyer-discovery/1"
HOST = "https://www.datos.gov.co"

# Each tuple is (DTO field, exact source field, exact metadata dataTypeName).
# No display-name alias guessing or schema fallback is permitted.
PROJECTIONS = {
    "plans": (
        ("record_id", "identificador_unico", "text"),
        ("buyer_name", "nombre_entidad", "text"),
        ("buyer_identifier", "nit_entidad", "text"),
        ("description", "descripcion", "text"),
        ("classification", "categorias_unspsc", "text"),
        ("reference_date", "fecha_esperada_de_inicio", "text"),
        ("end_date", "fecha_esperada_de_recepcion", "text"),
        ("source_url", "url_proceso", "url"),
    ),
    "processes": (
        ("record_id", "id_del_proceso", "text"),
        ("buyer_name", "entidad", "text"),
        ("buyer_identifier", "nit_entidad", "text"),
        ("buyer_department", "departamento_entidad", "text"),
        ("buyer_city", "ciudad_entidad", "text"),
        ("description", "descripci_n_del_procedimiento", "text"),
        ("classification", "codigo_principal_de_categoria", "text"),
        ("source_status", "estado_del_procedimiento", "text"),
        ("reference_date", "fecha_de_publicacion_del", "calendar_date"),
        ("end_date", "fecha_de_recepcion_de", "calendar_date"),
        ("source_url", "urlproceso", "url"),
    ),
    "contracts": (
        ("record_id", "id_contrato", "text"),
        ("buyer_name", "nombre_entidad", "text"),
        ("buyer_identifier", "nit_entidad", "number"),
        ("buyer_department", "departamento", "text"),
        ("buyer_city", "ciudad", "text"),
        ("description", "descripcion_del_proceso", "text"),
        ("classification", "codigo_de_categoria_principal", "text"),
        ("source_status", "estado_contrato", "text"),
        ("reference_date", "fecha_de_firma", "calendar_date"),
        ("end_date", "fecha_de_fin_del_contrato", "calendar_date"),
        ("source_url", "urlproceso", "url"),
    ),
}
DATE_FIELDS = {
    "plans": "annio",
    "processes": "fecha_de_publicacion_del",
    "contracts": "fecha_de_firma",
}
LIMITATIONS = (
    "Coincidencia literal en la descripción; capacidad y ajuste a especificaciones no verificados.",
    "Resultado acotado de una publicación SECOP II, no total nacional ni ausencia de demanda.",
    "Identificadores de fila y registro conservados; sin unión entre planes, procesos y contratos.",
    "El estado publicado no demuestra que una oportunidad esté abierta ni autoriza participar.",
    "No selecciona campos de importes, proveedores, contactos ni pagos; "
    "texto literal de la fuente.",
)


def invalid(code: str, stage: str | None = None) -> ContractViolation:
    return ContractViolation(
        "La consulta de compradores no cumple el contrato de la fuente.",
        code=code,
        details={"stage": stage} if stage in SOURCES else {},
    )


def validate_scope(scope: BuyerScope | dict[str, Any]) -> BuyerScope:
    try:
        # Revalidate even model instances: Pydantic model_copy/construct can bypass validation.
        result = BuyerScope.model_validate(
            scope.model_dump(mode="json") if isinstance(scope, BuyerScope) else scope
        )
    except (ValidationError, ValueError, TypeError):
        raise invalid("BUYER_SCOPE_INVALID") from None
    if result.department is not None and result.department not in DEPARTMENTS:
        raise invalid("BUYER_DEPARTMENT_UNSUPPORTED", result.stage)
    return result


def used_schema(scope: BuyerScope) -> dict[str, str]:
    scope = validate_scope(scope)
    return schema_for_stage(scope.stage)


def schema_for_stage(stage: str) -> dict[str, str]:
    if stage not in SOURCES:
        raise invalid("BUYER_SCOPE_INVALID")
    fields = {name: kind for _, name, kind in PROJECTIONS[stage]}
    if stage == "plans":
        fields["annio"] = "number"
    return fields


def department_label(scope: BuyerScope) -> str | None:
    if scope.department is None:
        return None
    if scope.stage == "contracts" and scope.department == "11":
        return "Distrito Capital de Bogotá"
    return DEPARTMENTS[scope.department]


def query_parameters(scope: BuyerScope) -> list[tuple[str, str]]:
    scope = validate_scope(scope)
    names = {alias: name for alias, name, _ in PROJECTIONS[scope.stage]}
    literal = scope.term.upper().replace("'", "''")
    clauses = [f"upper({names['description']}) like '%{literal}%'"]
    date = DATE_FIELDS[scope.stage]
    if scope.stage == "plans":
        clauses.append(f"{date}={scope.year}")
    else:
        clauses.extend(
            (
                f"{date} >= '{scope.year}-01-01T00:00:00'",
                f"{date} < '{scope.year + 1}-01-01T00:00:00'",
            )
        )
    label = department_label(scope)
    if label is not None:
        # Process labels may differ in case; no accent removal or fuzzy crosswalk.
        field = names["buyer_department"]
        if scope.stage == "processes":
            clauses.append(f"upper({field})='{label.upper()}'")
        else:
            clauses.append(f"{field}='{label}'")
    order = ":id ASC"
    if scope.order == "recent":
        order = f"{date} DESC,:id ASC"
    elif scope.order == "upcoming":
        end = names["end_date"]
        clauses.extend(
            (
                f"{end} >= '{scope.window_start}T00:00:00'",
                f"{end} < '{scope.window_end()}T00:00:00'",
            )
        )
        order = f"{end} ASC,:id ASC"
    return [
        ("$select", ":id AS source_row_id," + ",".join(used_schema(scope))),
        ("$where", " AND ".join(clauses)),
        ("$order", order),
        ("$limit", str(scope.limit + 1)),
        *([("$offset", str((scope.page - 1) * scope.limit))] if scope.page else []),
    ]


@dataclass(frozen=True)
class SourceMetadata:
    revision: str
    schema_sha256: str


def validate_metadata(scope: BuyerScope, payload: object) -> SourceMetadata:
    scope = validate_scope(scope)
    return validate_schema_metadata(scope.stage, payload)


def validate_schema_metadata(stage: str, payload: object) -> SourceMetadata:
    expected = schema_for_stage(stage)
    try:
        view = parse_view_metadata(payload, SOURCES[stage])
    except SocrataMetadataError as error:
        raise invalid(
            {
                "identity": "BUYER_METADATA_INVALID",
                "revision": "BUYER_REVISION_INVALID",
                "columns": "BUYER_SCHEMA_CHANGED",
            }[error.reason],
            stage,
        ) from None
    if view.licence_id != "CC_40_BY_SA":
        raise invalid("BUYER_LICENSE_CHANGED", stage)
    actual = {field: kind for field, kind in view.columns.items() if field in expected}
    if actual != expected:
        raise invalid("BUYER_SCHEMA_CHANGED", stage)
    return SourceMetadata(view.revision, canonical_json_hash(actual))


def _number(value: object, stage: str) -> str:
    # SODA numbers are normally JSON strings. Preserve a literal string, including
    # leading zeroes; never round identifiers through float or remove a check digit.
    if type(value) not in (str, int) or len(str(value)) > 500:
        raise invalid("BUYER_NUMBER_INVALID", stage)
    literal = str(value)
    try:
        number = Decimal(literal)
    except InvalidOperation:
        raise invalid("BUYER_NUMBER_INVALID", stage) from None
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        raise invalid("BUYER_NUMBER_INVALID", stage)
    return literal


def _url(value: object) -> tuple[str | None, bool]:
    if value is None:
        return None, False
    if isinstance(value, dict) and set(value) - {"url", "description"}:
        raise invalid("BUYER_PROJECTION_INVALID")
    candidate = value.get("url") if isinstance(value, dict) else value
    if not isinstance(candidate, str) or len(candidate) > 2000:
        return None, True
    try:
        return BuyerObservation.official_record(candidate), False
    except (ValueError, TypeError):
        return None, True


def normalize_observation(stage: str, raw: object, *, parse_dates: bool = True):
    """Normalize approved fields independently of a discovery query's filters."""
    allowed = set(schema_for_stage(stage)) | {"source_row_id"}
    if not isinstance(raw, dict) or set(raw) - allowed:
        raise invalid("BUYER_PROJECTION_INVALID", stage)
    row: dict[str, Any] = {
        alias: None
        for alias in (
            "buyer_identifier",
            "buyer_department",
            "buyer_city",
            "classification",
            "source_status",
            "reference_date",
            "end_date",
            "source_url",
        )
    }
    row["source_row_id"] = raw.get("source_row_id")
    if not isinstance(row["source_row_id"], str) or not row["source_row_id"].strip():
        raise invalid("BUYER_REQUIRED_FIELD_MISSING", stage)
    unsafe_url = False
    for alias, field, kind in PROJECTIONS[stage]:
        value = raw.get(field)
        if alias == "source_url":
            value, unsafe_url = _url(value)
        elif value is not None:
            if kind == "number":
                value = _number(value, stage)
            elif not isinstance(value, str):
                raise invalid("BUYER_FIELD_TYPE_INVALID", stage)
            elif kind == "calendar_date" and parse_dates:
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    raise invalid("BUYER_DATE_INVALID", stage) from None
        row[alias] = value
    for required in ("record_id", "buyer_name", "description"):
        if not isinstance(row[required], str) or not row[required].strip():
            raise invalid("BUYER_REQUIRED_FIELD_MISSING", stage)
    row["observation_id"] = observation_id(SOURCES[stage], row["source_row_id"])
    try:
        return BuyerObservation.model_validate(row), unsafe_url
    except (ValidationError, ValueError):
        raise invalid("BUYER_PROJECTION_INVALID", stage) from None


def normalize_snapshot(
    scope: BuyerScope,
    payload: object,
    metadata_before: object,
    metadata_after: object,
    *,
    observed_at: str,
) -> BuyerSnapshot:
    scope = validate_scope(scope)
    before = validate_metadata(scope, metadata_before)
    after = validate_metadata(scope, metadata_after)
    if before != after or (scope.revision and scope.revision != before.revision):
        raise invalid("BUYER_SOURCE_CHANGED", scope.stage)
    if not isinstance(payload, list) or len(payload) > scope.limit + 1:
        raise invalid("BUYER_ROW_BOUND_EXCEEDED", scope.stage)
    rows, seen = [], set()
    unsafe_url = False
    for raw in payload:
        observed, withheld = normalize_observation(scope.stage, raw)
        unsafe_url |= withheld
        row = observed.model_dump(mode="json")
        if row["source_row_id"] in seen:
            raise invalid("BUYER_DUPLICATE_ROWS", scope.stage)
        seen.add(row["source_row_id"])
        if scope.term.upper() not in row["description"].upper():
            raise invalid("BUYER_SCOPE_MISMATCH", scope.stage)
        if scope.stage == "plans":
            if Decimal(_number(raw.get("annio"), scope.stage)) != scope.year:
                raise invalid("BUYER_SCOPE_MISMATCH", scope.stage)
        elif row["reference_date"] is not None:
            if datetime.fromisoformat(row["reference_date"]).year != scope.year:
                raise invalid("BUYER_SCOPE_MISMATCH", scope.stage)
        elif scope.order:
            raise invalid("BUYER_SCOPE_MISMATCH", scope.stage)
        if scope.window_start:
            end = row["end_date"]
            if (
                not end
                or not scope.window_start
                <= datetime.fromisoformat(end).date().isoformat()
                < scope.window_end()
            ):
                raise invalid("BUYER_SCOPE_MISMATCH", scope.stage)
        if scope.order and rows:
            key = "end_date" if scope.window_start else "reference_date"
            previous = datetime.fromisoformat(rows[-1][key])
            current = datetime.fromisoformat(row[key])
            if current < previous if scope.window_start else current > previous:
                raise invalid("BUYER_ORDER_MISMATCH", scope.stage)
        label = department_label(scope)
        if label is not None:
            actual = row["buyer_department"]
            matches = (
                isinstance(actual, str) and actual.upper() == label.upper()
                if scope.stage == "processes"
                else actual == label
            )
            if not matches:
                raise invalid("BUYER_SCOPE_MISMATCH", scope.stage)
        rows.append(row)
    # Validate even the sentinel before excluding it; never silently drop a bad row.
    truncated = len(rows) > scope.limit
    rows = rows[: scope.limit]
    limitations = list(LIMITATIONS)
    if scope.stage == "plans":
        limitations.extend(
            (
                "Año de planeación; fechas previstas como texto publicado, no fechas garantizadas.",
                "Sin departamento en la proyección revisada; alcance exclusivamente nacional.",
                "end_date conserva recepción esperada, no vencimiento de contrato.",
            )
        )
    else:
        limitations.append("Geografía de registro del comprador, no lugar de entrega o ejecución.")
        if scope.stage == "processes":
            limitations.append("Cohorte de primera publicación; end_date es recepción publicada.")
        else:
            limitations.append(
                "Cohorte por firma; un contrato registrado no es una nueva licitación."
            )
    if scope.window_start:
        limitations.append(
            f"Fechas publicadas desde {scope.window_start} hasta antes de {scope.window_end()}. "
            "No confirman apertura ni renovación."
        )
    if unsafe_url:
        limitations.append("Enlace fuente inseguro o inválido omitido; no se ejecutó ni se abrió.")
    if truncated:
        limitations.append("Hay más coincidencias; el registro centinela no se muestra ni se suma.")
    result = {
        "schema_version": VERSION,
        "scope": scope.model_dump(mode="json"),
        "dataset_id": SOURCES[scope.stage],
        "source_url": f"{HOST}/d/{SOURCES[scope.stage]}",
        "source_revision": before.revision,
        "date_basis": DATE_BASES[scope.stage],
        "geography_basis": "national_only" if scope.stage == "plans" else "buyer_registration",
        "observed_at": observed_at,
        "query_sha256": canonical_json_hash(query_parameters(scope)),
        "schema_sha256": before.schema_sha256,
        "projection_sha256": canonical_json_hash(rows),
        "rows": rows,
        "returned_count": len(rows),
        "truncated": truncated,
        "limitations": limitations,
    }
    result["snapshot_id"] = snapshot_id(result)
    try:
        return BuyerSnapshot.model_validate(result)
    except (ValidationError, ValueError):
        raise invalid("BUYER_SNAPSHOT_INVALID", scope.stage) from None
