"""Source discovery, planning, fetch, preservation, and interpretation contracts."""

from __future__ import annotations

from cpdi_contracts.canonical import canonical_json_hash
from cpdi_contracts.r1 import (
    AssetAssertionCandidate,
    AssetRelationCandidate,
    CheckpointCandidate,
    DiscoveredResource,
    Discoverer,
    DiscoveryBatch,
    DiscoveryCursor,
    DiscoveryRequest,
    DiscoveryRunResult,
    DistributionCandidate,
    DltExtractionPlan,
    DocumentCandidate,
    FetchRequest,
    HashRef,
    HostPolicy,
    HostPolicyRequirement,
    HttpObservation,
    PlannedFetch,
    RawArtifactManifest,
    RedirectHop,
    SnapshotPlan,
    SnapshotPlanner,
    SnapshotRunResult,
    SourceAsset,
    SourceDescriptor,
    SourceInterpretation,
    SourceInterpreter,
    SourceOrchestrationDescriptor,
    SourcePureDependencies,
    SourceRevisionSummary,
)

HTTPObservation = HttpObservation
SourceSystem = SourceDescriptor
SourceRevision = SourceRevisionSummary


def fetch_request_fingerprint(request: FetchRequest) -> HashRef:
    """Hash request semantics without retaining or exposing a JSON body.

    The body is represented by its P01-declared canonical SHA-256.  P07
    verifies that declaration against the canonical bytes immediately before
    transmission.  Excluding headers keeps injected credentials out of the
    replay identity while retaining method, target, query, policy, response
    bounds, and body identity.
    """
    return HashRef(
        hex_digest=canonical_json_hash(
            {
                "asset_id": str(request.asset_id),
                "expected_content_types": request.expected_content_types,
                "host_policy_id": request.host_policy_id,
                "json_body_sha256": (
                    request.json_body_sha256.hex_digest
                    if request.json_body_sha256 is not None
                    else None
                ),
                "max_response_bytes": request.max_response_bytes,
                "method": request.method,
                "query": request.query,
                "source_system_id": str(request.source_system_id),
                "url": str(request.url),
            }
        )
    )


__all__ = [
    "AssetAssertionCandidate",
    "AssetRelationCandidate",
    "CheckpointCandidate",
    "DiscoveredResource",
    "Discoverer",
    "DiscoveryBatch",
    "DiscoveryCursor",
    "DiscoveryRequest",
    "DiscoveryRunResult",
    "DistributionCandidate",
    "DltExtractionPlan",
    "DocumentCandidate",
    "FetchRequest",
    "HostPolicy",
    "HostPolicyRequirement",
    "HttpObservation",
    "PlannedFetch",
    "RawArtifactManifest",
    "RedirectHop",
    "SnapshotPlan",
    "SnapshotPlanner",
    "SnapshotRunResult",
    "SourceAsset",
    "SourceDescriptor",
    "SourceInterpretation",
    "SourceInterpreter",
    "SourceOrchestrationDescriptor",
    "SourcePureDependencies",
    "SourceRevisionSummary",
    "fetch_request_fingerprint",
]
