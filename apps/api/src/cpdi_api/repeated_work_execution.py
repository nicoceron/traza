"""P20 runs bounded refresh commands; P05 remains the only state writer."""

from starlette.concurrency import run_in_threadpool

from cpdi_api.organization_models import ScreeningSourceCheck
from cpdi_api.workflow_screening import ScreeningRefreshService, screening_source_ids
from cpdi_contracts import Conflict, ContractViolation, PolicyRejected, canonical_json_hash
from cpdi_contracts.repeated_work import Batch, ExecuteBatch, RefreshResult, SnapshotCollection
from cpdi_contracts.usage import UsageRefusal
from cpdi_contracts.workflows import RefreshWorkRequest


def _failure_code(error):
    # A capability stopped by an operator keeps its explicit reason in the receipt.
    if isinstance(error, ContractViolation):
        code = error.to_error_detail().code
        if code.startswith("CAPABILITY_"):
            return code
    return "SOURCE_REFRESH_FAILED"


class RepeatedWorkService:
    def __init__(self, application_state, organization_reads, gate=None):
        self.state = application_state
        self.screening = ScreeningRefreshService(application_state, organization_reads)
        self.gate = gate

    def gated(self, organization_reads, gate):
        """The same service reading through the serving capability gate."""
        return RepeatedWorkService(self.state, organization_reads, gate)

    async def refresh(self, claim, context):
        context = context.model_copy(update={"idempotency_key": claim.operation_key})
        work = await self.screening.refresh(
            claim.case_id, RefreshWorkRequest(expected_revision=claim.case_revision), context
        )
        if work.content.scope.policy_version != claim.policy_version:
            raise ContractViolation("Review policy changed.", code="REPEAT_POLICY_CHANGED")
        subjects = [item for item in work.evidence if item.kind == "directory"]
        if len(subjects) != 1:
            raise ContractViolation("Refresh subject changed.", code="REPEAT_RESULT_SCOPE")
        # Policy changes retain historical observations. Only the selected sources
        # for this exact refreshed revision belong to this attempt's accounting.
        retained = {
            item.source_identity: item for item in work.evidence if item.kind == "screening"
        }
        identities = [
            f"{subjects[0].source_identity}:{source}" for source in screening_source_ids(work)
        ]
        if not identities or any(identity not in retained for identity in identities):
            raise ContractViolation("Refresh scope is incomplete.", code="REPEAT_RESULT_SCOPE")
        observations = [retained[identity] for identity in identities]
        collections = []
        checks = []
        for item in observations:
            check = ScreeningSourceCheck.model_validate(item.payload["check"])
            checks.append(check)
            records = {}
            # The same source listing may match its primary name and aliases.
            # Group before hashing so result order cannot create a false change.
            for candidate in check.candidates:
                records.setdefault(candidate.listing_id, []).append(
                    candidate.model_dump(mode="json")
                )
            collections.append(
                SnapshotCollection(
                    source_identity=item.source_identity,
                    comparison_key=canonical_json_hash(
                        {
                            "subject": item.payload["subject_id"],
                            "name": item.payload["subject_name"],
                            "source": check.source_id,
                            "normalization": check.normalization_version,
                            "not_checked": sorted(check.not_checked),
                            "aliases_complete": check.aliases_complete,
                        }
                    ),
                    revision=item.source_revision,
                    complete=item.complete,
                    accepted=check.status in {"matched", "no_name_candidate"},
                    records={
                        identity: canonical_json_hash(sorted(rows, key=canonical_json_hash))
                        for identity, rows in records.items()
                    },
                )
            )
        return RefreshResult(
            case_id=work.case_id,
            case_revision=work.revision,
            observed_at=max(check.checked_at for check in checks),
            policy_version=claim.policy_version,
            collections=collections,
            shared_reuse=all(check.cache_status == "reused" for check in checks),
            source_calls=sum(check.cache_status == "fetched" for check in checks),
        )

    def _transaction(self, context, method, *args):
        with self.state.write(context) as session:
            return getattr(session.repeated_work, method)(*args, context)

    def _read(self, context, method, identity):
        with self.state.read(context) as session:
            return getattr(session.repeated_work, method)(identity, context)

    async def _run(self, identity, context, *, watch, max_items=10):
        claim_method = "claim_watch" if watch else "claim_execution_item"
        complete_method = "complete_watch" if watch else "complete_execution_item"
        if watch and self.gate is not None:
            # A stopped capability refuses before any unit is admitted or claimed.
            await self.gate.require_async("organization_screening")
        refusal, completed = None, 0
        for _ in range(1 if watch else max_items):
            claim = await run_in_threadpool(self._transaction, context, claim_method, identity)
            if isinstance(claim, Batch):
                return claim
            if claim is None:
                break
            if isinstance(claim, UsageRefusal):
                refusal = claim
                break
            try:
                result = await self.refresh(claim, context)
            except Exception as error:
                await run_in_threadpool(
                    self._transaction,
                    context,
                    complete_method,
                    claim,
                    None,
                    _failure_code(error),
                )
            else:
                await run_in_threadpool(
                    self._transaction, context, complete_method, claim, result, None
                )
            completed += 1
        value = await run_in_threadpool(
            self._read, context, "watch" if watch else "batch", identity
        )
        if refusal is not None:
            # The refusal receipt is committed; remaining items stay pending, unexpanded.
            raise PolicyRejected(
                "The usage budget does not admit another run.",
                code=refusal.code,
                details={**refusal.model_dump(mode="json"), "attempts_in_this_run": completed},
            )
        return value

    async def execute_batch(self, batch_id, context, *, max_items=10, expected_version=None):
        if not 1 <= max_items <= 10:
            raise ContractViolation("Batch execution is bounded.", code="BATCH_EXECUTION_LIMIT")
        if self.gate is not None:
            await self.gate.require_async("organization_screening")
        execution = await run_in_threadpool(
            self._transaction,
            context,
            "begin_batch_execution",
            batch_id,
            ExecuteBatch(max_items=max_items, expected_version=expected_version),
        )
        if isinstance(execution, Batch):
            return execution
        try:
            return await self._run(batch_id, context, watch=False, max_items=max_items)
        except Conflict as error:
            if error.to_error_detail().code not in {
                "REPEAT_VERSION_CONFLICT",
                "REPEAT_LEASE_CONFLICT",
                "REPEAT_LEASE_EXPIRED",
            }:
                raise
            return await run_in_threadpool(
                self._transaction, context, "stop_batch_execution", batch_id
            )

    async def execute_watch(self, watch_id, context):
        return await self._run(watch_id, context, watch=True)
