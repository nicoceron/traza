"""Frozen Dagster graph and delegated execution tests."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

import dagster as dg
from cpdi_contracts import ContractViolation, SourceOrchestrationDescriptor
from cpdi_orchestration.assets import (
    ASSET_RECORDS,
    SOURCE_PARTITIONS,
    bounded_backfill_selection,
)
from cpdi_orchestration.definitions import JOB_SELECTIONS, build_definitions, defs
from cpdi_orchestration.descriptors import (
    ALL_SOURCE_DESCRIPTORS,
    SOURCE_DESCRIPTORS,
    descriptor_for,
    validate_descriptors,
)
from cpdi_orchestration.models import IngestionServices, OrchestrationResources

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = json.loads(
    (ROOT / "spec/native-stack-r1/ORCHESTRATION_REGISTRY.json").read_text(encoding="utf-8")
)


def _asset_key(dep: dg.AssetDep) -> str:
    return dep.asset_key.to_user_string()


def test_definitions_are_loadable_with_exact_asset_keys() -> None:
    dg.Definitions.validate_loadable(defs)
    assert sorted(key.to_user_string() for key in defs.resolve_all_asset_keys()) == sorted(
        item["key"] for item in REGISTRY["assets"]
    )


def test_asset_records_match_registry_structure() -> None:
    actual = [
        {
            "key": item.key,
            "upstream": list(item.upstream),
            "partition_keys": list(item.partition_keys),
            "pool": item.pool,
        }
        for item in ASSET_RECORDS
    ]
    expected = [
        {key: item[key] for key in ("key", "upstream", "partition_keys", "pool")}
        for item in REGISTRY["assets"]
    ]
    assert actual == expected


def test_asset_dependencies_and_metadata_match_records() -> None:
    specs = {spec.key.to_user_string(): spec for spec in defs.resolve_all_asset_specs()}
    for record in ASSET_RECORDS:
        spec = specs[record.key]
        assert sorted(_asset_key(dep) for dep in spec.deps) == sorted(record.upstream)
        assert spec.metadata["cpdi/partition_keys"] == list(record.partition_keys)
        assert spec.metadata["cpdi/concurrency_pool"] == (record.pool or "none")
        assert spec.metadata["cpdi/service_path"] == record.service_path


def test_jobs_match_registry_and_only_add_implicit_asset_job() -> None:
    expected = {item["name"]: tuple(item["assets"]) for item in REGISTRY["jobs"]}
    assert JOB_SELECTIONS == expected
    extension = json.loads((ROOT / "apps/dagster/product-orchestration-registry.json").read_text())
    assert set(defs.get_repository_def().job_names) == {
        "__ASSET_JOB",
        *extension["jobs"],
        *expected,
    }
    for name, expected_keys in expected.items():
        job = defs.resolve_job_def(name)
        assert {key.to_user_string() for key in job.asset_layer.executable_asset_keys} == set(
            expected_keys
        )


def test_schedules_are_exact_and_stopped() -> None:
    schedules = {item.name: item for item in defs.get_repository_def().schedule_defs}
    assert set(schedules) == {item["name"] for item in REGISTRY["schedules"]}
    assert all(
        item.default_status is dg.DefaultScheduleStatus.STOPPED for item in schedules.values()
    )


def test_sensors_are_exact_and_stopped() -> None:
    sensors = {item.name: item for item in defs.get_repository_def().sensor_defs}
    extension = json.loads((ROOT / "apps/dagster/product-orchestration-registry.json").read_text())
    assert set(sensors) == {item["name"] for item in REGISTRY["sensors"]} | {
        item["name"] for item in extension["sensors"]
    }
    for item in extension["sensors"]:
        assert sensors[item["name"]].minimum_interval_seconds == item["minimum_interval_seconds"]
        assert sensors[item["name"]].job_name == item["job"]
        assert not item["default_enabled"]
    assert all(item.default_status is dg.DefaultSensorStatus.STOPPED for item in sensors.values())


def test_resource_contract_field_order_is_frozen() -> None:
    assert [item.name for item in dataclasses.fields(IngestionServices)] == [
        "http",
        "host_policies",
        "raw_preservation",
        "discovery",
        "snapshots",
        "reconciler",
        "dlt",
    ]
    assert [item.name for item in dataclasses.fields(OrchestrationResources)] == [
        "object_store",
        "catalog_state",
        "pending_reports",
        "report_callbacks",
        "lake_reader_factory",
        "lake_commit",
        "lake_migrations",
        "ingestion",
        "parsers",
        "quality",
        "geography",
        "metrics",
        "search_builder",
        "reports",
        "logger",
    ]
    assert OrchestrationResources.__dataclass_params__.frozen
    assert IngestionServices.__dataclass_params__.frozen


def test_source_partitions_and_descriptors_are_exact() -> None:
    assert set(SOURCE_PARTITIONS.get_partition_keys()) == {
        str(item.source_system_id) for item in ALL_SOURCE_DESCRIPTORS
    }
    assert len(ALL_SOURCE_DESCRIPTORS) == 21
    assert len({str(item.source_system_id) for item in ALL_SOURCE_DESCRIPTORS}) == 21
    assert {item.package_id for item in SOURCE_DESCRIPTORS} == {"P09", "P10", "P11", "P12"}
    assert validate_descriptors() == SOURCE_DESCRIPTORS
    for item in SOURCE_DESCRIPTORS:
        assert descriptor_for(str(item.source_system_id)) == item


def test_descriptor_rejects_factory_injection() -> None:
    original = SOURCE_DESCRIPTORS[0]
    forbidden = SourceOrchestrationDescriptor.model_validate(
        {**original.model_dump(mode="json"), "discoverer_factory": "os:system"}
    )
    with pytest.raises(ContractViolation, match="outside the approved package"):
        validate_descriptors([forbidden])


def test_descriptor_lookup_rejects_unknown_source() -> None:
    with pytest.raises(ContractViolation, match="not found"):
        descriptor_for("unknown-source")


@pytest.mark.parametrize("values,expected", [([], ()), (["a", "b", "a"], ("a", "b"))])
def test_bounded_backfill_is_stable(values: list[str], expected: tuple[str, ...]) -> None:
    assert bounded_backfill_selection(values) == expected


def test_bounded_backfill_rejects_overflow_and_invalid_policy() -> None:
    with pytest.raises(ContractViolation, match="exceeds"):
        bounded_backfill_selection([str(i) for i in range(3)], maximum=2)
    with pytest.raises(ValueError, match="BACKFILL_BOUND_INVALID"):
        bounded_backfill_selection([], maximum=0)


def test_quality_job_delegates_to_quality_service(services: dict[str, object]) -> None:
    definitions = build_definitions(services["resources"])
    result = definitions.resolve_job_def("quality_revision_job").execute_in_process()
    assert result.success
    calls = services["stage"].calls
    assert [stage for stage, _ in calls] == ["quality/results"]


def test_source_scan_injects_validated_descriptor(services: dict[str, object]) -> None:
    definitions = build_definitions(services["resources"])
    source_id = str(SOURCE_DESCRIPTORS[-1].source_system_id)
    result = definitions.resolve_job_def("scan_source_job").execute_in_process(
        partition_key=source_id,
        tags={"cpdi/source_system_id": source_id},
    )
    assert result.success
    calls = services["stage"].calls
    assert [stage for stage, _ in calls] == ["catalog/source_scan", "catalog/source_assets"]
    assert calls[0][1]["source_descriptor"]["source_system_id"] == source_id


def test_downstream_jobs_propagate_declared_source_backed_inputs(
    services: dict[str, object],
) -> None:
    definitions = build_definitions(services["resources"])
    request = json.dumps(
        {
            "metric_version_id": "departmental-gdp.v1",
            "parameters": {"source_revision_id": "revision-1"},
        }
    )
    search_request = json.dumps(
        {
            "index_name": "public-documents",
            "index_version": "1",
            "source_snapshot_id": "snapshot-1",
            "mode": "fts",
            "object_prefix": "search/public-documents/1",
        }
    )
    result = definitions.resolve_job_def("materialize_metrics_job").execute_in_process(
        tags={
            "cpdi/geography_value": "05",
            "cpdi/geography_scheme": "DIVIPOLA",
            "cpdi/metric_request_json": request,
        }
    )
    assert result.success
    assert services["stage"].calls[0][1]["value"] == "05"
    assert services["stage"].calls[1][1]["request"]["metric_version_id"] == "departmental-gdp.v1"

    services["stage"].calls.clear()
    result = definitions.resolve_job_def("rebuild_search_job").execute_in_process(
        tags={"cpdi/search_request_json": search_request}
    )
    assert result.success
    assert all(
        call[1]["request"]["source_snapshot_id"] == "snapshot-1" for call in services["stage"].calls
    )
