"""Private retained DANE packs through ordinary workflow authorization and receipts."""

# ruff: noqa: B008
from datetime import UTC, date, datetime

from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import Conflict, ContractViolation, DependencyUnavailable, Principal, ResourceRef, canonical_json_hash
from cpdi_contracts.profile_briefs import (
    PROFILE_CAPABILITY, CreateProfileBriefWorkRequest, ProfileBrief,
    ProfileBriefRequest, ProfileCatalog,
)
from cpdi_contracts.workflows import WorkEvidence, WorkRevision


def register_profile_brief_routes(app, services, security):
    reader = security.require("geography:read", resource_type="geography")
    creator = security.require("case:create", resource_type="case")

    def query(request, allowed=()):
        if set(request.query_params) - set(allowed) or any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise ContractViolation("Unexpected profile parameters.", code="QUERY_PARAMETER_INVALID")

    def scope(session, principal, *, create):
        current = session.principals.get_principal(str(principal.principal_id))
        for action, kind in [("geography:read", "geography"), *([("case:create", "case")] if create else [])]:
            session.authorization.require(current, action, ResourceRef(resource_type=kind, resource_id="collection", tenant_id=principal.tenant_id))
        session.source_operations.require_active(PROFILE_CAPABILITY)

    def meanings():
        if services.source_operations is None or services.geometry is None:
            raise DependencyUnavailable("Retained DANE profiles unavailable.", code="PROFILE_BRIEF_SOURCE_UNAVAILABLE")
        return services.source_operations.profile_contracts()

    def capture(body, principal, context):
        with services.application_state.read(context) as session:
            scope(session, principal, create=True)
        try:
            contracts = meanings()
            snapshots = [services.geometry.profile_snapshot(selector, body.groups, contracts, context) for selector in body.selections]
            result = ProfileBrief.build(body, snapshots, str(principal.tenant_id), str(principal.principal_id))
        except ValueError:
            raise ContractViolation("Selected profiles are incompatible or exceed the retained evidence bounds.", code="PROFILE_BRIEF_INVALID") from None
        with services.application_state.read(context) as session:
            scope(session, principal, create=True)
        return result

    @app.get("/v1/profile-briefs/catalog", response_model=ProfileCatalog, operation_id="profile_briefs.catalog")
    def catalog(request: Request, geography_id: str = Query(pattern=r"^geo-divipola-[0-9]{2}(?:[0-9]{3})?$"), as_of: date | None = None, principal: Principal = Depends(reader)):
        query(request, ("geography_id", "as_of"))
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            scope(session, principal, create=False)
        value = services.geometry.profile_catalog(geography_id, as_of, meanings(), context)
        with services.application_state.read(context) as session:
            scope(session, principal, create=False)
        return value

    @app.post("/v1/profile-briefs/preview", response_model=ProfileBrief, operation_id="profile_briefs.preview")
    def preview(body: ProfileBriefRequest, request: Request, principal: Principal = Depends(creator)):
        query(request)
        return capture(body, principal, security.read_context(request, principal))

    @app.post("/v1/profile-briefs", response_model=WorkRevision, status_code=201, operation_id="profile_briefs.save")
    def save(body: CreateProfileBriefWorkRequest, request: Request, principal: Principal = Depends(creator), key: str = Depends(require_idempotency)):
        query(request)
        context = security.mutation_context(request, principal, key, purpose_code="private_workflow")
        digest = canonical_json_hash({"action": "create", "body": body.model_dump(mode="json")})
        with services.application_state.read(context) as session:
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
        preview = capture(body.profile_brief, principal, context)
        if preview.sha256 != body.preview_sha256:
            raise Conflict("Reviewed DANE preview changed.", code="PROFILE_BRIEF_PREVIEW_CHANGED")
        payload = preview.model_dump(mode="json")
        evidence = WorkEvidence(evidence_id=f"profile-brief-{preview.sha256}", kind="market", source_identity="dane:dane-profile-brief/1", source_revision=preview.sha256, payload=payload, sha256=canonical_json_hash(payload), complete=True, observed_at=datetime.now(UTC))
        with services.application_state.write(context) as session:
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
            scope(session, principal, create=True)
            return session.workflows.create(body, [evidence], context)
