"""Verified retained inputs, stable field catalog and deterministic redacted derivatives."""

import hashlib
import json
from pathlib import Path

from cpdi_contracts import (
    ClaimVerificationResult,
    Conflict,
    ContractViolation,
    EvidenceRef,
    HashRef,
    IntegrityFailure,
    ReportClaim,
    ReportInput,
    canonical_json_hash,
)
from cpdi_contracts.report_views import (
    RedactionPreview,
    ReportField,
    RetainedReportBinding,
    RetainedReportView,
    SelectReportFields,
    derivative_request_hash,
    redaction_policy_hash,
)
from cpdi_reports.models import ReportTemplateDefinition
from cpdi_reports.renderer import JinjaReportRenderer, PdfRenderer
from cpdi_reports.service import ReportArtifactService
from cpdi_reports.templates import ReportTemplateRegistry

MAX_INPUT_BYTES = 1_000_000
REDACTED_TEMPLATE = "case_workflow_redacted_v1"
EXTRACT_LIMITS = [
    "Extracto de campos seleccionados: omite parte del informe original y no lo sustituye.",
    "No permite deducir ausencia de riesgo, aprobación ni inexistencia de campos omitidos.",
    "Los campos conservan el corte y origen del informe original; no se consultan fuentes nuevas.",
    "Seleccionar un campo o grupo incluye su contenido completo, "
    "también nombres o notas que contenga. No es anonimización automática.",
    "Las copias descargadas no pueden retirarse después de revocar un enlace.",
    "Una declaración revisada conserva su origen. La integridad del archivo no acredita "
    "la autenticidad del emisor ni la actualidad de una fuente.",
    "Las verificaciones no solicitadas, fallidas o sin evidencia siguen pendientes. "
    "Las observaciones de directorio no prueban capacidad comercial.",
    "Las cifras publicadas conservan el alcance y denominador de cada fuente; "
    "no representan demanda ni ventas universales.",
]
SCOPE_LABELS = {
    "question": "Pregunta",
    "jurisdiction": "Jurisdicción",
    "relationship": "Relación",
    "activity": "Actividad",
    "geography": "Geografía y base",
    "as_of": "Fecha del alcance",
    "offering_kind": "Tipo de oferta",
    "specification": "Especificación",
    "policy_name": "Política declarada",
    "policy_version": "Versión de política declarada",
    "commercial_context": "Contexto comercial declarado",
}


def _hashed(model, payload):
    raw = model.model_construct(**payload, sha256="").model_dump(mode="json", exclude={"sha256"})
    return model.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def _field(identity, label, value, context="Campo conservado del informe original."):
    return ReportField(field_id=identity, label=label, value=value, context=context)


