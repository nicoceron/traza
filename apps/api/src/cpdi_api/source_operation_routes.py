"""Steward-only source operations studio and meaning review over the runtime index."""

# ruff: noqa: B008
from datetime import UTC, datetime

from fastapi import Depends, Query, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_contracts import Conflict, ContractViolation, DependencyUnavailable, NotFound, Principal
from cpdi_contracts.source_incidents import (
    DirectoryProbeCommand,
    DirectorySchemaProbe,
    incident_snapshot,
)
from cpdi_contracts.source_operations import (
    CAPABILITY_BINDINGS,
    CapabilityDecision,
    CapabilityDecisionCommand,
    CapabilityDecisionPage,
    CapabilityDetail,
    CapabilityGate,
    CapabilityImpact,
    CapabilityOperations,
    CapabilityOperationsPage,
    CapabilityRuntime,
    MeaningContract,
    MeaningDecision,
    MeaningDecisionCommand,
    MeaningDetail,
    MeaningImpact,
    MeaningReview,
    MeaningReviewPage,
    capability_command_digest,
)

CAPABILITY = r"^[a-z_]{3,40}$"


def semantic_gate(runtime, decisions) -> CapabilityGate:
    """Meaning gate from the contracts a capability uses and the stewards' decisions."""

    def gate(state, code, detail):
        return CapabilityGate(gate="semantic", state=state, code=code, detail=detail)

    if runtime is None:
        return gate("not_evaluated", "SOURCE_INDEX_UNAVAILABLE", "Sin índice operativo.")
    used = [item for item in runtime.contracts if item.used]
    if not used:
        return gate(
            "attention",
            "NO_REVIEWED_CONTRACT",
            "Sin contrato de significado revisado; la proyección está fijada en el adaptador.",
        )
    if any(
        decisions.get(item.mapping_id) and decisions[item.mapping_id].decision == "reject"
        for item in used
    ):
        return gate("failed", "MEANING_REJECTED", "Un custodio rechazó un contrato usado.")
    if any(item.status in {"blocked", "rejected"} for item in used):
        return gate("failed", "CONTRACT_BLOCKED", "Un contrato usado está bloqueado en origen.")
    if any(
        decisions.get(item.mapping_id)
        and decisions[item.mapping_id].contract_sha256 != item.contract_sha256
        for item in used
    ):
        return gate(
            "attention",
            "MEANING_CHANGED_SINCE_REVIEW",
            "Un contrato cambió desde su última revisión.",
        )
    if any(item.mapping_id not in decisions for item in used):
        return gate(
            "attention",
            "NO_STEWARD_DECISION",
            "Contrato revisado en código; sin decisión registrada de un custodio.",
        )
    return gate("passed", "STEWARD_APPROVED", "Contratos usados aprobados por un custodio.")


