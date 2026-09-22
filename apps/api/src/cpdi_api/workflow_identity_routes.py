"""Refresh existing selected directory IDs; never infer a replacement identity."""

# ruff: noqa: B008
from fastapi import Depends, Request

from cpdi_api.security import require_idempotency
from cpdi_api.workflow_screening import _evidence
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Principal,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.workflows import RefreshWorkRequest, WorkRevision


def register_workflow_identity_routes(app, services, security):
    writer = security.require("case:write", resource_type="case")

    @app.post(
        "/v1/workflows/{case_id}/directory",
        response_model=WorkRevision,
        operation_id="workflows.directory",
    )
    def refresh(
        case_id: str,
        body: RefreshWorkRequest,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        if request.query_params:
            raise ContractViolation(
                "Unknown directory refresh query.", code="DIRECTORY_REFRESH_QUERY_INVALID"
            )
        context = security.mutation_context(
            request, principal, key, purpose_code="identity_source_refresh"
        )
        digest = canonical_json_hash(
            {"action": f"directory:{case_id}", "body": body.model_dump(mode="json")}
        )
        with services.application_state.read(context) as session:
            session.authorization.require(
                principal,
                "entity:read",
                ResourceRef(
                    resource_type="case", resource_id=case_id, tenant_id=principal.tenant_id
                ),
            )
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
            prior = session.workflows.get(case_id, context)
        if prior.revision != body.expected_revision:
            raise Conflict("Workflow changed before directory refresh.", code="VERSION_CONFLICT")
        selected = [item for item in prior.evidence if item.kind == "directory"]
        if prior.kind not in {"relationship", "shortlist"} or not 1 <= len(selected) <= 10:
            raise ContractViolation(
                "Select a relationship or shortlist observation first.",
                code="DIRECTORY_REFRESH_SCOPE_INVALID",
            )
        if services.company_directory is None:
            raise DependencyUnavailable("Directory unavailable.", code="COMPANY_DIRECTORY_DISABLED")
        refreshed = []
        for item in selected:
            candidate = services.company_directory.lookup_candidate(item.source_identity)
            candidate = {
                key: value
                for key, value in candidate.items()
                if key not in {"nit_base", "calculated_check_digit"}
            }
            if candidate.get("candidate_id") != item.source_identity:
                raise ContractViolation(
                    "Directory returned a different selected candidate.",
                    code="DIRECTORY_REFRESH_SCOPE_INVALID",
                )
            refreshed.append(
                _evidence(
                    "directory",
                    item.source_identity,
                    candidate["revision_id"],
                    candidate,
                    complete=True,
                    observed_at=candidate["observed_at"],
                )
            )
        with services.application_state.write(context) as session:
            return session.workflow_directory.capture_directory(case_id, body, refreshed, context)