def report_fields(value):
    """One versioned structural adapter; unknown shapes fail instead of guessing paths."""
    if value.template_code != "case_workflow_v1" or value.template_version != 1:
        raise ContractViolation(
            "Unsupported retained report template.", code="REPORT_VIEW_UNSUPPORTED"
        )
    try:
        first, second = value.sections[0], value.sections[1]
        if (
            first["title"] != "Alcance y decisión del cliente"
            or second["title"] != "Verificaciones e información pendiente"
        ):
            raise ValueError("REPORT_SECTION_LAYOUT_CHANGED")
        scope, decision, owner = (item["record"] for item in first["entries"])
        checks, tasks = (item["record"] for item in second["entries"])
        if (
            not isinstance(scope, dict)
            or set(scope) - set(SCOPE_LABELS)
            or set(owner) != {"owner", "note"}
        ):
            raise ValueError("REPORT_FIELD_LAYOUT_CHANGED")
        fields = [_field(f"scope.{key}", SCOPE_LABELS[key], item) for key, item in scope.items()]
        fields.extend(
            [
                _field(
                    "decision",
                    "Decisión, razón y condiciones",
                    decision,
                    "Grupo completo: resultado, razones, condiciones "
                    "y vencimiento se conservan juntos.",
                ),
                _field("owner", "Responsable", owner["owner"]),
                _field("note", "Notas privadas", owner["note"]),
                _field(
                    "checks",
                    "Verificaciones registradas",
                    checks,
                    "Grupo completo con alcance, procedencia, resultado y revisión; "
                    "no constituye clearance.",
                ),
                _field("tasks", "Tareas y recibos", tasks),
            ]
        )
        observed = None
        for section in value.sections[2:]:
            if section["title"] in {"Calificación comercial", "Comparación de proveedores"}:
                identity = (
                    "qualification" if section["title"] == "Calificación comercial" else "shortlist"
                )
                if len(section["entries"]) != 1:
                    raise ValueError("REPORT_GROUP_LAYOUT_CHANGED")
                fields.append(
                    _field(
                        identity,
                        section["title"],
                        section["entries"][0]["record"],
                        "Grupo completo: incluye bases, condiciones, límites "
                        "y registros privados de sus valores.",
                    )
                )
            elif section["title"] == "Hipótesis de renovación sin confirmar":
                if len(section["entries"]) != 1:
                    raise ValueError("REPORT_GROUP_LAYOUT_CHANGED")
                fields.append(
                    _field(
                        "renewal_reviews",
                        section["title"],
                        section["entries"][0]["record"],
                        "Grupo completo: prueba fuente, regla y horizonte del usuario, autor, "
                        "razón y límites. Hipótesis histórica sin confirmar, "
                        "no licitación abierta.",
                    )
                )
            elif section["title"] == "Evaluaciones comerciales con referencias":
                if len(section["entries"]) != 1:
                    raise ValueError("REPORT_GROUP_LAYOUT_CHANGED")
                fields.append(
                    _field(
                        "commercial_assessments",
                        section["title"],
                        section["entries"][0]["record"],
                        "Grupo completo: evaluación humana histórica, alcance, fechas, autor y "
                        "referencias inseparables; no autentica documentos ni aprueba capacidad. "
                        "Revisar disponibilidad y vigencia actuales en el caso.",
                    )
                )
            elif section["title"] == "Relaciones privadas declaradas":
                if len(section["entries"]) != 1:
                    raise ValueError("REPORT_GROUP_LAYOUT_CHANGED")
                fields.append(
                    _field(
                        "relationship_assertions",
                        section["title"],
                        section["entries"][0]["record"],
                        "Grupo completo: dirección, tipos, fechas declaradas, revisión humana, "
                        "autores y referencias inseparables. No prueba identidad ni propiedad; "
                        "los valores documentales no se copian. Consultar el caso vigente.",
                    )
                )
            elif section["title"] == "Observaciones retenidas de las fuentes":
                if observed is not None:
                    raise ValueError("REPORT_EVIDENCE_DUPLICATE")
                observed = section["entries"]
        if observed is None:
            raise ValueError("REPORT_EVIDENCE_MISSING")
        for entry in observed:
            record = entry["record"]
            if (
                not isinstance(record, dict)
                or not isinstance(record.get("payload"), dict)
                or canonical_json_hash(record["payload"]) != record.get("sha256")
            ):
                raise ValueError("REPORT_EVIDENCE_HASH_INVALID")
            fields.append(
                _field(
                    f"evidence:{record['evidence_id']}",
                    str(entry["label"])[:300],
                    record,
                    "Registro completo, incluido su payload, procedencia, versión, fecha, "
                    "integridad y límites; puede contener información privada.",
                )
            )
        if len(fields) > 100 or len({field.field_id for field in fields}) != len(fields):
            raise ValueError("REPORT_FIELD_BOUND")
        return sorted(fields, key=lambda item: item.field_id)
    except (KeyError, TypeError, ValueError, IndexError) as error:
        raise IntegrityFailure(
            "Retained report structure is unsupported or invalid.",
            code="REPORT_VIEW_STRUCTURE_INVALID",
        ) from error


