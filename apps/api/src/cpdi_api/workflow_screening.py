"""One source refresh implementation shared by interactive and repeated work."""

from starlette.concurrency import run_in_threadpool

from cpdi_api.organization_models import OrganizationScreening
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.workflows import RefreshWorkRequest, WorkEvidence


def _evidence(kind, identity, revision, payload, *, complete, observed_at):
    return WorkEvidence(
        evidence_id=f"we-{canonical_json_hash([kind, identity])}",
        kind=kind,
        source_identity=identity,
        source_revision=revision,
        payload=payload,
        sha256=canonical_json_hash(payload),
        complete=complete,
        observed_at=observed_at,
    )


class ScreeningRefreshService:
    def __init__(self, state, organization_reads):
        self.state = state
        self.organization_reads = organization_reads

    async def refresh(self, case_id, body: RefreshWorkRequest, context):
        key = context.idempotency_key

        def resolve():
            with self.state.read(context) as session:
                principal = session.principals.get_principal(context.principal_id)
                session.authorization.require(
                    principal,
                    "entity:read",
                    ResourceRef(
                        resource_type="case", resource_id=case_id, tenant_id=principal.tenant_id
                    ),
                )
                session.authorization.require(
                    principal,
                    "case:write",
                    ResourceRef(
                        resource_type="case", resource_id=case_id, tenant_id=principal.tenant_id
                    ),
                )
                replay = session.workflows.operation(
                    key,
                    canonical_json_hash(
                        {"action": f"screening:{case_id}", "body": body.model_dump(mode="json")}
                    ),
                    context,
                )
                return replay, session.workflows.get(case_id, context)

        replay, work = await run_in_threadpool(resolve)
        if replay is not None:
            return replay
        if work.revision != body.expected_revision:
            raise Conflict("Workflow changed before refresh.", code="VERSION_CONFLICT")
        if work.kind != "relationship":
            raise ContractViolation(
                "Screening needs an explicit relationship subject.",
                code="WORK_SCREENING_SCOPE_INVALID",
            )
        candidates = [e for e in work.evidence if e.kind == "directory"]
        if len(candidates) != 1 or self.organization_reads is None:
            raise DependencyUnavailable(
                "Selected subject or screening unavailable.", code="ORGANIZATION_READS_DISABLED"
            )
        selected = candidates[0]
        result = OrganizationScreening.model_validate(
            await self.organization_reads.screening(selected.payload["name"])
        )
        evidence = [
            _evidence(
                "screening",
                f"{selected.source_identity}:{check.source_id}",
                check.list_version or "unavailable",
                {
                    "subject_id": selected.source_identity,
                    "subject_name": selected.payload["name"],
                    "check": check.model_dump(mode="json"),
                },
                complete=check.status in {"matched", "no_name_candidate"} and not check.truncated,
                observed_at=check.checked_at,
            )
            for check in result.checks
        ]

        def persist():
            with self.state.write(context) as session:
                return session.workflows.capture_screening(case_id, body, evidence, context)

        return await run_in_threadpool(persist)
