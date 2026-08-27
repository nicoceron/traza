"""Optional dlt bridge constrained to P01 ParsedBatch contracts."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping

from cpdi_contracts import (
    ContractViolation,
    DltExtractionPlan,
    ParsedBatch,
    RunContext,
    UnsupportedResource,
)

type DltExecutor = Callable[[DltExtractionPlan, RunContext], Iterable[ParsedBatch]]


class DltAdapter:
    def __init__(
        self,
        enabled_resources: Mapping[str, frozenset[str]] | None = None,
        executor: DltExecutor | None = None,
    ) -> None:
        self._enabled = dict(enabled_resources or {})
        self._executor = executor

    def is_enabled_for(self, source_system_id: str, resource_kind: str) -> bool:
        return resource_kind in self._enabled.get(str(source_system_id), frozenset())

    def execute(self, plan: DltExtractionPlan, context: RunContext) -> Iterator[ParsedBatch]:
        if self._executor is None:
            raise UnsupportedResource(
                "The optional dlt adapter is not configured.", code="DLT_DISABLED"
            )
        if context.dry_run:
            raise ContractViolation("A dry-run context cannot execute dlt.", code="DRY_RUN_NETWORK")
        for parsed in self._executor(plan, context):
            if parsed.contract.contract_id != plan.table_contract.contract_id:
                raise ContractViolation(
                    "dlt emitted the wrong table contract.", code="DLT_CONTRACT_MISMATCH"
                )
            if parsed.lineage.source_revision_id != plan.source_revision_id:
                raise ContractViolation(
                    "dlt emitted the wrong source lineage.", code="DLT_LINEAGE_MISMATCH"
                )
            yield parsed


__all__ = ["DltAdapter"]
