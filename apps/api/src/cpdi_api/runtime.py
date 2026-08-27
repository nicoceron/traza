"""Production API composition with real state, catalog and fail-closed optional domains."""

# pyright: reportAttributeAccessIssue=false

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import SecretStr

from cpdi_api.models import ApiServices
from cpdi_api.services import StaticHealthService
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogQueryService, SQLiteCatalogState
from cpdi_contracts import (
    CoverageBucket,
    CreateApiClientRequest,
    DependencyCheck,
    DependencyUnavailable,
    DiscoveredResource,
    HashRef,
    MutationContext,
    ReadContext,
    SourceDescriptor,
)
from cpdi_metrics import EntityReadService, MetricRegistry
from cpdi_quality import QualityReviewService
from cpdi_reports import P05ReportStateGateway, ReportReadService


class RuntimeClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class RuntimeIds:
    def new_uuid(self) -> str:
        return str(uuid.uuid4())


class DisabledDomainService:
    """A deliberate typed boundary for domains that have no promoted release artifact."""

    def __init__(self, name: str, safe_code: str) -> None:
        self.name = name
        self.safe_code = safe_code

    def __getattr__(self, operation: str) -> Any:
        raise DependencyUnavailable(
            f"The {self.name} release artifact is not configured.",
            code=self.safe_code,
            details={"operation": operation},
        )


class DisabledObjectStore:
    def open_reader(self, _reference: Any) -> Any:
        raise DependencyUnavailable(
            "Report artifact storage is not configured.",
            code="REPORT_PIPELINE_NOT_PROMOTED",
        )


class IntegrityContributor:
    def __init__(self, name: str, state: Any, clock: RuntimeClock) -> None:
        self.name = name
        self._state = state
        self._clock = clock
        self.critical_for_startup = True
        self.critical_for_readiness = True

    def check(self) -> DependencyCheck:
        result = self._state.integrity_check()
        return DependencyCheck(
            name=self.name,
            status="ok" if result.status == "pass" else "unavailable",
            safe_code=None if result.status == "pass" else "STATE_INTEGRITY_FAILED",
            checked_at=self._clock.now_utc(),
        )


class DisabledContributor:
    def __init__(self, name: str, safe_code: str, clock: RuntimeClock) -> None:
        self.name = name
        self.safe_code = safe_code
        self._clock = clock
        self.critical_for_startup = False
        self.critical_for_readiness = False

    def check(self) -> DependencyCheck:
        return DependencyCheck(
            name=self.name,
            status="disabled",
            safe_code=self.safe_code,
            checked_at=self._clock.now_utc(),
        )


def _write_secret_once(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(descriptor, value.encode("utf-8") + b"\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _bootstrap_application_state(
    state: SQLiteApplicationState,
    *,
    clock: RuntimeClock,
    token_path: Path,
) -> None:
    state.bootstrap_tenant("cpdi-default", "bootstrap-admin")
    state.register_internal_service("dagster-callback")
    state.register_internal_service("report-callback")
    if token_path.exists():
        token = token_path.read_text(encoding="utf-8").strip()
        context = ReadContext.model_validate({"trace_id": "runtime-token-check"})
        with state.read(context) as session:
            session.principals.resolve_bearer(SecretStr(token))
        return
    context = MutationContext.model_validate(
        {
            "trace_id": "runtime-bootstrap",
            "principal_id": "bootstrap-admin",
            "tenant_id": "cpdi-default",
            "purpose_code": "runtime_bootstrap",
            "idempotency_key": "runtime-bootstrap-api-client-v1",
        }
    )
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="cpdi-default",
                display_name="CPDI local pilot client",
                roles=["analyst", "reviewer", "data_steward"],
            ),
            context,
        )
        _write_secret_once(token_path, issued.bearer_token.get_secret_value())


