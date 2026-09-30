"""Explicit selected-directory refresh, using the existing workflow transaction."""

from pydantic import ValidationError

from cpdi_app_state.workflows import WorkflowRepository, _atomic, _digest
from cpdi_contracts import ContractViolation
from cpdi_contracts.identity_mapping import ObservationPointer, RetainedIdentityObservation
from cpdi_contracts.workflow_policy import pinned_policy
from cpdi_contracts.workflows import RefreshWorkRequest, WorkDecision, WorkEvidence


class WorkflowDirectoryRepository(WorkflowRepository):
    @_atomic
    def capture_directory(
        self, case_id: str, body: RefreshWorkRequest, evidence: list[WorkEvidence], context
    ):
        self._scope(context, "case:write")
        request_hash = _digest(f"directory:{case_id}", body)
        replay = self.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = self.get(case_id, context)
        from cpdi_app_state.sqlite import ensure_version

        ensure_version(prior.revision, body.expected_revision, "Workflow")
        old = {item.evidence_id: item for item in prior.evidence if item.kind == "directory"}
        if (
            prior.kind not in {"relationship", "shortlist"}
            or not old
            or len(old) > 10
            or len(evidence) != len(old)
            or {item.evidence_id for item in evidence} != set(old)
        ):
            raise ContractViolation(
                "Refresh exactly the selected source observations.",
                code="DIRECTORY_REFRESH_SCOPE_INVALID",
            )
        for item in evidence:
            if item.source_identity != old[item.evidence_id].source_identity:
                raise ContractViolation(
                    "A source candidate cannot be silently replaced.",
                    code="DIRECTORY_REFRESH_SCOPE_INVALID",
                )
            # Reuse the source provenance contract; the new work hash is assigned atomically below.
            try:
                RetainedIdentityObservation(
                    pointer=ObservationPointer(
                        case_id=case_id,
                        work_revision=prior.revision,
                        work_sha256=prior.sha256,
                        evidence_id=item.evidence_id,
                        evidence_sha256=item.sha256,
                    ),
                    evidence=item,
                )
            except ValidationError:
                raise ContractViolation(
                    "Refresh requires source-bound directory evidence.",
                    code="IDENTITY_SOURCE_PROVENANCE_REQUIRED",
                ) from None
        changed = any(item != old[item.evidence_id] for item in evidence)
        content = prior.content.model_copy(deep=True)
        removed = set()
        if changed:
            removed = {
                item.evidence_id
                for item in prior.evidence
                if item.kind in {"screening", "private_list"}
            }
            content.decision = WorkDecision()
            policy = pinned_policy(prior.evidence)
            not_applicable = (
                {
                    rule.check_id
                    for rule in policy.content.checks
                    if rule.requirement == "not_applicable"
                }
                if policy
                else set()
            )
            for check in content.checks:
                check.review = "unreviewed"
                check.identity = "unresolved"
                check.receipt = ""
                check.execution = "not_requested"
                check.outcome = (
                    "not_applicable" if check.check_id in not_applicable else "not_checked"
                )
                check.evidence_ids = []
                check.provenance = "customer_record"
                check.processing = "analyst_inference"
                check.valid_until = None
                check.rationale = (
                    "La observación de identidad cambió; requiere nueva ejecución y revisión."
                )
            for task in content.tasks:
                if removed.intersection(task.evidence_ids):
                    task.evidence_ids = [key for key in task.evidence_ids if key not in removed]
                    task.status = "open"
                    task.receipt = ""
            if content.shortlist:
                content.shortlist.status = "draft"
                content.shortlist.selected_id = None
                for candidate in content.shortlist.candidates:
                    candidate.identity = "source_observation"
                    candidate.identity_receipt = ""
        current = [
            item
            for item in prior.evidence
            if item.kind != "directory" and item.evidence_id not in removed
        ] + evidence
        return self._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            current,
            request_hash,
            context,
            prior,
            "DIRECTORY_OBSERVATION_CHANGED" if changed else None,
        )
