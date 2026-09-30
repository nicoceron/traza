"""Durable bounded investigations: immutable plans, leased steps and retained observations.

P05 is the only writer. An approved plan version is immutable and hash-chained.
Executors (a user's API session or the P21 scheduler through signed callbacks)
claim exactly one step under a lease, perform the source read outside SQLite
and complete it idempotently; an expired lease is reclaimed without redoing
completed steps. Observations are append-only, hashed and bound to their run.
"""

from __future__ import annotations

import json
from datetime import timedelta
from functools import wraps
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.investigations import (
    LEASE_SECONDS,
    MAX_ATTEMPTS,
    MAX_RUN_OBSERVATIONS,
    TERMINAL_STEPS,
    ApproveInvestigation,
    AttachedEvidence,
    AttachEvidence,
    AttachmentPage,
    AttachmentReceipt,
    CaseAttachment,
    Investigation,
    InvestigationListItem,
    InvestigationOperation,
    InvestigationPage,
    InvestigationRun,
    InvestigationTicket,
    InvestigationTicketPage,
    InvestigationTicketReceipt,
    Observation,
    ObservationPage,
    PlanContext,
    PlanVersion,
    RevisePlan,
    RunBudget,
    RunCommand,
    RunEvent,
    RunSummary,
    RunUsage,
    StartRun,
    StepClaim,
    StepLimits,
    StepOutcome,
    StepProgress,
    build_summary,
    observation_id,
    plan_investigation,
    run_state,
    seal_observation,
)
from cpdi_contracts.workflows import WorkDecision, WorkEvidence

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

ACTIVE_RUNS = ("queued", "running")


def atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT investigation_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE investigation_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO investigation_command")
            db.execute("RELEASE investigation_command")
            raise

    return invoke


def _integrity(code: str) -> IntegrityFailure:
    return IntegrityFailure("Stored investigation failed verification.", code=code)


