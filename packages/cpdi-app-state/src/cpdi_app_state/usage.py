"""Exactly-once unit metering, pre-run budget admission and credential quotas in P05.

Run hooks execute inside the repeated-work transaction that claims or completes an
item, so admission, reservation and the attempt receipt commit atomically with it.
"""

from __future__ import annotations

import re
from functools import wraps
from typing import TYPE_CHECKING

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_deadline_key, utc_text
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
from cpdi_contracts.usage import (
    SetUsageBudget,
    UsageAdmission,
    UsageAttempt,
    UsageAttemptPage,
    UsageBreakdown,
    UsageBudgetPage,
    UsageBudgetRevision,
    UsageBudgetStatus,
    UsageRefusal,
    UsageSummary,
    budget_identifier,
    usage_period,
    usage_period_bounds,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

_SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,119}$")
_PERIOD = re.compile(r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$")
_UNSUCCESSFUL = ("failed", "partial", "cancelled", "interrupted", "refused")
_BREAKDOWN = (
    "COUNT(*) AS attempts, COALESCE(SUM(units),0) AS units, "
    "COALESCE(SUM(outcome<>'refused'),0) AS started, "
    "COUNT(DISTINCT CASE WHEN outcome<>'refused' THEN logical_key END) AS logical, "
    "COALESCE(SUM(outcome='completed'),0) AS completed, "
    "COALESCE(SUM(outcome='partial'),0) AS partial, "
    "COALESCE(SUM(outcome='failed'),0) AS failed, "
    "COALESCE(SUM(outcome='cancelled'),0) AS cancelled, "
    "COALESCE(SUM(outcome='interrupted'),0) AS interrupted, "
    "COALESCE(SUM(outcome='reused'),0) AS reused, "
    "COALESCE(SUM(outcome='refused'),0) AS refused, "
    "COALESCE(SUM(json_extract(payload_json,'$.source_calls')),0) AS known_calls, "
    "COALESCE(SUM(json_extract(payload_json,'$.source_calls') IS NULL),0) AS unknown_calls"
)


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT usage_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE usage_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO usage_command")
            db.execute("RELEASE usage_command")
            raise

    return invoke


def refresh_outcome(result) -> str:
    """Only a complete accepted refresh that made its own calls completes a unit."""

    if not all(item.accepted and item.complete for item in result.collections):
        return "partial"
    return "reused" if result.shared_reuse else "completed"


def _period(value, now):
    if value is None:
        return usage_period(now)
    if not isinstance(value, str) or not _PERIOD.fullmatch(value):
        raise ContractViolation("Usage period must be YYYY-MM.", code="USAGE_PERIOD_INVALID")
    return value


def _breakdown(row, *, calls=True) -> UsageBreakdown:
    return UsageBreakdown(
        key=row["key"],
        attempts=row["attempts"],
        units=row["units"],
        retries=row["started"] - row["logical"],
        completed=row["completed"],
        partial=row["partial"],
        failed=row["failed"],
        cancelled=row["cancelled"],
        interrupted=row["interrupted"],
        reused=row["reused"],
        refused=row["refused"],
        known_source_calls=row["known_calls"] if calls else None,
        unknown_source_call_attempts=row["unknown_calls"] if calls else None,
    )


class UsageRepository:
    """Readers see measured units; administrators set budgets; runs are admitted first."""

    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, action="usage:read"):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "usage", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    # Attribution is derived from the authenticated principal, never from input.
    def _attribution(self, context):
        credential = (
            context.principal_id
            if self._r._db.execute(
                "SELECT 1 FROM identity_service_account WHERE api_client_id=? AND tenant_id=?",
                (context.principal_id, context.tenant_id),
            ).fetchone()
            else None
        )
        # Only P05's scheduler dispatch creates this purpose and key namespace.
        scheduled = context.purpose_code == "scheduled_watch" and str(
            getattr(context, "idempotency_key", "")
        ).startswith("scheduled:dispatch_")
        return ("scheduler" if scheduled else "service_account" if credential else "member"), (
            credential
        )

    # Budgets
    def _budget_value(self, row) -> UsageBudgetRevision:
        try:
            value = UsageBudgetRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.budget_id,
                value.revision,
                value.scope,
                value.credential_id,
                value.metric,
                value.limit,
                value.updated_by,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["budget_id"],
                row["revision"],
                row["scope"],
                row["credential_id"],
                row["metric"],
                row["limit_value"],
                row["actor_id"],
                row["sha256"],
            ):
                raise ValueError("USAGE_BUDGET_ROW_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM usage_budget_revision WHERE tenant_id=? AND budget_id=? "
                "AND revision=?",
                (value.tenant_id, value.budget_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior["sha256"] if prior else None):
                raise ValueError("USAGE_BUDGET_CHAIN_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Usage budget integrity failed.", code="USAGE_BUDGET_INTEGRITY_INVALID"
            ) from None
        return value

    def _current_budgets(self, tenant) -> list[UsageBudgetRevision]:
        rows = self._r._db.execute(
            "SELECT b.* FROM usage_budget_revision b WHERE b.tenant_id=? AND b.revision="
            "(SELECT MAX(r.revision) FROM usage_budget_revision r WHERE r.tenant_id=b.tenant_id "
            "AND r.budget_id=b.budget_id) ORDER BY b.budget_id",
            (tenant,),
        ).fetchall()
        return [self._budget_value(row) for row in rows]

    def _measure(self, tenant, budget, period, now, exclude=""):
        live = utc_deadline_key(now)
        if budget.scope == "workspace":
            used = self._r._db.execute(
                "SELECT COALESCE(SUM(units),0) AS units, SUM(outcome<>'refused') AS started "
                "FROM usage_attempt WHERE tenant_id=? AND period=?",
                (tenant, period),
            ).fetchone()
            reserved = self._r._db.execute(
                "SELECT COUNT(*) FROM usage_reservation WHERE tenant_id=? AND expires_key>? "
                "AND logical_key<>?",
                (tenant, live, exclude),
            ).fetchone()[0]
        else:
            used = self._r._db.execute(
                "SELECT COALESCE(SUM(units),0) AS units, SUM(outcome<>'refused') AS started "
                "FROM usage_attempt WHERE tenant_id=? AND period=? AND credential_id=?",
                (tenant, period, budget.credential_id),
            ).fetchone()
            reserved = self._r._db.execute(
                "SELECT COUNT(*) FROM usage_reservation WHERE tenant_id=? AND expires_key>? "
                "AND credential_id=? AND logical_key<>?",
                (tenant, live, budget.credential_id, exclude),
            ).fetchone()[0]
        consumed = used["units"] if budget.metric == "billable_units" else used["started"] or 0
        return consumed, reserved

    def _status(self, tenant, budget, period, now, exclude="") -> UsageBudgetStatus:
        consumed, reserved = self._measure(tenant, budget, period, now, exclude)
        remaining = None if budget.limit is None else max(0, budget.limit - consumed - reserved)
        return UsageBudgetStatus(
            budget=budget,
            period=period,
            consumed=consumed,
            reserved=reserved,
            remaining=remaining,
            state="no_limit"
            if budget.limit is None
            else "exhausted"
            if remaining == 0
            else "within_budget",
        )

    def _applicable(self, tenant, credential, now, exclude=""):
        period = usage_period(now)
        return [
            self._status(tenant, budget, period, now, exclude)
            for budget in self._current_budgets(tenant)
            if budget.scope == "workspace" or budget.credential_id == credential
        ]

    @staticmethod
    def _refusal(statuses, required):
        for status in statuses:
            budget = status.budget
            if budget.limit is not None and (
                status.consumed + status.reserved + required > budget.limit
            ):
                return UsageRefusal(
                    budget_id=budget.budget_id,
                    scope=budget.scope,
                    credential_id=budget.credential_id,
                    metric=budget.metric,
                    period=status.period,
                    limit=budget.limit,
                    consumed=status.consumed,
                    reserved=status.reserved,
                    required=required,
                )
        return None

    # Attempt receipts
    def _append(self, tenant, now, **fields) -> UsageAttempt:
        prior = self._r._db.execute(
            "SELECT MAX(attempt_number) AS number, MAX(units) AS billed FROM usage_attempt "
            "WHERE tenant_id=? AND logical_key=?",
            (tenant, fields["logical_key"]),
        ).fetchone()
        billed = bool(prior["billed"])
        refusal = fields.pop("refusal", None)
        number = (prior["number"] or 0) + 1
        raw = dict(
            schema_version="usage-attempt/1",
            # Derived from the unique (tenant, logical unit, attempt) key it identifies.
            attempt_id="attempt-"
            + canonical_json_hash([tenant, fields["logical_key"], number])[:40],
            tenant_id=tenant,
            attempt_number=number,
            units=int(fields["outcome"] == "completed" and not billed),
            already_billed=fields["outcome"] == "completed" and billed,
            refusal=refusal.model_dump(mode="json") if refusal else None,
            period=usage_period(now),
            occurred_at=utc_text(now),
            **{**fields, "sources": sorted(set(fields["sources"]))},
        )
        try:
            value = UsageAttempt.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        except ValueError:
            raise IntegrityFailure(
                "Usage attempt violates its accounting contract.", code="USAGE_ATTEMPT_INVALID"
            ) from None
        self._r._write().execute(
            "INSERT INTO usage_attempt VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                value.attempt_id,
                value.logical_key,
                value.attempt_number,
                value.workflow,
                value.outcome,
                value.units,
                value.principal_id,
                value.credential_id,
                value.initiator,
                value.period,
                utc_deadline_key(now),
                value.trace_id,
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        return value

    def _abandon(self, tenant, row, outcome, error_code, now):
        self._r._write().execute(
            "DELETE FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
            (tenant, row["logical_key"]),
        )
        return self._append(
            tenant,
            now,
            logical_key=row["logical_key"],
            workflow=row["workflow"],
            resource_id=row["resource_id"],
            case_id=row["case_id"],
            case_revision=row["case_revision"],
            outcome=outcome,
            source_calls=None,
            sources=[],
            principal_id=row["principal_id"],
            initiator=row["initiator"],
            credential_id=row["credential_id"],
            trace_id=row["trace_id"],
            error_code=error_code,
        )

    def admit(self, context, *, workflow, logical_key, resource_id, case_id, case_revision, until):
        """Reserve one unit and one attempt, or durably record a reasoned refusal."""

        tenant = context.tenant_id
        now = self._r._guard.now()
        prior = self._r._db.execute(
            "SELECT * FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
            (tenant, logical_key),
        ).fetchone()
        if prior is not None:
            if prior["expires_key"] > utc_deadline_key(now):
                raise Conflict("This unit is already running.", code="USAGE_RESERVATION_ACTIVE")
            self._abandon(tenant, prior, "interrupted", "RUN_LEASE_EXPIRED", now)
        initiator, credential = self._attribution(context)
        refusal = self._refusal(self._applicable(tenant, credential, now, logical_key), 1)
        if refusal is not None:
            attempt = self._append(
                tenant,
                now,
                logical_key=logical_key,
                workflow=workflow,
                resource_id=resource_id,
                case_id=case_id,
                case_revision=case_revision,
                outcome="refused",
                source_calls=0,
                sources=[],
                principal_id=context.principal_id,
                initiator=initiator,
                credential_id=credential,
                trace_id=context.trace_id,
                error_code=refusal.code,
                refusal=refusal,
            )
            self._r.append_audit(
                AuditEventInput(
                    event_type="usage.run_refused",
                    action="case:write",
                    resource=ResourceRef(
                        resource_type="usage_budget",
                        resource_id=refusal.budget_id,
                        tenant_id=tenant,
                    ),
                    decision="denied",
                    reason_code="usage_budget_exhausted",
                    metadata={"attempt_id": attempt.attempt_id, "logical_key": logical_key},
                ),
                context,
            )
            return refusal
        self._r._write().execute(
            "INSERT INTO usage_reservation VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                logical_key,
                workflow,
                resource_id,
                case_id,
                case_revision,
                context.principal_id,
                credential,
                initiator,
                context.trace_id,
                utc_deadline_key(now),
                utc_deadline_key(until),
            ),
        )
        return None

    def record(
        self,
        context,
        logical_key,
        *,
        workflow,
        resource_id,
        case_id,
        case_revision,
        outcome,
        source_calls,
        sources,
        error_code=None,
    ):
        """Write the receipt of an attempt; billing is derived, never supplied.

        An attempt admitted before metering existed still gets an honest receipt,
        attributed to the principal that completes it.
        """

        tenant = context.tenant_id
        row = self._r._db.execute(
            "SELECT * FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
            (tenant, logical_key),
        ).fetchone()
        if row is None:
            initiator, credential = self._attribution(context)
            principal, trace = context.principal_id, context.trace_id
        else:
            self._r._write().execute(
                "DELETE FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
                (tenant, logical_key),
            )
            initiator, credential = row["initiator"], row["credential_id"]
            principal, trace = row["principal_id"], row["trace_id"]
        return self._append(
            tenant,
            self._r._guard.now(),
            logical_key=logical_key,
            workflow=workflow,
            resource_id=resource_id,
            case_id=case_id,
            case_revision=case_revision,
            outcome=outcome,
            source_calls=source_calls,
            sources=list(sources),
            principal_id=principal,
            initiator=initiator,
            credential_id=credential,
            trace_id=trace,
            error_code=error_code
            if error_code is None or _SAFE_CODE.fullmatch(error_code)
            else "RUN_FAILED",
        )

    def release(self, context, logical_key, outcome="cancelled"):
        """Close an admitted attempt that will not report; calls made stay unknown."""

        row = self._r._db.execute(
            "SELECT * FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
            (context.tenant_id, logical_key),
        ).fetchone()
        if row is None:
            return None
        now = self._r._guard.now()
        live = row["expires_key"] > utc_deadline_key(now)
        return self._abandon(
            context.tenant_id,
            row,
            outcome if live else "interrupted",
            "RUN_CANCELLED" if live else "RUN_LEASE_EXPIRED",
            now,
        )

    # Reads
    def attempts(self, context, *, period=None, outcome="all", cursor=None, limit=50):
        tenant = self._scope(context)
        period = _period(period, self._r._guard.now())
        if outcome not in {"all", "unsuccessful", *_UNSUCCESSFUL, "completed", "reused"}:
            raise ContractViolation("Usage outcome filter invalid.", code="USAGE_FILTER_INVALID")
        if not 1 <= limit <= 100:
            raise ContractViolation("Usage page limit invalid.", code="USAGE_PAGE_INVALID")
        position = cursor_decode(cursor, f"usage-attempts:{tenant}:{period}:{outcome}")
        key, identity = position if position and len(position) == 2 else ("￿", "￿")
        rows = self._r._db.execute(
            "SELECT * FROM usage_attempt WHERE tenant_id=? AND period=? "
            "AND (?='all' OR (?='unsuccessful' AND outcome IN "
            "('failed','partial','cancelled','interrupted','refused')) OR outcome=?) "
            "AND (occurred_key<? OR (occurred_key=? AND attempt_id<?)) "
            "ORDER BY occurred_key DESC, attempt_id DESC LIMIT ?",
            (tenant, period, outcome, outcome, outcome, key, key, identity, limit + 1),
        ).fetchall()
        items = [self._attempt(row) for row in rows[:limit]]
        return UsageAttemptPage(
            items=items,
            next_cursor=cursor_encode(
                f"usage-attempts:{tenant}:{period}:{outcome}",
                [rows[limit - 1]["occurred_key"], rows[limit - 1]["attempt_id"]],
            )
            if len(rows) > limit
            else None,
        )

    def _attempt(self, row) -> UsageAttempt:
        try:
            value = UsageAttempt.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.attempt_id,
                value.logical_key,
                value.attempt_number,
                value.outcome,
                value.units,
                value.credential_id,
                value.trace_id,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["attempt_id"],
                row["logical_key"],
                row["attempt_number"],
                row["outcome"],
                row["units"],
                row["credential_id"],
                row["trace_id"],
                row["sha256"],
            ):
                raise ValueError("USAGE_ATTEMPT_ROW_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Usage receipt integrity failed.", code="USAGE_ATTEMPT_INTEGRITY_INVALID"
            ) from None
        return value

    def unsuccessful(self, tenant, principal_id, *, before, limit):
        """Unsuccessful attempts for support, ordered by (time, source, id) descending.

        ``principal_id`` None means the whole tenant; ``before`` is that ordering key.
        """

        rows = self._r._db.execute(
            "SELECT * FROM usage_attempt WHERE tenant_id=? AND outcome IN "
            "('failed','partial','cancelled','interrupted','refused') "
            "AND (? IS NULL OR principal_id=?) "
            "AND (occurred_key,'run_attempt',attempt_id)<(?,?,?) "
            "ORDER BY occurred_key DESC, attempt_id DESC LIMIT ?",
            (tenant, principal_id, principal_id, *before, limit),
        ).fetchall()
        return [(row["occurred_key"], row["attempt_id"], self._attempt(row)) for row in rows]

    def trace_recorded(self, tenant, trace_id) -> bool:
        return (
            self._r._db.execute(
                "SELECT 1 FROM usage_attempt WHERE tenant_id=? AND trace_id=? LIMIT 1",
                (tenant, trace_id),
            ).fetchone()
            is not None
        )

    def summary(self, context, period=None) -> UsageSummary:
        tenant = self._scope(context)
        now = self._r._guard.now()
        period = _period(period, now)
        starts_at, ends_at = usage_period_bounds(period)
        base = "FROM usage_attempt WHERE tenant_id=? AND period=?"
        totals = self._r._db.execute(
            f"SELECT 'total' AS key, {_BREAKDOWN} {base}",
            (tenant, period),
        ).fetchone()
        workflows = self._r._db.execute(
            f"SELECT workflow AS key, {_BREAKDOWN} {base} GROUP BY workflow ORDER BY workflow",
            (tenant, period),
        ).fetchall()
        initiators = self._r._db.execute(
            f"SELECT initiator||':'||COALESCE(credential_id,principal_id) AS key, {_BREAKDOWN} "
            f"{base} GROUP BY key ORDER BY units DESC, attempts DESC, key LIMIT 201",
            (tenant, period),
        ).fetchall()
        sources = self._r._db.execute(
            f"SELECT s.value AS key, {_BREAKDOWN.replace('payload_json', 'a.payload_json')} "  # noqa: S608
            "FROM usage_attempt a, json_each(a.payload_json,'$.sources') s "
            "WHERE a.tenant_id=? AND a.period=? GROUP BY s.value ORDER BY s.value LIMIT 200",
            (tenant, period),
        ).fetchall()
        expired = self._r._db.execute(
            "SELECT COUNT(*) FROM usage_reservation WHERE tenant_id=? AND expires_key<=?",
            (tenant, utc_deadline_key(now)),
        ).fetchone()[0]
        return UsageSummary(
            tenant_id=tenant,
            period=period,
            starts_at=starts_at,
            ends_at=ends_at,
            generated_at=now,
            totals=_breakdown(totals),
            by_workflow=[_breakdown(row) for row in workflows],
            by_source=[_breakdown(row, calls=False) for row in sources],
            by_initiator=[_breakdown(row) for row in initiators[:200]],
            by_initiator_truncated=len(initiators) > 200,
            budgets=[
                self._status(tenant, budget, period, now)
                for budget in self._current_budgets(tenant)
            ],
            expired_reservations=expired,
        )

    def admission(self, context, units) -> UsageAdmission:
        tenant = self._r._tenant_context(context)
        self._r._require("case:write", "usage", tenant, tenant)
        if not 1 <= units <= 100:
            raise ContractViolation("Admission preview is bounded.", code="USAGE_PREVIEW_INVALID")
        now = self._r._guard.now()
        _initiator, credential = self._attribution(context)
        statuses = self._applicable(tenant, credential, now)
        refusal = self._refusal(statuses, units)
        return UsageAdmission(
            period=usage_period(now),
            units=units,
            admitted=refusal is None,
            refusal=refusal,
            budgets=statuses[:10],
        )

    def budget(self, budget_id, context, revision=None) -> UsageBudgetRevision:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM usage_budget_revision WHERE tenant_id=? AND budget_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, budget_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Usage budget not found.", code="USAGE_BUDGET_NOT_FOUND")
        return self._budget_value(row)

    def budgets(self, context, *, after="", limit=50) -> UsageBudgetPage:
        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Usage page limit invalid.", code="USAGE_PAGE_INVALID")
        items = [item for item in self._current_budgets(tenant) if item.budget_id > after]
        return UsageBudgetPage(
            items=items[:limit],
            next_cursor=items[limit - 1].budget_id if len(items) > limit else None,
        )

    def budget_history(self, budget_id, context, *, before=None, limit=20) -> UsageBudgetPage:
        tenant = self._scope(context)
        self.budget(budget_id, context)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Usage page limit invalid.", code="USAGE_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT * FROM usage_budget_revision WHERE tenant_id=? AND budget_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, budget_id, before, before, limit + 1),
        ).fetchall()
        return UsageBudgetPage(
            items=[self._budget_value(row) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def operation(self, key, digest, context) -> UsageBudgetRevision:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM usage_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("Usage command not yet committed.", code="USAGE_OPERATION_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict("Usage command differs.", code="USAGE_OPERATION_MISMATCH")
        self._scope(context, "usage:manage")
        return self.budget(row["budget_id"], context, row["revision"])

    @_atomic
    def set_budget(self, body: SetUsageBudget, context) -> UsageBudgetRevision:
        tenant = self._scope(context, "usage:manage")
        digest = canonical_json_hash({"action": "set_budget", "body": body.model_dump(mode="json")})
        try:
            return self.operation(context.idempotency_key, digest, context)
        except NotFound as error:
            if error.to_error_detail().code != "USAGE_OPERATION_NOT_FOUND":
                raise
        budget_id = budget_identifier(body.scope, body.metric, body.credential_id)
        try:
            prior = self.budget(budget_id, context)
        except NotFound:
            prior = None
        if body.expected_revision != (prior.revision if prior else None):
            raise Conflict("Budget changed; reload first.", code="USAGE_BUDGET_VERSION_CONFLICT")
        if (prior.limit if prior else None) == body.limit:
            raise ContractViolation("Choose a different limit.", code="USAGE_BUDGET_UNCHANGED")
        if body.credential_id is not None and (
            self._r._db.execute(
                "SELECT 1 FROM identity_service_account WHERE api_client_id=? AND tenant_id=?",
                (body.credential_id, tenant),
            ).fetchone()
            is None
        ):
            raise ContractViolation(
                "Quotas apply only to this workspace's service accounts.",
                code="USAGE_CREDENTIAL_UNKNOWN",
            )
        raw = dict(
            schema_version="usage-budget/1",
            budget_id=budget_id,
            tenant_id=tenant,
            revision=prior.revision + 1 if prior else 1,
            scope=body.scope,
            credential_id=body.credential_id,
            metric=body.metric,
            period="calendar_month",
            limit=body.limit,
            reason=body.reason,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
        )
        value = UsageBudgetRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO usage_budget_revision VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                budget_id,
                value.revision,
                value.scope,
                value.credential_id,
                value.metric,
                value.limit,
                context.principal_id,
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        self._r._db.execute(
            "INSERT INTO usage_operation VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                "set_budget",
                budget_id,
                value.revision,
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="usage_budget.set",
                action="usage:manage",
                resource=ResourceRef(
                    resource_type="usage_budget", resource_id=budget_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="workspace_usage_budget",
                metadata={
                    "revision": value.revision,
                    "limit": value.limit,
                    "sha256": value.sha256,
                },
            ),
            context,
        )
        return value
