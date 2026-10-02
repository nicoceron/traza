"""Interactive screening leases and usage, atomic with the P05 workflow write."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from functools import wraps

from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_app_state.usage import UsageRepository
from cpdi_app_state.workflows import WorkflowRepository
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    IntegrityFailure,
    NotFound,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.screening_usage import ScreeningOperation, screening_request_hash


def _atomic(method):
    @wraps(method)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT screening_command")
        try:
            result = method(self, *args, **kwargs)
            db.execute("RELEASE screening_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO screening_command")
            db.execute("RELEASE screening_command")
            raise

    return invoke


class ScreeningUsageRepository:
    def __init__(self, repository):
        self._r = repository
        self._work = WorkflowRepository(repository)
        self._usage = UsageRepository(repository)

    def _audit(self, case_id, state, context, attempt_id=None):
        self._r.append_audit(
            AuditEventInput(
                event_type="usage.interactive_screening_" + state,
                action="case:write",
                resource=ResourceRef(
                    resource_type="case", resource_id=case_id, tenant_id=context.tenant_id
                ),
                decision="allowed",
                reason_code="interactive_screening",
                metadata={
                    "operation_key_sha256": canonical_json_hash(context.idempotency_key),
                    "attempt_id": attempt_id,
                },
            ),
            context,
        )

    def _row(self, key, digest, context, *, write=False):
        tenant = self._work._scope(context, "case:write" if write else "case:read")
        row = self._r._db.execute(
            "SELECT * FROM screening_execution WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is not None:
            if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
                raise Conflict(
                    "Operation belongs to another request or actor.", code="WORK_OPERATION_CONFLICT"
                )
            pinned = self._work.get(row["case_id"], context, row["expected_revision"])
            if pinned.sha256 != row["work_sha256"]:
                raise IntegrityFailure(
                    "Screening pinned revision changed.", code="SCREENING_RECEIPT_INVALID"
                )
        return row

    def _value(self, row, context):
        usage = None
        if row["attempt_id"] is not None:
            attempt = self._r._db.execute(
                "SELECT * FROM usage_attempt WHERE tenant_id=? AND attempt_id=?",
                (context.tenant_id, row["attempt_id"]),
            ).fetchone()
            if attempt is None:
                raise IntegrityFailure(
                    "Screening usage receipt is missing.", code="SCREENING_RECEIPT_INVALID"
                )
            usage = self._usage._attempt(attempt)
            if (
                usage.logical_key != row["logical_key"]
                or usage.principal_id != row["principal_id"]
                or usage.workflow != "interactive_screening"
                or usage.case_id != row["case_id"]
            ):
                raise IntegrityFailure(
                    "Screening usage binding changed.", code="SCREENING_RECEIPT_INVALID"
                )
        if row["result_revision"] is not None:
            work = self._work.get(row["case_id"], context, row["result_revision"])
            if work.sha256 != row["result_sha256"]:
                raise IntegrityFailure(
                    "Screening result binding changed.", code="SCREENING_RECEIPT_INVALID"
                )
        running = row["state"] == "running"
        return ScreeningOperation(
            operation_key_sha256=row["key_hash"],
            request_sha256=row["request_sha256"],
            case_id=row["case_id"],
            expected_revision=row["expected_revision"],
            state=row["state"],
            lease_expires_at=datetime.fromisoformat(row["lease_until"]) if running else None,
            lease_expired=running
            and datetime.fromisoformat(row["lease_until"]) <= self._r._guard.now(),
            work_revision=row["result_revision"],
            work_sha256=row["result_sha256"],
            usage=usage,
        )

    def operation(self, key, digest, context):
        row = self._row(key, digest, context)
        return self._value(row, context) if row is not None else None

    def _latest_attempt(self, logical_key, context):
        row = self._r._db.execute(
            "SELECT * FROM usage_attempt WHERE tenant_id=? AND logical_key=? "
            "ORDER BY attempt_number DESC LIMIT 1",
            (context.tenant_id, logical_key),
        ).fetchone()
        return self._usage._attempt(row)

    @_atomic
    def begin(self, work, body, source_ids, context):
        digest = screening_request_hash(work.case_id, body)
        prior = self._row(context.idempotency_key, digest, context, write=True)
        if prior is not None:
            return self._value(prior, context), None
        # Admission pins the exact current case, not a work object read before a concurrent edit.
        current = self._work.get(work.case_id, context)
        if current.revision != body.expected_revision or current.sha256 != work.sha256:
            raise Conflict("Workflow changed before admission.", code="VERSION_CONFLICT")
        if (
            not source_ids
            or len(source_ids) != len(set(source_ids))
            or not set(source_ids) <= {"OFAC_SDN", "UN_SECURITY_COUNCIL"}
        ):
            raise ContractViolation(
                "Unsupported screening source scope.", code="WORK_POLICY_SOURCE_SCOPE_INVALID"
            )
        self._r._require("entity:read", "case", work.case_id, context.tenant_id)
        now = self._r._guard.now()
        token, until = self._r._guard.new_id("screening-lease"), now + timedelta(minutes=5)
        key_hash = canonical_json_hash(context.idempotency_key)
        logical_key = "screening:" + key_hash
        refusal = self._usage.admit(
            context,
            workflow="interactive_screening",
            logical_key=logical_key,
            resource_id=work.case_id,
            case_id=work.case_id,
            case_revision=work.revision,
            until=until,
        )
        attempt = self._latest_attempt(logical_key, context) if refusal else None
        self._r._write().execute(
            "INSERT INTO screening_execution VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                context.tenant_id,
                key_hash,
                context.principal_id,
                digest,
                work.case_id,
                work.revision,
                work.sha256,
                json.dumps(source_ids),
                logical_key,
                token,
                utc_text(until),
                "refused" if refusal else "running",
                attempt.attempt_id if attempt else None,
                None,
                None,
            ),
        )
        if not refusal:
            self._audit(work.case_id, "admitted", context)
        return self.operation(context.idempotency_key, digest, context), None if refusal else token

    def _terminal(self, row, outcome, context, *, error_code=None, work=None, evidence=()):
        reservation = self._r._db.execute(
            "SELECT * FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
            (context.tenant_id, row["logical_key"]),
        ).fetchone()
        if (
            reservation is None
            or reservation["principal_id"] != row["principal_id"]
            or reservation["workflow"] != "interactive_screening"
            or reservation["case_id"] != row["case_id"]
            or reservation["case_revision"] != row["expected_revision"]
            or reservation["expires_key"]
            != utc_deadline_key(datetime.fromisoformat(row["lease_until"]))
        ):
            raise IntegrityFailure(
                "Screening reservation binding changed.", code="SCREENING_LEASE_INVALID"
            )
        source_calls = None
        if work is not None:
            source_calls = sum(
                item.payload["check"]["cache_status"] == "fetched" for item in evidence
            )
        attempt = self._usage.record(
            context,
            row["logical_key"],
            workflow="interactive_screening",
            resource_id=row["case_id"],
            case_id=row["case_id"],
            case_revision=work.revision if work else row["expected_revision"],
            outcome=outcome,
            source_calls=source_calls,
            sources=[item.source_identity for item in evidence],
            error_code=error_code,
        )
        self._r._write().execute(
            "UPDATE screening_execution SET state=?,attempt_id=?,result_revision=?,result_sha256=? "
            "WHERE tenant_id=? AND key_hash=? AND state='running' AND lease_token=?",
            (
                outcome,
                attempt.attempt_id,
                work.revision if work else None,
                work.sha256 if work else None,
                context.tenant_id,
                row["key_hash"],
                row["lease_token"],
            ),
        )
        self._audit(row["case_id"], outcome, context, attempt.attempt_id)
        final = self._r._db.execute(
            "SELECT * FROM screening_execution WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, row["key_hash"]),
        ).fetchone()
        return self._value(final, context)

    @_atomic
    def reconcile(self, key, digest, context, *, cancel=False):
        row = self._row(key, digest, context, write=True)
        if row is None:
            raise NotFound("Screening operation not found.", code="SCREENING_OPERATION_NOT_FOUND")
        if row["state"] != "running":
            return self._value(row, context)
        expired = datetime.fromisoformat(row["lease_until"]) <= self._r._guard.now()
        if cancel or expired:
            return self._terminal(
                row,
                "interrupted" if expired else "cancelled",
                context,
                error_code="RUN_LEASE_EXPIRED" if expired else "RUN_CANCELLED",
            )
        return self._value(row, context)

    @_atomic
    def finish(
        self,
        key,
        digest,
        token,
        context,
        *,
        body=None,
        evidence=None,
        error_code=None,
        cancelled=False,
    ):
        row = self._row(key, digest, context, write=True)
        if row is None or row["lease_token"] != token:
            raise Conflict("Screening lease changed.", code="SCREENING_LEASE_CONFLICT")
        if row["state"] != "running":
            return self._value(row, context)
        if datetime.fromisoformat(row["lease_until"]) <= self._r._guard.now():
            return self._terminal(row, "interrupted", context, error_code="RUN_LEASE_EXPIRED")
        if cancelled or error_code:
            return self._terminal(
                row,
                "cancelled" if cancelled else "failed",
                context,
                error_code="RUN_CANCELLED" if cancelled else error_code,
            )
        ids = json.loads(row["source_ids_json"])
        if not evidence or [item.payload["check"]["source_id"] for item in evidence] != ids:
            raise ContractViolation(
                "Screening evidence scope changed.", code="WORK_POLICY_SOURCE_SCOPE_INVALID"
            )
        current = self._work.get(row["case_id"], context)
        if (
            current.sha256 != row["work_sha256"]
            or body.expected_revision != row["expected_revision"]
        ):
            raise Conflict("Workflow changed during screening.", code="VERSION_CONFLICT")
        subjects = [item for item in current.evidence if item.kind == "directory"]
        if len(subjects) != 1 or any(
            item.payload.get("subject_id") != subjects[0].source_identity
            or item.payload.get("subject_name") != subjects[0].payload.get("name")
            or item.source_identity != f"{subjects[0].source_identity}:{source_id}"
            for item, source_id in zip(evidence, ids, strict=True)
        ):
            raise ContractViolation(
                "Screening subject changed.", code="WORK_SCREENING_SCOPE_INVALID"
            )
        work = self._work.capture_screening(row["case_id"], body, evidence, context)
        complete = all(item.complete for item in evidence)
        reused = all(item.payload["check"]["cache_status"] == "reused" for item in evidence)
        outcome = "partial" if not complete else "reused" if reused else "completed"
        return self._terminal(row, outcome, context, work=work, evidence=evidence)
