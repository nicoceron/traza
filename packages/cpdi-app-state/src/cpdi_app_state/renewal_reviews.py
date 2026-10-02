"""Renewal planning belongs to the existing authorized workflow transaction."""

from cpdi_app_state.source_operations import SourceOperationRepository
from cpdi_app_state.sqlite import ensure_version, utc_text
from cpdi_contracts import Conflict, ContractViolation, IntegrityFailure, canonical_json_hash
from cpdi_contracts.opportunities import OpportunityCaseEvidence
from cpdi_contracts.renewal_reviews import (
    ContractIdentity,
    ContractRevalidation,
    RenewalReview,
    RenewalReviewPreview,
    RenewalReviewRequest,
    SaveRenewalReview,
)
from cpdi_contracts.workflows import WorkDecision


class RenewalReviews:
    def __init__(self, workflows):
        self.workflows = workflows
        self.repository = workflows._r

    def basis(self, case_id, request, context):
        request = RenewalReviewRequest.model_validate(request.model_dump(mode="json"))
        work = self.workflows.get(case_id, context)
        selected = request.selection
        ensure_version(work.revision, selected.expected_revision, "Workflow")
        if work.sha256 != selected.work_sha256:
            raise Conflict("Reviewed case changed.", code="RENEWAL_WORK_CHANGED")
        if work.kind != "opportunity":
            raise ContractViolation("Select a saved opportunity.", code="RENEWAL_CASE_INVALID")
        # The same normal entity-read authority controls source acquisition and
        # retained source interpretation, independently of case write permission.
        self.repository._require("entity:read", "entity", "collection", context.tenant_id)
        SourceOperationRepository(self.repository).require_active("buyer_discovery")
        evidence = next(
            (item for item in work.evidence if item.evidence_id == selected.evidence_id), None
        )
        if (
            evidence is None
            or evidence.kind != "procurement"
            or evidence.sha256 != selected.evidence_sha256
        ):
            raise ContractViolation(
                "Select retained contract evidence.", code="RENEWAL_SELECTION_INVALID"
            )
        try:
            packet = OpportunityCaseEvidence.model_validate(evidence.payload)
        except ValueError:
            raise IntegrityFailure(
                "Procurement evidence failed verification.", code="RENEWAL_EVIDENCE_INTEGRITY"
            ) from None
        if (
            packet.tenant_id != work.tenant_id
            or packet.case_id != case_id
            or packet.snapshot.scope.stage != "contracts"
            or selected.observation_id not in packet.intent.observation_ids
        ):
            raise ContractViolation("Select one saved contract.", code="RENEWAL_SELECTION_INVALID")
        row = next(
            (
                item
                for item in packet.snapshot.rows
                if item.observation_id == selected.observation_id
            ),
            None,
        )
        try:
            identity = ContractIdentity.from_row(row)
        except (ValueError, AttributeError, TypeError):
            raise ContractViolation(
                "Contract identity is incomplete.", code="RENEWAL_IDENTITY_UNRESOLVED"
            ) from None
        return work, identity

    def preview(self, case_id, request, proof, context):
        request = RenewalReviewRequest.model_validate(request.model_dump(mode="json"))
        proof = ContractRevalidation.model_validate(proof.model_dump(mode="json"))
        work, identity = self.basis(case_id, request, context)
        if proof.identity != identity:
            raise ContractViolation(
                "Contract identity changed.", code="RENEWAL_IDENTITY_UNRESOLVED"
            )
        return RenewalReviewPreview.build(
            request,
            proof,
            tenant_id=work.tenant_id,
            principal_id=context.principal_id,
            case_id=case_id,
        )

    def save(self, case_id, body, proof, context, request_hash):
        body = SaveRenewalReview.model_validate(body.model_dump(mode="json"))
        replay = self.workflows.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        request = RenewalReviewRequest.model_validate(
            {name: body.model_dump(mode="json")[name] for name in RenewalReviewRequest.model_fields}
        )
        preview = self.preview(case_id, request, proof, context)
        if preview.sha256 != body.preview_sha256 or proof.proof_id != body.proof_id:
            raise Conflict("Reviewed contract proof changed.", code="RENEWAL_PREVIEW_CHANGED")
        prior = self.workflows.get(case_id, context)
        raw = {
            "schema_version": "renewal-review/1",
            "preview": preview.model_dump(mode="json"),
            "rationale": body.rationale,
            "recorded_at": utc_text(self.repository._guard.now()),
        }
        review = RenewalReview.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        content = prior.content.model_copy(deep=True)
        content.renewal_reviews = [
            item
            for item in content.renewal_reviews
            if (
                item.preview.request.selection.evidence_id,
                item.preview.request.selection.observation_id,
            )
            != (body.selection.evidence_id, body.selection.observation_id)
        ] + [review]
        if len(content.renewal_reviews) > 10:
            raise ContractViolation(
                "At most ten selected contracts can be retained.", code="RENEWAL_REVIEW_LIMIT"
            )
        content.decision = WorkDecision()
        if content.qualification and content.qualification.status in {"qualified", "pursuing"}:
            content.qualification = content.qualification.model_copy(
                update={
                    "status": "needs_information",
                    "rationale": (
                        "Cambió la hipótesis de renovación; requiere revisar la calificación."
                    ),
                }
            )
        return self.workflows._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            prior.evidence,
            request_hash,
            context,
            prior,
            "RENEWAL_REVIEW_CHANGED",
        )
