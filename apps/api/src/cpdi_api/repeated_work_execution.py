"""P20 runs bounded refresh commands; P05 remains the only state writer."""

from starlette.concurrency import run_in_threadpool

from cpdi_api.organization_models import ScreeningSourceCheck
from cpdi_api.workflow_screening import ScreeningRefreshService
from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.repeated_work import RefreshResult, SnapshotCollection
from cpdi_contracts.workflows import RefreshWorkRequest


class RepeatedWorkService:
    def __init__(self, application_state, organization_reads):
        self.state = application_state
        self.screening = ScreeningRefreshService(application_state, organization_reads)

    async def refresh(self, claim, context):
        context = context.model_copy(update={"idempotency_key": claim.operation_key})
        work = await self.screening.refresh(
            claim.case_id, RefreshWorkRequest(expected_revision=claim.case_revision), context
        )
        if work.content.scope.policy_version != claim.policy_version:
            raise ContractViolation("Review policy changed.", code="REPEAT_POLICY_CHANGED")
        observations = [item for item in work.evidence if item.kind == "screening"]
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

    async def _run(self, identity, context, *, watch):
        claim_method = "claim_watch" if watch else "claim_item"
        complete_method = "complete_watch" if watch else "complete_item"
        for _ in range(1 if watch else 10):
            claim = await run_in_threadpool(self._transaction, context, claim_method, identity)
            if claim is None:
                break
            try:
                result = await self.refresh(claim, context)
            except Exception:
                await run_in_threadpool(
                    self._transaction,
                    context,
                    complete_method,
                    claim,
                    None,
                    "SOURCE_REFRESH_FAILED",
                )
            else:
                await run_in_threadpool(
                    self._transaction, context, complete_method, claim, result, None
                )
        return await run_in_threadpool(self._read, context, "watch" if watch else "batch", identity)

    async def execute_batch(self, batch_id, context):
        return await self._run(batch_id, context, watch=False)

    async def execute_watch(self, watch_id, context):
        return await self._run(watch_id, context, watch=True)