class RetainedReportService:
    def __init__(self, state, object_store):
        self.state, self.store = state, object_store

    def _read(self, case_id, report_id, version, context):
        with self.state.read(context) as session:
            before, request, work = session.report_views.source(
                case_id, report_id, version, context
            )
        matches = [item for item in before.result.artifacts if item.kind == "input_json"]
        if len(matches) != 1:
            raise IntegrityFailure(
                "One retained input is required.", code="REPORT_INPUT_ARTIFACT_INVALID"
            )
        artifact = matches[0]
        if (
            artifact.object.size_bytes > MAX_INPUT_BYTES
            or artifact.artifact_hash != artifact.object.sha256
            or artifact.artifact_hash != before.result.input_hash
        ):
            raise IntegrityFailure(
                "Input size or hashes disagree.", code="REPORT_INPUT_ARTIFACT_INVALID"
            )
        with self.store.open_reader(artifact.object) as reader:
            contents = reader.read(MAX_INPUT_BYTES + 1)
        if (
            len(contents) != artifact.object.size_bytes
            or len(contents) > MAX_INPUT_BYTES
            or hashlib.sha256(contents).hexdigest() != before.result.input_hash.hex_digest
        ):
            raise IntegrityFailure(
                "Retained input verification failed.", code="REPORT_INPUT_ARTIFACT_INVALID"
            )
        try:
            value = ReportInput.model_validate_json(contents)
            if (
                str(value.report_id) != report_id
                or value.template_code != request.template_code
                or value.template_version != request.template_version
                or value.generated_for.get("case_id") != case_id
                or value.generated_for.get("revision") != work.revision
                or value.generated_for.get("sha256") != work.sha256
                or value.generated_at != work.updated_at
            ):
                raise ValueError("REPORT_INPUT_BINDING_MISMATCH")
        except (ValueError, TypeError) as error:
            raise IntegrityFailure(
                "Retained input binding is invalid.", code="REPORT_VIEW_BINDING_INVALID"
            ) from error
        # Object reads happen outside SQLite; recheck current access and version afterward.
        with self.state.read(context) as session:
            after, reopened_request, reopened_work = session.report_views.source(
                case_id, report_id, version, context
            )
        if before != after or request != reopened_request or reopened_work.sha256 != work.sha256:
            raise Conflict("Report changed during retrieval.", code="REPORT_VIEW_VERSION_CONFLICT")
        binding = RetainedReportBinding(
            tenant_id=work.tenant_id,
            case_id=case_id,
            case_revision=work.revision,
            work_sha256=work.sha256,
            report_id=report_id,
            report_version=version,
            input_sha256=before.result.input_hash.hex_digest,
            template_code=value.template_code,
            template_version=value.template_version,
            template_sha256=value.template_hash.hex_digest,
            cutoff=value.generated_at,
        )
        return value, binding

    def view(self, case_id, report_id, version, context):
        value, binding = self._read(case_id, report_id, version, context)
        parent_id = None
        if value.template_code == REDACTED_TEMPLATE:
            with self.state.read(context) as session:
                derivative = session.report_views.get(report_id, context)
            if value.generated_for.get("derivative_sha256") != derivative.sha256:
                raise IntegrityFailure(
                    "Derivative input binding changed.", code="REPORT_DERIVATIVE_INTEGRITY"
                )
            fields = [
                ReportField.model_validate(entry["record"])
                for section in value.sections
                for entry in section["entries"]
            ]
            if [field.field_id for field in fields] != derivative.field_ids:
                raise IntegrityFailure(
                    "Derivative field selection changed.", code="REPORT_DERIVATIVE_INTEGRITY"
                )
            parent_id = derivative.parent.report_id
        else:
            fields = report_fields(value)
        return _hashed(
            RetainedReportView,
            {
                "schema_version": "retained-report-view/1",
                "binding": binding,
                "title": str(value.generated_for.get("title", "Informe conservado")),
                "author": value.author,
                "reviewer": value.reviewer,
                "caveats": value.caveats,
                "fields": fields,
                "derivative": parent_id is not None,
                "parent_report_id": parent_id,
            },
        )

    def preview(self, case_id, report_id, body, context):
        value, binding = self._read(case_id, report_id, body.parent_version, context)
        if binding.input_sha256 != body.parent_input_sha256:
            raise Conflict("Original input changed.", code="REPORT_REDACTION_PREVIEW_CHANGED")
        fields = {item.field_id: item for item in report_fields(value)}
        if not set(body.field_ids) <= set(fields):
            raise ContractViolation(
                "Select only fields from this retained input.",
                code="REPORT_REDACTION_FIELD_INVALID",
            )
        return _hashed(
            RedactionPreview,
            {
                "schema_version": "report-redaction-preview/1",
                "parent": binding,
                "fields": [fields[key] for key in body.field_ids],
                "omitted_fields": len(fields) - len(body.field_ids),
                "policy_sha256": redaction_policy_hash(body.field_ids),
                "mandatory_caveats": list(EXTRACT_LIMITS),
            },
        )

    def create(self, case_id, report_id, body, context):
        digest = derivative_request_hash(case_id, report_id, body)
        with self.state.read(context) as session:
            prior = session.report_views.operation(
                context.idempotency_key, digest, context, missing_ok=True
            )
        if prior:
            return prior
        preview = self.preview(case_id, report_id, body, context)
        if preview.sha256 != body.preview_sha256:
            raise Conflict("Confirm the current preview.", code="REPORT_REDACTION_PREVIEW_CHANGED")
        with self.state.write(context) as session:
            return session.report_views.create(case_id, report_id, body, preview, context)


