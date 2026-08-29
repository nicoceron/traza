"""Frozen Dagster assets whose bodies delegate to package-owned services."""

import inspect
import json
from dataclasses import dataclass
from typing import Any

import dagster as dg
from cpdi_contracts import ContractViolation, RetryableOperationFailure
from cpdi_orchestration.descriptors import ALL_SOURCE_DESCRIPTORS, descriptor_for
from cpdi_orchestration.models import REQUIRED_RUN_TAGS, OrchestrationResources


@dataclass(frozen=True, slots=True)
class AssetRecord:
    key: str
    upstream: tuple[str, ...]
    partition_keys: tuple[str, ...]
    pool: str | None
    service_path: str


ASSET_RECORDS = (
    AssetRecord(
        "catalog/source_scan",
        (),
        ("source_system_id",),
        "http_host/<normalized-host>",
        "ingestion.discovery",
    ),
    AssetRecord(
        "catalog/source_assets",
        ("catalog/source_scan",),
        ("source_system_id",),
        "catalog_writer",
        "catalog_state",
    ),
    AssetRecord(
        "raw/source_revisions",
        ("catalog/source_assets",),
        ("source_system_id", "asset_id"),
        "http_host/<normalized-host>",
        "ingestion.snapshots",
    ),
    AssetRecord(
        "lake/bronze_tables",
        ("raw/source_revisions",),
        ("asset_id", "revision_id"),
        "ducklake_writer",
        "parsers",
    ),
    AssetRecord(
        "lake/silver_tables",
        ("lake/bronze_tables",),
        ("asset_id", "revision_id"),
        "ducklake_writer",
        "lake_commit",
    ),
    AssetRecord(
        "quality/results",
        ("lake/silver_tables",),
        ("asset_id", "revision_id"),
        "catalog_writer",
        "quality",
    ),
    AssetRecord(
        "geography/resolutions",
        ("lake/silver_tables", "quality/results"),
        ("geography_version_id", "reference_date"),
        "ducklake_writer",
        "geography",
    ),
    AssetRecord(
        "metrics/materializations",
        ("lake/silver_tables", "quality/results", "geography/resolutions"),
        ("metric_version_id", "as_of"),
        "ducklake_writer",
        "metrics",
    ),
    AssetRecord(
        "search/document_chunks",
        ("lake/silver_tables", "quality/results"),
        ("source_revision_id",),
        "ducklake_writer",
        "lake_commit",
    ),
    AssetRecord(
        "search/lance_index",
        ("search/document_chunks",),
        ("index_name", "index_version"),
        "lance_writer",
        "search_builder",
    ),
    AssetRecord(
        "reports/artifacts",
        ("quality/results", "metrics/materializations", "search/lance_index"),
        ("report_id",),
        "report_renderer",
        "reports",
    ),
    AssetRecord(
        "release/evidence",
        ("reports/artifacts",),
        ("release_id",),
        None,
        "object_store",
    ),
)

SOURCE_PARTITIONS = dg.StaticPartitionsDefinition(
    sorted({str(item.source_system_id) for item in ALL_SOURCE_DESCRIPTORS})
)
ASSET_PARTITIONS = dg.DynamicPartitionsDefinition(name="cpdi_asset_ids")
DATE_PARTITIONS = dg.DailyPartitionsDefinition(start_date="2026-01-01", timezone="America/Bogota")
REPORT_PARTITIONS = dg.DynamicPartitionsDefinition(name="cpdi_report_ids")


def bounded_backfill_selection(values: list[str], *, maximum: int = 100) -> tuple[str, ...]:
    if maximum < 1 or maximum > 1_000:
        raise ValueError("BACKFILL_BOUND_INVALID")
    unique = tuple(dict.fromkeys(values))
    if len(unique) > maximum:
        raise ContractViolation(
            "Backfill selection exceeds its configured bound.", code="BACKFILL_SELECTION_TOO_LARGE"
        )
    return unique


def _target(resources: OrchestrationResources, path: str) -> Any:
    value: Any = resources
    for part in path.split("."):
        value = getattr(value, part)
    return value


