"""Private retained DANE profile packs through ordinary workflow authority and receipts."""

# ruff: noqa: B008
from datetime import UTC, date, datetime

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Principal,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.profile_briefs import (
    PROFILE_CAPABILITY,
    PROFILE_SOURCE_IDENTITY,
    CreateProfileBriefWorkRequest,
    ProfileBrief,
    ProfileBriefRequest,
    ProfileCatalog,
    profile_failure,
    profile_scope_label,
)
from cpdi_contracts.workflows import WorkEvidence, WorkRevision

GEOGRAPHY_ID = r"^geo-divipola-[0-9]{2}(?:[0-9]{3})?$"


def register_profile_brief_routes(app, services, security):
    reader = security.require("geography:read", resource_type="geography")
    creator = security.require("case:create", resource_type="case")

    def private(value, status_code=200):
        return JSONResponse(
            value.model_dump(mode="json"),
            status_code=status_code,
            headers={"Cache-Control": "no-store, private"},
        )

    def closed(request, allowed=frozenset()):
        if set(request.query_params) - allowed or len(request.query_params.multi_items()) != len(
            request.query_params
        ):
            raise ContractViolation(
                "Profile commands accept only their declared parameters.",
                code="QUERY_PARAMETER_INVALID",
            )

    def require_scope(session, principal, *, create):
        current = session.principals.get_principal(str(principal.principal_id))
        required = [("geography:read", "geography"), *([("case:create", "case")] if create else [])]
        for action, kind in required:
            session.authorization.require(
                current,
                action,
                ResourceRef(
                    resource_type=kind, resource_id="collection", tenant_id=principal.tenant_id
                ),
            )
        session.source_operations.require_active(PROFILE_CAPABILITY)

    def meanings():
        # The exact thirteen reviewed ontology extensions from the operator index.
        index = services.source_operations
        if index is None or services.geometry is None or not hasattr(index, "profile_contracts"):
            raise DependencyUnavailable(
                "Retained DANE profiles are not configured.",
                code="PROFILE_BRIEF_SOURCE_UNAVAILABLE",
            )
        return index.profile_contracts()

    def capture(body, principal, context):
        with services.application_state.read(context) as session:
            require_scope(session, principal, create=True)
        contracts = meanings()
        snapshots = [
            services.geometry.profile_snapshot(selector, body.groups, contracts, context)
            for selector in body.selections
        ]
        try:
            result = ProfileBrief.build(
                body, snapshots, str(principal.tenant_id), str(principal.principal_id)
            )
        except ValueError as error:
            raise profile_failure(error) from None
        # Re-authorize after artifact I/O. The save repeats this under its write fence.
        with services.application_state.read(context) as session:
            require_scope(session, principal, create=True)
        return result

    @app.get(
        "/v1/profile-briefs/catalog",
        response_model=ProfileCatalog,
        operation_id="profile_briefs.catalog",
    )
    def catalog(
        request: Request,
        geography_id: str = Query(pattern=GEOGRAPHY_ID),
        as_of: date | None = None,
        principal: Principal = Depends(reader),
    ):
        closed(request, frozenset({"geography_id", "as_of"}))
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            require_scope(session, principal, create=False)
        value = services.geometry.profile_catalog(geography_id, as_of, meanings(), context)
        with services.application_state.read(context) as session:
            require_scope(session, principal, create=False)
        return private(value)

    @app.post(
        "/v1/profile-briefs/preview",
        response_model=ProfileBrief,
        operation_id="profile_briefs.preview",
    )
    def preview(
        body: ProfileBriefRequest, request: Request, principal: Principal = Depends(creator)
    ):
        closed(request)
        return private(capture(body, principal, security.read_context(request, principal)))

    @app.post(
        "/v1/profile-briefs",
        response_model=WorkRevision,
        status_code=201,
        operation_id="profile_briefs.save",
    )
    def save(
        body: CreateProfileBriefWorkRequest,
        request: Request,
        principal: Principal = Depends(creator),
        key: str = Depends(require_idempotency),
    ):
        closed(request)
        mutation = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        context = security.read_context(request, principal, purpose_code="private_workflow")
        digest = canonical_json_hash({"action": "create", "body": body.model_dump(mode="json")})
        # A committed retry is answered before any provider read, even after the
        # artifact is removed or serving is withdrawn; ordinary case access applies.
        with services.application_state.read(mutation) as session:
            replay = session.workflows.operation(key, digest, mutation)
            if replay is not None:
                return private(replay, 201)
        reviewed = capture(body.profile_brief, principal, context)
        if reviewed.sha256 != body.preview_sha256:
            raise Conflict(
                "The reviewed DANE profile changed; review it again.",
                code="PROFILE_BRIEF_PREVIEW_CHANGED",
            )
        if body.content.scope.geography != profile_scope_label(reviewed):
            raise ContractViolation(
                "The case geography must name the reviewed territories.",
                code="PROFILE_BRIEF_WORK_SCOPE_INVALID",
            )
        payload = reviewed.model_dump(mode="json")
        evidence = WorkEvidence(
            evidence_id=f"profile-brief-{reviewed.sha256}",
            kind="market",
            source_identity=PROFILE_SOURCE_IDENTITY,
            source_revision=reviewed.sha256,
            payload=payload,
            sha256=canonical_json_hash(payload),
            complete=True,
            observed_at=datetime.now(UTC),
        )
        with services.application_state.write(mutation) as session:
            # Another same-key command may have committed during artifact reads.
            replay = session.workflows.operation(key, digest, mutation)
            if replay is None:
                require_scope(session, principal, create=True)
                replay = session.workflows.create(body, [evidence], mutation)
        return private(replay, 201)