def redacted_template():
    for parent in Path(__file__).resolve().parents:
        root = parent / "templates/reports"
        html, css = root / "case-workflow-redacted-v1.html", root / "case-workflow-v1.css"
        if html.is_file() and css.is_file():
            return ReportTemplateRegistry(
                [
                    ReportTemplateDefinition(
                        template_code=REDACTED_TEMPLATE,
                        template_version=1,
                        input_schema_version="1.0",
                        locale="es-CO",
                        template_path=html,
                        template_sha256="319ac953620f2c7aff5108620391d6533b386491b62a20c5194bbacb51407b7f",
                        stylesheet_path=css,
                        stylesheet_sha256="976fbba804879846d16f35e8fa5a9c1cfd81d4133384331662220baae5134686",
                        parameters=(),
                        queries=(),
                    )
                ]
            ).get(REDACTED_TEMPLATE, 1)
    raise ContractViolation(
        "Redacted template unavailable.", code="REPORT_REDACTION_TEMPLATE_MISSING"
    )


def derivative_input(request, receipt, preview, template):
    parent = receipt.parent
    expected = {
        "case_id": parent.case_id,
        "revision": parent.case_revision,
        "sha256": parent.work_sha256,
        "derivative_sha256": receipt.sha256,
    }
    if (
        request.parameters != expected
        or str(request.report_id) != receipt.report_id
        or request.requested_by != receipt.created_by
        or request.tenant_id != parent.tenant_id
        or preview.sha256 != receipt.preview_sha256
    ):
        raise IntegrityFailure(
            "Derivative request binding changed.", code="REPORT_DERIVATIVE_INTEGRITY"
        )
    return ReportInput(
        report_id=receipt.report_id,
        template_code=REDACTED_TEMPLATE,
        template_version=1,
        template_hash=HashRef(hex_digest=template.composite_hash),
        generated_for={
            **expected,
            "title": "Extracto de campos seleccionados",
            "parent_report_id": parent.report_id,
            "parent_input_sha256": parent.input_sha256,
            "policy_sha256": receipt.policy_sha256,
            "omitted_fields": preview.omitted_fields,
        },
        claims=[
            ReportClaim(
                claim_id="retained-selected-fields",
                claim_type="source_fact",
                text="Los campos seleccionados reproducen el contenido estructurado del informe "
                "original verificado; no acreditan la autenticidad ni actualidad de una fuente.",
                evidence=[
                    EvidenceRef(
                        evidence_id=f"work-{parent.work_sha256}",
                        evidence_type="source_manifest",
                        object_id=f"{parent.case_id}:{parent.case_revision}",
                        label="Registro privado versionado",
                        access_class="TENANT_PRIVATE",
                        source_revision_id=None,
                        as_of=parent.cutoff,
                    )
                ],
                query_execution_id=None,
                verified=True,
                verification_codes=["VERIFIED"],
            )
        ],
        sections=[
            {
                "title": "Campos expresamente incluidos",
                "classification": "selected_private_case_fields",
                "entries": [
                    {
                        "label": field.label,
                        "text": field.context
                        + "\n"
                        + json.dumps(field.value, ensure_ascii=False, indent=2),
                        "record": field.model_dump(mode="json"),
                    }
                    for field in preview.fields
                ],
            }
        ],
        caveats=preview.mandatory_caveats,
        source_revision_ids=[],
        author="CPDI · extracto con selección explícita",
        reviewer=None,
        generated_at=parent.cutoff,
    )