def _seed_materialized_registry(
    state: SQLiteCatalogState,
    registry_path: Path,
    *,
    clock: RuntimeClock,
) -> int:
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry_hash = registry["registry_sha256"]
    source = SourceDescriptor.model_validate(
        {
            "source_system_id": "source-socrata-materialized",
            "code": "socrata_materialized",
            "display_name": "Verified Socrata materialization corpus",
            "source_kind": "socrata",
            "base_urls": ["https://www.datos.gov.co/"],
            "authoritative_scope": (
                "Hash-verified external bronze snapshots; labels remain untrusted"
            ),
            "default_access_class": "UNKNOWN_REVIEW_REQUIRED",
            "connector_version": "1.0.0",
            "supported_resource_kinds": ["dataset"],
        }
    )
    write_context = MutationContext.model_validate(
        {
            "trace_id": "runtime-corpus-seed",
            "principal_id": "bootstrap-admin",
            "purpose_code": "catalog_seed",
            "idempotency_key": f"registry-{registry_hash}",
        }
    )
    with state.write(write_context) as session:
        session.source_systems.upsert_descriptor(source)
    read_context = ReadContext.model_validate({"trace_id": "runtime-corpus-check"})
    with state.read(read_context) as session:
        latest = session.scans.latest_scan(source.source_system_id)
    if (
        latest is not None
        and latest.status == "completed"
        and latest.scanner_version == registry_hash
    ):
        return latest.classified_count

    with state.write(write_context) as session:
        scan = session.scans.begin_scan(source.source_system_id, registry_hash, clock.now_utc())
        for item in registry["datasets"]:
            metadata = {
                "trust_status": "untrusted_source_labels",
                "registry_sha256": registry_hash,
                "selection_rank": item["selection_rank"],
                "rows": item["rows"],
                "parquet_bytes": item["parquet_bytes"],
                "target_use_cases": item["target_use_cases"],
                "observed_capabilities": item["observed_capabilities"],
                "value_score": item["value_score"],
                "score_reasons": item["score_reasons"],
                "sensitivity_signal_present": item["sensitivity_signal_present"],
                "review_required": True,
                "auto_queryable": False,
                "public_api_exposed": False,
                "publisher_untrusted": item["publisher_untrusted"],
                "category_untrusted": item["category_untrusted"],
                "license_untrusted": item["license_untrusted"],
            }
            resource = DiscoveredResource.model_validate(
                {
                    "source_system_id": source.source_system_id,
                    "external_id": item["dataset_id"],
                    "canonical_url": f"https://www.datos.gov.co/d/{item['dataset_id']}",
                    "resource_kind": "dataset",
                    "title": item["title_untrusted"],
                    "parent_external_id": None,
                    "relation_type": None,
                    "source_metadata": metadata,
                    "access_hint": "UNKNOWN_REVIEW_REQUIRED",
                    "fingerprint": HashRef(hex_digest=item["snapshot_manifest_sha256"]),
                }
            )
            session.scans.record_observation(scan.scan_run_id, resource)
            session.assets.upsert_discovered(resource, scan.scan_run_id)
        count = len(registry["datasets"])
        session.scans.finish_scan(
            scan.scan_run_id,
            CoverageBucket(
                dimensions={"registry_sha256": registry_hash},
                discovered=count,
                classified=count,
                inaccessible=0,
                unresolved=0,
            ),
            clock.now_utc(),
        )
    return count


def build_runtime_services(settings: Any, logger: Any) -> ApiServices:
    """Compose every API field with a real implementation or an explicit disabled gate."""

    clock = RuntimeClock()
    ids = RuntimeIds()
    application_state = SQLiteApplicationState(
        settings.app_db_path,
        clock=clock,
        id_factory=ids,
        pepper_file=settings.app_token_pepper_file,
        production=settings.common.environment == "production",
    )
    application_state.initialize()
    token_path = Path(
        os.environ.get(
            "CPDI_BOOTSTRAP_API_TOKEN_FILE",
            str(settings.common.state_dir / "bootstrap-api-token"),
        )
    ).resolve(strict=False)
    _bootstrap_application_state(application_state, clock=clock, token_path=token_path)

    catalog_state = SQLiteCatalogState(
        settings.catalog_db_path,
        clock=clock,
        id_factory=ids,
        production=settings.common.environment == "production",
    )
    catalog_state.initialize()
    registry_path = Path(
        os.environ.get(
            "CPDI_MATERIALIZED_REGISTRY_PATH",
            "/app/releases/native_stack_r1/data/materialized-socrata-registry.json",
        )
    ).resolve(strict=True)
    seeded = _seed_materialized_registry(catalog_state, registry_path, clock=clock)
    logger.info("materialized_registry_seeded", dataset_count=seeded)

    disabled_codes = {
        "document_search": "SEARCH_INDEX_NOT_PROMOTED",
        "geography_profiles": "GEOGRAPHY_ARTIFACT_NOT_PROMOTED",
        "metric_execution": "METRIC_ARTIFACT_NOT_PROMOTED",
        "analytical_query": "APPROVED_VIEWS_NOT_PROMOTED",
        "report_drafts": "REPORT_PIPELINE_NOT_PROMOTED",
        "agent": "AGENT_DISABLED",
    }
    disabled = {name: DisabledDomainService(name, code) for name, code in disabled_codes.items()}
    report_state = P05ReportStateGateway(application_state)
    reports = ReportReadService(
        report_state,
        cast(Any, DisabledObjectStore()),
    )
    contributors = (
        IntegrityContributor("application_state", application_state, clock),
        IntegrityContributor("catalog_state", catalog_state, clock),
        *(DisabledContributor(name, code, clock) for name, code in disabled_codes.items()),
    )
    return ApiServices(
        catalog=SQLiteCatalogQueryService(catalog_state, clock=clock),
        application_state=application_state,
        quality=QualityReviewService(clock.now_utc),
        geographies=disabled["geography_profiles"],
        geometry=disabled["geography_profiles"],
        entities=EntityReadService([], [], identifier_key=b"cpdi-runtime-entity-key-32-bytes"),
        metric_registry=MetricRegistry([], [], {}),
        metrics=disabled["metric_execution"],
        documents=disabled["document_search"],
        queries=disabled["analytical_query"],
        report_drafts=disabled["report_drafts"],
        reports=reports,
        agents=disabled["agent"],
        health=StaticHealthService(settings.common.release_id, clock, contributors),
        logger=logger,
    )


__all__ = ["build_runtime_services"]
