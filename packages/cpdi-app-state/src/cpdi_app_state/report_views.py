"""P05 ownership of immutable derivative lineage and exact report/work bindings."""

from cpdi_app_state.sqlite import utc_text
from cpdi_app_state.workflows import WorkflowRepository, _atomic
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    IntegrityFailure,
    NotFound,
    ReportRequest,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.report_views import (
    ReportDerivative,
    derivative_request_hash,
    redaction_policy_hash,
)


class ReportViewRepository:
    def __init__(self, repository):
        self._r = repository
        self._workflows = WorkflowRepository(repository)

    def source(self, case_id, report_id, version, context):
        """Current authorization, exact retained version, no case-head substitution."""
        tenant = self._r._tenant_context(context)
        state = self._r.get_report(report_id, context)
        row = self._r._db.execute(
            "SELECT revision FROM work_report WHERE tenant_id=? AND case_id=? AND report_id=?",
            (tenant, case_id, report_id),
        ).fetchone()
        if row is None:
            raise NotFound("Report is outside this case.", code="REPORT_VIEW_NOT_FOUND")
        work = self._workflows.get(case_id, context, row["revision"])
        if state.version != version:
            raise Conflict("Report version changed.", code="REPORT_VIEW_VERSION_CONFLICT")
        if state.status not in {"ready_for_review", "released"} or state.result is None:
            raise ContractViolation("A retained report is required.", code="REPORT_VIEW_NOT_READY")
        request = self._r.get_report_request(report_id, context)
        if (
            request.parameters.get("case_id") != case_id
            or request.parameters.get("revision") != work.revision
            or request.parameters.get("sha256") != work.sha256
            or request.template_code != state.template_code
            or request.template_version != state.template_version
        ):
            raise IntegrityFailure(
                "Report work binding changed.", code="REPORT_VIEW_BINDING_INVALID"
            )
        return state, request, work

    def get(self, report_id, context):
        tenant = self._r._tenant_context(context)
        self._r.get_report(report_id, context)
        row = self._r._db.execute(
            "SELECT * FROM report_derivative WHERE tenant_id=? AND report_id=?",
            (tenant, report_id),
        ).fetchone()
        if row is None:
            raise NotFound("Derivative not found.", code="REPORT_DERIVATIVE_NOT_FOUND")
        return self._record(row)

    def _record(self, row):
        try:
            value = ReportDerivative.model_validate_json(row["payload_json"])
            if (
                value.report_id,
                value.parent.tenant_id,
                value.parent.case_id,
                value.parent.case_revision,
                value.parent.report_id,
                value.created_by,
                value.operation_key_sha256,
                value.request_sha256,
                value.sha256,
            ) != (
                row["report_id"],
                row["tenant_id"],
                row["case_id"],
                row["case_revision"],
                row["parent_report_id"],
                row["principal_id"],
                row["operation_key_sha256"],
                row["request_sha256"],
                row["payload_sha256"],
            ):
                raise ValueError("DERIVATIVE_ROW_MISMATCH")
            return value
        except (ValueError, TypeError) as error:
            raise IntegrityFailure(
                "Derivative lineage is invalid.", code="REPORT_DERIVATIVE_INTEGRITY"
            ) from error

    def operation(self, key, digest, context, *, missing_ok=False):
        tenant = self._r._tenant_context(context)
        self._r._require("report:create", "report_collection", tenant, tenant)
        row = self._r._db.execute(
            "SELECT * FROM report_derivative WHERE tenant_id=? AND operation_key_sha256=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            if missing_ok:
                return None
            raise NotFound("Operation not found.", code="REPORT_DERIVATIVE_OPERATION_NOT_FOUND")
        value = self._record(row)
        if value.created_by != context.principal_id or value.request_sha256 != digest:
            raise Conflict(
                "Operation belongs to a different command.",
                code="REPORT_DERIVATIVE_OPERATION_CONFLICT",
            )
        return self.get(value.report_id, context)

    @_atomic
    def create(self, case_id, parent_id, body, preview, context):
        tenant = self._workflows._scope(context, "report:create")
        digest = derivative_request_hash(case_id, parent_id, body)
        retained = self.operation(context.idempotency_key, digest, context, missing_ok=True)
        if retained:
            return retained
        state, _, work = self.source(case_id, parent_id, body.parent_version, context)
        if (
            preview.parent.tenant_id != tenant
            or preview.parent.case_id != case_id
            or preview.parent.report_id != parent_id
            or preview.parent.report_version != state.version
            or preview.parent.input_sha256 != state.result.input_hash.hex_digest
            or preview.parent.input_sha256 != body.parent_input_sha256
            or preview.parent.work_sha256 != work.sha256
            or preview.parent.case_revision != work.revision
            or preview.sha256 != body.preview_sha256
            or [field.field_id for field in preview.fields] != body.field_ids
            or preview.policy_sha256 != redaction_policy_hash(body.field_ids)
        ):
            raise Conflict(
                "The redaction preview changed.", code="REPORT_REDACTION_PREVIEW_CHANGED"
            )
        # Derivatives cannot silently form chains with a different disclosure scope.
        if state.template_code != "case_workflow_v1" or state.template_version != 1:
            raise ContractViolation(
                "This report template cannot be redacted.", code="REPORT_REDACTION_UNSUPPORTED"
            )
        report_id = (
            "report_"
            + canonical_json_hash(
                [tenant, context.principal_id, context.idempotency_key, "redacted"]
            )[0:32]
        )
        raw = {
            "schema_version": "report-derivative/1",
            "report_id": report_id,
            "parent": preview.parent.model_dump(mode="json"),
            "field_ids": body.field_ids,
            "policy_sha256": preview.policy_sha256,
            "preview_sha256": preview.sha256,
            "created_by": context.principal_id,
            "created_at": utc_text(self._r._guard.now()),
            "operation_key_sha256": canonical_json_hash(context.idempotency_key),
            "request_sha256": digest,
        }
        value = ReportDerivative.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        request = ReportRequest(
            report_id=report_id,
            template_code="case_workflow_redacted_v1",
            template_version=1,
            tenant_id=tenant,
            requested_by=context.principal_id,
            parameters={
                "case_id": case_id,
                "revision": work.revision,
                "sha256": work.sha256,
                "derivative_sha256": value.sha256,
            },
            idempotency_key=context.idempotency_key,
        )
        self._r.create_report(request, context)
        db = self._r._write()
        db.execute(
            "INSERT INTO work_report VALUES(?,?,?,?,?)",
            (tenant, case_id, work.revision, report_id, utc_text(value.created_at)),
        )
        db.execute(
            "INSERT INTO report_derivative VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                report_id,
                parent_id,
                case_id,
                work.revision,
                context.principal_id,
                value.operation_key_sha256,
                digest,
                canonical_json_dumps(value),
                value.sha256,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="report.derivative_requested",
                action="report:create",
                resource=ResourceRef(resource_type="case", resource_id=case_id, tenant_id=tenant),
                decision="allowed",
                reason_code="explicit_selected_fields",
                metadata={
                    "report_id": report_id,
                    "parent_report_id": parent_id,
                    "parent_input_sha256": body.parent_input_sha256,
                    "policy_sha256": value.policy_sha256,
                },
            ),
            context,
        )
        return value
