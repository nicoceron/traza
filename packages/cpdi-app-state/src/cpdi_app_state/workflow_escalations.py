"""Exact finding review; work revisions remain the task, receipt and audit owner."""

from cpdi_app_state.case_assignment import active_workspace_member
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.review_escalations import (
    EscalationBasis,
    EscalationResolution,
    ReviewEscalation,
)
from cpdi_contracts.workflow_policy import pinned_policy
from cpdi_contracts.workflows import WorkDecision, WorkTask


def _parts(content, evidence, check_id):
    policy = pinned_policy(evidence)
    check = next((value for value in content.checks if value.check_id == check_id), None)
    subjects = [value for value in evidence if value.kind == "directory"]
    if (
        policy is None
        or check is None
        or len(subjects) != 1
        or check_id not in {rule.check_id for rule in policy.content.checks}
    ):
        return None
    selected = set(check.evidence_ids)
    linked = [
        value
        for value in evidence
        if value.kind in {"directory", "policy"} or value.evidence_id in selected
    ]
    if not selected.issubset({value.evidence_id for value in linked}):
        return None
    return policy, check, sorted(linked, key=lambda value: value.evidence_id)


def material_hash(content, evidence, check_id):
    parts = _parts(content, evidence, check_id)
    if parts is None:
        return None
    policy, check, linked = parts
    return canonical_json_hash(
        {
            "scope": content.scope.model_dump(mode="json"),
            "policy": [policy.policy_id, policy.revision, policy.sha256],
            # Review is a human disposition of this basis, not a replacement source result.
            "check": check.model_dump(mode="json", exclude={"review", "rationale", "receipt"}),
            "evidence": [value.model_dump(mode="json") for value in linked],
        }
    )


def basis(work, check_id):
    parts = _parts(work.content, work.evidence, check_id)
    if work.kind != "relationship" or parts is None:
        raise ContractViolation(
            "Select a retained relationship check from its published policy.",
            code="ESCALATION_POLICY_CHECK_REQUIRED",
        )
    policy, check, linked = parts
    return EscalationBasis(
        case_id=work.case_id,
        revision=work.revision,
        work_sha256=work.sha256,
        check_id=check_id,
        check_sha256=canonical_json_hash(check),
        material_sha256=material_hash(work.content, work.evidence, check_id),
        policy_id=policy.policy_id,
        policy_revision=policy.revision,
        policy_sha256=policy.sha256,
        evidence=[
            {
                "evidence_id": value.evidence_id,
                "sha256": value.sha256,
                "source_identity": value.source_identity,
                "source_revision": value.source_revision,
            }
            for value in linked
        ],
    )


def guard_managed_tasks(prior, content):
    managed = {
        task.task_id: task
        for task in (prior.content.tasks if prior else [])
        if task.escalation is not None
    }
    proposed = {task.task_id: task for task in content.tasks}
    if any(proposed.get(key) != value for key, value in managed.items()) or any(
        task.escalation is not None and task.task_id not in managed for task in content.tasks
    ):
        raise ContractViolation(
            "Use the accountable review task command.", code="ESCALATION_COMMAND_REQUIRED"
        )
    return managed


def guard_generic_update(prior, content):
    managed = guard_managed_tasks(prior, content)
    old = {check.check_id: check for check in prior.content.checks}
    active = {task.escalation.basis.check_id for task in managed.values() if task.status == "open"}
    controlled = {
        task.escalation.basis.check_id
        for task in managed.values()
        if task.status != "cancelled" and task.escalation.superseded_by is None
    }
    for check in content.checks:
        previous = old.get(check.check_id)
        if check.review == "escalated" and check != previous and check.check_id not in active:
            raise ContractViolation(
                "An escalation requires an accountable review task.",
                code="ESCALATION_COMMAND_REQUIRED",
            )
        if (
            check.check_id in controlled
            and previous
            and (
                check.review,
                check.rationale,
                check.receipt,
            )
            != (previous.review, previous.rationale, previous.receipt)
        ):
            raise ContractViolation(
                "The assigned reviewer must resolve the review task.",
                code="ESCALATION_COMMAND_REQUIRED",
            )


