"""Shared contracts for the Colombian Public Data Intelligence Platform.

All cross-package Pydantic models, typed IDs, error envelopes, and domain
DTOs are exported from this single public module.
"""

from __future__ import annotations

from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.errors import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    ErrorDetail,
    Forbidden,
    IntegrityFailure,
    NotFound,
    PermanentOperationFailure,
    PolicyRejected,
    RateLimited,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    Unauthorized,
    UnsupportedResource,
)
from cpdi_contracts.evidence import EvidenceRef, EvidenceReference
from cpdi_contracts.ids import (
    AgentRunId,
    AssetId,
    EvidenceId,
    HashRef,
    MetricVersionId,
    ObjectId,
    ObjectKey,
    ObjectRef,
    PipelineRunId,
    QualityResultId,
    QueryExecutionId,
    ReportId,
    RevisionId,
    ScanRunId,
    SourceSystemId,
    TableContractId,
    TraceId,
)
from cpdi_contracts.source import (
    FetchRequest,
    HostPolicy,
    HTTPObservation,
    RawArtifactManifest,
    RawObjectReference,
    RedirectHop,
    ResolvedHttpTarget,
    SourceRevision,
    SourceSystem,
)
from cpdi_contracts.time import utc_now
from cpdi_contracts.version import CONTRACT_VERSION

__all__ = [
    "CONTRACT_VERSION",
    "AgentRunId",
    "AssetId",
    "Conflict",
    "ContractViolation",
    "DependencyUnavailable",
    "ErrorDetail",
    "EvidenceId",
    "EvidenceRef",
    "EvidenceReference",
    "FetchRequest",
    "Forbidden",
    "HTTPObservation",
    "HashRef",
    "HostPolicy",
    "IntegrityFailure",
    "MetricVersionId",
    "NotFound",
    "ObjectId",
    "ObjectKey",
    "ObjectRef",
    "PermanentOperationFailure",
    "PipelineRunId",
    "PolicyRejected",
    "QualityResultId",
    "QueryExecutionId",
    "RateLimited",
    "RawArtifactManifest",
    "RawObjectReference",
    "RedirectHop",
    "ReportId",
    "ResolvedHttpTarget",
    "ResourceLimitExceeded",
    "RetryableOperationFailure",
    "RevisionId",
    "ScanRunId",
    "SourceRevision",
    "SourceSystem",
    "SourceSystemId",
    "TableContractId",
    "TraceId",
    "Unauthorized",
    "UnsupportedResource",
    "canonical_json_dumps",
    "canonical_json_hash",
    "utc_now",
]