class InvestigationRepository:
    """Readers inspect runs; runners plan, start, cancel, resume and execute steps."""

    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    # Authorization and receipts -------------------------------------------------
    def _scope(self, context, action="investigation:read"):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "investigation", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        if not self._r._db.execute(
            "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'", (tenant,)
        ).fetchone():
            raise NotFound("Investigation not found.", code="INVESTIGATION_NOT_FOUND")
        return tenant

    def _internal(self, context):
        self._r._context_matches(context)
        if (
            context.tenant_id is not None
            or self._r._context_principal().principal_type != "internal_service"
        ):
            raise Forbidden(
                "Only the internal executor can poll investigations.",
                code="INVESTIGATION_EXECUTOR_REQUIRED",
            )
        self._r._require("internal:investigation_executor", "investigation_executor", "due", None)

    def _audit(self, tenant, identity, event, action, context, metadata=None):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action=action,
                resource=ResourceRef(
                    resource_type="investigation", resource_id=identity, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="durable_investigation",
                metadata=metadata or {},
            ),
            context,
        )

    def _replay(self, action, body, context):
        digest = canonical_json_hash({"action": action, "body": body.model_dump(mode="json")})
        row = self._r._db.execute(
            "SELECT * FROM investigation_operation WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, canonical_json_hash(context.idempotency_key)),
        ).fetchone()
        if row is None:
            return None, digest
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict(
                "Idempotency key belongs to a different investigation command.",
                code="INVESTIGATION_OPERATION_CONFLICT",
            )
        return InvestigationOperation.model_validate_json(row["result_json"]), digest

    def _remember(self, action, digest, result: InvestigationOperation, context):
        payload = canonical_json_dumps(result)
        if len(payload.encode()) > 1_048_576:
            raise ContractViolation("Receipt exceeds bound.", code="INVESTIGATION_RECEIPT_BOUND")
        self._r._write().execute(
            "INSERT INTO investigation_operation VALUES(?,?,?,?,?,?)",
            (
                context.tenant_id,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                action,
                payload,
            ),
        )
        return result

    def operation(self, key, request_sha256, context) -> InvestigationOperation:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM investigation_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound(
                "Investigation command not yet committed.",
                code="INVESTIGATION_OPERATION_NOT_FOUND",
            )
        if row["principal_id"] != context.principal_id or row["request_sha256"] != request_sha256:
            raise Conflict(
                "Investigation command differs.", code="INVESTIGATION_OPERATION_MISMATCH"
            )
        result = InvestigationOperation.model_validate_json(row["result_json"])
        identity = (
            result.investigation.investigation_id
            if result.investigation
            else result.run.investigation_id
            if result.run
            else None
        )
        if identity:
            self._investigation_row(tenant, identity)
        if result.attachment:
            self._run_row(tenant, result.attachment.run_id)
        return result

    # Plans ----------------------------------------------------------------------
    def _investigation_row(self, tenant, investigation_id):
        row = self._r._db.execute(
            "SELECT * FROM investigation WHERE tenant_id=? AND investigation_id=?",
            (tenant, investigation_id),
        ).fetchone()
        if row is None:
            raise NotFound("Investigation not found.", code="INVESTIGATION_NOT_FOUND")
        return row

    def plan(self, investigation_id, context, version=None) -> PlanVersion:
        tenant = self._scope(context)
        parent = self._investigation_row(tenant, investigation_id)
        version = version or parent["latest_plan_version"]
        row = self._r._db.execute(
            "SELECT * FROM investigation_plan_revision WHERE tenant_id=? AND investigation_id=? "
            "AND version=?",
            (tenant, investigation_id, version),
        ).fetchone()
        if row is None:
            raise NotFound("Plan version not found.", code="INVESTIGATION_PLAN_NOT_FOUND")
        try:
            value = PlanVersion.model_validate_json(row["payload_json"])
        except ValidationError:
            raise _integrity("INVESTIGATION_PLAN_INTEGRITY_INVALID") from None
        prior = self._r._db.execute(
            "SELECT sha256 FROM investigation_plan_revision WHERE tenant_id=? "
            "AND investigation_id=? AND version=?",
            (tenant, investigation_id, version - 1),
        ).fetchone()
        if (
            (value.tenant_id, value.investigation_id, value.version, value.sha256)
            != (tenant, investigation_id, row["version"], row["sha256"])
            or value.previous_sha256 != (prior["sha256"] if prior else None)
            or row["previous_sha256"] != value.previous_sha256
        ):
            raise _integrity("INVESTIGATION_PLAN_INTEGRITY_INVALID")
        return value

    def _approved_preview(self, body: ApproveInvestigation, plan_context: PlanContext):
        try:
            preview = plan_investigation(body.input, plan_context)
        except ValueError as error:
            code = str(error) if str(error).startswith("INVESTIGATION_") else "INVESTIGATION_PLAN"
            raise ContractViolation("The investigation scope is unsupported.", code=code) from None
        if preview.preview_sha256 != body.preview_sha256:
            raise Conflict(
                "The plan changed; review the current preview before approving.",
                code="INVESTIGATION_PREVIEW_CHANGED",
            )
        if not preview.executable:
            raise ContractViolation(
                "The plan has no executable approved step.", code="INVESTIGATION_PLAN_EMPTY"
            )
        return preview

    def _append_plan(self, tenant, investigation_id, version, preview, prior, context):
        raw = {
            "schema_version": "investigation-plan/1",
            "investigation_id": investigation_id,
            "tenant_id": tenant,
            "version": version,
            "plan": preview.model_dump(mode="json"),
            "approved_by": context.principal_id,
            "approved_at": utc_text(self._r._guard.now()),
            "previous_sha256": prior.sha256 if prior else None,
        }
        value = PlanVersion.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO investigation_plan_revision VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                investigation_id,
                version,
                context.principal_id,
                value.sha256,
                value.previous_sha256,
                canonical_json_dumps(value),
            ),
        )
        return value

    @atomic
    def create(self, body: ApproveInvestigation, plan_context: PlanContext, context):
        tenant = self._scope(context, "investigation:run")
        replay, digest = self._replay("create", body, context)
        if replay:
            return replay.investigation
        preview = self._approved_preview(body, plan_context)
        identity = self._r._guard.new_id("investigation")
        title = " ".join(body.input.question.split())[:500]
        self._r._write().execute(
            "INSERT INTO investigation VALUES(?,?,?,?,?,1)",
            (tenant, identity, title, context.principal_id, utc_text(self._r._guard.now())),
        )
        plan = self._append_plan(tenant, identity, 1, preview, None, context)
        self._audit(
            tenant,
            identity,
            "investigation.plan_approved",
            "investigation:run",
            context,
            {"version": 1, "sha256": plan.sha256, "steps": len(preview.steps)},
        )
        value = self.get(identity, context)
        return self._remember(
            "create", digest, InvestigationOperation(action="create", investigation=value), context
        ).investigation

    @atomic
    def revise(self, investigation_id, body: RevisePlan, plan_context: PlanContext, context):
        tenant = self._scope(context, "investigation:run")
        replay, digest = self._replay(f"revise:{investigation_id}", body, context)
        if replay:
            return replay.investigation
        prior = self.plan(investigation_id, context)
        if prior.version != body.expected_version:
            raise Conflict("The plan changed; reload it.", code="INVESTIGATION_PLAN_CONFLICT")
        if self._active_run(tenant, investigation_id):
            raise Conflict(
                "Cancel or finish the active run before approving a new plan.",
                code="INVESTIGATION_RUN_ACTIVE",
            )
        preview = self._approved_preview(body, plan_context)
        plan = self._append_plan(
            tenant, investigation_id, prior.version + 1, preview, prior, context
        )
        self._r._write().execute(
            "UPDATE investigation SET latest_plan_version=? WHERE tenant_id=? "
            "AND investigation_id=?",
            (plan.version, tenant, investigation_id),
        )
        self._audit(
            tenant,
            investigation_id,
            "investigation.plan_revised",
            "investigation:run",
            context,
            {"version": plan.version, "sha256": plan.sha256, "previous": prior.sha256},
        )
        value = self.get(investigation_id, context)
        return self._remember(
            "revise", digest, InvestigationOperation(action="revise", investigation=value), context
        ).investigation

    def _run_summaries(self, tenant, investigation_id, limit=20):
        rows = self._r._db.execute(
            "SELECT * FROM investigation_run WHERE tenant_id=? AND investigation_id=? "
            "ORDER BY created_at DESC, run_id DESC LIMIT ?",
            (tenant, investigation_id, limit),
        ).fetchall()
        return [
            RunSummary(
                run_id=row["run_id"],
                plan_version=row["plan_version"],
                state=row["state"],
                created_by=row["created_by"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def get(self, investigation_id, context, version=None) -> Investigation:
        tenant = self._scope(context)
        row = self._investigation_row(tenant, investigation_id)
        return Investigation(
            investigation_id=investigation_id,
            tenant_id=tenant,
            title=row["title"],
            created_by=row["created_by"],
            created_at=row["created_at"],
            latest_plan_version=row["latest_plan_version"],
            plan=self.plan(investigation_id, context, version),
            runs=self._run_summaries(tenant, investigation_id),
        )

    def list(self, context, *, cursor=None, limit=20) -> InvestigationPage:
        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Page limit invalid.", code="INVESTIGATION_PAGE_INVALID")
        position = cursor_decode(cursor, "investigations:v1") if cursor else None
        if position is not None and len(position) != 2:
            raise ContractViolation("Invalid cursor.", code="CURSOR_INVALID")
        rows = self._r._db.execute(
            "SELECT * FROM investigation WHERE tenant_id=? AND (? IS NULL OR created_at<? OR "
            "(created_at=? AND investigation_id<?)) "
            "ORDER BY created_at DESC, investigation_id DESC "
            "LIMIT ?",
            (
                tenant,
                *(
                    (None, None, None, None)
                    if position is None
                    else (position[0], position[0], position[0], position[1])
                ),
                limit + 1,
            ),
        ).fetchall()
        items = []
        for row in rows[:limit]:
            runs = self._run_summaries(tenant, row["investigation_id"], 1)
            items.append(
                InvestigationListItem(
                    investigation_id=row["investigation_id"],
                    title=row["title"],
                    created_by=row["created_by"],
                    created_at=row["created_at"],
                    latest_plan_version=row["latest_plan_version"],
                    latest_run=runs[0] if runs else None,
                )
            )
        last = rows[limit - 1] if len(rows) > limit else None
        return InvestigationPage(
            items=items,
            next_cursor=cursor_encode(
                "investigations:v1", [last["created_at"], last["investigation_id"]]
            )
            if last
            else None,
        )

    # Runs -------------------------------------------------------------------------
    def _active_run(self, tenant, investigation_id):
        return self._r._db.execute(
            "SELECT run_id FROM investigation_run WHERE tenant_id=? AND investigation_id=? "
            "AND state IN ('queued','running')",
            (tenant, investigation_id),
        ).fetchone()

    def _run_row(self, tenant, run_id):
        row = self._r._db.execute(
            "SELECT * FROM investigation_run WHERE tenant_id=? AND run_id=?", (tenant, run_id)
        ).fetchone()
        if row is None:
            raise NotFound("Investigation run not found.", code="INVESTIGATION_RUN_NOT_FOUND")
        self._investigation_row(tenant, row["investigation_id"])
        return row

    def _steps(self, tenant, run_id):
        return self._r._db.execute(
            "SELECT * FROM investigation_step WHERE tenant_id=? AND run_id=? ORDER BY ordinal",
            (tenant, run_id),
        ).fetchall()

    def _event(self, tenant, run_id, event_type, step_id, actor, detail=None):
        sequence = self._r._db.execute(
            "SELECT COALESCE(MAX(sequence),0)+1 FROM investigation_event WHERE tenant_id=? "
            "AND run_id=?",
            (tenant, run_id),
        ).fetchone()[0]
        self._r._write().execute(
            "INSERT INTO investigation_event VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                run_id,
                sequence,
                event_type,
                step_id,
                actor,
                utc_text(self._r._guard.now()),
                canonical_json_dumps(detail or {}),
            ),
        )

    def _touch(self, tenant, run_id, *, control=False, cancel=None):
        """Persist the derived run state; executor progress never bumps the control version."""
        row = self._r._db.execute(
            "SELECT * FROM investigation_run WHERE tenant_id=? AND run_id=?", (tenant, run_id)
        ).fetchone()
        cancel_requested = bool(row["cancel_requested"] if cancel is None else cancel)
        state = run_state([step["state"] for step in self._steps(tenant, run_id)], cancel_requested)
        self._r._write().execute(
            "UPDATE investigation_run SET state=?,cancel_requested=?,version=version+1,"
            "control_version=control_version+?,updated_at=? WHERE tenant_id=? AND run_id=?",
            (
                state,
                int(cancel_requested),
                int(control),
                utc_text(self._r._guard.now()),
                tenant,
                run_id,
            ),
        )

    def run(self, run_id, context) -> InvestigationRun:
        tenant = self._scope(context)
        return self._load_run(tenant, run_id)

    def _load_run(self, tenant, run_id) -> InvestigationRun:
        row = self._run_row(tenant, run_id)
        now = utc_text(self._r._guard.now())
        steps = []
        for step in self._steps(tenant, run_id):
            steps.append(
                StepProgress(
                    step_id=step["step_id"],
                    ordinal=step["ordinal"],
                    capability_id=step["capability_id"],
                    title=step["title"],
                    state=step["state"],
                    depends_on=json.loads(step["depends_on_json"]),
                    generation=step["generation"],
                    attempts=step["attempts"],
                    lease_until=step["lease_until"],
                    lease_expired=bool(
                        step["state"] == "running"
                        and step["lease_until"]
                        and self._expired(step["lease_until"], now)
                    ),
                    heartbeat_at=step["heartbeat_at"],
                    started_at=step["started_at"],
                    completed_at=step["completed_at"],
                    error_code=step["error_code"],
                    observation_count=step["observation_count"],
                    result_sha256=step["result_sha256"],
                    source_calls=step["source_calls"],
                    cost_units=step["cost_units"],
                    rows_read=step["rows_read"],
                    bytes_read=step["bytes_read"],
                    executor=step["executor"],
                )
            )
        events = self._r._db.execute(
            "SELECT * FROM (SELECT * FROM investigation_event WHERE tenant_id=? AND run_id=? "
            "ORDER BY sequence DESC LIMIT 50) ORDER BY sequence",
            (tenant, run_id),
        ).fetchall()
        return InvestigationRun(
            run_id=run_id,
            investigation_id=row["investigation_id"],
            tenant_id=tenant,
            plan_version=row["plan_version"],
            plan_sha256=row["plan_sha256"],
            state=row["state"],
            control_version=row["control_version"],
            version=row["version"],
            cancel_requested=bool(row["cancel_requested"]),
            created_by=row["created_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            budget=RunBudget.model_validate_json(row["budget_json"]),
            used=RunUsage(
                **{
                    key: sum(step.__getattribute__(key) for step in steps)
                    for key in ("source_calls", "cost_units", "rows_read", "bytes_read")
                }
            ),
            steps=steps,
            events=[
                RunEvent(
                    sequence=item["sequence"],
                    event_type=item["event_type"],
                    step_id=item["step_id"],
                    actor_id=item["actor_id"],
                    at=item["at"],
                    detail=json.loads(item["detail_json"]),
                )
                for item in events
            ],
            observation_count=self._r._db.execute(
                "SELECT COUNT(*) FROM investigation_observation WHERE tenant_id=? AND run_id=?",
                (tenant, run_id),
            ).fetchone()[0],
        )

    @staticmethod
    def _expired(lease_until, now_text):
        from cpdi_app_state.sqlite import utc_deadline_key

        return utc_deadline_key(lease_until) <= utc_deadline_key(now_text)

    @atomic
    def start(self, investigation_id, body: StartRun, context) -> InvestigationRun:
        tenant = self._scope(context, "investigation:run")
        replay, digest = self._replay(f"start:{investigation_id}", body, context)
        if replay:
            return replay.run
        plan = self.plan(investigation_id, context, body.plan_version)
        if plan.sha256 != body.plan_sha256:
            raise Conflict("The approved plan differs.", code="INVESTIGATION_PLAN_MISMATCH")
        if plan.version != self._investigation_row(tenant, investigation_id)["latest_plan_version"]:
            raise Conflict("Run the latest approved plan.", code="INVESTIGATION_PLAN_SUPERSEDED")
        if self._active_run(tenant, investigation_id):
            raise Conflict("A run is already active.", code="INVESTIGATION_RUN_ACTIVE")
        run_id = self._r._guard.new_id("run")
        now = utc_text(self._r._guard.now())
        self._r._write().execute(
            "INSERT INTO investigation_run(tenant_id,run_id,investigation_id,plan_version,"
            "plan_sha256,budget_json,state,control_version,version,cancel_requested,created_by,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,'queued',1,1,0,?,?,?)",
            (
                tenant,
                run_id,
                investigation_id,
                plan.version,
                plan.sha256,
                canonical_json_dumps(plan.plan.budget),
                context.principal_id,
                now,
                now,
            ),
        )
        for step in plan.plan.steps:
            self._r._write().execute(
                "INSERT INTO investigation_step(tenant_id,run_id,step_id,ordinal,capability_id,"
                "title,parameters_json,depends_on_json,limits_json,state,generation,attempts) "
                "VALUES(?,?,?,?,?,?,?,?,?,'queued',1,0)",
                (
                    tenant,
                    run_id,
                    step.step_id,
                    step.ordinal,
                    step.capability_id,
                    step.title,
                    canonical_json_dumps(step.parameters),
                    canonical_json_dumps(step.depends_on),
                    canonical_json_dumps(step.limits),
                ),
            )
        self._event(
            tenant, run_id, "run_started", None, context.principal_id, {"plan": plan.version}
        )
        self._audit(
            tenant,
            investigation_id,
            "investigation.run_started",
            "investigation:run",
            context,
            {"run_id": run_id, "plan_version": plan.version, "plan_sha256": plan.sha256},
        )
        value = self._load_run(tenant, run_id)
        return self._remember(
            "start", digest, InvestigationOperation(action="start", run=value), context
        ).run

    def _command(self, run_id, body: RunCommand, action, context):
        tenant = self._scope(context, "investigation:run")
        replay, digest = self._replay(f"{action}:{run_id}", body, context)
        if replay:
            return tenant, None, digest, replay.run
        row = self._run_row(tenant, run_id)
        if row["control_version"] != body.expected_control_version:
            raise Conflict(
                "The run was changed by another command; reload it.",
                code="INVESTIGATION_RUN_CONFLICT",
            )
        return tenant, row, digest, None

    @atomic
    def cancel(self, run_id, body: RunCommand, context) -> InvestigationRun:
        tenant, row, digest, replay = self._command(run_id, body, "cancel", context)
        if replay:
            return replay
        if row["state"] not in ACTIVE_RUNS:
            raise ContractViolation(
                "The run is already finished.", code="INVESTIGATION_RUN_FINISHED"
            )
        now = utc_text(self._r._guard.now())
        # A running step may finish and its evidence is retained; no new step starts.
        self._r._write().execute(
            "UPDATE investigation_step SET state='cancelled',error_code='CANCELLED_BY_USER',"
            "completed_at=? WHERE tenant_id=? AND run_id=? AND state='queued'",
            (now, tenant, run_id),
        )
        self._event(tenant, run_id, "cancel_requested", None, context.principal_id)
        self._touch(tenant, run_id, control=True, cancel=True)
        self._audit(
            tenant,
            row["investigation_id"],
            "investigation.run_cancelled",
            "investigation:run",
            context,
            {"run_id": run_id},
        )
        value = self._load_run(tenant, run_id)
        return self._remember(
            "cancel", digest, InvestigationOperation(action="cancel", run=value), context
        ).run

    @atomic
    def resume(self, run_id, body: RunCommand, context) -> InvestigationRun:
        tenant, row, digest, replay = self._command(run_id, body, "resume", context)
        if replay:
            return replay
        if self._active_run(tenant, row["investigation_id"]) or row["state"] == "succeeded":
            raise ContractViolation(
                "Only a finished run with failed or cancelled steps can resume.",
                code="INVESTIGATION_RESUME_INVALID",
            )
        latest = self._investigation_row(tenant, row["investigation_id"])["latest_plan_version"]
        if row["plan_version"] != latest:
            raise Conflict("Run the latest approved plan.", code="INVESTIGATION_PLAN_SUPERSEDED")
        resumed = (
            self._r._write()
            .execute(
                "UPDATE investigation_step SET state='queued',generation=generation+1,attempts=0,"
                "error_code=NULL,lease_token=NULL,lease_until=NULL,heartbeat_at=NULL,started_at=NULL,"
                "completed_at=NULL,operation_key=NULL,outcome_sha256=NULL,result_sha256=NULL,"
                "observation_count=0 WHERE tenant_id=? AND run_id=? "
                "AND state IN ('failed','cancelled','skipped')",
                (tenant, run_id),
            )
            .rowcount
        )
        if not resumed:
            raise ContractViolation(
                "No failed or cancelled step remains.", code="INVESTIGATION_RESUME_INVALID"
            )
        self._event(tenant, run_id, "run_resumed", None, context.principal_id, {"steps": resumed})
        self._touch(tenant, run_id, control=True, cancel=False)
        self._audit(
            tenant,
            row["investigation_id"],
            "investigation.run_resumed",
            "investigation:run",
            context,
            {"run_id": run_id, "steps": resumed},
        )
        value = self._load_run(tenant, run_id)
        return self._remember(
            "resume", digest, InvestigationOperation(action="resume", run=value), context
        ).run

    # Execution --------------------------------------------------------------------
    def _expire(self, tenant, run_id, steps, cancel_requested, actor):
        now = utc_text(self._r._guard.now())
        changed = False
        for step in steps:
            if step["state"] != "running" or not self._expired(step["lease_until"], now):
                continue
            state, error = (
                ("cancelled", "CANCELLED_WHILE_INTERRUPTED")
                if cancel_requested
                else ("failed", "ATTEMPT_LIMIT")
                if step["attempts"] >= MAX_ATTEMPTS
                else ("queued", None)
            )
            self._r._write().execute(
                "UPDATE investigation_step SET state=?,error_code=?,lease_token=NULL,"
                "lease_until=NULL,completed_at=? WHERE tenant_id=? AND run_id=? AND step_id=?",
                (state, error, now if state != "queued" else None, tenant, run_id, step["step_id"]),
            )
            self._event(
                tenant,
                run_id,
                "step_lease_expired",
                step["step_id"],
                actor,
                {"attempt": step["attempts"], "next_state": state},
            )
            changed = True
        return changed

    @atomic
    def claim(self, run_id, context, *, executor, ticket: InvestigationTicket | None = None):
        tenant = self._scope(context, "investigation:run")
        if executor not in {"api_session", "p21_dagster"}:
            raise ContractViolation("Unknown executor.", code="INVESTIGATION_EXECUTOR_INVALID")
        row = self._run_row(tenant, run_id)
        if row["state"] not in ACTIVE_RUNS:
            return None
        cancel_requested = bool(row["cancel_requested"])
        if self._expire(
            tenant, run_id, self._steps(tenant, run_id), cancel_requested, context.principal_id
        ):
            self._touch(tenant, run_id)
        steps = self._steps(tenant, run_id)
        if cancel_requested or any(step["state"] == "running" for step in steps):
            return None
        states = {step["step_id"]: step["state"] for step in steps}
        now = self._r._guard.now()
        for step in steps:
            if step["state"] != "queued":
                continue
            depends = json.loads(step["depends_on_json"])
            if any(states[item] not in {"succeeded", "partial"} for item in depends):
                self._r._write().execute(
                    "UPDATE investigation_step SET state='skipped',"
                    "error_code='DEPENDENCY_UNAVAILABLE',"
                    "completed_at=? WHERE tenant_id=? AND run_id=? AND step_id=?",
                    (utc_text(now), tenant, run_id, step["step_id"]),
                )
                states[step["step_id"]] = "skipped"
                self._event(tenant, run_id, "step_skipped", step["step_id"], context.principal_id)
                continue
            if ticket and (
                ticket.step_id != step["step_id"] or ticket.attempt != step["attempts"] + 1
            ):
                break
            token = self._r._guard.new_id("lease")
            until = now + timedelta(seconds=LEASE_SECONDS)
            operation = f"investigation:{run_id}:{step['step_id']}:{step['generation']}"
            self._r._write().execute(
                "UPDATE investigation_step SET state='running',attempts=attempts+1,lease_token=?,"
                "lease_until=?,heartbeat_at=?,started_at=COALESCE(started_at,?),executor=?,"
                "operation_key=? WHERE tenant_id=? AND run_id=? AND step_id=?",
                (
                    token,
                    utc_text(until),
                    utc_text(now),
                    utc_text(now),
                    executor,
                    operation,
                    tenant,
                    run_id,
                    step["step_id"],
                ),
            )
            self._event(
                tenant,
                run_id,
                "step_claimed",
                step["step_id"],
                context.principal_id,
                {"attempt": step["attempts"] + 1, "executor": executor},
            )
            self._touch(tenant, run_id)
            return StepClaim(
                tenant_id=tenant,
                investigation_id=row["investigation_id"],
                run_id=run_id,
                step_id=step["step_id"],
                capability_id=step["capability_id"],
                parameters=json.loads(step["parameters_json"]),
                depends_on=depends,
                limits=StepLimits.model_validate_json(step["limits_json"]),
                generation=step["generation"],
                attempt=step["attempts"] + 1,
                lease_token=token,
                lease_until=until,
                operation_key=operation,
            )
        self._touch(tenant, run_id)
        return None

    def _claimed(self, claim: StepClaim, context):
        tenant = self._scope(context, "investigation:run")
        if claim.tenant_id != tenant:
            raise Forbidden("Claim is outside the tenant.", code="TENANT_SCOPE_MISMATCH")
        self._run_row(tenant, claim.run_id)
        step = self._r._db.execute(
            "SELECT * FROM investigation_step WHERE tenant_id=? AND run_id=? AND step_id=?",
            (tenant, claim.run_id, claim.step_id),
        ).fetchone()
        if step is None:
            raise NotFound("Step not found.", code="INVESTIGATION_STEP_NOT_FOUND")
        return tenant, step

    def _lease_current(self, step, claim: StepClaim):
        if (
            step["state"] != "running"
            or step["lease_token"] != claim.lease_token
            or step["generation"] != claim.generation
            or step["attempts"] != claim.attempt
            or step["operation_key"] != claim.operation_key
        ):
            raise Conflict("Step lease is no longer current.", code="INVESTIGATION_LEASE_CONFLICT")
        if self._expired(step["lease_until"], utc_text(self._r._guard.now())):
            raise Conflict("Step lease expired.", code="INVESTIGATION_LEASE_EXPIRED")

    @atomic
    def heartbeat(self, claim: StepClaim, context) -> StepClaim:
        tenant, step = self._claimed(claim, context)
        self._lease_current(step, claim)
        now = self._r._guard.now()
        until = now + timedelta(seconds=LEASE_SECONDS)
        self._r._write().execute(
            "UPDATE investigation_step SET lease_until=?,heartbeat_at=? WHERE tenant_id=? "
            "AND run_id=? AND step_id=?",
            (utc_text(until), utc_text(now), tenant, claim.run_id, claim.step_id),
        )
        return claim.model_copy(update={"lease_until": until})

    def dependency_observations(self, claim: StepClaim, context) -> list[Observation]:
        """Retained inputs of a deterministic step; only succeeded/partial dependencies."""
        tenant, step = self._claimed(claim, context)
        values = []
        for dependency in claim.depends_on:
            if dependency not in json.loads(step["depends_on_json"]):
                raise Forbidden("Dependency outside plan.", code="INVESTIGATION_DEPENDENCY_INVALID")
            values.extend(self._observations(tenant, claim.run_id, dependency))
        return values

    @atomic
    def complete(self, claim: StepClaim, outcome: StepOutcome, context) -> InvestigationRun:
        tenant, step = self._claimed(claim, context)
        outcome_sha256 = canonical_json_hash(outcome.model_dump(mode="json"))
        if (
            step["state"] in TERMINAL_STEPS
            and step["operation_key"] == claim.operation_key
            and step["outcome_sha256"] == outcome_sha256
        ):
            return self._load_run(tenant, claim.run_id)
        self._lease_current(step, claim)
        limits = StepLimits.model_validate_json(step["limits_json"])
        state, error = outcome.state, outcome.error_code
        drafts = outcome.observations
        if (
            len(drafts) > limits.max_rows
            or outcome.source_calls > limits.max_source_calls
            or outcome.bytes_read > limits.max_bytes
        ):
            state, error, drafts = "failed", "STEP_BUDGET_EXCEEDED", []
        existing = self._r._db.execute(
            "SELECT COUNT(*) FROM investigation_observation WHERE tenant_id=? AND run_id=?",
            (tenant, claim.run_id),
        ).fetchone()[0]
        if existing + len(drafts) > MAX_RUN_OBSERVATIONS:
            state, error, drafts = "failed", "RUN_OBSERVATION_BUDGET_EXCEEDED", []
        now = utc_text(self._r._guard.now())
        run_observations = None
        values: list[Observation] = []
        for ordinal, draft in enumerate(drafts, start=1):
            if draft.derived_from:
                if run_observations is None:
                    run_observations = {
                        item["observation_id"]
                        for item in self._r._db.execute(
                            "SELECT observation_id FROM investigation_observation WHERE "
                            "tenant_id=? AND run_id=?",
                            (tenant, claim.run_id),
                        )
                    }
                if set(draft.derived_from) - run_observations:
                    raise ContractViolation(
                        "Derived observation cites foreign evidence.",
                        code="INVESTIGATION_DERIVATION_FOREIGN",
                    )
            raw = {
                **draft.model_dump(mode="json"),
                "schema_version": "investigation-observation/1",
                "observation_id": observation_id(
                    claim.run_id, claim.step_id, claim.generation, ordinal
                ),
                "tenant_id": tenant,
                "investigation_id": claim.investigation_id,
                "run_id": claim.run_id,
                "step_id": claim.step_id,
                "capability_id": step["capability_id"],
                "generation": claim.generation,
                "ordinal": ordinal,
                "observed_at": now,
            }
            value = seal_observation(raw)
            if len(canonical_json_dumps(value).encode()) > 16_384:
                state, error, values = "failed", "OBSERVATION_TOO_LARGE", []
                break
            values.append(value)
        for value in values:
            self._r._write().execute(
                "INSERT INTO investigation_observation VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant,
                    value.observation_id,
                    claim.run_id,
                    claim.step_id,
                    f"{step['ordinal']:02d}{value.generation:06d}{value.ordinal:04d}",
                    value.generation,
                    value.ordinal,
                    value.kind,
                    value.sha256,
                    canonical_json_dumps(value),
                ),
            )
        if state != "failed" and not values:
            state, error = "failed", error or "NO_OBSERVATIONS"
        result = canonical_json_hash([value.sha256 for value in values]) if values else None
        costs = limits.cost_units if outcome.source_calls or values else 0
        self._r._write().execute(
            "UPDATE investigation_step SET state=?,error_code=?,lease_token=NULL,lease_until=NULL,"
            "completed_at=?,outcome_sha256=?,result_sha256=?,observation_count=?,"
            "source_calls=source_calls+?,cost_units=cost_units+?,rows_read=rows_read+?,"
            "bytes_read=bytes_read+? WHERE tenant_id=? AND run_id=? AND step_id=?",
            (
                state,
                error if state != "succeeded" else None,
                now,
                outcome_sha256,
                result,
                len(values),
                outcome.source_calls,
                costs,
                outcome.rows_read,
                outcome.bytes_read,
                tenant,
                claim.run_id,
                claim.step_id,
            ),
        )
        self._event(
            tenant,
            claim.run_id,
            "step_completed",
            claim.step_id,
            context.principal_id,
            {
                "state": state,
                "observations": len(values),
                "result_sha256": result,
                "error_code": error if state != "succeeded" else None,
                "attempt": claim.attempt,
            },
        )
        self._touch(tenant, claim.run_id)
        self._audit(
            tenant,
            claim.investigation_id,
            "investigation.step_completed",
            "investigation:run",
            context,
            {"run_id": claim.run_id, "step_id": claim.step_id, "state": state},
        )
        return self._load_run(tenant, claim.run_id)

    # Retained observations and summary -------------------------------------------
    def _observation(self, tenant, row) -> Observation:
        try:
            value = Observation.model_validate_json(row["payload_json"])
        except ValidationError:
            raise _integrity("INVESTIGATION_OBSERVATION_INTEGRITY_INVALID") from None
        if (
            value.tenant_id,
            value.observation_id,
            value.run_id,
            value.step_id,
            value.generation,
            value.ordinal,
            value.sha256,
        ) != (
            tenant,
            row["observation_id"],
            row["run_id"],
            row["step_id"],
            row["generation"],
            row["ordinal"],
            row["sha256"],
        ):
            raise _integrity("INVESTIGATION_OBSERVATION_INTEGRITY_INVALID")
        return value

    def _observations(self, tenant, run_id, step_id=None):
        return [
            self._observation(tenant, row)
            for row in self._r._db.execute(
                "SELECT * FROM investigation_observation WHERE tenant_id=? AND run_id=? "
                "AND (? IS NULL OR step_id=?) ORDER BY sort_key",
                (tenant, run_id, step_id, step_id),
            )
        ]

    def observations(self, run_id, context, *, step_id=None, cursor="", limit=100):
        tenant = self._scope(context)
        self._run_row(tenant, run_id)
        if not 1 <= limit <= 100 or len(cursor) > 40:
            raise ContractViolation("Page limit invalid.", code="INVESTIGATION_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT * FROM investigation_observation WHERE tenant_id=? AND run_id=? "
            "AND (? IS NULL OR step_id=?) AND sort_key>? ORDER BY sort_key LIMIT ?",
            (tenant, run_id, step_id, step_id, cursor, limit + 1),
        ).fetchall()
        return ObservationPage(
            items=[self._observation(tenant, row) for row in rows[:limit]],
            next_cursor=rows[limit - 1]["sort_key"] if len(rows) > limit else None,
        )

    def observation(self, observation_id, context) -> Observation:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM investigation_observation WHERE tenant_id=? AND observation_id=?",
            (tenant, observation_id),
        ).fetchone()
        if row is None:
            raise NotFound("Observation not found.", code="INVESTIGATION_OBSERVATION_NOT_FOUND")
        self._run_row(tenant, row["run_id"])
        return self._observation(tenant, row)

    def summary(self, run_id, context):
        tenant = self._scope(context)
        run = self._load_run(tenant, run_id)
        plan = self.plan(run.investigation_id, context, run.plan_version)
        return build_summary(plan, run, self._observations(tenant, run_id))

    def attachments(self, run_id, context) -> AttachmentPage:
        tenant = self._scope(context)
        self._run_row(tenant, run_id)
        rows = self._r._db.execute(
            "SELECT * FROM investigation_attachment WHERE tenant_id=? AND run_id=? "
            "ORDER BY attached_at, observation_id LIMIT 400",
            (tenant, run_id),
        ).fetchall()
        return AttachmentPage(
            items=[
                CaseAttachment(
                    observation_id=row["observation_id"],
                    case_id=row["case_id"],
                    case_revision=row["case_revision"],
                    evidence_id=row["evidence_id"],
                    attached_by=row["attached_by"],
                    attached_at=row["attached_at"],
                )
                for row in rows
            ]
        )

    @atomic
    def attach(self, run_id, body: AttachEvidence, context) -> AttachmentReceipt:
        from cpdi_app_state.workflows import WorkflowRepository

        tenant = self._scope(context)
        replay, digest = self._replay(f"attach:{run_id}", body, context)
        if replay:
            return replay.attachment
        run = self._load_run(tenant, run_id)
        plan = self.plan(run.investigation_id, context, run.plan_version)
        states = {step.step_id: step.state for step in run.steps}
        workflows = WorkflowRepository(self._r)
        work = workflows.get(body.case_id, context)
        if work.revision != body.expected_case_revision:
            raise Conflict("The case changed; reload it.", code="INVESTIGATION_CASE_CONFLICT")
        present = {item.evidence_id for item in work.evidence}
        added: list[tuple[Observation, WorkEvidence]] = []
        for identity in body.observation_ids:
            value = self.observation(identity, context)
            if value.run_id != run_id:
                raise NotFound("Observation not found.", code="INVESTIGATION_OBSERVATION_NOT_FOUND")
            evidence_id = "investigation-" + value.sha256[:48]
            if evidence_id in present:
                continue
            payload = {
                "schema_version": "investigation-evidence/1",
                "name": value.label,
                "reference": {
                    "investigation_id": value.investigation_id,
                    "plan_version": plan.version,
                    "plan_sha256": plan.sha256,
                    "run_id": run_id,
                    "step_id": value.step_id,
                    "observation_id": value.observation_id,
                    "observation_sha256": value.sha256,
                },
                "observation": value.model_dump(mode="json"),
                "boundary": (
                    "Observación retenida de una investigación; no aprueba identidad, "
                    "cumplimiento ni decisión."
                ),
            }
            added.append(
                (
                    value,
                    WorkEvidence(
                        evidence_id=evidence_id,
                        kind="investigation",
                        source_identity=value.locator.source_id,
                        source_revision=value.locator.source_revision,
                        observed_at=value.observed_at,
                        complete=states[value.step_id] == "succeeded",
                        payload=payload,
                        sha256=canonical_json_hash(payload),
                    ),
                )
            )
        if not added:
            raise ContractViolation(
                "The selected observations are already attached to this case revision.",
                code="INVESTIGATION_EVIDENCE_ALREADY_ATTACHED",
            )
        if len(work.evidence) + len(added) > 40:
            raise ContractViolation(
                "A case revision holds at most 40 evidence items.",
                code="INVESTIGATION_ATTACH_LIMIT",
            )
        content = work.content.model_copy(deep=True)
        reopened = None
        if content.decision.disposition != "pending":
            # New material evidence reopens the decision; the old revision keeps its hash.
            content.decision = WorkDecision()
            reopened = "INVESTIGATION_EVIDENCE_ATTACHED"
        revision = workflows._append(
            work.case_id,
            work.kind,
            work.title,
            content,
            [*work.evidence, *(evidence for _, evidence in added)],
            digest,
            context,
            work,
            reopened,
        )
        now = utc_text(self._r._guard.now())
        for value, evidence in added:
            self._r._write().execute(
                "INSERT INTO investigation_attachment VALUES(?,?,?,?,?,?,?,?)",
                (
                    tenant,
                    run_id,
                    value.observation_id,
                    work.case_id,
                    revision.revision,
                    evidence.evidence_id,
                    context.principal_id,
                    now,
                ),
            )
        self._event(
            tenant,
            run_id,
            "evidence_attached",
            None,
            context.principal_id,
            {"case_id": work.case_id, "case_revision": revision.revision, "count": len(added)},
        )
        self._audit(
            tenant,
            run.investigation_id,
            "investigation.evidence_attached",
            "case:write",
            context,
            {"run_id": run_id, "case_id": work.case_id, "case_revision": revision.revision},
        )
        receipt = AttachmentReceipt(
            run_id=run_id,
            case_id=work.case_id,
            case_revision=revision.revision,
            case_sha256=revision.sha256,
            attached=[
                AttachedEvidence(
                    observation_id=value.observation_id,
                    observation_sha256=value.sha256,
                    evidence_id=evidence.evidence_id,
                    evidence_sha256=evidence.sha256,
                )
                for value, evidence in added
            ],
            attached_by=context.principal_id,
            attached_at=now,
        )
        return self._remember(
            "attach", digest, InvestigationOperation(action="attach", attachment=receipt), context
        ).attachment

    # Internal scheduler ----------------------------------------------------------
    def due(self, context, *, limit=10, cursor="") -> InvestigationTicketPage:
        """Opaque tickets for the next step of each active run, including expired leases."""
        self._internal(context)
        limit = min(10, max(1, limit))
        now = utc_text(self._r._guard.now())
        rows = self._r._db.execute(
            "SELECT r.tenant_id,r.run_id FROM investigation_run r JOIN identity_tenant t "
            "ON t.tenant_id=r.tenant_id WHERE r.state IN ('queued','running') "
            "AND r.cancel_requested=0 AND t.status='active' AND r.run_id>? "
            "ORDER BY r.run_id LIMIT ?",
            (cursor, limit),
        ).fetchall()
        items = []
        for row in rows:
            steps = self._steps(row["tenant_id"], row["run_id"])
            live = [
                step
                for step in steps
                if step["state"] == "running" and not self._expired(step["lease_until"], now)
            ]
            if live:
                continue
            nxt = next(
                (
                    step
                    for step in steps
                    if step["state"] == "queued"
                    or (step["state"] == "running" and step["attempts"] < MAX_ATTEMPTS)
                ),
                None,
            )
            if nxt is not None and nxt["attempts"] < MAX_ATTEMPTS:
                items.append(
                    InvestigationTicket(
                        run_id=row["run_id"], step_id=nxt["step_id"], attempt=nxt["attempts"] + 1
                    )
                )
        return InvestigationTicketPage(
            items=items, next_cursor=rows[-1]["run_id"] if len(rows) == limit else ""
        )

    def ticket_receipt(self, ticket: InvestigationTicket, context) -> InvestigationTicketReceipt:
        """Opaque scheduler receipt: states only, never tenant content."""
        self._internal(context)
        row = self._r._db.execute(
            "SELECT tenant_id,state FROM investigation_run WHERE run_id=?", (ticket.run_id,)
        ).fetchone()
        step = self._r._db.execute(
            "SELECT state,attempts FROM investigation_step WHERE run_id=? AND step_id=?",
            (ticket.run_id, ticket.step_id),
        ).fetchone()
        if row is None or step is None:
            raise NotFound("Run not found.", code="INVESTIGATION_RUN_NOT_FOUND")
        return InvestigationTicketReceipt(
            run_id=ticket.run_id,
            step_id=ticket.step_id,
            state=step["state"] if step["attempts"] >= ticket.attempt else "not_claimed",
            run_state=row["state"],
        )

    @atomic
    def authorize_ticket(self, ticket: InvestigationTicket, context):
        """Bind a scheduler ticket to its run creator's current authority, or stop it."""
        self._internal(context)
        row = self._r._db.execute(
            "SELECT * FROM investigation_run WHERE run_id=?", (ticket.run_id,)
        ).fetchone()
        if row is None:
            raise NotFound("Run not found.", code="INVESTIGATION_RUN_NOT_FOUND")
        tenant = row["tenant_id"]
        try:
            active = self._r._db.execute(
                "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'", (tenant,)
            ).fetchone()
            creator = self._r.get_principal(row["created_by"])
            if not active or creator.tenant_id != tenant:
                raise Forbidden("Run authorizer unavailable.", code="RUN_AUTHORIZER_REVOKED")
            self._r._policy.require(
                creator,
                "investigation:run",
                ResourceRef(
                    resource_type="investigation",
                    resource_id=row["investigation_id"],
                    tenant_id=tenant,
                ),
            )
        except (Forbidden, Unauthorized, NotFound):
            if row["state"] in ACTIVE_RUNS:
                self._r._write().execute(
                    "UPDATE investigation_step SET state='cancelled',"
                    "error_code='RUN_AUTHORIZER_REVOKED',completed_at=? WHERE tenant_id=? "
                    "AND run_id=? AND state='queued'",
                    (utc_text(self._r._guard.now()), tenant, ticket.run_id),
                )
                self._event(
                    tenant,
                    ticket.run_id,
                    "cancel_requested",
                    None,
                    context.principal_id,
                    {"reason": "RUN_AUTHORIZER_REVOKED"},
                )
                self._touch(tenant, ticket.run_id, cancel=True)
            return None
        return MutationContext(
            trace_id=context.trace_id,
            principal_id=row["created_by"],
            tenant_id=tenant,
            purpose_code="private_investigation",
            idempotency_key=f"investigation-step:{ticket.run_id}:{ticket.step_id}:{ticket.attempt}",
        )
