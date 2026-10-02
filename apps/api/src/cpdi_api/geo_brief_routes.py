"""Private immutable briefs over exact retained geo files, with normal case ownership."""

# ruff: noqa: B008
from datetime import UTC, datetime

from fastapi import Depends, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Principal,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.geo_briefs import (
    CityBriefPreview,
    CityBriefRequest,
    CreateCityBriefWorkRequest,
)
from cpdi_contracts.workflows import WorkEvidence, WorkRevision


def register_geo_brief_routes(app, services, security):
    creator = security.require("case:create", resource_type="case")

    def closed(request):
        if request.query_params:
            raise ContractViolation(
                "Geographic commands accept no query parameters.", code="QUERY_PARAMETER_INVALID"
            )

    def require_scope(session, principal, body):
        from cpdi_contracts.geo_capabilities import geo_capability_id

        current = session.principals.get_principal(str(principal.principal_id))
        session.authorization.require(
            current,
            "case:create",
            ResourceRef(
                resource_type="case", resource_id="collection", tenant_id=principal.tenant_id
            ),
        )
        session.authorization.require(
            current,
            "geography:read",
            ResourceRef(
                resource_type="geography", resource_id="collection", tenant_id=principal.tenant_id
            ),
        )
        layers = {item.layer_id for item in body.selections}
        layers.update(layer for item in body.selections for layer in item.related_revisions)
        for layer in sorted(layers):
            session.source_operations.require_active(geo_capability_id(layer))

    def capture(body, principal, context):
        if services.city_geo is None:
            raise DependencyUnavailable("City geo layers unavailable.", code="GEO_LAYERS_DISABLED")
        with services.application_state.read(context) as session:
            require_scope(session, principal, body)
        try:
            snapshots = [services.city_geo.retained_snapshot(item) for item in body.selections]
            result = CityBriefPreview.build(
                body, snapshots, str(principal.tenant_id), str(principal.principal_id)
            )
        except ValueError as error:
            code = (
                "GEO_BRIEF_COMPARISON_INCOMPATIBLE"
                if "GEO_BRIEF_COMPARISON_INCOMPATIBLE" in str(error)
                else "GEO_BRIEF_INVALID"
            )
            raise ContractViolation(
                "Selected geographic results cannot form this brief.", code=code
            ) from None
        # Re-authorize after object I/O. The save repeats this under its write fence.
        with services.application_state.read(context) as session:
            require_scope(session, principal, body)
        return result

    @app.post(
        "/v1/geo-briefs/preview", response_model=CityBriefPreview, operation_id="geo_briefs.preview"
    )
    def preview(body: CityBriefRequest, request: Request, principal: Principal = Depends(creator)):
        closed(request)
        return capture(body, principal, security.read_context(request, principal))

    @app.post(
        "/v1/geo-briefs",
        response_model=WorkRevision,
        status_code=201,
        operation_id="geo_briefs.save",
    )
    def save(
        body: CreateCityBriefWorkRequest,
        request: Request,
        principal: Principal = Depends(creator),
        key: str = Depends(require_idempotency),
    ):
        closed(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        digest = canonical_json_hash({"action": "create", "body": body.model_dump(mode="json")})
        # A committed retry is recoverable even after its original files are pruned
        # or its source is withdrawn. The existing case authorization still applies.
        with services.application_state.read(context) as session:
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
        preview = capture(body.city_brief, principal, context)
        if preview.sha256 != body.preview_sha256:
            raise Conflict("Reviewed geographic preview changed.", code="GEO_BRIEF_PREVIEW_CHANGED")
        payload = preview.model_dump(mode="json")
        evidence = WorkEvidence(
            evidence_id=f"geo-brief-{preview.sha256}",
            kind="market",
            source_identity="geo:city-brief/1",
            source_revision=preview.sha256,
            payload=payload,
            sha256=canonical_json_hash(payload),
            complete=True,
            observed_at=datetime.now(UTC),
        )
        with services.application_state.write(context) as session:
            # Another same-key command may have committed during file reads.
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
            require_scope(session, principal, body.city_brief)
            return session.workflows.create(body, [evidence], context)
