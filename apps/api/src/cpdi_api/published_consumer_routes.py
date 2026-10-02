"""Exact selected published cells in an ordinary private market workflow."""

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
from cpdi_contracts.published_consumer import (
    CreatePublishedWorkRequest,
    PublishedBrief,
    PublishedBriefRequest,
    PublishedCatalog,
    PublishedCatalogQuery,
)
from cpdi_contracts.workflows import WorkEvidence, WorkRevision


def register_published_consumer_routes(app, services, security):
    creator = security.require("case:create", resource_type="case")

    def closed(request):
        if request.query_params:
            raise ContractViolation(
                "Consumer commands accept no query parameters.", code="QUERY_PARAMETER_INVALID"
            )

    def require_scope(session, principal):
        current = session.principals.get_principal(str(principal.principal_id))
        for permission, resource in (("case:create", "case"), ("entity:read", "entity")):
            session.authorization.require(
                current,
                permission,
                ResourceRef(
                    resource_type=resource, resource_id="collection", tenant_id=principal.tenant_id
                ),
            )
        session.source_operations.require_active("survey_reads")

    def capture(body, principal, context):
        if services.survey_reads is None:
            raise DependencyUnavailable("Published surveys unavailable.", code="SURVEYS_DISABLED")
        with services.application_state.read(context) as session:
            require_scope(session, principal)
        try:
            snapshot = services.survey_reads.published_snapshot(body)
            result = PublishedBrief.build(
                body, snapshot, str(principal.tenant_id), str(principal.principal_id)
            )
        except ValueError:
            raise DependencyUnavailable(
                "Selected published cells failed verification.", code="CONSUMER_BRIEF_CELLS_INVALID"
            ) from None
        with services.application_state.read(context) as session:
            require_scope(session, principal)
        return result

    @app.post(
        "/v1/published-consumer-briefs/catalog",
        response_model=PublishedCatalog,
        operation_id="published_consumer.catalog",
    )
    def catalog(
        body: PublishedCatalogQuery, request: Request, principal: Principal = Depends(creator)
    ):
        closed(request)
        context = security.read_context(request, principal)
        if services.survey_reads is None:
            raise DependencyUnavailable("Published surveys unavailable.", code="SURVEYS_DISABLED")
        with services.application_state.read(context) as session:
            require_scope(session, principal)
        try:
            result = services.survey_reads.published_catalog(body)
        except ValueError:
            raise DependencyUnavailable(
                "Published catalog failed verification.", code="PUBLISHED_CATALOG_INVALID"
            ) from None
        with services.application_state.read(context) as session:
            require_scope(session, principal)
        return result

    @app.post(
        "/v1/published-consumer-briefs/preview",
        response_model=PublishedBrief,
        operation_id="published_consumer.preview",
    )
    def preview(
        body: PublishedBriefRequest, request: Request, principal: Principal = Depends(creator)
    ):
        closed(request)
        return capture(body, principal, security.read_context(request, principal))

    @app.post(
        "/v1/published-consumer-briefs",
        response_model=WorkRevision,
        status_code=201,
        operation_id="published_consumer.save",
    )
    def save(
        body: CreatePublishedWorkRequest,
        request: Request,
        principal: Principal = Depends(creator),
        key: str = Depends(require_idempotency),
    ):
        closed(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        digest = canonical_json_hash({"action": "create", "body": body.model_dump(mode="json")})
        with services.application_state.read(context) as session:
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
        result = capture(body.published_brief, principal, context)
        if result.sha256 != body.preview_sha256:
            raise Conflict(
                "Reviewed published brief changed.", code="CONSUMER_BRIEF_PREVIEW_CHANGED"
            )
        payload = result.model_dump(mode="json")
        evidence = WorkEvidence(
            evidence_id=f"published-brief-{result.sha256}",
            kind="survey",
            source_identity="dane:published-consumer-brief/1",
            source_revision=result.sha256,
            payload=payload,
            sha256=canonical_json_hash(payload),
            complete=True,
            observed_at=datetime.now(UTC),
        )
        with services.application_state.write(context) as session:
            replay = session.workflows.operation(key, digest, context)
            if replay is not None:
                return replay
            require_scope(session, principal)
            return session.workflows.create(body, [evidence], context)
