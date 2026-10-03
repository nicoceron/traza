"""Trusted, bounded expiry of lapsed approvals as ordinary immutable workflow revisions."""

from __future__ import annotations

from datetime import UTC
from typing import TYPE_CHECKING

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    IntegrityFailure,
    NotFound,
    ResourceRef,
    Unauthorized,
    canonical_json_hash,
)
from cpdi_contracts.decision_expiry import (
    DecisionExpiryReceipt,
    DecisionExpiryTicket,
    expired_content,
    expiry_operation_key,
    expiry_task_id,
)
from cpdi_contracts.workflows import decision_lapsed

if TYPE_CHECKING:
    from cpdi_app_state.workflows import WorkflowRepository

CURSOR = "decision-expiry:v1"
# Configuration, authorization and integrity failures stop the run; a case-specific
# refusal (inactive owner, task limit, size bound) is recorded and the pass continues.
_FATAL = (IntegrityFailure, Forbidden, Unauthorized, DependencyUnavailable)


class DecisionExpiries:
    def __init__(self, workflows: WorkflowRepository) -> None:
        self._w = workflows
        self._r = workflows._r

    def _internal(self, context, tenant: str | None = None) -> None:
        self._r._context_matches(context)
        if (
            self._r._context_principal().principal_type != "internal_service"
            or context.tenant_id != tenant
        ):
            raise Forbidden(
                "Only the internal service expires lapsed decisions.",
                code="DECISION_EXPIRY_INTERNAL_REQUIRED",
            )
        self._r._require("internal:decision_expiry", "work_decision", "expiry", tenant)

    def due(self, context, *, limit: int = 100, cursor: str | None = None):
        """Lapsed approvals on current heads, in a stable cross-tenant order."""
        self._internal(context)
        if not 1 <= limit <= 100:
            raise ContractViolation("Expiry batch must contain between one and 100 cases.")
        position = cursor_decode(cursor, CURSOR) or ["", ""]
        if len(position) != 2:
            raise ContractViolation("Invalid expiry cursor.", code="CURSOR_INVALID")
        now = self._r._guard.now()
        # Projections are written in the revision transaction; each ticket is verified
        # again against the retained revision before anything is recorded.
        rows = self._r._db.execute(
            "SELECT p.tenant_id,p.case_id,p.revision,p.work_sha256,p.decision_expires_on "
            "FROM review_queue_projection p "
            "WHERE p.review_state IN ('approved','conditionally_approved') "
            "AND p.decision_expires_on IS NOT NULL AND p.decision_expires_on<=? "
            "AND (p.tenant_id>? OR (p.tenant_id=? AND p.case_id>?)) "
            "AND p.revision=(SELECT MAX(w.revision) FROM work_revision w "
            "WHERE w.tenant_id=p.tenant_id AND w.case_id=p.case_id) "
            "AND EXISTS(SELECT 1 FROM identity_tenant t WHERE t.tenant_id=p.tenant_id "
            "AND t.status='active') "
            "AND NOT EXISTS(SELECT 1 FROM cases_active_quarantine q WHERE "
            "q.tenant_id=p.tenant_id AND q.case_id=p.case_id) "
            "AND NOT EXISTS(SELECT 1 FROM lifecycle_case l WHERE l.tenant_id=p.tenant_id "
            "AND l.case_id=p.case_id AND (l.access='restricted' OR "
            "cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(?))) "
            "ORDER BY p.tenant_id,p.case_id LIMIT ?",
            (
                now.astimezone(UTC).date().isoformat(),
                position[0],
                position[0],
                position[1],
                utc_text(now),
                limit,
            ),
        ).fetchall()
        from cpdi_app_state.review_queue import ReviewQueueRepository

        tickets = [
            DecisionExpiryTicket(
                tenant_id=row["tenant_id"],
                case_id=row["case_id"],
                revision=row["revision"],
                work_sha256=row["work_sha256"],
                expires_on=row["decision_expires_on"],
            )
            for row in rows
        ]
        next_cursor = (
            cursor_encode(CURSOR, [rows[-1]["tenant_id"], rows[-1]["case_id"]])
            if len(rows) == limit
            else None
        )
        # An unindexed head cannot be seen here; report it rather than claim completeness.
        return tickets, next_cursor, ReviewQueueRepository(self._r)._pending()

    def expire(self, ticket: DecisionExpiryTicket, context) -> DecisionExpiryReceipt:
        self._internal(context, ticket.tenant_id)
        key = expiry_operation_key(ticket)
        if context.idempotency_key != key:
            raise Forbidden("Expiry operation key differs.", code="DECISION_EXPIRY_KEY_INVALID")
        request_hash = canonical_json_hash(
            {"action": f"decision-expiry:{ticket.case_id}", "body": ticket.model_dump(mode="json")}
        )
        replay = self._replay(ticket, key, request_hash, context)
        if replay is not None:
            return replay
        try:
            prior = self._w._load(ticket.tenant_id, ticket.case_id)
        except NotFound:
            return DecisionExpiryReceipt(ticket=ticket, outcome="superseded")
        today = self._r._guard.now().astimezone(UTC).date()
        if (
            (prior.revision, prior.sha256) != (ticket.revision, ticket.work_sha256)
            or not decision_lapsed(prior.content.decision, today)
            or prior.content.decision.expires_on != ticket.expires_on
        ):
            # A newer revision or decision now governs; nothing is rewritten.
            return DecisionExpiryReceipt(ticket=ticket, outcome="superseded")
        if len(prior.content.tasks) >= 100:
            return self._blocked(ticket, "WORK_TASK_LIMIT", context)
        try:
            work = self._w._append_expiry(
                prior, expired_content(prior, ticket, today), request_hash, context
            )
        except ContractViolation as error:
            if isinstance(error, _FATAL):
                raise
            return self._blocked(ticket, error.to_error_detail().code, context)
        self._r.append_audit(
            AuditEventInput(
                event_type="case.decision.expired",
                action="internal:decision_expiry",
                resource=ResourceRef(
                    resource_type="case", resource_id=ticket.case_id, tenant_id=ticket.tenant_id
                ),
                decision="allowed",
                reason_code="approval_validity_lapsed",
                metadata={
                    "expired_revision": prior.revision,
                    "expired_sha256": prior.sha256,
                    "disposition": prior.content.decision.disposition,
                    "decision_by": prior.decision_by,
                    "expires_on": ticket.expires_on.isoformat(),
                    "revision": work.revision,
                    "sha256": work.sha256,
                    "task_id": expiry_task_id(ticket),
                    "task_owner": work.content.owner,
                },
            ),
            context,
        )
        return self._receipt(ticket, work)

    def _receipt(self, ticket, work) -> DecisionExpiryReceipt:
        return DecisionExpiryReceipt(
            ticket=ticket,
            outcome="expired",
            expired_revision=work.revision,
            expired_sha256=work.sha256,
            task_id=expiry_task_id(ticket),
        )

    def _replay(self, ticket, key, request_hash, context) -> DecisionExpiryReceipt | None:
        row = self._r._db.execute(
            "SELECT * FROM work_operation WHERE tenant_id=? AND key_hash=?",
            (ticket.tenant_id, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            return None
        if (row["principal_id"], row["request_hash"], row["case_id"], row["revision"]) != (
            context.principal_id,
            request_hash,
            ticket.case_id,
            ticket.revision + 1,
        ):
            raise Conflict(
                "Operation key has a different request or actor.", code="WORK_OPERATION_CONFLICT"
            )
        work = self._w._load(ticket.tenant_id, ticket.case_id, row["revision"])
        if work.previous_sha256 != ticket.work_sha256:
            raise IntegrityFailure(
                "Retained expiry receipt failed verification.", code="WORK_INTEGRITY_INVALID"
            )
        return self._receipt(ticket, work)

    def _blocked(self, ticket, code: str, context) -> DecisionExpiryReceipt:
        """Durably record each distinct refusal of an exact revision once; never retry noise."""
        recorded = self._r._db.execute(
            "SELECT 1 FROM audit_audit_event WHERE tenant_scope=? AND resource_type='case' "
            "AND resource_id=? "
            "AND json_extract(payload_json,'$.event.event_type')='case.decision.expiry_blocked' "
            "AND json_extract(payload_json,'$.event.metadata.revision')=? "
            "AND json_extract(payload_json,'$.event.metadata.code')=? LIMIT 1",
            (ticket.tenant_id, ticket.case_id, ticket.revision, code),
        ).fetchone()
        if recorded is None:
            self._r.append_audit(
                AuditEventInput(
                    event_type="case.decision.expiry_blocked",
                    action="internal:decision_expiry",
                    resource=ResourceRef(
                        resource_type="case", resource_id=ticket.case_id, tenant_id=ticket.tenant_id
                    ),
                    decision="denied",
                    reason_code="decision_expiry_blocked",
                    metadata={
                        "revision": ticket.revision,
                        "sha256": ticket.work_sha256,
                        "expires_on": ticket.expires_on.isoformat(),
                        "code": code,
                    },
                ),
                context,
            )
        return DecisionExpiryReceipt(ticket=ticket, outcome="blocked", error_code=code)
