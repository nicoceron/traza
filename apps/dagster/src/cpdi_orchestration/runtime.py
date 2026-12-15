"""Lazy, explicitly configured P21 runtime composition.

Importing :mod:`cpdi_orchestration.definitions` never reads configuration or
opens a database. A Dagster execution calls :func:`load_configured_resources`
or :func:`build_configured_resources`, which injects the P02-P20 services into
the stage runner.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import importlib
import inspect
import json
import logging
import math
import os
import re
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Protocol

import polars as pl
import pyarrow as pa
import pyarrow.compute as pc

from cpdi_app_state import SQLiteApplicationState, SQLitePendingReportRequestService
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_config import ApiSettings, DagsterSettings, QuerySettings, StorageSettings
from cpdi_contracts import (
    BatchLineage,
    ColumnContract,
    Conflict,
    ContractViolation,
    CursorPageRequest,
    DependencyUnavailable,
    DiscoveryRequest,
    EvidenceRef,
    FetchRequest,
    GeographyResolutionRequest,
    HashRef,
    HostPolicy,
    IntegrityFailure,
    LakeCommitRequest,
    LakeSnapshotRef,
    NotFound,
    ObjectRef,
    ParsedBatch,
    PolicyRejected,
    QualityEvaluationContext,
    QualityRuleSpec,
    QualityRunRequest,
    QualityRunResult,
    RawArtifactManifest,
    ReadContext,
    RunContext,
    SnapshotPlan,
    SnapshotRunResult,
    SourceAsset,
    SourcePureDependencies,
    SourceRevisionSummary,
    TableContract,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_geography import (
    GEOGRAPHY_APPROVED_VIEWS,
    GEOGRAPHY_TABLE_CONTRACTS,
    DivipolaReferenceLoader,
    GeographyReferenceService,
    GeographyResolver,
)
from cpdi_ingest import (
    DiscoveryRunner,
    DltAdapter,
    FetchedResponse,
    FetchReconciler,
    HostPolicyRegistry,
    ManagedHttpClient,
    RawPreservationService,
    SnapshotRunner,
)
from cpdi_lakehouse import DuckLakeRuntime, LakeCommitService, schema_hash
from cpdi_metrics import (
    COMPANY_PROFILE_DATASET_ID,
    CURATED_DOMAIN_TABLE_CONTRACTS,
    METRIC_TABLE_CONTRACTS,
    P15_APPROVED_VIEWS,
    SECOP_CONTRACT_DATASET_ID,
    SECOP_PROVIDER_REGISTRY_DATASET_ID,
    MetricExecutionOutput,
    MetricInputBinding,
    MetricObservation,
    MetricRegistry,
    MetricService,
    curated_domain_registry,
    production_metric_catalog,
    production_metric_registry,
)
from cpdi_object_store import (
    LocalFilesystemObjectStore,
    ObjectStore,
    PyArrowS3ObjectStore,
    source_manifest_key,
)
from cpdi_orchestration.callbacks import SignedReportStateCallbackClient
from cpdi_orchestration.company_counterparty import (
    BoundedSocrataResponse,
    CompanyCounterpartyActivation,
    CompanyCounterpartyRequest,
    QualityDecision,
    RawEvidenceCommit,
    SourceEvidenceReceipt,
    SourceFetchRequest,
    load_activation_policy,
    run_company_counterparty,
)
from cpdi_orchestration.descriptors import SOURCE_DESCRIPTORS
from cpdi_orchestration.entity_graph import (
    project_public_entity_graph,
    resolve_public_entity_candidates,
)
from cpdi_orchestration.materialization import (
    MaterializationController,
    MaterializationDecision,
    MaterializationPolicy,
)
from cpdi_orchestration.models import IngestionServices, OrchestrationResources
from cpdi_parsers import ParseService, default_parser_registry
from cpdi_quality import PolarsQualityRule, QualityRunner, build_production_quality_registry
from cpdi_reports import ReportArtifactService, build_production_report_runtime
from cpdi_search import LakeDocumentChunkSource, SearchIndexBuilder, SearchSnapshotCache


class RuntimeConfigurationError(ContractViolation):
    """Typed, safe configuration failure exposed at the execution boundary."""


class SilverNormalizer(Protocol):
    """P21 seam for a source package's exact bronze-to-silver transformation."""

    def normalize(
        self,
        batches: Sequence[ParsedBatch],
        *,
        source_system_id: str,
        source_asset_id: str,
        source_revision_id: str,
        source_contract: Any,
        target_contract: Any,
        context: RunContext,
        quality_result: Any | None = None,
    ) -> Sequence[ParsedBatch]: ...


def _json_partition_scalar(value: Any, *, field: str) -> str | int | float | bool:
    """Encode an Arrow partition scalar without inventing a source value."""

    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool | str | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ContractViolation(
                "A partition value must be finite.",
                code="PARTITION_VALUE_UNSUPPORTED",
                field=field,
            )
        return value
    raise ContractViolation(
        "A partition value is not an R1 JSON scalar.",
        code="PARTITION_VALUE_UNSUPPORTED",
        field=field,
    )


def _partition_values_for_batches(
    contract: TableContract, batches: Sequence[ParsedBatch]
) -> dict[str, str | int | float | bool]:
    """Derive one exact replace-partition key or fail closed.

    P12 replaces exactly one contract partition per commit.  A producer that
    emits several partition values must split the batch before reaching this
    boundary; choosing one value or widening the delete predicate would risk
    deleting unrelated data.
    """

    if contract.write_mode != "replace_partition":
        return {}
    if not contract.partition_columns:
        raise ContractViolation(
            "A replace-partition contract must declare partition columns.",
            code="PARTITION_COLUMNS_REQUIRED",
        )
    result: dict[str, str | int | float | bool] = {}
    for column in contract.partition_columns:
        observed: dict[str, str | int | float | bool] = {}
        for parsed in batches:
            index = parsed.batch.schema.get_field_index(column)
            if index < 0:
                raise ContractViolation(
                    "A declared partition column is absent from normalized output.",
                    code="PARTITION_COLUMN_MISSING",
                    field=column,
                )
            for value in pc.unique(parsed.batch.column(index)).to_pylist():
                if value is None:
                    raise ContractViolation(
                        "A replace-partition key cannot contain null.",
                        code="PARTITION_VALUE_NULL",
                        field=column,
                    )
                encoded = _json_partition_scalar(value, field=column)
                observed[canonical_json_dumps(encoded)] = encoded
                if len(observed) > 1:
                    raise ContractViolation(
                        "Normalized output spans multiple values for one partition column.",
                        code="PARTITION_VALUE_AMBIGUOUS",
                        field=column,
                    )
        if not observed:
            raise ContractViolation(
                "A replace-partition key has no observed value.",
                code="PARTITION_VALUE_MISSING",
                field=column,
            )
        result[column] = next(iter(observed.values()))
    return result


@dataclass(frozen=True, slots=True)
class _PartitionCommitGroup:
    values: dict[str, str | int | float | bool]
    batches: tuple[ParsedBatch, ...]


def _partition_commit_groups(
    contract: TableContract, batches: Sequence[ParsedBatch]
) -> tuple[_PartitionCommitGroup, ...]:
    """Split a normalized stream by its complete composite partition key."""

    materialized = tuple(batches)
    if contract.write_mode != "replace_partition":
        return (_PartitionCommitGroup(values={}, batches=materialized),)
    if not contract.partition_columns:
        raise ContractViolation(
            "A replace-partition contract must declare partition columns.",
            code="PARTITION_COLUMNS_REQUIRED",
        )

    grouped: dict[
        str,
        tuple[dict[str, str | int | float | bool], list[ParsedBatch]],
    ] = {}
    for parsed in materialized:
        indexes: dict[str, int] = {}
        for column in contract.partition_columns:
            index = parsed.batch.schema.get_field_index(column)
            if index < 0:
                raise ContractViolation(
                    "A declared partition column is absent from normalized output.",
                    code="PARTITION_COLUMN_MISSING",
                    field=column,
                )
            indexes[column] = index

        row_groups: dict[
            str,
            tuple[dict[str, str | int | float | bool], list[int]],
        ] = {}
        for row_index in range(parsed.batch.num_rows):
            values: dict[str, str | int | float | bool] = {}
            for column in contract.partition_columns:
                value = parsed.batch.column(indexes[column])[row_index].as_py()
                if value is None:
                    raise ContractViolation(
                        "A replace-partition key cannot contain null.",
                        code="PARTITION_VALUE_NULL",
                        field=column,
                    )
                values[column] = _json_partition_scalar(value, field=column)
            key = canonical_json_dumps(values)
            if key not in row_groups:
                row_groups[key] = (values, [])
            row_groups[key][1].append(row_index)

        for key, (values, row_indexes) in row_groups.items():
            selected = parsed.batch.take(pa.array(row_indexes, type=pa.int64()))
            partition_batch = ParsedBatch(
                contract=parsed.contract,
                batch=selected,
                lineage=parsed.lineage,
            )
            if key not in grouped:
                grouped[key] = (values, [])
            grouped[key][1].append(partition_batch)

    return tuple(
        _PartitionCommitGroup(values=values, batches=tuple(group_batches))
        for _, (values, group_batches) in sorted(grouped.items())
    )


def _declared_partition_values(
    contract: TableContract, value: object
) -> dict[str, str | int | float | bool]:
    if not isinstance(value, Mapping) or set(value) != set(contract.partition_columns):
        raise ContractViolation(
            "Declared partition values do not match the target contract.",
            code="PARTITION_VALUES_MISMATCH",
        )
    result: dict[str, str | int | float | bool] = {}
    for column in contract.partition_columns:
        raw = value[column]
        if raw is None:
            raise ContractViolation(
                "A replace-partition key cannot contain null.",
                code="PARTITION_VALUE_NULL",
                field=column,
            )
        result[column] = _json_partition_scalar(raw, field=column)
    return result


def _empty_contract_batch(
    contract: TableContract,
    *,
    asset_id: str,
    revision_id: str,
    source_file_key: str,
    pipeline_run_id: str,
) -> ParsedBatch:
    types: dict[str, pa.DataType] = {
        "string": pa.string(),
        "json": pa.string(),
        "sha256": pa.string(),
        "integer": pa.int64(),
        "int64": pa.int64(),
        "float": pa.float64(),
        "double": pa.float64(),
        "float64": pa.float64(),
        "boolean": pa.bool_(),
        "date": pa.date32(),
        "datetime": pa.timestamp("us"),
        "timestamp": pa.timestamp("us"),
        "list<string>": pa.list_(pa.string()),
    }
    fields: list[pa.Field] = []
    for column in contract.columns:
        data_type = types.get(column.logical_type)
        if data_type is None:
            raise ContractViolation(
                "An empty partition requires a known target Arrow schema.",
                code="EMPTY_PARTITION_SCHEMA_REQUIRED",
                field=column.name,
            )
        fields.append(pa.field(column.name, data_type, nullable=column.nullable))
    schema = pa.schema(fields)
    return ParsedBatch(
        contract=contract,
        batch=pa.RecordBatch.from_arrays(
            [pa.array([], type=field.type) for field in schema], schema=schema
        ),
        lineage=BatchLineage(
            source_asset_id=asset_id,
            source_revision_id=revision_id,
            source_file_key=source_file_key,
            source_row_start=0,
            source_row_end=0,
            parser_id="cpdi-orchestration.empty-partition",
            parser_version="1.0.0",
            pipeline_run_id=pipeline_run_id,
        ),
    )


@dataclass(frozen=True, slots=True)
class _SilverProducerRegistration:
    """One declarative source-package binding for the generic P21 seam."""

    source_system_id: str
    target_contract: Any
    matches: Callable[[SourceAsset], bool]
    factory: Callable[[SourceAsset, SourceRevisionSummary | None, tuple[EvidenceRef, ...]], Any]


class _ProducerSilverNormalizerRegistry:
    """Composite registry assembled from producer exports, without stage branches."""

    def __init__(self, registrations: Sequence[_SilverProducerRegistration]) -> None:
        self._registrations = tuple(registrations)

    @property
    def contracts(self) -> tuple[Any, ...]:
        by_id = {
            str(item.target_contract.contract_id): item.target_contract
            for item in self._registrations
        }
        return tuple(by_id[key] for key in sorted(by_id))

    def resolve(
        self,
        *,
        source_system_id: str,
        source_asset_id: str,
        source_contract: Any,
        target_contract: Any,
        source_asset: SourceAsset | None = None,
        source_revision: SourceRevisionSummary | None = None,
        evidence: tuple[EvidenceRef, ...] = (),
        **_: Any,
    ) -> Any | None:
        del source_contract, target_contract
        candidates = tuple(
            item
            for item in self._registrations
            if item.source_system_id == source_system_id
            and (source_asset is None or item.matches(source_asset))
        )
        if source_asset is None and len(candidates) != 1:
            return None
        if not candidates:
            return None
        if len(candidates) > 1:
            # Asset identity is required where a source owns more than one
            # target contract.  Never guess from an asset ID alone.
            return None
        item = candidates[0]
        return item.factory(source_asset, source_revision, evidence)


class _ProducerSilverNormalizerAdapter:
    """Base adapter exposing an exact target contract to P21."""

    def __init__(self, target_contract: Any) -> None:
        self.target_contract = target_contract


class _SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class _UuidFactory:
    def new_uuid(self) -> str:
        return str(uuid.uuid4())


class _Logger:
    def __init__(self, logger: logging.Logger, context: Mapping[str, Any] | None = None) -> None:
        self._logger = logger
        self._context = dict(context or {})

    def bind(self, **context: Any) -> _Logger:
        return _Logger(self._logger, {**self._context, **context})

    def _extra(self, fields: Mapping[str, Any]) -> dict[str, Any]:
        return {**self._context, **fields}

    def debug(self, event: str, **fields: Any) -> None:
        self._logger.debug(event, extra={"cpdi": self._extra(fields)})

    def info(self, event: str, **fields: Any) -> None:
        self._logger.info(event, extra={"cpdi": self._extra(fields)})

    def warning(self, event: str, **fields: Any) -> None:
        self._logger.warning(event, extra={"cpdi": self._extra(fields)})

    def error(self, event: str, **fields: Any) -> None:
        self._logger.error(event, extra={"cpdi": self._extra(fields)})


class _UnavailableGeographyReferences:
    """Typed fail-closed reference dependency until a release artifact is supplied."""

    def get_version(self, geography_version_id: str) -> Any:
        del geography_version_id
        raise RuntimeConfigurationError(
            "A source-backed geography reference artifact is not configured.",
            code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
        )


class _UnavailableGeographyResolver:
    """Keep runtime construction loadable without pretending geography is available."""

    def resolve(self, request: Any, context: Any) -> Any:
        del request, context
        raise RuntimeConfigurationError(
            "A source-backed geography reference artifact is not configured.",
            code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
        )

    def resolve_batch(self, requests: Any, context: Any) -> Any:
        del requests, context
        raise RuntimeConfigurationError(
            "A source-backed geography reference artifact is not configured.",
            code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
        )


@dataclass(frozen=True, slots=True)
class RuntimeOverrides:
    """Producer-owned adapters for offline tests and controlled local runs."""

    object_store: ObjectStore | None = None
    http: ManagedHttpClient | None = None
    catalog_state: SQLiteCatalogState | None = None
    app_state: SQLiteApplicationState | None = None
    quality: QualityRunner | None = None
    geography: GeographyResolver | None = None
    geography_references: Any | None = None
    metrics: MetricService | None = None
    search_builder: SearchIndexBuilder | None = None
    reports: ReportArtifactService | None = None
    report_execution: Any | None = None
    source_bindings: Mapping[str, Any] | None = None
    normalizer_registry: Any | None = None


@dataclass(frozen=True, slots=True)
class _SourceBinding:
    descriptor: Any
    discoverer: Any
    planner: Any
    interpreter: Any
    normalizer: SilverNormalizer | None = None


class _PortfolioPolicy:
    """Read released extraction policy without embedding dataset column rules."""

    def __init__(self, path: Path | None) -> None:
        self._records: tuple[Mapping[str, Any], ...] = ()
        self._registry_policies: dict[str, Mapping[str, Any]] = {}
        self._count_receipts: dict[str, Mapping[str, Any]] = {}
        self._execution_policies: tuple[tuple[Mapping[str, Any], MaterializationPolicy], ...] = ()
        if path is None:
            return
        if not path.is_file():
            raise RuntimeConfigurationError(
                "The configured source portfolio is unavailable.",
                code="SOURCE_PORTFOLIO_UNAVAILABLE",
            )
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            records = document.get("source_portfolio") if isinstance(document, Mapping) else None
            if not isinstance(records, list) or not all(
                isinstance(item, Mapping) for item in records
            ):
                raise ValueError("source_portfolio must be a list of objects")
            self._records = tuple(records)
            self._load_execution_policies()
            self._load_referenced_registries(path)
        except (OSError, TypeError, ValueError) as error:
            raise RuntimeConfigurationError(
                "The released source portfolio could not be read.", code="SOURCE_PORTFOLIO_INVALID"
            ) from error

    def _load_execution_policies(self) -> None:
        try:
            self._execution_policies = tuple(
                (record, MaterializationPolicy.from_record(record))
                for record in self._records
                if "portfolio_id" in record
            )
        except ValueError as error:
            raise RuntimeConfigurationError(
                "A released source execution policy is invalid.",
                code="SOURCE_EXECUTION_POLICY_INVALID",
            ) from error

    @property
    def loaded_policy_count(self) -> int:
        return len(self._registry_policies)

    @property
    def verified_count_receipts(self) -> Mapping[str, Mapping[str, Any]]:
        """Return only complete, evidence-bearing count receipts from the release."""

        return dict(self._count_receipts)

    @staticmethod
    def _resolve_registry_path(portfolio_path: Path, reference: object) -> Path:
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError("extraction_policy_registry must be a non-empty path")
        candidate = Path(reference)
        if any(part in {".", ".."} for part in candidate.parts):
            raise ValueError("extraction-policy registry traversal is forbidden")
        repo_root = next(
            (
                ancestor
                for ancestor in (portfolio_path.parent, *portfolio_path.parents)
                if (ancestor / "releases").is_dir()
            ),
            portfolio_path.parent,
        ).resolve(strict=True)
        bases = (None,) if candidate.is_absolute() else (portfolio_path.parent, repo_root)
        for base in bases:
            lexical = candidate if base is None else base / candidate
            try:
                lexical.relative_to(repo_root)
            except ValueError:
                continue
            current = repo_root
            for part in lexical.relative_to(repo_root).parts:
                current /= part
                if current.is_symlink():
                    raise ValueError("extraction-policy registry symlinks are forbidden")
            try:
                resolved = lexical.resolve(strict=True)
            except FileNotFoundError:
                continue
            try:
                resolved.relative_to(repo_root)
            except ValueError:
                raise ValueError("extraction-policy registry escapes the release tree") from None
            if resolved.is_file():
                return resolved
        raise FileNotFoundError(reference)

    def _load_referenced_registries(self, portfolio_path: Path) -> None:
        references = {
            str(record["extraction_policy_registry"])
            for record in self._records
            if "extraction_policy_registry" in record
        }
        if not references:
            return
        expected_dataset_ids = {
            str(dataset_id).lower()
            for record in self._records
            if str(record.get("source_system_id", "")) == "socrata-www-datos-gov-co"
            for dataset_id in (record.get("dataset_ids") or [])
            if isinstance(dataset_id, str)
        }
        for reference in sorted(references):
            try:
                registry_path = self._resolve_registry_path(portfolio_path, reference)
            except FileNotFoundError as error:
                raise RuntimeConfigurationError(
                    "A referenced Socrata extraction-policy registry is unavailable.",
                    code="SOCRATA_POLICY_REGISTRY_UNAVAILABLE",
                ) from error
            except ValueError as error:
                raise RuntimeConfigurationError(
                    "A referenced Socrata extraction-policy registry path is invalid.",
                    code="SOCRATA_POLICY_REGISTRY_INVALID",
                ) from error
            try:
                registry = json.loads(registry_path.read_text(encoding="utf-8"))
            except (OSError, TypeError, ValueError) as error:
                raise RuntimeConfigurationError(
                    "A referenced Socrata extraction-policy registry could not be read.",
                    code="SOCRATA_POLICY_REGISTRY_INVALID",
                ) from error
            try:
                if not isinstance(registry, Mapping):
                    raise ValueError("extraction-policy registry must be an object")
                if registry.get("source_system_id") != "socrata-www-datos-gov-co":
                    raise ValueError("extraction-policy registry source is invalid")
                datasets = registry.get("datasets")
                if not isinstance(datasets, Mapping) or not datasets:
                    raise ValueError("extraction-policy registry datasets are required")
                registry_dataset_ids = {str(dataset_id).lower() for dataset_id in datasets}
                if registry_dataset_ids != expected_dataset_ids:
                    raise ValueError("extraction-policy registry does not cover the portfolio")
                for dataset_id, entry in datasets.items():
                    if not isinstance(entry, Mapping) or not isinstance(
                        entry.get("policy"), Mapping
                    ):
                        raise ValueError("each extraction-policy registry entry must wrap policy")
                    normalized_id = str(dataset_id).lower()
                    if normalized_id in self._registry_policies:
                        raise ValueError("extraction-policy registry dataset is duplicated")
                    self._registry_policies[normalized_id] = entry["policy"]
                    receipt = entry.get("count_receipt")
                    if isinstance(receipt, Mapping):
                        candidate = {
                            key: receipt[key]
                            for key in (
                                "receipt_id",
                                "expected_count",
                                "evidence_id",
                                "evidence_type",
                                "object_id",
                                "source_revision_id",
                                "label",
                                "access_class",
                                "target_ids",
                            )
                            if key in receipt
                        }
                        required = {
                            "receipt_id",
                            "expected_count",
                            "evidence_id",
                            "evidence_type",
                            "object_id",
                            "source_revision_id",
                            "label",
                            "access_class",
                        }
                        receipt_status = receipt.get("status", receipt.get("verification_status"))
                        receipt_status_valid = receipt_status is None or (
                            isinstance(receipt_status, str)
                            and receipt_status.casefold().strip()
                            in {"verified", "pass", "ok", "complete", "accepted"}
                        )
                        receipt_not_rejected = all(
                            receipt.get(flag) is not False for flag in ("verified", "is_verified")
                        )
                        if (
                            required.issubset(candidate)
                            and receipt_status_valid
                            and receipt_not_rejected
                            and isinstance(candidate["receipt_id"], str)
                            and bool(candidate["receipt_id"])
                            and isinstance(candidate["expected_count"], int)
                            and not isinstance(candidate["expected_count"], bool)
                            and candidate["expected_count"] >= 0
                            and all(
                                isinstance(candidate[key], str) and candidate[key]
                                for key in required - {"expected_count"}
                            )
                            and str(candidate["access_class"]).casefold()
                            not in {"raw", "bronze", "unknown_review_required"}
                        ):
                            self._count_receipts[normalized_id] = candidate
            except ValueError as error:
                raise RuntimeConfigurationError(
                    "A referenced Socrata extraction-policy registry is invalid.",
                    code="SOCRATA_POLICY_REGISTRY_INVALID",
                ) from error
        if len(self._registry_policies) != len(expected_dataset_ids):
            raise RuntimeConfigurationError(
                "The Socrata extraction-policy registry is incomplete.",
                code="SOCRATA_POLICY_REGISTRY_INVALID",
            )

    @staticmethod
    def _dataset_id(asset: SourceAsset) -> str | None:
        if asset.external_id and ":" in asset.external_id:
            return asset.external_id.rsplit(":", 1)[-1].lower()
        for key in ("dataset_id", "socrata_id", "id"):
            value = asset.source_metadata.get(key)
            if isinstance(value, str) and value:
                return value.lower()
        resource = asset.source_metadata.get("resource")
        if isinstance(resource, Mapping):
            for key in ("id", "dataset_id", "socrata_id"):
                value = resource.get(key)
                if isinstance(value, str) and value:
                    return value.lower()
        return None

    @staticmethod
    def _policy(record: Mapping[str, Any], dataset_id: str) -> Mapping[str, Any] | None:
        def unwrap(value: object) -> Mapping[str, Any] | None:
            if not isinstance(value, Mapping):
                return None
            nested = value.get("policy")
            return nested if isinstance(nested, Mapping) else value

        direct = record.get("extraction_policy") or record.get("approved_extraction_policy")
        if direct is not None:
            return unwrap(direct)
        for key in ("dataset_policies", "extraction_policies", "datasets"):
            values = record.get(key)
            if isinstance(values, Mapping):
                candidate = values.get(dataset_id)
                unwrapped = unwrap(candidate)
                if unwrapped is not None:
                    return unwrapped
            if isinstance(values, list):
                for item in values:
                    if not isinstance(item, Mapping):
                        continue
                    if str(item.get("dataset_id") or item.get("id") or "").lower() == dataset_id:
                        candidate = item.get("extraction_policy") or item.get("policy")
                        unwrapped = unwrap(candidate)
                        if unwrapped is not None:
                            return unwrapped
        return None

    @staticmethod
    def _requires_policy(record: Mapping[str, Any]) -> bool:
        explicit = record.get("requires_extraction_policy", record.get("policy_required"))
        if isinstance(explicit, bool):
            return explicit
        mode = f"{record.get('access_mode', '')} {record.get('materialization', '')}".casefold()
        return str(record.get("priority", "")).upper() in {"P0", "P1"} and "partition" in mode

    def enrich(self, asset: SourceAsset) -> SourceAsset:
        dataset_id = self._dataset_id(asset)
        if dataset_id is None:
            return asset
        matches = [
            record
            for record in self._records
            if str(record.get("source_system_id", "")) == str(asset.source_system_id)
            and dataset_id
            in {
                str(value).lower()
                for value in (record.get("dataset_ids") or [])
                if isinstance(value, str)
            }
        ]
        if not matches:
            return asset
        record = matches[0]
        policy = self._policy(record, dataset_id) or self._registry_policies.get(dataset_id)
        if policy is None and self._requires_policy(record):
            raise ContractViolation(
                "A priority dataset has no released extraction policy.",
                code="SOCRATA_EXTRACTION_POLICY_REQUIRED",
                details={
                    "dataset_id": dataset_id,
                    "portfolio_id": str(record.get("portfolio_id", "")),
                },
            )
        if policy is None:
            return asset
        metadata = dict(asset.source_metadata)
        metadata["extraction_policy"] = dict(policy)
        metadata["portfolio_id"] = str(record.get("portfolio_id", ""))
        return asset.model_copy(update={"source_metadata": metadata})

    def execution_policy(self, asset: SourceAsset) -> MaterializationPolicy | None:
        """Select a dataset-specific record before its source-wide fallback."""

        dataset_id = self._dataset_id(asset)
        source_id = str(asset.source_system_id)
        source_matches = [
            (record, policy)
            for record, policy in self._execution_policies
            if str(record.get("source_system_id", "")) == source_id
        ]
        if dataset_id is not None:
            for record, policy in source_matches:
                dataset_ids = {
                    str(value).lower()
                    for value in (record.get("dataset_ids") or [])
                    if isinstance(value, str)
                }
                if dataset_id in dataset_ids:
                    return policy
        for record, policy in source_matches:
            if not record.get("dataset_ids"):
                return policy
        return None


