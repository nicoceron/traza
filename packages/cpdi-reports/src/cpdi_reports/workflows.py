"""Approved deterministic case report producer, sharing P05/P18/P03 lifecycle."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from cpdi_contracts import (
    EvidenceRef,
    HashRef,
    IntegrityFailure,
    MutationContext,
    PolicyRejected,
    ReadContext,
    ReportClaim,
    ReportInput,
    RunContext,
    canonical_json_hash,
)
from cpdi_reports.models import ReportTemplateDefinition
from cpdi_reports.renderer import JinjaReportRenderer, PdfRenderer
from cpdi_reports.service import ClaimVerifier, P05ReportStateGateway, ReportArtifactService
from cpdi_reports.templates import ReportTemplateRegistry


def workflow_template():
    for parent in Path(__file__).resolve().parents:
        root = parent / "templates/reports"
        html, css = root / "case-workflow-v1.html", root / "case-workflow-v1.css"
        if html.is_file() and css.is_file():
            return ReportTemplateRegistry(
                [
                    ReportTemplateDefinition(
                        template_code="case_workflow_v1",
                        template_version=1,
                        input_schema_version="1.0",
                        locale="es-CO",
                        template_path=html,
                        template_sha256="bae976085596dbb3e945d70fcdd57e4a24115cb9d5d4b2732d1d9e281146b511",
                        stylesheet_path=css,
                        stylesheet_sha256="976fbba804879846d16f35e8fa5a9c1cfd81d4133384331662220baae5134686",
                        parameters=(),
                        queries=(),
                    )
                ]
            ).get("case_workflow_v1", 1)
    raise PolicyRejected("Case report template unavailable.", code="CASE_REPORT_TEMPLATE_MISSING")


class WorkflowEvidenceResolver:
    def __init__(self, state):
        self.state = state

    def resolve(self, evidence: EvidenceRef, context: ReadContext) -> bool:
        try:
            case_id, revision = evidence.object_id.rsplit(":", 1)
            with self.state.read(context) as session:
                work = session.workflows.get(case_id, context, int(revision))
            return (
                evidence.evidence_type == "source_manifest"
                and str(evidence.evidence_id) == f"work-{work.sha256}"
            )
        except (ValueError, TypeError, AttributeError):
            return False


_REPORT_LABELS = {
    "question": "Pregunta",
    "jurisdiction": "Jurisdicción",
    "relationship": "Relación",
    "activity": "Actividad",
    "geography": "Geografía y base",
    "as_of": "Fecha de corte",
    "offering_kind": "Tipo de oferta",
    "commercial_context": "Contexto comercial declarado",
    "schema_version": "Versión del contrato",
    "buyer_channel": "Canal comprador",
    "buyer_industry": "Industria del comprador declarada; no filtro fuente ni cruce sectorial",
    "scheme": "Esquema de clasificación",
    "version": "Versión publicada",
    "code": "Código declarado; pendiente de verificación",
    "specification": "Especificación",
    "policy_name": "Política",
    "policy_version": "Versión de política",
    "disposition": "Resultado",
    "rationale": "Razón",
    "alternatives": "Alternativas",
    "option": "Opción considerada",
    "rejected_reason": "Razón para descartarla",
    "conditions": "Condiciones",
    "expires_on": "Válido hasta",
    "owner": "Responsable",
    "note": "Notas",
    "status": "Estado",
    "candidates": "Proveedores",
    "evidence_id": "Referencia de evidencia",
    "identity": "Identidad",
    "identity_receipt": "Recibo de identidad",
    "capability": "Capacidad declarada",
    "capability_receipt": "Recibo de capacidad",
    "operating_site": "Sede operativa",
    "certificate_holder": "Titular del certificado",
    "certificate_scope": "Alcance del certificado",
    "certificate_expiry": "Vencimiento del certificado",
    "certificate_receipt": "Recibo del certificado",
    "delivery_evidence": "Evidencia de entrega",
    "unknowns": "Información pendiente",
    "quote": "Cotización",
    "selected_id": "Proveedor seleccionado",
    "origin": "Origen",
    "receipt": "Recibo",
    "currency": "Moneda",
    "quantity": "Cantidad",
    "unit": "Unidad",
    "total": "Total",
    "tax_basis": "Base de impuestos",
    "delivery_basis": "Base de entrega",
    "incoterm": "Incoterm",
    "quoted_on": "Fecha de cotización",
    "valid_until": "Vigente hasta",
    "check_id": "Verificación",
    "label": "Nombre",
    "required": "Obligatoria",
    "execution": "Ejecución",
    "outcome": "Resultado de fuente",
    "provenance": "Procedencia",
    "processing": "Procesamiento",
    "review": "Revisión",
    "evidence_ids": "Referencias de evidencia",
    "task_id": "Tarea",
    "title": "Título",
    "due_date": "Fecha límite",
    "fit_reasons": "Ajuste comercial",
    "exclusions": "Exclusiones",
    "missing_evidence": "Evidencia faltante",
    "next_action": "Próxima acción",
    "win_receipt": "Recibo del resultado comercial",
}
_REPORT_STATES = {
    "pending": "Pendiente",
    "public_institutions": "Instituciones públicas",
    "private_businesses": "Empresas privadas",
    "households": "Hogares",
    "declared": "Declarado por el cliente; sin verificar",
    "unknown": "Desconocida explícitamente",
    "needs_information": "Requiere información",
    "approved": "Aprobada bajo política",
    "conditionally_approved": "Aprobada con condiciones",
    "declined": "Declinada",
    "expired": "Vencida",
    "source_observation": "Observación fuente",
    "unresolved": "Sin resolver",
    "corroborated": "Corroborada",
    "disputed": "Disputada",
    "goods": "Bienes",
    "service": "Servicios",
    "mixed": "Mixta",
    "draft": "Borrador",
    "evidence_requested": "Evidencia solicitada",
    "comparable": "Comparable",
    "selected": "Seleccionado",
    "closed": "Cerrado",
    "open": "Abierta",
    "done": "Completada",
    "cancelled": "Cancelada",
    "not_requested": "No solicitada",
    "queued": "En cola",
    "running": "En ejecución",
    "succeeded": "Ejecutada",
    "partial": "Parcial",
    "failed": "Fallida",
    "not_checked": "Sin verificar",
    "no_match_within_scope": "Sin candidato dentro del alcance",
    "candidate_finding": "Hallazgo candidato",
    "unavailable": "No disponible",
    "stale": "Desactualizada",
    "not_applicable": "No aplica",
    "official_publication": "Publicación oficial",
    "counterparty_declaration": "Declaración de contraparte",
    "customer_record": "Registro del cliente",
    "licensed_provider": "Proveedor licenciado",
    "original_observation": "Observación original",
    "extracted_value": "Valor extraído",
    "deterministic_calculation": "Cálculo determinista",
    "analyst_inference": "Inferencia del analista",
    "unreviewed": "Sin revisar",
    "accepted": "Aceptada",
    "rejected_match": "Coincidencia descartada",
    "escalated": "Escalada",
    "discovered": "Descubierta",
    "triage": "En evaluación",
    "qualified": "Calificada",
    "pursuing": "En seguimiento",
    "won": "Ganada",
    "lost": "Perdida",
    "not_relevant": "No relevante",
}
_ENUM_FIELDS = {
    "status",
    "disposition",
    "identity",
    "offering_kind",
    "buyer_channel",
    "origin",
    "execution",
    "outcome",
    "provenance",
    "processing",
    "review",
}


def _record_text(value, key=""):
    if value is None or value == "" or value == []:
        return "Sin registrar"
    if isinstance(value, bool):
        return "Sí" if value else "No"
    if isinstance(value, dict):
        return "\n".join(
            f"{_REPORT_LABELS.get(k, k)}: {_record_text(v, k)}" for k, v in value.items()
        )
    if isinstance(value, list):
        return "\n\n".join(f"{i + 1}. {_record_text(item)}" for i, item in enumerate(value))
    return _REPORT_STATES.get(str(value), str(value)) if key in _ENUM_FIELDS else str(value)


_COMMERCIAL_LABELS = {
    "assessment_id": "Evaluación",
    "kind": "Tipo",
    "candidate_evidence_id": "Proveedor citado",
    "scope_sha256": "Huella del alcance",
    "requirement": "Requisito",
    "conclusion": "Conclusión humana",
    "citations": "Referencias exactas",
    "certificate": "Alcance documental",
    "assessed_by": "Analista",
    "assessed_at": "Fecha de evaluación",
    "sha256": "SHA-256",
    "selection": "Selección retenida",
    "source_identity": "Identidad fuente",
    "source_revision": "Revisión fuente",
    "artifact_sha256": "SHA-256 del archivo",
    "locator": "Página y ubicación",
    "extraction_review": "Revisión del extracto",
    "quote_sha256": "SHA-256 de la cita",
    "document_kind": "Tipo de documento",
    "issuer": "Emisor",
    "holder": "Titular",
    "site": "Sede",
    "product": "Producto",
    "target": "Objetivo del caso",
    "observed": "Valor literal observado",
    "coverage": "Cobertura según el analista",
    "citation_indexes": "Índices de citas (desde cero)",
    "valid_from": "Vigente desde",
    "page_number": "Página",
}

_COMMERCIAL_STATES = {
    "specification_fit": "Ajuste de especificación",
    "certificate_scope": "Alcance de certificado",
    "supported": "Sustentado según el analista",
    "contradicted": "Contradicho según el analista",
    "supplier_certificate": "Certificado aportado del proveedor",
    "issuer_accreditation": "Acreditación del emisor; no certifica al proveedor",
    "within_scope": "Dentro del alcance según el analista",
    "outside_scope": "Fuera del alcance según el analista",
    "analyst_transcription": "Transcripción del analista",
    "document_extraction": "Extracto documental",
    "source_text": "Texto publicado",
}


def _commercial_text(value, key=""):
    if isinstance(value, dict):
        return "\n".join(
            f"{_COMMERCIAL_LABELS.get(k, _REPORT_LABELS.get(k, k))}: {_commercial_text(v, k)}"
            for k, v in value.items()
        )
    if isinstance(value, list):
        return "\n\n".join(f"{i + 1}. {_commercial_text(v)}" for i, v in enumerate(value))
    if key in {"kind", "conclusion", "document_kind", "coverage", "processing"}:
        return _COMMERCIAL_STATES.get(str(value), _record_text(value, key))
    return _record_text(value, key)


def workflow_report_input(request, work, template) -> ReportInput:
    if request.parameters != {
        "case_id": work.case_id,
        "revision": work.revision,
        "sha256": work.sha256,
    }:
        raise IntegrityFailure(
            "Report revision binding failed.", code="CASE_REPORT_BINDING_INVALID"
        )
    content = work.content
    outcome = {
        "needs_information": "Requiere información: no constituye autorización ni clearance",
        "approved": "Decisión aprobada bajo el alcance y la política registrados",
        "conditionally_approved": "Decisión condicionada: revisar condiciones y vencimiento",
        "declined": "Relación declinada bajo el alcance registrado",
        "expired": "Decisión vencida",
    }.get(content.decision.disposition)
    if outcome is None:
        raise PolicyRejected("Report needs a recorded outcome.", code="REPORT_DECISION_REQUIRED")
    reference = EvidenceRef(
        evidence_id=f"work-{work.sha256}",
        evidence_type="source_manifest",
        object_id=f"{work.case_id}:{work.revision}",
        label="Registro privado versionado",
        access_class="TENANT_PRIVATE",
        source_revision_id=None,
        as_of=work.updated_at,
    )

    def entry(label, value):
        return {
            "label": label,
            "text": _record_text(value),
            "record": value,
        }

    sections = [
        {
            "title": "Alcance y decisión del cliente",
            "classification": "private_case_record",
            "entries": [
                entry("Alcance explícito", content.scope.model_dump(mode="json")),
                entry("Decisión, razón y condiciones", content.decision.model_dump(mode="json")),
                entry(
                    "Responsable y notas privadas", {"owner": content.owner, "note": content.note}
                ),
            ],
        },
        {
            "title": "Verificaciones e información pendiente",
            "classification": "private_case_record",
            "entries": [
                entry(
                    "Revisión registrada por el analista; las dimensiones conservan su origen",
                    [c.model_dump(mode="json") for c in content.checks],
                ),
                entry("Tareas y recibos", [t.model_dump(mode="json") for t in content.tasks]),
            ],
        },
    ]
    if content.qualification:
        sections.append(
            {
                "title": "Calificación comercial",
                "classification": "private_case_record",
                "entries": [
                    entry(
                        "Declaración y decisión comercial",
                        content.qualification.model_dump(mode="json"),
                    )
                ],
            }
        )
    if content.shortlist:
        sections.append(
            {
                "title": "Comparación de proveedores",
                "classification": "private_case_record",
                "entries": [
                    entry(
                        "Identidad y evidencia declarada; selección no aprueba cumplimiento",
                        content.shortlist.model_dump(mode="json"),
                    )
                ],
            }
        )
    if content.renewal_reviews:
        from cpdi_reports.renewal_reviews import renewal_report_section

        sections.append(renewal_report_section(content.renewal_reviews))
    if content.commercial_assessments:
        sections.append(
            {
                "title": "Evaluaciones comerciales con referencias",
                "classification": "private_case_record",
                "entries": [
                    entry(
                        "Evaluación humana al momento de esta revisión; referencias exactas, no "
                        "autenticación del emisor ni aprobación de capacidad o cumplimiento. "
                        "Consultar disponibilidad, alcance y vigencia actuales en el caso.",
                        [item.model_dump(mode="json") for item in content.commercial_assessments],
                    )
                ],
            }
        )
        sections[-1]["entries"][0]["text"] = _commercial_text(sections[-1]["entries"][0]["record"])
    if content.relationship_assertions:
        sections.append(
            {
                "title": "Relaciones privadas declaradas",
                "classification": "private_case_record",
                "entries": [
                    entry(
                        "Revisión humana histórica; no verifica identidad, propiedad, licencia, "
                        "operación ni aprobación comercial. Los extremos documentales conservan "
                        "referencias exactas sin copiar valores ni citas; consultar disponibilidad "
                        "actual en el caso. Fechas declaradas, límites desconocidos explícitos.",
                        [item.model_dump(mode="json") for item in content.relationship_assertions],
                    )
                ],
            }
        )
    for observed in work.evidence:
        if (
            observed.kind == "market"
            and observed.payload.get("schema_version") == "dane-profile-brief/1"
        ):
            from cpdi_reports.profile_briefs import profile_brief_section

            sections.append(profile_brief_section(observed.payload))
        if (
            observed.kind == "market"
            and observed.payload.get("schema_version") == "department-brief/1"
        ):
            from cpdi_reports.territory_briefs import department_brief_report_section

            sections.append(department_brief_report_section(observed.payload))
        if observed.kind == "market" and observed.payload.get("schema_version") == "city-brief/1":
            from cpdi_reports.geo_briefs import city_brief_report_section

            sections.append(city_brief_report_section(observed.payload))
        elif observed.kind == "scenario":
            from cpdi_reports.scenarios import scenario_report_section

            sections.append(scenario_report_section(observed.payload))
        elif (
            observed.kind == "survey"
            and observed.payload.get("schema_version") == "consumer-care-brief/1"
        ):
            from cpdi_reports.consumer_briefs import consumer_brief_report_section

            sections.append(consumer_brief_report_section(observed.payload))
        elif (
            observed.kind == "survey"
            and observed.payload.get("schema_version") == "published-consumer-brief/1"
        ):
            from cpdi_reports.published_consumer import published_consumer_section

            sections.append(published_consumer_section(observed.payload))
        elif observed.kind == "survey":
            brief = observed.payload
            sections.append(
                {
                    "title": str(brief.get("title", "Contexto publicado de mercado")),
                    "classification": "private_case_record",
                    "entries": [
                        entry(
                            "Pregunta y límites",
                            "\n".join(
                                [
                                    str(brief.get("question", "")),
                                    *brief.get("limitations", []),
                                    *brief.get("unanswered_questions", []),
                                ]
                            ),
                        )
                    ]
                    + [
                        {
                            "label": row["label"],
                            "text": (
                                f"Estimación publicada: {row['value']} %\n"
                                f"Dominio: {row['geography']['label']} · Periodo: {row['period']}\n"
                                f"Población / denominador: {row['population']}\n"
                                f"Fuente: {row['source_url']}\n"
                                f"Hoja: {row['source_locator']['worksheet']} · "
                                f"Celda: {row['source_locator']['cell']}\n"
                                f"SHA-256 de la fuente: {row['source_sha256']}\n"
                                + "\n".join(row.get("limitations", []))
                            ),
                            "record": row,
                        }
                        for row in brief.get("items", [])
                    ],
                }
            )
        elif observed.kind == "procurement":
            selected = set(observed.payload["intent"]["observation_ids"])
            sections.append(
                {
                    "title": "Señales de compra seleccionadas",
                    "classification": "private_case_record",
                    "entries": [
                        {
                            "label": row["buyer_name"],
                            "text": (
                                f"Registro: {row['record_id']}\n{row['description']}\n"
                                f"Fecha publicada: {row.get('reference_date') or 'Sin registrar'}\n"
                                f"Estado literal: {row.get('source_status') or 'Sin registrar'}\n"
                                f"Fuente: {row['source_url']}\n"
                                "La observación no acredita por sí sola "
                                "vigencia ni ajuste comercial."
                            ),
                            "record": row,
                        }
                        for row in observed.payload["snapshot"]["rows"]
                        if row["observation_id"] in selected
                    ],
                }
            )
    sections.append(
        {
            "title": "Observaciones retenidas de las fuentes",
            "classification": "private_case_record",
            "entries": [
                {
                    "label": (
                        # A customer's own list is labelled as such, never as a public source.
                        f"Lista privada del cliente · {e.payload['list']['name']} · "
                        f"versión {e.payload['list']['version']}"
                        if e.kind == "private_list"
                        else str(e.payload.get("name") or e.kind)
                    ),
                    "text": (
                        f"Fuente: {e.source_identity}\nRevisión fuente: {e.source_revision}\n"
                        f"Capturada: {e.observed_at.isoformat()}\n"
                        f"Captura completa en su alcance: {'Sí' if e.complete else 'No'}\n"
                        f"Referencia: {e.evidence_id}\nSHA-256: {e.sha256}\n"
                        "El archivo JSON del informe conserva la observación completa."
                    ),
                    "record": e.model_dump(mode="json"),
                }
                for e in work.evidence
            ],
        }
    )
    return ReportInput(
        report_id=request.report_id,
        template_code="case_workflow_v1",
        template_version=1,
        template_hash=HashRef(hex_digest=template.composite_hash),
        generated_for={
            "case_id": work.case_id,
            "revision": work.revision,
            "title": work.title,
            "sha256": work.sha256,
            "outcome": outcome,
        },
        claims=[
            ReportClaim(
                claim_id="retained-case",
                claim_type="source_fact",
                text=(
                    f"El registro privado {work.case_id} revisión {work.revision} "
                    "contiene la decisión y observaciones reproducidas en este informe."
                ),
                evidence=[reference],
                query_execution_id=None,
                verified=True,
                verification_codes=["VERIFIED"],
            )
        ],
        sections=sections,
        caveats=[
            outcome,
            "Una declaración revisada conserva su origen. La integridad del archivo no acredita "
            "la autenticidad del emisor ni la actualidad de una fuente.",
            "Las verificaciones no solicitadas, fallidas o sin evidencia siguen pendientes. "
            "Las observaciones de directorio no prueban capacidad comercial.",
            "Las cifras publicadas conservan el alcance y denominador de cada fuente; "
            "no representan demanda ni ventas universales.",
        ],
        source_revision_ids=[],
        author=work.updated_by,
        reviewer=work.decision_by,
        generated_at=work.updated_at,
    )


class WorkflowClaimVerifier(ClaimVerifier):
    def __init__(self, state, template):
        super().__init__(WorkflowEvidenceResolver(state))
        self.state, self.template = state, template

    def verify(self, report_input, context):
        with self.state.read(context) as session:
            work = session.workflows.get(
                report_input.generated_for["case_id"],
                context,
                report_input.generated_for["revision"],
            )
        request = SimpleNamespace(
            report_id=report_input.report_id,
            parameters={"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256},
        )
        if report_input != workflow_report_input(request, work, self.template):
            raise PolicyRejected(
                "Report content differs from the retained revision.",
                code="CASE_REPORT_CONTENT_MISMATCH",
            )
        return super().verify(report_input, context)


class CaseReportExecution:
    def __init__(self, state, object_store, workspace: Path, clock):
        from cpdi_reports.retained import DerivativeReportExecution
        from cpdi_reports.retention import ReportPublication

        self.state, self.workspace = state, Path(workspace)
        self.derivatives = DerivativeReportExecution(state, object_store, workspace, clock)
        self.template = workflow_template()
        self.verifier = WorkflowClaimVerifier(state, self.template)
        self.artifacts = ReportArtifactService(
            object_store,
            self.verifier,
            clock=clock,
            workspace=self.workspace,
            publication=ReportPublication(state),
        )

    def execute(self, request, context, run_context):
        if request.template_code == "case_workflow_redacted_v1":
            return self.derivatives.execute(request, context, run_context)
        if request.template_code != "case_workflow_v1" or request.template_version != 1:
            raise PolicyRejected(
                "Unknown case report producer.", code="CASE_REPORT_TEMPLATE_INVALID"
            )
        with self.state.read(context) as session:
            session.workflows.report_access(str(request.report_id), context)
            work = session.workflows.get(
                request.parameters["case_id"], context, request.parameters["revision"]
            )
        report_input = workflow_report_input(request, work, self.template)
        if not self.verifier.verify(report_input, context).passed:
            raise IntegrityFailure(
                "Case evidence failed verification.", code="CASE_REPORT_EVIDENCE_INVALID"
            )
        html = JinjaReportRenderer().render(report_input, self.template)
        pdf = PdfRenderer().render(
            html, self.workspace / canonical_json_hash(str(request.report_id))
        )
        return self.artifacts.finalize(request, report_input, html, pdf, run_context)


class CaseReportService:
    """Explicit retryable worker invocation; no independent scheduler or fake progress."""

    def __init__(self, state, execution: CaseReportExecution):
        self.state, self.execution = state, execution
        self.gateway = P05ReportStateGateway(state)

    def run(self, report_id: str, context: ReadContext):
        execution_token = str(uuid4())
        mutation = MutationContext(
            trace_id=context.trace_id,
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
            purpose_code="report_generation",
            idempotency_key=execution_token,
        )
        with self.state.write(mutation) as session:
            claimed = session.workflows.claim_report(report_id, execution_token, mutation)
            if not claimed:
                return session.reports.get(report_id, context)
        try:
            return self._run(report_id, context)
        finally:
            with self.state.write(mutation) as session:
                session.workflows.release_report(report_id, execution_token, mutation)

    def _run(self, report_id: str, context: ReadContext):
        with self.state.read(context) as session:
            session.workflows.report_access(report_id, context)
            request = session.reports.get_request(report_id, context)
            current = session.reports.get(report_id, context)
        if current.status in {"ready_for_review", "released", "failed"}:
            return current
        if request.requested_by != context.principal_id:
            raise PolicyRejected(
                "Only the report requester can run this command.", code="REPORT_REQUESTER_REQUIRED"
            )
        run_id = f"case-report-{report_id}"
        # A P21-owned run must finish through its existing callbacks.
        if current.status == "running" and current.dagster_run_id != run_id:
            return current
        self.gateway.mark_running(report_id, run_id, context)
        run = RunContext(
            trace_id=context.trace_id,
            pipeline_run_id=run_id,
            package_id="P18",
            idempotency_key=request.idempotency_key,
            requested_by=request.requested_by,
        )
        try:
            result = self.execution.execute(request, context, run)
        except Exception as error:
            code = (
                error.to_error_detail().code
                if hasattr(error, "to_error_detail")
                else "CASE_REPORT_EXECUTION_FAILED"
            )
            return self.gateway.fail(report_id, code, run_id, context)
        return self.gateway.complete(result, run_id, context)


class WorkflowReportRouter:
    def __init__(self, default, cases):
        self.default, self.cases = default, cases
        self.artifacts = default.artifacts

    def execute(self, request, context, run_context):
        executor = (
            self.cases
            if request.template_code in {"case_workflow_v1", "case_workflow_redacted_v1"}
            else self.default
        )
        return executor.execute(request, context, run_context)