def register_source_operation_routes(app, services, security):
    operator = security.require("source:operate", resource_type="source_capability")
    steward = security.require("semantics:review", resource_type="source_meaning_contract")

    def query(request, allowed=()):
        if set(request.query_params) - set(allowed) or len(
            request.query_params.multi_items()
        ) != len(request.query_params):
            raise ContractViolation("Unknown operations query.", code="SOURCE_QUERY_INVALID")

    def read(request, principal):
        return security.read_context(request, principal, purpose_code="source_operations")

    def binding(capability_id):
        if capability_id not in CAPABILITY_BINDINGS:
            raise NotFound("Capability not found.", code="CAPABILITY_NOT_FOUND")
        return CAPABILITY_BINDINGS[capability_id]

    def runtime(capability_id):
        index = services.source_operations
        if index is None:
            return None, "SOURCE_INDEX_UNAVAILABLE"
        try:
            value = CapabilityRuntime.model_validate(index.capability(capability_id))
        except (ValidationError, ContractViolation, OSError, ValueError):
            return None, "SOURCE_INDEX_INVALID"
        if value.capability_id != capability_id:
            return None, "SOURCE_INDEX_INVALID"
        return value, None

    def contracts():
        index = services.source_operations
        if index is None:
            raise DependencyUnavailable(
                "The source operations index is not configured.",
                code="SOURCE_INDEX_UNAVAILABLE",
            )
        try:
            return index.ontology_version(), [
                MeaningContract.model_validate(item) for item in index.meaning_contracts()
            ]
        except (ValidationError, OSError, ValueError):
            raise DependencyUnavailable(
                "The source operations index failed verification.", code="SOURCE_INDEX_INVALID"
            ) from None

    def operations(capability_id, session, context) -> CapabilityOperations:
        value, error = runtime(capability_id)
        decisions = session.source_operations.meaning_decisions(context, "source:operate")
        return CapabilityOperations(
            binding=binding(capability_id),
            serving=session.source_operations.serving_state(capability_id),
            runtime=value,
            runtime_error=error,
            semantic_gate=semantic_gate(value, decisions),
        )

    @app.get(
        "/v1/source-operations/capabilities",
        response_model=CapabilityOperationsPage,
        operation_id="source_operations.capabilities",
    )
    def capabilities(request: Request, principal: Principal = Depends(operator)):
        query(request)
        context = read(request, principal)
        with services.application_state.read(context) as session:
            items = [operations(item, session, context) for item in CAPABILITY_BINDINGS]
        return CapabilityOperationsPage(
            items=items,
            index_available=services.source_operations is not None,
            generated_at=datetime.now(UTC),
        )

    @app.get(
        "/v1/source-operations/capabilities/{capability_id}",
        response_model=CapabilityDetail,
        operation_id="source_operations.capability",
    )
    def capability(
        request: Request,
        capability_id: str,
        principal: Principal = Depends(operator),
    ):
        query(request)
        context = read(request, principal)
        with services.application_state.read(context) as session:
            base = operations(capability_id, session, context)
            decisions = session.source_operations.decisions(capability_id, context, limit=10)
            impact = session.source_operations.impact(context, capability_id)
            incidents = session.source_incidents.active(capability_id)
        target = binding(capability_id)
        counts, sample, capped = impact if impact is not None else (None, [], False)
        return CapabilityDetail(
            **base.model_dump(),
            decisions=decisions.items,
            schema_incidents=incidents,
            schema_incident_snapshot_sha256=incident_snapshot(incidents),
            impact=CapabilityImpact(
                capability_id=capability_id,
                surfaces=target.surfaces,
                evidence_kinds=target.evidence_kinds,
                watches_depend=target.watches_depend,
                unaffected_capabilities=[
                    item for item in CAPABILITY_BINDINGS if item != capability_id
                ],
                tenant_work="visible" if impact is not None else "requires_case_read",
                tenant_cases=counts["case"] if counts else None,
                tenant_reports=counts["report"] if counts else None,
                tenant_watches=counts["watch"] if counts else None,
                tenant_counts_capped=capped,
                tenant_sample=sample,
            ),
        )

    @app.get(
        "/v1/source-operations/capabilities/{capability_id}/decisions",
        response_model=CapabilityDecisionPage,
        operation_id="source_operations.decisions",
    )
    def decisions(
        request: Request,
        capability_id: str,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(operator),
    ):
        query(request, {"before", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.source_operations.decisions(
                capability_id, context, before=before, limit=limit
            )

    @app.post(
        "/v1/source-operations/capabilities/{capability_id}/decisions",
        response_model=CapabilityDecision,
        operation_id="source_operations.decide",
    )
    async def decide(
        request: Request,
        capability_id: str,
        body: CapabilityDecisionCommand,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        binding(capability_id)
        context = security.mutation_context(
            request, principal, key, purpose_code="source_operations"
        )

        def resolve_or_snapshot():
            with services.application_state.read(context) as session:
                try:
                    return session.source_operations.operation(
                        key, capability_command_digest(capability_id, body), context
                    ), []
                except NotFound as error:
                    if error.to_error_detail().code != "SOURCE_OPERATION_NOT_FOUND":
                        raise
                return None, session.source_incidents.active(capability_id)

        replay, incidents = await run_in_threadpool(resolve_or_snapshot)
        if replay is not None:
            return replay
        proof = None
        if body.action == "restore" and incidents:
            if body.incident_snapshot_sha256 != incident_snapshot(incidents):
                raise Conflict("Incident set changed; reload.", code="CAPABILITY_INCIDENT_CHANGED")
            if services.source_operations is None or not hasattr(
                services.source_operations, "revalidate_schema"
            ):
                raise ContractViolation(
                    "Fresh schema verification unavailable.",
                    code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                )
            try:
                if capability_id == "company_directory":
                    proof = await services.source_operations.revalidate_schema(
                        capability_id, incidents, context=context
                    )
                else:
                    proof = await services.source_operations.revalidate_schema(
                        capability_id, incidents
                    )
            except (ContractViolation, OSError, ValueError, TimeoutError):
                raise DependencyUnavailable(
                    "Schema verification did not pass; serving remains closed.",
                    code="CAPABILITY_SCHEMA_PROBE_FAILED",
                ) from None
        # Evidence is re-derived server-side; customer input cannot supply a probe.
        value, _error = await run_in_threadpool(runtime, capability_id)

        def commit():
            with services.application_state.write(context) as session:
                if capability_id == "dane_profiles" and body.action == "restore":
                    services.source_operations.confirm_profile_restore(value)
                current = session.source_operations.meaning_decisions(context, "source:operate")
                gates = [*(value.gates if value else []), semantic_gate(value, current)]
                if proof is not None:
                    if proof.geo_current is not None:
                        services.source_operations.confirm_geo_restore(proof)
                    gates = [gate for gate in gates if gate.gate != "schema"] + [
                        CapabilityGate(
                            gate="schema",
                            state="passed",
                            code="GEO_RETAINED_REVISION_VERIFIED"
                            if proof.geo_current is not None
                            else "INCIDENT_SCHEMAS_REVALIDATED",
                            detail="Archivos afectados y revisión actual verificados."
                            if proof.geo_current is not None
                            else "Esquemas afectados verificados de nuevo para estos incidentes.",
                        )
                    ]
                return session.source_operations.decide(
                    capability_id,
                    body,
                    context,
                    gates=gates,
                    index_sha256=value.index_sha256 if value else None,
                    schema_proof=proof,
                )

        return await run_in_threadpool(commit)

    @app.post(
        "/v1/source-operations/company-directory/schema-probes",
        response_model=DirectorySchemaProbe,
        operation_id="source_operations.directory_schema_probe",
    )
    async def directory_schema_probe(
        request: Request,
        body: DirectoryProbeCommand,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        if services.source_operations is None or not hasattr(
            services.source_operations, "probe_directory_schema"
        ):
            raise DependencyUnavailable(
                "Directory schema probing is unavailable.", code="SOURCE_MONITOR_UNAVAILABLE"
            )
        context = security.mutation_context(
            request, principal, key, purpose_code="source_operations"
        )
        return await services.source_operations.probe_directory_schema(context)

    @app.get(
        "/v1/source-operations/company-directory/schema-probes/{key}",
        response_model=DirectorySchemaProbe,
        operation_id="source_operations.directory_schema_probe_receipt",
    )
    def directory_schema_probe_receipt(
        request: Request,
        key: str,
        principal: Principal = Depends(operator),
    ):
        query(request)
        with services.application_state.read(read(request, principal)) as session:
            return session.source_probes.read(key, read(request, principal))

    @app.post(
        "/v1/source-operations/company-directory/schema-probes/{operation_key}/reconcile",
        response_model=DirectorySchemaProbe,
        operation_id="source_operations.directory_schema_probe_reconcile",
    )
    def directory_schema_probe_reconcile(
        request: Request,
        operation_key: str,
        body: DirectoryProbeCommand,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        if key != operation_key:
            raise ContractViolation(
                "Probe operation key changed.", code="SOURCE_PROBE_KEY_MISMATCH"
            )
        context = security.mutation_context(
            request, principal, key, purpose_code="source_operations"
        )
        with services.application_state.write(context) as session:
            return session.source_probes.reconcile(operation_key, context)

    @app.get(
        "/v1/source-operations/meaning",
        response_model=MeaningReviewPage,
        operation_id="source_operations.meaning",
    )
    def meaning(request: Request, principal: Principal = Depends(steward)):
        query(request)
        version, items = contracts()
        context = read(request, principal)
        with services.application_state.read(context) as session:
            current = session.source_operations.meaning_decisions(context)
        return MeaningReviewPage(
            items=[review(item, current.get(item.mapping_id)) for item in items],
            ontology_version=version,
            generated_at=datetime.now(UTC),
        )

    def review(contract, decision) -> MeaningReview:
        return MeaningReview(
            contract=contract,
            decision=decision,
            decision_state="undecided"
            if decision is None
            else "stale"
            if decision.contract_sha256 != contract.contract_sha256
            else "approved"
            if decision.decision == "approve"
            else "rejected",
        )

    def contract_for(mapping_id):
        _version, items = contracts()
        found = next((item for item in items if item.mapping_id == mapping_id), None)
        if found is None:
            raise NotFound("Meaning contract not found.", code="MEANING_CONTRACT_NOT_FOUND")
        return found

    @app.get(
        "/v1/source-operations/meaning/contract",
        response_model=MeaningDetail,
        operation_id="source_operations.meaning_contract",
    )
    def meaning_contract(
        request: Request,
        mapping_id: str = Query(min_length=1, max_length=300),
        principal: Principal = Depends(steward),
    ):
        query(request, {"mapping_id"})
        contract = contract_for(mapping_id)
        raw = services.source_operations.raw_contract(mapping_id)
        context = read(request, principal)
        with services.application_state.read(context) as session:
            decision = session.source_operations.meaning_decision(mapping_id, context)
            history = session.source_operations.meaning_history(mapping_id, context)
            serving = [session.source_operations.serving_state(item) for item in contract.used_by]
            impacts = [session.source_operations.impact(context, item) for item in contract.used_by]
        visible = all(item is not None for item in impacts)
        return MeaningDetail(
            **review(contract, decision).model_dump(),
            raw_contract=raw,
            history=history.items,
            impact=MeaningImpact(
                mapping_id=mapping_id,
                used_by=contract.used_by,
                reject_blocks=contract.used_by,
                serving=serving,
                tenant_work="visible" if visible else "requires_case_read",
                tenant_cases=sum(item[0]["case"] for item in impacts) if visible else None,
                tenant_reports=sum(item[0]["report"] for item in impacts) if visible else None,
                tenant_watches=sum(item[0]["watch"] for item in impacts) if visible else None,
                tenant_counts_capped=visible and any(item[2] for item in impacts),
            ),
        )

    @app.post(
        "/v1/source-operations/meaning/decisions",
        response_model=MeaningDecision,
        operation_id="source_operations.meaning_decide",
    )
    def meaning_decide(
        request: Request,
        body: MeaningDecisionCommand,
        principal: Principal = Depends(steward),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        contract = contract_for(body.mapping_id)
        context = security.mutation_context(
            request, principal, key, purpose_code="source_operations"
        )
        with services.application_state.write(context) as session:
            return session.source_operations.decide_meaning(body, context, contract=contract)

    @app.get(
        "/v1/source-operation-receipts/{key}",
        response_model=CapabilityDecision | MeaningDecision,
        operation_id="source_operations.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(security.principal_dependency()),
    ):
        query(request, {"request_sha256"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.source_operations.operation(key, request_sha256, context)
