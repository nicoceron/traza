"""Append-only assertions, streaming quality rules, review, and promotion gates."""

from cpdi_quality.assertions import AssertionService, PreferredAssertionSelector
from cpdi_quality.factory import (
    CURATED_DOMAIN_IDS,
    PRIORITY_INGESTION_BOUNDARIES,
    IngestionBoundarySpec,
    build_production_quality_registry,
)
from cpdi_quality.rules import PolarsQualityRule, QualityRuleRegistry, SnapshotTableLoader
from cpdi_quality.runner import (
    PromotionGate,
    QualityResultSink,
    QualityReviewService,
    QualityRunner,
    SnapshotResolver,
)

__all__ = [
    "CURATED_DOMAIN_IDS",
    "PRIORITY_INGESTION_BOUNDARIES",
    "AssertionService",
    "IngestionBoundarySpec",
    "PolarsQualityRule",
    "PreferredAssertionSelector",
    "PromotionGate",
    "QualityResultSink",
    "QualityReviewService",
    "QualityRuleRegistry",
    "QualityRunner",
    "SnapshotResolver",
    "SnapshotTableLoader",
    "build_production_quality_registry",
]