class _PlannerAdapter:
    def __init__(
        self,
        planner: Any,
        enrich: Callable[[SourceAsset], SourceAsset],
        policy_for_url: Callable[[str], str],
        known_policy_ids: frozenset[str] = frozenset(),
    ) -> None:
        self._planner = planner
        self._enrich = enrich
        self._policy_for_url = policy_for_url
        self._known_policy_ids = known_policy_ids

    def plan_snapshot(self, asset: SourceAsset, previous: Any) -> SnapshotPlan:
        plan = self._planner.plan_snapshot(self._enrich(asset), previous)
        parts = [
            part.model_copy(
                update={
                    "request": part.request.model_copy(
                        update={
                            "host_policy_id": (
                                part.request.host_policy_id
                                if part.request.host_policy_id in self._known_policy_ids
                                else self._policy_for_url(str(part.request.url))
                            )
                        }
                    )
                }
            )
            for part in plan.parts
        ]
        return plan.model_copy(update={"parts": parts})


class _FixedSnapshotPlanner:
    """Return the policy-inspected plan without planning the source twice."""

    def __init__(self, plan: SnapshotPlan) -> None:
        self._plan = plan

    def plan_snapshot(self, asset: SourceAsset, previous: Any) -> SnapshotPlan:
        del asset, previous
        return self._plan


class _PolicyAliasHttpClient:
    """Translate known profile IDs to P07's one-policy-per-host boundary."""

    def __init__(
        self,
        delegate: ManagedHttpClient,
        policy_for_url: Callable[[str], str],
        aliases: frozenset[str],
    ) -> None:
        self._delegate = delegate
        self._policy_for_url = policy_for_url
        self._aliases = aliases

    async def fetch(self, request: FetchRequest, context: RunContext) -> Any:
        if request.host_policy_id in self._aliases:
            request = request.model_copy(
                update={"host_policy_id": self._policy_for_url(str(request.url))}
            )
        return await self._delegate.fetch(request, context)


class _ManagedSourceProvider:
    """Provider callbacks backed exclusively by the P07 managed HTTP client."""

    def __init__(self, http: ManagedHttpClient, policy_for_url: Callable[[str], str]) -> None:
        self._http = http
        self._policy_for_url = policy_for_url
        self._context: contextvars.ContextVar[RunContext | None] = contextvars.ContextVar(
            "cpdi_source_run_context", default=None
        )

    @contextlib.contextmanager
    def bind(self, context: RunContext) -> Iterator[None]:
        token = self._context.set(context)
        try:
            yield
        finally:
            self._context.reset(token)

    def _run_context(self) -> RunContext:
        value = self._context.get()
        if value is None:
            raise RuntimeConfigurationError(
                "Source provider is not bound to an orchestration run.",
                code="SOURCE_PROVIDER_CONTEXT_REQUIRED",
            )
        return value

    async def _fetch(self, request: FetchRequest) -> bytes:
        fetched = await self._http.fetch(request, self._run_context())
        try:
            return fetched.local_spool_path.read_bytes()
        finally:
            fetched.local_spool_path.unlink(missing_ok=True)

    def _request(
        self,
        source_id: str,
        url: str,
        *,
        query: list[tuple[str, str]] | None = None,
        expected: list[str] | None = None,
    ) -> FetchRequest:
        return FetchRequest(
            source_system_id=source_id,
            asset_id=f"discovery-{source_id}",
            url=url,
            query=query or [],
            headers={"Accept": "application/json"},
            host_policy_id=self._policy_for_url(url),
            expected_content_types=expected or ["application/json"],
            idempotency_key=canonical_json_hash([source_id, url, query or []]),
        )

    async def json(
        self, source_id: str, url: str, query: list[tuple[str, str]]
    ) -> Mapping[str, Any]:
        try:
            value = json.loads(await self._fetch(self._request(source_id, url, query=query)))
        except (TypeError, ValueError) as error:
            raise ContractViolation(
                "Source provider returned invalid JSON.", code="SOURCE_PROVIDER_JSON_INVALID"
            ) from error
        if not isinstance(value, Mapping):
            raise ContractViolation(
                "Source provider returned a non-object document.", code="SOURCE_PROVIDER_SHAPE"
            )
        return value

    async def official_json(self, source_id: str, url: str) -> Mapping[str, Any]:
        """Load a JSON discovery surface without retaining response rows as metadata."""

        try:
            value = json.loads(await self._fetch(self._request(source_id, url)))
        except (TypeError, ValueError) as error:
            raise ContractViolation(
                "Official source returned invalid JSON.", code="SOURCE_PROVIDER_JSON_INVALID"
            ) from error
        if isinstance(value, Mapping) and (
            isinstance(value.get("paths"), Mapping) or isinstance(value.get("endpoints"), list)
        ):
            return value
        if not isinstance(value, Mapping | list):
            raise ContractViolation(
                "Official source returned an unsupported JSON document.",
                code="SOURCE_PROVIDER_SHAPE",
            )
        # Some official APIs expose data (often a top-level array) at their
        # discovery URL rather than an OpenAPI document.  Catalog the bounded
        # endpoint itself and intentionally discard all response rows here.
        return {
            "endpoints": [
                {
                    "id": f"{source_id}:discovery-endpoint",
                    "url": url,
                    "method": "GET",
                    "kind": "rest",
                    "format": "json",
                    "content_type": "application/json",
                    "requestable": True,
                }
            ]
        }

    async def socrata(self, domain: str, offset: int, limit: int) -> Mapping[str, Any]:
        return await self.json(
            "socrata-www-datos-gov-co",
            "https://api.us.socrata.com/api/catalog/v1",
            [("search_context", domain), ("limit", str(limit)), ("offset", str(offset))],
        )

    async def socrata_scroll(self, domain: str, scroll_id: str, limit: int) -> Mapping[str, Any]:
        return await self.json(
            "socrata-www-datos-gov-co",
            "https://api.us.socrata.com/api/catalog/v1",
            [
                ("domains", domain),
                ("search_context", domain),
                ("only", "datasets"),
                ("scroll_id", scroll_id),
                ("limit", str(limit)),
            ],
        )

    async def nada(self, domain: str, page: int, page_size: int) -> Mapping[str, Any]:
        return await self.json(
            "dane-anda-nada",
            f"https://{domain}/index.php/api/catalog",
            [("page", str(page)), ("size", str(page_size))],
        )

    async def arcgis(self, url: str) -> Mapping[str, Any]:
        return await self.json("dane-geoportal-arcgis", url, [])

    async def web(self, url: str) -> Mapping[str, Any]:
        request = self._request("dane-web-publications", url, expected=["text/html"])
        fetched = await self._http.fetch(request, self._run_context())
        try:
            return {
                "request_url": str(fetched.observation.request_url),
                "final_url": str(fetched.observation.final_url),
                "status_code": fetched.observation.status_code,
                "content_type": fetched.detected_content_type or "text/html",
                "html": fetched.local_spool_path.read_text(encoding="utf-8", errors="replace"),
                "selected_headers": fetched.observation.selected_headers,
            }
        finally:
            fetched.local_spool_path.unlink(missing_ok=True)


def _all_host_requirements() -> tuple[Any, ...]:
    requirements: list[Any] = []
    for module_name in (
        "cpdi_source_socrata",
        "cpdi_source_nada",
        "cpdi_source_arcgis",
        "cpdi_source_web",
    ):
        requirements.extend(importlib.import_module(module_name).HOST_POLICY_REQUIREMENTS)
    from cpdi_source_web import OFFICIAL_HOST_POLICY_REQUIREMENTS

    requirements.extend(OFFICIAL_HOST_POLICY_REQUIREMENTS)
    return tuple(requirements)


def _official_host_policy_ids() -> Mapping[str, str]:
    return importlib.import_module("cpdi_source_web").OFFICIAL_HOST_POLICY_IDS


def _host_policies() -> tuple[HostPolicy, ...]:
    """Merge requirements by host so official profiles may share DANE hosts."""
    by_host: dict[str, list[Any]] = {}
    for requirement in _all_host_requirements():
        by_host.setdefault(requirement.host_pattern.rstrip(".").lower(), []).append(requirement)
    official_ids = _official_host_policy_ids()
    standard_ids: dict[str, str] = {}
    for module_name in (
        "cpdi_source_socrata",
        "cpdi_source_nada",
        "cpdi_source_arcgis",
        "cpdi_source_web",
    ):
        module = importlib.import_module(module_name)
        for name in dir(module):
            if name.endswith("HOST_POLICY_ID"):
                value = getattr(module, name)
                if isinstance(value, str):
                    standard_ids.update(
                        {
                            str(item.source_system_id): value
                            for item in module.HOST_POLICY_REQUIREMENTS
                        }
                    )
    grouped: dict[str, list[tuple[str, list[Any]]]] = {}
    for host, requirements in sorted(by_host.items()):
        profile_ids = [
            str(official_ids[item.source_system_id])
            for item in requirements
            if item.source_system_id in official_ids
        ]
        policy_id = (
            profile_ids[0]
            if profile_ids
            else next(
                (
                    standard_ids[str(item.source_system_id)]
                    for item in requirements
                    if str(item.source_system_id) in standard_ids
                ),
                f"host-{canonical_json_hash(host)[:24]}",
            )
        )
        grouped.setdefault(str(policy_id), []).append((host, requirements))
    policies: list[HostPolicy] = []
    for policy_id, entries in sorted(grouped.items()):
        requirements = [item for _, values in entries for item in values]
        kwargs: dict[str, Any] = {
            "host_policy_id": policy_id,
            "allowed_schemes": {"https"},
            "allowed_hosts": {host for host, _ in entries},
            "allowed_redirect_hosts": {host for host, _ in entries},
            "max_concurrency": 2,
            "requests_per_second": 2,
            "burst": 4,
            "connect_timeout_seconds": 10,
            "read_timeout_seconds": 60,
            "max_response_bytes": max(
                int(item.max_response_bytes_hint or 536_870_912) for item in requirements
            ),
            "retryable_status_codes": {408, 425, 429, 500, 502, 503, 504},
            "max_attempts": 3,
            "user_agent": "cpdi-orchestration/1.0",
        }
        if "allowed_methods" in HostPolicy.model_fields:
            method_sources = {str(item.source_system_id) for item in requirements}
            post_sources = method_sources.intersection({"dane-cenu-public-rest", "dane-sipsa-rest"})
            kwargs["allowed_methods"] = {"GET", "HEAD"} | ({"POST"} if post_sources else set())
            kwargs["retryable_methods"] = {"GET", "HEAD"} | ({"POST"} if post_sources else set())
        policies.append(HostPolicy(**kwargs))
    by_host_policy: dict[str, HostPolicy] = {}
    for policy in policies:
        for host in policy.allowed_hosts:
            by_host_policy[host] = policy
    registered_policy_ids = {policy.host_policy_id for policy in policies}
    for source_id, profile_policy_id in sorted(official_ids.items()):
        if profile_policy_id in registered_policy_ids:
            continue
        requirement = next(
            item for item in _all_host_requirements() if str(item.source_system_id) == source_id
        )
        primary = by_host_policy[requirement.host_pattern.rstrip(".").lower()]
        policies.append(
            primary.model_copy(
                update={
                    "host_policy_id": profile_policy_id,
                    "allowed_hosts": set(),
                    "allowed_redirect_hosts": set(),
                }
            )
        )
        registered_policy_ids.add(profile_policy_id)
    return tuple(policies)


def _policy_lookup(policies: tuple[HostPolicy, ...]) -> Callable[[str], str]:
    by_host = {host: policy.host_policy_id for policy in policies for host in policy.allowed_hosts}

    def lookup(url: str) -> str:
        from urllib.parse import urlsplit

        host = urlsplit(url).hostname
        if not host or host.rstrip(".").lower() not in by_host:
            raise ContractViolation("Source URL host is not approved.", code="HOST_NOT_ALLOWED")
        return by_host[host.rstrip(".").lower()]

    return lookup


def _factory(path: str) -> Callable[..., Any]:
    module_name, separator, name = path.partition(":")
    if not separator:
        raise ContractViolation(
            "Source factory reference is invalid.", code="FACTORY_REFERENCE_INVALID"
        )
    exported = getattr(importlib.import_module(module_name), name, None)
    if not callable(exported):
        raise ContractViolation("Source factory is not exported.", code="FACTORY_NOT_EXPORTED")
    return exported


def _bind_provider(
    instance: Any, dependencies: SourcePureDependencies, provider: Callable[..., Any]
) -> Any:
    """Rebuild a public connector class with its optional provider injected."""
    parameters = list(inspect.signature(type(instance)).parameters.values())
    injectable = next(
        (
            parameter
            for parameter in parameters[1:]
            if parameter.default is not inspect.Parameter.empty
            and parameter.kind
            in {inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY}
        ),
        None,
    )
    if injectable is None:
        return instance
    if injectable.kind is inspect.Parameter.KEYWORD_ONLY:
        return type(instance)(dependencies, **{injectable.name: provider})
    return type(instance)(dependencies, provider)


def _source_bindings(
    dependencies: SourcePureDependencies,
    provider: _ManagedSourceProvider,
    portfolio: _PortfolioPolicy,
    known_policy_ids: frozenset[str] = frozenset(),
) -> dict[str, _SourceBinding]:
    providers: dict[str, Callable[..., Any]] = {
        "P09": provider.socrata,
        "P10": provider.nada,
        "P11": provider.arcgis,
        "P12": provider.web,
    }
    result: dict[str, _SourceBinding] = {}
    from cpdi_source_web import OFFICIAL_SOURCE_DESCRIPTORS

    official_source_ids = {str(item.source_system_id) for item in OFFICIAL_SOURCE_DESCRIPTORS}
    for descriptor in SOURCE_DESCRIPTORS:
        if str(descriptor.source_system_id) in official_source_ids:
            continue
        instance = _factory(descriptor.discoverer_factory)(dependencies)
        if descriptor.package_id == "P09":
            # Keep the legacy offset loader available to injected tests while
            # production composition explicitly selects resource-ID scrolling.
            discoverer = type(instance)(
                dependencies,
                scroll_page_loader=provider.socrata_scroll,
            )
        else:
            discoverer = _bind_provider(instance, dependencies, providers[descriptor.package_id])
        result[str(descriptor.source_system_id)] = _SourceBinding(
            descriptor=discoverer.descriptor,
            discoverer=discoverer,
            planner=_PlannerAdapter(
                _factory(descriptor.planner_factory)(dependencies),
                portfolio.enrich,
                provider._policy_for_url,
                known_policy_ids,
            ),
            interpreter=_factory(descriptor.interpreter_factory)(dependencies),
        )

    from cpdi_source_web import (
        OFFICIAL_ENDPOINT_PROFILES,
        OFFICIAL_SOURCE_DESCRIPTORS,
        build_official_connector,
    )

    for profile, descriptor in zip(
        OFFICIAL_ENDPOINT_PROFILES, OFFICIAL_SOURCE_DESCRIPTORS, strict=True
    ):
        document_loader = provider.web
        if profile.format == "json":

            async def load_official_json(
                url: str,
                source_system_id: str = profile.source_system_id,
            ) -> Mapping[str, Any]:
                return await provider.official_json(source_system_id, url)

            document_loader = load_official_json
        discoverer, planner, interpreter = build_official_connector(
            profile.profile_id, dependencies, document_loader
        )
        result[str(descriptor.source_system_id)] = _SourceBinding(
            descriptor=descriptor,
            discoverer=discoverer,
            planner=_PlannerAdapter(
                planner, portfolio.enrich, provider._policy_for_url, known_policy_ids
            ),
            interpreter=interpreter,
        )
    return result


def _qualified_producer_silver_contract(contract: Any) -> Any:
    """Make a producer silver contract usable by P06 without changing its identity."""
    table_name = str(contract.table_name)
    if "." not in table_name:
        table_name = f"{contract.zone}.{table_name}"
    if contract.zone != "silver" or table_name.split(".", 1)[0] != "silver":
        raise RuntimeConfigurationError(
            "A producer silver contract must target the silver schema.",
            code="SOURCE_SILVER_CONTRACT_INVALID",
        )
    return contract.model_copy(update={"table_name": table_name})


class _SocrataSilverNormalizerAdapter(_ProducerSilverNormalizerAdapter):
    def __init__(
        self,
        target_contract: Any,
        source_asset: SourceAsset | None,
        source_revision: SourceRevisionSummary | None,
        evidence: tuple[EvidenceRef, ...],
    ) -> None:
        super().__init__(target_contract)
        from cpdi_source_socrata import SOCRATA_SILVER_NORMALIZER

        self._normalizer = SOCRATA_SILVER_NORMALIZER
        self._source_asset = source_asset
        self._source_revision = source_revision
        self._evidence = evidence

    def normalize(self, batches: Sequence[ParsedBatch], **_: Any) -> tuple[ParsedBatch, ...]:
        if self._source_asset is None or self._source_revision is None:
            raise ContractViolation(
                "Socrata normalization requires source asset and revision evidence.",
                code="SOURCE_NORMALIZER_EVIDENCE_INVALID",
            )
        from cpdi_source_socrata import SocrataNormalizationContext

        context = SocrataNormalizationContext(
            source_asset=self._source_asset,
            source_revision=self._source_revision,
            evidence=self._evidence,
        )
        normalized: list[ParsedBatch] = []
        for item in batches:
            output = self._normalizer.normalize(item, context)
            normalized.append(
                ParsedBatch(
                    contract=self.target_contract,
                    batch=output.batch,
                    lineage=output.lineage,
                )
            )
        return tuple(normalized)


class _WebSilverNormalizerAdapter(_ProducerSilverNormalizerAdapter):
    def __init__(
        self,
        target_contract: Any,
        source_system_id: str,
        source_asset: SourceAsset | None,
        source_revision: SourceRevisionSummary | None,
        evidence: tuple[EvidenceRef, ...],
        geography_references: Any | None,
    ) -> None:
        super().__init__(target_contract)
        from cpdi_source_web import SILVER_NORMALIZER_REGISTRY

        self._normalizer = SILVER_NORMALIZER_REGISTRY.build(source_system_id)
        self._source_system_id = source_system_id
        self._source_asset = source_asset
        self._source_revision = source_revision
        self._evidence = evidence
        self._geography_references = geography_references

    def _enrich_rows(
        self, rows: list[dict[str, Any]], quality_result: Any | None
    ) -> tuple[list[dict[str, Any]], str]:
        """Add reviewed P14 context and a conservative P13 pending state."""
        if self._geography_references is None or isinstance(
            self._geography_references, _UnavailableGeographyReferences
        ):
            raise ContractViolation(
                "Official-source normalization requires a public geography reference.",
                code="SOURCE_GEOGRAPHY_CONTEXT_UNAVAILABLE",
            )
        resolver = GeographyResolver(self._geography_references)
        aliases = tuple(getattr(self._normalizer.profile, "geography_code_aliases", ()))
        normalized_aliases = {
            re.sub(r"[^a-z0-9]+", "_", alias.casefold()).strip("_") for alias in aliases
        }
        enriched: list[dict[str, Any]] = []
        geography_versions: set[str] = set()
        quality_status = (
            quality_result.get("status")
            if isinstance(quality_result, Mapping)
            else getattr(quality_result, "status", None)
        )
        for row in rows:
            candidate = next(
                (
                    value
                    for key, value in row.items()
                    if re.sub(r"[^a-z0-9]+", "_", str(key).casefold()).strip("_")
                    in normalized_aliases
                    and value not in (None, "")
                ),
                None,
            )
            if candidate is None:
                raise ContractViolation(
                    "Official-source normalization requires a geography code.",
                    code="SOURCE_GEOGRAPHY_CONTEXT_UNAVAILABLE",
                )
            resolution = resolver.resolve(
                GeographyResolutionRequest(value=str(candidate), code=str(candidate)),
                ReadContext(trace_id="p21-silver-enrichment", purpose_code="geography"),
            )
            if resolution.status != "resolved" or resolution.selected is None:
                raise ContractViolation(
                    "A source geography could not be resolved by P14.",
                    code="SOURCE_GEOGRAPHY_CONTEXT_UNAVAILABLE",
                )
            geography_versions.add(str(resolution.selected.geography_version_id))
            item = dict(row)
            item.update(
                {
                    "geography_version_id": resolution.selected.geography_version_id,
                    "geography_resolution_status": "resolved",
                    "geography_resolution_method": resolution.rule_version,
                    # P13 has not run yet; do not let the source normalizer
                    # manufacture a passing quality claim.
                    "quality_status": quality_status or item.get("quality_status") or "warning",
                    "quality_anomaly_ids": (
                        item.get("quality_anomaly_ids")
                        if quality_status == "pass"
                        else item.get("quality_anomaly_ids") or ["P13_PENDING"]
                    ),
                }
            )
            enriched.append(item)
        if len(geography_versions) != 1:
            raise ContractViolation(
                "Official-source normalization requires one source-pinned P14 geography version.",
                code="SOURCE_GEOGRAPHY_CONTEXT_UNAVAILABLE",
            )
        return enriched, next(iter(geography_versions))

    def normalize(self, batches: Sequence[ParsedBatch], **kwargs: Any) -> tuple[ParsedBatch, ...]:
        if self._source_asset is None or self._source_revision is None:
            raise ContractViolation(
                "Official-source normalization requires source asset and revision evidence.",
                code="SOURCE_NORMALIZER_EVIDENCE_INVALID",
            )
        from cpdi_source_web import SilverNormalizationContext

        revision_id = str(self._source_revision.revision_id)
        evidence = self._evidence[0] if self._evidence else None
        if evidence is None:
            raise ContractViolation(
                "Official-source normalization requires source evidence.",
                code="SOURCE_NORMALIZER_EVIDENCE_INVALID",
            )
        resolver = GeographyResolver(self._geography_references)
        enriched_rows, geography_version_id = self._enrich_rows(
            [row for item in batches for row in item.batch.to_pylist()],
            kwargs.get("quality_result"),
        )
        context = SilverNormalizationContext(
            source_system_id=self._source_system_id,
            source_asset_id=str(self._source_asset.asset_id),
            source_revision_id=revision_id,
            evidence_id=str(evidence.evidence_id),
            evidence_type=evidence.evidence_type,
            source_file_key=str(batches[0].lineage.source_file_key),
            pipeline_run_id=str(kwargs.get("context").pipeline_run_id),
            access_class=self._source_asset.access_class,
            geography_resolver=resolver,
            geography_version_id=geography_version_id,
            # P12 requires an actual P13 result pinned to this source
            # revision.  P21 only forwards an explicitly declared result;
            # absence remains a producer-owned fail-closed error.
            quality_result=kwargs.get("quality_result"),
        )
        records = {"records": enriched_rows}
        output = self._normalizer.normalize(records, context)
        return tuple(
            ParsedBatch(contract=self.target_contract, batch=item.batch, lineage=item.lineage)
            for item in output
        )


class _GeihSilverNormalizerAdapter(_ProducerSilverNormalizerAdapter):
    def __init__(
        self,
        target_contract: Any,
        source_asset: SourceAsset | None,
        source_revision: SourceRevisionSummary | None,
        evidence: tuple[EvidenceRef, ...],
    ) -> None:
        super().__init__(target_contract)
        self._source_asset = source_asset
        self._source_revision = source_revision
        self._evidence = evidence

    @staticmethod
    def _package_period(asset: SourceAsset) -> str:
        metadata = asset.source_metadata
        for key in ("package_period", "period"):
            value = metadata.get(key)
            if isinstance(value, str) and re.fullmatch(r"2026-(?:0[1-6])", value):
                return value
        match = re.search(r"2026-(?:0[1-6])", str(asset.external_id or ""))
        if match:
            return match.group(0)
        raise ContractViolation(
            "GEIH normalization requires an explicit package period.",
            code="SOURCE_NORMALIZER_EVIDENCE_INVALID",
        )

    def normalize(self, batches: Sequence[ParsedBatch], **_: Any) -> tuple[ParsedBatch, ...]:
        if self._source_asset is None or self._source_revision is None or not self._evidence:
            raise ContractViolation(
                "GEIH normalization requires source asset and revision evidence.",
                code="SOURCE_NORMALIZER_EVIDENCE_INVALID",
            )
        from cpdi_source_nada import (
            GeihAggregateContext,
            NadaGeihAggregateNormalizer,
            build_geih_2026_mapping,
        )

        metadata = self._source_asset.source_metadata
        geography_map = metadata.get("geography_map")
        if not isinstance(geography_map, Mapping):
            geography_map = {}
        evidence = self._evidence[0]
        period = self._package_period(self._source_asset)
        normalizer = NadaGeihAggregateNormalizer(
            build_geih_2026_mapping(period),
            GeihAggregateContext(
                package_period=period,
                source_asset_id=str(self._source_asset.asset_id),
                source_revision_id=str(self._source_revision.revision_id),
                evidence_id=str(evidence.evidence_id),
                evidence_type=evidence.evidence_type,
                geography_version_id=str(metadata.get("geography_version_id") or ""),
                geography_map=geography_map,
            ),
        )
        table = pa.Table.from_batches([item.batch for item in batches])
        output = normalizer.normalize(table)
        lineage = batches[0].lineage.model_copy(
            update={
                "parser_id": "cpdi-source-nada.geih-silver-normalizer",
                "parser_version": "1.0.0",
            }
        )
        return tuple(
            ParsedBatch(contract=self.target_contract, batch=batch, lineage=lineage)
            for batch in output.to_batches()
        )


