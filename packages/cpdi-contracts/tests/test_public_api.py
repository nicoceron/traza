"""Tests for the public cpdi_contracts export surface."""

from __future__ import annotations

from pydantic import BaseModel, RootModel

import cpdi_contracts

REQUIRED_EXPORTS = (
    # Core types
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
    # Source models
    "SourceSystem",
    "HostPolicy",
    "FetchRequest",
    "HTTPObservation",
    "RawObjectReference",
    "RawArtifactManifest",
    "SourceRevision",
    # Parser models
    "TableContract",
    "ColumnContract",
    "ArrowSchemaDeclaration",
    "ParseSummary",
    "LakeCommitResult",
    # Quality models
    "QualityRule",
    "AssetAssertion",
    "Anomaly",
    "QuarantineRecord",
    "ReviewDecision",
    # Geography models
    "GeographyUnit",
    "GeographyVersion",
    "GeographyCrosswalk",
    "BoundaryReference",
    # Metrics models
    "MetricDefinition",
    "MetricObservation",
    "MetricProfile",
    # Search models
    "SearchDocumentChunk",
    "SearchIndexManifest",
    "SearchQuery",
    "SearchResult",
    # Query models
    "ApprovedAnalyticalQueryRequest",
    "AnalyticalQueryResponse",
    # Auth models
    "Session",
    "CSRFToken",
    "Principal",
    "AuthorizationDecision",
    "BrowserAuthSettings",
    # Report models
    "ReportInput",
    "Claim",
    "ReportArtifact",
    "ReportTemplate",
    # Agent models
    "ToolRequest",
    "ToolResponse",
    "ToolEnvelope",
    "GuardrailResult",
    # API models
    "CursorPageRequest",
    "CursorPage",
    "APIError",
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
    """All required domain model exports are present."""
    missing = [name for name in REQUIRED_EXPORTS if name not in cpdi_contracts.__all__]
    assert missing == [], f"Missing exports: {missing}"


def _collect_concrete_models() -> list[type[BaseModel]]:
    """Collect all concrete (non-generic) BaseModel subclasses from the public API."""
    models: list[type[BaseModel]] = []
    for name in cpdi_contracts.__all__:
        obj = getattr(cpdi_contracts, name)
        if not isinstance(obj, type):
            continue
        if not issubclass(obj, BaseModel):
            continue
        # Skip RootModel subclasses (they wrap a single root value, not fields).
        if issubclass(obj, RootModel):
            continue
        # Skip generic models (have non-empty __parameters__ from TypeVar).
        params = getattr(obj, "__parameters__", ())
        if params:
            continue
        models.append(obj)
    return models


def test_all_concrete_models_enforce_extra_forbid() -> None:
    """Every concrete BaseModel in the public API rejects unknown fields."""
    models = _collect_concrete_models()
    assert len(models) > 20
    for model in models:
        config = model.model_config
        assert config.get("extra") == "forbid", f"{model.__name__} does not enforce extra=forbid"


def test_all_concrete_models_are_frozen() -> None:
    """Every concrete BaseModel in the public API is frozen."""
    models = _collect_concrete_models()
    assert len(models) > 20
    for model in models:
        config = model.model_config
        assert config.get("frozen") is True, f"{model.__name__} is not frozen"


def test_generic_models_enforce_extra_forbid_and_frozen() -> None:
    """Generic models enforce extra=forbid and frozen when parameterized."""
    from cpdi_contracts import APIResponseEnvelope, CursorPage, ToolEnvelope

    for generic in (CursorPage[str], ToolEnvelope[dict], APIResponseEnvelope[str]):
        config = generic.model_config
        assert config.get("extra") == "forbid", f"{generic.__name__} extra"
        assert config.get("frozen") is True, f"{generic.__name__} frozen"