def _payload(context: dg.AssetExecutionContext, record: AssetRecord) -> dict[str, Any]:
    tags = dict(context.run.tags)
    payload: dict[str, Any] = {
        "asset_key": record.key,
        "partition_keys": list(record.partition_keys),
        "run_id": context.run.run_id,
        "pipeline_run_id": context.run.run_id,
        "idempotency_key": f"dagster:{context.run.run_id}",
        "requested_by": "dagster",
        "tags": {key: tags.get(key, "") for key in REQUIRED_RUN_TAGS},
    }
    if context.has_partition_key:
        payload["partition_key"] = context.partition_key
    source_system_id = tags.get("cpdi/source_system_id")
    report_id = tags.get("cpdi/report_id")
    if report_id and report_id != "unset":
        payload["report_id"] = report_id
    for field, tag in (
        ("source_system_id", "cpdi/source_system_id"),
        ("asset_id", "cpdi/asset_id"),
        ("revision_id", "cpdi/revision_id"),
    ):
        value = tags.get(tag)
        if value and value != "unset":
            payload[field] = value
    if source_system_id and source_system_id != "unset":
        payload["source_descriptor"] = descriptor_for(source_system_id).model_dump(mode="json")
    # Downstream assets do not receive upstream Python return values in a
    # stable way.  Their source-backed inputs are therefore explicit run
    # configuration, carried in namespaced tags and copied only when present.
    for field, tag in (
        ("table_contract_id", "cpdi/table_contract_id"),
        ("silver_table_contract_id", "cpdi/silver_table_contract_id"),
        ("value", "cpdi/geography_value"),
        ("scheme", "cpdi/geography_scheme"),
        ("code", "cpdi/geography_code"),
        ("reference_date", "cpdi/geography_reference_date"),
        ("parent_code", "cpdi/geography_parent_code"),
        ("model_id", "cpdi/model_id"),
        ("model_version", "cpdi/model_version"),
        ("source_snapshot_id", "cpdi/source_snapshot_id"),
        ("recommit_silver", "cpdi/recommit_silver"),
    ):
        value = tags.get(tag)
        if value and value != "unset":
            if field == "recommit_silver":
                if value.casefold() not in {"true", "false"}:
                    raise ContractViolation(
                        "A declared silver re-commit flag is invalid.",
                        code="SILVER_RECOMMIT_CONFIG_INVALID",
                    )
                payload[field] = value.casefold() == "true"
            else:
                payload[field] = value
    for field, tag in (
        ("request", "cpdi/request_json"),
        ("request", "cpdi/metric_request_json"),
        ("request", "cpdi/search_request_json"),
        ("quality_result", "cpdi/quality_result_json"),
        ("source_snapshots", "cpdi/source_snapshots_json"),
        ("source_revision_ids", "cpdi/source_revision_ids_json"),
        ("partition_values", "cpdi/partition_values_json"),
        ("activation_evidence_hashes", "cpdi/activation_evidence_hashes_json"),
    ):
        value = tags.get(tag)
        if not value or value == "unset":
            continue
        try:
            payload[field] = json.loads(value)
        except (TypeError, json.JSONDecodeError) as error:
            raise ContractViolation(
                "A declared orchestration input is not valid JSON.",
                code="RUN_INPUT_CONFIG_INVALID",
                details={"tag": tag},
            ) from error
    return payload


def _execute(context: dg.AssetExecutionContext, record: AssetRecord) -> Any:
    resources: OrchestrationResources = context.resources.cpdi
    service = _target(resources, record.service_path)
    runner = getattr(service, "run_stage", None)
    if not callable(runner):
        raise dg.Failure(
            description=f"ORCHESTRATION_STAGE_NOT_IMPLEMENTED:{record.key}",
            metadata={"service_path": record.service_path},
        )
    try:
        payload = _payload(context, record)
        result = runner(record.key, payload)
        if inspect.isawaitable(result):
            raise dg.Failure(description="ASYNC_STAGE_REQUIRES_SYNC_ADAPTER")
        return result
    except RetryableOperationFailure as error:
        raise dg.RetryRequested(max_retries=3, seconds_to_wait=1) from error
    except ContractViolation as error:
        detail = error.to_error_detail()
        raise dg.Failure(
            description=detail.safe_message,
            metadata={"safe_code": detail.code},
            allow_retries=False,
        ) from error


def _compute_for(record: AssetRecord):
    def compute(context: dg.AssetExecutionContext) -> Any:
        return _execute(context, record)

    compute.__name__ = record.key.replace("/", "_")
    return compute


def build_assets() -> tuple[dg.AssetsDefinition, ...]:
    retry = dg.RetryPolicy(max_retries=3, delay=1, backoff=dg.Backoff.EXPONENTIAL)
    assets = []
    for record in ASSET_RECORDS:
        partition_def = (
            SOURCE_PARTITIONS
            if record.key
            in {
                "catalog/source_scan",
                "catalog/source_assets",
            }
            else None
        )

        compute = _compute_for(record)
        assets.append(
            dg.asset(
                key=dg.AssetKey(record.key.split("/")),
                deps=[dg.AssetKey(item.split("/")) for item in record.upstream],
                metadata={
                    "cpdi/contract_version": "1.0",
                    "cpdi/partition_keys": list(record.partition_keys),
                    "cpdi/concurrency_pool": record.pool or "none",
                    "cpdi/service_path": record.service_path,
                },
                group_name=record.key.split("/", 1)[0],
                required_resource_keys={"cpdi"},
                partitions_def=partition_def,
                pool="http_host" if record.pool == "http_host/<normalized-host>" else record.pool,
                retry_policy=retry,
                code_version="cpdi-r1-v1",
            )(compute)
        )
    return tuple(assets)


__all__ = [
    "ASSET_PARTITIONS",
    "ASSET_RECORDS",
    "DATE_PARTITIONS",
    "REPORT_PARTITIONS",
    "SOURCE_PARTITIONS",
    "bounded_backfill_selection",
    "build_assets",
]
