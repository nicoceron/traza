"""One source refresh implementation shared by interactive and repeated work."""

import asyncio

import anyio
from starlette.concurrency import run_in_threadpool

from cpdi_api.organization_models import OrganizationScreening, ScreeningSourceCheck
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    PolicyRejected,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.screening_usage import screening_request_hash
from cpdi_contracts.workflows import RefreshWorkRequest, WorkEvidence


def screening_source_ids(work):
    """Resolve the selected sources from this exact retained revision, including replays."""
    from cpdi_contracts.workflow_policy import pinned_policy

    policy = pinned_policy(work.evidence)
    if policy is None:
        return ["OFAC_SDN", "UN_SECURITY_COUNCIL"]
    return [
        check.source_id
        for check in policy.content.checks
        if check.collection == "existing_reader" and check.requirement != "not_applicable"
    ]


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

    def _resolve(self, case_id, body, context):
        with self.state.read(context) as session:
            principal = session.principals.get_principal(context.principal_id)
            for action in ("entity:read", "case:write"):
                session.authorization.require(
                    principal,
                    action,
                    ResourceRef(
                        resource_type="case", resource_id=case_id, tenant_id=principal.tenant_id
                    ),
                )
            replay = session.workflows.operation(
                context.idempotency_key, screening_request_hash(case_id, body), context
            )
            return replay, session.workflows.get(case_id, context)

    def _validate(self, work, body):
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
        source_ids = screening_source_ids(work)
        if not source_ids:
            raise ContractViolation(
                "This policy has no automatic check selected.",
                code="WORK_POLICY_NO_AUTOMATIC_CHECKS",
            )
        if len(source_ids) != len(set(source_ids)) or not set(source_ids) <= {
            "OFAC_SDN",
            "UN_SECURITY_COUNCIL",
        }:
            raise ContractViolation(
                "Unsupported screening source scope.", code="WORK_POLICY_SOURCE_SCOPE_INVALID"
            )
        name = candidates[0].payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ContractViolation(
                "Selected subject has no usable name.", code="WORK_SCREENING_SCOPE_INVALID"
            )
        return source_ids

    async def _collect(self, work):
        selected = next(item for item in work.evidence if item.kind == "directory")
        from cpdi_contracts.workflow_policy import pinned_policy

        policy = pinned_policy(work.evidence)
        if policy is not None:
            source_ids = screening_source_ids(work)
            if not source_ids:
                raise ContractViolation(
                    "This policy has no automatic check selected.",
                    code="WORK_POLICY_NO_AUTOMATIC_CHECKS",
                )
            checks = [
                ScreeningSourceCheck.model_validate(check)
                for check in await self.organization_reads.screening_sources(
                    selected.payload["name"], source_ids
                )
            ]
            if [check.source_id for check in checks] != source_ids:
                raise ContractViolation(
                    "Screening sources differ from the selected policy.",
                    code="WORK_POLICY_SOURCE_SCOPE_INVALID",
                )
        else:
            checks = OrganizationScreening.model_validate(
                await self.organization_reads.screening(selected.payload["name"])
            ).checks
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
            for check in checks
        ]

        return evidence

    async def refresh(self, case_id, body: RefreshWorkRequest, context):
        """Shared refresh core; batch/watch own admission and accounting."""
        replay, work = await run_in_threadpool(self._resolve, case_id, body, context)
        if replay is not None:
            return replay
        self._validate(work, body)
        evidence = await self._collect(work)

        def persist():
            with self.state.write(context) as session:
                return session.workflows.capture_screening(case_id, body, evidence, context)

        return await run_in_threadpool(persist)

    def _transaction(self, context, method, *args, **kwargs):
        with self.state.write(context) as session:
            return getattr(session.screening_usage, method)(*args, context=context, **kwargs)

    def _operation(self, key, digest, context):
        with self.state.read(context) as session:
            return session.screening_usage.operation(key, digest, context)

    def _response(self, operation, context):
        if operation.work_revision is not None:
            with self.state.read(context) as session:
                return session.workflows.get(operation.case_id, context, operation.work_revision)
        if operation.state == "refused":
            refusal = operation.usage.refusal
            raise PolicyRejected(
                "The usage budget does not admit this check.",
                code=refusal.code,
                details=refusal.model_dump(mode="json"),
            )
        raise Conflict(
            "Screening requires reconciliation or a new explicit command.",
            code="SCREENING_OPERATION_" + operation.state.upper(),
            details={"operation": operation.model_dump(mode="json")},
        )

    async def interactive(self, case_id, body: RefreshWorkRequest, context, gate=None):
        # Existing accepted operations, including those created before metering,
        # replay before admission/capability checks and never fetch or bill again.
        replay, work = await run_in_threadpool(self._resolve, case_id, body, context)
        if replay is not None:
            return replay
        digest = screening_request_hash(case_id, body)
        prior = await run_in_threadpool(self._operation, context.idempotency_key, digest, context)
        if prior is not None:
            return await run_in_threadpool(self._response, prior, context)
        source_ids = self._validate(work, body)
        if gate is not None:
            await gate.require_async("organization_screening")
        operation, token = await run_in_threadpool(
            self._transaction, context, "begin", work, body, source_ids
        )
        if token is None:
            return await run_in_threadpool(self._response, operation, context)
        try:
            evidence = await self._collect(work)
            operation = await run_in_threadpool(
                self._transaction,
                context,
                "finish",
                context.idempotency_key,
                digest,
                token,
                body=body,
                evidence=evidence,
            )
        except asyncio.CancelledError:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(
                    self._transaction,
                    context,
                    "finish",
                    context.idempotency_key,
                    digest,
                    token,
                    cancelled=True,
                )
            raise
        except Exception as error:
            code = (
                error.to_error_detail().code
                if hasattr(error, "to_error_detail")
                else "SOURCE_REFRESH_FAILED"
            )
            await run_in_threadpool(
                self._transaction,
                context,
                "finish",
                context.idempotency_key,
                digest,
                token,
                error_code=code,
            )
            raise
        return await run_in_threadpool(self._response, operation, context)
