from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cpdi_api.activation import (
    P15_CURATED_APPROVED_VIEWS_HASH,
    P15_CURATED_REGISTRY_HASH,
    P15_CURATED_TABLE_CONTRACTS_HASH,
    ActivationConfig,
    activated_domains,
    apply_domain_activation,
)
from cpdi_contracts import (
    AnalyticalQueryResponse,
    CursorPage,
    EvidenceRef,
    HashRef,
    MetricResult,
    ReadContext,
    ReportDraftResult,
    SearchResponse,
)
from cpdi_metrics import P15_APPROVED_VIEWS


def _evidence() -> list[EvidenceRef]:
    return [
        EvidenceRef(
            evidence_id="evidence-test-1",
            evidence_type="source_revision",
            object_id="revision-test-1",
            source_revision_id="revision-test-1",
            label="Test source revision",
            access_class="public",
        )
    ]


def _write_manifest(tmp_path: Path, release_id: str) -> Path:
    specs = {
        "analytical_query": {
            "schema_version": "1.0",
            "kind": "approved_view_registry",
            "views": [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS],
            "approved_view_registry_hash": P15_CURATED_APPROVED_VIEWS_HASH,
            "source_revision_ids": ["revision-p15-curated-test"],
        },
        "metric_execution": {
            "schema_version": "1.0",
            "kind": "metric_registry",
            "registry_hash": "a" * 64,
            "approved_versions": ["metric-test-v1"],
            "curated_registry_hash": P15_CURATED_REGISTRY_HASH,
            "curated_table_contracts_hash": P15_CURATED_TABLE_CONTRACTS_HASH,
            "source_revision_ids": ["revision-p15-curated-test"],
        },
        "document_search": {
            "schema_version": "1.0",
            "kind": "search_snapshot",
            "index_name": "documents",
            "index_version": "documents-test-v1",
            "manifest_hash": "b" * 64,
        },
        "geography_profiles": {
            "schema_version": "1.0",
            "kind": "geography_profile_provider",
            "provider_version": "divipola-test-v1",
            "source_revision_ids": ["revision-divipola-test"],
        },
        "report_drafts": {
            "schema_version": "1.0",
            "kind": "report_policy",
            "policy_version": "report-policy-test-v1",
            "template_hashes": {"decision-brief:1": "c" * 64},
        },
    }
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    manifest_domains: dict[str, Any] = {}
    for domain, payload in specs.items():
        path = evidence_dir / f"{domain}.json"
        path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        manifest_domains[domain] = {
            "status": "promoted",
            "evidence": [
                {
                    "evidence_id": f"{domain}-evidence",
                    "kind": payload["kind"],
                    "path": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
            ],
        }
    manifest = tmp_path / "activation.json"
    manifest.write_text(
        json.dumps(
            {"schema_version": "1.0", "release_id": release_id, "domains": manifest_domains},
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return manifest


class _Query:
    def execute(self, request: Any, context: ReadContext) -> AnalyticalQueryResponse:
        del request
        digest = HashRef(hex_digest="d" * 64)
        return AnalyticalQueryResponse(
            query_execution_id="query-test-1",
            query_hash=digest,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            result_hash=digest,
            evidence=_evidence(),
            duration_ms=0,
            warnings=[],
        )


class _MetricRegistry:
    def list(self, request: Any, page: Any) -> Any:
        del request, page
        return CursorPage(items=[])

    def registry_hash(self) -> HashRef:
        return HashRef(hex_digest="a" * 64)


class _Metrics:
    def run(self, request: Any, context: ReadContext) -> MetricResult:
        del request, context
        return MetricResult(
            metric_version_id="metric-test-v1",
            query_execution_id="query-test-1",
            columns=[],
            rows=[],
            result_hash=HashRef(hex_digest="d" * 64),
            evidence=_evidence(),
            warnings=[],
        )


class _Documents:
    def search(self, request: Any, context: ReadContext) -> SearchResponse:
        del request
        return SearchResponse(
            index_version="documents-test-v1",
            hits=[],
            warnings=[],
            trace_id=context.trace_id,
        )


class _Geographies:
    def search(self, request: Any, page: Any, context: ReadContext) -> CursorPage[Any]:
        del request, page, context
        return CursorPage(items=[])


class _Geometry:
    provider_version = "divipola-test-v1"
    source_revision_ids = ("revision-divipola-test",)

    def build_profile(self, geography_id: str, as_of: Any, context: ReadContext) -> Any:
        del geography_id, as_of, context
        return SimpleNamespace(source_revision_ids=["revision-divipola-test"])


class _Drafts:
    def prepare(self, request: Any, context: ReadContext) -> ReportDraftResult:
        del request, context
        return ReportDraftResult(
            report_id="report-test-1",
            status="ready_for_review",
            claim_count=1,
            unverified_material_claim_count=0,
            evidence=_evidence(),
            warnings=[],
        )


def test_configured_services_activate_only_with_hashed_evidence(api_bundle, tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path, api_bundle.settings.common.release_id)
    config = ActivationConfig.from_path(manifest)
    services = replace(
        api_bundle.services,
        queries=_Query(),
        metric_registry=_MetricRegistry(),
        metrics=_Metrics(),
        documents=_Documents(),
        geographies=_Geographies(),
        geometry=_Geometry(),
        report_drafts=_Drafts(),
    )

    assert activated_domains(services, config) == {
        "analytical_query",
        "metric_execution",
        "document_search",
        "geography_profiles",
        "report_drafts",
    }
    activated = apply_domain_activation(services, config)
    context = ReadContext(
        trace_id="trace-test-1",
        principal_id="principal-test-1",
        tenant_id="tenant-test-1",
        purpose_code="investment_analysis",
    )
    result = activated.queries.execute(None, context)
    assert result.evidence[0].object_id == "revision-test-1"
    assert activated.geometry.build_profile("geo-test-1", None, context).source_revision_ids


def test_unpromoted_default_replaces_injected_services_with_typed_fail_closed(api_bundle) -> None:
    config = ActivationConfig.disabled(api_bundle.settings.common.release_id)
    services = replace(api_bundle.services, queries=_Query())
    activated = apply_domain_activation(services, config)

    assert activated_domains(services, config) == frozenset()
    try:
        activated.queries.execute(None, None)
    except Exception as error:
        assert error.to_error_detail().code == "APPROVED_VIEWS_NOT_PROMOTED"
    else:
        raise AssertionError("unpromoted query service unexpectedly executed")


def test_promoted_service_requires_tenant_context(api_bundle, tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path, api_bundle.settings.common.release_id)
    config = ActivationConfig.from_path(manifest)
    services = replace(api_bundle.services, queries=_Query())
    activated = apply_domain_activation(services, config)

    try:
        activated.queries.execute(None, ReadContext(trace_id="trace-test-2", principal_id="p"))
    except Exception as error:
        assert error.to_error_detail().code == "TENANT_REQUIRED"
    else:
        raise AssertionError("tenantless query unexpectedly executed")
