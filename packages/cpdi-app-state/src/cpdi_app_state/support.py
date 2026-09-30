"""Tenant-private support requests and failure receipts; never a case or source change."""

from __future__ import annotations

import re
from datetime import timedelta
from functools import wraps
from typing import TYPE_CHECKING

from pydantic import BaseModel

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_deadline_key, utc_text
from cpdi_app_state.usage import UsageRepository
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.support import (
    AddSupportInformation,
    CaseBinding,
    FailedOperation,
    FailedOperationPage,
    FeedbackBinding,
    RespondSupportRequest,
    SubmitSupportRequest,
    SupportRequestPage,
    SupportRequestRevision,
    TraceBinding,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

_SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,119}$")
# At most this many server-failure receipts per tenant in any rolling day.
FAILURE_RECEIPTS_PER_DAY = 200


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT support_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE support_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO support_command")
            db.execute("RELEASE support_command")
            raise

    return invoke


class SupportRepository:
    """Members see their own requests and failures; operators triage the workspace."""

    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, action="support:write"):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "support_request", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _operator(self) -> bool:
        permissions = self._r._context_principal().permissions
        return "*" in permissions or "support:triage" in permissions

    # Bindings are resolved server-side against retained records only.
    def _trace_binding(self, tenant, trace_id):
        kinds = []
        if UsageRepository(self._r).trace_recorded(tenant, trace_id):
            kinds.append("usage_attempt")
        if self._r._db.execute(
            "SELECT 1 FROM support_request_failure WHERE tenant_id=? AND trace_id=?",
            (tenant, trace_id),
        ).fetchone():
            kinds.append("request_failure")
        if self._r._db.execute(
            "SELECT 1 FROM audit_audit_event WHERE tenant_scope=? "
            "AND json_extract(payload_json,'$.trace_id')=? LIMIT 1",
            (tenant, trace_id),
        ).fetchone():
            kinds.append("audit_event")
        return TraceBinding(
            trace_id=trace_id,
            status="workspace_record" if kinds else "reported_only",
            record_kinds=kinds,
        )

    def _case_binding(self, tenant, case_id, context):
        from cpdi_app_state.workflows import WorkflowRepository

        self._r._require("case:read", "case", case_id, tenant)
        self._r._visible_case_row(tenant, case_id)
        try:
            work = WorkflowRepository(self._r).get(case_id, context)
        except NotFound:
            return CaseBinding(case_id=case_id, revision=None, sha256=None)
        return CaseBinding(case_id=case_id, revision=work.revision, sha256=work.sha256)

    def _feedback_binding(self, body, context):
        from cpdi_app_state.feedback import FeedbackRepository

        feedback = FeedbackRepository(self._r).get(body.feedback_id, context)
        if feedback.submission.case_id != body.case_id:
            raise Conflict("Feedback belongs to another case.", code="SUPPORT_FEEDBACK_MISMATCH")
        return FeedbackBinding(
            feedback_id=feedback.feedback_id, revision=feedback.revision, sha256=feedback.sha256
        )

    def get(self, request_id, context, revision=None) -> SupportRequestRevision:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM support_request_revision WHERE tenant_id=? AND request_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, request_id, revision, revision),
        ).fetchone()
        if row is None or (row["submitted_by"] != context.principal_id and not self._operator()):
            raise NotFound("Support request not found.", code="SUPPORT_REQUEST_NOT_FOUND")
        try:
            value = SupportRequestRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.request_id,
                value.revision,
                value.status,
                value.submitted_by,
                value.updated_by,
                value.submission.case_id,
                value.submission.trace_id,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["request_id"],
                row["revision"],
                row["status"],
                row["submitted_by"],
                row["actor_id"],
                row["case_id"],
                row["trace_id"],
                row["sha256"],
            ):
                raise ValueError("SUPPORT_ROW_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM support_request_revision WHERE tenant_id=? "
                "AND request_id=? AND revision=?",
                (tenant, request_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior["sha256"] if prior else None):
                raise ValueError("SUPPORT_CHAIN_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Support request integrity failed.", code="SUPPORT_INTEGRITY_INVALID"
            ) from None
        return value

    def list(self, context, *, after="", limit=20) -> SupportRequestPage:
        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Support page limit invalid.", code="SUPPORT_PAGE_INVALID")
        principal = None if self._operator() else context.principal_id
        rows = self._r._db.execute(
            "SELECT request_id,MAX(revision) AS revision FROM support_request_revision "
            "WHERE tenant_id=? AND request_id>? AND (? IS NULL OR submitted_by=?) "
            "GROUP BY request_id ORDER BY request_id LIMIT ?",
            (tenant, after, principal, principal, limit + 1),
        ).fetchall()
        return SupportRequestPage(
            items=[self.get(row["request_id"], context, row["revision"]) for row in rows[:limit]],
            next_cursor=rows[limit - 1]["request_id"] if len(rows) > limit else None,
        )

    def history(self, request_id, context, *, before=None, limit=20) -> SupportRequestPage:
        tenant = self._scope(context)
        self.get(request_id, context)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Support page limit invalid.", code="SUPPORT_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM support_request_revision WHERE tenant_id=? AND request_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, request_id, before, before, limit + 1),
        ).fetchall()
        return SupportRequestPage(
            items=[self.get(request_id, context, row["revision"]) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def operation(self, key, digest, context) -> SupportRequestRevision:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM support_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("Support command not yet committed.", code="SUPPORT_OPERATION_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict("Support command differs.", code="SUPPORT_OPERATION_MISMATCH")
        if row["action"] == "respond":
            self._scope(context, "support:triage")
        return self.get(row["request_id"], context, row["revision"])

    def _replay(self, action, body, context):
        digest = canonical_json_hash({"action": action, "body": body.model_dump(mode="json")})
        try:
            return self.operation(context.idempotency_key, digest, context), digest
        except NotFound as error:
            if error.to_error_detail().code != "SUPPORT_OPERATION_NOT_FOUND":
                raise
            return None, digest

    def _append(self, tenant, action, digest, context, *, prior=None, **fields):
        raw = dict(
            schema_version="support-request/1",
            request_id=prior.request_id if prior else self._r._guard.new_id("support"),
            tenant_id=tenant,
            revision=prior.revision + 1 if prior else 1,
            submitted_by=prior.submitted_by if prior else context.principal_id,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
            **{
                name: item.model_dump(mode="json") if isinstance(item, BaseModel) else item
                for name, item in fields.items()
            },
        )
        value = SupportRequestRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(value)
        if len(payload.encode()) > 32768:
            raise ContractViolation("Support request exceeds size limit.", code="SUPPORT_TOO_LARGE")
        self._r._write().execute(
            "INSERT INTO support_request_revision VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                value.request_id,
                value.revision,
                value.status,
                value.submitted_by,
                context.principal_id,
                value.submission.case_id,
                value.submission.trace_id,
                value.sha256,
                payload,
            ),
        )
        self._r._db.execute(
            "INSERT INTO support_operation VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                action,
                value.request_id,
                value.revision,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="support_request." + action,
                action="support:triage" if action == "respond" else "support:write",
                resource=ResourceRef(
                    resource_type="support_request", resource_id=value.request_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="customer_support_request",
                metadata={
                    "revision": value.revision,
                    "status": value.status,
                    "sha256": value.sha256,
                },
            ),
            context,
        )
        return value

    @_atomic
    def submit(self, body: SubmitSupportRequest, context) -> SupportRequestRevision:
        tenant = self._scope(context)
        replay, digest = self._replay("submit", body, context)
        if replay:
            return replay
        return self._append(
            tenant,
            "submit",
            digest,
            context,
            submission=body.model_dump(mode="json"),
            trace_binding=self._trace_binding(tenant, body.trace_id) if body.trace_id else None,
            case_binding=self._case_binding(tenant, body.case_id, context)
            if body.case_id
            else None,
            feedback_binding=self._feedback_binding(body, context) if body.feedback_id else None,
            status="open",
            entry={
                "kind": "submission",
                "author_id": context.principal_id,
                "message": body.description,
            },
        )

    def _continue(self, request_id, body, context):
        prior = self.get(request_id, context)
        if prior.revision != body.expected_revision:
            raise Conflict("Support request changed; reopen it.", code="SUPPORT_VERSION_CONFLICT")
        return prior

    @_atomic
    def respond(self, request_id, body: RespondSupportRequest, context) -> SupportRequestRevision:
        tenant = self._scope(context, "support:triage")
        replay, digest = self._replay("respond:" + request_id, body, context)
        if replay:
            return replay
        prior = self._continue(request_id, body, context)
        return self._append(
            tenant,
            "respond",
            digest,
            context,
            prior=prior,
            submission=prior.submission.model_dump(mode="json"),
            trace_binding=prior.trace_binding,
            case_binding=prior.case_binding,
            feedback_binding=prior.feedback_binding,
            status=body.status,
            entry={
                "kind": "operator_response",
                "author_id": context.principal_id,
                "message": body.message,
            },
        )

    @_atomic
    def inform(self, request_id, body: AddSupportInformation, context) -> SupportRequestRevision:
        tenant = self._scope(context)
        replay, digest = self._replay("inform:" + request_id, body, context)
        if replay:
            return replay
        prior = self._continue(request_id, body, context)
        if prior.submitted_by != context.principal_id:
            raise Forbidden("Only the requester adds information.", code="SUPPORT_REQUESTER_ONLY")
        if prior.status == "closed":
            raise ContractViolation(
                "A closed request cannot be continued; submit a new one.",
                code="SUPPORT_REQUEST_CLOSED",
            )
        return self._append(
            tenant,
            "inform",
            digest,
            context,
            prior=prior,
            submission=prior.submission.model_dump(mode="json"),
            trace_binding=prior.trace_binding,
            case_binding=prior.case_binding,
            feedback_binding=prior.feedback_binding,
            status="open" if prior.status in {"waiting_on_customer", "resolved"} else prior.status,
            entry={
                "kind": "requester_information",
                "author_id": context.principal_id,
                "message": body.message,
            },
        )

    # Failure receipts
    def record_failure(self, context, *, method, route, status_code, error_code) -> bool:
        """Retain one bounded server-failure receipt for an authenticated tenant request."""

        tenant = self._r._tenant_context(context)
        self._r._context_principal()
        now = self._r._guard.now()
        recent = self._r._db.execute(
            "SELECT COUNT(*) FROM support_request_failure WHERE tenant_id=? AND occurred_key>?",
            (tenant, utc_deadline_key(now - timedelta(days=1))),
        ).fetchone()[0]
        if recent >= FAILURE_RECEIPTS_PER_DAY:
            return False
        inserted = (
            self._r._write()
            .execute(
                "INSERT OR IGNORE INTO support_request_failure VALUES(?,?,?,?,?,?,?,?)",
                (
                    tenant,
                    context.trace_id,
                    context.principal_id,
                    method,
                    route,
                    status_code,
                    error_code if _SAFE_CODE.fullmatch(error_code) else "REQUEST_FAILED",
                    utc_deadline_key(now),
                ),
            )
            .rowcount
        )
        return bool(inserted)

    def failures(self, context, *, cursor=None, limit=20) -> FailedOperationPage:
        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Support page limit invalid.", code="SUPPORT_PAGE_INVALID")
        principal = None if self._operator() else context.principal_id
        position = cursor_decode(cursor, f"support-failures:{tenant}:{principal or '*'}")
        before = tuple(position) if position and len(position) == 3 else ("￿",) * 3
        requests = self._r._db.execute(
            "SELECT * FROM support_request_failure WHERE tenant_id=? "
            "AND (? IS NULL OR principal_id=?) AND (occurred_key,'request',trace_id)<(?,?,?) "
            "ORDER BY occurred_key DESC, trace_id DESC LIMIT ?",
            (tenant, principal, principal, *before, limit + 1),
        ).fetchall()
        merged = [
            (
                (row["occurred_key"], "request", row["trace_id"]),
                FailedOperation(
                    source="request",
                    trace_id=row["trace_id"],
                    occurred_at=row["occurred_key"],
                    operation=f"{row['method']} {row['route']}",
                    status_code=row["status_code"],
                    outcome=None,
                    error_code=row["error_code"],
                    case_id=None,
                    principal_id=row["principal_id"],
                ),
            )
            for row in requests
        ]
        attempts = UsageRepository(self._r).unsuccessful(
            tenant, principal, before=before, limit=limit + 1
        )
        merged.extend(
            (
                (key, "run_attempt", identity),
                FailedOperation(
                    source="run_attempt",
                    trace_id=attempt.trace_id,
                    occurred_at=attempt.occurred_at,
                    operation=attempt.workflow,
                    status_code=None,
                    outcome=attempt.outcome,
                    error_code=attempt.error_code,
                    case_id=attempt.case_id,
                    principal_id=attempt.principal_id,
                ),
            )
            for key, identity, attempt in attempts
        )
        # Both sources are ordered by the same (time, source, id) key, descending.
        merged.sort(key=lambda item: item[0], reverse=True)
        page = merged[:limit]
        return FailedOperationPage(
            items=[item for _, item in page],
            next_cursor=cursor_encode(
                f"support-failures:{tenant}:{principal or '*'}", list(page[-1][0])
            )
            if len(merged) > limit
            else None,
        )
