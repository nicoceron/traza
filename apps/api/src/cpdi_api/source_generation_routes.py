"""Closed Supersociedades directory generation commands; no arbitrary source execution."""

# ruff: noqa: B008
from typing import Literal

from fastapi import Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, DependencyUnavailable, Principal
from cpdi_contracts.source_generations import (
    Digest,
    GenerationPreview,
    GenerationPromotionCommand,
    GenerationPromotionReceipt,
    GenerationPromotionResult,
    SourceGeneration,
    SourceGenerationPage,
)


class EmptyStageCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReconcileGenerationCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_sha256: Digest


def register_source_generation_routes(app, services, security):
    operator = security.require("source:operate", resource_type="source_capability")
    base = "/v1/source-generations"

    def service(request, allowed=()):
        if set(request.query_params) - set(allowed) or len(
            request.query_params.multi_items()
        ) != len(request.query_params):
            raise ContractViolation("Unknown generation query.", code="SOURCE_QUERY_INVALID")
        if services.source_generations is None:
            raise DependencyUnavailable(
                "Generation lifecycle unavailable.", code="SOURCE_GENERATIONS_UNAVAILABLE"
            )
        return services.source_generations

    def read(request, principal):
        return security.read_context(request, principal, purpose_code="source_operations")

    def mutation(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="source_operations")

    @app.get(base, response_model=SourceGenerationPage, operation_id="source_generations.list")
    def listing(
        request: Request,
        before: str | None = Query(None, pattern=r"^generation-[a-f0-9]{64}$"),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(operator),
    ):
        return service(request, {"before", "limit"}).page(
            read(request, principal), before=before, limit=limit
        )

    @app.post(
        base + "/stage-retained",
        response_model=SourceGeneration,
        operation_id="source_generations.stage",
    )
    def stage(
        request: Request,
        body: EmptyStageCommand,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        return service(request).stage_retained(mutation(request, principal, key))

    @app.get(
        base + "/{generation_id}/preview",
        response_model=GenerationPreview,
        operation_id="source_generations.preview",
    )
    def preview(
        request: Request,
        generation_id: str,
        action: Literal["promote", "rollback"] = Query("promote"),
        principal: Principal = Depends(operator),
    ):
        return service(request, {"action"}).preview(generation_id, action, read(request, principal))

    @app.post(
        base + "/promotions",
        response_model=GenerationPromotionResult,
        operation_id="source_generations.promote",
    )
    def promote(
        request: Request,
        body: GenerationPromotionCommand,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        return service(request).promote(body, mutation(request, principal, key))

    @app.get(
        "/v1/source-generation-operations/{operation_key}",
        response_model=GenerationPromotionReceipt,
        operation_id="source_generations.operation",
    )
    def operation(
        request: Request,
        operation_key: str,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(operator),
    ):
        return service(request, {"request_sha256"}).operation(
            operation_key, request_sha256, read(request, principal)
        )

    @app.post(
        "/v1/source-generation-operations/{operation_key}/reconcile",
        response_model=GenerationPromotionResult,
        operation_id="source_generations.reconcile",
    )
    def reconcile(
        request: Request,
        operation_key: str,
        body: ReconcileGenerationCommand,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        return service(request).reconcile(
            operation_key, body.request_sha256, mutation(request, principal, key)
        )
