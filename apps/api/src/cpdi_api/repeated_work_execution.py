"""P20 runs bounded refresh commands; P05 remains the only state writer."""

from starlette.concurrency import run_in_threadpool

from cpdi_api.workflow_screening import ScreeningRefreshService
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    NotFound,
    PolicyRejected,
)
from cpdi_contracts.repeated_work import Batch, ExecuteBatch
from cpdi_contracts.usage import UsageRefusal
from cpdi_contracts.workflow_policy import refresh_sources


def _failure_code(error):
    # A capability stopped by an operator keeps its explicit reason in the receipt.
    if isinstance(error, ContractViolation):
        code = error.to_error_detail().code
        if code.startswith("CAPABILITY_"):
            return code
    return "SOURCE_REFRESH_FAILED"


class RepeatedWorkService:
    def __init__(self, application_state, organization_reads, gate=None, company_directory=None):
        self.state = application_state
        self.screening = ScreeningRefreshService(application_state, organization_reads)
        self.gate = gate
        self.directory = company_directory

    def gated(self, organization_reads, gate, company_directory=None):
        """The same service reading through the serving capability gate."""
        return RepeatedWorkService(self.state, organization_reads, gate, company_directory)

    async def refresh(self, claim, context):
        """Collect outside SQLite. P05 alone accepts the result under its current lease."""

        def resolve():
            with self.state.read(context) as session:
                return session.repeated_work.refresh_input(claim, context)

        work, legacy = await run_in_threadpool(resolve)
        if legacy:
            return [], None
        public, private = refresh_sources(work)
        evidence = await self.screening._collect(work) if public else []
        subject = None
        if private:
            if self.directory is None:
                raise DependencyUnavailable(
                    "Directory unavailable.", code="COMPANY_DIRECTORY_DISABLED"
                )
            selected = next(item for item in work.evidence if item.kind == "directory")
            try:
                candidate = await run_in_threadpool(
                    self.directory.lookup_candidate, selected.source_identity
                )
            except NotFound:
                raise Conflict(
                    "Refresh the selected directory observation.",
                    code="PRIVATE_LIST_SUBJECT_MISMATCH",
                ) from None
            subject = {key: candidate[key] for key in ("candidate_id", "name", "nit_base")}
        return evidence, subject

    async def _preflight(self, identity, context, *, watch, max_items=10):
        if self.gate is None:
            return

        def required():
            with self.state.read(context) as session:
                scopes = session.repeated_work.refresh_scopes(
                    identity, context, watch=watch, max_items=max_items
                )
                return any(public for public, _ in scopes), any(private for _, private in scopes)

        public, private = await run_in_threadpool(required)
        if public:
            await self.gate.require_async("organization_screening")
        if private:
            await self.gate.require_async("company_directory")

    def _transaction(self, context, method, *args):
        with self.state.write(context) as session:
            return getattr(session.repeated_work, method)(*args, context)

    def _read(self, context, method, identity):
        with self.state.read(context) as session:
            return getattr(session.repeated_work, method)(identity, context)

    async def _run(self, identity, context, *, watch, max_items=10):
        claim_method = "claim_watch" if watch else "claim_execution_item"
        complete_method = "complete_watch" if watch else "complete_execution_item"
        if watch:
            await self._preflight(identity, context, watch=True)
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
                evidence, subject = await self.refresh(claim, context)
                await run_in_threadpool(
                    self._transaction, context, "complete_refresh", claim, evidence, subject
                )
            except Exception as error:
                await run_in_threadpool(
                    self._transaction,
                    context,
                    complete_method,
                    claim,
                    None,
                    _failure_code(error),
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

    def _execution_replay(self, batch_id, request, context):
        with self.state.read(context) as session:
            return session.repeated_work.execution_replay(batch_id, request, context)

    async def execute_batch(self, batch_id, context, *, max_items=10, expected_version=None):
        if not 1 <= max_items <= 10:
            raise ContractViolation("Batch execution is bounded.", code="BATCH_EXECUTION_LIMIT")
        request = ExecuteBatch(max_items=max_items, expected_version=expected_version)

        retained = await run_in_threadpool(self._execution_replay, batch_id, request, context)
        if retained is not None:
            return retained
        await self._preflight(batch_id, context, watch=False, max_items=max_items)
        execution = await run_in_threadpool(
            self._transaction,
            context,
            "begin_batch_execution",
            batch_id,
            request,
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
