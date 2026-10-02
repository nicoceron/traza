"""Scenario commands delegate persistence, authorization and receipts to WorkRevision."""

from cpdi_contracts import Conflict, ContractViolation, IntegrityFailure, canonical_json_hash
from cpdi_contracts.scenario_comparison import ScenarioComparison, compare_scenarios
from cpdi_contracts.scenarios import ScenarioResult, evaluate_scenario
from cpdi_contracts.workflows import WorkDecision, WorkEvidence


class ScenarioWork:
    def __init__(self, workflows):
        self.workflows = workflows

    def selected(self, case_id, selector, context):
        work = self.workflows.get(case_id, context, selector.revision)
        if work.sha256 != selector.work_sha256:
            raise Conflict("Scenario revision changed.", code="SCENARIO_SELECTION_CHANGED")
        selected = [e for e in work.evidence if e.evidence_id == selector.evidence_id]
        if work.kind != "market" or len(selected) != 1 or selected[0].kind != "scenario":
            raise ContractViolation(
                "Select retained scenario evidence.", code="SCENARIO_SELECTION_INVALID"
            )
        evidence = selected[0]
        if evidence.sha256 != selector.evidence_sha256:
            raise Conflict("Scenario evidence changed.", code="SCENARIO_SELECTION_CHANGED")
        try:
            result = ScenarioResult.model_validate(evidence.payload)
            if (
                result != evaluate_scenario(result.request)
                or evidence.source_identity != f"scenario:{result.request.template}"
                or evidence.source_revision != result.input_sha256
                or evidence.evidence_id != f"scenario-{result.sha256}"
                or not evidence.complete
            ):
                raise ValueError("SCENARIO_EVIDENCE_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Retained scenario failed verification.", code="SCENARIO_INTEGRITY"
            ) from None
        return work, evidence, result

    def comparison(self, case_id, body, context, *, retained=False):
        work, _, baseline = self.selected(case_id, body.baseline, context)
        if retained:
            _, _, candidate = self.selected(case_id, body.candidate, context)
        else:
            candidate = evaluate_scenario(body.scenario)
        raw = dict(
            schema_version="retained-scenario-comparison/1",
            tenant_id=work.tenant_id,
            principal_id=context.principal_id,
            case_id=case_id,
            baseline=body.baseline.model_dump(mode="json"),
            candidate=body.candidate.model_dump(mode="json") if retained else None,
            difference=compare_scenarios(baseline, candidate).model_dump(mode="json"),
        )
        return ScenarioComparison(**raw, sha256=canonical_json_hash(raw))

    def revise(self, case_id, body, context, request_hash):
        owner = self.workflows
        owner._scope(context, "case:write")
        replay = owner.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = owner.get(case_id, context)
        if (prior.revision, prior.sha256) != (body.baseline.revision, body.baseline.work_sha256):
            raise Conflict(
                "Reopen the current case before editing its scenario.", code="VERSION_CONFLICT"
            )
        preview = self.comparison(case_id, body, context)
        if preview.sha256 != body.preview_sha256:
            raise Conflict("Review the exact changed scenario.", code="SCENARIO_PREVIEW_CHANGED")
        if body.reviewed_input_keys != preview.difference.review_input_keys:
            raise ContractViolation(
                "Explicitly review the declared provenance of every changed input.",
                code="SCENARIO_INPUT_REVIEW_REQUIRED",
            )
        # A different template is a new scenario; do not silently replace its subject.
        if preview.difference.baseline.request.template != body.scenario.template:
            raise ContractViolation(
                "Create a new case for another formula.", code="SCENARIO_TEMPLATE_CHANGED"
            )
        if sum(e.kind == "scenario" for e in prior.evidence) != 1:
            raise ContractViolation(
                "Editing requires one unambiguous scenario.", code="SCENARIO_SELECTION_INVALID"
            )
        result = preview.difference.candidate
        payload = result.model_dump(mode="json")
        evidence = WorkEvidence(
            evidence_id=f"scenario-{result.sha256}",
            kind="scenario",
            source_identity=f"scenario:{body.scenario.template}",
            source_revision=result.input_sha256,
            payload=payload,
            sha256=canonical_json_hash(payload),
            complete=True,
            observed_at=owner._r._guard.now(),
        )
        content = prior.content.model_copy(deep=True)
        content.scope = content.scope.model_copy(
            update={
                "question": body.scenario.scope.question,
                "geography": body.scenario.scope.geography,
                "as_of": body.scenario.scope.as_of,
            }
        )
        content.decision = WorkDecision()
        content.checks = [
            check.model_copy(update={"review": "unreviewed"}) for check in content.checks
        ]
        # Referenced check evidence cannot silently point at a replaced scenario.
        if any(body.baseline.evidence_id in check.evidence_ids for check in content.checks):
            raise ContractViolation(
                "Resolve checks referencing this scenario first.", code="SCENARIO_CHECK_REFERENCE"
            )
        return owner._append(
            case_id,
            prior.kind,
            body.scenario.title,
            content,
            [evidence if e.evidence_id == body.baseline.evidence_id else e for e in prior.evidence],
            request_hash,
            context,
            prior,
            "SCENARIO_INPUTS_CHANGED",
        )