def _producer_silver_normalizer_registry(
    geography_references: Any | None = None,
) -> _ProducerSilverNormalizerRegistry:
    """Compose P09/P10/P12 exports into the single P21 resolver protocol."""
    from cpdi_source_nada import NADA_GEIH_AGGREGATE_TABLE_CONTRACT, NADA_SOURCE_SYSTEM_ID
    from cpdi_source_socrata import (
        SOCRATA_SILVER_REGISTRY,
        SOCRATA_SILVER_TABLE_CONTRACTS,
        SOCRATA_SOURCE_SYSTEM_ID,
    )
    from cpdi_source_web import SILVER_NORMALIZATION_PROFILES

    socrata_contracts = {
        f"silver.{contract.table_name}": _qualified_producer_silver_contract(contract)
        for contract in SOCRATA_SILVER_TABLE_CONTRACTS
    }
    registrations: list[_SilverProducerRegistration] = []
    for registry_key, policy in SOCRATA_SILVER_REGISTRY.items():
        parts = registry_key.split(":", 2)
        if len(parts) != 3:
            continue
        _, domain, dataset_id = parts
        external_id = f"{domain}:{dataset_id}"
        policy_table = str(policy.table_name)
        target_contract = socrata_contracts.get(
            policy_table if policy_table.startswith("silver.") else f"silver.{policy_table}"
        )
        if target_contract is None:
            continue
        registrations.append(
            _SilverProducerRegistration(
                source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
                target_contract=target_contract,
                matches=lambda asset, external_id=external_id: asset.external_id == external_id,
                factory=lambda asset, revision, evidence, target_contract=target_contract: (
                    _SocrataSilverNormalizerAdapter(target_contract, asset, revision, evidence)
                ),
            )
        )

    for profile in SILVER_NORMALIZATION_PROFILES:
        target_contract = _qualified_producer_silver_contract(profile.contract)

        def web_factory(
            asset: SourceAsset,
            revision: SourceRevisionSummary | None,
            evidence: tuple[EvidenceRef, ...],
            *,
            profile: Any = profile,
            target_contract: Any = target_contract,
        ) -> _WebSilverNormalizerAdapter:
            return _WebSilverNormalizerAdapter(
                target_contract,
                profile.source_system_id,
                asset,
                revision,
                evidence,
                geography_references,
            )

        registrations.append(
            _SilverProducerRegistration(
                source_system_id=profile.source_system_id,
                target_contract=target_contract,
                matches=lambda asset, profile=profile: (
                    asset.source_metadata.get("profile_id") == profile.source_system_id
                    or str(asset.external_id or "").split(":", 1)[0] == profile.source_system_id
                    or asset.source_system_id == profile.source_system_id
                ),
                factory=web_factory,
            )
        )

    geih_target = _qualified_producer_silver_contract(NADA_GEIH_AGGREGATE_TABLE_CONTRACT)
    registrations.append(
        _SilverProducerRegistration(
            source_system_id=NADA_SOURCE_SYSTEM_ID,
            target_contract=geih_target,
            matches=lambda asset: (
                asset.resource_kind == "nada_study"
                and "DANE-DIMPE-GEIH-2026" in str(asset.external_id or "")
            ),
            factory=lambda asset, revision, evidence: _GeihSilverNormalizerAdapter(
                geih_target, asset, revision, evidence
            ),
        )
    )
    return _ProducerSilverNormalizerRegistry(registrations)