def reopen_material_changes(prior, content, evidence):
    """Run for every producer before normal append validation, never on read."""
    if prior is None:
        return False
    previous = {task.task_id: task for task in prior.content.tasks if task.escalation is not None}
    current = {task.task_id: task for task in content.tasks}
    if not previous.keys() <= current.keys() or any(
        current[key].escalation is None for key in previous
    ):
        raise ContractViolation(
            "A managed review task cannot be removed.", code="ESCALATION_COMMAND_REQUIRED"
        )
    reopened = False
    for task in content.tasks:
        escalation = task.escalation
        if escalation is None or task.status == "cancelled" or escalation.superseded_by is not None:
            continue
        digest = material_hash(content, evidence, escalation.basis.check_id)
        if digest != escalation.basis.material_sha256:
            changed_now = task.status != "open" or not escalation.material_changed
            task.status = "open"
            escalation.material_changed = True
            # The prior exact binding/resolution remains retained until explicit rebase.
            for check in content.checks:
                if check.check_id == escalation.basis.check_id:
                    check.review = "unreviewed"
            reopened = reopened or changed_now
    if reopened:
        content.decision = WorkDecision()
    return reopened


class WorkflowEscalations:
    def __init__(self, work):
        self._work = work
        self._r = work._r

    def _head(self, case_id, body, context):
        self._work._scope(context, "case:write")
        work = self._work.get(case_id, context)
        if (work.revision, work.sha256) != (body.expected_revision, body.expected_sha256):
            raise Conflict("The displayed case changed.", code="ESCALATION_WORK_CHANGED")
        return work

    def _assignee(self, identity, work, requester):
        try:
            principal, digest = active_workspace_member(self._r, identity, work.tenant_id)
            resource = ResourceRef(
                resource_type="case", resource_id=work.case_id, tenant_id=work.tenant_id
            )
            for action in ("case:read", "case:write", "case:review"):
                self._r._policy.require(principal, action, resource)
            if identity == requester:
                raise ValueError("independent recipient required")
            return digest
        except (ContractViolation, Forbidden, ValueError):
            raise ContractViolation(
                "Choose another current workspace reviewer with case access.",
                code="ESCALATION_REVIEWER_UNAVAILABLE",
            ) from None

    def _append(self, prior, content, digest, context, action, task_id):
        result = self._work._append(
            prior.case_id,
            prior.kind,
            prior.title,
            content,
            prior.evidence,
            digest,
            context,
            prior,
            "CHECK_REVIEW_ESCALATION_CHANGED" if content.checks != prior.content.checks else None,
            escalation_command=True,
        )
        self._work._audit(
            prior.case_id,
            "case.review.escalation." + action,
            {
                "task_id": task_id,
                "revision": result.revision,
                "sha256": result.sha256,
                "previous_sha256": prior.sha256,
            },
            context,
        )
        return result

    def request(self, case_id, body, context, digest):
        replay = self._work.operation(context.idempotency_key, digest, context)
        if replay is not None:
            return replay
        prior = self._head(case_id, body, context)
        anchor = basis(prior, body.check_id)
        if anchor.check_sha256 != body.check_sha256:
            raise Conflict("The selected check changed.", code="ESCALATION_CHECK_CHANGED")
        if any(
            task.escalation is not None
            and task.status == "open"
            and task.escalation.basis.check_id == body.check_id
            for task in prior.content.tasks
        ):
            raise Conflict("This check already has an open task.", code="ESCALATION_ALREADY_OPEN")
        assignment = self._assignee(body.assignee, prior, context.principal_id)
        content = prior.content.model_copy(deep=True)
        check = next(check for check in content.checks if check.check_id == body.check_id)
        check.review = "escalated"
        check.rationale = body.reason
        content.decision = WorkDecision()
        task_id = (
            "review-"
            + canonical_json_hash(
                [context.tenant_id, context.principal_id, context.idempotency_key]
            )[:32]
        )
        for previous in content.tasks:
            if (
                previous.escalation
                and previous.status == "done"
                and previous.escalation.basis.check_id == body.check_id
                and previous.escalation.superseded_by is None
            ):
                previous.escalation.superseded_by = task_id
        content.tasks.append(
            WorkTask(
                task_id=task_id,
                title=("Revisión escalada: " + check.label)[:1000],
                owner=body.assignee,
                due_date=body.due_date,
                escalation=ReviewEscalation(
                    requested_by=context.principal_id,
                    requested_at=self._r._guard.now(),
                    reason=body.reason,
                    basis=anchor,
                    assignment_sha256=assignment,
                ),
            )
        )
        return self._append(prior, content, digest, context, "requested", task_id)

    def change(self, case_id, task_id, body, context, digest):
        replay = self._work.operation(context.idempotency_key, digest, context)
        if replay is not None:
            return replay
        prior = self._head(case_id, body, context)
        content = prior.content.model_copy(deep=True)
        task = next((task for task in content.tasks if task.task_id == task_id), None)
        if task is None or task.escalation is None or task.status != "open":
            raise Conflict("Select an open review task.", code="ESCALATION_TASK_NOT_OPEN")
        escalation = task.escalation
        anchor = escalation.basis
        if anchor.case_id != case_id:
            raise IntegrityFailure("Review task case differs.", code="ESCALATION_INTEGRITY")
        historical = self._work.get(case_id, context, anchor.revision)
        if basis(historical, anchor.check_id) != anchor:
            raise IntegrityFailure("Review basis differs.", code="ESCALATION_INTEGRITY")
        check = next((value for value in content.checks if value.check_id == anchor.check_id), None)
        escalation.routing_reason = body.reason
        if body.action == "cancel":
            task.status = "cancelled"
            task.receipt = body.reason
            if check and check.review == "escalated":
                check.review = "unreviewed"
        elif body.action == "reassign":
            escalation.assignment_sha256 = self._assignee(
                body.assignee, prior, escalation.requested_by
            )
            task.owner = body.assignee
            task.due_date = body.due_date
        elif body.action == "rebase":
            if not escalation.material_changed:
                raise Conflict(
                    "The review basis is unchanged.", code="ESCALATION_REBASE_NOT_REQUIRED"
                )
            escalation.assignment_sha256 = self._assignee(
                task.owner, prior, escalation.requested_by
            )
            escalation.basis = basis(prior, anchor.check_id)
            escalation.material_changed = False
            escalation.resolution = None
            task.receipt = ""
            check.review = "escalated"
            check.rationale = body.reason
        else:
            self._r._require("case:review", "case", case_id, context.tenant_id)
            if context.principal_id != task.owner:
                raise Forbidden(
                    "Only the assigned reviewer may resolve this task.",
                    code="ESCALATION_ASSIGNEE_REQUIRED",
                )
            self._assignee(task.owner, prior, escalation.requested_by)
            if (
                escalation.material_changed
                or material_hash(content, prior.evidence, anchor.check_id) != anchor.material_sha256
            ):
                raise Conflict(
                    "Review the changed scope before resolution.", code="ESCALATION_REBASE_REQUIRED"
                )
            escalation.resolution = EscalationResolution(
                reviewed_revision=prior.revision,
                reviewed_sha256=prior.sha256,
                actor=context.principal_id,
                recorded_at=self._r._guard.now(),
                review=body.review,
                rationale=body.reason,
                receipt=body.receipt,
            )
            task.status = "done"
            task.receipt = body.receipt
            check.review = body.review
            check.rationale = body.reason
            check.receipt = body.receipt
        if content.checks != prior.content.checks:
            content.decision = WorkDecision()
        return self._append(prior, content, digest, context, body.action, task_id)
