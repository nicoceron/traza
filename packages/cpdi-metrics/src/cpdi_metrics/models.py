"""Internal immutable metric, entity, and execution records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol

import pyarrow as pa

from cpdi_contracts import (
    ColumnContract,
    EntityDetail,
    EvidenceRef,
    LakeSnapshotRef,
    MetricVersion,
    QueryLimits,
)


@dataclass(frozen=True)
class EntityIndexRecord:
    detail: EntityDetail
    normalized_names: tuple[str, ...]
    identifier_tokens: Mapping[str, tuple[str, ...]]
    review_status: Literal["approved", "source_asserted"] = "approved"


@dataclass(frozen=True)
class MetricPolicy:
    """Immutable producer policy for one metric version.

    ``policy_id`` and the availability/source fields are producer metadata.  A
    source-pending policy is still useful to downstream composition because it
    describes the exact execution contract without pretending that a gold
    snapshot exists.
    """

    approval_status: Literal["draft", "approved", "retired"]
    normalized_query: str
    result_columns: tuple[ColumnContract, ...]
    limits: QueryLimits
    comparability_group: str | None
    period_semantics: Literal["instant", "period", "cumulative", "stock"]
    unit: str
    support_count_column: str | None = None
    suppression_threshold: int | None = None
    suppressed_value_columns: tuple[str, ...] = ()
    quality_policy: Literal["pass_only", "allow_warnings", "allow_stale"] = "pass_only"
    policy_id: str = ""
    availability_status: Literal[
        "available", "source_pending", "partially_available", "unavailable"
    ] = "available"
    availability_reason: str = ""
    source_requirements: tuple[str, ...] = ()
    geography_semantics: str = ""
    coverage_notes: tuple[str, ...] = ()
    personal_row_policy: Literal["reject"] = "reject"


@dataclass(frozen=True)
class MetricInputBinding:
    source_snapshots: tuple[LakeSnapshotRef, ...]
    source_revision_ids: tuple[str, ...]
    geography_version_id: str | None
    source_contract_ids: tuple[str, ...] = ()
    quality_statuses: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class MetricExecutionOutput:
    query_execution_id: str
    table: pa.Table
    evidence: tuple[EvidenceRef, ...]
    bytes_processed: int | None = None


@dataclass(frozen=True)
class MetricObservation:
    metric_version_id: str
    geography_version_id: str | None
    entity_id: str | None
    observation_start: date | None
    observation_end: date | None
    value: str | int | float | bool | None
    unit: str
    estimate_status: str
    source_revision_ids: tuple[str, ...]
    query_artifact_id: str
    query_result_hash: str
    quality_status: str


class EvidenceAuthorizer(Protocol):
    def __call__(self, context: Any, evidence: EvidenceRef) -> bool: ...


class MetricInputResolver(Protocol):
    def __call__(
        self,
        version: MetricVersion,
        parameters: Mapping[str, Any],
        as_of: Any,
    ) -> MetricInputBinding: ...


class MetricQueryExecutor(Protocol):
    def __call__(
        self,
        policy: MetricPolicy,
        parameters: Mapping[str, Any],
        inputs: MetricInputBinding,
    ) -> MetricExecutionOutput: ...


class MetricObservationSink(Protocol):
    def __call__(self, observations: Sequence[MetricObservation]) -> None: ...


__all__ = [
    "EntityIndexRecord",
    "EvidenceAuthorizer",
    "MetricExecutionOutput",
    "MetricInputBinding",
    "MetricInputResolver",
    "MetricObservation",
    "MetricObservationSink",
    "MetricPolicy",
    "MetricQueryExecutor",
]
