"""Tests for the public cpdi_contracts export surface."""

from __future__ import annotations

import cpdi_contracts

REQUIRED_EXPORTS = (
    "AssetId",
    "RevisionId",
    "ScanRunId",
    "SourceSystemId",
    "PipelineRunId",
    "TableContractId",
    "HashRef",
    "ObjectRef",
    "ErrorDetail",
    "EvidenceReference",
    "CONTRACT_VERSION",
    "utc_now",
    "canonical_json_dumps",
    "canonical_json_hash",
    "ContractViolation",
    "NotFound",
    "Conflict",
    "SourceSystem",
    "HostPolicy",
    "FetchRequest",
    "HTTPObservation",
    "RawObjectReference",
    "RawArtifactManifest",
    "SourceRevision",
)


def test_package_imports_cleanly() -> None:
    """cpdi_contracts imports without runtime errors."""
    assert cpdi_contracts.__all__


def test_public_all_resolves_and_has_no_private_names() -> None:
    """Every __all__ name is public and resolvable."""
    for name in cpdi_contracts.__all__:
        assert not name.startswith("_"), name
        assert getattr(cpdi_contracts, name) is not None


def test_required_core_exports_are_present() -> None:
    """Core types from this feature are exported."""
    missing = [name for name in REQUIRED_EXPORTS if name not in cpdi_contracts.__all__]
    assert missing == []