class DerivativeVerifier:
    def __init__(self, service, template):
        self.service, self.template = service, template

    def expected(self, report_id, context):
        with self.service.state.read(context) as session:
            receipt = session.report_views.get(report_id, context)
            request = session.reports.get_request(report_id, context)
        parent = receipt.parent
        body = SelectReportFields(
            parent_version=parent.report_version,
            parent_input_sha256=parent.input_sha256,
            field_ids=receipt.field_ids,
        )
        preview = self.service.preview(parent.case_id, parent.report_id, body, context)
        return derivative_input(request, receipt, preview, self.template)

    def verify(self, value, context):
        expected = self.expected(str(value.report_id), context)
        if value != expected:
            raise IntegrityFailure(
                "Derivative differs from the retained selection.",
                code="REPORT_REDACTION_CONTENT_MISMATCH",
            )
        return ClaimVerificationResult(
            report_id=value.report_id,
            passed=True,
            verified_claim_ids=[claim.claim_id for claim in value.claims],
            failures=[],
            evidence_hash=HashRef(
                hex_digest=canonical_json_hash(
                    {"report_id": value.report_id, "binding": value.generated_for}
                )
            ),
        )


class DerivativeReportExecution:
    def __init__(self, state, object_store, workspace, clock):
        from cpdi_reports.retention import ReportPublication

        self.template = redacted_template()
        self.verifier = DerivativeVerifier(
            RetainedReportService(state, object_store), self.template
        )
        self.artifacts = ReportArtifactService(
            object_store,
            self.verifier,
            clock=clock,
            workspace=workspace,
            publication=ReportPublication(state),
        )
        self.workspace = Path(workspace)

    def execute(self, request, context, run_context):
        if request.template_code != REDACTED_TEMPLATE or request.template_version != 1:
            raise ContractViolation(
                "Unsupported derivative template.", code="REPORT_REDACTION_UNSUPPORTED"
            )
        value = self.verifier.expected(str(request.report_id), context)
        html = JinjaReportRenderer().render(value, self.template)
        pdf = PdfRenderer().render(
            html, self.workspace / canonical_json_hash(str(request.report_id))
        )
        result = self.artifacts.finalize(request, value, html, pdf, run_context)
        # P03 I/O is outside the state transaction. Reauthorize the requester and
        # recheck the exact parent version before publishing a completed result.
        if self.verifier.expected(str(request.report_id), context) != value:
            raise IntegrityFailure("Derivative changed during rendering.")
        return result
