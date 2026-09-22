"""Append-only feedback over exact retained evidence; no source or mapping mutation."""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING

from cpdi_app_state.sqlite import utc_text
from cpdi_app_state.workflows import WorkflowRepository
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
from cpdi_contracts.feedback import FeedbackPage, FeedbackRevision, SubmitFeedback, TriageFeedback

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT feedback_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE feedback_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO feedback_command")
            db.execute("RELEASE feedback_command")
            raise

    return invoke


class FeedbackRepository:
    """Case readers see feedback; case writers submit and quality reviewers triage."""

    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, action="case:read"):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "product_feedback", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _binding(self, body, context):
        work = WorkflowRepository(self._r).get(body.case_id, context, body.case_revision)
        if work.sha256 != body.case_sha256:
            raise Conflict("Selected case revision differs.", code="FEEDBACK_CASE_MISMATCH")
        evidence = next(
            (item for item in work.evidence if item.evidence_id == body.evidence_id), None
        )
        if evidence is None or evidence.sha256 != body.evidence_sha256:
            raise Conflict("Selected evidence differs.", code="FEEDBACK_EVIDENCE_MISMATCH")

    def get(self, feedback_id, context, revision=None):
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM product_feedback_revision WHERE tenant_id=? AND feedback_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, feedback_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Feedback not found.", code="FEEDBACK_NOT_FOUND")
        self._r._visible_case_row(tenant, row["case_id"])
        try:
            value = FeedbackRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.feedback_id,
                value.revision,
                value.submission.case_id,
                value.status,
                value.updated_by,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["feedback_id"],
                row["revision"],
                row["case_id"],
                row["status"],
                row["actor_id"],
                row["sha256"],
            ):
                raise ValueError("FEEDBACK_ROW_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM product_feedback_revision WHERE tenant_id=? "
                "AND feedback_id=? AND revision=?",
                (tenant, feedback_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior["sha256"] if prior else None) or (
                value.revision > 1 and prior is None
            ):
                raise ValueError("FEEDBACK_CHAIN_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Feedback integrity failed.", code="FEEDBACK_INTEGRITY_INVALID"
            ) from None
        self._binding(value.submission, context)
        return value

    def list(self, case_id, context, *, after="", limit=20):
        tenant = self._scope(context)
        self._r._visible_case_row(tenant, case_id)
        if not 1 <= limit <= 50:
            raise ContractViolation("Feedback page limit invalid.", code="FEEDBACK_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT feedback_id,MAX(revision) AS revision FROM product_feedback_revision "
            "WHERE tenant_id=? AND case_id=? AND feedback_id>? GROUP BY feedback_id "
            "ORDER BY feedback_id LIMIT ?",
            (tenant, case_id, after, limit + 1),
        ).fetchall()
        return FeedbackPage(
            items=[self.get(row["feedback_id"], context, row["revision"]) for row in rows[:limit]],
            next_cursor=rows[limit - 1]["feedback_id"] if len(rows) > limit else None,
        )

    def history(self, feedback_id, context, *, before=None, limit=20):
        tenant = self._scope(context)
        self.get(feedback_id, context)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Feedback page limit invalid.", code="FEEDBACK_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM product_feedback_revision WHERE tenant_id=? AND feedback_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, feedback_id, before, before, limit + 1),
        ).fetchall()
        return FeedbackPage(
            items=[self.get(feedback_id, context, row["revision"]) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def operation(self, key, digest, context):
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM product_feedback_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound(
                "Feedback command not yet committed.", code="FEEDBACK_OPERATION_NOT_FOUND"
            )
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict("Feedback command differs.", code="FEEDBACK_OPERATION_MISMATCH")
        self._scope(context, "case:write" if row["action"] == "submit" else "quality:review")
        return self.get(row["feedback_id"], context, row["revision"])

    def _replay(self, action, body, context):
        digest = canonical_json_hash({"action": action, "body": body.model_dump(mode="json")})
        try:
            return self.operation(context.idempotency_key, digest, context), digest
        except NotFound as error:
            if error.to_error_detail().code != "FEEDBACK_OPERATION_NOT_FOUND":
                raise
            return None, digest

    def _append(self, submission, status, rationale, digest, context, prior=None):
        tenant = self._scope(context, "quality:review" if prior else "case:write")
        self._binding(submission, context)
        raw = dict(
            schema_version="product-feedback/1",
            tenant_id=tenant,
            feedback_id=prior.feedback_id if prior else self._r._guard.new_id("feedback"),
            revision=prior.revision + 1 if prior else 1,
            submission=submission.model_dump(mode="json"),
            status=status,
            rationale=rationale,
            submitted_by=prior.submitted_by if prior else context.principal_id,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
        )
        value = FeedbackRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(value)
        if len(payload.encode()) > 16384:
            raise ContractViolation("Feedback exceeds size limit.", code="FEEDBACK_TOO_LARGE")
        self._r._write().execute(
            "INSERT INTO product_feedback_revision VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                value.feedback_id,
                value.revision,
                submission.case_id,
                status,
                context.principal_id,
                value.sha256,
                payload,
            ),
        )
        action = "triage" if prior else "submit"
        self._r._db.execute(
            "INSERT INTO product_feedback_operation VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                action,
                value.feedback_id,
                value.revision,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="product_feedback." + action,
                action="quality:review" if prior else "case:write",
                resource=ResourceRef(
                    resource_type="case", resource_id=submission.case_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="evidence_bound_product_feedback",
                metadata={
                    "feedback_id": value.feedback_id,
                    "revision": value.revision,
                    "sha256": value.sha256,
                    "case_revision": submission.case_revision,
                },
            ),
            context,
        )
        return value

    @_atomic
    def submit(self, body: SubmitFeedback, context):
        self._scope(context, "case:write")
        replay, digest = self._replay("submit", body, context)
        return replay or self._append(
            body,
            "open",
            "Recibido para revisión; no cambia la evidencia ni la identidad.",
            digest,
            context,
        )

    @_atomic
    def triage(self, feedback_id, body: TriageFeedback, context):
        self._scope(context, "quality:review")
        replay, digest = self._replay("triage:" + feedback_id, body, context)
        if replay:
            return replay
        prior = self.get(feedback_id, context)
        if prior.revision != body.expected_revision:
            raise Conflict("Feedback changed; reopen first.", code="FEEDBACK_VERSION_CONFLICT")
        if prior.status == body.status:
            raise ContractViolation(
                "Choose a different review state.", code="FEEDBACK_STATE_UNCHANGED"
            )
        return self._append(prior.submission, body.status, body.rationale, digest, context, prior)