def _run_async(value: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(value)
    raise RuntimeConfigurationError(
        "Synchronous Dagster stage cannot run inside an active event loop.",
        code="ASYNC_STAGE_CONTEXT_INVALID",
    )


def _resolve_sync(value: Any) -> Any:
    """Resolve an async package callback at the synchronous Dagster boundary."""

    return _run_async(value) if inspect.isawaitable(value) else value


class _ManagedCompanySourceAdapter:
    """Bind the bounded company lane to P07 HTTP and P03 immutable raw storage."""

    def __init__(
        self,
        *,
        http: Any,
        raw: RawPreservationService,
        catalog: SQLiteCatalogState,
        context: RunContext,
    ) -> None:
        self._http = http
        self._raw = raw
        self._catalog = catalog
        self._context = context
        self._pending: dict[str, tuple[FetchRequest, FetchedResponse]] = {}
        self._async_runner = asyncio.Runner()
        self._closed = False

    @staticmethod
    def _filters(request: SourceFetchRequest) -> tuple[Any, ...]:
        from cpdi_source_socrata import SocrataFilter

        operators = {
            "eq": "=",
            "gte": ">=",
            "lte": "<=",
            "normalized_nit_eq": "normalized_digits_eq",
        }
        return tuple(
            SocrataFilter.from_mapping(
                {
                    "column": item.field,
                    "operator": operators[item.operator],
                    "value": item.value,
                }
            )
            for item in request.filters
        )

    def fetch(self, request: SourceFetchRequest) -> BoundedSocrataResponse:
        from cpdi_source_socrata import SocrataPaginationStrategy

        if request.max_rows > 50_000:
            raise ContractViolation(
                "Company source row bound exceeds one deterministic Socrata page.",
                code="COMPANY_COUNTERPARTY_PAGE_BOUND_UNSUPPORTED",
            )
        strategy = SocrataPaginationStrategy(page_size=request.max_rows, max_pages=1)
        pages = strategy.plan_pages(
            domain="www.datos.gov.co",
            socrata_id=request.dataset_id,
            row_count=request.max_rows,
            api_version="soda2",
            filters=self._filters(request),
            select_columns=request.columns,
        )
        if len(pages) != 1:
            raise ContractViolation(
                "Company source request did not produce one bounded Socrata page.",
                code="COMPANY_COUNTERPARTY_PAGE_PLAN_INVALID",
            )
        page = pages[0]
        fetch_request = FetchRequest(
            source_system_id=request.source_system_id,
            asset_id=request.asset_id,
            url=page.url,
            query=list(page.query),
            headers={"Accept": "application/json"},
            host_policy_id=request.host_policy_id,
            expected_content_types=["application/json"],
            max_response_bytes=request.max_bytes,
            idempotency_key=request.idempotency_key,
        )
        fetched = self._async_runner.run(self._http.fetch(fetch_request, self._context))
        try:
            body = fetched.local_spool_path.read_bytes()
            try:
                decoded = json.loads(body)
            except (UnicodeDecodeError, TypeError, ValueError, json.JSONDecodeError):
                raise ContractViolation(
                    "Managed Socrata response is not valid JSON.",
                    code="COMPANY_COUNTERPARTY_SOURCE_JSON_INVALID",
                ) from None
            if not isinstance(decoded, list) or any(
                not isinstance(row, Mapping) for row in decoded
            ):
                raise ContractViolation(
                    "Managed Socrata response is not a row array.",
                    code="COMPANY_COUNTERPARTY_SOURCE_SHAPE_INVALID",
                )
            if fetched.observation.status_code != 200 or fetched.classification not in {
                "expected_data",
                "empty",
            }:
                raise ContractViolation(
                    "Managed Socrata response is not releasable data.",
                    code="COMPANY_COUNTERPARTY_SOURCE_RESPONSE_INVALID",
                )
            pending_hash = canonical_json_hash([request.idempotency_key, fetched.sha256.hex_digest])
            pending_id = f"pending-{pending_hash[:40]}"
            if pending_id in self._pending:
                raise Conflict("Company source response token is duplicated.")
            self._pending[pending_id] = (fetch_request, fetched)
            return BoundedSocrataResponse(
                source_system_id=request.source_system_id,
                dataset_id=request.dataset_id,
                asset_id=request.asset_id,
                revision_id=pending_id,
                url=request.url,
                status_code=fetched.observation.status_code,
                content_type=fetched.detected_content_type or "",
                body=body,
                rows=tuple(dict(row) for row in decoded),
                retrieved_at=fetched.observation.retrieved_at,
                page_count=1,
            )
        except BaseException:
            if all(value[1] is not fetched for value in self._pending.values()):
                fetched.local_spool_path.unlink(missing_ok=True)
            raise

    def preserve(
        self,
        *,
        response: BoundedSocrataResponse,
        manifest: Mapping[str, object],
    ) -> RawEvidenceCommit:
        try:
            fetch_request, fetched = self._pending.pop(response.revision_id)
        except KeyError:
            raise ContractViolation(
                "Managed company raw response is not pending preservation.",
                code="COMPANY_COUNTERPARTY_RAW_RESPONSE_UNKNOWN",
            ) from None
        safe_metadata = {
            key: value
            for key, value in manifest.items()
            if key not in {"revision_id", "request_url"}
        }
        preserved = self._raw.preserve(
            fetch_request,
            fetched,
            canonical_json_dumps(safe_metadata).encode("utf-8"),
            self._context,
        )
        with self._catalog.write(self._context) as session:
            revision = session.revisions.register_raw_revision(preserved.manifest)
        return RawEvidenceCommit(
            raw_commit_id=str(preserved.manifest_ref.key),
            revision_id=str(revision.revision_id),
            manifest_hash=preserved.manifest_ref.sha256.hex_digest,
        )

    def cleanup_pending(self) -> None:
        """Remove fetched spools that never crossed the raw-preservation boundary."""

        pending = tuple(self._pending.values())
        self._pending.clear()
        for _request, fetched in pending:
            fetched.local_spool_path.unlink(missing_ok=True)
        if not self._closed:
            close = getattr(self._http, "close", None)
            if callable(close):
                self._async_runner.run(close())
            self._async_runner.close()
            self._closed = True


class _P13CompanyQualityGate:
    """Evaluate normalized organization rows with versioned P13 rules."""

    _REQUIRED: ClassVar[Mapping[str, tuple[str, ...]]] = {
        "6cat-2gcs": ("source_dataset_id", "source_row_id", "company_id", "company_name"),
        "qmzu-gj57": (
            "source_dataset_id",
            "source_row_id",
            "organization_id",
            "counterparty_id",
            "counterparty_name",
        ),
        "jbjy-vk9h": (
            "source_dataset_id",
            "source_row_id",
            "counterparty_id",
            "counterparty_name",
            "event_date",
        ),
    }
    _FORBIDDEN: ClassVar[tuple[str, ...]] = (
        "account",
        "address",
        "bank",
        "birth",
        "cedula",
        "contact",
        "correo",
        "email",
        "fax",
        "phone",
        "representante",
        "supervisor",
        "telefono",
    )

    def __init__(self, context: RunContext) -> None:
        self._context = context

    def evaluate(
        self,
        *,
        dataset_id: str,
        rows: Sequence[Mapping[str, Any]],
        source_receipt: SourceEvidenceReceipt,
    ) -> QualityDecision:
        if dataset_id not in self._REQUIRED:
            raise ContractViolation(
                "Company quality target is not allowlisted.",
                code="COMPANY_COUNTERPARTY_QUALITY_TARGET_INVALID",
            )
        if not rows:
            return QualityDecision(
                decision_id=(
                    "quality-"
                    + canonical_json_hash([dataset_id, source_receipt.revision_id, "empty"])[:40]
                ),
                status="warning",
                rule_version="P13.company-counterparty.v1",
                reason_codes=("bounded_lookup_returned_no_rows",),
            )
        frame = pl.DataFrame([dict(row) for row in rows], infer_schema_length=len(rows))
        observed_schema = {name: str(dtype) for name, dtype in frame.schema.items()}
        evaluation = QualityEvaluationContext(
            target_id=dataset_id,
            table_contract_id=(
                "cpdi.silver.supersociedades_company_profiles.v1"
                if dataset_id == "6cat-2gcs"
                else "cpdi.silver.secop_procurement_demand.v1"
            ),
            source_revision_ids=[source_receipt.revision_id],
            lake_snapshot=LakeSnapshotRef(
                table_name=f"transient.company_counterparty_{dataset_id.replace('-', '_')}",
                snapshot_id=f"transient-{source_receipt.revision_id}",
                schema_hash=HashRef(hex_digest=canonical_json_hash(observed_schema)),
                row_count=len(rows),
                committed_at=source_receipt.retrieved_at,
            ),
            pipeline_run_id=self._context.pipeline_run_id,
        )
        specs = (
            QualityRuleSpec(
                rule_id=f"P13.company-counterparty.{dataset_id}.required_values",
                version=1,
                owner_package_id="P13",
                target_contract_id=evaluation.table_contract_id,
                mode="block",
                severity="high",
                description="Required normalized organization values are present.",
                parameters={"kind": "required_values", "columns": list(self._REQUIRED[dataset_id])},
            ),
            QualityRuleSpec(
                rule_id=f"P13.company-counterparty.{dataset_id}.sensitive_columns",
                version=1,
                owner_package_id="P13",
                target_contract_id=evaluation.table_contract_id,
                mode="block",
                severity="critical",
                description="Personal and contact columns are excluded.",
                parameters={
                    "kind": "sensitive_columns_excluded",
                    "forbidden_columns": list(self._FORBIDDEN),
                },
            ),
            QualityRuleSpec(
                rule_id=f"P13.company-counterparty.{dataset_id}.unique_source_rows",
                version=1,
                owner_package_id="P13",
                target_contract_id=evaluation.table_contract_id,
                mode="block",
                severity="high",
                description="Source row identities are unique inside the bounded response.",
                parameters={
                    "kind": "uniqueness",
                    "columns": ["source_dataset_id", "source_row_id"],
                },
            ),
        )
        results = tuple(
            PolarsQualityRule(spec, lambda _context: frame).evaluate(evaluation) for spec in specs
        )
        failures = tuple(
            sorted(result.rule_id for result in results if result.status in {"fail", "error"})
        )
        return QualityDecision(
            decision_id=(
                "quality-" + canonical_json_hash([item.quality_result_id for item in results])[:40]
            ),
            status="fail" if failures else "pass",
            rule_version="P13.company-counterparty.v1",
            reason_codes=failures,
        )


class RuntimeStageRunner:
    """Dispatch frozen Dagster assets to producer-owned public interfaces."""

    def __init__(
        self,
        *,
        object_store: ObjectStore,
        catalog: SQLiteCatalogState,
        ingestion: IngestionServices,
        parsers: ParseService,
        lake_commit: LakeCommitService,
        lake_reader_factory: Any,
        quality: QualityRunner,
        geography: GeographyResolver,
        metrics: MetricService,
        curated: Any,
        search_builder: SearchIndexBuilder,
        reports: ReportArtifactService,
        lake_contracts: Mapping[str, Any],
        source_bindings: Mapping[str, _SourceBinding],
        provider: _ManagedSourceProvider,
        work_dir: Path,
        portfolio: _PortfolioPolicy | None = None,
        clock: Any | None = None,
        normalizer_registry: Any | None = None,
        report_execution: Any | None = None,
        report_request_reader: Any | None = None,
        report_callbacks: Any | None = None,
    ) -> None:
        self.object_store = object_store
        self.catalog = catalog
        self.ingestion = ingestion
        self.parsers = parsers
        self.lake_commit = lake_commit
        self._lake_reader_factory = lake_reader_factory
        self.quality = quality
        self.geography = geography
        self.metrics = metrics
        self.curated = curated
        self.search_builder = search_builder
        self.reports = reports
        self.report_execution = report_execution
        self.report_request_reader = report_request_reader
        self.report_callbacks = report_callbacks
        self.lake_contracts = dict(lake_contracts)
        self.source_bindings = dict(source_bindings)
        self.provider = provider
        self.work_dir = Path(work_dir)
        self.portfolio = portfolio
        self.clock = clock or _SystemClock()
        self.materialization = MaterializationController() if portfolio is not None else None
        self.normalizer_registry = normalizer_registry

    @staticmethod
    def _context(payload: Mapping[str, Any]) -> RunContext:
        value = payload.get("run_context")
        if isinstance(value, RunContext):
            return value
        run_id = str(payload.get("pipeline_run_id") or payload.get("run_id") or "")
        key = str(payload.get("idempotency_key") or f"dagster:{run_id}")
        if not run_id or len(key) < 8:
            raise RuntimeConfigurationError(
                "A stage requires a valid orchestration run context.", code="RUN_CONTEXT_REQUIRED"
            )
        return RunContext(
            trace_id=str(payload.get("trace_id") or "dagster"),
            pipeline_run_id=run_id,
            package_id="P21",
            idempotency_key=key,
            requested_by=str(payload.get("requested_by") or "dagster"),
        )

    @staticmethod
    def _source_id(payload: Mapping[str, Any]) -> str:
        tags = payload.get("tags") or {}
        value = payload.get("source_system_id") or tags.get("cpdi/source_system_id")
        if not isinstance(value, str) or not value or value == "unset":
            raise ContractViolation(
                "A source stage requires a source ID.", code="SOURCE_ID_REQUIRED"
            )
        return value

    @staticmethod
    def _asset_id(payload: Mapping[str, Any]) -> str:
        tags = payload.get("tags") or {}
        value = payload.get("asset_id") or tags.get("cpdi/asset_id")
        if not isinstance(value, str) or not value or value == "unset":
            raise ContractViolation(
                "An asset stage requires an asset ID.", code="ASSET_ID_REQUIRED"
            )
        return value

    def _revision_id(self, payload: Mapping[str, Any], context: RunContext, asset_id: str) -> str:
        tags = payload.get("tags") or {}
        value = payload.get("revision_id") or tags.get("cpdi/revision_id")
        if isinstance(value, str) and value and value != "unset":
            return value
        with self.catalog.read(
            ReadContext(trace_id=context.trace_id, purpose_code="parse")
        ) as session:
            current = session.revisions.get_current(asset_id)
        if current is None:
            raise ContractViolation("No current raw revision exists.", code="RAW_REVISION_REQUIRED")
        return str(current.revision_id)

    def _manifest(self, source_id: str, asset_id: str, revision_id: str) -> RawArtifactManifest:
        key = source_manifest_key(source_id, asset_id, revision_id)
        stat = self.object_store.stat(key)
        digest = stat.sha256
        if digest is None:
            with self.object_store.open_reader(
                ObjectRef(
                    bucket=stat.bucket,
                    key=stat.key,
                    sha256=HashRef(hex_digest="0" * 64),
                    size_bytes=stat.size_bytes,
                    content_type=stat.metadata.content_type,
                )
            ) as reader:
                digest = HashRef(hex_digest=hashlib.sha256(reader.read()).hexdigest())
        ref = ObjectRef(
            bucket=stat.bucket,
            key=stat.key,
            sha256=digest,
            size_bytes=stat.size_bytes,
            content_type=stat.metadata.content_type,
        )
        with self.object_store.open_reader(ref) as reader:
            return RawArtifactManifest.model_validate_json(reader.read())

    def _contract(self, source_id: str, payload: Mapping[str, Any]) -> Any:
        contracts = _table_contracts()
        contract_id = payload.get("table_contract_id")
        if contract_id:
            try:
                return contracts[str(contract_id)]
            except KeyError:
                raise ContractViolation(
                    "Requested table contract is not registered.", code="TABLE_CONTRACT_REQUIRED"
                ) from None
        binding = self.source_bindings.get(source_id)
        if binding is None or not binding.descriptor.table_contract_ids:
            raise ContractViolation("Source has no table contract.", code="TABLE_CONTRACT_REQUIRED")
        return contracts[str(binding.descriptor.table_contract_ids[0])]

    def _ensure_source_descriptor(
        self,
        binding: _SourceBinding,
        context: RunContext,
    ) -> Any:
        """Register a released descriptor before the first scan of a fresh catalog.

        Catalog enablement remains operator-owned: descriptor upserts update only
        the payload and never re-enable a source that an operator disabled.
        """

        descriptor = binding.discoverer.descriptor
        try:
            with self.catalog.read(
                ReadContext(trace_id=context.trace_id, purpose_code="source_bootstrap")
            ) as session:
                current = session.source_systems.get(descriptor.source_system_id)
        except NotFound:
            current = None
        if current == descriptor:
            return current
        with self.catalog.write(context) as session:
            return session.source_systems.upsert_descriptor(descriptor)

    def _run_discovery(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        source_id = self._source_id(payload)
        binding = self.source_bindings.get(source_id)
        if binding is None:
            raise ContractViolation(
                "Source descriptor is not configured.", code="SOURCE_NOT_CONFIGURED"
            )
        self._ensure_source_descriptor(binding, context)
        request = DiscoveryRequest(
            source_system_id=source_id,
            seed=str(payload.get("seed") or binding.descriptor.base_urls[0]),
            scan_run_id="pending",
            max_items=int(payload.get("max_items", 1000)),
        )
        with self.provider.bind(context):
            return _run_async(self.ingestion.discovery.run(binding.discoverer, request, context))

    def _persist_source(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        source_id = self._source_id(payload)
        binding = self.source_bindings.get(source_id)
        if binding is None:
            raise ContractViolation(
                "Source descriptor is not configured.", code="SOURCE_NOT_CONFIGURED"
            )
        return self._ensure_source_descriptor(binding, context)

    @staticmethod
    def _safe_error_code(error: Exception) -> str:
        detail = getattr(error, "to_error_detail", None)
        if callable(detail):
            with contextlib.suppress(Exception):
                code = detail().code
                if isinstance(code, str) and code:
                    return code[:100]
        code = getattr(error, "code", None)
        return str(code or type(error).__name__).upper()[:100]

    @classmethod
    def _is_stale_fallback_error(cls, error: Exception) -> bool:
        if isinstance(error, DependencyUnavailable | TimeoutError | ConnectionError):
            return True
        return cls._safe_error_code(error) in {
            "DNS_FAILED",
            "DNS_EMPTY",
            "FETCH_RETRIES_EXHAUSTED",
            "FETCH_MAINTENANCE_HTML",
            "FETCH_ERROR_BODY",
            "FETCH_UNSUPPORTED",
            "RESPONSE_TOO_LARGE",
            "SNAPSHOT_COUNT_OBSERVATION_INVALID",
            "SNAPSHOT_DATA_COUNT_INVALID",
            "SNAPSHOT_COUNT_RECONCILIATION_INCOMPLETE",
            "SNAPSHOT_COUNT_MISMATCH",
            "SNAPSHOT_NO_REVISION",
        }

    def _record_materialization_event(
        self,
        event_type: str,
        asset_id: str,
        decision: MaterializationDecision,
        context: RunContext,
        **extra: Any,
    ) -> None:
        if context.dry_run:
            return
        payload = {**decision.event_payload(), **extra}
        with self.catalog.write(context) as session:
            session.events.append(event_type, "asset", asset_id, payload)

    def _maybe_record_promotion_candidate(
        self,
        asset_id: str,
        decision: MaterializationDecision,
        context: RunContext,
    ) -> None:
        threshold = decision.policy.promotion_review_after_requests
        if (
            threshold is None
            or decision.intent not in {"preview", "analysis", "report"}
            or context.dry_run
        ):
            return
        with self.catalog.read(
            ReadContext(trace_id=context.trace_id, purpose_code="materialization_policy")
        ) as session:
            events = session.events.list_for_object(
                "asset", asset_id, CursorPageRequest(limit=100)
            ).items
        candidates = [
            event
            for event in events
            if event.event_type == "materialization_promotion_candidate"
            and event.payload.get("portfolio_id") == decision.policy.portfolio_id
        ]
        if candidates:
            return
        demand_events = [
            event
            for event in events
            if event.event_type in {"materialization_fetch_started", "materialization_cache_hit"}
            and event.payload.get("portfolio_id") == decision.policy.portfolio_id
            and event.payload.get("execution_intent") in {"preview", "analysis", "report"}
        ]
        if len(demand_events) < threshold:
            return
        with self.catalog.write(context) as session:
            session.events.append(
                "materialization_promotion_candidate",
                "asset",
                asset_id,
                {
                    "portfolio_id": decision.policy.portfolio_id,
                    "source_system_id": decision.policy.source_system_id,
                    "observed_demand_requests": len(demand_events),
                    "promotion_review_after_requests": threshold,
                    "review_required": True,
                    "automatic_promotion": False,
                },
            )

    def _reused_snapshot_result(
        self,
        *,
        binding: _SourceBinding,
        asset: SourceAsset,
        revision: SourceRevisionSummary,
        warning: str,
    ) -> SnapshotRunResult:
        manifest = self._manifest(
            str(asset.source_system_id), str(asset.asset_id), str(revision.revision_id)
        )
        interpretation = binding.interpreter.interpret(manifest)
        if interpretation.revision_id != revision.revision_id:
            raise ContractViolation(
                "Cached interpretation revision does not match the catalog.",
                code="INTERPRETATION_REVISION_MISMATCH",
            )
        manifest_key = source_manifest_key(
            asset.source_system_id, asset.asset_id, revision.revision_id
        )
        return SnapshotRunResult(
            asset_id=asset.asset_id,
            revision=revision,
            interpretation=interpretation,
            checkpoint=None,
            status="unchanged",
            evidence=[
                EvidenceRef(
                    evidence_id=f"manifest-{revision.revision_id}",
                    evidence_type="source_manifest",
                    object_id=manifest_key.root,
                    source_revision_id=revision.revision_id,
                    label="Reused immutable raw source manifest",
                    access_class=asset.access_class,
                    as_of=revision.retrieved_at,
                    uri=f"object://{manifest.body.bucket}/{manifest_key.root}",
                )
            ],
            warnings=[warning],
        )

    def _run_snapshot(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        source_id = self._source_id(payload)
        asset_id = self._asset_id(payload)
        binding = self.source_bindings.get(source_id)
        if binding is None:
            raise ContractViolation(
                "Source descriptor is not configured.", code="SOURCE_NOT_CONFIGURED"
            )
        with self.catalog.read(
            ReadContext(trace_id=context.trace_id, purpose_code="snapshot")
        ) as session:
            asset = session.assets.get(asset_id)
            previous = session.revisions.get_current(asset_id)
        with self.provider.bind(context):
            plan = binding.planner.plan_snapshot(asset, previous)
            if plan.asset_id != asset.asset_id:
                raise ContractViolation(
                    "Snapshot plan does not match asset.", code="SNAPSHOT_ASSET_MISMATCH"
                )
            policy = self.portfolio.execution_policy(asset) if self.portfolio else None
            controller = self.materialization
            if policy is None or controller is None:
                return _run_async(
                    self.ingestion.snapshots.run(
                        _FixedSnapshotPlanner(plan),
                        binding.interpreter,
                        asset,
                        previous,
                        context,
                    )
                )

            now = self.clock.now_utc()
            decision = controller.decide(
                policy=policy,
                plan=plan,
                previous=previous,
                request=payload.get("request"),
                now=now,
            )
            if decision.action == "defer":
                self._record_materialization_event(
                    "materialization_deferred", asset_id, decision, context
                )
                code = (
                    "MATERIALIZATION_CATALOG_ONLY"
                    if decision.reason_code == "CATALOG_ONLY_DATA_BLOCKED"
                    else "MATERIALIZATION_ON_DEMAND_REQUIRED"
                )
                raise ContractViolation(
                    "The released materialization policy deferred this data snapshot.",
                    code=code,
                    details={
                        "portfolio_id": policy.portfolio_id,
                        "reason_code": decision.reason_code,
                    },
                )
            if decision.action == "reuse":
                if previous is None:  # Defensive: the controller cannot emit this state.
                    raise RuntimeConfigurationError(
                        "A cache decision had no revision.",
                        code="MATERIALIZATION_DECISION_INVALID",
                    )
                self._record_materialization_event(
                    "materialization_cache_hit",
                    asset_id,
                    decision,
                    context,
                    revision_id=str(previous.revision_id),
                )
                self._maybe_record_promotion_candidate(asset_id, decision, context)
                return self._reused_snapshot_result(
                    binding=binding,
                    asset=asset,
                    revision=previous,
                    warning="MATERIALIZATION_CACHE_HIT",
                )

            self._record_materialization_event(
                "materialization_fetch_started", asset_id, decision, context
            )
            self._maybe_record_promotion_candidate(asset_id, decision, context)
            try:
                result = _run_async(
                    self.ingestion.snapshots.run(
                        _FixedSnapshotPlanner(plan),
                        binding.interpreter,
                        asset,
                        previous,
                        context,
                    )
                )
            except Exception as error:
                safe_code = self._safe_error_code(error)
                with self.catalog.read(
                    ReadContext(trace_id=context.trace_id, purpose_code="snapshot_fallback")
                ) as session:
                    current = session.revisions.get_current(asset.asset_id)
                prior_is_still_current = (
                    previous is not None
                    and current is not None
                    and current.revision_id == previous.revision_id
                )
                if (
                    prior_is_still_current
                    and self._is_stale_fallback_error(error)
                    and controller.permits_stale_fallback(policy, previous, self.clock.now_utc())
                ):
                    self._record_materialization_event(
                        "materialization_stale_fallback",
                        asset_id,
                        decision,
                        context,
                        revision_id=str(previous.revision_id),
                        upstream_error_code=safe_code,
                    )
                    return self._reused_snapshot_result(
                        binding=binding,
                        asset=asset,
                        revision=previous,
                        warning=f"MATERIALIZATION_STALE_FALLBACK_{safe_code}",
                    )
                self._record_materialization_event(
                    "materialization_fetch_failed",
                    asset_id,
                    decision,
                    context,
                    upstream_error_code=safe_code,
                    prior_revision_remained_current=prior_is_still_current,
                )
                raise
            self._record_materialization_event(
                "materialization_fetch_completed",
                asset_id,
                decision,
                context,
                revision_id=str(result.revision.revision_id),
                snapshot_status=result.status,
            )
            return result

    def _silver_normalizer(
        self,
        source_id: str,
        asset_id: str,
        source_contract: Any,
        target_contract: Any,
        *,
        source_asset: SourceAsset | None = None,
        source_revision: SourceRevisionSummary | None = None,
        evidence: tuple[EvidenceRef, ...] = (),
        context: RunContext | None = None,
    ) -> Any:
        registry = self.normalizer_registry
        if registry is not None:
            resolver = getattr(registry, "resolve", None)
            if callable(resolver):
                resolver_kwargs: dict[str, Any] = {
                    "source_system_id": source_id,
                    "source_asset_id": asset_id,
                    "source_contract": source_contract,
                    "target_contract": target_contract,
                }
                if source_asset is not None:
                    resolver_kwargs["source_asset"] = source_asset
                if source_revision is not None:
                    resolver_kwargs["source_revision"] = source_revision
                if evidence:
                    resolver_kwargs["evidence"] = evidence
                if context is not None:
                    resolver_kwargs["context"] = context
                normalizer = resolver(**resolver_kwargs)
                if normalizer is not None:
                    return normalizer
            elif isinstance(registry, Mapping):
                for key in (
                    (
                        source_id,
                        asset_id,
                        str(source_contract.contract_id),
                        str(target_contract.contract_id),
                    ),
                    (source_id, asset_id),
                    source_id,
                    str(source_contract.contract_id),
                    str(target_contract.contract_id),
                    "default",
                ):
                    normalizer = registry.get(key)
                    if normalizer is not None:
                        return normalizer
        binding = self.source_bindings.get(source_id)
        normalizer = getattr(binding, "normalizer", None) if binding is not None else None
        if normalizer is not None:
            return normalizer
        raise ContractViolation(
            "An exact source-to-silver normalizer is not configured.",
            code="SOURCE_NORMALIZER_UNAVAILABLE",
            details={
                "source_system_id": source_id,
                "source_asset_id": asset_id,
                "source_contract_id": str(source_contract.contract_id),
                "target_contract_id": str(target_contract.contract_id),
            },
        )

    @staticmethod
    def _normalize_silver(
        normalizer: Any,
        batches: Sequence[ParsedBatch],
        *,
        source_id: str,
        asset_id: str,
        revision_id: str,
        source_contract: Any,
        target_contract: Any,
        context: RunContext,
        quality_result: Any | None = None,
    ) -> tuple[ParsedBatch, ...]:
        operation = getattr(normalizer, "normalize", normalizer)
        if not callable(operation):
            raise ContractViolation(
                "The configured silver normalizer is not callable.",
                code="SOURCE_NORMALIZER_INVALID",
            )
        operation_kwargs = {
            "source_system_id": source_id,
            "source_asset_id": asset_id,
            "source_revision_id": revision_id,
            "source_contract": source_contract,
            "target_contract": target_contract,
            "context": context,
        }
        if quality_result is not None:
            operation_kwargs["quality_result"] = quality_result
        result = operation(tuple(batches), **operation_kwargs)
        try:
            normalized = tuple(result)
        except TypeError:
            raise ContractViolation(
                "The silver normalizer did not return batches.", code="SOURCE_NORMALIZER_INVALID"
            ) from None
        if not normalized:
            raise ContractViolation(
                "The silver normalizer returned no batches.", code="SOURCE_NORMALIZER_EMPTY"
            )
        source_hashes = tuple(schema_hash(item.batch.schema).hex_digest for item in batches)
        normalized_hashes = tuple(schema_hash(item.batch.schema).hex_digest for item in normalized)
        if normalized_hashes == source_hashes:
            raise ContractViolation(
                "Silver output is an unchanged parser-schema copy.",
                code="SOURCE_NORMALIZER_SCHEMA_UNCHANGED",
            )
        for item in normalized:
            if not isinstance(item, ParsedBatch) or item.contract != target_contract:
                raise ContractViolation(
                    "Silver normalizer output does not match the target contract.",
                    code="SOURCE_NORMALIZER_SCHEMA_INVALID",
                )
            if str(item.lineage.source_revision_id) != revision_id:
                raise ContractViolation(
                    "Silver normalizer output has foreign revision lineage.",
                    code="SOURCE_NORMALIZER_EVIDENCE_INVALID",
                )
        return normalized

    def _parse_and_commit(self, payload: Mapping[str, Any], context: RunContext, zone: str) -> Any:
        source_id = self._source_id(payload)
        asset_id = self._asset_id(payload)
        revision_id = self._revision_id(payload, context, asset_id)
        manifest = self._manifest(source_id, asset_id, revision_id)
        contract = self._contract(source_id, payload)
        source_asset: SourceAsset | None = None
        source_revision: SourceRevisionSummary | None = None
        evidence: tuple[EvidenceRef, ...] = ()
        if zone == "silver":
            with self.catalog.read(
                ReadContext(trace_id=context.trace_id, purpose_code="silver")
            ) as session:
                source_asset = session.assets.get(asset_id)
                source_revision = session.revisions.get(revision_id)
            evidence = (
                EvidenceRef(
                    evidence_id=f"source-revision-{revision_id}",
                    evidence_type="source_revision",
                    object_id=revision_id,
                    source_revision_id=revision_id,
                    label="P01 source revision evidence",
                    access_class=manifest.access_class,
                ),
            )
        runtime_id = f"{contract.contract_id}:{zone}"
        runtime_contract = self.lake_contracts.get(runtime_id)
        normalizer = None
        quality_result = None
        if zone == "silver":
            requested_target_id = payload.get("silver_table_contract_id")
            if requested_target_id is not None:
                requested_target = self.lake_contracts.get(str(requested_target_id))
                if requested_target is None or requested_target.zone != "silver":
                    raise ContractViolation(
                        "The declared silver target contract is not registered.",
                        code="SILVER_TARGET_CONTRACT_REQUIRED",
                    )
                runtime_contract = requested_target
            quality_result = self._validated_silver_quality_result(
                payload.get("quality_result"), revision_id, target_id=asset_id
            )
            normalizer = self._silver_normalizer(
                source_id,
                asset_id,
                contract,
                runtime_contract or contract,
                source_asset=source_asset,
                source_revision=source_revision,
                evidence=evidence,
                context=context,
            )
            runtime_contract = getattr(normalizer, "target_contract", None) or runtime_contract
        if runtime_contract is None:
            raise ContractViolation(
                "Zone table contract is not registered.", code="TABLE_CONTRACT_REQUIRED"
            )
        artifact = self.parsers.prepare(manifest.body, self.work_dir / "parse" / revision_id)
        options = dict(payload.get("parser_options") or {})
        options.update({"source_revision_id": revision_id, "source_asset_id": asset_id})
        if payload.get("parser_hint"):
            options["parser_hint"] = payload["parser_hint"]
        plan = self.parsers.plan(artifact, contract, options)
        batches = tuple(self.parsers.parse(artifact, plan, context))
        state = self.parsers.last_execution_state
        if state is None:
            raise ContractViolation(
                "Parser did not emit execution state.", code="PARSE_STATE_MISSING"
            )
        summary = self.parsers.summarize(state)
        declared_partition = None
        if payload.get("partition_values") is not None:
            if runtime_contract.write_mode != "replace_partition":
                raise ContractViolation(
                    "Partition values are valid only for replace-partition targets.",
                    code="PARTITION_VALUES_UNEXPECTED",
                )
            declared_partition = _declared_partition_values(
                runtime_contract, payload["partition_values"]
            )
        if not batches:
            if declared_partition is None:
                raise ContractViolation(
                    "An empty source requires an explicit governed partition declaration.",
                    code="EMPTY_PARTITION_DECLARATION_REQUIRED",
                )
            batches = (
                _empty_contract_batch(
                    runtime_contract,
                    asset_id=asset_id,
                    revision_id=revision_id,
                    source_file_key=str(manifest.body.key.root),
                    pipeline_run_id=str(context.pipeline_run_id),
                ),
            )
            # A zero-row replacement carries no values to transform.  The
            # trusted target contract supplies only the empty Arrow schema.
            normalizer = None
        if normalizer is not None:
            batches = self._normalize_silver(
                normalizer,
                batches,
                source_id=source_id,
                asset_id=asset_id,
                revision_id=revision_id,
                source_contract=contract,
                target_contract=runtime_contract,
                context=context,
                quality_result=quality_result,
            )
            batches = self._apply_reviewed_quality_state(batches, quality_result)
        runtime_batches = tuple(
            ParsedBatch(contract=runtime_contract, batch=item.batch, lineage=item.lineage)
            for item in batches
        )
        commit_idempotency_suffix = payload.get("_commit_idempotency_suffix")
        if commit_idempotency_suffix is not None and (
            not isinstance(commit_idempotency_suffix, str)
            or _COMMIT_IDEMPOTENCY_SUFFIX.fullmatch(commit_idempotency_suffix) is None
        ):
            raise ContractViolation(
                "The internal lake commit idempotency suffix is invalid.",
                code="COMMIT_IDEMPOTENCY_SUFFIX_INVALID",
            )
        idempotency_key = f"{context.idempotency_key}:{zone}:{asset_id}:{revision_id}"
        if commit_idempotency_suffix:
            idempotency_key = f"{idempotency_key}:{commit_idempotency_suffix}"
        if sum(item.batch.num_rows for item in runtime_batches) == 0:
            if declared_partition is None:
                raise ContractViolation(
                    "A zero-row partition requires explicit governed partition values.",
                    code="EMPTY_PARTITION_DECLARATION_REQUIRED",
                )
            groups = (_PartitionCommitGroup(values=declared_partition, batches=runtime_batches),)
        else:
            groups = _partition_commit_groups(runtime_contract, runtime_batches)
            if declared_partition is not None and (
                len(groups) != 1 or groups[0].values != declared_partition
            ):
                raise ContractViolation(
                    "Observed rows do not match the declared target partition.",
                    code="PARTITION_VALUES_MISMATCH",
                )
        if not groups:
            raise ContractViolation(
                "A replace-partition stream has no governed partition value.",
                code="PARTITION_VALUE_MISSING",
            )
        operations: list[tuple[LakeCommitRequest, tuple[ParsedBatch, ...]]] = []
        for group in groups:
            group_key = idempotency_key
            if group.values:
                group_key = f"{group_key}:partition-{canonical_json_hash(group.values)[:24]}"
            operations.append(
                (
                    LakeCommitRequest(
                        idempotency_key=group_key,
                        table_contract_id=runtime_contract.contract_id,
                        table_contract_version=runtime_contract.contract_version,
                        target_table=runtime_contract.table_name,
                        write_mode=runtime_contract.write_mode,
                        source_revision_ids=[revision_id],
                        partition_values=group.values,
                        expected_schema_hash=schema_hash(group.batches[0].batch.schema),
                        pipeline_run_id=context.pipeline_run_id,
                    ),
                    group.batches,
                )
            )
        if len(operations) == 1:
            request, commit_batches = operations[0]
            result = self.lake_commit.commit(request, commit_batches, context)
            commit_output: dict[str, Any] = {"commit": result}
        else:
            commit_many = getattr(self.lake_commit, "commit_many", None)
            if not callable(commit_many):
                raise ContractViolation(
                    "Multi-partition replacement requires an atomic lake service.",
                    code="MULTI_PARTITION_COMMIT_REQUIRES_ATOMIC_SERVICE",
                )
            results = tuple(commit_many(tuple(operations), context))
            if len(results) != len(operations):
                raise ContractViolation(
                    "Atomic lake commit returned incomplete partition results.",
                    code="MULTI_PARTITION_COMMIT_INCOMPLETE",
                )
            commit_output = {"commit": results[0], "commits": results}
        with self.catalog.write(context) as session:
            session.revisions.mark_parse_status(revision_id, "parsed", summary, None)
        return {"parse": summary, **commit_output}

    @staticmethod
    def _entity_identifier_key() -> bytes:
        raw_path = os.environ.get("ENTITY_IDENTIFIER_KEY_FILE", "").strip()
        if not raw_path:
            raise ContractViolation(
                "Entity graph projection requires an operator-mounted identifier key.",
                code="ENTITY_IDENTIFIER_KEY_REQUIRED",
            )
        path = Path(raw_path)
        try:
            descriptor = path.stat()
            payload = path.read_bytes().strip()
        except OSError:
            raise ContractViolation(
                "Entity graph identifier key is unavailable.",
                code="ENTITY_IDENTIFIER_KEY_REQUIRED",
            ) from None
        if (
            not path.is_absolute()
            or path.is_symlink()
            or not path.is_file()
            or descriptor.st_mode & 0o077
            or not 16 <= len(payload) <= 4096
        ):
            raise ContractViolation(
                "Entity graph identifier key is invalid.",
                code="ENTITY_IDENTIFIER_KEY_INVALID",
            )
        return payload

    @staticmethod
    def _company_activation_path() -> Path:
        for parent in Path(__file__).resolve().parents:
            candidate = (
                parent
                / "releases"
                / "native_stack_r1"
                / "data"
                / "company-counterparty-activation.json"
            )
            if candidate.is_file():
                return candidate
        raise RuntimeConfigurationError(
            "Company-counterparty activation is unavailable.",
            code="COMPANY_COUNTERPARTY_ACTIVATION_REQUIRED",
        )

    @staticmethod
    def _commit_result_dict(value: Any | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return {
            "commit_id": str(value.commit_id),
            "target_table": str(value.target_table),
            "snapshot_id": str(value.snapshot_id) if value.snapshot_id is not None else None,
            "rows_written": int(value.rows_written),
            "files_written": int(value.files_written),
            "schema_hash": value.schema_hash.hex_digest,
            "source_revision_ids": [str(item) for item in value.source_revision_ids],
        }

    def _commit_company_graph(self, result: Any, context: RunContext) -> dict[str, Any]:
        receipts = tuple(result.source_receipts)
        revision_ids = sorted({str(item.revision_id) for item in receipts})
        assets_by_revision: dict[str, set[str]] = {}
        evidence_by_revision: dict[str, set[str]] = {}
        dataset_revisions: dict[str, set[str]] = {}
        for item in receipts:
            revision_id = str(item.revision_id)
            assets_by_revision.setdefault(revision_id, set()).add(str(item.asset_id))
            evidence_by_revision.setdefault(revision_id, set()).update(
                {str(item.evidence_id), str(item.revision_evidence_id)}
            )
            dataset_revisions.setdefault(str(item.dataset_id), set()).add(revision_id)
        if not revision_ids or any(len(values) != 1 for values in assets_by_revision.values()):
            raise ContractViolation(
                "Company graph lacks complete source revision lineage.",
                code="COMPANY_COUNTERPARTY_LINEAGE_INCOMPLETE",
            )
        asset_by_revision = {
            revision_id: next(iter(values)) for revision_id, values in assets_by_revision.items()
        }
        materialization_id = str(result.receipt.run_id)

        def row_revisions(row: Mapping[str, Any], *, fallback: Sequence[str] = ()) -> list[str]:
            values = row.get("source_revision_ids")
            if isinstance(values, list | tuple):
                selected = sorted({str(item) for item in values if str(item)})
            elif row.get("source_revision_id") is not None:
                selected = [str(row["source_revision_id"])]
            else:
                selected = sorted({str(item) for item in fallback})
            if not selected or any(item not in asset_by_revision for item in selected):
                raise ContractViolation(
                    "A Company 360 output row lacks exact source revision lineage.",
                    code="COMPANY_COUNTERPARTY_OUTPUT_LINEAGE_INCOMPLETE",
                )
            return selected

        def evidence_ids(row: Mapping[str, Any], revisions: Sequence[str]) -> list[str]:
            values: set[str] = set()
            direct = row.get("evidence_ids")
            if isinstance(direct, list | tuple):
                values.update(str(item) for item in direct if str(item))
            if row.get("evidence_id") is not None:
                values.add(str(row["evidence_id"]))
            encoded = row.get("evidence")
            if isinstance(encoded, str):
                try:
                    payload = json.loads(encoded)
                except json.JSONDecodeError:
                    payload = None
                if isinstance(payload, list):
                    values.update(
                        str(item["evidence_id"])
                        for item in payload
                        if isinstance(item, Mapping) and item.get("evidence_id")
                    )
            for revision_id in revisions:
                values.update(evidence_by_revision.get(revision_id, set()))
            return sorted(values)

        def finite_number(value: Any, *, field: str) -> float | None:
            if value is None:
                return None
            try:
                parsed = float(value)
            except (TypeError, ValueError):
                raise ContractViolation(
                    "A Company 360 numeric source value is invalid.",
                    code="COMPANY_COUNTERPARTY_NUMERIC_VALUE_INVALID",
                    field=field,
                ) from None
            if not math.isfinite(parsed):
                raise ContractViolation(
                    "A Company 360 numeric source value is invalid.",
                    code="COMPANY_COUNTERPARTY_NUMERIC_VALUE_INVALID",
                    field=field,
                )
            return parsed

        entity_rows = tuple(result.graph.projection.entity_rows())
        relationship_rows = tuple(result.graph.projection.relationship_rows())
        entity_schema = pa.schema(
            [
                pa.field("entity_id", pa.string(), nullable=False),
                pa.field("entity_type", pa.string(), nullable=False),
                pa.field("preferred_name", pa.string(), nullable=False),
                pa.field("status", pa.string(), nullable=False),
                pa.field("review_status", pa.string(), nullable=False),
                pa.field("identifier_summaries", pa.string(), nullable=False),
                pa.field("evidence", pa.string(), nullable=False),
                pa.field("names", pa.list_(pa.string()), nullable=False),
                pa.field("facts", pa.string(), nullable=False),
                pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                pa.field("normalized_names", pa.list_(pa.string()), nullable=False),
                pa.field("identifier_search_tokens", pa.list_(pa.string()), nullable=False),
                pa.field("warnings", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
                pa.field("updated_at", pa.timestamp("us", tz="UTC"), nullable=False),
            ]
        )
        relationship_schema = pa.schema(
            [
                pa.field("relationship_id", pa.string(), nullable=False),
                pa.field("relationship_type", pa.string(), nullable=False),
                pa.field("source_entity_id", pa.string(), nullable=False),
                pa.field("target_entity_id", pa.string(), nullable=False),
                pa.field("valid_from", pa.date32(), nullable=True),
                pa.field("valid_to", pa.date32(), nullable=True),
                pa.field("confidence", pa.float64(), nullable=True),
                pa.field("review_status", pa.string(), nullable=False),
                pa.field("evidence", pa.string(), nullable=False),
                pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
            ]
        )
        legal_entity_ids = sorted(
            str(row["entity_id"]) for row in entity_rows if row.get("entity_type") == "legal_entity"
        )
        if len(legal_entity_ids) != 1:
            raise ContractViolation(
                "Company 360 requires exactly one exact-identifier legal entity.",
                code="COMPANY_COUNTERPARTY_SUBJECT_ENTITY_AMBIGUOUS",
            )
        subject_entity_id = legal_entity_ids[0]
        profile_rows = [
            {
                "target_id": entity_id,
                "status": "warning" if result.graph.pattern_signals else "pass",
                "severity": "info" if result.graph.pattern_signals else "none",
                "source_revision_ids": revision_ids,
            }
            for entity_id in legal_entity_ids
        ]
        profile_schema = pa.schema(
            [
                pa.field("target_id", pa.string(), nullable=False),
                pa.field("status", pa.string(), nullable=False),
                pa.field("severity", pa.string(), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
            ]
        )
        company_profile_rows = tuple(
            {"materialization_id": materialization_id, **dict(row)} for row in entity_rows
        )
        company_relationship_rows = tuple(
            {"materialization_id": materialization_id, **dict(row)} for row in relationship_rows
        )
        company_profile_schema = pa.schema(
            [pa.field("materialization_id", pa.string(), nullable=False), *entity_schema]
        )
        company_relationship_schema = pa.schema(
            [pa.field("materialization_id", pa.string(), nullable=False), *relationship_schema]
        )

        observation_schema = pa.schema(
            [
                pa.field("materialization_id", pa.string(), nullable=False),
                pa.field("observation_id", pa.string(), nullable=False),
                pa.field("domain", pa.string(), nullable=False),
                pa.field("metric_code", pa.string(), nullable=False),
                pa.field("geography_code", pa.string(), nullable=False),
                pa.field("geography_version_id", pa.string(), nullable=False),
                pa.field("period_start", pa.date32(), nullable=False),
                pa.field("period_end", pa.date32(), nullable=False),
                pa.field("period_semantics", pa.string(), nullable=False),
                pa.field("entity_id", pa.string(), nullable=False),
                pa.field("entity_type", pa.string(), nullable=False),
                pa.field("value", pa.float64(), nullable=True),
                pa.field("unit", pa.string(), nullable=False),
                pa.field("estimate_status", pa.string(), nullable=False),
                pa.field("quality_status", pa.string(), nullable=False),
                pa.field("source_asset_id", pa.string(), nullable=False),
                pa.field("source_revision_id", pa.string(), nullable=False),
                pa.field("evidence_id", pa.string(), nullable=False),
                pa.field("evidence_type", pa.string(), nullable=False),
            ]
        )

        financial_rows: list[dict[str, Any]] = []
        financial_metrics = (
            ("operating_revenue", "operating_revenue", "period"),
            ("profit_loss", "profit_loss", "period"),
            ("total_assets", "total_assets", "stock"),
            ("total_liabilities", "total_liabilities", "stock"),
            ("total_equity", "total_equity", "stock"),
        )
        for source_row in result.normalized_rows_by_dataset.get(COMPANY_PROFILE_DATASET_ID, ()):
            try:
                year = int(source_row["financial_year"])
            except (KeyError, TypeError, ValueError):
                raise ContractViolation(
                    "A Company 360 financial year is invalid.",
                    code="COMPANY_COUNTERPARTY_FINANCIAL_PERIOD_INVALID",
                ) from None
            if not 1900 <= year <= 2200:
                raise ContractViolation(
                    "A Company 360 financial year is invalid.",
                    code="COMPANY_COUNTERPARTY_FINANCIAL_PERIOD_INVALID",
                )
            revision_id = str(source_row["source_revision_id"])
            asset_id = str(source_row["source_asset_id"])
            evidence_id = str(source_row["evidence_id"])
            row_id = str(source_row["source_row_id"])
            quality_status = str(source_row.get("quality_status") or source_row["quality_state"])
            for field, metric_code, period_semantics in financial_metrics:
                value = finite_number(source_row.get(field), field=field)
                if value is None:
                    continue
                observation_id = (
                    "company-observation-"
                    + canonical_json_hash(
                        {
                            "materialization_id": materialization_id,
                            "dataset_id": COMPANY_PROFILE_DATASET_ID,
                            "source_revision_id": revision_id,
                            "source_row_id": row_id,
                            "entity_id": subject_entity_id,
                            "metric_code": metric_code,
                        }
                    )[:32]
                )
                financial_rows.append(
                    {
                        "materialization_id": materialization_id,
                        "observation_id": observation_id,
                        "domain": "company_counterparty_financials",
                        "metric_code": metric_code,
                        "geography_code": "CO",
                        "geography_version_id": "country-iso3166-1-alpha2-v1",
                        "period_start": date(year, 1, 1),
                        "period_end": date(year, 12, 31),
                        "period_semantics": period_semantics,
                        "entity_id": subject_entity_id,
                        "entity_type": "legal_entity",
                        "value": value,
                        "unit": "source_unit_unspecified",
                        "estimate_status": "source_reported",
                        "quality_status": quality_status,
                        "source_asset_id": asset_id,
                        "source_revision_id": revision_id,
                        "evidence_id": evidence_id,
                        "evidence_type": "source_revision",
                    }
                )

        procurement_rows: list[dict[str, Any]] = []
        for source_row in result.normalized_rows_by_dataset.get(SECOP_CONTRACT_DATASET_ID, ()):
            event_date = source_row.get("event_date")
            if not isinstance(event_date, date):
                raise ContractViolation(
                    "A Company 360 procurement date is invalid.",
                    code="COMPANY_COUNTERPARTY_PROCUREMENT_PERIOD_INVALID",
                )
            revision_id = str(source_row["source_revision_id"])
            asset_id = str(source_row["source_asset_id"])
            evidence_id = str(source_row["evidence_id"])
            row_id = str(source_row["source_row_id"])
            quality_status = str(source_row.get("quality_status") or source_row["quality_state"])
            measures = [("contract_observation_count", 1.0, "record")]
            source_value = finite_number(source_row.get("measure_value"), field="measure_value")
            if source_value is not None:
                measures.append(
                    (
                        "contract_value",
                        source_value,
                        str(source_row.get("measure_unit") or "source_currency_unspecified"),
                    )
                )
            for metric_code, value, unit in measures:
                observation_id = (
                    "company-observation-"
                    + canonical_json_hash(
                        {
                            "materialization_id": materialization_id,
                            "dataset_id": SECOP_CONTRACT_DATASET_ID,
                            "source_revision_id": revision_id,
                            "source_row_id": row_id,
                            "entity_id": subject_entity_id,
                            "metric_code": metric_code,
                        }
                    )[:32]
                )
                procurement_rows.append(
                    {
                        "materialization_id": materialization_id,
                        "observation_id": observation_id,
                        "domain": "company_counterparty_procurement",
                        "metric_code": metric_code,
                        "geography_code": "CO",
                        "geography_version_id": "country-iso3166-1-alpha2-v1",
                        "period_start": event_date,
                        "period_end": event_date,
                        "period_semantics": "instant",
                        "entity_id": subject_entity_id,
                        "entity_type": "legal_entity",
                        "value": value,
                        "unit": unit,
                        "estimate_status": "source_reported",
                        "quality_status": quality_status,
                        "source_asset_id": asset_id,
                        "source_revision_id": revision_id,
                        "evidence_id": evidence_id,
                        "evidence_type": "source_revision",
                    }
                )

        candidate_rows = tuple(
            {"materialization_id": materialization_id, **dict(row)}
            for row in result.graph.candidates.candidate_rows()
        )
        candidate_schema = pa.schema(
            [
                pa.field("materialization_id", pa.string(), nullable=False),
                pa.field("candidate_pair_id", pa.string(), nullable=False),
                pa.field("left_observation_ref", pa.string(), nullable=False),
                pa.field("right_observation_ref", pa.string(), nullable=False),
                pa.field("source_system_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
                pa.field("evidence_ids", pa.list_(pa.string()), nullable=False),
                pa.field("blocking_rule_id", pa.string(), nullable=False),
                pa.field("match_probability", pa.float64(), nullable=False),
                pa.field("match_weight", pa.float64(), nullable=False),
                pa.field("feature_bayes_factors", pa.string(), nullable=False),
                pa.field("identifier_signal", pa.string(), nullable=False),
                pa.field("candidate_status", pa.string(), nullable=False),
                pa.field("decision_constraint", pa.string(), nullable=False),
                pa.field("review_status", pa.string(), nullable=False),
                pa.field("promotion_status", pa.string(), nullable=False),
                pa.field("auto_usable", pa.bool_(), nullable=False),
                pa.field("model_id", pa.string(), nullable=False),
                pa.field("model_version", pa.string(), nullable=False),
                pa.field("model_hash", pa.string(), nullable=False),
                pa.field("splink_version", pa.string(), nullable=False),
                pa.field("calibration_status", pa.string(), nullable=False),
            ]
        )
        signal_rows = tuple(
            {
                "materialization_id": materialization_id,
                "signal_id": item.signal_id,
                "entity_id": subject_entity_id,
                "signal_type": item.signal_type,
                "reason_code": item.reason_code,
                "summary": item.summary,
                "review_status": item.review_status,
                "rule_id": item.rule_id,
                "rule_version": item.rule_version,
                "input_hash": item.input_hash,
                "evidence_ids": list(item.evidence_ids),
                "source_revision_ids": list(item.source_revision_ids),
            }
            for item in result.graph.pattern_signals
        )
        signal_schema = pa.schema(
            [
                pa.field("materialization_id", pa.string(), nullable=False),
                pa.field("signal_id", pa.string(), nullable=False),
                pa.field("entity_id", pa.string(), nullable=False),
                pa.field("signal_type", pa.string(), nullable=False),
                pa.field("reason_code", pa.string(), nullable=False),
                pa.field("summary", pa.string(), nullable=False),
                pa.field("review_status", pa.string(), nullable=False),
                pa.field("rule_id", pa.string(), nullable=False),
                pa.field("rule_version", pa.string(), nullable=False),
                pa.field("input_hash", pa.string(), nullable=False),
                pa.field("evidence_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
            ]
        )

        lineage_rows: list[dict[str, Any]] = []

        def add_lineage(
            target_table: str,
            target_row_id: str,
            row: Mapping[str, Any],
            *,
            fallback: Sequence[str] = (),
        ) -> None:
            revisions = row_revisions(row, fallback=fallback)
            assets = row.get("source_asset_ids")
            source_assets = (
                sorted({str(item) for item in assets})
                if isinstance(assets, list | tuple)
                else sorted({asset_by_revision[item] for item in revisions})
            )
            row_evidence = evidence_ids(row, revisions)
            lineage_id = (
                "company-lineage-"
                + canonical_json_hash(
                    {
                        "materialization_id": materialization_id,
                        "target_table": target_table,
                        "target_row_id": target_row_id,
                        "source_asset_ids": source_assets,
                        "source_revision_ids": revisions,
                        "evidence_ids": row_evidence,
                    }
                )[:32]
            )
            lineage_rows.append(
                {
                    "materialization_id": materialization_id,
                    "lineage_id": lineage_id,
                    "target_table": target_table,
                    "target_row_id": target_row_id,
                    "source_asset_ids": source_assets,
                    "source_revision_ids": revisions,
                    "evidence_ids": row_evidence,
                }
            )

        for row in entity_rows:
            add_lineage("gold.entity_current", str(row["entity_id"]), row)
        for row in relationship_rows:
            add_lineage("gold.entity_relationship", str(row["relationship_id"]), row)
        for row in company_profile_rows:
            add_lineage("gold.company_counterparty_entity_profiles", str(row["entity_id"]), row)
        for row in company_relationship_rows:
            add_lineage(
                "gold.company_counterparty_entity_relationships",
                str(row["relationship_id"]),
                row,
            )
        for row in profile_rows:
            add_lineage("gold.quality_profiles", str(row["target_id"]), row, fallback=revision_ids)
        for row in candidate_rows:
            add_lineage(
                "gold.company_counterparty_match_candidates",
                str(row["candidate_pair_id"]),
                row,
            )
        for row in financial_rows:
            add_lineage(
                "gold.company_counterparty_financial_observations",
                str(row["observation_id"]),
                row,
            )
        for row in procurement_rows:
            add_lineage(
                "gold.company_counterparty_procurement_observations",
                str(row["observation_id"]),
                row,
            )
        for row in signal_rows:
            add_lineage("gold.company_counterparty_review_signals", str(row["signal_id"]), row)
        lineage_schema = pa.schema(
            [
                pa.field("materialization_id", pa.string(), nullable=False),
                pa.field("lineage_id", pa.string(), nullable=False),
                pa.field("target_table", pa.string(), nullable=False),
                pa.field("target_row_id", pa.string(), nullable=False),
                pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
                pa.field("evidence_ids", pa.list_(pa.string()), nullable=False),
            ]
        )

        operations: list[tuple[LakeCommitRequest, tuple[ParsedBatch, ...]]] = []
        operation_names: list[str] = []

        def queue_operation(
            contract_id: str,
            rows: Sequence[Mapping[str, Any]],
            schema: pa.Schema,
            *,
            suffix: str,
            fallback_revisions: Sequence[str],
        ) -> None:
            contract = self.lake_contracts[contract_id]
            materialized_rows = [dict(row) for row in rows]
            grouped: dict[str, list[dict[str, Any]]] = {}
            declared: set[str] = set()
            for row in materialized_rows:
                contributing = row_revisions(row, fallback=fallback_revisions)
                declared.update(contributing)
                grouped.setdefault(contributing[0], []).append(row)
            if not declared:
                declared.update(str(item) for item in fallback_revisions)
            if not declared or any(item not in asset_by_revision for item in declared):
                raise ContractViolation(
                    "A Company 360 Gold operation lacks source revisions.",
                    code="COMPANY_COUNTERPARTY_OUTPUT_LINEAGE_INCOMPLETE",
                )
            all_batch = pa.RecordBatch.from_pylist(materialized_rows, schema=schema)
            sink = pa.BufferOutputStream()
            with pa.ipc.new_stream(sink, schema) as writer:
                writer.write_batch(all_batch)
            content_hash = hashlib.sha256(sink.getvalue().to_pybytes()).hexdigest()
            parsed: list[ParsedBatch] = []
            for revision_id in sorted(declared):
                batch_rows = grouped.get(revision_id, [])
                batch = pa.RecordBatch.from_pylist(batch_rows, schema=schema)
                parsed.append(
                    ParsedBatch(
                        contract=contract,
                        batch=batch,
                        lineage=BatchLineage(
                            source_asset_id=asset_by_revision[revision_id],
                            source_revision_id=revision_id,
                            source_file_key=(
                                f"company-counterparty/{materialization_id}/{suffix}/"
                                f"composite-{content_hash[:24]}/{revision_id}"
                            ),
                            source_row_start=0 if batch.num_rows else None,
                            source_row_end=batch.num_rows - 1 if batch.num_rows else None,
                            parser_id="cpdi-p21.company-counterparty",
                            parser_version="1.1.0",
                            pipeline_run_id=context.pipeline_run_id,
                        ),
                    )
                )
            commit_identity_hash = canonical_json_hash(
                {
                    "materialization_id": materialization_id,
                    "suffix": suffix,
                    "table_contract_id": contract.contract_id,
                    "table_contract_version": contract.contract_version,
                    "target_table": contract.table_name,
                    "write_mode": contract.write_mode,
                    "source_revision_ids": sorted(declared),
                    "content_hash": content_hash,
                    "pipeline_run_id": context.pipeline_run_id,
                }
            )
            operations.append(
                (
                    LakeCommitRequest(
                        idempotency_key=(
                            f"{context.idempotency_key}:company-counterparty:{suffix}:"
                            f"{commit_identity_hash[:40]}"
                        ),
                        table_contract_id=contract.contract_id,
                        table_contract_version=contract.contract_version,
                        target_table=contract.table_name,
                        write_mode=contract.write_mode,
                        source_revision_ids=sorted(declared),
                        partition_values={},
                        expected_schema_hash=schema_hash(schema),
                        pipeline_run_id=context.pipeline_run_id,
                    ),
                    tuple(parsed),
                )
            )
            operation_names.append(suffix)

        profile_revisions = sorted(dataset_revisions.get(COMPANY_PROFILE_DATASET_ID, set()))
        provider_revisions = sorted(
            dataset_revisions.get(SECOP_PROVIDER_REGISTRY_DATASET_ID, set())
        )
        contract_revisions = sorted(dataset_revisions.get(SECOP_CONTRACT_DATASET_ID, set()))
        queue_operation(
            "cpdi.entity.current.v1:gold",
            entity_rows,
            entity_schema,
            suffix="entities",
            fallback_revisions=revision_ids,
        )
        queue_operation(
            "cpdi.entity.relationship.v1:gold",
            relationship_rows,
            relationship_schema,
            suffix="relationships",
            fallback_revisions=provider_revisions or revision_ids,
        )
        queue_operation(
            _QUALITY_PROFILE_TABLE_CONTRACT_ID,
            profile_rows,
            profile_schema,
            suffix="quality-profiles",
            fallback_revisions=revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.entity_profile.v1:gold",
            company_profile_rows,
            company_profile_schema,
            suffix="company-profiles",
            fallback_revisions=revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.entity_relationship.v1:gold",
            company_relationship_rows,
            company_relationship_schema,
            suffix="company-relationships",
            fallback_revisions=provider_revisions or revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.match_candidate.v1:gold",
            candidate_rows,
            candidate_schema,
            suffix="match-candidates",
            fallback_revisions=revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.financial_observation.v1:gold",
            financial_rows,
            observation_schema,
            suffix="financial-observations",
            fallback_revisions=profile_revisions or revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.procurement_observation.v1:gold",
            procurement_rows,
            observation_schema,
            suffix="procurement-observations",
            fallback_revisions=contract_revisions or provider_revisions or revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.review_signal.v1:gold",
            signal_rows,
            signal_schema,
            suffix="review-signals",
            fallback_revisions=revision_ids,
        )
        queue_operation(
            "cpdi.company_counterparty.composite_lineage.v1:gold",
            lineage_rows,
            lineage_schema,
            suffix="composite-lineage",
            fallback_revisions=revision_ids,
        )
        commit_many = getattr(self.lake_commit, "commit_many", None)
        if not callable(commit_many):
            raise ContractViolation(
                "Company 360 requires an atomic lake commit service.",
                code="COMPANY_COUNTERPARTY_ATOMIC_COMMIT_REQUIRED",
            )
        commit_results = tuple(commit_many(tuple(operations), context))
        if len(commit_results) != len(operations):
            raise ContractViolation(
                "Company 360 atomic commit returned incomplete results.",
                code="COMPANY_COUNTERPARTY_ATOMIC_COMMIT_INCOMPLETE",
            )
        commits = {
            name: self._commit_result_dict(commit)
            for name, commit in zip(operation_names, commit_results, strict=True)
        }
        return {
            "materialization_id": materialization_id,
            "entity_ids": legal_entity_ids,
            "entity_commit": commits["entities"],
            "relationship_commit": commits["relationships"],
            "quality_profile_commit": commits["quality-profiles"],
            "company_entity_profile_commit": commits["company-profiles"],
            "company_entity_relationship_commit": commits["company-relationships"],
            "entity_match_candidate_commit": commits["match-candidates"],
            "financial_observation_commit": commits["financial-observations"],
            "procurement_observation_commit": commits["procurement-observations"],
            "review_signal_commit": commits["review-signals"],
            "composite_lineage_commit": commits["composite-lineage"],
            "atomic_commit_count": len(commit_results),
            "financial_observation_count": len(financial_rows),
            "procurement_observation_count": len(procurement_rows),
            "review_signal_count": len(signal_rows),
            "entity_match_candidate_count": len(candidate_rows),
            "composite_lineage_count": len(lineage_rows),
            "transient_silver_persisted": False,
            "raw_evidence_persisted": True,
        }

    def _run_company_counterparty(
        self, payload: Mapping[str, Any], context: RunContext
    ) -> dict[str, Any]:
        if payload.get("allow_live_network") is not True:
            raise ContractViolation(
                "Company-counterparty live retrieval requires explicit run activation.",
                code="COMPANY_COUNTERPARTY_LIVE_ACTIVATION_REQUIRED",
            )
        value = payload.get("request")
        if not isinstance(value, Mapping):
            raise ContractViolation(
                "Company-counterparty request is required.",
                code="COMPANY_COUNTERPARTY_REQUEST_REQUIRED",
            )
        try:
            request = CompanyCounterpartyRequest(
                request_id=str(value.get("request_id") or context.pipeline_run_id),
                company_nit=str(value["company_nit"]),
                period_start=date.fromisoformat(str(value["period_start"])),
                period_end=date.fromisoformat(str(value["period_end"])),
                max_rows=int(value.get("max_rows", 5_000)),
                max_bytes=int(value.get("max_bytes", 25_000_000)),
                max_pages=int(value.get("max_pages", 10)),
            )
        except (KeyError, TypeError, ValueError):
            raise ContractViolation(
                "Company-counterparty request is invalid.",
                code="COMPANY_COUNTERPARTY_REQUEST_INVALID",
            ) from None
        activation: CompanyCounterpartyActivation = load_activation_policy(
            self._company_activation_path()
        )
        identifier_key = self._entity_identifier_key()
        company_http = ManagedHttpClient(
            self.ingestion.host_policies,
            self.work_dir / "company-counterparty-http-spool",
            clock=self.clock,
        )
        adapter = _ManagedCompanySourceAdapter(
            http=company_http,
            raw=self.ingestion.raw_preservation,
            catalog=self.catalog,
            context=context,
        )
        scratch = (
            self.work_dir
            / "company-counterparty"
            / canonical_json_hash([str(context.pipeline_run_id), request.request_id])[:32]
        )
        try:
            result = run_company_counterparty(
                request,
                activation=activation,
                source_reader=adapter,
                raw_writer=adapter,
                quality_gate=_P13CompanyQualityGate(context),
                identifier_key=identifier_key,
                scratch_root=scratch,
            )
        finally:
            adapter.cleanup_pending()
        materialization = self._commit_company_graph(result, context)
        safe = result.to_safe_dict(identifier_key=identifier_key)
        safe["materialization"] = materialization
        return safe

    def _run_entity_graph(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        try:
            max_rows = int(payload.get("max_entity_source_rows", 100_000))
        except (TypeError, ValueError):
            raise ContractViolation(
                "Entity graph source-row bound is invalid.",
                code="ENTITY_GRAPH_ROW_LIMIT_INVALID",
            ) from None
        try:
            max_comparisons = int(payload.get("max_entity_comparisons", 2_000_000))
            minimum_match_probability = float(payload.get("minimum_entity_match_probability", 0.02))
        except (TypeError, ValueError):
            raise ContractViolation(
                "Entity-resolution runtime bound is invalid.",
                code="ENTITY_RESOLUTION_RUNTIME_CONFIG_INVALID",
            ) from None
        if not 1 <= max_rows <= 250_000:
            raise ContractViolation(
                "Entity graph source-row bound is invalid.",
                code="ENTITY_GRAPH_ROW_LIMIT_INVALID",
            )
        if not 1 <= max_comparisons <= 20_000_000 or not (0 <= minimum_match_probability <= 1):
            raise ContractViolation(
                "Entity-resolution runtime bound is invalid.",
                code="ENTITY_RESOLUTION_RUNTIME_CONFIG_INVALID",
            )
        sources = {
            "silver.supersociedades_company_profiles": (
                "SELECT source_dataset_id, source_row_id, company_id, company_name, "
                "department, city, ciiu, macrosector, financial_year, operating_revenue, "
                "profit_loss, total_assets, total_liabilities, total_equity, source_asset_id, "
                "source_revision_id, evidence_id, quality_state "
                "FROM silver.supersociedades_company_profiles "
                "WHERE quality_state IN ('pass', 'warning') "
                "ORDER BY source_dataset_id, source_row_id LIMIT ?"
            ),
            "silver.secop_procurement_demand": (
                "SELECT source_dataset_id, source_row_id, organization_id, organization_name, "
                "counterparty_id, counterparty_name, event_date, source_asset_id, "
                "source_revision_id, evidence_id, quality_state "
                "FROM silver.secop_procurement_demand "
                "WHERE quality_state IN ('pass', 'warning') "
                "ORDER BY source_dataset_id, source_row_id LIMIT ?"
            ),
        }
        rows_by_table: dict[str, list[dict[str, Any]]] = {name: [] for name in sources}
        snapshots: list[LakeSnapshotRef] = []
        with self._lake_reader("entity-graph") as reader:
            for table_name, query in sources.items():
                try:
                    snapshot = reader.current_snapshot(table_name)
                except NotFound:
                    continue
                rows = reader.execute_arrow_bounded(
                    query, [max_rows + 1], timeout_seconds=30
                ).to_pylist()
                if len(rows) > max_rows:
                    raise ContractViolation(
                        "Entity graph source rows exceed the declared bound.",
                        code="ENTITY_GRAPH_ROW_LIMIT_EXCEEDED",
                        details={"table": table_name, "maximum": max_rows},
                    )
                rows_by_table[table_name] = rows
                snapshots.append(snapshot)
        revision_ids = sorted(
            {
                str(row["source_revision_id"])
                for rows in rows_by_table.values()
                for row in rows
                if row.get("source_revision_id") is not None
            }
        )
        assets_by_revision: dict[str, set[str]] = {}
        for rows in rows_by_table.values():
            for row in rows:
                revision_id = row.get("source_revision_id")
                asset_id = row.get("source_asset_id")
                if revision_id is None or asset_id is None:
                    continue
                assets_by_revision.setdefault(str(revision_id), set()).add(str(asset_id))
        if any(len(asset_ids) != 1 for asset_ids in assets_by_revision.values()):
            raise ContractViolation(
                "Entity graph revision lineage maps to conflicting source assets.",
                code="ENTITY_GRAPH_REVISION_ASSET_CONFLICT",
            )
        asset_by_revision = {
            revision_id: next(iter(asset_ids))
            for revision_id, asset_ids in assets_by_revision.items()
        }
        observed_by_revision: dict[str, datetime] = {}
        with self.catalog.read(
            ReadContext(trace_id=context.trace_id, purpose_code="entity_projection")
        ) as session:
            for revision_id in revision_ids:
                observed_by_revision[revision_id] = session.revisions.get_revision(
                    revision_id
                ).retrieved_at
        identifier_key = self._entity_identifier_key()
        candidate_batch = resolve_public_entity_candidates(
            rows_by_table["silver.supersociedades_company_profiles"],
            rows_by_table["silver.secop_procurement_demand"],
            token_key=identifier_key,
            minimum_match_probability=minimum_match_probability,
            max_comparisons=max_comparisons,
        )
        projection = project_public_entity_graph(
            rows_by_table["silver.supersociedades_company_profiles"],
            rows_by_table["silver.secop_procurement_demand"],
            observed_by_revision=observed_by_revision,
            identifier_key=identifier_key,
        )
        entity_rows = list(projection.entity_rows())
        relationship_rows = list(projection.relationship_rows())
        candidate_rows = list(candidate_batch.candidate_rows())
        entity_contract = self.lake_contracts["cpdi.entity.current.v1:gold"]
        relationship_contract = self.lake_contracts["cpdi.entity.relationship.v1:gold"]
        candidate_contract = self.lake_contracts["cpdi.entity.match_candidate.v1:gold"]
        entity_schema = pa.schema(
            [
                pa.field("entity_id", pa.string(), nullable=False),
                pa.field("entity_type", pa.string(), nullable=False),
                pa.field("preferred_name", pa.string(), nullable=False),
                pa.field("status", pa.string(), nullable=False),
                pa.field("review_status", pa.string(), nullable=False),
                pa.field("identifier_summaries", pa.string(), nullable=False),
                pa.field("evidence", pa.string(), nullable=False),
                pa.field("names", pa.list_(pa.string()), nullable=False),
                pa.field("facts", pa.string(), nullable=False),
                pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                pa.field("normalized_names", pa.list_(pa.string()), nullable=False),
                pa.field("identifier_search_tokens", pa.list_(pa.string()), nullable=False),
                pa.field("warnings", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
                pa.field("updated_at", pa.timestamp("us", tz="UTC"), nullable=False),
            ]
        )
        entity_batch = pa.Table.from_pylist(entity_rows, schema=entity_schema).to_batches()[0]

        def commit_projection(
            contract: Any,
            batch: pa.RecordBatch,
            *,
            suffix: str,
            contributing_revision_ids: Sequence[str],
            receipt_hash: str = projection.projection_hash,
            parser_id: str = "cpdi-p21.entity-graph",
        ) -> Any:
            declared_revisions = sorted(set(contributing_revision_ids))
            if not declared_revisions or any(
                revision_id not in asset_by_revision for revision_id in declared_revisions
            ):
                raise ContractViolation(
                    "Entity graph output lacks complete source revision lineage.",
                    code="ENTITY_GRAPH_OUTPUT_LINEAGE_INCOMPLETE",
                )
            parsed_batches: list[ParsedBatch] = []
            for ordinal, revision_id in enumerate(declared_revisions):
                revision_batch = batch if ordinal == 0 else batch.slice(0, 0)
                parsed_batches.append(
                    ParsedBatch(
                        contract=contract,
                        batch=revision_batch,
                        lineage=BatchLineage(
                            source_asset_id=asset_by_revision[revision_id],
                            source_revision_id=revision_id,
                            source_file_key=(
                                f"gold-projection/{suffix}/{receipt_hash}/revision-{ordinal}"
                            ),
                            source_row_start=0,
                            source_row_end=revision_batch.num_rows,
                            parser_id=parser_id,
                            parser_version="1.0.0",
                            pipeline_run_id=context.pipeline_run_id,
                        ),
                    )
                )
            return self.lake_commit.commit(
                LakeCommitRequest(
                    idempotency_key=(
                        f"{context.idempotency_key}:entity-graph:{suffix}:{receipt_hash}"
                    ),
                    table_contract_id=contract.contract_id,
                    table_contract_version=contract.contract_version,
                    target_table=contract.table_name,
                    write_mode=contract.write_mode,
                    source_revision_ids=declared_revisions,
                    partition_values={},
                    expected_schema_hash=schema_hash(batch.schema),
                    pipeline_run_id=context.pipeline_run_id,
                ),
                parsed_batches,
                context,
            )

        entity_revisions = sorted(
            {str(revision_id) for row in entity_rows for revision_id in row["source_revision_ids"]}
        )
        entity_commit = commit_projection(
            entity_contract,
            entity_batch,
            suffix="entities",
            contributing_revision_ids=entity_revisions,
        )
        relationship_commit = None
        if relationship_rows:
            relationship_schema = pa.schema(
                [
                    pa.field("relationship_id", pa.string(), nullable=False),
                    pa.field("relationship_type", pa.string(), nullable=False),
                    pa.field("source_entity_id", pa.string(), nullable=False),
                    pa.field("target_entity_id", pa.string(), nullable=False),
                    pa.field("valid_from", pa.date32(), nullable=True),
                    pa.field("valid_to", pa.date32(), nullable=True),
                    pa.field("confidence", pa.float64(), nullable=True),
                    pa.field("review_status", pa.string(), nullable=False),
                    pa.field("evidence", pa.string(), nullable=False),
                    pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                    pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
                ]
            )
            relationship_batch = pa.Table.from_pylist(
                relationship_rows, schema=relationship_schema
            ).to_batches()[0]
            relationship_commit = commit_projection(
                relationship_contract,
                relationship_batch,
                suffix="relationships",
                contributing_revision_ids=sorted(
                    {
                        str(revision_id)
                        for row in relationship_rows
                        for revision_id in row["source_revision_ids"]
                    }
                ),
            )
        candidate_schema = pa.schema(
            [
                pa.field("candidate_pair_id", pa.string(), nullable=False),
                pa.field("left_observation_ref", pa.string(), nullable=False),
                pa.field("right_observation_ref", pa.string(), nullable=False),
                pa.field("source_system_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_asset_ids", pa.list_(pa.string()), nullable=False),
                pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
                pa.field("evidence_ids", pa.list_(pa.string()), nullable=False),
                pa.field("blocking_rule_id", pa.string(), nullable=False),
                pa.field("match_probability", pa.float64(), nullable=False),
                pa.field("match_weight", pa.float64(), nullable=False),
                pa.field("feature_bayes_factors", pa.string(), nullable=False),
                pa.field("identifier_signal", pa.string(), nullable=False),
                pa.field("candidate_status", pa.string(), nullable=False),
                pa.field("decision_constraint", pa.string(), nullable=False),
                pa.field("review_status", pa.string(), nullable=False),
                pa.field("promotion_status", pa.string(), nullable=False),
                pa.field("auto_usable", pa.bool_(), nullable=False),
                pa.field("model_id", pa.string(), nullable=False),
                pa.field("model_version", pa.string(), nullable=False),
                pa.field("model_hash", pa.string(), nullable=False),
                pa.field("splink_version", pa.string(), nullable=False),
                pa.field("calibration_status", pa.string(), nullable=False),
            ]
        )
        candidate_batch_arrow = pa.RecordBatch.from_pylist(candidate_rows, schema=candidate_schema)
        candidate_commit = commit_projection(
            candidate_contract,
            candidate_batch_arrow,
            suffix="entity-match-candidates",
            contributing_revision_ids=revision_ids,
            receipt_hash=candidate_batch.result_hash,
            parser_id="cpdi-p21.entity-resolution",
        )
        return {
            "projection_hash": projection.projection_hash,
            "entity_count": len(entity_rows),
            "relationship_count": len(relationship_rows),
            "entity_match_candidate_count": len(candidate_rows),
            "entity_match_comparison_count": candidate_batch.comparison_count,
            "entity_match_result_hash": candidate_batch.result_hash,
            "entity_match_model": candidate_batch.model_receipt.to_dict(),
            "source_snapshot_ids": [item.snapshot_id for item in snapshots],
            "source_revision_ids": revision_ids,
            "entity_commit": entity_commit,
            "relationship_commit": relationship_commit,
            "entity_match_candidate_commit": candidate_commit,
            "literal_identifiers_retained": False,
            "name_only_joins": False,
            "probabilistic_candidates_auto_usable": False,
        }

    def _run_curated(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        model_id = payload.get("model_id")
        model_version = str(payload.get("model_version") or "1.0.0")
        snapshots = payload.get("source_snapshots")
        revisions = payload.get("source_revision_ids")
        if not isinstance(model_id, str) or not model_id:
            raise ContractViolation("Curated model ID is required.", code="CURATED_MODEL_REQUIRED")
        if (
            not isinstance(snapshots, list)
            or not isinstance(revisions, list)
            or not snapshots
            or not revisions
        ):
            raise ContractViolation(
                "Curated execution requires source-backed snapshots and revisions.",
                code="CURATED_INPUTS_UNPINNED",
            )
        try:
            snapshot_models = [LakeSnapshotRef.model_validate(item) for item in snapshots]
            revision_ids = [str(item) for item in revisions]
            evidence_hashes = payload["activation_evidence_hashes"]
            if not isinstance(evidence_hashes, Mapping):
                raise TypeError
        except (KeyError, TypeError, ValueError):
            raise ContractViolation(
                "Curated activation requires source snapshot evidence hashes.",
                code="CURATED_ACTIVATION_EVIDENCE_REQUIRED",
            ) from None
        for snapshot in snapshot_models:
            expected = evidence_hashes.get(snapshot.table_name) or evidence_hashes.get(
                snapshot.snapshot_id
            )
            if expected != snapshot.schema_hash.hex_digest:
                raise ContractViolation(
                    "Curated activation evidence hash does not match the pinned snapshot.",
                    code="CURATED_ACTIVATION_EVIDENCE_INVALID",
                )
        with self.catalog.read(
            ReadContext(trace_id=context.trace_id, purpose_code="curated")
        ) as session:
            for revision_id in revision_ids:
                session.revisions.get_revision(revision_id)
        model = self.curated.get(model_id, model_version)
        from cpdi_contracts import CuratedBuildContext

        build_context = CuratedBuildContext(
            model_id=model_id,
            model_version=model_version,
            source_snapshots=snapshot_models,
            source_revision_ids=revision_ids,
            target_contract=model.output_contract,
            pipeline_run_id=context.pipeline_run_id,
        )
        batches = tuple(model.build(build_context))
        if not batches:
            raise ContractViolation(
                "A curated model emitted no batches.", code="CURATED_OUTPUT_EMPTY"
            )
        runtime_contract = self.lake_contracts[f"{model.output_contract.contract_id}:gold"]
        runtime_batches = tuple(
            ParsedBatch(contract=runtime_contract, batch=item.batch, lineage=item.lineage)
            for item in batches
        )
        return self.lake_commit.commit(
            LakeCommitRequest(
                idempotency_key=f"{context.idempotency_key}:curated:{model_id}:{model_version}",
                table_contract_id=runtime_contract.contract_id,
                table_contract_version=runtime_contract.contract_version,
                target_table=runtime_contract.table_name,
                write_mode=runtime_contract.write_mode,
                source_revision_ids=revision_ids,
                partition_values={},
                expected_schema_hash=schema_hash(runtime_batches[0].batch.schema),
                pipeline_run_id=context.pipeline_run_id,
            ),
            runtime_batches,
            context,
        )

    @staticmethod
    def _mapping_value(value: Any) -> Mapping[str, Any] | None:
        if isinstance(value, Mapping):
            return value
        dump = getattr(value, "model_dump", None)
        if callable(dump):
            dumped = dump(mode="json")
            return dumped if isinstance(dumped, Mapping) else None
        return None

    def _quality_rule_mode(self, result: Any) -> str:
        values = self._mapping_value(result) or {}
        rule_id = values.get("rule_id") or getattr(result, "rule_id", None)
        version = values.get("rule_version") or getattr(result, "rule_version", None)
        registry = getattr(self.quality, "registry", None)
        getter = getattr(registry, "get", None)
        if callable(getter) and rule_id is not None:
            try:
                rule = getter(str(rule_id), int(version) if version is not None else None)
                mode = getattr(getattr(rule, "spec", None), "mode", None)
                if isinstance(mode, str):
                    return mode
            except (KeyError, TypeError, ValueError):
                pass
        return "block"

    def _aggregate_quality_results(
        self,
        results: Sequence[Any],
        fallback_revisions: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Reduce P13 results without converting missing evidence into pass."""
        if not results:
            raise ContractViolation(
                "A quality run produced no registered P13 results.",
                code="QUALITY_RULES_UNAVAILABLE",
            )
        if not all(isinstance(item, str) and item.strip() for item in fallback_revisions):
            raise ContractViolation(
                "A quality run has invalid source revision evidence.",
                code="QUALITY_RESULT_INVALID",
            )
        revisions: set[str] = {str(item) for item in fallback_revisions}
        open_results: list[Any] = []
        has_blocking_failure = False
        has_failure = False
        has_error = False
        all_skipped = True
        for result in results:
            values = self._mapping_value(result) or {}
            status = values.get("status", getattr(result, "status", None))
            if status not in {"pass", "warning", "fail", "error", "skipped"}:
                raise ContractViolation(
                    "A P13 result has an unsupported status.", code="QUALITY_RESULT_INVALID"
                )
            raw_revisions = values.get(
                "source_revision_ids", getattr(result, "source_revision_ids", ())
            )
            if (
                not isinstance(raw_revisions, (list, tuple))
                or not raw_revisions
                or not all(isinstance(item, str) and item.strip() for item in raw_revisions)
            ):
                raise ContractViolation(
                    "A P13 result has invalid source revision evidence.",
                    code="QUALITY_RESULT_INVALID",
                )
            revisions.update(str(item) for item in raw_revisions)
            severity = str(values.get("severity", getattr(result, "severity", ""))).casefold()
            if severity not in {"info", "low", "medium", "high", "critical"}:
                raise ContractViolation(
                    "A P13 result has an invalid severity.", code="QUALITY_RESULT_INVALID"
                )
            if status in {"fail", "error", "warning"}:
                open_results.append((result, severity))
            if status == "error":
                has_error = True
            elif status == "fail":
                has_failure = True
                if self._quality_rule_mode(result) == "block":
                    has_blocking_failure = True
            if status != "skipped":
                all_skipped = False

        if has_error:
            aggregate_status = "error"
        elif has_blocking_failure:
            aggregate_status = "fail"
        elif has_failure:
            aggregate_status = "warning"
        elif all_skipped:
            aggregate_status = "skipped"
        else:
            aggregate_status = "pass"
        highest_severity = max(
            (severity for _result, severity in open_results),
            key=lambda item: _QUALITY_PROFILE_SEVERITY_ORDER[item],
            default="none",
        )
        return {
            "status": aggregate_status,
            "severity": highest_severity,
            "source_revision_ids": sorted(revisions),
        }

    def _validated_silver_quality_result(
        self, value: Any | None, revision_id: str, *, target_id: str | None = None
    ) -> Mapping[str, Any] | None:
        """Validate an explicit P13 result before a reviewed silver re-commit."""
        if value is None:
            return None
        values = self._mapping_value(value)
        if values is None:
            raise ContractViolation(
                "Silver re-commit requires a declared P13 quality result.",
                code="SILVER_QUALITY_RESULT_INVALID",
            )
        declared_target_id = values.get("target_id", getattr(value, "target_id", None))
        if target_id is not None and (
            not isinstance(declared_target_id, str) or declared_target_id != target_id
        ):
            raise ContractViolation(
                "The P13 result target does not match the silver asset.",
                code="SILVER_QUALITY_TARGET_MISMATCH",
            )
        raw_results = values.get("results")
        if raw_results is not None:
            if not isinstance(raw_results, list):
                raise ContractViolation(
                    "The declared P13 results collection is invalid.",
                    code="SILVER_QUALITY_RESULT_INVALID",
                )
            aggregate = self._aggregate_quality_results(
                raw_results,
                values.get("source_revision_ids") or (),
            )
            declared_status = values.get("status")
            if declared_status is not None and declared_status != aggregate["status"]:
                raise ContractViolation(
                    "The declared P13 aggregate status contradicts its results.",
                    code="SILVER_QUALITY_RESULT_INVALID",
                )
            values = aggregate
        else:
            status = values.get("status", getattr(value, "status", None))
            if status not in {"pass", "warning"}:
                raise ContractViolation(
                    "Only a P13 pass or warning can re-commit silver.",
                    code="SILVER_QUALITY_RESULT_BLOCKED",
                )
            raw_revisions = values.get(
                "source_revision_ids", getattr(value, "source_revision_ids", None)
            )
            if (
                not isinstance(raw_revisions, list)
                or not raw_revisions
                or not all(isinstance(item, str) and item.strip() for item in raw_revisions)
            ):
                raise ContractViolation(
                    "A silver re-commit requires P13 source revision evidence.",
                    code="SILVER_QUALITY_RESULT_INVALID",
                )
            values = {"status": status, "source_revision_ids": list(raw_revisions)}
        status = values.get("status")
        revisions = values.get("source_revision_ids")
        if status not in {"pass", "warning"} or not isinstance(revisions, list):
            raise ContractViolation(
                "The P13 result is not promotable to silver.",
                code="SILVER_QUALITY_RESULT_BLOCKED",
            )
        revision_set = {str(item) for item in revisions}
        if revision_set != {revision_id}:
            raise ContractViolation(
                "The P13 result is not pinned to the silver source revision.",
                code="SILVER_QUALITY_REVISION_MISMATCH",
            )
        return {
            "status": status,
            "source_revision_ids": [revision_id],
        }

    @staticmethod
    def _apply_reviewed_quality_state(
        batches: Sequence[ParsedBatch], quality_result: Mapping[str, Any] | None
    ) -> tuple[ParsedBatch, ...]:
        if quality_result is None:
            return tuple(batches)
        status = quality_result["status"]
        updated: list[ParsedBatch] = []
        for item in batches:
            batch = item.batch
            for column_name in ("quality_status", "quality_state"):
                index = batch.schema.get_field_index(column_name)
                if index < 0:
                    continue
                batch = batch.set_column(
                    index,
                    pa.field(column_name, pa.string(), nullable=False),
                    pa.array([status] * batch.num_rows, type=pa.string()),
                )
            updated.append(ParsedBatch(contract=item.contract, batch=batch, lineage=item.lineage))
        return tuple(updated)

    def _persist_quality_run(
        self,
        quality_run: QualityRunResult,
        request: QualityRunRequest,
        context: RunContext,
    ) -> Mapping[str, Any]:
        if not quality_run.results:
            raise ContractViolation(
                "A quality run produced no registered P13 results.",
                code="QUALITY_RULES_UNAVAILABLE",
            )
        aggregate = self._aggregate_quality_results(
            quality_run.results, request.source_revision_ids
        )
        for result in quality_run.results:
            values = self._mapping_value(result) or {}
            result_target_id = values.get("target_id", getattr(result, "target_id", None))
            if not isinstance(result_target_id, str) or result_target_id != quality_run.target_id:
                raise ContractViolation(
                    "A P13 result target does not match its quality run.",
                    code="QUALITY_RESULT_TARGET_MISMATCH",
                )
        expected_revisions = {str(item) for item in request.source_revision_ids}
        if set(aggregate["source_revision_ids"]) != expected_revisions:
            raise ContractViolation(
                "A P13 result is not pinned to the requested source revisions.",
                code="QUALITY_RESULT_REVISION_MISMATCH",
            )
        profile_contract = self.lake_contracts.get(_QUALITY_PROFILE_TABLE_CONTRACT_ID)
        if profile_contract is None:
            raise ContractViolation(
                "The P15 quality profile target contract is not registered.",
                code="QUALITY_PROFILE_CONTRACT_UNAVAILABLE",
            )
        if context.dry_run:
            return aggregate
        with self.catalog.write(context) as session:
            for result in quality_run.results:
                session.quality.record_result(result)
        columns = [
            pa.field("target_id", pa.string(), nullable=False),
            pa.field("status", pa.string(), nullable=False),
            pa.field("severity", pa.string(), nullable=False),
            pa.field("source_revision_ids", pa.list_(pa.string()), nullable=False),
        ]
        table = pa.Table.from_pylist(
            [
                {
                    "target_id": str(quality_run.target_id),
                    "status": aggregate["status"],
                    "severity": aggregate["severity"],
                    "source_revision_ids": aggregate["source_revision_ids"],
                }
            ],
            schema=pa.schema(columns),
        )
        batch = table.to_batches()[0]
        source_revision_ids = aggregate["source_revision_ids"]
        if not source_revision_ids:
            raise ContractViolation(
                "A quality profile requires source revision evidence.",
                code="QUALITY_PROFILE_EVIDENCE_REQUIRED",
            )
        profile_batch = ParsedBatch(
            contract=profile_contract,
            batch=batch,
            lineage=BatchLineage(
                source_asset_id=str(quality_run.target_id),
                source_revision_id=source_revision_ids[0],
                source_file_key=(
                    f"quality-results/{quality_run.target_id}/{source_revision_ids[0]}"
                ),
                source_row_start=0,
                source_row_end=batch.num_rows,
                parser_id="cpdi-p21.quality-profile",
                parser_version="1.0.0",
                pipeline_run_id=context.pipeline_run_id,
            ),
        )
        self.lake_commit.commit(
            LakeCommitRequest(
                idempotency_key=(
                    f"{context.idempotency_key}:quality-profile:{quality_run.target_id}"
                ),
                table_contract_id=profile_contract.contract_id,
                table_contract_version=profile_contract.contract_version,
                target_table=profile_contract.table_name,
                write_mode=profile_contract.write_mode,
                source_revision_ids=[source_revision_ids[0]],
                partition_values={},
                expected_schema_hash=schema_hash(batch.schema),
                pipeline_run_id=context.pipeline_run_id,
            ),
            [profile_batch],
            context,
        )
        return aggregate

    @staticmethod
    def _recommit_silver_requested(payload: Mapping[str, Any]) -> bool:
        value = payload.get("recommit_silver")
        if value is None:
            tags = payload.get("tags") or {}
            value = tags.get("cpdi/recommit_silver")
        if value is None or value == "" or value == "unset":
            # An exact silver target is sufficient intent: successful P13
            # evidence must feed the reviewed re-commit instead of leaving the
            # source permanently in pending_review.
            return bool(payload.get("silver_table_contract_id"))
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.casefold() in {"true", "false"}:
            return value.casefold() == "true"
        raise ContractViolation(
            "Silver re-commit configuration must be a boolean.",
            code="SILVER_RECOMMIT_CONFIG_INVALID",
        )

    def _recommit_silver_from_quality(
        self,
        payload: Mapping[str, Any],
        quality_run: QualityRunResult,
        aggregate: Mapping[str, Any],
        context: RunContext,
    ) -> Any:
        if aggregate.get("status") not in {"pass", "warning"}:
            raise ContractViolation(
                "Only a P13 pass or warning can re-commit silver.",
                code="SILVER_QUALITY_RESULT_BLOCKED",
            )
        asset_id = self._asset_id(payload)
        revision_id = self._revision_id(payload, context, asset_id)
        contract_id = payload.get("silver_table_contract_id") or payload.get("table_contract_id")
        contract = (
            self.lake_contracts.get(str(contract_id)) or _table_contracts().get(str(contract_id))
            if contract_id
            else None
        )
        if contract is None or contract.zone != "silver":
            raise ContractViolation(
                "Silver re-commit requires an exact producer silver table contract.",
                code="SILVER_RECOMMIT_CONTRACT_REQUIRED",
            )
        quality_payload = quality_run.model_dump(mode="json")
        reviewed = self._validated_silver_quality_result(
            quality_payload, revision_id, target_id=asset_id
        )
        if reviewed is None or reviewed["status"] != aggregate["status"]:
            raise ContractViolation(
                "The reviewed P13 result cannot be reconciled for silver re-commit.",
                code="SILVER_QUALITY_RESULT_INVALID",
            )
        recommit_payload = dict(payload)
        # Keep the source/parser contract in table_contract_id. The exact
        # silver target is carried separately so the parser never attempts to
        # parse raw bytes against a producer silver schema.
        recommit_payload["silver_table_contract_id"] = str(contract.contract_id)
        recommit_payload["quality_result"] = {**reviewed, "target_id": asset_id}
        recommit_payload["_commit_idempotency_suffix"] = (
            f"reviewed-quality-{canonical_json_hash(quality_payload)[:32]}"
        )
        return self._parse_and_commit(recommit_payload, context, "silver")

    @staticmethod
    def _atomic_json(path: Path, value: Mapping[str, Any]) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = canonical_json_dumps(value).encode("utf-8")
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(temporary, path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return hashlib.sha256(encoded).hexdigest()

    def _validated_activation_domain(
        self, domain: str, value: Mapping[str, Any]
    ) -> tuple[dict[str, Any], list[LakeSnapshotRef]]:
        if domain not in _ACTIVATION_EVIDENCE_KINDS:
            raise ContractViolation(
                "The release stage cannot promote this domain.",
                code="RELEASE_DOMAIN_NOT_PROMOTABLE",
            )
        source_revisions = value.get("source_revision_ids")
        if (
            not isinstance(source_revisions, list)
            or not source_revisions
            or not all(isinstance(item, str) and item.strip() for item in source_revisions)
        ):
            raise ContractViolation(
                "Activation evidence requires source revisions.",
                code="RELEASE_SOURCE_REVISION_REQUIRED",
            )
        statuses = value.get("quality_statuses")
        if (
            not isinstance(statuses, list)
            or not statuses
            or not all(isinstance(item, str) for item in statuses)
        ):
            raise ContractViolation(
                "Activation evidence requires P13 quality statuses.",
                code="RELEASE_QUALITY_EVIDENCE_REQUIRED",
            )
        normalized_statuses = {item.casefold().strip() for item in statuses}
        if not normalized_statuses.issubset({"pass", "warning"}):
            raise ContractViolation(
                "Only passing or warning quality evidence can be promoted.",
                code="RELEASE_QUALITY_NOT_PASSING",
            )
        raw_snapshots = value.get("source_snapshots")
        if not isinstance(raw_snapshots, list) or not raw_snapshots:
            raise ContractViolation(
                "Activation evidence requires pinned source snapshots.",
                code="RELEASE_SNAPSHOT_EVIDENCE_REQUIRED",
            )
        snapshots: list[LakeSnapshotRef] = []
        observed_revisions: set[str] = set()
        observed_statuses: set[str] = set()
        approved_tables = {
            item.view_name for item in (*GEOGRAPHY_APPROVED_VIEWS, *P15_APPROVED_VIEWS)
        }
        with self._lake_reader("release") as reader:
            for raw_snapshot in raw_snapshots:
                try:
                    snapshot = LakeSnapshotRef.model_validate(raw_snapshot)
                    current = reader.current_snapshot(snapshot.table_name)
                except Exception as error:
                    raise ContractViolation(
                        "Activation evidence references an invalid lake snapshot.",
                        code="RELEASE_SNAPSHOT_EVIDENCE_INVALID",
                    ) from error
                if (
                    not snapshot.table_name.startswith("gold.")
                    or re.fullmatch(r"gold\.[a-z][a-z0-9_]{0,62}", snapshot.table_name) is None
                    or snapshot.table_name.casefold().startswith(("raw.", "bronze.", "silver."))
                    or snapshot.table_name not in approved_tables
                    or current.snapshot_id != snapshot.snapshot_id
                    or current.schema_hash != snapshot.schema_hash
                    or current.row_count != snapshot.row_count
                ):
                    raise ContractViolation(
                        "Activation evidence does not match the current promoted snapshot.",
                        code="RELEASE_SNAPSHOT_HASH_MISMATCH",
                    )
                try:
                    snapshot_schema = reader.execute_arrow_bounded(
                        f"SELECT * FROM {snapshot.table_name} LIMIT 0",  # noqa: S608 - approved table name
                        timeout_seconds=15,
                    ).schema.names
                except Exception as error:
                    raise ContractViolation(
                        "The promoted snapshot schema could not be inspected.",
                        code="RELEASE_SNAPSHOT_SCHEMA_INVALID",
                    ) from error
                if "source_revision_id" in snapshot_schema:
                    revision_column = "source_revision_id"
                elif "source_revision_ids" in snapshot_schema:
                    revision_column = "source_revision_ids"
                else:
                    raise ContractViolation(
                        "The promoted snapshot has no source revision evidence column.",
                        code="RELEASE_SOURCE_REVISION_SCHEMA_MISSING",
                    )
                if "quality_status" in snapshot_schema:
                    quality_column = "quality_status"
                elif snapshot.table_name == "gold.quality_profiles" and "status" in snapshot_schema:
                    quality_column = "status"
                else:
                    raise ContractViolation(
                        "The promoted snapshot has no P13 quality status column.",
                        code="RELEASE_QUALITY_SCHEMA_MISSING",
                    )
                snapshot_query = (
                    f"SELECT DISTINCT {revision_column}, {quality_column} "  # noqa: S608 - validated columns/table
                    f"FROM {snapshot.table_name}"
                )
                rows = reader.execute_arrow_bounded(snapshot_query, timeout_seconds=15).to_pylist()
                for row in rows:
                    raw_revisions = row.get(revision_column)
                    if revision_column == "source_revision_ids":
                        if isinstance(raw_revisions, (list, tuple)):
                            observed_revisions.update(
                                str(item)
                                for item in raw_revisions
                                if isinstance(item, str) and item.strip()
                            )
                    elif isinstance(raw_revisions, str) and raw_revisions.strip():
                        observed_revisions.add(raw_revisions)
                observed_statuses.update(
                    str(row[quality_column]).casefold().strip()
                    for row in rows
                    if isinstance(row.get(quality_column), str) and row[quality_column].strip()
                )
                snapshots.append(snapshot)
        declared_revisions = set(source_revisions)
        if not observed_revisions or observed_revisions != declared_revisions:
            raise ContractViolation(
                "Activation evidence source revisions do not match the promoted snapshot.",
                code="RELEASE_SOURCE_REVISION_MISMATCH",
            )
        if not observed_statuses or observed_statuses != normalized_statuses:
            raise ContractViolation(
                "Activation evidence quality statuses do not match P13 evidence.",
                code="RELEASE_QUALITY_EVIDENCE_MISMATCH",
            )
        evidence = dict(value)
        evidence["schema_version"] = "1.0"
        evidence["source_revision_ids"] = sorted(set(source_revisions))
        evidence["quality_statuses"] = sorted(normalized_statuses)
        evidence["source_snapshots"] = [item.model_dump(mode="json") for item in snapshots]
        evidence["access_class"] = "PUBLIC"
        evidence["raw_or_bronze"] = False
        return evidence, snapshots

    def _run_release_evidence(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        raw_domains = payload.get("domains")
        if not isinstance(raw_domains, Mapping):
            raise ContractViolation(
                "Release activation requires explicit domain evidence.",
                code="RELEASE_EVIDENCE_INPUT_REQUIRED",
            )
        release_id = str(payload.get("release_id") or context.pipeline_run_id)
        root = self.work_dir / "release-evidence" / release_id
        manifest_domains: dict[str, dict[str, Any]] = {
            domain: {"status": "disabled"} for domain in _ACTIVATION_DOMAINS
        }
        artifact_results: list[dict[str, Any]] = []
        for domain, raw_value in raw_domains.items():
            if domain == "agent":
                raise ContractViolation(
                    "Agent activation is outside this analytical release stage.",
                    code="RELEASE_AGENT_PROMOTION_FORBIDDEN",
                )
            if domain not in _ACTIVATION_EVIDENCE_KINDS or not isinstance(raw_value, Mapping):
                raise ContractViolation(
                    "Release evidence domain is invalid.", code="RELEASE_DOMAIN_INVALID"
                )
            evidence, snapshots = self._validated_activation_domain(domain, raw_value)
            if domain == "analytical_query":
                views = evidence.get("views")
                expected = P15_APPROVED_VIEWS_HASH
                try:
                    supplied_views_hash = canonical_json_hash(views)
                except (TypeError, ValueError):
                    supplied_views_hash = None
                if (
                    not isinstance(views, list)
                    or not views
                    or supplied_views_hash != expected
                    or evidence.get("approved_view_registry_hash") != expected
                ):
                    raise ContractViolation(
                        "Analytical activation is not tied to the approved P15 gold views.",
                        code="RELEASE_APPROVED_VIEWS_INVALID",
                    )
                if any(
                    not isinstance(item, Mapping)
                    or not str(item.get("view_name", "")).startswith(("gold.", "report."))
                    or any(
                        token in str(item.get("view_name", "")).casefold()
                        for token in ("raw", "bronze", "external")
                    )
                    for item in views
                ):
                    raise ContractViolation(
                        "Raw or bronze views cannot be activated.",
                        code="RELEASE_RAW_VIEW_FORBIDDEN",
                    )
            elif domain == "metric_execution":
                registry = getattr(self.metrics, "_registry", None)
                if registry is None or not callable(getattr(registry, "registry_hash", None)):
                    raise ContractViolation(
                        "Metric activation requires the production registry.",
                        code="RELEASE_METRIC_REGISTRY_UNAVAILABLE",
                    )
                if evidence.get("registry_hash") != registry.registry_hash().hex_digest:
                    raise ContractViolation(
                        "Metric activation registry hash does not match P21.",
                        code="RELEASE_METRIC_REGISTRY_HASH_MISMATCH",
                    )
                if (
                    not isinstance(evidence.get("approved_versions"), list)
                    or not evidence["approved_versions"]
                ):
                    raise ContractViolation(
                        "Metric activation requires approved versions.",
                        code="RELEASE_METRIC_VERSIONS_REQUIRED",
                    )
                if evidence.get("curated_registry_hash") != self.curated.registry_hash().hex_digest:
                    raise ContractViolation(
                        "Metric activation curated registry hash is stale.",
                        code="RELEASE_CURATED_REGISTRY_HASH_MISMATCH",
                    )
                expected_contracts = canonical_json_hash(
                    [item.model_dump(mode="json") for item in CURATED_DOMAIN_TABLE_CONTRACTS]
                )
                if evidence.get("curated_table_contracts_hash") != expected_contracts:
                    raise ContractViolation(
                        "Metric activation table contract hash is stale.",
                        code="RELEASE_CURATED_CONTRACT_HASH_MISMATCH",
                    )
            elif domain == "document_search":
                if (
                    evidence.get("index_name") != "documents"
                    or not evidence.get("index_version")
                    or not isinstance(evidence.get("manifest_hash"), str)
                ):
                    raise ContractViolation(
                        "Search activation requires a pinned documents index.",
                        code="RELEASE_SEARCH_EVIDENCE_INVALID",
                    )
            elif domain == "geography_profiles":
                if (
                    not isinstance(evidence.get("provider_version"), str)
                    or not evidence["provider_version"].strip()
                ):
                    raise ContractViolation(
                        "Geography activation requires a provider version.",
                        code="RELEASE_GEOGRAPHY_EVIDENCE_INVALID",
                    )
            elif domain == "report_drafts":
                if not isinstance(evidence.get("policy_version"), str) or not isinstance(
                    evidence.get("template_hashes"), Mapping
                ):
                    raise ContractViolation(
                        "Report activation requires pinned report policy evidence.",
                        code="RELEASE_REPORT_EVIDENCE_INVALID",
                    )
            evidence_id = f"p21-{domain}-{canonical_json_hash(evidence)[:32]}"
            artifact_path = root / f"{evidence_id}.json"
            artifact_hash = self._atomic_json(artifact_path, evidence)
            manifest_domains[domain] = {
                "status": "promoted",
                "evidence": [
                    {
                        "evidence_id": evidence_id,
                        "kind": _ACTIVATION_EVIDENCE_KINDS[domain],
                        "path": str(artifact_path.resolve()),
                        "sha256": artifact_hash,
                    }
                ],
            }
            artifact_results.append(
                {
                    "domain": domain,
                    "evidence_id": evidence_id,
                    "sha256": artifact_hash,
                    "snapshot_ids": [item.snapshot_id for item in snapshots],
                    "source_revision_ids": evidence["source_revision_ids"],
                }
            )
        manifest = {"schema_version": "1.0", "release_id": release_id, "domains": manifest_domains}
        manifest_path = root / "activation-manifest.json"
        manifest_hash = self._atomic_json(manifest_path, manifest)
        return {
            "release_id": release_id,
            "status": "promoted" if artifact_results else "disabled",
            "manifest_path": str(manifest_path.resolve()),
            "manifest_sha256": manifest_hash,
            "artifacts": artifact_results,
        }

    def _lake_reader(self, trace_suffix: str) -> Any:
        return self._reader_context(trace_suffix)

    def _reader_context(self, trace_suffix: str) -> Any:
        return self._lake_reader_factory.open(
            ReadContext(trace_id=f"{self.work_dir.name}:{trace_suffix}", purpose_code="release"),
            purpose="metric",
        )

    @staticmethod
    def _report_id(payload: Mapping[str, Any]) -> str:
        tags = payload.get("tags")
        tags = tags if isinstance(tags, Mapping) else {}
        value = payload.get("report_id") or tags.get("cpdi/report_id")
        if not isinstance(value, str) or not value or value == "unset":
            raise ContractViolation(
                "A report asset requires a report identifier.", code="REPORT_ID_REQUIRED"
            )
        return value

    @staticmethod
    def _report_callback_key(action: str, report_id: str, run_id: str) -> str:
        return f"report-{action}-{canonical_json_hash([report_id, run_id])[:32]}"

    @staticmethod
    def _report_read_context(request: Any, context: RunContext) -> ReadContext:
        return ReadContext(
            trace_id=context.trace_id,
            principal_id=request.requested_by,
            tenant_id=request.tenant_id,
            roles=["internal_service"],
            purpose_code="report_generation",
        )

    def _report_request_context(self, context: RunContext) -> ReadContext:
        reader = self.report_request_reader
        configured = getattr(reader, "read_context", None)
        if isinstance(configured, ReadContext):
            return configured
        return ReadContext(
            trace_id=f"{context.trace_id}:request",
            principal_id="report-callback",
            purpose_code="report_orchestration",
        )

    def _run_report(self, payload: Mapping[str, Any], context: RunContext) -> Any:
        if self.report_execution is None or self.report_request_reader is None:
            raise ContractViolation(
                "The production report execution dependencies are unavailable.",
                code="REPORT_EXECUTION_UNAVAILABLE",
            )
        report_id = self._report_id(payload)
        reader_context = self._report_request_context(context)
        get_request = getattr(self.report_request_reader, "get_request", None)
        get_state = getattr(self.report_request_reader, "get_state", None)
        if not callable(get_request) or not callable(get_state):
            raise ContractViolation(
                "The pending-report reader cannot provide durable requests and state.",
                code="REPORT_REQUEST_READER_UNAVAILABLE",
            )
        try:
            request = get_request(report_id, reader_context)
            state = get_state(report_id, reader_context)
        except ContractViolation:
            raise
        except Exception:
            raise DependencyUnavailable(
                "The durable report request could not be read.",
                code="REPORT_REQUEST_READ_FAILED",
            ) from None
        from cpdi_contracts import ReportCompleteCallback, ReportFailCallback, ReportRunningCallback

        if str(request.report_id) != report_id:
            raise ContractViolation(
                "The durable report request identity does not match the asset.",
                code="REPORT_REQUEST_IDENTITY_MISMATCH",
            )
        if (
            str(state.report_id) != str(request.report_id)
            or state.tenant_id != request.tenant_id
            or state.requested_by != request.requested_by
            or state.template_code != request.template_code
            or state.template_version != request.template_version
            or state.parameters_hash.hex_digest != canonical_json_hash(request.parameters)
        ):
            raise IntegrityFailure(
                "Durable report request and state do not match.",
                code="REPORT_REQUEST_STATE_MISMATCH",
            )
        if state.result is not None:
            if str(state.result.report_id) != str(request.report_id):
                raise IntegrityFailure(
                    "Durable report result identity does not match the request.",
                    code="REPORT_RESULT_IDENTITY_MISMATCH",
                )
            return state.result
        run_id = context.pipeline_run_id
        if state.status in {"ready_for_review", "released"}:
            raise IntegrityFailure(
                "A completed report is missing its result.", code="REPORT_RESULT_MISSING"
            )
        if state.status == "failed":
            raise PolicyRejected(
                "A failed report request cannot be rerun by the render job.",
                code="REPORT_REQUEST_NOT_RUNNABLE",
            )
        if state.status == "running" and state.dagster_run_id not in {None, run_id}:
            raise Conflict(
                "The report request is already running in another Dagster run.",
                code="REPORT_ALREADY_RUNNING",
            )
        callback_context = self._report_read_context(request, context)
        callbacks = self.report_callbacks
        if callbacks is None:
            raise ContractViolation(
                "The signed report callback client is unavailable.",
                code="REPORT_CALLBACKS_UNAVAILABLE",
            )
        running = ReportRunningCallback(
            report_id=request.report_id,
            dagster_run_id=run_id,
            idempotency_key=self._report_callback_key("running", report_id, run_id),
            occurred_at=datetime.now(UTC),
        )
        running_sent = False
        mark_running = getattr(callbacks, "mark_running", None)
        complete = getattr(callbacks, "complete", None)
        fail = getattr(callbacks, "fail", None)
        if not all(callable(item) for item in (mark_running, complete, fail)):
            raise ContractViolation(
                "The signed report callback client is incomplete.",
                code="REPORT_CALLBACKS_UNAVAILABLE",
            )
        _resolve_sync(mark_running(running, context))
        running_sent = True
        try:
            report_run_context = context.model_copy(
                update={
                    "package_id": "P18",
                    "requested_by": request.requested_by,
                    "idempotency_key": (
                        f"report-finalize-{canonical_json_hash([report_id, run_id])[:32]}"
                    ),
                }
            )
            result = self.report_execution.execute(
                request,
                callback_context,
                report_run_context,
            )
        except ContractViolation as error:
            if running_sent:
                failure = ReportFailCallback(
                    report_id=request.report_id,
                    dagster_run_id=run_id,
                    safe_error_code=error.to_error_detail().code,
                    idempotency_key=self._report_callback_key("fail", report_id, run_id),
                    occurred_at=datetime.now(UTC),
                )
                _resolve_sync(fail(failure, context))
            raise
        except Exception:
            safe_code = "REPORT_RENDER_FAILED"
            if running_sent:
                failure = ReportFailCallback(
                    report_id=request.report_id,
                    dagster_run_id=run_id,
                    safe_error_code=safe_code,
                    idempotency_key=self._report_callback_key("fail", report_id, run_id),
                    occurred_at=datetime.now(UTC),
                )
                _resolve_sync(fail(failure, context))
            raise ContractViolation("Report rendering failed.", code=safe_code) from None
        complete_payload = ReportCompleteCallback(
            result=result,
            dagster_run_id=run_id,
            idempotency_key=self._report_callback_key("complete", report_id, run_id),
        )
        _resolve_sync(complete(complete_payload, context))
        return result

    def run_stage(self, stage: str, payload: dict[str, Any]) -> Any:
        context = self._context(payload)
        if stage == "company/counterparty":
            return self._run_company_counterparty(payload, context)
        if stage == "catalog/source_scan":
            return self._run_discovery(payload, context)
        if stage == "catalog/source_assets":
            return self._persist_source(payload, context)
        if stage == "raw/source_revisions":
            return self._run_snapshot(payload, context)
        if stage == "lake/bronze_tables":
            return self._parse_and_commit(payload, context, "bronze")
        if stage == "lake/silver_tables":
            return self._parse_and_commit(payload, context, "silver")
        if stage == "quality/results":
            asset_id = self._asset_id(payload)
            revision_id = self._revision_id(payload, context, asset_id)
            contract_id = payload.get("silver_table_contract_id") or payload.get(
                "table_contract_id"
            )
            if not contract_id:
                raise ContractViolation(
                    "Quality table contract is required.", code="TABLE_CONTRACT_REQUIRED"
                )
            request = QualityRunRequest(
                target_id=asset_id,
                table_contract_id=str(contract_id),
                source_revision_ids=[revision_id],
                rule_ids=list(payload.get("rule_ids") or []),
            )
            quality_run = self.quality.run(request, context)
            aggregate = self._persist_quality_run(quality_run, request, context)
            if self._recommit_silver_requested(payload):
                if context.dry_run:
                    return quality_run
                recommit = self._recommit_silver_from_quality(
                    payload, quality_run, aggregate, context
                )
                return {
                    "quality": quality_run,
                    "quality_profile": dict(aggregate),
                    "silver_recommit": recommit,
                }
            return quality_run
        if stage == "geography/resolutions":
            value = payload.get("value")
            if not isinstance(value, str) or not value:
                raise ContractViolation(
                    "A geography value is required.", code="GEOGRAPHY_VALUE_REQUIRED"
                )
            return self.geography.resolve(
                GeographyResolutionRequest(
                    value=value,
                    scheme=payload.get("scheme"),
                    code=payload.get("code"),
                    reference_date=payload.get("reference_date"),
                    parent_code=payload.get("parent_code"),
                ),
                ReadContext(trace_id=context.trace_id, purpose_code="geography"),
            )
        if stage == "metrics/materializations":
            if payload.get("model_id") == "entity_graph":
                return self._run_entity_graph(payload, context)
            if payload.get("model_id") is not None:
                return self._run_curated(payload, context)
            from cpdi_contracts import MetricRequest

            try:
                request = MetricRequest.model_validate(payload["request"])
            except (KeyError, TypeError, ValueError) as error:
                raise ContractViolation(
                    "Metric materialization requires a declared metric request.",
                    code="METRIC_INPUT_REQUIRED",
                ) from error
            token = _METRIC_RUN_CONTEXT.set(context)
            try:
                return self.metrics.run(
                    request,
                    ReadContext(trace_id=context.trace_id, purpose_code="metric"),
                )
            finally:
                _METRIC_RUN_CONTEXT.reset(token)
        if stage == "search/document_chunks":
            from cpdi_contracts import SearchBuildRequest

            try:
                request = SearchBuildRequest.model_validate(payload["request"])
            except (KeyError, TypeError, ValueError) as error:
                raise ContractViolation(
                    "Document chunk materialization requires a declared search request.",
                    code="SEARCH_INPUT_REQUIRED",
                ) from error
            with self._lake_reader("search_chunks") as reader:
                current = reader.current_snapshot(request.source_table)
            if str(current.snapshot_id) != request.source_snapshot_id:
                raise ContractViolation(
                    "The declared search source snapshot is not current.",
                    code="SOURCE_SNAPSHOT_MISMATCH",
                )
            return {
                "status": "ready",
                "source_table": request.source_table,
                "source_snapshot_id": request.source_snapshot_id,
                "source_row_count": current.row_count,
            }
        if stage == "search/lance_index":
            from cpdi_contracts import SearchBuildRequest

            try:
                request = SearchBuildRequest.model_validate(payload["request"])
            except (KeyError, TypeError, ValueError) as error:
                raise ContractViolation(
                    "Search index materialization requires a declared search request.",
                    code="SEARCH_INPUT_REQUIRED",
                ) from error
            return self.search_builder.build(request, context)
        if stage == "reports/artifacts":
            return self._run_report(payload, context)
        if stage == "release/evidence":
            return self._run_release_evidence(payload, context)
        raise ContractViolation(
            "The orchestration stage is not configured.", code="STAGE_NOT_CONFIGURED"
        )


class _StageAdapter:
    def __init__(self, runner: RuntimeStageRunner, delegate: Any | None = None) -> None:
        self._runner = runner
        self._delegate = delegate

    def run_stage(self, stage: str, payload: dict[str, Any]) -> Any:
        return self._runner.run_stage(stage, payload)

    def __getattr__(self, name: str) -> Any:
        if self._delegate is not None:
            return getattr(self._delegate, name)
        return getattr(self._runner, name)


def _table_contracts() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for module_name in (
        "cpdi_source_socrata",
        "cpdi_source_nada",
        "cpdi_source_arcgis",
        "cpdi_source_web",
    ):
        for contract in importlib.import_module(module_name).TABLE_CONTRACTS:
            result[str(contract.contract_id)] = contract
    from cpdi_source_web import OFFICIAL_TABLE_CONTRACTS

    producer_silver = _producer_silver_normalizer_registry().contracts

    for contract in (
        *OFFICIAL_TABLE_CONTRACTS,
        *GEOGRAPHY_TABLE_CONTRACTS,
        *METRIC_TABLE_CONTRACTS,
        *CURATED_DOMAIN_TABLE_CONTRACTS,
        QUALITY_PROFILE_TABLE_CONTRACT,
        *producer_silver,
    ):
        result[str(contract.contract_id)] = contract
    return result


def _runtime_contracts() -> dict[str, Any]:
    """Qualify package contracts for P06's schema.table write boundary."""
    result: dict[str, Any] = {}
    for contract in _table_contracts().values():
        if (
            contract.zone == "silver"
            and str(contract.table_name).split(".", 1)[0] == "silver"
            and str(contract.owner_package_id) in {"P09", "P10", "P12"}
        ):
            # Producer-owned silver contracts are already exact targets.  Do
            # not create a source-schema clone under ``:silver``.
            result[str(contract.contract_id)] = contract
            continue
        if str(contract.contract_id) == _QUALITY_PROFILE_TABLE_CONTRACT_ID:
            # The P15-approved quality profile has one exact gold target.  It
            # is a P21 materialized projection, not a source-schema clone.
            result[str(contract.contract_id)] = contract
            continue
        table_name = str(contract.table_name).split(".", 1)[-1]
        for zone in ("bronze", "silver", "quality", "gold", "report"):
            result[f"{contract.contract_id}:{zone}"] = contract.model_copy(
                update={
                    "contract_id": f"{contract.contract_id}:{zone}",
                    "zone": zone,
                    "table_name": f"{zone}.{table_name}",
                }
            )
    return result


def _manifest_valid(store: ObjectStore, manifest: Any) -> bool:
    try:
        store.stat(manifest.body.key)
        if manifest.source_metadata is not None:
            store.stat(manifest.source_metadata.key)
        return True
    except Exception:
        return False


def _load_asset(catalog: SQLiteCatalogState, asset_id: str) -> SourceAsset:
    with catalog.read(ReadContext(trace_id="raw-loader", purpose_code="raw")) as session:
        return session.assets.get(asset_id)


def _quality_table_name(table_contract_id: str) -> str:
    contract = _table_contracts().get(str(table_contract_id))
    if contract is None:
        raise ContractViolation(
            "Quality table contract is not registered.", code="TABLE_CONTRACT_REQUIRED"
        )
    table = str(contract.table_name)
    if (
        contract.zone not in {"silver", "gold"}
        or re.fullmatch(r"(?:silver|gold)\.[a-z][a-z0-9_]{0,62}", table) is None
    ):
        raise ContractViolation(
            "Quality rules may read only controlled silver or curated tables.",
            code="QUALITY_TABLE_UNAVAILABLE",
            details={"table_contract_id": str(table_contract_id)},
        )
    return table


def _quality_snapshot_ref(lake: DuckLakeRuntime, request: QualityRunRequest) -> Any:
    table = _quality_table_name(str(request.table_contract_id))
    with lake.reader_factory.open(
        ReadContext(trace_id="quality", purpose_code="quality"), purpose="quality"
    ) as reader:
        return reader.current_snapshot(table)


def _quality_table_frame(lake: DuckLakeRuntime, context: QualityEvaluationContext) -> Any:
    import polars as pl

    table = _quality_table_name(str(context.table_contract_id))
    with lake.reader_factory.open(
        ReadContext(trace_id="quality-frame", purpose_code="quality"), purpose="quality"
    ) as reader:
        current = reader.current_snapshot(table)
        if current != context.lake_snapshot:
            raise ContractViolation(
                "The quality table changed after its snapshot was pinned.",
                code="QUALITY_SNAPSHOT_MISMATCH",
            )
        arrow = reader.execute_arrow_bounded(
            f"SELECT * FROM {table}",  # noqa: S608 - validated controlled table name
            timeout_seconds=15,
        )
    return pl.from_arrow(arrow)


def _curated_source_loader(lake: DuckLakeRuntime, context: Any) -> Mapping[str, Any]:
    import polars as pl

    from cpdi_metrics import CURATED_DOMAIN_SPECS

    frames: dict[str, Any] = {}
    with lake.reader_factory.open(
        ReadContext(trace_id="curated", purpose_code="curated"), purpose="metric"
    ) as reader:
        for spec in CURATED_DOMAIN_SPECS:
            if any(item.table_name == spec.source_table for item in context.source_snapshots):
                frames[spec.source_table] = pl.from_arrow(
                    reader.execute_arrow(f"SELECT * FROM {spec.source_table}")  # noqa: S608 - P15 contract constant
                ).lazy()
    return frames


def _portfolio_path() -> Path | None:
    configured = os.environ.get("CPDI_RELEASE_PORTFOLIO_PATH") or os.environ.get(
        "CPDI_PRIORITY_SOURCE_PORTFOLIO_PATH"
    )
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            raise RuntimeConfigurationError(
                "Release portfolio path must be absolute.", code="SOURCE_PORTFOLIO_PATH_INVALID"
            )
        return path
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = (
            parent / "releases" / "native_stack_r1" / "data" / "priority-source-portfolio.json"
        )
        if candidate.is_file():
            return candidate
    return None


def _geography_reference_path() -> Path | None:
    configured = os.environ.get("CPDI_GEOGRAPHY_REFERENCE_PATH")
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            raise RuntimeConfigurationError(
                "Geography reference path must be absolute.",
                code="GEOGRAPHY_REFERENCE_PATH_INVALID",
            )
        if not path.exists():
            raise RuntimeConfigurationError(
                "The configured geography reference artifact is unavailable.",
                code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
            )
        return path
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "releases" / "native_stack_r1" / "data" / "geography"
        if candidate.exists():
            return candidate
    return None


def _geography_references(path: Path | None) -> Any:
    if path is None:
        return _UnavailableGeographyReferences()
    paths = (
        (path,)
        if path.is_file()
        else tuple(
            item
            for item in sorted(path.glob("*.json"))
            if item.name != "manifest.json" and not item.name.endswith(".manifest.json")
        )
    )
    if not paths:
        raise RuntimeConfigurationError(
            "The geography reference directory contains no JSON artifacts.",
            code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
        )
    loader = DivipolaReferenceLoader()
    try:
        bundles = tuple(loader.load_json(item) for item in paths)
        return GeographyReferenceService(
            [bundle.version for bundle in bundles],
            [unit for bundle in bundles for unit in bundle.units],
            identifiers=[item for bundle in bundles for item in bundle.identifiers],
            boundary_fingerprints={
                key: value
                for bundle in bundles
                for key, value in bundle.boundary_fingerprints.items()
            },
        )
    except ContractViolation:
        raise
    except (OSError, TypeError, ValueError) as error:
        raise RuntimeConfigurationError(
            "The geography reference artifact could not be loaded.",
            code="GEOGRAPHY_REFERENCE_INVALID",
        ) from error


_METRIC_RUN_CONTEXT: ContextVar[RunContext | None] = ContextVar(
    "cpdi_metric_run_context", default=None
)
_ACTIVATION_EVIDENCE_KINDS = {
    "analytical_query": "approved_view_registry",
    "metric_execution": "metric_registry",
    "document_search": "search_snapshot",
    "geography_profiles": "geography_profile_provider",
    "report_drafts": "report_policy",
}
_ACTIVATION_DOMAINS = tuple((*_ACTIVATION_EVIDENCE_KINDS, "agent"))
_RAW_ACCESS_CLASSES = frozenset({"raw", "bronze", "bronze_external", "unknown_review_required"})
_PARAMETER_TOKEN = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
_COMMIT_IDEMPOTENCY_SUFFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
P15_APPROVED_VIEWS_HASH = canonical_json_hash(
    [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
)

QUALITY_PROFILE_TABLE_CONTRACT = TableContract(
    contract_id="cpdi.quality.profile.v1",
    contract_version="1.0",
    zone="gold",
    table_name="gold.quality_profiles",
    owner_package_id="P21",
    columns=[
        ColumnContract(
            name="target_id",
            logical_type="string",
            nullable=False,
            description="Quality target identifier.",
        ),
        ColumnContract(
            name="status",
            logical_type="string",
            nullable=False,
            description="Current aggregate P13 quality state.",
        ),
        ColumnContract(
            name="severity",
            logical_type="string",
            nullable=False,
            description="Highest severity among current open P13 results.",
        ),
        ColumnContract(
            name="source_revision_ids",
            logical_type="list<string>",
            nullable=False,
            description="Source revisions supporting the current quality state.",
        ),
    ],
    key_columns=["target_id"],
    partition_columns=[],
    write_mode="merge",
    source_dependencies=["P13.quality_result"],
    quality_rule_ids=[],
)
_QUALITY_PROFILE_TABLE_CONTRACT_ID = str(QUALITY_PROFILE_TABLE_CONTRACT.contract_id)
_QUALITY_PROFILE_SEVERITY_ORDER = {
    "none": 0,
    "info": 1,
    "low": 2,
    "medium": 3,
    "high": 4,
    "critical": 5,
}


def _gold_contract_for_dependency(dependency: str, lake_contracts: Mapping[str, Any]) -> Any:
    try:
        contract = lake_contracts[f"{dependency}:gold"]
    except KeyError:
        raise ContractViolation(
            "Metric source dependency has no registered gold contract.",
            code="METRIC_GOLD_CONTRACT_UNAVAILABLE",
            details={"dependency": dependency},
        ) from None
    if contract.zone != "gold" or not str(contract.table_name).startswith("gold."):
        raise ContractViolation(
            "Metric source dependency is not a promoted gold table.",
            code="METRIC_GOLD_CONTRACT_INVALID",
            details={"dependency": dependency},
        )
    return contract


def _gold_evidence(
    lake: DuckLakeRuntime, table_name: str, *, source_revision_id: str | None = None
) -> tuple[LakeSnapshotRef, tuple[str, ...]] | None:
    """Read the current gold snapshot and its P13 row statuses, never bronze/silver."""

    if not table_name.startswith("gold."):
        raise ContractViolation(
            "Analytical input must be a gold table.", code="METRIC_GOLD_ONLY_REQUIRED"
        )
    try:
        with lake.reader_factory.open(
            ReadContext(trace_id="metric-evidence", purpose_code="metric"), purpose="metric"
        ) as reader:
            snapshot = reader.current_snapshot(table_name)
            # ``table_name`` is selected from the immutable P15 contract registry.
            sql = f"SELECT source_revision_id, quality_status FROM {table_name}"  # noqa: S608
            parameters: tuple[object, ...] = ()
            if source_revision_id is not None:
                sql += " WHERE source_revision_id = ?"
                parameters = (source_revision_id,)
            observed = reader.execute_arrow_bounded(sql, parameters, timeout_seconds=15).to_pylist()
    except Exception:
        return None
    statuses = tuple(
        sorted(
            {
                str(row.get("quality_status")).strip().casefold()
                for row in observed
                if row.get("quality_status") is not None
            }
        )
    )
    if snapshot.row_count < 1 or not observed or not statuses:
        return None
    return snapshot, statuses


def _production_metric_registry(
    lake: DuckLakeRuntime, lake_contracts: Mapping[str, Any]
) -> MetricRegistry:
    """Use the P15 registry, making a version executable only with promoted evidence."""

    base = production_metric_registry()
    catalog = production_metric_catalog()
    policies = dict(catalog.policies)
    changed = False
    for version in catalog.versions:
        available = True
        for dependency in version.source_dependencies:
            contract = _gold_contract_for_dependency(dependency, lake_contracts)
            evidence = _gold_evidence(lake, str(contract.table_name))
            if evidence is None or not set(evidence[1]).issubset({"pass", "warning"}):
                available = False
                break
        if available:
            policy_id = str(version.metric_version_id)
            policies[policy_id] = replace(
                policies[policy_id],
                availability_status="available",
                availability_reason="Promoted gold snapshot and P13 quality evidence verified.",
            )
            changed = True
    if not changed:
        return base
    return MetricRegistry(catalog.definitions, catalog.versions, policies)


def _metric_input_resolver(
    lake: DuckLakeRuntime, lake_contracts: Mapping[str, Any]
) -> Callable[..., MetricInputBinding]:
    def resolve(version: Any, parameters: Mapping[str, Any], as_of: Any) -> MetricInputBinding:
        del as_of
        snapshots: list[LakeSnapshotRef] = []
        revisions: set[str] = set()
        statuses: set[str] = set()
        requested_revision = parameters.get("source_revision_id")
        for dependency in version.source_dependencies:
            contract = _gold_contract_for_dependency(dependency, lake_contracts)
            evidence = _gold_evidence(
                lake, str(contract.table_name), source_revision_id=str(requested_revision)
            )
            if evidence is None:
                raise ContractViolation(
                    "Metric source revision has no promoted gold evidence.",
                    code="METRIC_SOURCE_EVIDENCE_UNAVAILABLE",
                    details={"table": str(contract.table_name)},
                )
            snapshot, row_statuses = evidence
            snapshots.append(snapshot)
            revisions.add(str(requested_revision))
            statuses.update(row_statuses)
        if not snapshots or not revisions:
            raise ContractViolation(
                "Metric input binding has no promoted source evidence.",
                code="METRIC_INPUTS_UNPINNED",
            )
        return MetricInputBinding(
            source_snapshots=tuple(snapshots),
            source_revision_ids=tuple(sorted(revisions)),
            geography_version_id=(
                str(parameters["geography_version_id"])
                if parameters.get("geography_version_id") is not None
                else None
            ),
            source_contract_ids=tuple(str(item) for item in version.source_dependencies),
            quality_statuses=tuple(sorted(statuses)),
        )

    return resolve


def _metric_query_executor(
    lake: DuckLakeRuntime,
) -> Callable[..., MetricExecutionOutput]:
    def approved_view_for_query(query: str) -> str | None:
        marker = "gold.curated_"
        if marker not in query:
            return None
        suffix = query.split(marker, 1)[1]
        model_id = suffix.split("_observations", 1)[0]
        return f"{marker}{model_id}_observations"

    def execute(
        policy: Any, parameters: Mapping[str, Any], inputs: MetricInputBinding
    ) -> MetricExecutionOutput:
        del inputs
        query = str(policy.normalized_query)
        if "gold." not in query.casefold() or not query.lstrip().casefold().startswith(
            ("select", "with")
        ):
            raise ContractViolation(
                "Metric policy is not an approved gold-only query.",
                code="METRIC_APPROVED_GOLD_SQL_REQUIRED",
            )
        names = _PARAMETER_TOKEN.findall(query)
        if any(name not in parameters for name in names):
            raise ContractViolation(
                "Approved metric query has unbound parameters.", code="METRIC_PARAMETER_UNBOUND"
            )
        bound_query = _PARAMETER_TOKEN.sub("?", query)
        view_name = approved_view_for_query(query)
        with lake.reader_factory.open(
            ReadContext(trace_id="metric-execution", purpose_code="metric"), purpose="metric"
        ) as reader:
            if view_name is not None:
                reader.describe_view(view_name)
            table = reader.execute_arrow_bounded(
                bound_query,
                tuple(parameters[name] for name in names),
                timeout_seconds=policy.limits.timeout_seconds,
            )
        return MetricExecutionOutput(
            query_execution_id=f"metric-query-{canonical_json_hash([query, parameters])[:32]}",
            table=table,
            evidence=(),
            bytes_processed=table.nbytes,
        )

    return execute


def _metric_observation_sink(
    lake: DuckLakeRuntime, lake_contracts: Mapping[str, Any]
) -> Callable[[Sequence[MetricObservation]], None]:
    def sink(observations: Sequence[MetricObservation]) -> None:
        if not observations:
            return
        context = _METRIC_RUN_CONTEXT.get()
        if context is None:
            raise ContractViolation(
                "Metric observations require an orchestration run context.",
                code="METRIC_OBSERVATION_CONTEXT_REQUIRED",
            )
        contract = lake_contracts["cpdi.metric.observation.v1:gold"]
        rows = []
        revision_ids: set[str] = set()
        for item in observations:
            revision_ids.update(item.source_revision_ids)
            numeric = isinstance(item.value, int | float) and not isinstance(item.value, bool)
            rows.append(
                {
                    "metric_version_id": item.metric_version_id,
                    "geography_version_id": item.geography_version_id,
                    "entity_id": item.entity_id,
                    "observation_start": item.observation_start,
                    "observation_end": item.observation_end,
                    "value_decimal": None,
                    "value_double": float(item.value) if numeric else None,
                    "value_text": None if numeric or item.value is None else str(item.value),
                    "unit": item.unit,
                    "estimate_status": item.estimate_status,
                    "source_revision_ids": list(item.source_revision_ids),
                    "query_artifact_id": item.query_artifact_id,
                    "query_result_hash": item.query_result_hash,
                    "quality_status": item.quality_status,
                }
            )
        table = pa.Table.from_pylist(rows)
        batches = tuple(table.to_batches())
        lake.commit_service.commit(
            LakeCommitRequest(
                idempotency_key=(
                    f"{context.idempotency_key}:metric-observations:"
                    f"{canonical_json_hash([row['query_result_hash'] for row in rows])[:32]}"
                ),
                table_contract_id=contract.contract_id,
                table_contract_version=contract.contract_version,
                target_table=contract.table_name,
                write_mode=contract.write_mode,
                source_revision_ids=sorted(revision_ids),
                partition_values={},
                expected_schema_hash=schema_hash(table.schema),
                pipeline_run_id=context.pipeline_run_id,
            ),
            tuple(
                ParsedBatch(
                    contract=contract,
                    batch=batch,
                    lineage=BatchLineage(
                        source_asset_id="metric-observation",
                        source_revision_id=sorted(revision_ids)[0],
                        source_file_key="metric://production",
                        source_row_start=None,
                        source_row_end=None,
                        parser_id="cpdi-orchestration.metric-sink",
                        parser_version="1",
                        pipeline_run_id=context.pipeline_run_id,
                    ),
                )
                for batch in batches
            ),
            context,
        )

    return sink


_EMPTY_OVERRIDES = RuntimeOverrides()


def _configured_resources(
    dagster_settings: DagsterSettings,
    api_settings: ApiSettings,
    query_settings: QuerySettings,
    storage_settings: StorageSettings | None,
    *,
    local_object_store_root: Path | None = None,
    portfolio_path: Path | None = None,
    overrides: RuntimeOverrides = _EMPTY_OVERRIDES,
) -> OrchestrationResources:
    clock = _SystemClock()
    ids = _UuidFactory()
    production = dagster_settings.common.environment == "production"
    if storage_settings is not None:
        object_store = overrides.object_store or PyArrowS3ObjectStore(
            storage_settings, production=production
        )
    else:
        if production:
            raise RuntimeConfigurationError(
                "Production requires the configured object store.",
                code="PRODUCTION_OBJECT_STORE_REQUIRED",
            )
        object_store = overrides.object_store or LocalFilesystemObjectStore(
            local_object_store_root or dagster_settings.common.work_dir / "object-store"
        )
    catalog = overrides.catalog_state or SQLiteCatalogState(
        dagster_settings.catalog_db_path,
        clock=clock,
        id_factory=ids,
        artifact_validator=lambda manifest: _manifest_valid(object_store, manifest),
        production=production,
    )
    app_state = overrides.app_state or SQLiteApplicationState(
        api_settings.app_db_path,
        clock=clock,
        id_factory=ids,
        pepper_file=api_settings.app_token_pepper_file,
        production=production,
    )
    catalog.initialize()
    app_state.initialize()
    app_state.register_internal_service("report-callback")
    policies = _host_policies()
    policy_for_url = _policy_lookup(policies)
    policy_registry = HostPolicyRegistry(policies)
    known_policy_ids = frozenset(policy.host_policy_id for policy in policies)
    managed_http = ManagedHttpClient(
        policy_registry, dagster_settings.common.work_dir / "http-spool", clock=clock
    )
    http = overrides.http or _PolicyAliasHttpClient(
        managed_http,
        policy_for_url,
        frozenset(official_id for official_id in _official_host_policy_ids()),
    )
    provider = _ManagedSourceProvider(http, policy_for_url)
    raw = RawPreservationService(
        object_store,
        lambda asset_id: _load_asset(catalog, asset_id),
        dagster_settings.common.work_dir / "raw",
    )
    ingestion = IngestionServices(
        http=http,
        host_policies=policy_registry,
        raw_preservation=raw,
        discovery=DiscoveryRunner(catalog, clock=clock),
        snapshots=SnapshotRunner(http, raw, catalog),
        reconciler=FetchReconciler(object_store, clock=clock),
        dlt=DltAdapter(),
    )
    parser = ParseService(
        default_parser_registry(),
        object_store,
        quarantine_workspace=dagster_settings.common.work_dir / "quarantine",
    )
    lake_contracts = _runtime_contracts()
    lake = DuckLakeRuntime(
        dagster_settings.ducklake_catalog_path,
        dagster_settings.common.work_dir / "lake-data",
        table_contracts=list(lake_contracts.values()),
        approved_views=(
            *GEOGRAPHY_APPROVED_VIEWS,
            *P15_APPROVED_VIEWS,
        ),
        clock=clock,
        id_factory=ids,
        memory_limit_mb=query_settings.memory_limit_mb,
        threads=query_settings.max_threads,
        temporary_directory=query_settings.temporary_directory,
    )
    lake.initialize(
        RunContext(
            trace_id="runtime-bootstrap",
            pipeline_run_id=dagster_settings.common.release_id,
            package_id="P21",
            idempotency_key=f"runtime-bootstrap:{dagster_settings.common.release_id}",
            requested_by="runtime",
        )
    )
    portfolio = _PortfolioPolicy(portfolio_path or _portfolio_path())
    read_context = ReadContext(
        trace_id=f"{dagster_settings.common.release_id}:reports",
        principal_id="report-callback",
        purpose_code="report_orchestration",
    )
    pending = SQLitePendingReportRequestService(app_state, read_context)

    def no_metric_input(*_: Any) -> Any:
        raise ContractViolation(
            "Metric input resolver is not configured.", code="METRIC_INPUT_UNAVAILABLE"
        )

    def no_metric_execution(*_: Any) -> Any:
        raise ContractViolation(
            "Metric query executor is not configured.", code="METRIC_EXECUTOR_UNAVAILABLE"
        )

    geography_references = overrides.geography_references or _geography_references(
        _geography_reference_path()
    )
    normalizer_registry = (
        _producer_silver_normalizer_registry(geography_references)
        if overrides.normalizer_registry is None
        else overrides.normalizer_registry
    )
    quality = overrides.quality or QualityRunner(
        build_production_quality_registry(
            lambda evaluation: _quality_table_frame(lake, evaluation),
            source_count_receipts=portfolio.verified_count_receipts,
        ),
        lambda request: _quality_snapshot_ref(lake, request),
        clock.now_utc,
    )
    geography = overrides.geography or (
        GeographyResolver(geography_references)
        if not isinstance(geography_references, _UnavailableGeographyReferences)
        else _UnavailableGeographyResolver()
    )
    metrics = overrides.metrics or MetricService(
        _production_metric_registry(lake, lake_contracts),
        _metric_input_resolver(lake, lake_contracts),
        _metric_query_executor(lake),
        geographies=geography_references,
        observation_sink=_metric_observation_sink(lake, lake_contracts),
    )
    curated = curated_domain_registry(lambda context: _curated_source_loader(lake, context))
    cache = SearchSnapshotCache(dagster_settings.common.cache_dir / "search")
    search = overrides.search_builder or SearchIndexBuilder(
        source=LakeDocumentChunkSource(lake.reader_factory),
        object_store=object_store,
        cache=cache,
        build_root=dagster_settings.common.work_dir / "search",
        clock=clock,
    )
    from cpdi_reports import ReportPublication

    report_publication = ReportPublication(app_state)
    report_runtime = overrides.report_execution
    if report_runtime is None:
        report_runtime = build_production_report_runtime(
            reader_factory=lake.reader_factory,
            object_store=object_store,
            workspace=dagster_settings.common.work_dir / "reports",
            publication=report_publication,
            audit_path=dagster_settings.common.work_dir / "query-audit" / "events.jsonl",
            clock=clock,
            id_factory=ids,
        )
    reports = overrides.reports or getattr(report_runtime, "artifacts", None)
    from cpdi_reports import CaseReportExecution, WorkflowReportRouter

    workflow_report_execution = WorkflowReportRouter(
        getattr(report_runtime, "execution", report_runtime),
        CaseReportExecution(
            app_state, object_store, dagster_settings.common.work_dir / "reports", clock
        ),
    )
    if reports is None:
        raise RuntimeConfigurationError(
            "The report runtime did not provide an artifact service.",
            code="REPORT_ARTIFACTS_UNAVAILABLE",
        )
    callbacks = SignedReportStateCallbackClient(
        str(dagster_settings.internal_callback_url),
        dagster_settings.internal_callback_secret_file,
    )
    dependencies = SourcePureDependencies(
        clock=clock, id_factory=ids, canonicalize_url=lambda value: value
    )
    bindings = overrides.source_bindings or _source_bindings(
        dependencies, provider, portfolio, known_policy_ids
    )
    runner = RuntimeStageRunner(
        object_store=object_store,
        catalog=catalog,
        ingestion=ingestion,
        parsers=parser,
        lake_commit=lake.commit_service,
        lake_reader_factory=lake.reader_factory,
        quality=quality,
        geography=geography,
        metrics=metrics,
        curated=curated,
        search_builder=search,
        reports=reports,
        lake_contracts=lake_contracts,
        source_bindings=bindings,
        provider=provider,
        work_dir=dagster_settings.common.work_dir,
        portfolio=portfolio,
        clock=clock,
        normalizer_registry=normalizer_registry,
        report_execution=workflow_report_execution,
        report_request_reader=pending,
        report_callbacks=callbacks,
    )
    adapter = _StageAdapter(runner, catalog)
    object_store_adapter = _StageAdapter(runner, object_store)
    parser_adapter = _StageAdapter(runner, parser)
    quality_adapter = _StageAdapter(runner, quality)
    geography_adapter = _StageAdapter(runner, geography)
    metrics_adapter = _StageAdapter(runner, metrics)
    search_adapter = _StageAdapter(runner, search)
    reports_adapter = _StageAdapter(runner, reports)
    ingestion_adapter = IngestionServices(
        http=http,
        host_policies=HostPolicyRegistry(policies),
        raw_preservation=_StageAdapter(runner, raw),
        discovery=_StageAdapter(runner, ingestion.discovery),
        snapshots=_StageAdapter(runner, ingestion.snapshots),
        reconciler=_StageAdapter(runner, ingestion.reconciler),
        dlt=_StageAdapter(runner, ingestion.dlt),
    )
    return OrchestrationResources(
        object_store=object_store_adapter,
        catalog_state=adapter,
        pending_reports=pending,
        report_callbacks=callbacks,
        lake_reader_factory=lake.reader_factory,
        lake_commit=adapter,
        lake_migrations=lake.migration_runner,
        ingestion=ingestion_adapter,
        parsers=parser_adapter,
        quality=quality_adapter,
        geography=geography_adapter,
        metrics=metrics_adapter,
        search_builder=search_adapter,
        reports=reports_adapter,
        logger=_Logger(logging.getLogger("cpdi.orchestration")),
    )


def build_configured_resources(
    dagster_settings: DagsterSettings,
    api_settings: ApiSettings,
    storage_settings: StorageSettings | None,
    query_settings: QuerySettings,
    *,
    local_object_store_root: Path | None = None,
    portfolio_path: Path | None = None,
    overrides: RuntimeOverrides = _EMPTY_OVERRIDES,
) -> OrchestrationResources:
    """Build concrete resources; local object storage is non-production only."""
    try:
        return _configured_resources(
            dagster_settings,
            api_settings,
            query_settings,
            storage_settings,
            local_object_store_root=local_object_store_root,
            portfolio_path=portfolio_path,
            overrides=overrides,
        )
    except ContractViolation:
        raise
    except Exception:
        raise RuntimeConfigurationError(
            "The orchestration runtime could not be configured.",
            code="RUNTIME_CONFIGURATION_INVALID",
        ) from None


def load_configured_resources(
    *, overrides: RuntimeOverrides = _EMPTY_OVERRIDES
) -> OrchestrationResources:
    """Explicit execution entrypoint with safe local-vs-S3 selection."""
    from cpdi_config import (
        load_api_settings,
        load_dagster_settings,
        load_query_settings,
        load_storage_settings,
    )

    try:
        dagster_settings = load_dagster_settings()
        api_settings = load_api_settings()
        query_settings = load_query_settings()
        mode = os.environ.get("CPDI_OBJECT_STORE", "").strip().lower()
        if mode not in {"", "s3", "local"}:
            raise RuntimeConfigurationError(
                "Object-store mode is invalid.", code="OBJECT_STORE_MODE_INVALID"
            )
        local = mode == "local" or (
            mode == ""
            and dagster_settings.common.environment != "production"
            and not os.environ.get("HETZNER_S3_ACCESS_KEY_ID_FILE")
        )
        if local:
            if dagster_settings.common.environment == "production":
                raise RuntimeConfigurationError(
                    "Production requires S3 object storage.",
                    code="PRODUCTION_OBJECT_STORE_REQUIRED",
                )
            root = Path(
                os.environ.get(
                    "OBJECT_STORE_LOCAL_ROOT",
                    str(dagster_settings.common.work_dir / "object-store"),
                )
            )
            if not root.is_absolute():
                raise RuntimeConfigurationError(
                    "Local object-store root must be absolute.", code="OBJECT_STORE_ROOT_INVALID"
                )
            return build_configured_resources(
                dagster_settings,
                api_settings,
                None,
                query_settings,
                local_object_store_root=root,
                portfolio_path=_portfolio_path(),
                overrides=overrides,
            )
        return build_configured_resources(
            dagster_settings,
            api_settings,
            load_storage_settings(),
            query_settings,
            portfolio_path=_portfolio_path(),
            overrides=overrides,
        )
    except ContractViolation:
        raise
    except Exception:
        raise RuntimeConfigurationError(
            "Configured orchestration settings are unavailable.",
            code="RUNTIME_CONFIGURATION_REQUIRED",
        ) from None


class _LazyBundle:
    def __init__(self) -> None:
        self.resources: OrchestrationResources | None = None

    def load(self) -> OrchestrationResources:
        if self.resources is None:
            self.resources = load_configured_resources()
        return self.resources


class _LazyProxy:
    def __init__(self, bundle: _LazyBundle, path: str) -> None:
        self._bundle = bundle
        self._path = path

    def _value(self) -> Any:
        value: Any = self._bundle.load()
        for part in self._path.split("."):
            value = getattr(value, part)
        return value

    def run_stage(self, stage: str, payload: dict[str, Any]) -> Any:
        return self._value().run_stage(stage, payload)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._value(), name)


def lazy_resources() -> OrchestrationResources:
    """Import-safe resources that configure only when an asset executes."""
    bundle = _LazyBundle()

    def proxy(path: str) -> _LazyProxy:
        return _LazyProxy(bundle, path)

    ingestion = IngestionServices(
        http=proxy("ingestion.http"),
        host_policies=proxy("ingestion.host_policies"),
        raw_preservation=proxy("ingestion.raw_preservation"),
        discovery=proxy("ingestion.discovery"),
        snapshots=proxy("ingestion.snapshots"),
        reconciler=proxy("ingestion.reconciler"),
        dlt=proxy("ingestion.dlt"),
    )
    return OrchestrationResources(
        object_store=proxy("object_store"),
        catalog_state=proxy("catalog_state"),
        pending_reports=proxy("pending_reports"),
        report_callbacks=proxy("report_callbacks"),
        lake_reader_factory=proxy("lake_reader_factory"),
        lake_commit=proxy("lake_commit"),
        lake_migrations=proxy("lake_migrations"),
        ingestion=ingestion,
        parsers=proxy("parsers"),
        quality=proxy("quality"),
        geography=proxy("geography"),
        metrics=proxy("metrics"),
        search_builder=proxy("search_builder"),
        reports=proxy("reports"),
        logger=proxy("logger"),
    )


__all__ = [
    "QUALITY_PROFILE_TABLE_CONTRACT",
    "RuntimeConfigurationError",
    "RuntimeOverrides",
    "RuntimeStageRunner",
    "build_configured_resources",
    "lazy_resources",
    "load_configured_resources",
]
